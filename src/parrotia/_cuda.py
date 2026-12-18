"""Find NVIDIA cuBLAS for CTranslate2 and load it before the first GPU model.

CTranslate2 links the CUDA runtime statically and opens cuBLAS by name on first
GPU use (``cublas64_12.dll`` on Windows, ``libcublas.so.12`` on Linux). Neither
loader searches where ParrotIA's copies live: a packaged (MSIX) app ignores
``PATH``, and ``dlopen`` never looks in ``site-packages/nvidia/cublas/lib``.
Loading cuBLASLt and then cuBLAS by full path first puts them in the process, so
CTranslate2's later open by name returns these copies on every platform.

Locations, in order: the ``cuda`` folder beside a frozen app's executable (the
Microsoft Store package and the GPU editions), then the ``nvidia-cublas-cu12``
wheel of a pip install (``pip install "parrotia[cuda]"``).
"""

from __future__ import annotations

import ctypes
import importlib.util
import sys
from pathlib import Path
from typing import Optional

# cuBLASLt first: cuBLAS depends on it by name.
WINDOWS_LIBRARIES = ("cublasLt64_12.dll", "cublas64_12.dll")
LINUX_LIBRARIES = ("libcublasLt.so.12", "libcublas.so.12")
# Folder beside the frozen executable that holds the bundled libraries.
BUNDLED_FOLDER = "cuda"

_preloaded: Optional[Path] = None
_attempted = False


def libraries() -> tuple:
    """Return the cuBLAS file names for this platform, dependency first."""
    if sys.platform == "win32":
        return WINDOWS_LIBRARIES
    if sys.platform.startswith("linux"):
        return LINUX_LIBRARIES
    return ()


def _complete(directory: Path) -> bool:
    names = libraries()
    return bool(names) and all((directory / name).is_file() for name in names)


def bundled_dir() -> Optional[Path]:
    """The ``cuda`` folder shipped beside a frozen app, if it holds cuBLAS."""
    if not getattr(sys, "frozen", False):
        return None
    directory = Path(sys.executable).resolve().parent / BUNDLED_FOLDER
    return directory if _complete(directory) else None


def pip_dir() -> Optional[Path]:
    """The library folder of the ``nvidia-cublas-cu12`` wheel, if installed."""
    try:
        spec = importlib.util.find_spec("nvidia.cublas")
    except (ImportError, ValueError):
        return None
    subfolder = "bin" if sys.platform == "win32" else "lib"
    for location in getattr(spec, "submodule_search_locations", None) or ():
        directory = Path(location) / subfolder
        if _complete(directory):
            return directory
    return None


def find() -> Optional[Path]:
    """Return the first folder that holds a complete cuBLAS, or None."""
    return bundled_dir() or pip_dir()


def _load(path: Path):
    if sys.platform == "win32":
        return ctypes.WinDLL(str(path))
    return ctypes.CDLL(str(path))


def preload() -> Optional[Path]:
    """Load cuBLAS by full path once; return its folder, or None if unavailable.

    Best-effort and silent: without cuBLAS, CTranslate2 reports the missing
    library itself and ParrotIA falls back to the CPU.
    """
    global _attempted, _preloaded
    if _attempted:
        return _preloaded
    _attempted = True
    directory = find()
    if directory is None:
        return None
    try:
        for name in libraries():
            _load(directory / name)
    except OSError:
        return None
    _preloaded = directory
    return directory


def _version(library) -> str:
    """Read the version with ``cublasGetProperty``, which needs no GPU."""
    parts = []
    for prop in range(3):  # MAJOR_VERSION, MINOR_VERSION, PATCH_LEVEL
        value = ctypes.c_int()
        status = library.cublasGetProperty(prop, ctypes.byref(value))
        if status != 0:
            raise RuntimeError(f"cublasGetProperty({prop}) failed with status {status}")
        parts.append(str(value.value))
    return ".".join(parts)


def _open_by_name(name: str):
    """Open a library by bare name exactly as CTranslate2 does; return its handle."""
    if sys.platform == "win32":
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.LoadLibraryA.restype = ctypes.c_void_p
        kernel32.LoadLibraryA.argtypes = [ctypes.c_char_p]
        handle = kernel32.LoadLibraryA(name.encode("ascii"))
        if not handle:
            raise OSError(ctypes.get_last_error(), f"LoadLibraryA({name!r}) failed")
        return handle
    return ctypes.CDLL(name)._handle


def check() -> dict:
    """Check that CTranslate2 will get ParrotIA's cuBLAS, without needing a GPU.

    Raises RuntimeError when cuBLAS is missing or a by-name open would load a
    different copy; otherwise returns a report for ``--check-cuda``.
    """
    directory = preload()
    if directory is None:
        raise RuntimeError(f"No complete cuBLAS ({', '.join(libraries())}) found")
    name = libraries()[-1]
    preloaded = _load(directory / name)
    by_name = _open_by_name(name)
    if by_name != preloaded._handle:
        raise RuntimeError(
            f"Opening {name} by name did not return the copy in {directory}"
        )
    report = {
        "directory": str(directory),
        "bundled": directory == bundled_dir(),
        "cublas": _version(preloaded),
        "by_name_matches": True,
    }
    try:
        import ctranslate2

        report["ctranslate2"] = ctranslate2.__version__
        report["cuda_devices"] = ctranslate2.get_cuda_device_count()
    except Exception as error:  # noqa: BLE001 -- diagnostics only
        report["cuda_devices_error"] = str(error)
    return report


def _reset_for_tests() -> None:
    global _attempted, _preloaded
    _attempted = False
    _preloaded = None
