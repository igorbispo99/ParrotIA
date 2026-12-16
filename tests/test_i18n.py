"""Tests for UI translation: detection, catalogs and generated packaging files."""

from __future__ import annotations

import ast
import importlib
import importlib.util
import re
import sys
from pathlib import Path

import pytest

from parrotia import i18n
from parrotia.locales._keys import KEYS, PACKAGING_KEYS, UI_KEYS

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src/parrotia"
TRANSLATED = [c for c in i18n.UI_LANGUAGES if c != "en"]
PLACEHOLDER = re.compile(r"\{\w+\}|%n|\n")


def _l10n():
    spec = importlib.util.spec_from_file_location("l10n", ROOT / "packaging/l10n.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["l10n"] = module
    spec.loader.exec_module(module)
    return module


class TestDetection:
    @pytest.mark.parametrize(
        "tag, code",
        [
            ("pt_BR.UTF-8", "pt"),
            ("zh-Hans-CN", "zh"),
            ("de_DE@euro", "de"),
            ("iw", "he"),
            ("C", None),
            ("POSIX", None),
            ("", None),
        ],
    )
    def test_normalize(self, tag, code):
        assert i18n.normalize(tag) == code

    def test_override_wins(self):
        env = {"PARROTIA_LANG": "ja", "LANG": "fr_FR.UTF-8"}
        assert i18n.detect_language(env) == "ja"

    def test_language_list_priority(self):
        # First *supported* language in the user's list is used.
        env = {"LANGUAGE": "xx:es:fr"}
        assert i18n.detect_language(env) == "es"

    def test_lang_variable_and_fallback(self):
        assert i18n.detect_language({"LANG": "pt_BR.UTF-8"}) == "pt"
        assert i18n.detect_language({"LANG": "C"}) == "en"
        assert i18n.detect_language({"LANG": "sw_KE.UTF-8"}) == "en"

    def test_english_before_translation_stops_search(self):
        assert i18n.detect_language({"LANGUAGE": "en:pt"}) == "en"


class TestTranslate:
    def test_translates_and_formats(self):
        i18n.set_language("pt")
        assert i18n.t("Cancel") != "Cancel"
        text = i18n.t("Starting… ({count} files)", count=3)
        assert "3" in text and "{count}" not in text

    def test_unknown_text_falls_back_to_english(self):
        i18n.set_language("pt")
        assert i18n.t("Not in any catalog {x}", x=1) == "Not in any catalog 1"

    def test_broken_translation_never_raises(self, monkeypatch):
        i18n.set_language("pt")
        monkeypatch.setitem(i18n._catalog, "Saved: {path}", "Salvo: {wrong}")
        assert i18n.t("Saved: {path}", path="a.txt") == "Saved: a.txt"

    def test_language_labels_are_native(self):
        assert i18n.language_label("de") == "Deutsch"
        assert i18n.language_label(None) == i18n.t("Auto detect")


class TestCatalogs:
    def test_every_source_string_is_listed(self):
        used = set()
        for file in SRC.glob("*.py"):
            for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
                if (
                    isinstance(node, ast.Call)
                    and getattr(node.func, "id", None) == "t"
                    and node.args
                    and isinstance(node.args[0], ast.Constant)
                ):
                    used.add(node.args[0].value)
        assert used <= set(UI_KEYS), sorted(used - set(UI_KEYS))

    @pytest.mark.parametrize("code", TRANSLATED)
    def test_catalog_is_complete_and_consistent(self, code):
        messages = importlib.import_module(f"parrotia.locales.{code}").MESSAGES
        assert set(messages) == set(KEYS)
        for key, value in messages.items():
            assert value.strip(), (code, key)
            assert sorted(PLACEHOLDER.findall(value)) == sorted(
                PLACEHOLDER.findall(key)
            ), (code, key)

    def test_whisper_languages_have_labels(self):
        from parrotia import LANGUAGES

        for code in filter(None, LANGUAGES.values()):
            assert code in i18n.NATIVE_NAMES


class TestPackagingFiles:
    def test_linux_files_are_up_to_date(self):
        l10n = _l10n()
        for path in l10n.DESKTOP_FILES:
            text = path.read_text(encoding="utf-8")
            assert l10n.localize_desktop(text) == text, f"run packaging/l10n.py ({path.name})"
        text = l10n.METAINFO.read_text(encoding="utf-8")
        assert l10n.localize_metainfo(text) == text, "run packaging/l10n.py"

    def test_metainfo_is_valid_xml_with_every_language(self):
        import xml.etree.ElementTree as ET

        l10n = _l10n()
        root = ET.parse(l10n.METAINFO).getroot()
        xml_lang = "{http://www.w3.org/XML/1998/namespace}lang"
        langs = {e.get(xml_lang) for e in root.iter("summary") if e.get(xml_lang)}
        assert langs == set(l10n.TRANSLATED)

    def test_inno_languages_define_every_message(self):
        text = _l10n().render_inno_languages()
        for code in ("en", "pt", "ja"):
            assert f"{code}.TaskExplorer=" in text and f"{code}.ExplorerVerb=" in text
        assert "\n" not in "".join(
            line for line in text.splitlines() if line.startswith("pt.Welcome")
        )

    def test_shell_titles_cover_every_language(self):
        titles = _l10n().render_shell_titles()
        for code in i18n.UI_LANGUAGES:
            assert f'L"{code}"' in titles


class TestStoreListings:
    def test_english_matches_the_hand_written_listing(self):
        l10n = _l10n()
        doc = (ROOT / "docs/microsoft-store-listing.md").read_text(encoding="utf-8")
        texts = l10n.store_texts("en")
        assert texts["short"] in doc
        for paragraph in texts["description"] + texts["features"]:
            assert paragraph in doc
        assert ", ".join(texts["keywords"]) == (
            "transcription, speech to text, whisper, subtitles, srt, offline, audio to text"
        )

    @pytest.mark.parametrize("code", i18n.UI_LANGUAGES)
    def test_limits(self, code):
        l10n = _l10n()
        texts = l10n.store_texts(code)
        assert len(texts["short"]) <= l10n.SHORT_DESCRIPTION_LIMIT
        assert all(len(f) <= l10n.FEATURE_LIMIT for f in texts["features"])
        assert len(texts["keywords"]) == l10n.KEYWORD_LIMIT
        assert "http" not in " ".join(texts["description"])  # links have own fields

    def test_listing_files_are_up_to_date(self):
        l10n = _l10n()
        for code, tag in l10n.STORE_LANGUAGES.items():
            path = l10n.STORE_DIR / f"{tag}.md"
            assert path.read_text(encoding="utf-8") == l10n.render_store_listing(code), (
                "run packaging/l10n.py"
            )
