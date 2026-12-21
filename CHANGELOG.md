# Changelog

All notable changes to this project are documented here. The format is based on
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project
adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [1.7.3] - 2026-12-21

### Added
- The version number is shown at the right end of the window footer.
- Model downloads and transcriptions show their speed and the time left, in
  the window, the right-click queue window and the command line. A model
  download now fills the progress bar as it goes, for faster-whisper models
  too, instead of an animated bar without an end. The time left counts down
  between updates; transcription speed is shown as a multiple of real time.
- `Transcriber.transcribe(on_progress=...)` receives each report as a
  `ProgressUpdate` with the fraction, the status text and, while downloading
  or transcribing, `ProgressStats` (bytes or seconds of audio done and total,
  rate and time left).

### Fixed
- The window can no longer open taller than the screen, and it shrinks to fit
  short screens: the Transcript card hides first, the banner becomes the
  parrot icon beside the input card, and then the options hide, so the path
  field and the Transcribe button are always visible (issue #17). The minimum
  width now follows the content instead of a fixed 700 px.
- Transcribing a video without an audio track now says so ("… has no audio
  track, so there is nothing to transcribe.") before any model is downloaded
  or loaded, instead of failing with "tuple index out of range".

## [1.7.2] - 2026-12-18

### Added
- Experimental NVIDIA GPU transcription in the Microsoft Store edition and in
  new GPU editions of the Windows installer
  (`ParrotIA-<version>-windows-x64-cuda-setup.exe`) and the x86-64 Linux
  packages (`parrotia-cuda` DEB and RPM). They include NVIDIA's cuBLAS 12.8,
  which is all CTranslate2 needs: no cuDNN or CUDA Toolkit, only an NVIDIA
  driver. Choose **Device → cuda**. Each GPU edition replaces the CPU edition
  in place, and back. Previously, `cuda` ran on the CPU in these packages. This
  has not been tested on a real GPU yet; if you have an NVIDIA card, please
  [report the result](https://github.com/igorbispo99/ParrotIA/issues).

### Changed
- `pip install "parrotia[cuda]"` now installs only cuBLAS 12.8 (about 570 MB)
  instead of also cuDNN (about 700 MB) and the CUDA runtime, which CTranslate2
  4.6.3 and later do not use. On Linux it now works without setting
  `LD_LIBRARY_PATH`: ParrotIA loads the wheel's cuBLAS before the first GPU model.

### Fixed
- Fix half-sized text on 200% HiDPI Linux desktops in the Snap (`core24`'s Tk
  8.6.14 draws negative pixel font sizes literally instead of scaling them with
  `Xft.dpi`). ParrotIA now measures how Tk renders pixel vs point fonts instead
  of assuming Xft enlarges them.
- Fix "File or folder not found" when picking files through the XDG portal in
  the Snap by naming the Snap desktop entry `gui.desktop` to match `apps.gui`
  and setting `common-id`, so `snapd` reports a valid `DesktopFile` and the
  document portal grants access to `snap.parrotia`.

## [1.7.1] - 2026-12-17

### Added
- Right-click audio or video files and choose **Open With → ParrotIA** on Linux
  (DEB, RPM), macOS and the Microsoft Store edition. The files are selected as if
  dropped in the window, and your media player stays the default. The Windows
  installer keeps its one-click **Transcribe on Parrot** action, and the DEB
  and RPM packages add the same action to KDE's Dolphin.
- When a transcription finishes, the output folder opens with the new files
  selected (GNOME Files and the Snap can select only one). Untick
  **Open folder when finished** to turn it off; the choice is remembered. This
  replaces the "Saved files" pop-up, which now appears only if this is turned
  off, the folder cannot be opened or some files failed.
- Experimental NVIDIA GPU transcription in the Snap: choose the `cuda` device.
  The Snap's CTranslate2 is now built for CUDA and the Snap includes cuBLAS
  (about 550 MB more), with nothing else to install. Choosing `cuda` previously
  ran on the CPU without saying so. This has not been tested on a real GPU yet:
  if you have an NVIDIA card, please run
  `parrotia.check --model tiny --device cuda` and
  [report the result](https://github.com/igorbispo99/ParrotIA/issues).
- `parrotia.check` reports CUDA readiness and checks GPU inference with
  `--model tiny --device cuda`.

### Changed
- Rebuild the desktop and Explorer windows from native ttk widgets with
  pre-rendered, opaque 9-slice images. Tk now stretches every card, button,
  field and badge in C, so resizing no longer runs Python redraws that lagged
  and left trails around the window (about 1 s per resize step on a 200%
  Linux display before, about 35 ms after). CustomTkinter only provides the
  window, DPI and appearance tracking.
- A more compact layout that fits the default window at 100%, 150% and 200%
  scaling, with a single Options card, a framed transcript, wrapping hints and
  header badges that flow onto a second line for longer translations.
- Linux file and folder choosers use the desktop's own dialog through the XDG
  desktop portal (also inside the Snap), then `kdialog` or `zenity`, before
  falling back to Tk's dialog. The window keeps repainting while a dialog is
  open. Set `PARROTIA_TK_DIALOGS=1` to always use Tk's dialog. Adds the small
  pure-Python `jeepney` D-Bus client on Linux.
- Prefer a desktop UI typeface on Linux (Inter, Adwaita Sans, Cantarell,
  Ubuntu, Noto Sans, …) and Segoe UI on Windows.
- Poll the system appearance twice a second instead of every 30 ms.
- Paint cards, the header, the drop zone and the transcript frame as a flat
  fill with image corners and outline strips instead of tiling a rounded
  image across them. Tk copies images slowly on macOS, so this halves the
  time each resize step takes there (about 92 ms to 46 ms for the main
  window); the window looks the same, pixel for pixel.
- When a requested GPU cannot load a model and ParrotIA uses the CPU, the
  status line says so.

### Fixed
- Match the UI to the desktop scale on scaled Linux (X11/Xwayland) desktops.
  Text followed `Xft.dpi` while padding, borders and images stayed at 100%,
  so controls were cramped and clipped the transcript, Transcribe button and
  status line.
- Buttons no longer truncate long translations of "Transcribe" and "Cancel".
- Higher-contrast button, hint and focus colours in light and dark mode.

## [1.7.0] - 2026-12-15

### Added
- Multilingual UI with automatic language detection (Windows display language, macOS `AppleLanguages`, `LANGUAGE`/`LANG` elsewhere; override with `PARROTIA_LANG`): English, Spanish, Portuguese, French, German, Italian, Russian, Ukrainian, Polish, Turkish, Chinese (Simplified), Japanese, Korean, Hindi and Indonesian. It covers the GUI, CLI, Explorer window, progress messages, desktop entries, AppStream metadata, the Inno Setup wizard and the languages declared by the MSIX package.
- Translated Microsoft Store listings in `packaging/windows/store/listings/`, generated from the same catalogs by `packaging/l10n.py`.

## [1.6.1] - 2026-12-06

### Fixed
- Restore ParrotIA's rounded, consistently colored controls, dropdown arrows,
  checkboxes and transcript in light and dark mode across desktop builds,
  including Snap, while retaining native keyboard navigation and text selection.
- Check control appearance in desktop installer smoke tests and native CI,
  including light/dark mode and 100%, 150% and 200% widget scaling.

## [1.6.0] - 2026-12-06

### Added
- Native drag and drop of multiple audio/video files and folders in the shared
  Windows, macOS and Linux desktop app, with an idle hint, hover highlight,
  selection count and inline validation. The file picker also accepts multiple
  files, and drops use the existing batch transcription and cancellation flow.
- Full keyboard navigation across inputs, options, output formats, transcript,
  actions and status using native Tk controls, with read-only text selection
  and predictable focus movement while transcribing or cancelling.
- Long-recording benchmark reporting in the CLI: word error rate (`--reference`),
  segment timestamp validation, and peak resident memory (`--measure-memory`) on
  Linux and macOS.
- Native TkDnD event/GUI tests, keyboard traversal tests, and mandatory
  frozen-app and installed-Snap drag-and-drop smoke checks, including paths with
  spaces and Unicode.

### Fixed
- Reduce temporary audio memory allocations in the macOS decoder and keep the
  transcript viewport visible at compact window sizes.
- Include TkDnD's Xcursor/Xfixes runtime libraries inside the strictly confined
  Snap, and retain the underlying native loader error in package diagnostics.
- Match GNOME's launcher to Tk's actual window class so the running Snap groups
  under its existing icon, and follow the desktop portal's dark/light preference.
- Ship one Snap desktop launcher, removing the duplicate generated by declaring
  both a packaged launcher and an app-level desktop file.
- Configure bundled Snap text and shape fonts independently of the host desktop,
  use software font drawing for virtualized XWayland displays, and verify
  visible glyphs at normal and high DPI during package QA.

## [1.5.3] - 2026-11-17

### Fixed
- Keep the macOS GUI responsive during native model loading, language detection,
  and transcription by running inference in a managed child process.
- Cancel and reap inference workers before closing the window, including Command-Q;
  release cached Metal models explicitly before shutdown and model replacement.
- Allow cancellation to recover from unresponsive native work and restart a failed
  inference worker for the next job.
- Release native models after CLI transcription and benchmarking; support using
  `Transcriber` as a context manager for library callers.

### Added
- Native Linux ARM64 desktop installers (DEB and RPM), with architecture-specific
  build, installation checks, and release downloads alongside x86-64.
- ARM64 Snap Store distribution, with hash-pinned dependencies, native CI
  package QA, signed delivery verification, and portable runtime library discovery.
- Frozen macOS GUI checks with a real tiny model: complete transcription, quit
  during decoding, GUI responsiveness, and worker cleanup on both architectures.

## [1.5.2] - 2026-11-16

### Added
- macOS installers for Apple Silicon and Intel, with Python and media codecs included.
- Automatic Metal acceleration on Apple Silicon, with CPU fallback and an explicit CPU option.
- Homebrew cask distribution with architecture-specific installer checksums.

### Fixed
- Statically link the macOS whisper.cpp runtime so frozen apps include all
  required native code, with an import check before packaging.
- Select an explicit build architecture and use faster-whisper for Intel
  Python installations to avoid broken upstream source wheels.

## [1.5.1] - 2026-11-16

### Fixed
- Include the macOS PyInstaller spec in Git checkouts and source distributions.
- Simulate the macOS data directory independently of the test host OS.

### Added
- Generate a Homebrew cask with architecture-specific SHA-256 checksums from
  the release DMGs.

## [1.5.0] - 2026-11-16 (unpublished)

### Added
- macOS app bundles and drag-to-Applications DMGs for Apple Silicon and Intel,
  with build/install smoke checks, release artifacts, and optional Developer ID
  signing and notarization.
- Automatic whisper.cpp selection on macOS, Metal acceleration on Apple Silicon,
  explicit CPU/Metal device control, and CPU fallback for automatic Metal loading.
- Bundled PyAV media decoding and CA certificates on macOS, plus a native model
  cache under `~/Library/Application Support/parrotia/models`.

### Fixed
- Probe GUI availability in a separate process so macOS Tk is not initialized
  and destroyed before the GUI tests start.

## [1.4.1] - 2026-11-16

### Changed
- Allow CustomTkinter 6 (`customtkinter>=5.2.2,<7`). The GUI and its tests
  pass unchanged on 6.0.0, the version proposed for Fedora.

## [1.4.0] - 2026-11-13

### Added
- whisper.cpp inference backend (through `pywhispercpp`), selected automatically
  when faster-whisper is not installed, or with `--backend whisper.cpp` /
  `PARROTIA_BACKEND`. It lets distributions without CTranslate2, such as Fedora,
  ship ParrotIA from source. Its model downloads are pinned to exact Hugging Face
  revisions, verified by SHA-256, written atomically and resumable, and can be
  placed with `PARROTIA_MODELS_DIR`.
- Freedesktop desktop entry, hicolor icon and AppStream MetaInfo under the
  application ID `io.github.igorbispo99.ParrotIA`. The GUI sets a matching
  window class so desktops associate the window with its launcher.
- Native Fedora RPM specs for ParrotIA and its unpackaged dependencies
  (`python-customtkinter`, `python-darkdetect`) in `packaging/fedora/`.

### Fixed
- GUI tests no longer turn every window construction error into a skip; only
  display/Tk failures skip.

### Changed
- Package metadata uses an SPDX license expression (`license-files`), which
  needs setuptools 77 or newer to build.

## [1.3.1] - 2026-11-11

### Fixed
- The "Downloading model... first time setup" notice no longer appears on every
  run with the `large-v3-turbo` model. The cache check used the wrong
  HuggingFace repository (`Systran/...` instead of `mobiuslabsgmbh/...`), so an
  already downloaded model was never detected.

## [1.3.0] - 2026-11-11

### Added
- Self-contained Windows x64 installer with a per-user setup wizard, desktop and
  Start menu shortcuts, a branded parrot icon, and clean Explorer unregistration
  on uninstall. Python and FFmpeg do not need separate installation.
- Self-contained Linux x86-64 `.deb` and `.rpm` installers with application-menu
  entries and a parrot icon. Package checks install, run, and uninstall the app in
  Ubuntu and in a clean Fedora container before release.
- **Transcribe on Parrot** Explorer action for supported audio/video extensions,
  including multiple selections collected into a single sequential queue and
  progress window. UTF-8 text saves beside each source without overwriting
  existing files. Per-file failures and cancellation are supported.
- Platform build scripts, shared PyInstaller packaging, frozen-app smoke tests
  (audio decoding, ONNX, Tk), and `.exe` / `.deb` / `.rpm` artifacts on releases.
- Regression tests for Explorer request concurrency, process ownership,
  collision-safe filenames, cancellation, and resilient batch processing.

### Changed
- Packaged GUI windows use the same parrot icon as the installer and shortcuts.
- Dependency constraints keep PyAV compatible with faster-whisper's audio
  decoder and retain CustomTkinter 5 for the existing GUI.
- The GUI uses its packaged parrot image and text labels instead of decorative
  color emojis, avoiding crashes in older Linux Tk/font combinations.

## [1.2.0] - 2026-06-08

### Added
- Model download detection: `Transcriber.is_model_cached()` checks the local
  HuggingFace cache so the app can tell whether a model needs to be downloaded.
- `MODEL_SIZES` and `_MODEL_REPOS` constants mapping each model name to its
  approximate download size and HuggingFace repo ID.
- GUI shows an indeterminate progress bar with a descriptive "📥 Downloading…"
  status message during first-time model downloads; switches to normal
  determinate progress once loading begins.
- Full pytest test suite (`tests/`) covering transcriber, formats, CLI,
  benchmark, public API surface, and GUI (auto-skipped on headless CI).
- CI workflow (`.github/workflows/ci.yml`) running tests on Python 3.9–3.12
  across Linux, Windows, and macOS, plus ruff lint/format checks and a wheel
  install smoke-test.
- `[dev]` optional dependency group (`pytest`, `pytest-cov`) in `pyproject.toml`.
- pytest configuration block in `pyproject.toml` (`[tool.pytest.ini_options]`).

### Changed
- Release workflow now delegates build, test, and lint to the reusable CI
  workflow instead of an inline build job, ensuring no release ships without
  passing CI.

## [1.1.0] - 2026-06-06

### Changed
- Reskinned the GUI with a parrot-themed visual identity drawn from the project
  banner: a branded "ParrotIA" hero header with logo, two-tone wordmark and
  feature badges (Offline / No Internet / Fast & Easy / Powered by Whisper).
- Sections are now rounded cards with emoji headings, and controls use a
  cohesive palette (green primary action, blue inputs, coral cancel, teal
  accents) that adapts to light and dark mode.

### Added
- Optional PyPI publishing job in the release workflow (via Trusted Publishing).

## [1.0.0] - 2026-06-05

First packaged release.

### Added
- Installable Python package (`pip install parrotia`) using a `src/` layout.
- `parrotia` console command (headless CLI) and `parrotia-gui` GUI launcher,
  registered as entry points.
- `python -m parrotia` runs the CLI; `python -m parrotia.app` runs the GUI.
- Public API surface re-exported from the top-level `parrotia` package
  (`Transcriber`, `WRITERS`, model/format constants, result dataclasses).
- `parrotia[cuda]` optional dependency group for NVIDIA GPU acceleration.
- GitHub Actions release workflow that builds the sdist + wheel and publishes a
  GitHub Release on every `v*` tag.

### Changed
- Source modules moved under the `parrotia` package; imports are now
  package-relative.
- Launchers (`run.bat`, `run.sh`) updated to run the package from source.

[1.7.3]: https://github.com/igorbispo99/ParrotIA/releases/tag/v1.7.3
[1.7.2]: https://github.com/igorbispo99/ParrotIA/releases/tag/v1.7.2
[1.7.1]: https://github.com/igorbispo99/ParrotIA/releases/tag/v1.7.1
[1.7.0]: https://github.com/igorbispo99/ParrotIA/releases/tag/v1.7.0
[1.6.1]: https://github.com/igorbispo99/ParrotIA/releases/tag/v1.6.1
[1.6.0]: https://github.com/igorbispo99/ParrotIA/releases/tag/v1.6.0
[1.4.1]: https://github.com/igorbispo99/ParrotIA/releases/tag/v1.4.1
[1.4.0]: https://github.com/igorbispo99/ParrotIA/releases/tag/v1.4.0
[1.2.0]: https://github.com/igorbispo99/ParrotIA/releases/tag/v1.2.0
[1.3.1]: https://github.com/igorbispo99/ParrotIA/releases/tag/v1.3.1
[1.3.0]: https://github.com/igorbispo99/ParrotIA/releases/tag/v1.3.0
[1.1.0]: https://github.com/igorbispo99/ParrotIA/releases/tag/v1.1.0
[1.0.0]: https://github.com/igorbispo99/ParrotIA/releases/tag/v1.0.0
