"""Build a self-contained x64 Windows bundle and per-user Inno Setup installer.

``--cuda`` builds the GPU edition instead: the same app plus NVIDIA's pinned
cuBLAS in ``cuda/`` (see packaging/cuda_libs.py), compiled to
``ParrotIA-<version>-windows-x64-cuda-setup.exe``. Both editions share one
AppId, so either one replaces the other in place.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "packaging"))

from parrotia import __version__  # noqa: E402
from parrotia.transcriber import SUPPORTED_EXTENSIONS  # noqa: E402
import cuda_libs  # noqa: E402
import l10n  # noqa: E402


def registry_entries() -> str:
    lines = []
    for extension in SUPPORTED_EXTENSIONS:
        key = rf"Software\Classes\SystemFileAssociations\{extension}\shell\ParrotIA.Transcribe"
        prefix = f'Root: HKCU; Subkey: "{key}"; '
        lines.extend(
            [
                prefix + 'ValueType: string; ValueName: ""; '
                'ValueData: "{cm:ExplorerVerb}"; Tasks: explorer; Flags: uninsdeletekey',
                prefix + 'ValueType: string; ValueName: "Icon"; '
                r'ValueData: """{app}\parrotia-gui.exe"",0"; Tasks: explorer',
                prefix + 'ValueType: string; ValueName: "MultiSelectModel"; '
                'ValueData: "Player"; Tasks: explorer',
                prefix + 'ValueType: string; ValueName: "NeverDefault"; '
                'ValueData: ""; Tasks: explorer',
                (
                    rf'Root: HKCU; Subkey: "{key}\command"; ValueType: string; ValueName: ""; '
                    r'ValueData: """{app}\parrotia-gui.exe"" --shell ""%1"""; Tasks: explorer'
                ),
            ]
        )
    return "\n".join(lines) + "\n"


def find_compiler() -> str:
    compiler = shutil.which("ISCC.exe")
    if compiler:
        return compiler
    for location in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        base = Path(os.environ.get(location, "C:/"))
        for relative in (
            "Inno Setup 7/ISCC.exe",
            "Programs/Inno Setup 7/ISCC.exe",
            "Inno Setup 6/ISCC.exe",
            "Programs/Inno Setup 6/ISCC.exe",
        ):
            candidate = base / relative
            if candidate.is_file():
                return str(candidate)
    raise SystemExit(
        "Install Inno Setup 6 or newer, or pass --iscc <path-to-ISCC.exe>."
    )


def build_bundle(generated: Path) -> None:
    """Freeze the app into dist/ParrotIA with the version resource that signing checks."""
    version = tuple(int(part) for part in __version__.split(".")) + (0,)
    (generated / "version-info.txt").write_text(
        "VSVersionInfo(ffi=FixedFileInfo("
        f"filevers={version!r}, prodvers={version!r}, mask=0x3f, flags=0, "
        "OS=0x40004, fileType=1, subtype=0, date=(0, 0)), "
        "kids=[StringFileInfo([StringTable('040904B0', ["
        "StringStruct('CompanyName', 'Igor Bispo'), "
        "StringStruct('FileDescription', 'ParrotIA local transcription'), "
        f"StringStruct('FileVersion', '{__version__}'), "
        "StringStruct('ProductName', 'ParrotIA'), "
        f"StringStruct('ProductVersion', '{__version__}')"
        "]) ]), VarFileInfo([VarStruct('Translation', [1033, 1200])])])",
        encoding="utf-8",
    )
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
            str(generated / "pyinstaller"),
            str(ROOT / "packaging/ParrotIA.spec"),
        ],
        cwd=ROOT,
        check=True,
    )
    # Licenses require notices (and a source offer for LGPL/GPL libraries) to ship
    # with every copy, so write them into the bundle before it is packaged.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import third_party

    third_party.write_notices(ROOT / "dist/ParrotIA")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--iscc", help="Path to the Inno Setup 6 compiler.")
    stages = parser.add_mutually_exclusive_group()
    stages.add_argument(
        "--bundle-only",
        action="store_true",
        help="Build and smoke-test the frozen app, but do not compile the installer.",
    )
    stages.add_argument(
        "--installer-only",
        action="store_true",
        help=(
            "Reuse dist/ParrotIA (for example after signing parrotia-gui.exe), "
            "re-run the smoke test on it, and compile the installer."
        ),
    )
    parser.add_argument(
        "--cuda",
        action="store_true",
        help="Build the GPU edition: add NVIDIA cuBLAS and check that it loads.",
    )
    args = parser.parse_args()
    if sys.platform != "win32" or sys.maxsize <= 2**32:
        parser.error("Build with 64-bit Python on Windows.")
    compiler = None if args.bundle_only else (args.iscc or find_compiler())
    generated = ROOT / "build/windows"
    generated.mkdir(parents=True, exist_ok=True)
    registry = generated / "file-associations.iss"
    registry.write_text(registry_entries(), encoding="utf-8")
    languages = generated / "languages.iss"
    # Inno Setup reads includes as UTF-8 only with a BOM.
    languages.write_text(l10n.render_inno_languages(), encoding="utf-8-sig")
    if args.installer_only:
        if not (ROOT / "dist/ParrotIA/parrotia-gui.exe").is_file():
            parser.error("--installer-only needs a bundle from --bundle-only first.")
    else:
        build_bundle(generated)
    # Check the actual frozen executable, not the developer's Python environment.
    report = generated / "smoke-test.json"
    result = subprocess.run(
        [
            str(ROOT / "dist/ParrotIA/parrotia-gui.exe"),
            "--smoke-test",
            str(report),
        ],
        cwd=generated,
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
    bundle = ROOT / "dist/ParrotIA"
    cuda_dir = bundle / cuda_libs.BUNDLED_FOLDER
    if args.cuda:
        cuda_libs.fetch("windows-x64", cuda_dir)
        cuda_libs.guard(bundle)
        cuda_libs.check_frozen(
            bundle / "parrotia-gui.exe", generated / "check-cuda.json"
        )
    elif cuda_dir.exists():
        # The CPU edition never ships cuBLAS, even after a GPU build.
        shutil.rmtree(cuda_dir)
    if compiler:
        subprocess.run(
            [
                compiler,
                f"/DAppVersion={__version__}",
                f"/DRegistryFile={registry}",
                f"/DLanguagesFile={languages}",
                *(["/DCudaEdition"] if args.cuda else []),
                str(ROOT / "packaging/windows/installer.iss"),
            ],
            cwd=ROOT,
            check=True,
        )
        print(f"Installer: {ROOT / 'dist/installer'}")


if __name__ == "__main__":
    main()
