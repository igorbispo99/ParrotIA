# ParrotIA Snap

Status: stable-grade package for amd64 and arm64 on core24. Strict confinement, CPU inference,
and NVIDIA GPU inference through the optional `cuda` component (see below).
CI builds the snap but never uploads it; store uploads are done manually with `snapcraft upload`.
The snap version follows `parrotia.__version__` (currently 1.7.2). The snap bundles
faster-whisper, so it uses the default backend; the whisper.cpp backend is used only
where faster-whisper is missing, such as the Fedora package.

## Build

Use a clean checkout on native amd64 or arm64 Linux with Snapcraft and its LXD build provider:

```sh
sudo snap install snapcraft --classic
snapcraft --platform=arm64  # use amd64 on x86-64
sudo snap install --dangerous ./parrotia_*.snap
parrotia --help
parrotia.gui
parrotia.check
```

The `Snap package` GitHub Actions workflow builds the package, installs it under
strict confinement, exercises decoding/Silero/native libraries and the GUI, then
uploads architecture-specific review artifacts. It does not need store credentials or publish anything.
`grade: stable` allows the reviewed revision to be released to the stable channel.
The version is read from the literal `__version__` in `src/parrotia/__init__.py`.

`snap/requirements.txt` hashes the complete bootstrap Python dependency set.
Both architecture wheel hashes are retained; pip selects the native wheel.
The final PyAV 18.1.0, CTranslate2 4.9.0 and NumPy 2.5.4 wheels are rebuilt from
`snap/native-sources.json`, with separately hashed build tools. Their bootstrap
wheel files and private native-library bundles are removed before staging.

FFmpeg 8.1.3 is built as shared libraries with GPL/nonfree components, network
protocols and external-library autodetection disabled. Its release signature was
verified against the official FFmpeg signing key; the signature/key are retained.
CTranslate2 uses the CPU Ruy backend with MKL, OpenMP and cuDNN disabled. It is
also built for CUDA, as upstream's own wheels are: NVIDIA's redistributable static
CUDA runtime is linked in, and cuBLAS is loaded only on first GPU use
(`CUDA_DYNAMIC_LOADING`), so the Snap starts and runs on the CPU without it. The
build fails if `libctranslate2` would need any CUDA library at load time.
NumPy uses its internal BLAS/LAPACK fallback. Performance can differ from PyPI
builds; Whisper matrix multiplication runs through CTranslate2. These choices
are isolated to this Snap and do not change Fedora or Android packaging.

The native source builder retains all original source archives, SHA-256 hashes,
build commands, configure/CMake output and upstream notices under
`$SNAP/share/doc/parrotia/native/`. Builds use at most four compiler jobs. CI
checks actual library versions, configuration/license strings, source hashes and
the absence of the three original wheel-native bundles inside the installed Snap.
Ubuntu package revisions remain recorded by Snapcraft's build manifest.

For a local ARM64 build on Apple Silicon, create an Ubuntu 24.04 OrbStack machine
(`orb create -a arm64 ubuntu:24.04 parrotia-snap-arm64`). Inside that expendable
machine, use `snapcraft --destructive-mode --platform=arm64`. This mode installs
build packages on the VM. OrbStack reports partial Snap confinement; the native
GitHub ARM runner performs the strict-confinement and refresh/revert QA before
Store publication. OrbStack’s resolver symlink under `/opt/orbstack-guest` can
also prevent confined model downloads. Do not treat an OrbStack-only check as
confinement or network validation.

The Store uses the same `parrotia` listing and channels for both architectures.
Upload the tested ARM64 artifact to edge first, verify signed delivery on an ARM64
Ubuntu host, then promote that exact revision to stable after QA. Architecture
selection is automatic for users running `sudo snap install parrotia`.

## Files, privacy and models

Transcription is local. First use of each model contacts Hugging Face and its
storage/CDN services. Audio is not uploaded to a transcription service. The
first download ranges from about 75 MB to 3.1 GB; the default turbo model is
about 1.6 GB. Keep sufficient disk space for model/cache download overhead.

The launcher sets `HF_HOME` to `$SNAP_USER_COMMON/huggingface` and the hub cache to
its `hub` subdirectory. This normally lives under `~/snap/parrotia/common/` and
survives Snap refresh/revert. Hugging Face telemetry is disabled in this package.
The host's existing hidden Hugging Face cache is not reused. After setup, model
loading/transcription can be tested with `HF_HUB_OFFLINE=1`. Removing a snap can
remove its data; export models before uninstalling if you need to preserve them.
Do not rely on automatic snapshots as your only backup.

Non-hidden files owned by you in your home are available via the `home` interface.
For files on mounted external drives, explicitly enable the optional interface:

```sh
sudo snap connect parrotia:removable-media
```

Files outside the allowed paths remain inaccessible. A file picker does not grant
extra permissions. Copy such media into Documents or choose an accessible folder;
select a writable output directory if the source is read-only. The package requests
no microphone, camera, server/network-bind or classic-confinement permission.
The GUI uses X11/XWayland, so native Wayland-only sessions need XWayland available.
The `opengl` plug (auto-connected) gives access to the NVIDIA device nodes and
to the host driver that snapd exposes; it is used only for CUDA.

## NVIDIA CUDA component

This is experimental: it has not been tested on a real GPU yet.

GPU support is the optional `cuda` component, so CPU-only installs stay at their
usual size. Users add it with `sudo snap install parrotia+cuda` (about 550 MB) and
remove it with `sudo snap remove parrotia+cuda`. It contains only cuBLAS and
cuBLASLt 12.8.4.1, copied unmodified from NVIDIA's hash-pinned
`nvidia-cublas-cu12` wheel, plus NVIDIA's CUDA EULA and the pinned input list. Its
Snap Store version is the cuBLAS version. CTranslate2's GPU Conv1D needs no
cuDNN, which keeps the component well below the 1.2 GB that cuDNN would add.

When the component is installed, the launcher adds its `lib/` directory and
snapd's host-driver directory (`SNAP_LIBRARY_PATH`) to `LD_LIBRARY_PATH` and sets
`PARROTIA_CUDA_COMPONENT`. Without it, a request for the `cuda` device runs on the
CPU and the status line names the install command.

`snap/cuda-sources.json` pins, per architecture, the CUDA 12.8 compiler packages
from NVIDIA's signed Ubuntu 24.04 repository (`x86_64` and `sbsa`) by SHA-256, and
the cuBLAS wheel. Snapcraft's `package-repositories` cannot choose a repository
per architecture, so `build_native.py` verifies and unpacks these packages itself.
Refresh the hashes from the repository's `Packages` index after checking its
`Release` signature (key `EB69 3B30 35CD 5710 E231 E123 A4B4 6996 3BF8 63CC`).
The NVIDIA cccl (Thrust) and CUTLASS headers used by the GPU kernels are pinned in
`snap/native-sources.json` and kept with the other source archives.

Kernels are compiled for compute capability 6.1–12.0 on amd64 (GeForce GTX 10
series and newer) and 7.5–12.0 on arm64 servers (including Grace and DGX Spark),
with PTX for newer GPUs. CUDA 12.8 binaries run on host drivers 525 and newer;
Blackwell GPUs need 570 or newer. Jetson boards use a different driver stack and
are not supported. Hosted CI has no GPU. It checks that the plain Snap works
without cuBLAS, that the component loads cuBLAS 12.8, and that CPU inference still
works with the component installed. On a machine with a GPU, check real inference
with:

```sh
parrotia.check --model tiny --device cuda
```

## Desktop fonts and rendering

GNOME associates the running window with the launcher using Tk's actual window
class, `Io.github.igorbispo99.parrotia`. All Linux desktop entries declare that
exact value. The Snap exposes one application-menu entry.

On Linux the GUI reads the desktop Settings portal's color-scheme preference
and watches for changes in a background thread. This works under confinement
through the `desktop` interface and the bundled `gdbus` client. Older desktops
fall back to GNOME settings when the portal is unavailable. Package QA uses a
private D-Bus portal to verify dark/light/dark transitions and rendered colors;
it does not change the test host's own desktop preferences.

The launcher selects the Snap's own Fontconfig configuration and writable font
cache. It reads the bundled DejaVu, Roboto and CustomTkinter shape fonts directly.
Xft uses its core software drawing path: this avoids blank text and broken rounded
controls seen with server-side XRender glyph compositing on Ubuntu 26.04 ARM64
under UTM/Wayland. The workaround was confirmed on the affected desktop.

Package QA checks the actual font families and visible glyph pixels at 96 and
192 DPI, with X server font directories disabled and an invalid inherited font
configuration. Screenshots and reports are retained alongside the package QA.

## Checks

```sh
parrotia.check                  # WAV decode, VAD, CPU and cache; no model download
parrotia.check --gui            # also constructs/destroys the real GUI
parrotia.check --model tiny     # explicit model download and CPU inference on silence
parrotia.check --model tiny --device cuda  # GPU inference; needs parrotia+cuda and a GPU
HF_HUB_OFFLINE=1 parrotia.check --model tiny
```

The installed-package CI generates a spoken fixture and transcribes WAV, MP3,
FLAC, Ogg/Vorbis, M4A/AAC and MP4/AAC through the real CLI, checking all five
export formats and nonempty speech text. It tests Unicode/spaces in paths,
hidden-home denial, optional removable-media access, read-only output failure
and recovery using a writable folder. The real GUI controls and worker threads
exercise transcription, export, damaged-file batch recovery and cancellation
under Xvfb, with a screenshot saved as QA evidence.

CI also installs a second, test-only local revision, verifies offline model-cache
reuse and a common-data marker, then reverts to the original revision and repeats
those checks. That synthetic revision is never preserved as a Store artifact.
The exact original artifact remains the upload candidate. A local sideload test
does not prove Store-signed delivery or every physical desktop configuration;
install and test the first edge revision separately before a stable release.

## Licenses and source

ParrotIA is AGPL-3.0-or-later. The build installs its license and actual application/
Snap build sources under `$SNAP/share/doc/parrotia/`. `python-dependencies.json`
records installed distribution versions/license metadata and copied notice paths.
Wheel-provided license/notice files are preserved under
`$SNAP/share/licenses/parrotia/python/`. Ubuntu packages retain their copyright
files where staged. This generated inventory is evidence, not legal clearance.
NVIDIA's CUDA EULA, which covers the static CUDA runtime inside `libctranslate2`
and the cuBLAS libraries, is at `share/doc/parrotia/native/notices/nvidia-cuda/`
in the Snap and `share/doc/parrotia-cuda/` in the `cuda` component.

The native source archives accompany the binary in the same downloadable Snap.
For example, copy them from `/snap/parrotia/current/share/doc/parrotia/native/`
after installation. FFmpeg is dynamically linked under `$SNAP/usr/lib`; users
can rebuild compatible libraries from the included sources/configuration,
replace those libraries in an unpacked copy, repack with `snap pack`, and install
the modified Snap locally with `sudo snap install --dangerous <modified.snap>`.
No EULA restricts modification, reverse engineering or relinking.

Additional embedded-asset notices and provenance are recorded in
`snap/licenses/SOURCES.md`. The Roboto fonts identify Apache-2.0 in their embedded
metadata; their text and copyright notice are now included. The Silero VAD asset
is hash-matched to faster-whisper 1.2.1 and retains the Silero Team MIT notice.
`snap/assets.json` makes the build fail if any reviewed font/VAD asset changes.
`snap/model-repositories.json` records the current MIT declarations and commit
identities of the seven offered model repositories. Model downloads follow their
upstream repositories at runtime; future upstream changes require renewed review.
The weights are not included in the Snap.

## Owner onboarding and publication

Once installed-package QA and the license/source gates pass:

1. Sign in/register at https://dashboard.snapcraft.io/ as the upstream publisher;
   read and accept the agreements shown there and secure the account.
2. `parrotia` is reserved by the owner (publisher `igorbispo`, confirmed in the dashboard).
3. After the first revision unlocks the listing editor, fill in the listing with the recipe description, icon, Linux screenshots,
   source/support links, first-model download/storage needs and CPU support.
4. Log in with `snapcraft login`, then upload the reviewed artifact to edge
   together with its component from the same build (the Store requires every
   declared component):
   `snapcraft upload --release=latest/edge <artifact.snap> --component cuda=<parrotia+cuda_12.8.4.1.comp>`.
5. Resolve review findings and install from edge on a separate machine. After QA,
   change to `grade: stable`, build/retest that candidate, and upload/promote its
   exact reviewed revision through candidate to stable. Do not promote an older
   development-grade artifact or silently rebuild different inputs for promotion.

The publisher must provide support and maintain dependencies/source availability.
There is no automated upload and no credential is stored in the repository.

Store status (21 November 2026):

- **ARM64:** revision **6**, version **1.5.3**, released to `stable`, `candidate`
  and `edge`. Original Snap SHA-256:
  `7310532b911dfb6cef94ee37ee8db5f03babfaf84225a0677c5ade6b114e39c5`.
  [Signed Store delivery and full release QA run 44978965076](https://github.com/igorbispo99/ParrotIA/actions/runs/44978965076)
  passed.
- **AMD64:** revision **7**, version **1.5.3**, released to `stable`, `candidate`
  and `edge`. Original Snap SHA-256:
  `e5e4124d4aa381417d6f9b1819d788fa1f633de95ddf699157b6cc746f1686b9`.
  [Signed Store delivery and full release QA run 44979351032](https://github.com/igorbispo99/ParrotIA/actions/runs/44979351032)
  passed.

Both artifacts were built from `a2ecb8c` in
[native build run 44977613372](https://github.com/igorbispo99/ParrotIA/actions/runs/44977613372).
The build jobs passed source tests, runtime/inference checks, font pixel probes
and the single-launcher check, then stopped at a host-side private-bus/cgroup
interaction in the new desktop QA harness. The corrected harness in `e58f8aa`
verified the exact Store-signed bytes on both native architectures, including
one exported launcher, matching window class, dark/light/dark rendered colors,
real GUI transcription, six media formats, file-access confinement, and local
refresh/revert with offline model-cache reuse. These revisions retain the earlier
Ubuntu 26.04 UTM software-rendering fix and add GNOME grouping and system appearance.

Ubuntu AMD64 and ARM64 users can install the stable Store-signed package with
`sudo snap install parrotia` and launch it with `parrotia.gui`.

Store update (6 December 2026):

- **ARM64:** revision **10**, version **1.6.1**, released to `stable`,
  `candidate` and `edge`. Original Snap SHA-256:
  `9c3bba9593b4372f6535592cd32183d69aaba44bf21bf49d0c6b03015c513024`.
  [Signed Store delivery and full release QA run 47720383114](https://github.com/igorbispo99/ParrotIA/actions/runs/47720383114)
  passed.
- **AMD64:** revision **11**, version **1.6.1**, released to `stable`,
  `candidate` and `edge`. Original Snap SHA-256:
  `9623d09e80ec23e77d4a6b973e01dd4bbd2faa406606c8a5db877ff6a67c164a`.
  [Signed Store delivery and full release QA run 47720484708](https://github.com/igorbispo99/ParrotIA/actions/runs/47720484708)
  passed.

Both packages are the exact artifacts from tag `v1.6.1`, commit `50dbd39`,
built and tested in [release run 47718123510](https://github.com/igorbispo99/ParrotIA/actions/runs/47718123510).
They restore consistent controls across appearance modes while retaining
keyboard navigation. Signed delivery checks verified the original artifact
hashes, real GUI transcription, codecs, confinement and refresh/revert before
promotion. Existing users can update with `sudo snap refresh parrotia`.

Official references:
- https://ubuntu.com/docs/snapcraft/9/how-to/publishing/publish-a-snap/
- https://canonical.com/legal/terms-and-policies/snap-store-terms
- https://snapcraft.io/docs/reference/interfaces/home-interface/
- https://snapcraft.io/docs/reference/interfaces/removable-media-interface/
