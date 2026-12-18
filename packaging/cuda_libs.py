"""Bundle NVIDIA's pinned cuBLAS and check what CTranslate2 needs from CUDA.

The Microsoft Store package and the GPU editions (Windows installer, Linux
DEB/RPM) ship cuBLAS 12 in a ``cuda`` folder beside the executable; ParrotIA
loads it from there before the first GPU model (see ``src/parrotia/_cuda.py``).
cuDNN is not needed: CTranslate2 4.6.3+ wheels are built without it.

    python packaging/cuda_libs.py fetch --platform windows-x64 --dest dist/ParrotIA/cuda
    python packaging/cuda_libs.py guard dist/ParrotIA
    python packaging/cuda_libs.py check dist/ParrotIA/parrotia-gui.exe build/check-cuda.json

``fetch`` downloads the wheel pinned in ``packaging/cuda-sources.json`` into a
cache (``build/cuda-cache``, or ``PARROTIA_CUDA_CACHE``), checks its size and
SHA-256, and extracts only the pinned libraries and NVIDIA's license, checking
each file's SHA-256. ``guard`` fails unless the bundled CTranslate2 opens the
pinned cuBLAS by name, mentions no cuDNN, and links no CUDA library at load time,
so a CTranslate2 upgrade that changes this stops the build.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ROOT / "packaging/cuda-sources.json"
LICENSE_NAME = "NVIDIA-CUDA-EULA.txt"
# Folder beside the executable; must match parrotia._cuda.BUNDLED_FOLDER.
BUNDLED_FOLDER = "cuda"
# Libraries CTranslate2 must not need when it is loaded (they are opened lazily).
CUDA_LINK_PATTERN = re.compile(
    r"^(lib)?(cublas|cuda|cudnn|cufft|curand|nccl|nvcuda)", re.I
)


def load_sources() -> dict:
    return json.loads(SOURCES.read_text(encoding="utf-8"))


def platform_pins(name: str) -> dict:
    platforms = load_sources()["platforms"]
    try:
        return platforms[name]
    except KeyError:
        raise SystemExit(
            f"No pinned cuBLAS for {name!r}; choose one of {', '.join(platforms)}"
        ) from None


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download(url: str, target: Path, size: int, digest: str) -> Path:
    """Download ``url`` to ``target`` unless a verified copy is already there."""
    if target.is_file() and target.stat().st_size == size and sha256(target) == digest:
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".partial")
    print(f"Downloading {url}", flush=True)
    with urllib.request.urlopen(url, timeout=60) as response, partial.open("wb") as out:
        shutil.copyfileobj(response, out, 1 << 20)
    actual_size, actual = partial.stat().st_size, sha256(partial)
    if actual_size != size or actual != digest:
        partial.unlink()
        raise SystemExit(
            f"{target.name}: expected {size} bytes with SHA-256 {digest}, "
            f"got {actual_size} bytes with {actual}"
        )
    partial.replace(target)
    return target


def _extract(archive: zipfile.ZipFile, member: str, target: Path, digest: str) -> None:
    partial = target.with_name(target.name + ".partial")
    with archive.open(member) as source, partial.open("wb") as out:
        shutil.copyfileobj(source, out, 1 << 20)
    actual = sha256(partial)
    if actual != digest:
        partial.unlink()
        raise SystemExit(f"{member}: expected SHA-256 {digest}, got {actual}")
    partial.replace(target)


def fetch(platform: str, dest: Path, cache: Path | None = None) -> Path:
    """Put the pinned cuBLAS libraries, NVIDIA's license and the pins in ``dest``."""
    pins = platform_pins(platform)
    wheel = pins["wheel"]
    cache = cache or Path(
        os.environ.get("PARROTIA_CUDA_CACHE") or ROOT / "build/cuda-cache"
    )
    archive_path = download(
        wheel["url"], cache / wheel["name"], wheel["size"], wheel["sha256"]
    )
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    with zipfile.ZipFile(archive_path) as archive:
        for library in pins["libraries"]:
            _extract(
                archive,
                f"{pins['library_dir']}/{library['name']}",
                dest / library["name"],
                library["sha256"],
            )
        _extract(
            archive,
            pins["license"]["member"],
            dest / LICENSE_NAME,
            pins["license"]["sha256"],
        )
    sources = load_sources()
    record = {
        "cublas_version": sources["cublas_version"],
        "platform": platform,
        **pins,
    }
    (dest / "cuda-sources.json").write_text(
        json.dumps(record, indent=2) + "\n", encoding="utf-8"
    )
    print(f"cuBLAS {sources['cublas_version']} for {platform}: {dest}")
    return dest


def ctranslate2_library(bundle: Path) -> Path:
    patterns = ("ctranslate2.dll", "libctranslate2*.so*")
    # PyInstaller may add symlinks to the same file.
    found = sorted({p.resolve() for pattern in patterns for p in bundle.rglob(pattern)})
    if len(found) != 1:
        raise SystemExit(f"Expected one CTranslate2 library in {bundle}, found {found}")
    return found[0]


def linked_libraries(library: Path) -> list[str]:
    """Libraries the dynamic loader must find when ``library`` itself is loaded."""
    if library.suffix == ".dll":
        import pefile  # a PyInstaller dependency on Windows

        pe = pefile.PE(str(library), fast_load=True)
        pe.parse_data_directories(
            directories=[
                pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"],
                pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_DELAY_IMPORT"],
            ]
        )
        entries = getattr(pe, "DIRECTORY_ENTRY_IMPORT", []) + getattr(
            pe, "DIRECTORY_ENTRY_DELAY_IMPORT", []
        )
        return [entry.dll.decode() for entry in entries]
    output = subprocess.run(
        ["objdump", "-p", str(library)], capture_output=True, text=True, check=True
    ).stdout
    return re.findall(r"^\s*NEEDED\s+(\S+)", output, re.M)


def guard_problems(data: bytes, linked: list[str], cublas_name: str) -> list[str]:
    problems = []
    if cublas_name.encode() not in data:
        problems.append(
            f"does not open {cublas_name}; the bundled cuBLAS would be unused"
        )
    if b"cudnn" in data.lower():
        problems.append("mentions cuDNN, which the packages do not ship")
    cuda_linked = [name for name in linked if CUDA_LINK_PATTERN.match(name)]
    if cuda_linked:
        problems.append(f"links CUDA libraries at load time: {cuda_linked}")
    return problems


def guard(bundle: Path) -> None:
    library = ctranslate2_library(bundle)
    cublas_name = "cublas64_12.dll" if library.suffix == ".dll" else "libcublas.so.12"
    problems = guard_problems(
        library.read_bytes(), linked_libraries(library), cublas_name
    )
    if problems:
        raise SystemExit(f"{library}: " + "; ".join(problems))
    print(
        f"{library.name}: opens {cublas_name} on first GPU use; no cuDNN; no CUDA link"
    )


def check_frozen(executable: Path, report: Path) -> dict:
    """Run the frozen app's ``--check-cuda`` and require the bundled, pinned cuBLAS."""
    report.unlink(missing_ok=True)
    result = subprocess.run(
        [str(executable), "--check-cuda", str(report)], timeout=120, check=False
    )
    text = report.read_text(encoding="utf-8") if report.exists() else ""
    if result.returncode:
        raise SystemExit(text or f"--check-cuda failed (exit {result.returncode})")
    data = json.loads(text)
    # cublasGetProperty reports major.minor.patch, without the build number.
    expected = ".".join(load_sources()["cublas_version"].split(".")[:3])
    if not data.get("bundled") or data.get("cublas") != expected:
        raise SystemExit(f"Expected the bundled cuBLAS {expected}, got {data}")
    print(json.dumps(data, indent=2))
    return data


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    fetch_parser = commands.add_parser("fetch", help="extract the pinned cuBLAS")
    fetch_parser.add_argument("--platform", required=True)
    fetch_parser.add_argument("--dest", type=Path, required=True)
    fetch_parser.add_argument("--cache", type=Path)
    guard_parser = commands.add_parser("guard", help="check the bundled CTranslate2")
    guard_parser.add_argument("bundle", type=Path)
    check_parser = commands.add_parser(
        "check", help="run a frozen app's --check-cuda and verify the result"
    )
    check_parser.add_argument("executable", type=Path)
    check_parser.add_argument("report", type=Path)
    args = parser.parse_args()
    if args.command == "fetch":
        fetch(args.platform, args.dest, args.cache)
    elif args.command == "guard":
        guard(args.bundle)
    else:
        check_frozen(args.executable, args.report)


if __name__ == "__main__":
    sys.exit(main())
