"""Show finished transcripts in the system's file manager, already selected.

Every desktop has its own call for this. All of them can block while a file
manager starts, so windows use ``show_files_later`` instead of ``show_files``.
"""

from __future__ import annotations

import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Callable, Iterable, Optional

# Transcripts saved beside their sources can be spread over many folders.
# Each one opens a window, so show only the first few.
MAX_FOLDERS = 3


def _by_folder(paths: Iterable) -> "dict[Path, list[Path]]":
    folders: "dict[Path, list[Path]]" = {}
    for path in dict.fromkeys(Path(os.path.abspath(p)) for p in paths):
        if path.exists():
            folders.setdefault(path.parent, []).append(path)
    return dict(list(folders.items())[:MAX_FOLDERS])


def show_files(paths: Iterable) -> bool:
    """Open the files' folders with the files selected; False if that failed."""
    folders = _by_folder(paths)
    if not folders:
        return False
    try:
        if sys.platform == "win32":
            return _windows(folders)
        if sys.platform == "darwin":
            files = [str(p) for group in folders.values() for p in group]
            return _run(["open", "-R", *files])
        return _linux(folders)
    except Exception:  # noqa: BLE001 -- the transcripts are saved either way
        return False


def show_files_later(
    paths: Iterable, done: Optional[Callable[[bool], None]] = None
) -> None:
    """Run ``show_files`` on a worker thread, which then calls ``done``."""
    paths = list(paths)

    def work() -> None:
        shown = show_files(paths)
        if done is not None:
            done(shown)

    threading.Thread(target=work, name="ParrotIA reveal", daemon=True).start()


def _run(command: "list[str]") -> bool:
    return subprocess.run(command, check=False, timeout=15).returncode == 0


# -------------------------------------------------------------- Windows ---
def _windows(folders: "dict[Path, list[Path]]", open_folder=None) -> bool:
    import ctypes
    from ctypes import POINTER, c_long, c_uint, c_ulong, c_void_p, c_wchar_p

    # Private library objects: argument types set here affect no other module.
    shell32 = ctypes.WinDLL("shell32")  # type: ignore[attr-defined]
    ole32 = ctypes.WinDLL("ole32")  # type: ignore[attr-defined]
    shell32.ILCreateFromPathW.argtypes = [c_wchar_p]
    shell32.ILCreateFromPathW.restype = c_void_p
    shell32.ILFindLastID.argtypes = [c_void_p]
    shell32.ILFindLastID.restype = c_void_p
    shell32.ILFree.argtypes = [c_void_p]
    shell32.ILFree.restype = None
    if open_folder is None:
        open_folder = shell32.SHOpenFolderAndSelectItems
        open_folder.argtypes = [c_void_p, c_uint, POINTER(c_void_p), c_ulong]
        open_folder.restype = c_long
    ole32.CoInitialize.argtypes = [c_void_p]
    initialized = ole32.CoInitialize(None) >= 0
    shown = True
    try:
        for folder, files in folders.items():
            parent = shell32.ILCreateFromPathW(str(folder))
            items = [shell32.ILCreateFromPathW(str(path)) for path in files]
            try:
                if not parent or not all(items):
                    shown = False
                    continue
                # Items are relative to the folder: the last part of each ID.
                children = (c_void_p * len(items))(
                    *(shell32.ILFindLastID(item) for item in items)
                )
                shown = open_folder(parent, len(items), children, 0) >= 0 and shown
            finally:
                for item in (parent, *items):
                    if item:
                        shell32.ILFree(item)
    finally:
        if initialized:
            ole32.CoUninitialize()
    return shown


# ---------------------------------------------------------------- Linux ---
_FILE_MANAGER = "org.freedesktop.FileManager1"


def _linux(folders: "dict[Path, list[Path]]") -> bool:
    """Ask the file manager, then the desktop portal, then just open the folder."""
    try:
        from jeepney.io.blocking import open_dbus_connection
        from jeepney.wrappers import DBusErrorResponse

        connection = open_dbus_connection(bus="SESSION", enable_fds=True)
    except Exception:  # noqa: BLE001 -- no jeepney or no session bus
        return _open_folder(folders)
    with connection:
        for method in (_file_manager, _portal):
            try:
                method(connection, folders)
                return True
            except DBusErrorResponse:
                continue  # not available, or not allowed inside a sandbox
            except TimeoutError:
                # It may still open; another method could open a second window.
                return False
    return _open_folder(folders)


def _call(connection, path, name, interface, method, signature, body) -> None:
    from jeepney import DBusAddress, new_method_call
    from jeepney.wrappers import unwrap_msg

    address = DBusAddress(path, bus_name=name, interface=interface)
    message = new_method_call(address, method, signature, body)
    unwrap_msg(connection.send_and_get_reply(message, timeout=15))


def _selects_several(connection) -> bool:
    """Whether the file manager selects many files in one window per folder.

    GNOME Files opens a separate window for every file it is given, so only
    Dolphin, which groups them by folder, gets the whole list.
    """
    from jeepney import message_bus
    from jeepney.io.blocking import Proxy
    from jeepney.wrappers import DBusErrorResponse

    bus = Proxy(message_bus, connection, timeout=15)
    try:
        try:
            (pid,) = bus.GetConnectionUnixProcessID(_FILE_MANAGER)
        except DBusErrorResponse:  # not running yet
            bus.StartServiceByName(_FILE_MANAGER)
            (pid,) = bus.GetConnectionUnixProcessID(_FILE_MANAGER)
        return Path(f"/proc/{pid}/comm").read_text().strip() == "dolphin"
    except Exception:  # noqa: BLE001 -- unknown or hidden: one file is safe
        return False


def _file_manager(connection, folders: "dict[Path, list[Path]]") -> None:
    """Nautilus, Dolphin, Nemo, Caja, Thunar, … all implement this interface."""
    several = _selects_several(connection)
    uris = [
        path.as_uri()
        for files in folders.values()
        for path in (files if several else files[:1])
    ]
    _call(
        connection,
        "/org/freedesktop/FileManager1",
        _FILE_MANAGER,
        _FILE_MANAGER,
        "ShowItems",
        "ass",
        (uris, ""),
    )


def _portal(connection, folders: "dict[Path, list[Path]]") -> None:
    """Works in strict sandboxes, but can select only one file per folder."""
    for files in folders.values():
        descriptor = os.open(files[0], os.O_RDONLY)
        try:
            _call(
                connection,
                "/org/freedesktop/portal/desktop",
                "org.freedesktop.portal.Desktop",
                "org.freedesktop.portal.OpenURI",
                "OpenDirectory",
                "sha{sv}",
                ("", descriptor, {}),
            )
        finally:
            os.close(descriptor)


def _open_folder(folders: "dict[Path, list[Path]]") -> bool:
    return _run(["xdg-open", str(next(iter(folders)))])
