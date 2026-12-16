"""User-interface translation with automatic language detection.

Messages are looked up by their English text: ``t("Cancel")`` returns the
translation for the active language, or the English text itself when there is
none, so a missing translation never breaks the UI. Catalogs are plain Python
modules (``parrotia/locales/<code>.py`` exposing ``MESSAGES``), which keeps
them importable in every packaging format (wheel, PyInstaller, Fedora RPM,
snap) without extra data files or ``gettext`` tooling.

The language is detected from the operating system on first use. Setting the
``PARROTIA_LANG`` environment variable (e.g. ``PARROTIA_LANG=pt``) overrides it.
"""

from __future__ import annotations

import importlib
import os
import re
import sys
from typing import Dict, Iterable, List, Mapping, MutableMapping, Optional

DEFAULT_LANGUAGE = "en"

# Languages with a catalog, written in their own language ("autonyms"). Whisper
# language names in the GUI use the same labels, so they are never translated.
NATIVE_NAMES: "Dict[str, str]" = {
    "en": "English",
    "es": "Español",
    "pt": "Português",
    "fr": "Français",
    "de": "Deutsch",
    "it": "Italiano",
    "nl": "Nederlands",
    "ru": "Русский",
    "uk": "Українська",
    "pl": "Polski",
    "tr": "Türkçe",
    "ar": "العربية",
    "he": "עברית",
    "hi": "हिन्दी",
    "zh": "中文",
    "ja": "日本語",
    "ko": "한국어",
    "id": "Bahasa Indonesia",
}

# Languages that ship a UI translation, in display order.
UI_LANGUAGES = (
    "en", "es", "pt", "fr", "de", "it", "ru", "uk", "pl", "tr",
    "zh", "ja", "ko", "hi", "id",
)  # fmt: skip

_catalog: "Dict[str, str]" = {}
_language: Optional[str] = None


def normalize(tag: str) -> Optional[str]:
    """Reduce a locale tag (``pt_BR.UTF-8``, ``zh-Hans-CN``) to a language code.

    Returns None for tags that carry no language (``C``, ``POSIX``, empty).
    """
    tag = tag.strip().split(".")[0].split("@")[0]
    if not tag or tag.upper() in ("C", "POSIX"):
        return None
    match = re.match(r"[A-Za-z]{2,3}", tag)
    if not match:
        return None
    code = match.group().lower()
    # Legacy/ISO aliases still reported by some systems.
    return {"iw": "he", "in": "id", "nb": "no", "nn": "no"}.get(code, code)


def _windows_languages() -> "List[str]":
    """The user's preferred UI languages, most preferred first."""
    if sys.platform != "win32":
        return []
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        count = ctypes.c_ulong(0)
        size = ctypes.c_ulong(0)
        flag = 0x8  # MUI_LANGUAGE_NAME: "pt-BR" style names
        if kernel32.GetUserPreferredUILanguages(
            flag, ctypes.byref(count), None, ctypes.byref(size)
        ):
            buffer = ctypes.create_unicode_buffer(size.value)
            if kernel32.GetUserPreferredUILanguages(
                flag, ctypes.byref(count), buffer, ctypes.byref(size)
            ):
                # Double-NUL-terminated list of NUL-separated names.
                return [name for name in buffer[: size.value].split("\0") if name]
        name = ctypes.create_unicode_buffer(85)
        if kernel32.GetUserDefaultLocaleName(name, len(name)):
            return [name.value]
    except (AttributeError, OSError, ImportError):
        pass
    return []


def _macos_languages() -> "List[str]":
    """The user's preferred languages. Apps launched from Finder get no ``LANG``."""
    if sys.platform != "darwin":
        return []
    try:
        import subprocess

        output = subprocess.run(
            ["defaults", "read", "-g", "AppleLanguages"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    # A plist array: ( "pt-BR", "en-US" )
    return re.findall(r'"?([A-Za-z]{2,3}(?:-[A-Za-z0-9]+)*)"?\s*[,)]', output)


def _posix_languages(environ: Mapping[str, str]) -> "List[str]":
    candidates: "List[str]" = []
    # LANGUAGE is a colon-separated priority list and wins when set.
    candidates.extend(environ.get("LANGUAGE", "").split(":"))
    for variable in ("LC_ALL", "LC_MESSAGES", "LANG"):
        candidates.append(environ.get(variable, ""))
    if not any(candidates):
        try:
            import locale

            candidates.append(locale.getlocale()[0] or "")
        except (ValueError, TypeError):
            pass
    return [c for c in candidates if c]


def system_languages(environ: Optional[Mapping[str, str]] = None) -> "List[str]":
    """Language codes the user prefers, in priority order (may be empty)."""
    environ = os.environ if environ is None else environ
    raw: "List[str]" = []
    if environ.get("PARROTIA_LANG"):
        raw.append(environ["PARROTIA_LANG"])
    if environ is os.environ:
        raw.extend(_windows_languages())
        raw.extend(_macos_languages())
    raw.extend(_posix_languages(environ))
    codes = [code for code in map(normalize, raw) if code]
    return list(dict.fromkeys(codes))


def available_languages() -> "Iterable[str]":
    return UI_LANGUAGES


def pick_language(
    preferred: Iterable[str], available: Iterable[str] = UI_LANGUAGES
) -> str:
    """The first preferred language that has a catalog, else English."""
    supported = set(available)
    for code in preferred:
        if code in supported:
            return code
    return DEFAULT_LANGUAGE


def detect_language(environ: Optional[MutableMapping[str, str]] = None) -> str:
    return pick_language(system_languages(environ))


def _load(code: str) -> "Dict[str, str]":
    if code == DEFAULT_LANGUAGE:
        return {}
    try:
        module = importlib.import_module(f"{__package__}.locales.{code}")
    except ImportError:
        return {}
    return dict(getattr(module, "MESSAGES", {}))


def set_language(code: Optional[str] = None) -> str:
    """Select the UI language (``None`` detects it) and return the code used."""
    global _catalog, _language
    chosen = pick_language([normalize(code) or ""]) if code else detect_language()
    _catalog = _load(chosen)
    _language = chosen
    return chosen


def current_language() -> str:
    if _language is None:
        set_language()
    assert _language is not None
    return _language


def t(message: str, **values: object) -> str:
    """Translate ``message`` (its English text) and fill ``{placeholders}``."""
    if _language is None:
        set_language()
    text = _catalog.get(message, message)
    if not values:
        return text
    try:
        return text.format(**values)
    except (KeyError, IndexError, ValueError):
        # A faulty translation must never crash the UI: fall back to English.
        return message.format(**values)


def language_label(code: Optional[str]) -> str:
    """Native-language label for a Whisper language code (None = auto)."""
    if code is None:
        return t("Auto detect")
    return NATIVE_NAMES.get(code, code)
