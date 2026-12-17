"""Localized store, installer and desktop metadata, from the UI catalogs.

The app's own text lives in ``src/parrotia/locales``. The files that stores and
operating systems read *before* the app runs (desktop entries, AppStream
metadata, the Inno Setup installer, the MSIX package, the Store listing) are
generated from those same catalogs so every surface speaks the same language.

Refresh the committed Linux files after changing a catalog::

    python packaging/l10n.py
"""

from __future__ import annotations

import importlib
import re
import sys
from pathlib import Path
from typing import Dict, List
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

sys.path.insert(0, str(ROOT / "packaging"))

import filetypes  # noqa: E402
from parrotia.i18n import UI_LANGUAGES  # noqa: E402

LINUX = ROOT / "packaging/linux"
SNAP_DESKTOP = ROOT / "snap/gui/parrotia.desktop"
DESKTOP_FILES = (
    LINUX / "io.github.igorbispo99.ParrotIA.desktop",
    LINUX / "parrotia.desktop",
    SNAP_DESKTOP,
)
SERVICE_MENU = LINUX / "parrotia-servicemenu.desktop"
MIME_PACKAGE = LINUX / "parrotia-mime.xml"
METAINFO = LINUX / "io.github.igorbispo99.ParrotIA.metainfo.xml"

TRANSLATED = tuple(code for code in UI_LANGUAGES if code != "en")

SUMMARY = "Transcribe audio and video privately on your computer"
GENERIC_NAME = "Transcriber"
KEYWORDS = "transcription;subtitles;captions;speech;whisper;audio;video;"
DESCRIPTION_INTRO = (
    "ParrotIA turns speech in audio and video files into text and subtitles "
    "using OpenAI's Whisper speech recognition models. Transcription runs "
    "entirely on your computer: your recordings are never uploaded."
)
FEATURES_HEADING = "Features:"
FEATURES = (
    "Transcribe single files or whole folders in one batch",
    "Drag and drop multiple audio/video files or folders into the window",
    "Save as plain text, Markdown, SRT or WebVTT subtitles, or JSON",
    "Automatic language detection, or choose from many languages",
    "Several model sizes, from fast to most accurate",
    "Voice activity detection skips silence",
    "Command-line tool for scripting and batch jobs",
)
DESCRIPTION_OUTRO = (
    "Speech models are downloaded once, on first use, from Hugging Face and "
    "stored in your user data folder. After that, ParrotIA works offline."
)
SCREENSHOT_CAPTION = "Choosing files, model and output formats"
VERB_TITLE = "Transcribe on Parrot"


def catalog(code: str) -> Dict[str, str]:
    if code == "en":
        return {}
    return importlib.import_module(f"parrotia.locales.{code}").MESSAGES


def tr(code: str, message: str) -> str:
    return catalog(code).get(message, message)


# ------------------------------------------------------------ desktop entries
def localize_desktop(text: str) -> str:
    """Return a desktop entry with current file types and per-language text."""
    keys = {"Comment": SUMMARY, "GenericName": GENERIC_NAME, "Keywords": KEYWORDS}
    lines = [
        line
        for line in text.splitlines()
        if not re.match(r"[A-Za-z]+\[[^\]]+\]=", line)
    ]
    out: List[str] = []
    for line in lines:
        field = line.split("=", 1)[0]
        if field == "MimeType":
            line = f"MimeType={filetypes.LINUX_MEDIA_TYPE};"
        out.append(line)
        if field in keys:
            for code in TRANSLATED:
                out.append(f"{field}[{code}]={tr(code, keys[field])}")
    return "\n".join(out) + "\n"


def render_service_menu() -> str:
    """Dolphin's right-click entry, for the DEB and RPM packages."""
    names = "".join(f"Name[{code}]={tr(code, VERB_TITLE)}\n" for code in TRANSLATED)
    return (
        "[Desktop Entry]\n"
        "Type=Service\n"
        "X-KDE-ServiceTypes=KonqPopupMenu/Plugin\n"
        "X-KDE-Priority=TopLevel\n"
        f"MimeType={';'.join(filetypes.linux_mime_types())};\n"
        "Actions=transcribe;\n"
        "\n"
        "[Desktop Action transcribe]\n"
        f"Name={VERB_TITLE}\n{names}"
        "Icon=parrotia\n"
        "Exec=/opt/parrotia/parrotia-gui --shell %F\n"
    )


# ---------------------------------------------------------------- AppStream
def _xml(code: str, tag: str, message: str, indent: str) -> str:
    return f'{indent}<{tag} xml:lang="{code}">{escape(tr(code, message))}</{tag}>\n'


def _with_translations(tag: str, message: str, indent: str) -> str:
    """The English element followed by one ``xml:lang`` sibling per language."""
    text = f"{indent}<{tag}>{escape(message)}</{tag}>\n"
    return text + "".join(_xml(code, tag, message, indent) for code in TRANSLATED)


def localize_metainfo(text: str) -> str:
    # Drop earlier translations so the result is regenerated, not appended to.
    text = re.sub(
        r'^[ \t]*<[a-z]+ xml:lang="[^"]+">.*</[a-z]+>\n', "", text, flags=re.M
    )

    summary = re.search(r"^( *)<summary>.*</summary>\n", text, flags=re.M)
    assert summary, "metainfo has no <summary>"
    text = text.replace(
        summary.group(0), _with_translations("summary", SUMMARY, summary.group(1))
    )

    caption = re.search(r"^( *)<caption>.*</caption>\n", text, flags=re.M)
    assert caption, "metainfo has no screenshot <caption>"
    text = text.replace(
        caption.group(0),
        _with_translations("caption", SCREENSHOT_CAPTION, caption.group(1)),
    )

    pad = "    "
    items = "".join(_with_translations("li", item, pad * 3) for item in FEATURES)
    description = (
        f"{pad}<description>\n"
        + _with_translations("p", DESCRIPTION_INTRO, pad * 2)
        + _with_translations("p", FEATURES_HEADING, pad * 2)
        + f"{pad * 2}<ul>\n{items}{pad * 2}</ul>\n"
        + _with_translations("p", DESCRIPTION_OUTRO, pad * 2)
        + f"{pad}</description>\n"
    )
    # The first <description> is the component's; release notes come later.
    text, count = re.subn(
        r"^ {2}<description>.*?^ {2}</description>\n",
        lambda _: description.replace(pad, "  "),
        text,
        count=1,
        flags=re.M | re.S,
    )
    assert count == 1, "metainfo has no component <description>"
    return text


# -------------------------------------------------------------- Inno Setup
# Official Inno Setup 6 language files. A language is used only when this
# Inno Setup install ships its file, so older compilers still build.
INNO_LANGUAGES = {
    "es": "Spanish",
    "pt": "BrazilianPortuguese",
    "fr": "French",
    "de": "German",
    "it": "Italian",
    "ru": "Russian",
    "uk": "Ukrainian",
    "pl": "Polish",
    "tr": "Turkish",
    "ja": "Japanese",
    "ko": "Korean",
}


def inno_text(code: str, message: str) -> str:
    return tr(code, message).replace("\n", "%n")


def render_inno_languages() -> str:
    """An Inno Setup include with the wizard languages and installer strings.

    Setup picks the user's Windows display language automatically and shows
    the language dialog only when none matches (``ShowLanguageDialog=auto``).
    """
    strings = (
        ("TaskDesktopIcon", "Create a &desktop shortcut"),
        ("TaskShortcutsGroup", "Shortcuts:"),
        ("TaskExplorer", "Add &Transcribe on Parrot to audio/video right-click menus"),
        ("TaskExplorerGroup", "File Explorer:"),
        ("RunOpenApp", "Open ParrotIA"),
        ("ExplorerVerb", VERB_TITLE),
    )
    welcome = (
        "Transcribe audio and video privately on your PC.%n%nSetup includes Python "
        "and all required libraries. No separate Python or FFmpeg installation is "
        "needed.%n%nModels download on first use and are cached for offline "
        "transcription."
    )
    out = [
        "; Generated by packaging/l10n.py from src/parrotia/locales. Do not edit.",
        "[Languages]",
        'Name: "en"; MessagesFile: "compiler:Default.isl"',
    ]
    for code, isl in INNO_LANGUAGES.items():
        out += [
            f'#if FileExists(CompilerPath + "Languages\\{isl}.isl")',
            f'Name: "{code}"; MessagesFile: "compiler:Languages\\{isl}.isl"',
            "#endif",
        ]
    out += ["", "[Messages]", f"en.WelcomeLabel2={welcome}"]
    custom = ["", "[CustomMessages]"]
    custom += [f"en.{name}={message}" for name, message in strings]
    for code, isl in INNO_LANGUAGES.items():
        out += [
            f'#if FileExists(CompilerPath + "Languages\\{isl}.isl")',
            f"{code}.WelcomeLabel2={inno_text(code, welcome)}",
            "#endif",
        ]
        custom += [f'#if FileExists(CompilerPath + "Languages\\{isl}.isl")']
        custom += [f"{code}.{name}={inno_text(code, m)}" for name, m in strings]
        custom += ["#endif"]
    return "\n".join(out + custom) + "\n"


# -------------------------------------------------------------------- MSIX
# Windows language tags for the package's <Resource> list and resource folders.
MSIX_LANGUAGES = {
    "en": "en-US", "es": "es", "pt": "pt-BR", "fr": "fr", "de": "de", "it": "it",
    "ru": "ru", "uk": "uk", "pl": "pl", "tr": "tr", "zh": "zh-Hans", "ja": "ja",
    "ko": "ko", "hi": "hi", "id": "id",
}  # fmt: skip


def render_resources_xml() -> str:
    """``<Resource>`` entries: the Store lists the package's supported languages."""
    return "\n".join(
        f'    <Resource Language="{tag.lower()}" />' for tag in MSIX_LANGUAGES.values()
    )


# ------------------------------------------------------ Microsoft Store listing
STORE_DIR = ROOT / "packaging/windows/store/listings"
# Partner Center listing language for each UI language.
STORE_LANGUAGES = {
    "en": "en-us", "es": "es-es", "pt": "pt-br", "fr": "fr-fr", "de": "de-de",
    "it": "it-it", "ru": "ru-ru", "uk": "uk-ua", "pl": "pl-pl", "tr": "tr-tr",
    "zh": "zh-cn", "ja": "ja-jp", "ko": "ko-kr", "hi": "hi-in", "id": "id-id",
}  # fmt: skip
SHORT_DESCRIPTION_LIMIT = 1000
SEARCH_TERM_LIMIT = 7


def store_texts(code: str) -> Dict[str, object]:
    """The Partner Center fields for one language (English source for ``en``)."""
    from parrotia.locales._keys import STORE_KEYS

    texts = [tr(code, key) for key in STORE_KEYS]
    return {
        "short": texts[0],
        "download_note": texts[1],
        "intro": texts[2],
        "bullets": texts[3:9],
        "outro": texts[9],
        "terms": [term.strip() for term in texts[10].split(",")],
    }


def render_store_listing(code: str) -> str:
    """Markdown with ready-to-paste values for one Partner Center language."""
    t = store_texts(code)
    bullets = "\n".join(f"- {b}" for b in t["bullets"])
    terms = ", ".join(f"`{x}`" for x in t["terms"])
    return (
        f"# Microsoft Store listing: ParrotIA ({STORE_LANGUAGES[code]})\n\n"
        "Generated by `packaging/l10n.py` from `src/parrotia/locales`; edit the "
        "catalog, not this file. Paste each block into the matching Partner "
        "Center field of this listing language. The other fields (license "
        "terms, certification notes, images) are in [../listing.md](../listing.md).\n\n"
        "## Description\n\n```text\n"
        f"{t['download_note']}\n\n{t['intro']}\n\n{bullets}\n\n{t['outro']}\n```\n\n"
        f"## Short description\n\n```text\n{t['short']}\n```\n\n"
        f"## Search terms (up to 7)\n\n{terms}\n"
    )


def refresh_store_listings() -> List[Path]:
    STORE_DIR.mkdir(parents=True, exist_ok=True)
    changed = []
    for code, tag in STORE_LANGUAGES.items():
        path = STORE_DIR / f"{tag}.md"
        text = render_store_listing(code)
        if not path.exists() or path.read_text(encoding="utf-8") != text:
            path.write_text(text, encoding="utf-8", newline="\n")
            changed.append(path)
    return changed


# --------------------------------------------------------------------- main
def refresh_linux() -> List[Path]:
    changed = []
    for path in DESKTOP_FILES:
        original = path.read_text(encoding="utf-8")
        updated = localize_desktop(original)
        if updated != original:
            path.write_text(updated, encoding="utf-8", newline="\n")
            changed.append(path)
    for path, text in (
        (SERVICE_MENU, render_service_menu()),
        (MIME_PACKAGE, filetypes.render_mime_package()),
    ):
        if not path.exists() or path.read_text(encoding="utf-8") != text:
            path.write_text(text, encoding="utf-8", newline="\n")
            changed.append(path)
    original = METAINFO.read_text(encoding="utf-8")
    updated = localize_metainfo(original)
    if updated != original:
        METAINFO.write_text(updated, encoding="utf-8", newline="\n")
        changed.append(METAINFO)
    return changed


if __name__ == "__main__":
    for path in refresh_linux() + refresh_store_listings():
        print(f"updated {path.relative_to(ROOT)}")
