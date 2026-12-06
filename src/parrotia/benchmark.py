"""Benchmark transcription speed across Whisper models.

Runs the same audio file through several models and times each one, separating
the one-off model *load* cost from the actual *decoding* cost. The headline
metric is the real-time factor (``speed``): how many seconds of audio are
transcribed per second of wall-clock time — higher is faster.

Like :mod:`transcriber`, this module is UI-agnostic: it returns plain dataclass
results and streams progress through a callback, so the GUI, the CLI, and tests
can all drive it.
"""

from __future__ import annotations

import threading
import time
import unicodedata
from dataclasses import dataclass
from math import isfinite
from pathlib import Path
from typing import Callable, List, Optional

from ._inference_process import ProcessTranscriber
from .transcriber import Segment, TranscriptionCancelled, Transcriber


@dataclass
class BenchmarkRun:
    """Timing for a single model over one audio file."""

    model: str
    duration: float  # audio length, seconds
    load_time: float  # model load (download/init), seconds
    transcribe_time: float  # decoding only, seconds
    total_time: float  # load + transcribe, seconds
    segments: int
    error: Optional[str] = None
    word_error_rate: Optional[float] = None
    timestamp_issues: Optional[int] = None
    peak_rss_bytes: Optional[int] = None

    @property
    def ok(self) -> bool:
        return self.error is None

    @property
    def speed(self) -> float:
        """Real-time factor: audio seconds decoded per wall-clock second."""
        if self.transcribe_time <= 0:
            return 0.0
        return self.duration / self.transcribe_time


# (model_index, model_count, model, fraction_in_model, status_message)
BenchmarkProgressCallback = Callable[[int, int, str, float, str], None]


def _words(text: str) -> list[str]:
    text = unicodedata.normalize("NFKC", text).casefold()
    return "".join(
        " " if unicodedata.category(char).startswith("P") else char for char in text
    ).split()


def _word_error_rate(reference: list[str], hypothesis: list[str]) -> float:
    # Myers' bit-vector edit distance uses one bit per word in the shorter
    # transcript, keeping comparisons practical even for long recordings.
    pattern, stream = sorted((reference, hypothesis), key=len)
    if not pattern:
        return len(stream) / len(reference)
    matches: dict[str, int] = {}
    for index, word in enumerate(pattern):
        matches[word] = matches.get(word, 0) | (1 << index)

    last = 1 << (len(pattern) - 1)
    positive, negative = -1, 0
    distance = len(pattern)
    for word in stream:
        equal = matches.get(word, 0)
        vertical = equal | negative
        horizontal = (((equal & positive) + positive) ^ positive) | equal
        added = negative | ~(horizontal | positive)
        removed = positive & horizontal
        distance += bool(added & last) - bool(removed & last)
        added = (added << 1) | 1
        removed <<= 1
        positive = removed | ~(vertical | added)
        negative = added & vertical
    return distance / len(reference)


def _timestamp_issues(segments: list[Segment], duration: float) -> int:
    """Count reversed, overlapping, or out-of-range segments."""
    issues = 0
    last_end = 0.0
    for segment in segments:
        start, end = segment.start, segment.end
        # Timestamps are quantized. Allow for rounding at adjacent boundaries.
        if not (
            isfinite(start)
            and isfinite(end)
            and 0 <= start <= end
            and start >= last_end - 0.02
            and (duration <= 0 or end <= duration + 0.02)
        ):
            issues += 1
        if isfinite(end):
            last_end = end
    return issues


def benchmark_models(
    audio_path: str,
    models: List[str],
    *,
    language: Optional[str] = None,
    device: str = "auto",
    compute_type: str = "auto",
    progress_callback: Optional[BenchmarkProgressCallback] = None,
    cancel_event: Optional[threading.Event] = None,
    backend: Optional[str] = None,
    reference: Optional[str] = None,
    measure_memory: bool = False,
) -> List[BenchmarkRun]:
    """Transcribe ``audio_path`` with each model in ``models`` and time it.

    A failing model (e.g. an unavailable download) records its error and the
    run continues with the next one, so a single bad model never aborts the
    whole comparison. Setting ``cancel_event`` stops cleanly between models and
    raises :class:`~transcriber.TranscriptionCancelled`.
    """
    path = Path(audio_path)
    if not path.is_file():
        raise FileNotFoundError(f"Audio file not found: {audio_path}")
    reference_words = _words(reference) if reference is not None else None
    if reference_words == []:
        raise ValueError("The reference transcript must contain at least one word.")

    runs: List[BenchmarkRun] = []
    total = len(models)
    for index, model in enumerate(models):
        if cancel_event is not None and cancel_event.is_set():
            raise TranscriptionCancelled()

        # A fresh engine per model guarantees the model is loaded from scratch,
        # so a model cached by a previous run never reports a misleading ~0s
        # load time and skews the comparison.
        engine = (
            ProcessTranscriber(backend=backend, measure_memory=True)
            if measure_memory
            else Transcriber(backend=backend)
        )
        start = time.perf_counter()
        # ``transcribe`` reports fraction >= 0.05 only after the model is
        # loaded; we capture that instant to split load time from decode time.
        loaded_at: List[float] = []

        def on_progress(
            fraction: float, message: str, _model=model, _index=index
        ) -> None:
            if not loaded_at and fraction >= 0.05:
                loaded_at.append(time.perf_counter())
            if progress_callback is not None:
                progress_callback(_index, total, _model, fraction, message)

        try:
            result = engine.transcribe(
                str(path),
                model=model,
                language=language,
                device=device,
                compute_type=compute_type,
                progress_callback=on_progress,
                cancel_event=cancel_event,
            )
            end = time.perf_counter()
            loaded = loaded_at[0] if loaded_at else start
            wer = None
            if reference_words is not None:
                hypothesis = _words(" ".join(s.text for s in result.segments))
                wer = _word_error_rate(reference_words, hypothesis)
            runs.append(
                BenchmarkRun(
                    model=model,
                    duration=result.duration,
                    load_time=loaded - start,
                    transcribe_time=end - loaded,
                    total_time=end - start,
                    segments=len(result.segments),
                    word_error_rate=wer,
                    timestamp_issues=_timestamp_issues(
                        result.segments, result.duration
                    ),
                    peak_rss_bytes=engine.peak_rss_bytes if measure_memory else None,
                )
            )
        except TranscriptionCancelled:
            raise
        except Exception as exc:  # noqa: BLE001 — record and move on
            runs.append(
                BenchmarkRun(
                    model=model,
                    duration=0.0,
                    load_time=0.0,
                    transcribe_time=0.0,
                    total_time=0.0,
                    segments=0,
                    error=str(exc),
                )
            )
        finally:
            engine.close()
    return runs


def format_report(runs: List[BenchmarkRun]) -> str:
    """Render benchmark runs as a fixed-width comparison table."""
    show_wer = any(r.word_error_rate is not None for r in runs)
    show_rss = any(r.peak_rss_bytes is not None for r in runs)
    header = (
        f"{'Model':<18}{'Audio':>9}{'Load':>9}"
        f"{'Decode':>9}{'Speed':>10}{'Segments':>10}"
    )
    if show_wer:
        header += f"{'WER':>10}"
    if show_rss:
        header += f"{'Peak MiB':>11}"
    if show_wer or show_rss:
        header += f"{'Time issues':>13}"
    lines = [header, "-" * len(header)]
    for run in runs:
        if not run.ok:
            lines.append(f"{run.model:<18}ERROR: {run.error}")
            continue
        line = (
            f"{run.model:<18}"
            f"{run.duration:>8.1f}s"
            f"{run.load_time:>8.1f}s"
            f"{run.transcribe_time:>8.1f}s"
            f"{run.speed:>9.1f}x"
            f"{run.segments:>10}"
        )
        if show_wer:
            wer = "—" if run.word_error_rate is None else f"{run.word_error_rate:.1%}"
            line += f"{wer:>10}"
        if show_rss:
            rss = (
                "—"
                if run.peak_rss_bytes is None
                else f"{run.peak_rss_bytes / 2**20:.1f}"
            )
            line += f"{rss:>11}"
        if show_wer or show_rss:
            issues = "—" if run.timestamp_issues is None else str(run.timestamp_issues)
            line += f"{issues:>13}"
        lines.append(line)

    ranked = sorted(
        (r for r in runs if r.ok and r.transcribe_time > 0),
        key=lambda r: r.speed,
        reverse=True,
    )
    if ranked:
        fastest = ranked[0]
        lines.append("")
        lines.append(
            f"Fastest: {fastest.model} — {fastest.speed:.1f}x real-time "
            f"({fastest.transcribe_time:.1f}s to decode "
            f"{fastest.duration:.1f}s of audio)"
        )
    return "\n".join(lines) + "\n"


def to_json(runs: List[BenchmarkRun], *, source: str = "") -> str:
    """Structured JSON report — handy for plotting or regression tracking."""
    import json

    payload = {
        "source": source,
        "runs": [
            {
                "model": r.model,
                "duration": r.duration,
                "load_time": r.load_time,
                "transcribe_time": r.transcribe_time,
                "total_time": r.total_time,
                "speed": r.speed,
                "segments": r.segments,
                "word_error_rate": r.word_error_rate,
                "timestamp_issues": r.timestamp_issues,
                "peak_rss_bytes": r.peak_rss_bytes,
                "error": r.error,
            }
            for r in runs
        ],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
