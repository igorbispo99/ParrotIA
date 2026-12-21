"""faster-whisper model downloads with byte-level progress.

faster-whisper fetches models through ``huggingface_hub.snapshot_download``
with its progress bars switched off. ParrotIA runs the same download first,
with a progress-bar class that draws nothing and counts bytes instead, so the
model loads from the cache afterwards.

huggingface_hub 1.x and later report a snapshot through two byte bars: bytes
written to disk (``huggingface_hub.snapshot_download``, whose total is the sum
of the file sizes) and bytes received (``….transfer``). Over plain HTTP both
advance together, and only the written bar counts a resumed part file. Xet
storage, used for large weights, fills the written bar only as each file
completes; until then the transfer bar is the live signal. Progress is
therefore the larger of the two against the written total. Older releases
report only a file count, and no byte progress is passed on.
"""

from __future__ import annotations

import threading
from typing import Callable, List

# The files faster-whisper's own ``download_model`` asks for.
ALLOW_PATTERNS = [
    "config.json",
    "preprocessor_config.json",
    "model.bin",
    "tokenizer.json",
    "vocabulary.*",
]

# The byte total grows as each file starts. Every model weighs at least 75 MB
# while the other files are a few MB, so a smaller total means the weights
# have not started yet and the fraction would be misleading.
_MIN_REPORTED_TOTAL = 10_000_000

# (bytes_done, bytes_total)
ByteProgress = Callable[[int, int], None]


def download(repo_id: str, on_bytes: ByteProgress) -> str:
    """Download ``repo_id``'s model files into the Hugging Face cache.

    ``on_bytes`` may be called from download threads, including native ones;
    errors it raises are ignored so they cannot break the download.
    """
    import huggingface_hub
    from huggingface_hub.utils import tqdm as hub_tqdm

    lock = threading.Lock()
    written_bars: List["_ByteCounter"] = []
    counted = {"written": 0, "transfer": 0, "reported": 0}

    class _ByteCounter(hub_tqdm):
        """A silent progress bar that forwards byte counts to ``on_bytes``."""

        def __init__(self, *args, **kwargs) -> None:
            name = str(kwargs.get("name") or "")
            kwargs["disable"] = True  # never draw: the GUI has no console
            super().__init__(*args, **kwargs)
            self._role = None
            if kwargs.get("unit") == "B":
                self._role = "transfer" if name.endswith(".transfer") else "written"
                with lock:
                    if self._role == "written":
                        written_bars.append(self)
                    counted[self._role] += int(kwargs.get("initial") or 0)

        def update(self, n=1):
            if self._role is None:
                return None
            # Report under the lock too, so samples from parallel downloads
            # arrive in order.
            with lock:
                counted[self._role] += int(n or 0)
                total = sum(int(bar.total or 0) for bar in written_bars)
                done = max(counted["written"], counted["transfer"])
                # Never back: a file registering late, or bytes received that
                # are later written, must not make the bar retreat.
                done = min(total, max(done, counted["reported"]))
                if total >= _MIN_REPORTED_TOTAL:
                    counted["reported"] = done
                    try:
                        on_bytes(done, total)
                    except Exception:
                        pass
            return None

    return huggingface_hub.snapshot_download(
        repo_id, allow_patterns=ALLOW_PATTERNS, tqdm_class=_ByteCounter
    )
