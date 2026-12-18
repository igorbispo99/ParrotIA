"""The bundled cuBLAS must match its pins, and CTranslate2 must still need only it."""

from __future__ import annotations

import hashlib
import json
import runpy
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
cuda_libs = runpy.run_path(str(ROOT / "packaging/cuda_libs.py"))


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def test_pins_cover_both_platforms_with_hashes():
    sources = json.loads((ROOT / "packaging/cuda-sources.json").read_text())
    assert set(sources["platforms"]) == {"windows-x64", "linux-x86_64"}
    for pins in sources["platforms"].values():
        assert pins["wheel"]["url"].startswith("https://files.pythonhosted.org/")
        assert sources["cublas_version"] in pins["wheel"]["name"]
        names = [library["name"] for library in pins["libraries"]]
        # cuBLASLt first: cuBLAS depends on it.
        assert "Lt" in names[0] and "Lt" not in names[1]
        for entry in [pins["wheel"], *pins["libraries"], pins["license"]]:
            assert len(entry["sha256"]) == 64


def test_runtime_and_build_agree_on_names():
    from parrotia import _cuda

    sources = json.loads((ROOT / "packaging/cuda-sources.json").read_text())
    platforms = sources["platforms"]
    assert tuple(lib["name"] for lib in platforms["windows-x64"]["libraries"]) == (
        _cuda.WINDOWS_LIBRARIES
    )
    assert tuple(lib["name"] for lib in platforms["linux-x86_64"]["libraries"]) == (
        _cuda.LINUX_LIBRARIES
    )
    assert cuda_libs["BUNDLED_FOLDER"] == _cuda.BUNDLED_FOLDER


def test_cuda_extra_matches_the_bundled_cublas():
    pyproject = (ROOT / "pyproject.toml").read_text()
    version = json.loads((ROOT / "packaging/cuda-sources.json").read_text())[
        "cublas_version"
    ]
    assert f'"nvidia-cublas-cu12=={version};' in pyproject
    assert "nvidia-cudnn" not in pyproject


@pytest.fixture
def fake_wheel(tmp_path, monkeypatch):
    """A tiny wheel plus pins describing it, so fetch runs without the network."""
    files = {
        "nvidia/cublas/lib/libcublasLt.so.12": b"lt",
        "nvidia/cublas/lib/libcublas.so.12": b"blas",
        "nvidia/cublas/lib/libnvblas.so.12": b"unused",
        "pkg.dist-info/License.txt": b"EULA",
    }
    cache = tmp_path / "cache"
    cache.mkdir()
    wheel = cache / "fake.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    pins = {
        "wheel": {
            "name": "fake.whl",
            "url": "https://example.invalid/fake.whl",
            "size": wheel.stat().st_size,
            "sha256": digest(wheel.read_bytes()),
        },
        "library_dir": "nvidia/cublas/lib",
        "libraries": [
            {"name": "libcublasLt.so.12", "sha256": digest(b"lt")},
            {"name": "libcublas.so.12", "sha256": digest(b"blas")},
        ],
        "license": {"member": "pkg.dist-info/License.txt", "sha256": digest(b"EULA")},
    }
    sources = {"cublas_version": "12.8.4.1", "platforms": {"test": pins}}
    # run_path returns a copy of the module globals; patch the functions' own.
    monkeypatch.setitem(cuda_libs["fetch"].__globals__, "load_sources", lambda: sources)
    return cache, pins


def test_fetch_extracts_only_pinned_files(fake_wheel, tmp_path):
    cache, _ = fake_wheel
    dest = tmp_path / "bundle/cuda"
    cuda_libs["fetch"]("test", dest, cache)
    assert sorted(p.name for p in dest.iterdir()) == [
        "NVIDIA-CUDA-EULA.txt",
        "cuda-sources.json",
        "libcublas.so.12",
        "libcublasLt.so.12",
    ]
    assert (dest / "libcublas.so.12").read_bytes() == b"blas"
    record = json.loads((dest / "cuda-sources.json").read_text())
    assert record["cublas_version"] == "12.8.4.1"


def test_fetch_rejects_a_library_that_does_not_match_its_pin(fake_wheel, tmp_path):
    cache, pins = fake_wheel
    pins["libraries"][1]["sha256"] = "0" * 64
    dest = tmp_path / "cuda"
    with pytest.raises(SystemExit, match="libcublas.so.12: expected SHA-256"):
        cuda_libs["fetch"]("test", dest, cache)
    assert not (dest / "libcublas.so.12").exists()
    assert not list(dest.glob("*.partial"))


def test_fetch_refuses_a_tampered_wheel(fake_wheel, tmp_path, monkeypatch):
    cache, pins = fake_wheel
    pins["wheel"]["sha256"] = "0" * 64

    def fake_urlopen(url, timeout):
        import io

        return io.BytesIO((cache / "fake.whl").read_bytes())

    monkeypatch.setattr(cuda_libs["urllib"].request, "urlopen", fake_urlopen)
    with pytest.raises(SystemExit, match="fake.whl: expected"):
        cuda_libs["fetch"]("test", tmp_path / "cuda", cache)
    assert not (cache / "fake.whl.partial").exists()


def test_unknown_platform_is_refused():
    with pytest.raises(SystemExit, match="No pinned cuBLAS"):
        cuda_libs["platform_pins"]("solaris")


GUARD = cuda_libs["guard_problems"]


def test_guard_accepts_upstream_ctranslate2():
    data = b"...cublas64_12.dll...nvcuda.dll..."
    assert GUARD(data, ["KERNEL32.dll", "libiomp5md.dll"], "cublas64_12.dll") == []


def test_guard_rejects_a_different_cublas_major():
    problems = GUARD(b"cublas64_13.dll", [], "cublas64_12.dll")
    assert problems and "does not open cublas64_12.dll" in problems[0]


def test_guard_rejects_cudnn():
    problems = GUARD(b"libcublas.so.12 libcudnn.so.9", [], "libcublas.so.12")
    assert any("cuDNN" in p for p in problems)


def test_guard_rejects_cuda_linked_at_load_time():
    problems = GUARD(
        b"libcublas.so.12", ["libc.so.6", "libcudart.so.12"], "libcublas.so.12"
    )
    assert any("libcudart.so.12" in p for p in problems)
