"""File managers on every system offer ParrotIA and hand it the selected files."""

from __future__ import annotations

import runpy
import sys
import xml.etree.ElementTree as ET
from configparser import ConfigParser
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from parrotia.transcriber import SUPPORTED_EXTENSIONS

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packaging"))

import filetypes  # noqa: E402
import l10n  # noqa: E402


def _entry(path: Path) -> ConfigParser:
    parser = ConfigParser(interpolation=None, delimiters=("=",))
    parser.optionxform = str
    parser.read(path, encoding="utf-8")
    return parser


def test_every_supported_format_is_declared():
    assert list(filetypes.MIME_TYPES) == SUPPORTED_EXTENSIONS


@pytest.mark.parametrize("path", l10n.DESKTOP_FILES, ids=lambda p: p.name)
def test_linux_desktop_entries_never_outrank_a_media_player(path):
    entry = _entry(path)["Desktop Entry"]
    assert entry["Exec"].endswith(" %F")
    if path == l10n.SNAP_DESKTOP:
        # Snaps cannot install file types, so declaring formats here would
        # take double-click from players the user never set explicitly.
        assert "MimeType" not in entry
    else:
        assert entry["MimeType"] == f"{filetypes.LINUX_MEDIA_TYPE};"


def test_linux_formats_fall_back_to_parrotia():
    text = l10n.MIME_PACKAGE.read_text(encoding="utf-8")
    assert text == filetypes.render_mime_package()
    ns = "{http://www.freedesktop.org/standards/shared-mime-info}"
    parents = {
        kind.attrib["type"]: [p.attrib["type"] for p in kind.iter(f"{ns}sub-class-of")]
        for kind in ET.fromstring(text.encode()).iter(f"{ns}mime-type")
    }
    assert parents.pop(filetypes.LINUX_MEDIA_TYPE) == []
    assert list(parents) == filetypes.linux_mime_types()
    assert all(p == [filetypes.LINUX_MEDIA_TYPE] for p in parents.values())


def test_dolphin_action_uses_the_one_click_queue():
    assert l10n.SERVICE_MENU.read_text(encoding="utf-8") == l10n.render_service_menu()
    menu = _entry(l10n.SERVICE_MENU)
    declared = menu["Desktop Entry"]["MimeType"].rstrip(";").split(";")
    assert declared == filetypes.linux_mime_types()
    action = menu["Desktop Action transcribe"]
    assert action["Exec"] == "/opt/parrotia/parrotia-gui --shell %F"
    assert action["Name[pt]"] == "Transcrever com o Parrot"


def test_linux_packages_install_the_file_manager_files(tmp_path):
    build = runpy.run_path(str(ROOT / "packaging/linux/build.py"))
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    build["stage_package"](bundle, tmp_path / "stage")
    installed = tmp_path / "stage/usr/share/kio/servicemenus/parrotia.desktop"
    assert installed.read_bytes() == l10n.SERVICE_MENU.read_bytes()
    installed = tmp_path / "stage/usr/share/mime/packages/parrotia.xml"
    assert installed.read_bytes() == l10n.MIME_PACKAGE.read_bytes()


def test_macos_never_becomes_the_default_app():
    (kind,) = filetypes.macos_document_types()
    assert [f".{name}" for name in kind["CFBundleTypeExtensions"]] == (
        SUPPORTED_EXTENSIONS
    )
    assert kind["LSHandlerRank"] == "Alternate"


def test_store_package_opens_a_selection_in_one_process():
    msix = runpy.run_path(str(ROOT / "packaging/windows/msix.py"))
    root = ET.fromstring(
        msix["render_manifest"]("IgorBispo.ParrotIA", "CN=Test", "Igor", "1.5.3")
    )
    uap = "{http://schemas.microsoft.com/appx/manifest/uap/windows10}"
    (association,) = root.iter(
        "{http://schemas.microsoft.com/appx/manifest/uap/windows10/3}FileTypeAssociation"
    )
    assert association.attrib["MultiSelectModel"] == "Player"
    assert [e.text for e in association.iter(f"{uap}FileType")] == SUPPORTED_EXTENSIONS


def test_command_line_files_are_selected_before_the_window_runs():
    from parrotia import app

    window = Mock()
    with patch.object(app, "TranscriberApp", return_value=window):
        app.main(["/media/a b.mp3", "-psn_0_1", "/media/vídeo.mp4"])
    assert [call[0] for call in window.method_calls] == ["open_files", "mainloop"]
    window.open_files.assert_called_once_with(["/media/a b.mp3", "/media/vídeo.mp4"])
