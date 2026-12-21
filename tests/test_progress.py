"""Speed and time-left estimates for model downloads and transcription."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from parrotia import _hub_download
from parrotia._progress import (
    AUDIO_SECONDS,
    BYTES,
    ProgressStats,
    ProgressUpdate,
    RateMeter,
    Reporter,
    describe,
    format_duration,
    format_size,
)
from parrotia.transcriber import Transcriber

# Captured at import, before the autouse fixture stubs it for every test.
real_hub_download = _hub_download.download


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture()
def clock():
    return Clock()


# ===================================================================
# RateMeter
# ===================================================================


class TestRateMeter:
    def test_no_estimate_during_warmup(self, clock):
        meter = RateMeter(5.0, clock=clock)
        clock.advance(1.0)
        meter.update(10, 100)
        assert meter.rate is None and meter.remaining is None

    def test_steady_rate_and_time_left(self, clock):
        meter = RateMeter(5.0, clock=clock)
        for _ in range(10):
            clock.advance(1.0)
            meter.update(meter.done + 4, 100)
        assert meter.rate == pytest.approx(4.0)
        assert meter.remaining == pytest.approx(60 / 4)

    def test_follows_a_change_of_speed(self, clock):
        meter = RateMeter(2.0, clock=clock)
        for _ in range(5):
            clock.advance(1.0)
            meter.update(meter.done + 10, 10_000)
        for _ in range(20):  # ten half-lives at the new speed
            clock.advance(1.0)
            meter.update(meter.done + 2, 10_000)
        assert meter.rate == pytest.approx(2.0, rel=0.01)

    def test_bursts_are_one_measurement(self, clock):
        """Segments decoded together must not read as an infinite speed."""
        meter = RateMeter(20.0, clock=clock)
        for _ in range(6):  # one 30 s window decoded every 10 s, 5 segments each
            clock.advance(10.0)
            for _ in range(5):
                meter.update(meter.done + 6, 600)
        assert meter.rate == pytest.approx(3.0)

    def test_starting_point_from_first_sample(self, clock):
        """Bytes a resumed download already had are not counted as speed."""
        meter = RateMeter(5.0, done=None, clock=clock)
        meter.update(900, 1000)  # the part file
        for _ in range(4):
            clock.advance(1.0)
            meter.update(meter.done + 10, 1000)
        assert meter.rate == pytest.approx(10.0)
        assert meter.remaining == pytest.approx(6.0)

    def test_first_window_start_up_is_not_counted(self, clock):
        """Measured as a real run: a slow first window, then steady bursts."""
        meter = RateMeter(20.0, done=None, clock=clock)
        clock.advance(5.1)  # model warm-up and the first window
        meter.update(2.5, 146)
        meter.update(2.6, 146)  # arrived with it: still the starting point
        clock.advance(5.0)
        meter.update(20.0, 146)  # first segment of the next burst
        meter.update(30.6, 146)  # the rest of it joins the same measurement
        assert meter.rate == pytest.approx(28.0 / 5.0)

    def test_restart_resets_the_estimate(self, clock):
        meter = RateMeter(5.0, clock=clock)
        for _ in range(4):
            clock.advance(1.0)
            meter.update(meter.done + 10, 100)
        assert meter.rate is not None
        meter.update(0, 100)  # e.g. a server ignored the resume request
        assert meter.rate is None and meter.done == 0

    def test_stalled_work_slows_the_estimate(self, clock):
        meter = RateMeter(2.0, clock=clock)
        for _ in range(4):
            clock.advance(1.0)
            meter.update(meter.done + 10, 1000)
        before = meter.remaining
        clock.advance(6.0)
        meter.update(meter.done + 1, 1000)
        assert meter.remaining > 2 * before


# ===================================================================
# Reporter
# ===================================================================


class TestReporter:
    def test_unmeasured_steps_have_no_stats(self):
        updates = []
        Reporter(listener=updates.append)(0.05, "Analyzing audio…")
        assert updates == [ProgressUpdate(0.05, "Analyzing audio…")]

    def test_throttles_but_always_sends_completion(self, clock):
        updates = []
        report = Reporter(listener=updates.append, clock=clock)
        report.start(BYTES, 4.0, interval=0.25)
        for done in range(1, 101):
            clock.advance(1 / 64)  # exact in binary: 16 steps are 0.25 s
            report.measure(0.0, "Downloading…", done, 100)
        # First sample, then one per 0.25 s, then the final one.
        assert [u.stats.done for u in updates] == [1, 17, 33, 49, 65, 81, 97, 100]
        report.measure(0.0, "Downloading…", 100, 100)  # completion repeated
        assert len(updates) == 8
        assert all(u.stats.unit == BYTES for u in updates)

    def test_message_built_only_when_sent(self, clock):
        built = []

        def message() -> str:
            built.append(1)
            return "Downloading…"

        report = Reporter(listener=lambda u: None, clock=clock)
        report.start(BYTES, 4.0, interval=0.25)
        for done in range(1, 11):
            report.measure(0.0, message, done, 100)
        assert len(built) == 1

    def test_legacy_callback_gets_estimates_in_text(self, clock):
        calls = []
        report = Reporter(lambda f, m: calls.append((f, m)), clock=clock)
        report.start(AUDIO_SECONDS, 20.0)
        for second in range(1, 11):
            clock.advance(1.0)
            report.measure(0.1 + 0.09 * second, "Transcribing…", 3 * second, 60)
        fraction, text = calls[-1]
        assert fraction == pytest.approx(1.0)
        assert text == "Transcribing… · 3.0× real time · 0:10 left"

    def test_segments_are_all_sent(self, clock):
        """A burst's last sample carries the burst's whole measurement."""
        updates = []
        report = Reporter(listener=updates.append, clock=clock)
        report.start(AUDIO_SECONDS, 20.0, done=None)
        report.measure(0.1, "Transcribing…", 2.0, 100)
        clock.advance(4.0)
        for done in (10.0, 20.0, 30.0):
            report.measure(0.1 + 0.9 * done / 100, "Transcribing…", done, 100)
        assert [u.stats.done for u in updates] == [2.0, 10.0, 20.0, 30.0]
        assert updates[-1].stats.rate == pytest.approx(7.0)

    def test_step_ends_measuring(self, clock):
        updates = []
        report = Reporter(listener=updates.append, clock=clock)
        report.start(BYTES, 4.0)
        report(0.0, "Loading model…")
        report.measure(0.0, "late sample", 5, 10)
        assert [u.message for u in updates] == ["Loading model…"]

    def test_fraction_is_clamped(self):
        updates = []
        Reporter(listener=updates.append)(1.5, "Done.")
        assert updates[0].fraction == 1.0


# ===================================================================
# Text
# ===================================================================


class TestText:
    @pytest.mark.parametrize(
        "seconds, text",
        [(0.2, "0:01"), (59.0, "0:59"), (61.0, "1:01"), (3725.0, "1:02:05")],
    )
    def test_format_duration(self, seconds, text):
        assert format_duration(seconds) == text

    @pytest.mark.parametrize(
        "size, text",
        [(512, "512 B"), (2_500, "2.5 kB"), (12_340_000, "12.3 MB"), (1.6e9, "1.6 GB")],
    )
    def test_format_size(self, size, text):
        assert format_size(size) == text

    def test_download_speed_and_countdown(self):
        update = ProgressUpdate(
            0.0, "Downloading…", ProgressStats(BYTES, 4e8, 1.6e9, 12.3e6, 97.6)
        )
        assert describe(update) == "Downloading… · 12.3 MB/s · 1:38 left"
        assert describe(update, elapsed=30) == "Downloading… · 12.3 MB/s · 1:08 left"

    def test_overdue_estimate_is_left_out(self):
        update = ProgressUpdate(
            0.5, "Transcribing…", ProgressStats(AUDIO_SECONDS, 30, 60, 14.0, 2.1)
        )
        assert describe(update, elapsed=5) == "Transcribing… · 14× real time"

    def test_no_estimate_yet(self):
        update = ProgressUpdate(
            0.1, "Transcribing…", ProgressStats(AUDIO_SECONDS, 0, 60)
        )
        assert describe(update) == "Transcribing…"

    def test_translated(self):
        from parrotia import i18n

        i18n.set_language("pt")
        update = ProgressUpdate(
            0.5, "x", ProgressStats(AUDIO_SECONDS, 30, 60, 2.5, 12.0)
        )
        assert describe(update) == "x · 2.5× o tempo real · faltam 0:12"


# ===================================================================
# Hugging Face byte counting
# ===================================================================


def _fake_snapshot_download(repo_id, *, allow_patterns, tqdm_class):
    """Drive progress bars the way huggingface_hub 2.x does.

    Small files arrive over HTTP (both bars move); the weights come from Xet
    storage, which reports bytes received as they arrive and bytes written
    only when the file is complete.
    """
    assert "model.bin" in allow_patterns
    transfer = tqdm_class(
        name="huggingface_hub.snapshot_download.transfer", unit="B", total=0
    )
    written = tqdm_class(name="huggingface_hub.snapshot_download", unit="B", total=0)
    files = tqdm_class(total=2, desc="Fetching 2 files")
    written.total += 2_000  # config.json, before the weights start
    written.update(2_000)
    transfer.total = 2_000
    transfer.update(2_000)
    files.update(1)
    written.total += 60_000_000  # model.bin
    transfer.total = 60_002_000
    for _ in range(6):
        transfer.update(9_900_000)
    written.update(60_000_000)  # reconstructed: the whole file at once
    files.update(1)
    return "/cache/snapshot"


def test_hub_download_counts_bytes_as_they_arrive():
    seen = []
    with patch("huggingface_hub.snapshot_download", _fake_snapshot_download):
        path = real_hub_download("org/model", lambda d, t: seen.append((d, t)))
    assert path == "/cache/snapshot"
    total = 60_002_000
    # Small files alone are not reported; then every chunk received is.
    assert [d for d, _ in seen] == [2_000 + 9_900_000 * k for k in range(1, 7)] + [
        total
    ]
    assert all(t == total for _, t in seen)


def test_hub_download_counts_resumed_http_bytes():
    def resumed_over_http(repo_id, *, allow_patterns, tqdm_class):
        transfer = tqdm_class(
            name="huggingface_hub.snapshot_download.transfer", unit="B", total=0
        )
        written = tqdm_class(
            name="huggingface_hub.snapshot_download", unit="B", total=0
        )
        written.total += 50_000_000
        written.update(30_000_000)  # the part file already on disk
        for _ in range(2):
            written.update(10_000_000)
            transfer.update(10_000_000)
        return "/cache/snapshot"

    seen = []
    with patch("huggingface_hub.snapshot_download", resumed_over_http):
        real_hub_download("org/model", lambda d, t: seen.append(d))
    assert seen == [30_000_000, 40_000_000, 40_000_000, 50_000_000, 50_000_000]


def test_hub_download_survives_a_failing_listener():
    def broken(done, total):
        raise RuntimeError("listener failed")

    with patch("huggingface_hub.snapshot_download", _fake_snapshot_download):
        assert real_hub_download("org/model", broken) == "/cache/snapshot"


# ===================================================================
# Transcriber
# ===================================================================


@patch("parrotia.transcriber.WhisperModel", create=True)
def test_faster_whisper_reports_download_and_transcription(
    MockWhisper, silent_wav, mock_whisper_model, monkeypatch
):
    def fake_download(repo_id, on_bytes):
        assert repo_id == "Systran/faster-whisper-tiny"
        on_bytes(40_000_000, 80_000_000)
        on_bytes(80_000_000, 80_000_000)
        return "/cache"

    monkeypatch.setattr(_hub_download, "download", fake_download)
    updates = []
    with (
        patch.object(Transcriber, "is_model_cached", return_value=False),
        patch.object(Transcriber, "_load_model", return_value=mock_whisper_model),
    ):
        Transcriber().transcribe(
            str(silent_wav), model="tiny", device="cpu", on_progress=updates.append
        )

    downloads = [u for u in updates if u.stats and u.stats.unit == BYTES]
    assert [u.stats.fraction for u in downloads] == [0.5, 1.0]
    assert "50% of ~80 MB" in downloads[0].message
    transcribing = [u for u in updates if u.stats and u.stats.unit == AUDIO_SECONDS]
    assert [(u.stats.done, u.stats.total) for u in transcribing][-1] == (10.0, 10.0)
    assert updates[-1].message == "Done." and updates[-1].stats is None
