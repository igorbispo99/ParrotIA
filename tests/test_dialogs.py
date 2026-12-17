"""Native file choosers: desktop portal first, then helpers, then Tk."""

from __future__ import annotations

import threading
from unittest.mock import Mock

import pytest

from parrotia import _dialogs


class FakeWindow:
    """Runs ``after`` callbacks when ``pump`` is called, like Tk's loop."""

    def __init__(self):
        self.pending = []
        self.tk = Mock()
        self.tk.call.return_value = ""  # not X11: no parent window handle

    def after(self, _ms, callback):
        self.pending.append(callback)

    def pump(self):
        while self.pending:
            self.pending.pop(0)()


@pytest.fixture()
def linux(monkeypatch):
    monkeypatch.setattr(_dialogs.sys, "platform", "linux")
    monkeypatch.delenv("PARROTIA_TK_DIALOGS", raising=False)


def run(window, desktop_result=None, *, desktop_error=None, helper_error=None):
    tk_dialog = Mock(return_value=["tk.wav"])
    callback = Mock()

    def portal(*_args, **_kwargs):
        if desktop_error:
            raise desktop_error
        return desktop_result

    def helper(*_args, **_kwargs):
        raise helper_error or _dialogs.Unavailable("no helper")

    _dialogs._portal, saved_portal = portal, _dialogs._portal
    _dialogs._helper, saved_helper = helper, _dialogs._helper
    try:
        _dialogs._run(window, "Title", (), False, tk_dialog, callback)
        for thread in threading.enumerate():
            if thread.name == "ParrotIA dialog":
                thread.join(5)
        window.pump()
    finally:
        _dialogs._portal, _dialogs._helper = saved_portal, saved_helper
    return tk_dialog, callback


def test_portal_selection_is_delivered_on_the_tk_thread(linux):
    window = FakeWindow()
    tk_dialog, callback = run(window, ["/music/a.mp3", "/music/b.wav"])
    callback.assert_called_once_with(["/music/a.mp3", "/music/b.wav"])
    tk_dialog.assert_not_called()


def test_cancelled_desktop_dialog_does_not_open_another(linux):
    tk_dialog, callback = run(FakeWindow(), [])
    callback.assert_called_once_with([])
    tk_dialog.assert_not_called()


def test_missing_portal_and_helpers_fall_back_to_tk(linux):
    tk_dialog, callback = run(
        FakeWindow(), desktop_error=_dialogs.Unavailable("no portal")
    )
    tk_dialog.assert_called_once_with()
    callback.assert_called_once_with(["tk.wav"])


def test_unexpected_desktop_error_still_shows_a_dialog(linux):
    tk_dialog, callback = run(FakeWindow(), desktop_error=OSError("bus closed"))
    tk_dialog.assert_called_once_with()
    callback.assert_called_once_with(["tk.wav"])


def test_other_platforms_use_tk_native_dialogs(monkeypatch):
    monkeypatch.setattr(_dialogs.sys, "platform", "win32")
    callback = Mock()
    tk_dialog = Mock(return_value=["C:/a.mp3"])
    _dialogs._run(FakeWindow(), "Title", (), False, tk_dialog, callback)
    callback.assert_called_once_with(["C:/a.mp3"])


def test_one_dialog_at_a_time(linux):
    assert _dialogs._busy.acquire(blocking=False)
    try:
        callback = Mock()
        _dialogs._run(FakeWindow(), "Title", (), False, Mock(), callback)
        callback.assert_not_called()
    finally:
        _dialogs._busy.release()


def test_ask_directory_reports_one_path_or_none(monkeypatch):
    monkeypatch.setattr(_dialogs.sys, "platform", "darwin")
    monkeypatch.setattr(_dialogs.filedialog, "askdirectory", lambda **kw: "/out")
    chosen = Mock()
    _dialogs.ask_directory(FakeWindow(), "Folder", chosen)
    chosen.assert_called_once_with("/out")
    monkeypatch.setattr(_dialogs.filedialog, "askdirectory", lambda **kw: "")
    chosen.reset_mock()
    _dialogs.ask_directory(FakeWindow(), "Folder", chosen)
    chosen.assert_called_once_with(None)


def test_filters_accept_upper_case_extensions():
    filters = _dialogs._filters([("Audio", "*.mp3 *.wav"), ("All files", "*.*")])
    assert filters == [
        ("Audio", [(0, "*.mp3"), (0, "*.MP3"), (0, "*.wav"), (0, "*.WAV")]),
        ("All files", [(0, "*")]),
    ]


def test_portal_uris_become_paths():
    assert _dialogs._uri_path("file:///home/me/caf%C3%A9%20one.mp3") == (
        "/home/me/café one.mp3"
    )
    assert _dialogs._uri_path("https://example.com/a.mp3") == ""


def test_helper_programs_are_not_tried_inside_a_snap(monkeypatch):
    monkeypatch.setenv("SNAP", "/snap/parrotia/1")
    with pytest.raises(_dialogs.Unavailable):
        _dialogs._helper("Title", (), directory=False)


def test_zenity_and_kdialog_commands_never_use_a_shell():
    zenity = _dialogs._zenity("zenity", "Pick", [("Audio", "*.mp3")], False)
    assert zenity[:3] == ["zenity", "--file-selection", "--title=Pick"]
    assert "--file-filter=Audio | *.mp3 *.MP3" in zenity
    assert "--directory" in _dialogs._zenity("zenity", "Pick", (), True)
    kdialog = _dialogs._kdialog("kdialog", "Pick", [("Audio", "*.mp3")], False)
    assert kdialog[3:6] == ["--getopenfilename", ".", "*.mp3 *.MP3|Audio"]
