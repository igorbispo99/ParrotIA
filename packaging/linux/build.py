"""Build self-contained Linux x86-64 / ARM64 DEB and RPM desktop packages.

Build on Ubuntu 22.04 (glibc 2.35) for compatibility with newer distributions.
Requires dpkg-deb, rpmbuild, and an X display (xvfb-run on CI).

``--cuda`` (x86-64 only) also builds the GPU edition, ``parrotia-cuda``: the same
app plus NVIDIA's pinned cuBLAS in ``/opt/parrotia/cuda`` (packaging/cuda_libs.py).
The two packages conflict and replace each other, so installing one swaps it in.
"""

from __future__ import annotations

import argparse
import platform
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "packaging"))

from parrotia import __version__  # noqa: E402
import cuda_libs  # noqa: E402

CPU_PACKAGE = "parrotia"
GPU_PACKAGE = "parrotia-cuda"


def package_architectures(machine: str) -> tuple[str, str]:
    """Return Debian and RPM architecture names for a native build."""
    architectures = {
        "x86_64": ("amd64", "x86_64"),
        "amd64": ("amd64", "x86_64"),
        "aarch64": ("arm64", "aarch64"),
        "arm64": ("arm64", "aarch64"),
    }
    try:
        return architectures[machine.lower()]
    except KeyError:
        raise ValueError(f"Unsupported Linux architecture: {machine}") from None


def stage_package(bundle: Path, stage: Path) -> None:
    """Stage only application-owned paths; never claim system directories."""
    shutil.copytree(bundle, stage / "opt/parrotia", symlinks=True)
    launchers = stage / "usr/bin"
    launchers.mkdir(parents=True)
    launcher = launchers / "parrotia-gui"
    launcher.write_text(
        '#!/bin/sh\nexec /opt/parrotia/parrotia-gui "$@"\n', encoding="utf-8"
    )
    launcher.chmod(0o755)
    applications = stage / "usr/share/applications"
    applications.mkdir(parents=True)
    shutil.copy2(ROOT / "packaging/linux/parrotia.desktop", applications)
    # Lets file managers offer "Open With" without outranking media players.
    mime_packages = stage / "usr/share/mime/packages"
    mime_packages.mkdir(parents=True)
    shutil.copy2(
        ROOT / "packaging/linux/parrotia-mime.xml", mime_packages / "parrotia.xml"
    )
    # Dolphin's one-click right-click action.
    service_menus = stage / "usr/share/kio/servicemenus"
    service_menus.mkdir(parents=True)
    shutil.copy2(
        ROOT / "packaging/linux/parrotia-servicemenu.desktop",
        service_menus / "parrotia.desktop",
    )
    icons = stage / "usr/share/icons/hicolor/256x256/apps"
    icons.mkdir(parents=True)
    shutil.copy2(ROOT / "src/parrotia/assets/parrotia.png", icons)
    docs = stage / "usr/share/doc/parrotia"
    docs.mkdir(parents=True)
    shutil.copy2(ROOT / "LICENSE", docs / "copyright")


def other_edition(name: str) -> str:
    """The package that installs the same files as ``name``."""
    return CPU_PACKAGE if name == GPU_PACKAGE else GPU_PACKAGE


def edition_description(name: str) -> str:
    if name == GPU_PACKAGE:
        return " GPU edition: includes NVIDIA cuBLAS for CUDA transcription.\n"
    return ""


def build_deb(
    stage: Path, output: Path, architecture: str, name: str = CPU_PACKAGE
) -> None:
    control = stage / "DEBIAN"
    control.mkdir()
    size = sum(p.stat().st_size for p in stage.rglob("*") if p.is_file()) // 1024
    (control / "control").write_text(
        f"Package: {name}\n"
        f"Version: {__version__}\n"
        f"Section: sound\nPriority: optional\nArchitecture: {architecture}\n"
        "Maintainer: Igor Bispo <igor.rabbit99@gmail.com>\n"
        f"Installed-Size: {size}\n"
        "Depends: libc6 (>= 2.35), libgcc-s1, libstdc++6, libgomp1, "
        "libx11-6, libxext6, libxrender1, libxft2, libxcb1, "
        "libfontconfig1, libfreetype6, libexpat1, zlib1g\n"
        # The editions install the same files; either one replaces the other.
        f"Conflicts: {other_edition(name)}\n"
        f"Replaces: {other_edition(name)}\n"
        "Homepage: https://github.com/igorbispo99/ParrotIA\n"
        "Description: Local audio and video transcription with Whisper\n"
        " Includes Python, the inference engine, and audio codecs.\n"
        " Models download on first use and are cached for offline transcription.\n"
        + edition_description(name),
        encoding="utf-8",
    )
    subprocess.run(
        [
            "dpkg-deb",
            "--build",
            "--root-owner-group",
            "-Zxz",
            "-z3",
            str(stage),
            str(output / f"{name}_{__version__}_{architecture}.deb"),
        ],
        check=True,
    )


def build_rpm(
    stage: Path, output: Path, work: Path, architecture: str, name: str = CPU_PACKAGE
) -> None:
    top = work / "rpmbuild"
    for directory in ("BUILD", "BUILDROOT", "RPMS", "SOURCES", "SPECS", "SRPMS"):
        (top / directory).mkdir(parents=True, exist_ok=True)
    archive = shutil.make_archive(str(top / "SOURCES/payload"), "gztar", stage)
    spec = top / f"SPECS/{name}.spec"
    spec.write_text(
        f"Name: {name}\n"
        f"Version: {__version__}\nRelease: 1\n"
        "Summary: Local audio and video transcription with Whisper\n"
        "License: AGPL-3.0-or-later\n"
        "URL: https://github.com/igorbispo99/ParrotIA\n"
        f"Source0: {Path(archive).name}\nBuildArch: {architecture}\n"
        # Private bundled libraries satisfy each other's ELF dependencies.
        # Auto-generation would incorrectly require them from system packages.
        "AutoReqProv: no\n"
        "Requires: /bin/sh, glibc >= 2.35, libgcc, libstdc++, libgomp, "
        "libX11, libXext, libXrender, libXft, libxcb, fontconfig, freetype, expat, zlib\n"
        # The editions install the same files; dnf swaps them with --allowerasing.
        f"Conflicts: {other_edition(name)}\n"
        # Bundles are already stripped by upstream wheel publishers. Rewriting
        # their ELF files can break PyInstaller's symlinked library layout.
        "%global debug_package %{nil}\n"
        "%global __os_install_post %{nil}\n"
        "%description\n"
        "Local transcription with bundled Python, Whisper inference and codecs.\n"
        "Models download on first use and are cached for offline transcription.\n"
        + edition_description(name).lstrip()
        + "%prep\n%build\n%install\n"
        "mkdir -p %{buildroot}\n"
        "tar -xzf %{SOURCE0} -C %{buildroot}\n"
        "%files\n%defattr(-,root,root,-)\n"
        "/opt/parrotia\n/usr/bin/parrotia-gui\n"
        "/usr/share/applications/parrotia.desktop\n"
        "/usr/share/kio/servicemenus/parrotia.desktop\n"
        "/usr/share/mime/packages/parrotia.xml\n"
        "/usr/share/icons/hicolor/256x256/apps/parrotia.png\n"
        "%doc /usr/share/doc/parrotia\n",
        encoding="utf-8",
    )
    subprocess.run(
        [
            "rpmbuild",
            "-bb",
            "--define",
            f"_topdir {top}",
            "--define",
            "_binary_payload w6.gzdio",
            str(spec),
        ],
        check=True,
    )
    packages = list((top / "RPMS" / architecture).glob(f"{name}-{__version__}-1.*.rpm"))
    if len(packages) != 1:
        raise RuntimeError(f"Expected one RPM, found {len(packages)}")
    shutil.copy2(packages[0], output)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--cuda",
        action="store_true",
        help="Also build the parrotia-cuda GPU edition (x86-64 only).",
    )
    args = parser.parse_args()
    if sys.platform != "linux":
        raise SystemExit("Build on Linux (Ubuntu 22.04 recommended).")
    try:
        deb_arch, rpm_arch = package_architectures(platform.machine())
    except ValueError as error:
        raise SystemExit(str(error)) from error
    if args.cuda and rpm_arch != "x86_64":
        raise SystemExit(
            "The GPU edition is x86-64 only: the ARM64 CTranslate2 wheel has no CUDA."
        )
    for command in ("dpkg-deb", "rpmbuild", "objdump"):
        if shutil.which(command) is None:
            raise SystemExit(f"Required build tool is missing: {command}")
    work = ROOT / "build/linux" / rpm_arch
    work.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--clean",
            "--distpath",
            str(ROOT / "dist"),
            "--workpath",
            str(work / "pyinstaller"),
            str(ROOT / "packaging/ParrotIA.spec"),
        ],
        cwd=ROOT,
        check=True,
    )
    bundle = ROOT / "dist/ParrotIA"
    report = work / "smoke-test.json"
    result = subprocess.run(
        [str(bundle / "parrotia-gui"), "--smoke-test", str(report)],
        timeout=120,
        check=False,
    )
    if result.returncode:
        raise SystemExit(
            report.read_text(encoding="utf-8")
            if report.exists()
            else f"Frozen app failed (exit {result.returncode})."
        )
    print(report.read_text(encoding="utf-8"))
    # Each build gets fresh staging paths without deleting existing directories.
    import tempfile

    output = ROOT / "dist/installer"
    output.mkdir(parents=True, exist_ok=True)

    def package(name: str) -> None:
        with tempfile.TemporaryDirectory(prefix="stage-", dir=work) as temporary:
            stage = Path(temporary) / "root"
            stage_package(bundle, stage)
            # Build RPM before adding Debian-only control metadata to the payload.
            build_rpm(stage, output, work, rpm_arch, name)
            build_deb(stage, output, deb_arch, name)

    package(CPU_PACKAGE)
    if args.cuda:
        cuda_libs.fetch("linux-x86_64", bundle / cuda_libs.BUNDLED_FOLDER)
        cuda_libs.guard(bundle)
        cuda_libs.check_frozen(bundle / "parrotia-gui", work / "check-cuda.json")
        package(GPU_PACKAGE)
    print(f"Linux installers: {output}")


if __name__ == "__main__":
    main()
