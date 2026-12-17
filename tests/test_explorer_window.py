"""Build the Explorer progress window with a real Tk display."""

from __future__ import annotations

import subprocess
import sys
from unittest.mock import Mock

import pytest

try:
    probe = subprocess.run(
        [sys.executable, "-c", "import tkinter as tk; r = tk.Tk(); r.destroy()"],
        capture_output=True,
        timeout=20,
    )
    has_display = probe.returncode == 0
except (OSError, subprocess.TimeoutExpired):
    has_display = False

pytestmark = pytest.mark.skipif(not has_display, reason="No display available")


def test_window_uses_native_widgets_and_reports_completion():
    from tkinter import Canvas

    from parrotia.explorer import _make_window

    requests = Mock()
    requests.take.return_value = []
    window = _make_window(requests)
    try:
        window.withdraw()
        window._poll()
        window.update_idletasks()
        assert "Done" in window.status.cget("text")
        assert str(window.button.cget("style")) == "Primary.TButton"
        stack = list(window.winfo_children())
        while stack:
            widget = stack.pop()
            assert not isinstance(widget, Canvas), widget
            stack.extend(widget.winfo_children())
    finally:
        window.destroy()


@pytest.mark.parametrize(
    "cancelled,enabled", [(False, True), (True, True), (False, False)]
)
def test_saved_files_are_shown_once_when_the_queue_finishes(
    monkeypatch, cancelled, enabled
):
    from parrotia.explorer import _make_window

    shown = Mock()
    monkeypatch.setattr("parrotia.explorer.show_files_later", shown)
    monkeypatch.setattr("parrotia.explorer._settings.get", lambda name: enabled)
    requests = Mock()
    requests.take.return_value = []
    window = _make_window(requests)
    try:
        window.withdraw()
        for name in ("one.txt", "two.txt"):
            window.events.put(("saved", name))
        if cancelled:
            window.cancel.set()
        window._poll()
        window._poll()
        if cancelled or not enabled:
            shown.assert_not_called()
        else:
            shown.assert_called_once_with(["one.txt", "two.txt"])
    finally:
        window.destroy()
