"""One-click transcription queue for the file manager's right-click menu.

Used by Windows Explorer and KDE's Dolphin. Explorer launches a legacy verb once
per selected file. Requests are published atomically and one process owns the
queue, so a selection shares one model and one progress window. No shell commands
are constructed from filenames.
"""

from __future__ import annotations

import argparse
import json
import os
import queue
import sys
import threading
import time
import uuid
from pathlib import Path

from . import _settings, formats
from ._progress import BYTES, ProgressUpdate, describe
from ._reveal import show_files_later
from .i18n import t
from .transcriber import SUPPORTED_EXTENSIONS, Transcriber, TranscriptionCancelled


def _try_lock(handle) -> None:
    """Lock an open file exclusively, or raise OSError if it is already locked."""
    if os.name == "nt":
        import msvcrt

        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock(handle) -> None:
    if os.name == "nt":
        import msvcrt

        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(handle, fcntl.LOCK_UN)


class _FileLock:
    """An exclusive file lock, automatically released if a process dies."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._handle = None

    def acquire(self, *, wait: bool = False) -> bool:
        handle = self.path.open("a+b")
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"\0")
            handle.flush()
        deadline = time.monotonic() + 15
        while True:
            try:
                _try_lock(handle)
                self._handle = handle
                return True
            except OSError:
                if not wait or time.monotonic() >= deadline:
                    handle.close()
                    if wait:
                        raise TimeoutError(
                            "ParrotIA's right-click queue is busy. Try again."
                        )
                    return False
                time.sleep(0.05)

    def release(self) -> None:
        if self._handle is not None:
            _unlock(self._handle)
            self._handle.close()
            self._handle = None

    def __enter__(self):
        self.acquire(wait=True)
        return self

    def __exit__(self, *exc) -> None:
        self.release()


class ExplorerQueue:
    def __init__(self, directory: Path) -> None:
        self.directory = directory
        directory.mkdir(parents=True, exist_ok=True)
        self.owner = _FileLock(directory / "owner.lock")
        # Serializes publication/ownership handoff with closing the last window.
        self.gate = _FileLock(directory / "routing.lock")

    def publish(self, paths: list[str]) -> None:
        request = self.directory / f"{time.time_ns():020d}-{uuid.uuid4().hex}.json"
        temporary = request.with_suffix(".tmp")
        temporary.write_text(json.dumps(paths, ensure_ascii=False), encoding="utf-8")
        temporary.replace(request)

    def take(self) -> list[str]:
        """Only the owner consumes requests; partial writes are never visible."""
        paths = []
        for request in sorted(self.directory.glob("*.json")):
            try:
                items = json.loads(request.read_text(encoding="utf-8"))
                if not isinstance(items, list) or not all(
                    isinstance(item, str) for item in items
                ):
                    raise ValueError("Invalid Explorer request")
                paths.extend(items)
            except (ValueError, UnicodeError):
                # Preserve malformed requests for diagnosis without blocking work.
                request.replace(request.with_suffix(".invalid"))
                continue
            request.unlink()
        return paths


def _save_transcript(source: Path, text: str) -> Path:
    """Reserve a unique filename, including for same-stem audio/video inputs."""
    index = 0
    while True:
        suffix = f" ({index})" if index else ""
        target = source.with_name(f"{source.stem}{suffix}.txt")
        try:
            stream = target.open("x", encoding="utf-8")
        except FileExistsError:
            index += 1
            continue
        try:
            with stream:
                stream.write(text)
        except BaseException:
            target.unlink(missing_ok=True)
            raise
        return target


def _transcribe_files(
    paths: list[str],
    transcriber: Transcriber,
    cancel: threading.Event,
    events: queue.Queue,
) -> None:
    """Process a batch serially; failures never prevent the next file running."""
    for raw_path in paths:
        if cancel.is_set():
            break
        source = Path(raw_path)
        try:
            if source.suffix.lower() not in SUPPORTED_EXTENSIONS:
                raise ValueError(t("Unsupported audio/video extension"))

            def report(update: ProgressUpdate, name=source.name) -> None:
                events.put(("progress", name, update, time.monotonic()))

            result = transcriber.transcribe(
                str(source), on_progress=report, cancel_event=cancel
            )
            if cancel.is_set():
                break
            target = _save_transcript(source, formats.to_txt(result))
            events.put(("saved", str(target)))
        except TranscriptionCancelled:
            break
        except Exception as exc:  # noqa: BLE001 -- a bad file must not abort a selection
            events.put(("failed", str(source), str(exc)))
    events.put(("finished",))


def _make_window(requests: ExplorerQueue):
    # Keep Tk and CustomTkinter lazy: secondary invocations only publish paths.
    from tkinter import Text, messagebox, ttk

    import customtkinter as ctk

    from ._theme import (
        WINDOW_BG,
        ControlTheme,
        Progress,
        ThemedWindow,
        apply_desktop_scale,
        calm_polling,
    )
    from .i18n import set_language
    from .resources import APP_ID, set_window_icon

    calm_polling()
    if sys.platform == "linux":
        from ._desktop import linux_appearance

        ctk.set_appearance_mode(linux_appearance() or "Light")
    # Match the main window's StartupWMClass so docks show ParrotIA's icon.
    window_class = APP_ID.capitalize() if sys.platform == "linux" else APP_ID

    class ExplorerWindow(ThemedWindow, ctk.CTk):
        """Native ttk widgets only: they resize without Python redraws."""

        def __init__(self) -> None:
            super().__init__(className=window_class)
            apply_desktop_scale(self)
            set_language()
            self.title(t("Transcribe on Parrot"))
            self.geometry("660x460")
            self.minsize(540, 360)
            self.configure(fg_color=WINDOW_BG)
            set_window_icon(self)
            self.engine = Transcriber()
            self.cancel = threading.Event()
            self.events: queue.Queue = queue.Queue()
            self.worker: threading.Thread | None = None
            self.closing = False
            # (file name, latest ProgressUpdate, monotonic time received)
            self.current: "tuple[str, ProgressUpdate, float] | None" = None
            self.saved = self.failed = 0
            self.unshown: list[str] = []  # saved since the folder last opened

            theme = self._control_theme = ControlTheme(self)
            px = theme.px
            gutter = px(24)
            self.grid_columnconfigure(0, weight=1)
            self.grid_rowconfigure(4, weight=1)
            ttk.Label(self, text="ParrotIA", style="Brand.TLabel").grid(
                row=0, column=0, sticky="w", padx=gutter, pady=(px(18), px(2))
            )
            ttk.Label(
                self,
                text=t(
                    "Transcripts save beside each source file.\n"
                    "First use downloads the model; later runs work offline."
                ),
                style="WindowMuted.TLabel",
                justify="left",
            ).grid(row=1, column=0, sticky="w", padx=gutter)
            self.status = ttk.Label(
                self, text=t("Preparing your files…"), style="Window.TLabel"
            )
            self.status.grid(
                row=2, column=0, sticky="ew", padx=gutter, pady=(px(14), px(4))
            )
            self.progress = Progress(self, takefocus=False)
            self.progress.grid(row=3, column=0, sticky="ew", padx=gutter, pady=px(6))
            # Field images are drawn for card backgrounds: keep the log in one.
            card = ttk.Frame(self, style="Card.TFrame")
            card.grid(row=4, column=0, sticky="nsew", padx=gutter, pady=px(6))
            card.grid_columnconfigure(0, weight=1)
            card.grid_rowconfigure(0, weight=1)
            box = ttk.Frame(card, style="Field.TFrame")
            box.grid(row=0, column=0, sticky="nsew", padx=px(8), pady=px(8))
            box.grid_columnconfigure(0, weight=1)
            box.grid_rowconfigure(0, weight=1)
            self.log = Text(
                box,
                wrap="word",
                height=6,
                width=40,
                relief="flat",
                padx=px(8),
                pady=px(6),
                state="disabled",
            )
            scroll = ttk.Scrollbar(box, command=self.log.yview, takefocus=False)
            self.log.configure(yscrollcommand=scroll.set)
            self.log.grid(row=0, column=0, sticky="nsew", padx=(px(4), 0), pady=px(4))
            scroll.grid(row=0, column=1, sticky="ns", padx=px(3), pady=px(6))
            self.button = ttk.Button(
                self,
                text=t("Cancel queue"),
                style="Cancel.TButton",
                command=self._cancel,
            )
            self.button.grid(
                row=5, column=0, sticky="e", padx=gutter - px(3), pady=(px(4), px(18))
            )
            theme.apply_widgets()
            self.protocol("WM_DELETE_WINDOW", self._close)
            self.after(250, self._poll)

        def _append(self, text: str) -> None:
            self.log.configure(state="normal")
            self.log.insert("end", text + "\n\n")
            self.log.see("end")
            self.log.configure(state="disabled")

        def _cancel(self) -> None:
            with requests.gate:
                requests.take()
                self.cancel.set()
            self.status.configure(
                text=t("Cancelling… (model loading may take a moment)")
            )

        def _close(self) -> None:
            busy = self.worker is not None and self.worker.is_alive()
            if busy and not messagebox.askyesno(
                t("Cancel transcription?"),
                t("Cancel the remaining files and close?"),
            ):
                return
            self.closing = True
            self._cancel()
            self.button.configure(state="disabled")

        def _show_progress(self) -> None:
            """Redraw the latest progress, its time left counted down to now."""
            if self.current is None or self.cancel.is_set():
                return  # keep "Cancelling…" in view
            name, update, received = self.current
            text = f"{name}: {describe(update, time.monotonic() - received)}"
            if self.status.cget("text") != text:
                self.status.configure(text=text)

        def _poll(self) -> None:
            try:
                while True:
                    event = self.events.get_nowait()
                    if event[0] == "progress":
                        _, name, update, received = event
                        self.current = (name, update, received)
                        stats = update.stats
                        self.progress.set(
                            stats.fraction
                            if stats is not None and stats.unit == BYTES
                            else update.fraction
                        )
                    elif event[0] == "saved":
                        self.saved += 1
                        self.unshown.append(event[1])
                        self._append(t("Saved: {path}", path=event[1]))
                    elif event[0] == "failed":
                        self.failed += 1
                        self._append(
                            t("Failed: {path}\n{error}", path=event[1], error=event[2])
                        )
            except queue.Empty:
                pass
            self._show_progress()

            if self.worker is None or not self.worker.is_alive():
                self.current = None
                if self.closing:
                    # Publishers hold the same gate: a new request either belongs
                    # to the cancelled queue or elects a new owner after release.
                    with requests.gate:
                        requests.take()
                        requests.owner.release()
                        self.destroy()
                    return
                paths = requests.take()
                if paths:
                    self.cancel.clear()
                    self.button.configure(
                        text=t("Cancel queue"),
                        style="Cancel.TButton",
                        command=self._cancel,
                    )
                    self.worker = threading.Thread(
                        target=_transcribe_files,
                        args=(paths, self.engine, self.cancel, self.events),
                        daemon=True,
                    )
                    self.worker.start()
                else:
                    if self.unshown:
                        # Follows the main window's "Open folder" checkbox.
                        if not self.cancel.is_set() and _settings.get("open_folder"):
                            show_files_later(self.unshown)
                        self.unshown = []
                    summary = (
                        "Cancelled · {saved} saved · {failed} failed"
                        if self.cancel.is_set()
                        else "Done · {saved} saved · {failed} failed"
                    )
                    self.status.configure(
                        text=t(summary, saved=self.saved, failed=self.failed)
                    )
                    self.button.configure(
                        text=t("Close"), style="Primary.TButton", command=self._close
                    )
            self.after(250, self._poll)

    return ExplorerWindow()


def _run_window(requests: ExplorerQueue) -> None:
    _make_window(requests).mainloop()


def _queue_directory() -> Path:
    if os.name == "nt":
        return Path(os.environ["LOCALAPPDATA"]) / "ParrotIA" / "explorer-queue"
    state = os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state"
    return Path(state) / "parrotia" / "right-click-queue"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Transcribe file manager selections.")
    parser.add_argument("files", nargs="+", help="Audio/video files to transcribe.")
    args = parser.parse_args(argv)
    if sys.platform not in ("win32", "linux"):
        parser.error("The right-click queue is available on Windows and Linux.")
    requests = ExplorerQueue(_queue_directory())
    with requests.gate:
        requests.publish([str(Path(path).resolve()) for path in args.files])
        if not requests.owner.acquire():
            return 0
    try:
        _run_window(requests)
    finally:
        requests.owner.release()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
