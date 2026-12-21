"""Progress updates with a throughput and time-left estimate.

The transcriber reports two measured stages: a model download (in bytes) and
the transcription itself (in seconds of audio). :class:`RateMeter` turns a
stream of ``(done, total)`` samples into a current rate and a time-left
estimate; :class:`Reporter` throttles what reaches the caller and attaches the
estimate to each :class:`ProgressUpdate`.

The estimate is made where the work happens, so it reads the same in the
GUI, in the CLI and across the macOS inference process. A front-end that
redraws between updates can count the time left down with
:func:`describe`'s ``elapsed`` argument.
"""

from __future__ import annotations

import math
import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional, Union

from .i18n import t

BYTES = "bytes"
AUDIO_SECONDS = "seconds"

# How quickly the rate follows a change of speed: a sample's weight halves
# after this many seconds. Network speed changes quickly; decoding speed is
# steady but arrives in bursts (one 30 s window at a time), so it is smoothed
# over a longer span.
DOWNLOAD_HALF_LIFE = 4.0
TRANSCRIBE_HALF_LIFE = 20.0

# No estimate is shown until a stage has run this long, so the first,
# noisiest samples never produce a wild figure.
_WARMUP = 2.0
# Samples closer together than this are folded into the next one: a burst of
# segments decoded together is one measurement, not many infinite rates.
_MIN_SAMPLE_GAP = 0.2
# Download samples are sent at most this often; a stage's start and its
# completion are always sent. Transcription samples (segments) are few and
# all sent, so a burst is never shown half-measured.
DOWNLOAD_INTERVAL = 0.25


@dataclass(frozen=True)
class ProgressStats:
    """How a measured stage is going.

    ``unit`` is :data:`BYTES` or :data:`AUDIO_SECONDS`; ``done``/``total`` are in
    that unit. ``rate`` is units per second and ``remaining`` is seconds; both
    are None until enough of the stage has run to estimate them.
    """

    unit: str
    done: float
    total: float
    rate: Optional[float] = None
    remaining: Optional[float] = None

    @property
    def fraction(self) -> float:
        return min(1.0, self.done / self.total) if self.total > 0 else 0.0


@dataclass(frozen=True)
class ProgressUpdate:
    """One progress report: per-file fraction, status text and measurements."""

    fraction: float
    message: str
    stats: Optional[ProgressStats] = None


ProgressListener = Callable[[ProgressUpdate], None]


class RateMeter:
    """Current rate and time left for one stage, from ``(done, total)`` samples.

    The rate is an exponentially weighted average whose weights decay with
    elapsed time rather than sample count, so irregular or bursty samples
    count by how long they took. It starts from the stage's average rate once
    the warm-up has passed. Samples that arrive together (segments decoded in
    one window, or many small download chunks) are measured as one: each
    joins the measurement its burst started instead of reading as an
    infinite speed. Work already done when the stage started is not counted
    as speed. With ``done=None`` the first sample (and any arriving with it)
    sets that starting point instead: a resumed download first reports the
    bytes it already had, and the first transcribed window also pays for
    one-off start-up work that says nothing about the speed to come.
    """

    def __init__(
        self,
        half_life: float,
        *,
        done: Optional[float] = 0.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._half_life = half_life
        self._clock = clock
        self._awaiting_start = done is None
        self._from_first_sample = done is None
        self._restart(done or 0.0, clock())
        self.total = 0.0

    def _restart(self, done: float, now: float) -> None:
        self._start = now
        self._start_done = done
        self.done = done
        self.rate: Optional[float] = None
        # The latest measurement ended at (_last_time, _last_done); it was
        # taken from the state in _before: (time, done, rate before it).
        self._last_time = now
        self._last_done = done
        self._before: "tuple[float, float, Optional[float]]" = (now, done, None)

    def update(self, done: float, total: float) -> None:
        now = self._clock()
        self.total = total
        if self._awaiting_start or done < self.done:
            # First sample, or the work started over (e.g. a server ignored
            # a resume request).
            self._awaiting_start = False
            self._restart(done, now)
            return
        self.done = done
        if self.rate is None:
            if self._from_first_sample and now - self._start < _MIN_SAMPLE_GAP:
                self._start_done = done  # same burst as the first sample
                return
            if now - self._start < _WARMUP or done <= self._start_done:
                return
            # First measurement: the average since the stage started.
            self._before = (self._start, self._start_done, None)
        elif now - self._last_time < _MIN_SAMPLE_GAP:
            # Same burst as the latest measurement: retake it with this work.
            self._measure(done, now)
            self._last_done = done
            return
        else:
            self._before = (self._last_time, self._last_done, self.rate)
        self._measure(done, now)
        self._last_time, self._last_done = now, done

    def _measure(self, done: float, now: float) -> None:
        then, done_then, rate = self._before
        gap = now - then
        speed = (done - done_then) / gap
        if rate is None:
            self.rate = speed
        else:
            weight = 1.0 - 0.5 ** (gap / self._half_life)
            self.rate = rate + weight * (speed - rate)

    @property
    def remaining(self) -> Optional[float]:
        if not self.rate or self.rate <= 0 or self.total <= 0:
            return None
        return max(0.0, self.total - self.done) / self.rate

    def stats(self, unit: str) -> ProgressStats:
        return ProgressStats(unit, self.done, self.total, self.rate, self.remaining)


Message = Union[str, Callable[[], str]]


class Reporter:
    """Deliver progress to a transcription's callbacks, throttled and measured.

    ``progress_callback`` receives ``(fraction, text)`` with the estimate
    already in the text; ``listener`` receives the :class:`ProgressUpdate`.
    Measured samples may come from several threads (parallel downloads).
    """

    def __init__(
        self,
        progress_callback: Optional[Callable[[float, str], None]] = None,
        listener: Optional[ProgressListener] = None,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._callback = progress_callback
        self._listener = listener
        self._clock = clock
        self._lock = threading.RLock()
        self._meter: Optional[RateMeter] = None
        self._unit = ""
        self._interval = 0.0
        self._last_sent = -math.inf
        self._sent_done: Optional[float] = None

    def __call__(self, fraction: float, message: str) -> None:
        """Report an unmeasured step; ends any measured stage."""
        with self._lock:
            self._meter = None
            self._send(ProgressUpdate(fraction, message))

    def start(
        self,
        unit: str,
        half_life: float,
        done: Optional[float] = 0.0,
        interval: float = 0.0,
    ) -> None:
        """Begin a measured stage; ``done`` is work already complete.

        ``None`` takes the starting point from the first sample. Samples are
        sent at most once per ``interval`` seconds.
        """
        with self._lock:
            self._meter = RateMeter(half_life, done=done, clock=self._clock)
            self._unit = unit
            self._interval = interval
            self._last_sent = -math.inf
            self._sent_done: Optional[float] = None

    def measure(
        self, fraction: float, message: Message, done: float, total: float
    ) -> None:
        """Record a sample of the current stage and report it when due."""
        with self._lock:
            meter = self._meter
            if meter is None:
                return
            meter.update(done, total)
            now = self._clock()
            finished = done >= total and done != self._sent_done
            if now - self._last_sent < self._interval and not finished:
                return
            self._last_sent = now
            self._sent_done = done
            text = message() if callable(message) else message
            self._send(ProgressUpdate(fraction, text, meter.stats(self._unit)))

    def _send(self, update: ProgressUpdate) -> None:
        update = ProgressUpdate(
            max(0.0, min(1.0, update.fraction)), update.message, update.stats
        )
        if self._callback is not None:
            self._callback(update.fraction, describe(update))
        if self._listener is not None:
            self._listener(update)


# ---------------------------------------------------------------- text ---
def format_duration(seconds: float) -> str:
    """``m:ss`` or ``h:mm:ss``, rounded up so work left never reads 0:00."""
    total = max(0, math.ceil(seconds))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def format_size(num_bytes: float) -> str:
    """Decimal units, matching the model sizes shown elsewhere."""
    for unit, scale in (("GB", 1e9), ("MB", 1e6), ("kB", 1e3)):
        if num_bytes >= scale:
            value = num_bytes / scale
            return f"{value:.1f} {unit}" if value < 100 else f"{value:.0f} {unit}"
    return f"{num_bytes:.0f} B"


def format_speed(stats: ProgressStats) -> Optional[str]:
    if stats.rate is None:
        return None
    if stats.unit == BYTES:
        return f"{format_size(stats.rate)}/s"
    speed = f"{stats.rate:.1f}" if stats.rate < 10 else f"{stats.rate:.0f}"
    return t("{speed}× real time", speed=speed)


def describe(update: ProgressUpdate, elapsed: float = 0.0) -> str:
    """Status text with speed and time left, ``elapsed`` seconds after the update.

    The time left counts down with ``elapsed``. Once it has run out without a
    newer update, it is left out rather than shown as a figure known to be wrong.
    """
    stats = update.stats
    if stats is None:
        return update.message
    parts = [update.message]
    speed = format_speed(stats)
    if speed:
        parts.append(speed)
    if stats.remaining is not None:
        left = stats.remaining - elapsed
        if left > 0:
            parts.append(t("{time} left", time=format_duration(left)))
    return " · ".join(parts)
