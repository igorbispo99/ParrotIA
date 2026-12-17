"""Native packaging rejects corrupt or escaping upstream inputs before staging."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import io
import sys
import tarfile
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]


def load(name):
    spec = importlib.util.spec_from_file_location(
        name, ROOT / "snap/local" / (name + ".py")
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


native = load("build_native")
replacement = load("replace_native")


@pytest.mark.skipif(
    sys.version_info < (3, 12), reason="core24 native builder uses Python 3.12"
)
def test_source_checksum_rejects_tampering(tmp_path):
    archive = tmp_path / "source.tar"
    archive.write_bytes(b"upstream source")
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    native.verify(archive, digest)
    archive.write_bytes(b"tampered source")
    with pytest.raises(ValueError, match="checksum mismatch"):
        native.verify(archive, digest)


@pytest.mark.skipif(
    sys.version_info < (3, 12), reason="core24 extraction requires the data filter"
)
def test_source_archive_rejects_parent_traversal(tmp_path):
    archive = tmp_path / "source.tar"
    with tarfile.open(archive, "w") as output:
        member = tarfile.TarInfo("upstream/../../outside")
        member.size = 4
        output.addfile(member, io.BytesIO(b"evil"))
    with pytest.raises(ValueError, match="Unsafe archive"):
        native.extract(archive, tmp_path / "source")
    assert not (tmp_path / "outside").exists()


@pytest.mark.skipif(
    sys.version_info < (3, 12), reason="core24 extraction requires the data filter"
)
def test_source_archive_rejects_escaping_symlinks(tmp_path):
    archive = tmp_path / "source.tar"
    with tarfile.open(archive, "w") as output:
        member = tarfile.TarInfo("upstream/link")
        member.type = tarfile.SYMTYPE
        member.linkname = "../../outside"
        output.addfile(member)
    with pytest.raises(tarfile.FilterError):
        native.extract(archive, tmp_path / "source")


def test_installed_record_cannot_delete_outside_part(tmp_path):
    install = tmp_path / "install"
    install.mkdir()
    owned = install / "owned"
    owned.write_text("keep until all paths pass validation")
    outside = tmp_path / "outside"
    outside.write_text("private")
    dist = SimpleNamespace(
        files=["owned", "../outside"], locate_file=lambda p: install / p
    )
    with pytest.raises(ValueError, match="Unsafe installed RECORD"):
        replacement.uninstall(dist, install)
    assert owned.exists()
    assert outside.read_text() == "private"


def test_native_wheel_rejects_traversal_before_writing(tmp_path):
    wheel = tmp_path / "native.whl"
    with zipfile.ZipFile(wheel, "w") as output:
        output.writestr("av/okay.py", "")
        output.writestr("../outside", "evil")
    with pytest.raises(ValueError, match="Unsupported native wheel"):
        replacement.install_wheel(wheel, tmp_path / "site")
    assert not (tmp_path / "outside").exists()
    assert not (tmp_path / "site/av/okay.py").exists()


def test_replacement_removes_bootstrap_bundles_and_installs_built_runtime(tmp_path):
    install = tmp_path / "install"
    site = install / "lib/python3.12/site-packages"
    wheels = tmp_path / "wheels"
    wheels.mkdir()
    for name in ["av", "numpy", "ctranslate2"]:
        metadata = site / (name + "-1.dist-info")
        metadata.mkdir(parents=True)
        (metadata / "METADATA").write_text(f"Name: {name}\nVersion: 1\n")
        bundle = site / (name + ".libs")
        bundle.mkdir()
        (bundle / "opaque.so").write_bytes(b"old wheel")
        (metadata / "RECORD").write_text(
            f"{name}-1.dist-info/METADATA,,\n{name}-1.dist-info/RECORD,,\n{name}.libs/opaque.so,,\n"
        )
        with zipfile.ZipFile(wheels / (name + "-1-built.whl"), "w") as output:
            output.writestr(name + "/__init__.py", "# built runtime")
            output.writestr(
                name + "-1.dist-info/METADATA", f"Name: {name}\nVersion: 1\n"
            )
            output.writestr(name + "-1.dist-info/RECORD", "")
    replacement.replace(install, wheels)
    for name in ["av", "numpy", "ctranslate2"]:
        assert not (site / (name + ".libs")).exists()
        assert (site / name / "__init__.py").read_text() == "# built runtime"


def fake_cublas_wheel(path, *, license=True):
    with zipfile.ZipFile(path, "w") as output:
        output.writestr("nvidia/cublas/include/cublas_v2.h", "// header")
        output.writestr("nvidia/cublas/include/__init__.py", "")
        output.writestr("nvidia/cublas/lib/libcublas.so.12", b"\x7fELF cublas")
        output.writestr("nvidia/cublas/lib/libcublasLt.so.12", b"\x7fELF cublasLt")
        output.writestr("nvidia/cublas/lib/libnvblas.so.12", b"\x7fELF unused")
        output.writestr("../outside", "never extracted")
        if license:
            output.writestr("nvidia_cublas_cu12-1.dist-info/License.txt", "EULA")


def test_cublas_staging_takes_only_runtime_headers_and_license(tmp_path):
    wheel = tmp_path / "cublas.whl"
    fake_cublas_wheel(wheel)
    include, component, notices = (tmp_path / n for n in ("inc", "comp", "notes"))
    native.stage_cublas(wheel, include, component, notices)
    assert sorted(p.name for p in include.iterdir()) == ["cublas_v2.h"]
    assert sorted(p.name for p in (component / "lib").iterdir()) == [
        "libcublas.so.12",
        "libcublasLt.so.12",
    ]
    # NVIDIA binaries are copied byte for byte.
    assert (component / "lib/libcublas.so.12").read_bytes() == b"\x7fELF cublas"
    eula = component / "share/doc/parrotia-cuda/NVIDIA-CUDA-EULA.txt"
    assert eula.read_text() == "EULA"
    assert (notices / "NVIDIA-CUDA-EULA.txt").read_text() == "EULA"
    assert not (tmp_path / "outside").exists()


def test_cublas_staging_requires_nvidia_license(tmp_path):
    wheel = tmp_path / "cublas.whl"
    fake_cublas_wheel(wheel, license=False)
    with pytest.raises(ValueError, match="NVIDIA license"):
        native.stage_cublas(wheel, tmp_path / "i", tmp_path / "c", tmp_path / "n")


def test_cpu_snap_rejects_load_time_gpu_libraries():
    dynamic = """
 0x0000000000000001 (NEEDED)             Shared library: [libspdlog.so.1]
 0x0000000000000001 (NEEDED)             Shared library: [libstdc++.so.6]
 0x0000000000000001 (NEEDED)             Shared library: [libcublas.so.12]
 0x0000000000000001 (NEEDED)             Shared library: [libcuda.so.1]
 0x000000000000000e (SONAME)             Library soname: [libctranslate2.so.4]
"""
    assert native.cuda_dependencies(dynamic) == ["libcublas.so.12", "libcuda.so.1"]
    assert native.cuda_dependencies(dynamic.replace("cu", "xx")) == []


def test_cuda_toolkit_is_pinned_for_every_snap_platform():
    lock = json.loads((ROOT / "snap/cuda-sources.json").read_text())
    for platform in ("amd64", "arm64"):
        assert native.cuda_platform(lock, platform)["toolkit"]
    with pytest.raises(ValueError, match="No pinned CUDA toolkit"):
        native.cuda_platform(lock, "riscv64")
