"""Self-contained media decoding for the macOS whisper.cpp bundle."""

from __future__ import annotations

from io import BytesIO


def decode_audio(path: str):
    """Decode the first audio stream to contiguous 16 kHz mono float32."""
    import av
    import numpy as np

    # Write the resampled planes into one buffer. Holding a NumPy array for
    # every frame and concatenating them doubles the decoded PCM at the peak.
    pcm = BytesIO()
    sample_width = np.dtype(np.float32).itemsize
    resampler = av.AudioResampler(format="fltp", layout="mono", rate=16000)

    def write_samples(frames) -> None:
        for frame in frames:
            # A plane may have padding after its logical samples.
            pcm.write(memoryview(frame.planes[0])[: frame.samples * sample_width])

    with av.open(path) as container:
        if not container.streams.audio:
            raise ValueError("The selected file has no audio stream.")
        for frame in container.decode(audio=0):
            write_samples(resampler.resample(frame))
        write_samples(resampler.resample(None))
    return np.frombuffer(pcm.getbuffer(), dtype=np.float32)
