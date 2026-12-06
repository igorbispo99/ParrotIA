"""Selection validation is shared by dropping, browsing and typed paths."""

from pathlib import Path

import pytest

from parrotia._inputs import resolve_inputs
from parrotia.transcriber import SUPPORTED_EXTENSIONS


@pytest.mark.parametrize("extension", SUPPORTED_EXTENSIONS)
def test_all_supported_media_extensions(tmp_path, extension):
    path = tmp_path / ("recording" + extension.upper())
    path.touch()
    assert resolve_inputs([path]) == [path]


def test_mixed_folders_and_files_keep_order_and_deduplicate(tmp_path):
    folder = tmp_path / "áudio {batch}"
    folder.mkdir()
    first = folder / "01 first.wav"
    second = folder / "02 second.MP4"
    for path in (first, second, folder / "ignored.txt"):
        path.touch()
    nested = folder / "nested"
    nested.mkdir()
    (nested / "skip.mp3").touch()
    assert resolve_inputs([second, folder, first, second]) == [second, first]


@pytest.mark.parametrize("case", ["empty", "missing", "unsupported", "empty_folder"])
def test_invalid_selection_is_rejected(tmp_path, case):
    valid = tmp_path / "ok.wav"
    valid.touch()
    invalid = tmp_path / "missing.wav"
    if case == "unsupported":
        invalid = tmp_path / "notes.txt"
        invalid.touch()
    elif case == "empty_folder":
        invalid = tmp_path / "empty"
        invalid.mkdir()
    with pytest.raises(ValueError):
        resolve_inputs([] if case == "empty" else [valid, invalid])


def test_relative_and_home_paths(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    audio = tmp_path / "talk.wav"
    audio.touch()
    assert resolve_inputs([Path("talk.wav"), Path("~/talk.wav")]) == [audio]
