"""Verify real codec decoding, resampling and stereo downmixing."""

import wave

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("av")

from parrotia._audio import decode_audio  # noqa: E402


def test_stereo_resampling(tmp_path):
    path = tmp_path / "stereo.wav"
    # A second of non-silent, identical stereo samples at a non-model rate.
    samples = np.full((44100, 2), 8192, dtype=np.int16)
    with wave.open(str(path), "wb") as wav:
        wav.setparams((2, 2, 44100, 0, "NONE", "not compressed"))
        wav.writeframes(samples.tobytes())
    audio = decode_audio(str(path))
    assert audio.shape == (16000,)
    assert audio.dtype == np.float32 and audio.flags.c_contiguous
    assert np.all(audio > 0.2) and np.all(audio < 0.4)


def _video_only(path):
    import av

    with av.open(str(path), "w") as container:
        stream = container.add_stream("mpeg4", rate=5)
        stream.width, stream.height, stream.pix_fmt = 64, 64, "yuv420p"
        for _ in range(5):
            frame = av.VideoFrame.from_ndarray(
                np.zeros((64, 64, 3), dtype=np.uint8), format="rgb24"
            )
            for packet in stream.encode(frame):
                container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)


def test_video_without_audio_is_reported_clearly(tmp_path):
    from parrotia._audio import NoAudioError, ensure_audio_stream

    path = tmp_path / "silent.mp4"
    _video_only(path)
    with pytest.raises(NoAudioError, match="silent.mp4 has no audio track"):
        ensure_audio_stream(str(path))
    with pytest.raises(NoAudioError):
        decode_audio(str(path))


def test_transcribe_rejects_video_without_audio_before_loading_a_model(tmp_path):
    from parrotia.transcriber import Transcriber

    path = tmp_path / "silent.mp4"
    _video_only(path)
    transcriber = Transcriber()
    with pytest.raises(ValueError, match="no audio track"):
        transcriber.transcribe(str(path))
    assert transcriber._model is None
