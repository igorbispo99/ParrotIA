"""Finished transcripts are selected in the file manager of each system."""

from __future__ import annotations

import sys
import threading
from unittest.mock import Mock, patch

import pytest

from parrotia import _reveal


@pytest.fixture
def files(tmp_path):
    paths = [tmp_path / name for name in ("reunião 1.txt", "a & b.srt")]
    for path in paths:
        path.touch()
    return paths


def test_groups_existing_files_and_limits_windows(tmp_path):
    paths = []
    for folder in range(_reveal.MAX_FOLDERS + 2):
        path = tmp_path / str(folder) / "talk.txt"
        path.parent.mkdir()
        path.touch()
        paths.append(path)
    folders = _reveal._by_folder([paths[0], tmp_path / "gone.txt", *paths])
    assert list(folders) == [p.parent for p in paths[: _reveal.MAX_FOLDERS]]
    assert folders[paths[0].parent] == [paths[0]]


def test_missing_files_open_nothing(tmp_path):
    with patch.object(_reveal, "_linux") as linux, patch.object(_reveal, "_run") as run:
        assert not _reveal.show_files([tmp_path / "gone.txt"])
        assert not _reveal.show_files([])
    linux.assert_not_called()
    run.assert_not_called()


def test_macos_reveals_every_file(files, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    with patch.object(_reveal, "_run", return_value=True) as run:
        assert _reveal.show_files(files)
    run.assert_called_once_with(["open", "-R", *map(str, files)])


def test_failures_are_reported_not_raised(files, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    with patch.object(_reveal, "_run", side_effect=OSError("no open")):
        assert not _reveal.show_files(files)


def test_later_runs_off_the_calling_thread(files):
    finished = threading.Event()
    seen = []

    def show(paths):
        seen.append((paths, threading.current_thread()))
        return True

    def done(shown):
        seen.append(shown)
        finished.set()

    with patch.object(_reveal, "show_files", side_effect=show):
        _reveal.show_files_later(files, done)
        assert finished.wait(5)
    (paths, thread), shown = seen
    assert paths == files and shown is True
    assert thread is not threading.current_thread()


@pytest.mark.skipif(sys.platform != "linux", reason="D-Bus file managers")
@pytest.mark.parametrize(
    "failures,used,opened",
    [
        ({}, ["_file_manager"], True),
        ({"_file_manager": "denied"}, ["_file_manager", "_portal"], True),
        (
            {"_file_manager": "denied", "_portal": "denied"},
            ["_file_manager", "_portal", "_open_folder"],
            True,
        ),
        # A slow file manager may still open: never risk a second window.
        ({"_file_manager": "slow"}, ["_file_manager"], False),
    ],
)
def test_linux_fallback_order(files, monkeypatch, failures, used, opened):
    pytest.importorskip("jeepney")
    from jeepney.wrappers import DBusErrorResponse

    calls = []

    def method(name):
        def call(*_args):
            calls.append(name)
            if failures.get(name) == "denied":
                raise DBusErrorResponse(Mock(body=("denied",)))
            if failures.get(name) == "slow":
                raise TimeoutError
            return True

        return call

    for name in ("_file_manager", "_portal", "_open_folder"):
        monkeypatch.setattr(_reveal, name, method(name))
    with patch("jeepney.io.blocking.open_dbus_connection"):
        assert _reveal.show_files(files) is opened
    assert calls == used


@pytest.mark.skipif(sys.platform != "linux", reason="D-Bus file managers")
@pytest.mark.parametrize("several", [False, True])
def test_one_window_per_folder(files, several):
    """GNOME Files opens a window per file, so it must get one file per folder."""
    folders = _reveal._by_folder(files)
    with (
        patch.object(_reveal, "_selects_several", return_value=several),
        patch.object(_reveal, "_call") as call,
    ):
        _reveal._file_manager(Mock(), folders)
    uris, _startup_id = call.call_args.args[-1]
    assert uris == [path.as_uri() for path in (files if several else files[:1])]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows shell item IDs")
def test_windows_resolves_every_item(files):
    calls = []

    def open_folder(parent, count, children, flags):
        calls.append((bool(parent), count, all(children), flags))
        return 0

    assert _reveal._windows(_reveal._by_folder(files), open_folder)
    assert calls == [(True, 2, True, 0)]
