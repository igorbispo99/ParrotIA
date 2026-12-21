"""Exercise GUI construction and keyboard navigation with a real Tk display."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

# Probe in a child process: destroying a probe root before CTk starts can
# crash macOS Tk when the real app processes its first idle events.
try:
    probe = subprocess.run(
        [sys.executable, "-c", "import tkinter as tk; r = tk.Tk(); r.destroy()"],
        capture_output=True,
        text=True,
        timeout=20,
    )
    display_error = (
        None if probe.returncode == 0 else probe.stderr or str(probe.returncode)
    )
except (OSError, subprocess.TimeoutExpired) as exc:
    display_error = str(exc)

if display_error is not None and (
    os.getenv("PARROTIA_REQUIRE_GUI_TESTS") == "1"
    or os.getenv("PARROTIA_REQUIRE_DISPLAY") == "1"
):
    raise RuntimeError(f"Tk display required for GUI tests: {display_error}")

pytestmark = pytest.mark.skipif(
    display_error is not None,
    reason="No display available (headless CI without Xvfb)",
)


@pytest.fixture(scope="module")
def app():
    """Inspect one real app lifetime; Tk font caches outlive individual roots."""
    from parrotia.app import TranscriberApp

    instance = TranscriberApp()
    instance.withdraw()  # keep it invisible
    yield instance
    instance.destroy()


class TestAppInit:
    @pytest.mark.skipif(sys.platform != "linux", reason="X11 desktop identity")
    def test_window_class_matches_linux_desktop_entries(self, app):
        from configparser import ConfigParser
        from pathlib import Path

        root = Path(__file__).resolve().parents[1]
        for relative in (
            "snap/gui/gui.desktop",
            "packaging/linux/parrotia.desktop",
            "packaging/linux/io.github.igorbispo99.ParrotIA.desktop",
        ):
            desktop = ConfigParser(interpolation=None)
            desktop.read(root / relative)
            assert app.winfo_class() == desktop["Desktop Entry"]["StartupWMClass"]

    def test_window_title(self, app):
        assert "ParrotIA" in app.title()

    def test_transcriber_exists(self, app):
        if sys.platform == "darwin":
            from parrotia._inference_process import ProcessTranscriber as Engine
        else:
            from parrotia.transcriber import Transcriber as Engine

        assert isinstance(app._transcriber, Engine)

    def test_cancel_event_created(self, app):
        assert isinstance(app._cancel_event, threading.Event)
        assert not app._cancel_event.is_set()

    def test_result_initially_none(self, app):
        assert app._result is None


class TestAppWidgets:
    def test_installed_package_appearance_check(self, app):
        from parrotia._ui_check import check_control_appearance

        app.geometry("860x820")
        app.update_idletasks()
        before = app.geometry().split("+", 1)[0]
        report = check_control_appearance(app)
        assert len(report["checks"]) == 6
        assert report["platform"] == sys.platform
        assert app.geometry().split("+", 1)[0] == before

    def test_package_check_rejects_unstyled_controls(self, app):
        from tkinter import ttk
        from parrotia._ui_check import check_control_appearance

        try:
            ttk.Style(app).theme_use("clam")
            with pytest.raises(RuntimeError, match="unstyled native theme"):
                check_control_appearance(app)
        finally:
            app._control_theme.refresh()

    def test_window_has_no_python_drawn_widgets(self, app):
        """Resizing must not run Python drawing code (it caused trails)."""
        from tkinter import Canvas

        def descendants(widget):
            for child in widget.winfo_children():
                yield child
                yield from descendants(child)

        assert not [w for w in descendants(app) if isinstance(w, Canvas)]

    def test_desktop_scale_keeps_images_larger_than_their_borders(self, app):
        theme = app._control_theme
        for name, border in theme.borders.items():
            if border:
                image = theme.images[name]
                left, top, right, bottom = border
                assert left + right < image.width(), name
                assert top + bottom < image.height(), name

    def test_packaged_logo_exists(self, app):
        assert app._logo is not None

    def test_file_entry_exists(self, app):
        assert app.file_entry is not None

    def test_model_var_exists(self, app):
        assert app.model_var is not None
        assert app.model_var.get() != ""

    def test_format_vars_exist(self, app):
        assert hasattr(app, "format_vars")
        assert len(app.format_vars) > 0

    def test_preview_keyboard_focus_and_running_actions(self, app, monkeypatch):
        # This test is about traversal, not the compact layout: keep the
        # transcript shown even on a short test display.
        monkeypatch.setattr(app, "_update_compact", lambda: None)
        app.preview_card.grid()
        app.grid_rowconfigure(3, minsize=app._preview_min)
        # Use real Tk traversal and events. Hosted Windows and macOS runners
        # can map the test window without granting it native keyboard focus.
        focused = app.preview

        def focus_on(widget):
            nonlocal focused
            focused = widget

        monkeypatch.setattr(app, "focus_get", lambda: focused)
        monkeypatch.setattr(
            app.transcribe_btn, "focus_set", lambda: focus_on(app.transcribe_btn)
        )
        monkeypatch.setattr(
            app.cancel_btn, "focus_set", lambda: focus_on(app.cancel_btn)
        )
        app.deiconify()
        try:
            app.update()
            assert app.preview.winfo_viewable(), (
                f"Tk {app.tk.call('info', 'patchlevel')}: window {app.geometry()}, "
                f"transcript {app.preview.winfo_width()}×{app.preview.winfo_height()}"
            )
            next_widget = app.preview.tk_focusNext()
            assert next_widget == app.transcribe_btn, (
                f"Tk {app.tk.call('info', 'patchlevel')} selected {next_widget}; "
                f"Transcribe is viewable: {bool(app.transcribe_btn.winfo_viewable())}"
            )
            app.preview.event_generate("<<NextWindow>>")
            assert focused == app.transcribe_btn
            assert app.transcribe_btn.tk_focusNext() == app.status
            assert app.transcribe_btn.tk_focusPrev() == app.preview
            previous = app.preview.tk_focusPrev()
            previous_focus = Mock()
            monkeypatch.setattr(previous, "focus_set", previous_focus)
            app.preview.event_generate("<<PrevWindow>>")
            previous_focus.assert_called_once_with()

            app._set_running(True)
            assert focused == app.cancel_btn
            assert app.preview.tk_focusNext() == app.cancel_btn
            app._set_running(False)
            assert focused == app.transcribe_btn
            assert app.preview.cget("state") == "disabled"
        finally:
            app._set_running(False)
            app.withdraw()

    @pytest.mark.parametrize("mode,index", [("Dark", 1), ("Light", 0)])
    def test_native_controls_follow_appearance(self, app, mode, index):
        import customtkinter as ctk
        from tkinter import ttk

        from parrotia._theme import CARD_SOFT, INK, WINDOW_BG

        previous = ctk.get_appearance_mode()
        try:
            ctk.set_appearance_mode(mode)
            app.update_idletasks()
            style = ttk.Style(app)
            assert app.preview.cget("background") == CARD_SOFT[index]
            assert app.preview.cget("foreground") == INK[index]
            assert (
                style.lookup("TCombobox", "fieldbackground", ("readonly",))
                == CARD_SOFT[index]
            )
            assert (
                style.lookup("Status.TEntry", "fieldbackground", ("readonly",))
                == WINDOW_BG[index]
            )
            combo = next(app._control_theme._comboboxes(app))
            if app.tk.call("tk", "windowingsystem") != "aqua":
                popup = app.tk.call("ttk::combobox::PopdownWindow", combo)
                assert (
                    app.tk.call(f"{popup}.f.l", "cget", "-background")
                    == CARD_SOFT[index]
                )
            assert str(app.status.cget("state")) == "readonly"
            assert str(combo.cget("state")) == "readonly"
        finally:
            ctk.set_appearance_mode(previous)

    @pytest.mark.parametrize("scale", [1, 1.5, 2])
    def test_styled_controls_fit_default_window_at_each_scale(self, app, scale):
        import customtkinter as ctk
        from tkinter import font, ttk

        old_widget_scale = ctk.ScalingTracker.widget_scaling
        old_window_scale = ctk.ScalingTracker.window_scaling
        decorated = app.overrideredirect()
        # Exercise DPI changes after the native window manager has applied the
        # initial geometry. Scaling an unmapped, previously withdrawn test
        # window can otherwise use Tk's temporary minimum-size geometry.
        # A 200% test viewport also exceeds some hosted desktops. Bypass their
        # window-manager size limits while testing Tk's native control layout.
        app.overrideredirect(True)
        app._set_scaled_min_max()
        app.geometry("860x820")
        app.deiconify()
        app.update()
        print(
            "before scaling",
            scale,
            app.geometry(),
            app._current_height,
            app.tk.call("wm", "minsize", app._w),
            app.tk.call("wm", "maxsize", app._w),
        )
        try:
            ctk.set_widget_scaling(scale)
            print("after widget scaling", scale, app.geometry(), app._current_height)
            ctk.set_window_scaling(scale)
            print("after window scaling", scale, app.geometry(), app._current_height)
            app.update()
            print(
                "after native update",
                scale,
                app.geometry(),
                app._current_height,
                app.tk.call("wm", "minsize", app._w),
                app.tk.call("wm", "maxsize", app._w),
            )
            assert app.preview.winfo_height() >= 48

            def controls(parent):
                for child in parent.winfo_children():
                    if isinstance(
                        child, (ttk.Button, ttk.Entry, ttk.Combobox, ttk.Checkbutton)
                    ):
                        yield child
                    else:
                        yield from controls(child)

            for widget in controls(app):
                assert widget.winfo_viewable()
                if isinstance(widget, (ttk.Entry, ttk.Combobox)):
                    # Entry/combobox text uses the widget's font option; a
                    # style font alone leaves it tiny beside scaled controls.
                    rendered_font = font.Font(root=app, font=widget.cget("font"))
                    assert rendered_font.metrics("linespace") >= int(12 * scale)
                assert (
                    widget.winfo_rooty() + widget.winfo_height()
                    <= app.winfo_rooty() + app.winfo_height()
                ), str(widget)
                assert (
                    widget.winfo_rootx() + widget.winfo_width()
                    <= app.winfo_rootx() + app.winfo_width()
                ), str(widget)
            assert app.preview.tk_focusNext() == app.transcribe_btn
        finally:
            ctk.set_widget_scaling(old_widget_scale)
            ctk.set_window_scaling(old_window_scale)
            app._set_scaled_min_max()
            app.geometry("860x820")
            app.update_idletasks()
            app.withdraw()
            app.overrideredirect(decorated)

    def test_window_never_demands_more_than_the_screen(self, app, monkeypatch):
        # Issue #17: on a short screen the window could not shrink, so the
        # Transcribe button sat below the visible area.
        monkeypatch.setattr(app, "winfo_screenheight", lambda: 700)
        app._fit_minsize()
        _width, height = app.tk.call("wm", "minsize", app._w)
        assert int(height) <= 700

    def test_version_is_shown_in_the_footer(self, app):
        from parrotia import __version__

        assert app.version_label.cget("text") == f"v{__version__}"

    def test_styled_scrollbar_can_drag_transcript(self, app):
        from tkinter import ttk

        app.deiconify()
        app._set_preview("\n".join(f"Transcript line {i}" for i in range(100)))
        try:
            app.update()
            scroll = next(
                child
                for child in app.preview.master.winfo_children()
                if isinstance(child, ttk.Scrollbar)
            )
            x = scroll.winfo_width() // 2
            y = next(
                y
                for y in range(scroll.winfo_height())
                if scroll.identify(x, y).endswith("thumb")
            )
            scroll.event_generate("<ButtonPress-1>", x=x, y=y)
            scroll.event_generate("<B1-Motion>", x=x, y=y + 20)
            scroll.event_generate("<ButtonRelease-1>", x=x, y=y + 20)
            app.update()
            assert app.preview.yview()[0] > 0
        finally:
            app._set_preview("Your transcript will land right here…")
            app.withdraw()


@pytest.fixture()
def selection(app):
    app.input_var.set("")
    yield app
    if app._worker is not None:
        app._worker.join(timeout=5)
        assert not app._worker.is_alive()
    app._worker = None
    app._cancel_event.clear()
    app._set_running(False)
    app.input_var.set("")


def drop(app, *paths):
    # Tcl, rather than Python, must quote native path lists.
    data = app.tk.call("format", "%s", tuple(str(p) for p in paths))
    return app._drop_files(SimpleNamespace(data=data))


def test_native_library_and_real_tcl_event_dispatch(selection):
    from parrotia._drop_check import check_drop_support

    result = check_drop_support(selection)
    assert result["files_selected"] == 2
    assert result["tcl_dispatch"] == "ok"


def drop_zone(app) -> str:
    return str(app.input_card.cget("style"))


def test_drag_feedback_and_leave(selection):
    app = selection
    assert "Drag and drop" in app.drop_hint.cget("text")
    assert app._drag_over(None) == "copy"
    assert drop_zone(app) == "Drophover.TFrame"
    assert str(app.drop_hint.cget("style")) == "HintHover.TLabel"
    assert "Release" in app.drop_hint.cget("text")
    app._drag_leave(None)
    assert drop_zone(app) == "Dropidle.TFrame"
    assert str(app.drop_hint.cget("style")) == "Hint.TLabel"


def test_drop_preserves_paths_and_replaces_selection(selection, tmp_path):
    app = selection
    files = [tmp_path / name for name in ("áudio {one}.wav", "视频 & two.MP4")]
    for path in files:
        path.touch()
    assert drop(app, *files, files[0]) == "copy"
    assert app._input_files == tuple(files)
    assert "2 files ready" in app.drop_hint.cget("text")
    assert drop(app, files[1]) == "copy"
    assert app._input_files == (files[1],)
    assert app.file_entry.get() == str(files[1])


def test_file_manager_selection_behaves_like_a_drop(selection, tmp_path):
    app = selection
    files = [tmp_path / name for name in ("áudio {one}.wav", "视频 & two.MP4")]
    for path in files:
        path.touch()
    assert app.open_files([str(path) for path in files])
    assert app._input_files == tuple(files)
    assert "2 files ready" in app.drop_hint.cget("text")
    # Starting without files, or while busy, must not disturb the selection.
    assert not app.open_files([])
    app._running = True
    try:
        assert not app.open_files([str(files[0])])
    finally:
        app._running = False
    assert app._input_files == tuple(files)
    assert not app.open_files([str(tmp_path / "missing.wav")])
    assert drop_zone(app) == "Droperror.TFrame"


def test_finder_open_event_selects_files(selection, tmp_path):
    app = selection
    path = tmp_path / "gravação 1.m4a"
    path.touch()
    if sys.platform == "darwin":
        app.tk.call("::tk::mac::OpenDocument", str(path))
        app._handle_event(app._events.get_nowait())
    else:
        app._handle_event(("open", (str(path),)))
    assert app._input_files == (path,)


def test_invalid_drop_preserves_selection_and_reports_error(selection, tmp_path):
    app = selection
    valid = tmp_path / "valid.wav"
    invalid = tmp_path / "notes.txt"
    valid.touch()
    invalid.touch()
    drop(app, valid)
    for paths in ((valid, invalid), (tmp_path / "missing.wav",), ()):
        assert drop(app, *paths) == "refuse_drop"
        assert app._input_files == (valid,)
        assert drop_zone(app) == "Droperror.TFrame"
        app._drag_leave(None)  # TkDnD sends leave after a refused drop, too.
        assert drop_zone(app) == "Droperror.TFrame"
    assert app._drop_files(SimpleNamespace(data="{broken")) == "refuse_drop"
    assert "Could not read" in app.drop_hint.cget("text")


def test_drop_folder_and_explicit_file_do_not_duplicate_jobs(selection, tmp_path):
    valid = tmp_path / "clip.wav"
    valid.touch()
    assert drop(selection, tmp_path, valid) == "copy"
    assert selection._input_files == (valid,)


def test_manual_entry_and_browse_replace_dropped_batch(
    selection, tmp_path, monkeypatch
):
    app = selection
    files = [tmp_path / name for name in ("one.wav", "two.mp4")]
    for path in files:
        path.touch()
    drop(app, *files)
    app.input_var.set(str(files[0]))
    assert app._input_files == ()
    # Choosers deliver results through a callback (asynchronously on Linux).
    monkeypatch.setattr("parrotia.app._dialogs.ask_open_files", lambda *a: a[-1]([]))
    app._browse_input()
    assert app.file_entry.get() == str(files[0])  # Cancel preserves selection.
    monkeypatch.setattr(
        "parrotia.app._dialogs.ask_open_files",
        lambda *a: a[-1](list(map(str, files))),
    )
    app._browse_input()
    assert app._input_files == tuple(files)
    monkeypatch.setattr(
        "parrotia.app._dialogs.ask_directory", lambda *a: a[-1](str(tmp_path))
    )
    app._browse_folder()
    assert app._input_files == ()
    assert app.file_entry.get() == str(tmp_path)


def test_drops_are_refused_while_busy_or_closing(selection, tmp_path):
    app = selection
    path = tmp_path / "clip.wav"
    path.touch()
    app._set_running(True)
    assert app.file_entry.instate(("disabled",))
    assert "Transcribing" in app.drop_hint.cget("text")
    assert app._drag_over(None) == "refuse_drop"
    assert drop(app, path) == "refuse_drop"
    assert app._input_files == ()
    app._set_running(False)
    assert app.files_btn.instate(("!disabled",))
    app._closing = True
    try:
        assert app._drag_over(None) == "refuse_drop"
        assert drop(app, path) == "refuse_drop"
    finally:
        app._closing = False


def test_cancellation_restores_drop_target(selection, tmp_path):
    path = tmp_path / "next.wav"
    path.touch()
    selection._set_running(True)
    selection._handle_event(("cancelled",))
    assert not selection._running
    assert selection.file_entry.instate(("!disabled",))
    assert drop(selection, path) == "copy"


def test_progress_shows_download_and_transcription_estimates(app):
    from parrotia._progress import (
        AUDIO_SECONDS,
        BYTES,
        ProgressStats,
        ProgressUpdate,
    )

    def mode() -> str:
        return str(app.progress.cget("mode"))

    app._cancel_event.clear()
    app._set_running(True)
    try:
        now = time.monotonic()
        download = ProgressUpdate(
            0.0,
            "📥 Downloading model 'tiny' — 50% of ~80 MB…",
            ProgressStats(BYTES, 4e7, 8e7, 2e6, 20.0),
        )
        app._handle_event(("progress", 0.0, "", download, now))
        assert mode() == "determinate"
        assert float(app.progress.cget("value")) == pytest.approx(50)
        assert app._status_text.get() == (
            "Downloading model 'tiny' — 50% of ~80 MB… · 2.0 MB/s · 0:20 left"
        )

        loading = ProgressUpdate(0.0, "Loading model 'tiny'…")
        app._handle_event(("progress", 0.0, "", loading, now))
        assert mode() == "indeterminate"

        decoding = ProgressUpdate(
            0.55, "Transcribing…", ProgressStats(AUDIO_SECONDS, 30, 60, 3.0, 10.0)
        )
        # Received 4 s ago: the time left has counted down since.
        app._handle_event(("progress", 0.55, "[1/2] a.wav — ", decoding, now - 4))
        assert mode() == "determinate"
        assert float(app.progress.cget("value")) == pytest.approx(55)
        assert app._status_text.get() == (
            "[1/2] a.wav — Transcribing… · 3.0× real time · 0:06 left"
        )

        app._cancel_transcription()
        app._handle_event(("progress", 0.6, "", decoding, now))
        assert app._status_text.get() == "Cancelling…"
    finally:
        app._handle_event(("cancelled",))
        app._cancel_event.clear()
    assert mode() == "determinate" and app._progress_status is None


def test_text_drag_is_not_accepted_by_native_dispatcher(selection):
    app = selection
    call = app.tk.call
    target = app.preview._w
    source = "parrotia-text-test"
    native_types = call("tkdnd::platform_specific_types", "DND_Text")
    try:
        call("tkdnd::generic::SetDroppedData", "some text")
        call(
            "tkdnd::generic::HandleEnter",
            target,
            source,
            native_types,
            (),
            ("copy",),
            (),
        )
        assert (
            call("tkdnd::generic::HandlePosition", target, source, (), 0, 0)
            == "refuse_drop"
        )
        assert "Release" not in app.drop_hint.cget("text")
        assert app._input_files == ()
    finally:
        call("tkdnd::generic::HandleLeave")


def test_dropped_batch_transcribes_every_file_and_writes_outputs(
    selection, tmp_path, sample_result, monkeypatch
):
    app = selection
    files = [tmp_path / name for name in ("one.wav", "áudio two.mp4")]
    for path in files:
        path.touch()
    engine = Mock(backend="faster-whisper")
    engine.transcribe.return_value = sample_result
    monkeypatch.setattr(app, "_transcriber", engine)
    monkeypatch.setattr("parrotia.app.Transcriber.is_model_cached", lambda *a: True)
    info = Mock()
    monkeypatch.setattr("parrotia.app.messagebox.showinfo", info)
    shown = Mock()
    monkeypatch.setattr("parrotia.app.show_files_later", shown)
    assert drop(app, *files) == "copy"
    app._start_transcription()
    app._worker.join(timeout=5)
    assert not app._worker.is_alive()
    # Process the worker events through the real UI completion path.
    deadline = time.monotonic() + 3
    while app._running and time.monotonic() < deadline:
        app.update()
        time.sleep(0.01)
    assert not app._running
    assert [Path(c.args[0]) for c in engine.transcribe.call_args_list] == files
    assert app._total_jobs == 2
    assert "2/2 files transcribed" in app.status.get()
    for path in files:
        assert path.with_suffix(".txt").read_text(encoding="utf-8").strip()
    # The folder opens with every output selected, instead of a pop-up.
    written, done = shown.call_args.args
    assert {p.with_suffix("") for p in written} == {p.with_suffix("") for p in files}
    assert all(path.is_file() for path in written)
    done(True)
    app._drain_events()
    info.assert_not_called()
    done(False)  # no file manager: list the files as before
    app._drain_events()
    info.assert_called_once()


def test_opening_the_folder_can_be_turned_off(selection, tmp_path, monkeypatch):
    from parrotia import _settings

    app = selection
    info, shown = Mock(), Mock()
    monkeypatch.setattr("parrotia.app.messagebox.showinfo", info)
    monkeypatch.setattr("parrotia.app.show_files_later", shown)
    (checkbox,) = [
        child
        for frame in app.outdir_entry.master.winfo_children()
        for child in frame.winfo_children()
        if child.winfo_name() == "open_folder"
    ]
    assert app.open_folder_var.get() and _settings.get("open_folder")
    saved = [tmp_path / "ok.txt"]
    try:
        checkbox.invoke()
        assert not _settings.get("open_folder")  # remembered for next time
        app._on_batch_done(saved, [], 1)
        app._on_batch_done(saved, [], 2)
        app._on_batch_done(saved, [(Path("bad.wav"), "Unreadable")], 2)
        shown.assert_not_called()
        assert info.call_count == 3
        assert str(saved[0]) in info.call_args_list[0].args[1]
    finally:
        checkbox.invoke()
    assert _settings.get("open_folder")
    app._on_batch_done(saved, [], 1)
    shown.assert_called_once()


def test_failed_files_are_still_reported(selection, tmp_path, monkeypatch):
    info, shown = Mock(), Mock()
    monkeypatch.setattr("parrotia.app.messagebox.showinfo", info)
    monkeypatch.setattr("parrotia.app.show_files_later", shown)
    saved = [tmp_path / "ok.txt"]
    selection._on_batch_done(saved, [(Path("bad.wav"), "Unreadable")], 2)
    shown.assert_called_once_with(saved)
    assert "bad.wav: Unreadable" in info.call_args.args[1]
    shown.reset_mock()
    selection._on_batch_done([], [(Path("bad.wav"), "Unreadable")], 1)
    shown.assert_not_called()


def test_deleted_selected_file_is_revalidated_at_start(
    selection, tmp_path, monkeypatch
):
    path = tmp_path / "removed.wav"
    path.touch()
    drop(selection, path)
    path.unlink()
    warning = Mock()
    monkeypatch.setattr("parrotia.app.messagebox.showwarning", warning)
    selection._start_transcription()
    warning.assert_called_once()
    assert selection._worker is None


def test_native_library_failure_keeps_browse_available(selection, monkeypatch):
    app = selection
    app._dnd_available = False
    monkeypatch.setattr(
        "parrotia.app.TkinterDnD.require",
        Mock(side_effect=RuntimeError("missing tkdnd")),
    )
    try:
        app._setup_drop_target()
        assert not app._dnd_available
        assert "unavailable" in app.drop_hint.cget("text")
        assert app.files_btn.instate(("!disabled",))
        assert app._drop_error == "missing tkdnd"
    finally:
        app._dnd_available = True
        app._drop_error = ""


def test_native_library_failure_reports_underlying_loader_error(selection, monkeypatch):
    from tkinter import TclError

    def missing_library(_root):
        try:
            raise TclError("libXcursor.so.1: cannot open shared object file")
        except TclError as exc:
            raise RuntimeError("Unable to load tkdnd library.") from exc

    app = selection
    app._dnd_available = False
    monkeypatch.setattr("parrotia.app.TkinterDnD.require", missing_library)
    try:
        app._setup_drop_target()
        assert "libXcursor.so.1" in app._drop_error
        assert not app._dnd_available
    finally:
        app._dnd_available = True
        app._drop_error = ""
