"""cuBLAS must be loaded by full path before CTranslate2 opens it by name."""

from __future__ import annotations

import ctypes
import importlib.util
from unittest.mock import MagicMock, patch

import pytest

from parrotia import _cuda
from parrotia.transcriber import Transcriber

LINUX = _cuda.LINUX_LIBRARIES
WINDOWS = _cuda.WINDOWS_LIBRARIES


@pytest.fixture(autouse=True)
def fresh_state():
    _cuda._reset_for_tests()
    yield
    _cuda._reset_for_tests()


def make_libraries(directory, names):
    directory.mkdir(parents=True, exist_ok=True)
    for name in names:
        (directory / name).write_bytes(b"")
    return directory


@pytest.fixture
def linux(monkeypatch):
    monkeypatch.setattr(_cuda.sys, "platform", "linux")


@pytest.fixture
def wheel(tmp_path):
    """``nvidia/cublas`` as the nvidia-cublas-cu12 wheel installs it on Linux."""
    package = tmp_path / "site-packages/nvidia/cublas"
    make_libraries(package / "lib", LINUX)
    return package


def spec_for(package):
    return patch.object(
        _cuda.importlib.util,
        "find_spec",
        return_value=MagicMock(submodule_search_locations=[str(package)]),
    )


def test_pip_wheel_libraries_load_dependency_first(linux, wheel):
    with spec_for(wheel), patch.object(_cuda, "_load") as load:
        assert _cuda.preload() == wheel / "lib"
    assert [call.args[0].name for call in load.call_args_list] == list(LINUX)


def test_windows_wheel_uses_its_bin_folder(monkeypatch, tmp_path):
    monkeypatch.setattr(_cuda.sys, "platform", "win32")
    package = tmp_path / "nvidia/cublas"
    make_libraries(package / "bin", WINDOWS)
    with spec_for(package):
        assert _cuda.pip_dir() == package / "bin"


def test_frozen_app_prefers_its_bundled_folder(linux, wheel, monkeypatch, tmp_path):
    app = tmp_path / "opt/parrotia"
    bundled = make_libraries(app / "cuda", LINUX)
    monkeypatch.setattr(_cuda.sys, "frozen", True, raising=False)
    monkeypatch.setattr(_cuda.sys, "executable", str(app / "parrotia-gui"))
    with spec_for(wheel), patch.object(_cuda, "_load") as load:
        assert _cuda.preload() == bundled.resolve()
    assert load.call_args_list[0].args[0] == bundled.resolve() / LINUX[0]


def test_unfrozen_python_ignores_a_cuda_folder_beside_python(
    linux, monkeypatch, tmp_path
):
    make_libraries(tmp_path / "cuda", LINUX)
    monkeypatch.setattr(_cuda.sys, "frozen", False, raising=False)
    monkeypatch.setattr(_cuda.sys, "executable", str(tmp_path / "python"))
    assert _cuda.bundled_dir() is None


def test_preload_runs_once(linux, wheel):
    with spec_for(wheel), patch.object(_cuda, "_load") as load:
        _cuda.preload()
        _cuda.preload()
    assert load.call_count == len(LINUX)


def test_missing_wheel_loads_nothing(linux):
    with (
        patch.object(
            _cuda.importlib.util, "find_spec", side_effect=ModuleNotFoundError
        ),
        patch.object(_cuda, "_load") as load,
    ):
        assert _cuda.preload() is None
    load.assert_not_called()


def test_incomplete_wheel_loads_nothing(linux, wheel):
    (wheel / "lib" / LINUX[0]).unlink()
    with spec_for(wheel), patch.object(_cuda, "_load") as load:
        assert _cuda.preload() is None
    load.assert_not_called()


def test_load_error_is_silent(linux, wheel):
    with spec_for(wheel), patch.object(_cuda, "_load", side_effect=OSError("bad ELF")):
        assert _cuda.preload() is None


def test_macos_has_no_cublas(monkeypatch, wheel):
    monkeypatch.setattr(_cuda.sys, "platform", "darwin")
    with spec_for(wheel), patch.object(_cuda, "_load") as load:
        assert _cuda.preload() is None
    load.assert_not_called()


class FakeCublas:
    """A loaded cuBLAS that reports version 12.8.4."""

    _handle = 1234

    @staticmethod
    def cublasGetProperty(prop, pointer):
        ctypes.cast(pointer, ctypes.POINTER(ctypes.c_int)).contents.value = (12, 8, 4)[
            prop
        ]
        return 0


def test_check_reports_the_copy_ctranslate2_will_open(linux, wheel):
    with (
        spec_for(wheel),
        patch.object(_cuda, "_load", return_value=FakeCublas()),
        patch.object(_cuda, "_open_by_name", return_value=FakeCublas._handle) as opened,
    ):
        report = _cuda.check()
    opened.assert_called_once_with("libcublas.so.12")
    assert report["cublas"] == "12.8.4"
    assert report["directory"] == str(wheel / "lib")
    assert report["by_name_matches"] is True
    assert report["bundled"] is False


def test_check_fails_when_the_name_resolves_elsewhere(linux, wheel):
    with (
        spec_for(wheel),
        patch.object(_cuda, "_load", return_value=FakeCublas()),
        patch.object(_cuda, "_open_by_name", return_value=999),
    ):
        with pytest.raises(RuntimeError, match="did not return the copy"):
            _cuda.check()


def test_check_fails_without_cublas(linux):
    with patch.object(_cuda.importlib.util, "find_spec", return_value=None):
        with pytest.raises(RuntimeError, match="No complete cuBLAS"):
            _cuda.check()


@pytest.mark.skipif(
    importlib.util.find_spec("faster_whisper") is None,
    reason="faster-whisper not installed",
)
@pytest.mark.parametrize(("device", "expected"), [("cuda", 1), ("auto", 1), ("cpu", 0)])
@patch("faster_whisper.WhisperModel")
def test_gpu_capable_model_loads_preload_cublas_first(MockWhisper, device, expected):
    with patch.object(_cuda, "preload") as preload:
        Transcriber(backend="faster-whisper")._load_model("tiny", device, "auto")
    assert preload.call_count == expected
