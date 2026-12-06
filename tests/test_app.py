"""Exercise GUI construction and keyboard navigation with a real Tk display."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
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

if display_error is not None and os.getenv("PARROTIA_REQUIRE_GUI_TESTS") == "1":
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
            "snap/gui/parrotia.desktop",
            "packaging/linux/parrotia.desktop",
            "packaging/linux/io.github.igorbispo99.ParrotIA.desktop",
        ):
            desktop = ConfigParser(interpolation=None)
            desktop.read(root / relative)
            assert app.winfo_class() == desktop["Desktop Entry"]["StartupWMClass"]

    def test_window_title(self, app):
        assert "ParrotIA" in app.title()

    def test_transcriber_exists(self, app):
        from parrotia.transcriber import Transcriber

        assert isinstance(app._transcriber, Transcriber)

    def test_cancel_event_created(self, app):
        assert isinstance(app._cancel_event, threading.Event)
        assert not app._cancel_event.is_set()

    def test_result_initially_none(self, app):
        assert app._result is None


class TestAppWidgets:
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
