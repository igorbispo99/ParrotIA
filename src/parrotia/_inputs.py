"""Resolve desktop file selections without depending on Tk or a backend."""

from __future__ import annotations

from pathlib import Path
from typing import Iterable

from .i18n import t
from .transcriber import SUPPORTED_EXTENSIONS


def collect_audio_files(folder: Path) -> list[Path]:
    """Supported files directly inside a folder, in a stable order."""
    extensions = set(SUPPORTED_EXTENSIONS)
    return sorted(
        p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in extensions
    )


def resolve_inputs(paths: Iterable[Path]) -> list[Path]:
    """Validate a selection atomically, expanding folders and removing duplicates.

    Preserve selection order; never recurse into folders or accept a partial
    selection silently. Resolve paths so a folder and an explicitly selected
    file within it do not cause the same recording to be transcribed twice.
    """
    jobs: dict[Path, None] = {}
    for path in paths:
        path = path.expanduser().resolve()
        if path.is_dir():
            files = collect_audio_files(path)
            if not files:
                raise ValueError(
                    t("No supported audio/video files in: {path}", path=path)
                )
        elif path.is_file():
            if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
                raise ValueError(
                    t(
                        "Unsupported file: {name}. Choose audio or video.",
                        name=path.name,
                    )
                )
            files = [path]
        else:
            raise ValueError(t("File or folder not found: {path}", path=path))
        jobs.update((file.resolve(), None) for file in files)
    if not jobs:
        raise ValueError(t("Choose one or more audio/video files or a folder first."))
    return list(jobs)
