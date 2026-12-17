"""Preferences survive restarts and can never stop the app from opening."""

from __future__ import annotations

from pathlib import Path

import pytest

from parrotia import _settings


@pytest.fixture
def path(tmp_path, monkeypatch):
    path = tmp_path / "parrotia" / "settings.json"
    monkeypatch.setattr(_settings, "settings_path", lambda: path)
    return path


def test_choice_is_remembered(path):
    assert _settings.get("open_folder") is True
    _settings.save("open_folder", False)
    assert _settings.get("open_folder") is False
    _settings.save("open_folder", True)
    assert _settings.get("open_folder") is True
    assert [p.name for p in path.parent.iterdir()] == ["settings.json"]


@pytest.mark.parametrize(
    "text", ["", "{broken", "[]", '{"open_folder": "no"}', "\\xff"]
)
def test_damaged_file_means_defaults_and_can_be_replaced(path, text):
    path.parent.mkdir()
    path.write_bytes(text.encode("latin-1"))
    assert _settings.get("open_folder") is True
    _settings.save("open_folder", False)
    assert _settings.get("open_folder") is False


def test_settings_from_other_versions_are_kept(path):
    path.parent.mkdir()
    path.write_text('{"future": 3}', encoding="utf-8")
    _settings.save("open_folder", False)
    assert '"future": 3' in path.read_text(encoding="utf-8")


def test_unwritable_folder_is_ignored(path):
    path.parent.write_text("a file, not a folder", encoding="utf-8")
    _settings.save("open_folder", False)
    assert _settings.get("open_folder") is True


@pytest.mark.parametrize(
    "platform,variable,expected",
    [
        ("linux", "XDG_CONFIG_HOME", "parrotia"),
        ("win32", "LOCALAPPDATA", "ParrotIA"),
    ],
)
def test_location_follows_the_system(
    tmp_path, monkeypatch, platform, variable, expected
):
    # The autouse fixture replaces settings_path, so load a pristine copy.
    import importlib.util

    spec = importlib.util.spec_from_file_location("_pristine", _settings.__file__)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module.sys, "platform", platform)
    monkeypatch.setenv(variable, str(tmp_path))
    assert module.settings_path() == Path(tmp_path) / expected / "settings.json"
