"""Native file and folder choosers that never freeze the main window.

Windows and macOS: Tk already shows the operating system's dialogs.

Linux: Tk's built-in dialog looks dated and lists folders slowly. Ask the
desktop instead, in this order:

1. The XDG desktop portal (``org.freedesktop.portal.FileChooser``) over D-Bus.
   This shows the GNOME/KDE/... dialog, follows the desktop theme and works
   from strict Snap and Flatpak confinement.
2. ``kdialog`` on KDE, then ``zenity`` (not reachable inside a Snap).
3. Tk's own dialog, as a last resort.

The desktop dialog runs on a worker thread while Tk keeps repainting, and
the result is delivered to ``callback`` on the Tk thread. A cancelled dialog
calls back with an empty result; it does not fall through to another dialog.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import os
import shutil
import subprocess
import sys
import threading
import uuid
from pathlib import Path
from tkinter import TclError, filedialog
from typing import Callable, Optional, Sequence
from urllib.parse import unquote, urlparse

FileTypes = Sequence["tuple[str, str]"]


class Unavailable(Exception):
    """No usable desktop dialog: try the next one."""


# ------------------------------------------------------------------ API ---
def ask_open_files(
    parent, title: str, filetypes: FileTypes, callback: Callable[[list], None]
) -> None:
    """Choose one or more files; ``callback`` receives a list of paths."""
    _run(
        parent,
        title,
        filetypes,
        False,
        lambda: list(
            filedialog.askopenfilenames(
                parent=parent, title=title, filetypes=list(filetypes)
            )
            or ()
        ),
        callback,
    )


def ask_directory(
    parent, title: str, callback: Callable[[Optional[str]], None]
) -> None:
    """Choose a folder; ``callback`` receives a path or ``None``."""

    def tk_dialog():
        path = filedialog.askdirectory(parent=parent, title=title)
        return [path] if path else []

    _run(
        parent,
        title,
        (),
        True,
        tk_dialog,
        lambda paths: callback(paths[0] if paths else None),
    )


# ------------------------------------------------------------- dispatch ---
_busy = threading.Lock()


def _run(parent, title, filetypes, directory, tk_dialog, callback) -> None:
    # One chooser at a time; a second click while it is open does nothing.
    if not _busy.acquire(blocking=False):
        return
    if not sys.platform.startswith("linux") or os.environ.get("PARROTIA_TK_DIALOGS"):
        try:
            result = tk_dialog()
        finally:
            _busy.release()
        callback(result)
        return

    # Tk is only touched on this thread: read the parent's id up front.
    window_id = _parent_id(parent)
    outcome: dict = {}

    def work() -> None:
        try:
            try:
                outcome["result"] = _portal(
                    window_id, title, filetypes, directory=directory
                )
            except Unavailable:
                outcome["result"] = _helper(title, filetypes, directory=directory)
        except Exception:  # noqa: BLE001 -- never leave the user without a dialog
            outcome["fallback"] = True

    worker = threading.Thread(target=work, name="ParrotIA dialog", daemon=True)
    worker.start()

    def poll() -> None:
        if worker.is_alive():
            try:
                parent.after(40, poll)
            except TclError:  # the window closed while the dialog was open
                _busy.release()
            return
        try:
            if outcome.get("fallback"):
                _tidy_tk_dialog(parent)
                result = tk_dialog()
            else:
                result = outcome["result"]
        finally:
            _busy.release()
        callback(result)

    parent.after(40, poll)


def _tidy_tk_dialog(parent) -> None:
    """Hide dot-files by default and offer a toggle in Tk's own dialog."""
    try:
        parent.tk.call("tk_getOpenFile", "-parrotia-load-only")
    except TclError:
        pass  # the bad option only autoloads the dialog's variables
    try:
        parent.tk.call("set", "::tk::dialog::file::showHiddenBtn", "1")
        parent.tk.call("set", "::tk::dialog::file::showHiddenVar", "0")
    except TclError:
        pass


def _parent_id(window) -> str:
    """The portal's parent-window handle, so the dialog stays on top."""
    cached = getattr(window, "_parrotia_portal_parent", None)
    if cached is not None:
        return cached
    try:
        handle = (
            f"x11:{_x11_toplevel(window):x}"
            if window.tk.call("tk", "windowingsystem") == "x11"
            else ""
        )
    except Exception:  # noqa: BLE001 -- the dialog just won't be modal
        handle = ""
    try:
        window._parrotia_portal_parent = handle
    except AttributeError:
        pass
    return handle


def _x11_toplevel(window) -> int:
    """The client window the window manager knows (Tk's wrapper window)."""
    inner = window.winfo_id()
    name = ctypes.util.find_library("X11")
    if not name:
        return int(window.wm_frame(), 16)
    x11 = ctypes.CDLL(name)
    x11.XOpenDisplay.restype = ctypes.c_void_p
    x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
    x11.XQueryTree.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.POINTER(ctypes.c_ulong),
        ctypes.POINTER(ctypes.c_ulong),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_uint),
    ]
    x11.XFree.argtypes = [ctypes.c_void_p]
    x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
    display = x11.XOpenDisplay(window.winfo_screen().encode())
    if not display:
        return int(window.wm_frame(), 16)
    try:
        root, parent = ctypes.c_ulong(), ctypes.c_ulong()
        children, count = ctypes.c_void_p(), ctypes.c_uint()
        if not x11.XQueryTree(
            display,
            inner,
            ctypes.byref(root),
            ctypes.byref(parent),
            ctypes.byref(children),
            ctypes.byref(count),
        ):
            return int(window.wm_frame(), 16)
        if children:
            x11.XFree(children)
        return parent.value or inner
    finally:
        x11.XCloseDisplay(display)


# --------------------------------------------------------------- portal ---
_PORTAL = "org.freedesktop.portal.Desktop"
_PORTAL_PATH = "/org/freedesktop/portal/desktop"


def _filters(filetypes: FileTypes):
    filters = []
    for label, patterns in filetypes:
        rules = []
        for pattern in patterns.split():
            if pattern in ("*", "*.*"):
                rules.append((0, "*"))
                continue
            rules.append((0, pattern))
            # GTK globs are case-sensitive; accept FILE.MP3 as well.
            if pattern.upper() != pattern:
                rules.append((0, pattern.upper()))
        filters.append((label, rules))
    return filters


def _portal(parent: str, title: str, filetypes: FileTypes, *, directory: bool):
    try:
        from jeepney import DBusAddress, MatchRule, message_bus, new_method_call
        from jeepney.io.blocking import Proxy, open_dbus_connection
        from jeepney.wrappers import DBusErrorResponse, unwrap_msg
    except ImportError as exc:
        raise Unavailable("jeepney is not installed") from exc
    try:
        connection = open_dbus_connection(bus="SESSION")
    except Exception as exc:  # noqa: BLE001 -- no session bus
        raise Unavailable(str(exc)) from exc
    with connection:
        token = "parrotia_" + uuid.uuid4().hex
        sender = connection.unique_name.lstrip(":").replace(".", "_")
        handle = f"{_PORTAL_PATH}/request/{sender}/{token}"
        rule = MatchRule(
            type="signal",
            interface="org.freedesktop.portal.Request",
            member="Response",
            path=handle,
        )
        try:
            Proxy(message_bus, connection).AddMatch(rule)
        except DBusErrorResponse as exc:
            raise Unavailable(str(exc)) from exc
        options = {
            "handle_token": ("s", token),
            "modal": ("b", True),
            "multiple": ("b", not directory),
            "directory": ("b", directory),
        }
        filters = _filters(filetypes)
        if filters:
            options["filters"] = ("a(sa(us))", filters)
            options["current_filter"] = ("(sa(us))", filters[0])
        address = DBusAddress(
            _PORTAL_PATH,
            bus_name=_PORTAL,
            interface="org.freedesktop.portal.FileChooser",
        )
        with connection.filter(rule) as responses:
            try:
                reply = connection.send_and_get_reply(
                    new_method_call(
                        address, "OpenFile", "ssa{sv}", (parent, title, options)
                    ),
                    timeout=10,
                )
                unwrap_msg(reply)
            except (DBusErrorResponse, TimeoutError) as exc:
                # No portal, or one without a file chooser backend.
                raise Unavailable(str(exc)) from exc
            signal = connection.recv_until_filtered(responses)
        code, results = signal.body
        if code != 0:
            return []  # 1 = cancelled by the user, 2 = closed another way
        uris = results.get("uris", ("as", []))[1]
        paths = [_uri_path(uri) for uri in uris]
        paths = [path for path in paths if path]
        try:
            return _host_paths(connection, paths)
        except Exception:  # noqa: BLE001 -- document-portal paths still work
            return paths


def _uri_path(uri: str) -> str:
    parsed = urlparse(uri)
    return unquote(parsed.path) if parsed.scheme == "file" else ""


def _host_paths(connection, paths: "list[str]") -> "list[str]":
    """Prefer real paths over document-portal copies when they're readable.

    A confined app receives ``/run/user/<uid>/doc/<id>/name`` for files it
    could not otherwise see. When the original is in an allowed location
    (for example the home folder), use it so outputs land beside the source.
    """
    exported = [p for p in paths if "/doc/" in p and p.startswith("/run/user/")]
    if not exported:
        return paths
    from jeepney import DBusAddress, new_method_call
    from jeepney.wrappers import unwrap_msg

    documents = DBusAddress(
        "/org/freedesktop/portal/documents",
        bus_name="org.freedesktop.portal.Documents",
        interface="org.freedesktop.portal.Documents",
    )
    ids = sorted({Path(p).relative_to(_doc_root(p)).parts[0] for p in exported})
    reply = connection.send_and_get_reply(
        new_method_call(documents, "GetHostPaths", "as", (ids,)), timeout=5
    )
    (hosts,) = unwrap_msg(reply)
    mapped = []
    for path in paths:
        if path in exported:
            relative = Path(path).relative_to(_doc_root(path))
            host = hosts.get(relative.parts[0])
            if host is not None:
                host = Path(bytes(host).rstrip(b"\0").decode(errors="surrogateescape"))
                # A single exported file maps to the file; a folder to itself.
                candidate = (
                    host.joinpath(*relative.parts[2:]) if host.is_dir() else host
                )
                if os.access(candidate, os.R_OK):
                    mapped.append(str(candidate))
                    continue
        mapped.append(path)
    return mapped


def _doc_root(path: str) -> Path:
    parts = Path(path).parts  # ('/', 'run', 'user', '<uid>', 'doc', ...)
    return Path(*parts[:5])


# ------------------------------------------------------- helper programs ---
def _helper(title: str, filetypes: FileTypes, *, directory: bool):
    if os.environ.get("SNAP"):
        raise Unavailable("host dialog programs are unreachable inside a Snap")
    desktop = os.environ.get("XDG_CURRENT_DESKTOP", "").upper()
    order = ("kdialog", "zenity") if "KDE" in desktop else ("zenity", "kdialog")
    for program in order:
        executable = shutil.which(program)
        if executable:
            command = (_kdialog if program == "kdialog" else _zenity)(
                executable, title, filetypes, directory
            )
            break
    else:
        raise Unavailable("no zenity or kdialog")
    try:
        done = subprocess.run(command, capture_output=True, text=True, check=False)
    except OSError as exc:
        raise Unavailable(str(exc)) from exc
    if done.returncode == 1:
        return []  # cancelled
    if done.returncode != 0:
        raise Unavailable(done.stderr.strip())
    return [line for line in done.stdout.splitlines() if line]


def _zenity(executable, title, filetypes, directory):
    command = [executable, "--file-selection", f"--title={title}"]
    if directory:
        return command + ["--directory"]
    command += ["--multiple", "--separator=\n"]
    for label, patterns in filetypes:
        globs = " ".join(p for _code, p in _filters([(label, patterns)])[0][1])
        command.append(f"--file-filter={label} | {globs}")
    return command


def _kdialog(executable, title, filetypes, directory):
    if directory:
        return [executable, "--title", title, "--getexistingdirectory", "."]
    filters = "\n".join(
        " ".join(p for _code, p in _filters([(label, patterns)])[0][1]) + f"|{label}"
        for label, patterns in filetypes
    )
    return [
        executable,
        "--title",
        title,
        "--getopenfilename",
        ".",
        filters,
        "--multiple",
        "--separate-output",
    ]
