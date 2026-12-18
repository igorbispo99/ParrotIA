"""Build the Snap's native runtime from hash-pinned, redistributable sources.

Run with Ubuntu 24.04 / Python 3.12. Original archives, build commands and
upstream notices are retained in the resulting Snap, alongside dynamic libraries.

CTranslate2 is also compiled for NVIDIA GPUs with a hash-pinned CUDA toolkit.
It loads cuBLAS only when a GPU is used, so the Snap still runs on the CPU
alone; cuBLAS is staged into ``cuda-component/``, which snapcraft.yaml moves to
``lib/cuda`` in the Snap.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tarfile
import urllib.request
import venv
import zipfile
from pathlib import Path

# Libraries CTranslate2 must never require at load time: cuBLAS is loaded on
# first GPU use and the driver comes from the host.
CUDA_RUNTIME_LIBRARIES = ("libcublas", "libcudart", "libcuda.", "libcudnn", "libnccl")
CUBLAS_LIBRARIES = ("libcublas.so.12", "libcublasLt.so.12")


def verify(path: Path, expected: str) -> None:
    with path.open("rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    if actual != expected:
        raise ValueError(f"Source checksum mismatch: {path.name}: {actual}")


def extract(archive: Path, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    # Strip the single upstream top-level directory. Reject path traversal and
    # escaping links before extracting untrusted upstream archive members.
    with tarfile.open(archive) as source:
        members = source.getmembers()
        roots = {Path(m.name).parts[0] for m in members if Path(m.name).parts}
        if len(roots) != 1:
            raise ValueError(f"Expected one archive root: {archive.name}")
        for member in members:
            parts = Path(member.name).parts
            if Path(member.name).is_absolute() or ".." in parts:
                raise ValueError(f"Unsafe archive member: {member.name}")
            if len(parts) == 1:
                continue
            member.name = str(Path(*parts[1:]))
            source.extract(member, destination, filter="data")


def fetch(url: str, path: Path, expected: str) -> None:
    if not path.exists():
        print("Fetching pinned input:", path.name, flush=True)
        partial = path.with_name(path.name + ".partial")
        with urllib.request.urlopen(url, timeout=120) as response:
            with partial.open("wb") as output:
                shutil.copyfileobj(response, output)
        partial.rename(path)
    verify(path, expected)


def build_platform() -> str:
    return subprocess.run(
        ["dpkg", "--print-architecture"], capture_output=True, text=True, check=True
    ).stdout.strip()


def cuda_platform(lock: dict, platform: str) -> dict:
    try:
        return lock["platforms"][platform]
    except KeyError:
        raise ValueError(f"No pinned CUDA toolkit for {platform}") from None


def stage_cublas(wheel: Path, include: Path, component: Path, notices: Path) -> None:
    """Take cuBLAS headers for the build and its runtime for the Snap.

    Only named members are read, so the wheel cannot write elsewhere. NVIDIA's
    libraries are copied unmodified, as their license requires.
    """
    with zipfile.ZipFile(wheel) as archive:
        names = set(archive.namelist())
        licenses = [n for n in names if n.endswith(".dist-info/License.txt")]
        if len(licenses) != 1:
            raise ValueError(f"Expected one NVIDIA license in {wheel.name}")
        wanted = {
            name: include / Path(name).name
            for name in names
            if name.startswith("nvidia/cublas/include/") and name.endswith(".h")
        }
        if not wanted:
            raise ValueError(f"No cuBLAS headers in {wheel.name}")
        for library in CUBLAS_LIBRARIES:
            wanted["nvidia/cublas/lib/" + library] = component / "lib" / library
        eula = archive.read(licenses[0])
        for name, target in wanted.items():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(archive.read(name))
            if target.suffix != ".h":
                target.chmod(0o755)
    for directory in (component / "share/doc/parrotia-cuda", notices):
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "NVIDIA-CUDA-EULA.txt").write_bytes(eula)


def cuda_dependencies(dynamic_section: str) -> list:
    """NEEDED entries in ``readelf -d`` output that only the GPU path provides."""
    needed = []
    for line in dynamic_section.splitlines():
        if "(NEEDED)" in line and "[" in line:
            library = line.split("[", 1)[1].split("]", 1)[0]
            if library.startswith(CUDA_RUNTIME_LIBRARIES):
                needed.append(library)
    return needed


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--install", required=True, type=Path)
    parser.add_argument("--work", required=True, type=Path)
    args = parser.parse_args()
    install, work = args.install.resolve(), args.work.resolve()
    project = Path(__file__).resolve().parents[2]
    work.mkdir(parents=True, exist_ok=True)
    docs = install / "share/doc/parrotia/native"
    archives = docs / "sources"
    archives.mkdir(parents=True, exist_ok=True)
    lock = json.loads((project / "snap/native-sources.json").read_text())
    shutil.copy2(project / "snap/native-sources.json", docs)
    shutil.copy2(project / "snap/cuda-sources.json", docs)
    shutil.copy2(project / "snap/build-requirements.txt", docs)
    shutil.copy2(__file__, docs)
    for path in (project / "snap/licenses").glob("ffmpeg-*.asc"):
        shutil.copy2(path, docs)
    commands = []
    env = os.environ.copy()
    # Keep this bounded on shared workstations and hosted CI runners.
    jobs = str(min(4, os.cpu_count() or 1))
    env["CMAKE_BUILD_PARALLEL_LEVEL"] = jobs
    env["NPY_NUM_BUILD_JOBS"] = jobs
    env["SOURCE_DATE_EPOCH"] = "1794441600"
    log = (docs / "build.log").open("a", encoding="utf-8")

    def run(command: list, cwd: Path = work, extra: dict = None) -> None:
        command = [str(c) for c in command]
        print("Building:", " ".join(command), flush=True)
        commands.append({"argv": command, "cwd": str(cwd), "environment": extra or {}})
        (docs / "commands.json").write_text(json.dumps(commands, indent=2) + "\n")
        subprocess.run(
            command,
            cwd=cwd,
            env={**env, **(extra or {})},
            stdout=log,
            stderr=subprocess.STDOUT,
            check=True,
        )
        log.flush()

    for entry in lock["sources"]:
        archive = archives / entry["name"]
        fetch(entry["url"], archive, entry["sha256"])
        destination = work / "source" / entry["destination"]
        if not destination.exists() or not any(destination.iterdir()):
            extract(archive, destination)
    source = work / "source"
    # NVIDIA's signed apt repository is per architecture, which Snapcraft's
    # package-repositories cannot express, so the toolkit is pinned by hash.
    cuda_lock = json.loads((project / "snap/cuda-sources.json").read_text())
    cuda = cuda_platform(cuda_lock, build_platform())
    debs = work / "cuda-debs"
    debs.mkdir(exist_ok=True)
    toolkit = work / "cuda-toolkit"
    for package in cuda["toolkit"]:
        deb = debs / package["url"].rsplit("/", 1)[1]
        fetch(package["url"], deb, package["sha256"])
        run(["dpkg-deb", "-x", deb, toolkit])
    cuda_root = toolkit / ("usr/local/cuda-" + cuda_lock["cuda"])
    cublas_wheel = debs / cuda["cublas"]["name"]
    fetch(cuda["cublas"]["url"], cublas_wheel, cuda["cublas"]["sha256"])
    stage_cublas(
        cublas_wheel,
        cuda_root / "include",
        install / "cuda-component",
        docs / "notices/nvidia-cuda",
    )
    shutil.copy2(
        project / "snap/cuda-sources.json",
        install / "cuda-component/share/doc/parrotia-cuda",
    )
    buildenv = work / "build-env"
    if not buildenv.exists():
        venv.create(buildenv, with_pip=True)
    python = buildenv / "bin/python"
    run([python, "-m", "pip", "install", "-r", project / "snap/build-requirements.txt"])
    env["PATH"] = str(buildenv / "bin") + os.pathsep + env["PATH"]
    wheels = install / "share/parrotia/native-wheels"
    wheels.mkdir(parents=True, exist_ok=True)
    ffbuild = work / ("ffmpeg-" + lock["versions"]["ffmpeg"] + "-build")
    ffbuild.mkdir(exist_ok=True)
    ffargs = [
        source / lock["sources"][0]["destination"] / "configure",
        "--prefix=/usr",
        "--libdir=/usr/lib",
        "--enable-shared",
        "--disable-static",
        "--enable-pic",
        "--disable-autodetect",
        "--disable-programs",
        "--disable-doc",
        "--disable-debug",
        "--disable-network",
    ]
    run(ffargs, ffbuild)
    run(["make", "-j" + jobs], ffbuild)
    run(["make", "install", "DESTDIR=" + str(install)], ffbuild)
    shutil.copy2(ffbuild / "config.h", docs / "ffmpeg-config.h")
    shutil.copy2(ffbuild / "ffbuild/config.mak", docs / "ffmpeg-config.mak")
    # Permissively licensed CPU backend, with no proprietary BLAS or privately
    # bundled GCC/Fortran runtime libraries. The CUDA backend links NVIDIA's
    # redistributable static runtime and loads cuBLAS on first GPU use (as
    # upstream's own wheels do); its Conv1D needs no cuDNN.
    ctbuild = work / "ctranslate2-build"
    run(
        [
            "cmake",
            "-S",
            source / "ctranslate2",
            "-B",
            ctbuild,
            "-G",
            "Ninja",
            "-DCMAKE_BUILD_TYPE=Release",
            "-DCMAKE_INSTALL_PREFIX=/usr",
            "-DCMAKE_INSTALL_LIBDIR=lib",
            "-DBUILD_CLI=OFF",
            "-DBUILD_TESTS=OFF",
            "-DWITH_MKL=OFF",
            "-DWITH_DNNL=OFF",
            "-DWITH_OPENBLAS=OFF",
            "-DWITH_RUY=ON",
            "-DOPENMP_RUNTIME=NONE",
            "-DWITH_CUDA=ON",
            "-DWITH_CUDNN=OFF",
            "-DCUDA_DYNAMIC_LOADING=ON",
            "-DCMAKE_CUDA_RUNTIME_LIBRARY=Static",
            "-DCMAKE_CUDA_COMPILER=" + str(cuda_root / "bin/nvcc"),
            "-DCUDAToolkit_ROOT=" + str(cuda_root),
            "-DCMAKE_CUDA_ARCHITECTURES=" + cuda["cuda_architectures"],
            "-DCMAKE_CUDA_FLAGS=-Xfatbin=-compress-all",
            "-DRUY_MINIMAL_BUILD=ON",
        ]
    )
    run(["cmake", "--build", ctbuild, "--parallel", jobs])
    run(["cmake", "--install", ctbuild], extra={"DESTDIR": str(install)})
    shutil.copy2(ctbuild / "CMakeCache.txt", docs / "ctranslate2-CMakeCache.txt")
    for library in sorted((install / "usr/lib").glob("libctranslate2.so*")):
        if library.is_symlink():
            continue
        dynamic = subprocess.run(
            ["readelf", "-d", library], capture_output=True, text=True, check=True
        ).stdout
        if needed := cuda_dependencies(dynamic):
            raise RuntimeError(f"{library.name} would require GPU libraries: {needed}")
    native_env = {
        "LD_LIBRARY_PATH": str(install / "usr/lib"),
        "PKG_CONFIG_LIBDIR": str(install / "usr/lib/pkgconfig"),
        "PKG_CONFIG_SYSROOT_DIR": str(install),
        "CTRANSLATE2_ROOT": str(install / "usr"),
    }
    run(
        [python, "-m", "build", "--wheel", "--no-isolation", "--outdir", wheels],
        source / "ctranslate2/python",
        native_env,
    )
    run(
        [python, "-m", "build", "--wheel", "--no-isolation", "--outdir", wheels],
        source / "av",
        native_env,
    )
    # C fallback LAPACK keeps NumPy usable without a wheel's opaque Fortran
    # runtimes. Whisper's matrix multiplication is handled by CTranslate2.
    run(
        [
            python,
            "-m",
            "build",
            "--wheel",
            "--no-isolation",
            "--outdir",
            wheels,
            "-Csetup-args=-Dblas=",
            "-Csetup-args=-Dlapack=",
            "-Csetup-args=-Dallow-noblas=true",
            "-Ccompile-args=-j" + jobs,
        ],
        source / "numpy",
    )
    # Remove build-machine RPATHs and regenerate each wheel's RECORD correctly.
    for wheel in sorted(wheels.glob("*.whl")):
        unpack = work / ("unpack-" + wheel.name.split("-")[0])
        run([python, "-m", "wheel", "unpack", wheel, "-d", unpack])
        directory = next(unpack.iterdir())
        for binary in directory.rglob("*.so*"):
            if binary.is_file() and binary.read_bytes()[:4] == b"\x7fELF":
                run(["patchelf", "--remove-rpath", binary])
        run([python, "-m", "wheel", "pack", directory, "-d", wheels])
    notices = docs / "notices"
    for component in [lock["sources"][0]["destination"], "ctranslate2", "av", "numpy"]:
        for path in (source / component).rglob("*"):
            if path.is_file() and any(
                x in path.name.lower()
                for x in ["license", "licence", "copying", "notice", "copyright"]
            ):
                relative = path.relative_to(source)
                target = notices / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, target)
    run([python, "-m", "pip", "freeze"])
    print(
        "Native runtime and complete corresponding source archives staged", flush=True
    )


if __name__ == "__main__":
    main()
