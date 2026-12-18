"""Exercise Snap staging and the shared command chain without downloading models."""

from __future__ import annotations

import importlib.util
import hashlib
import json
import os
import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "snap_stage", ROOT / "snap/local/stage.py"
)
snap_stage = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(snap_stage)


def test_version_does_not_import_application(tmp_path):
    source = tmp_path / "src/parrotia"
    source.mkdir(parents=True)
    (source / "__init__.py").write_text(
        '__version__ = "9.8.7"\nraise RuntimeError("must not import")\n'
    )
    assert snap_stage.version(tmp_path) == "9.8.7"


def test_inventory_preserves_nested_notices_and_rejects_outside_files(tmp_path):
    install = tmp_path / "install"
    site = install / "lib/python3.12/site-packages"
    metadata = site / "example-1.0.dist-info"
    metadata.mkdir(parents=True)
    (metadata / "METADATA").write_text(
        "Metadata-Version: 2.4\nName: example\nVersion: 1.0\nLicense-Expression: MIT\n"
    )
    notice = metadata / "licenses/native/NOTICE"
    notice.parent.mkdir(parents=True)
    notice.write_text("native notice")
    outside = tmp_path / "LICENSE-private"
    outside.write_text("must not copy")
    (metadata / "RECORD").write_text(
        "example-1.0.dist-info/licenses/native/NOTICE,,\n"
        "../../../../LICENSE-private,,\n"
    )
    result = snap_stage.inventory(install)
    assert result[0]["license_expression"] == "MIT"
    assert len(result[0]["notices"]) == 1
    assert (install / result[0]["notices"][0]).read_text() == "native notice"
    assert outside.read_text() == "must not copy"


def test_inventory_uses_versioned_supplemental_text(tmp_path):
    install = tmp_path / "install"
    metadata = install / "lib/python3.12/site-packages/tokenizers-1.dist-info"
    metadata.mkdir(parents=True)
    (metadata / "METADATA").write_text("Name: tokenizers\nVersion: 1\n")
    supplemental = tmp_path / "supplemental"
    supplemental.mkdir()
    (supplemental / "tokenizers-LICENSE.txt").write_text("upstream Apache text")
    records = snap_stage.inventory(install, supplemental)
    assert len(records[0]["notices"]) == 1
    assert (install / records[0]["notices"][0]).read_text() == "upstream Apache text"


@pytest.mark.parametrize("tamper", [False, True])
def test_staging_includes_source_and_inventory_without_workspace_secrets(
    tmp_path, tamper
):
    source = tmp_path / "source"
    source.mkdir()
    for name in ("src/parrotia", "snap", "packaging"):
        shutil.copytree(
            ROOT / name, source / name, ignore=shutil.ignore_patterns("__pycache__")
        )
    for name in (
        "pyproject.toml",
        "MANIFEST.in",
        "LICENSE",
        "README.md",
        "CHANGELOG.md",
        "requirements.txt",
    ):
        shutil.copy2(ROOT / name, source / name)
    (source / ".env").write_text("PRIVATE=secret")
    install = tmp_path / "install"
    metadata = install / "lib/python3.12/site-packages/demo-1.dist-info"
    metadata.mkdir(parents=True)
    (metadata / "METADATA").write_text("Name: demo\nVersion: 1\n")
    (metadata / "LICENSE").write_text("test license")
    (metadata / "RECORD").write_text("demo-1.dist-info/LICENSE,,\n")
    asset = metadata.parent / "demo/reviewed-font.ttf"
    asset.parent.mkdir()
    asset.write_bytes(b"reviewed fixture")
    (source / "snap/assets.json").write_text(
        json.dumps(
            [
                {
                    "path": "demo/reviewed-font.ttf",
                    "sha256": hashlib.sha256(asset.read_bytes()).hexdigest(),
                }
            ]
        )
    )
    if tamper:
        asset.write_bytes(b"changed asset")
        with pytest.raises(RuntimeError, match="Embedded asset changed"):
            snap_stage.stage(source, install)
        return
    snap_stage.stage(source, install)
    records = json.loads(
        (install / "share/doc/parrotia/python-dependencies.json").read_text()
    )
    assert records[0]["name"] == "demo"
    with tarfile.open(install / "share/doc/parrotia/parrotia-source.tar.gz") as archive:
        names = archive.getnames()
    assert (install / "etc/fonts/parrotia.conf").read_bytes() == (
        source / "snap/local/fonts.conf"
    ).read_bytes()
    assert "snap/local/fonts.conf" in names
    assert "snap/snapcraft.yaml" in names
    assert "src/parrotia/transcriber.py" in names
    assert ".env" not in names
    assert not any("__pycache__" in name for name in names)
    if os.name != "nt":
        assert (install / "bin/parrotia-env").stat().st_mode & 0o111


@pytest.mark.skipif(os.name == "nt", reason="Run POSIX launcher checks on Linux")
@pytest.mark.parametrize("triplet", ["x86_64-linux-gnu", "aarch64-linux-gnu"])
def test_launcher_uses_persistent_cache_and_preserves_arguments(tmp_path, triplet):
    common = tmp_path / "common with spaces"
    snap = tmp_path / "snap"
    native = snap / "usr/lib" / triplet
    native.mkdir(parents=True)
    env = dict(
        os.environ,
        SNAP=str(snap),
        SNAP_USER_COMMON=str(common),
        SNAP_COMPONENTS=str(tmp_path / "no components"),
        SNAP_LIBRARY_PATH="/var/lib/snapd/lib/gl",
        PARROTIA_CUDA_COMPONENT="/inherited/must/be/cleared",
        LD_LIBRARY_PATH="/inherited/library",
        FONTCONFIG_FILE="/broken/host/fonts.conf",
        FONTCONFIG_PATH="/broken/host/fonts",
    )
    result = subprocess.run(
        [
            "sh",
            str(ROOT / "snap/local/command-chain"),
            "/bin/sh",
            "-c",
            'printf "%s\\n" "$HF_HUB_CACHE" "$HF_HUB_DISABLE_TELEMETRY" "$PYTHONNOUSERSITE" "$1" "$LD_LIBRARY_PATH" "$FONTCONFIG_FILE" "$FONTCONFIG_PATH" "[$PARROTIA_CUDA_COMPONENT]"',
            "check",
            "audio with spaces.wav",
        ],
        env=env,
        text=True,
        capture_output=True,
        check=True,
    )
    assert result.stdout.splitlines() == [
        str(common / "huggingface/hub"),
        "1",
        "1",
        "audio with spaces.wav",
        f"{snap}/usr/lib:{native}:/inherited/library",
        f"{snap}/etc/fonts/parrotia.conf",
        f"{snap}/etc/fonts",
        "[]",
    ]
    assert (common / "huggingface/hub").is_dir()


@pytest.mark.skipif(os.name == "nt", reason="Run POSIX launcher checks on Linux")
def test_launcher_adds_cuda_component_and_host_driver(tmp_path):
    snap = tmp_path / "snap"
    (snap / "usr/lib").mkdir(parents=True)
    components = tmp_path / "components/42"
    (components / "cuda/lib").mkdir(parents=True)
    env = dict(
        os.environ,
        SNAP=str(snap),
        SNAP_USER_COMMON=str(tmp_path / "common"),
        SNAP_COMPONENTS=str(components),
        SNAP_LIBRARY_PATH="/var/lib/snapd/lib/gl:/var/lib/snapd/lib/gl32",
    )
    env.pop("LD_LIBRARY_PATH", None)
    result = subprocess.run(
        [
            "sh",
            str(ROOT / "snap/local/command-chain"),
            "/bin/sh",
            "-c",
            'printf "%s\\n" "$LD_LIBRARY_PATH" "$PARROTIA_CUDA_COMPONENT"',
        ],
        env=env,
        text=True,
        capture_output=True,
        check=True,
    )
    assert result.stdout.splitlines() == [
        f"{snap}/usr/lib:{components}/cuda/lib"
        ":/var/lib/snapd/lib/gl:/var/lib/snapd/lib/gl32",
        f"{components}/cuda",
    ]


def test_cuda_component_matches_its_pinned_inputs():
    yaml = pytest.importorskip("yaml")

    project = yaml.safe_load((ROOT / "snap/snapcraft.yaml").read_text())
    lock = json.loads((ROOT / "snap/cuda-sources.json").read_text())
    component = project["components"]["cuda"]
    assert component["type"] == "standard"
    assert str(component["version"]) == lock["cublas_version"]
    assert set(lock["platforms"]) == set(project["platforms"])
    organize = project["parts"]["native-runtime"]["organize"]
    assert set(organize.values()) == {"(component/cuda)/lib", "(component/cuda)/share"}
    assert "-cuda-component" in project["parts"]["native-runtime"]["prime"]
    for app in project["apps"].values():
        assert "opengl" in app["plugs"]
    versions = None
    for name, platform in lock["platforms"].items():
        packages = {p["name"]: p["version"] for p in platform["toolkit"]}
        assert versions in (None, packages), name  # same toolkit everywhere
        versions = packages
        for package in platform["toolkit"]:
            assert package["url"].startswith(
                f"{lock['repository']}/{platform['repository_architecture']}/"
            )
            assert len(package["sha256"]) == 64
        assert any(
            p.startswith("cuda-nvcc-" + lock["cuda"].replace(".", "-"))
            for p in packages
        )
        wheel = platform["cublas"]
        assert wheel["name"].startswith(f"nvidia_cublas_cu12-{lock['cublas_version']}-")
        assert wheel["url"].endswith("/" + wheel["name"])
        assert len(wheel["sha256"]) == 64
        assert platform["cuda_architectures"]
    destinations = {
        s["destination"]
        for s in json.loads((ROOT / "snap/native-sources.json").read_text())["sources"]
    }
    assert {"ctranslate2/third_party/thrust", "ctranslate2/third_party/cutlass"} <= (
        destinations
    )


def test_gui_desktop_file_matches_snap_app_name():
    """snapd's portal-info resolves DesktopFile from meta/gui/<app>.desktop."""
    yaml = pytest.importorskip("yaml")
    from configparser import ConfigParser

    project = yaml.safe_load((ROOT / "snap/snapcraft.yaml").read_text(encoding="utf-8"))
    assert "gui" in project["apps"]
    assert project["apps"]["gui"]["common-id"] == "io.github.igorbispo99.ParrotIA"
    desktop_path = ROOT / "snap/gui/gui.desktop"
    assert desktop_path.is_file()
    assert not (ROOT / "snap/gui/parrotia.desktop").exists()
    desktop = ConfigParser(interpolation=None)
    desktop.read(desktop_path, encoding="utf-8")
    assert desktop["Desktop Entry"]["Exec"].startswith("parrotia.gui")
