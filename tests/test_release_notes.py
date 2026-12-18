"""Release pages contain one version's changes and actual download targets."""

import runpy
from pathlib import Path

import pytest

module = runpy.run_path(
    str(Path(__file__).resolve().parents[1] / "packaging/release_notes.py")
)
render = module["render_release_notes"]
extract = module["version_changes"]

CHANGELOG = """# Changelog

## [2.0.0] - 2026-11-16

### Added
- New macOS app.

## [1.0.0] - 2026-06-05

### Added
- Old feature.

[1.0.0]: https://example.com/old
"""


def test_only_requested_version_and_downloads_first():
    body = render(
        CHANGELOG, "v2.0.0", ["ParrotIA-2.0.0-macos-arm64.dmg", "parrotia.rb"]
    )
    assert body.startswith("## Downloads")
    assert body.index("macOS · Apple Silicon") < body.index("What's changed")
    assert "/v2.0.0/ParrotIA-2.0.0-macos-arm64.dmg" in body
    assert "New macOS app." in body and "Old feature." not in body
    assert "Windows" not in body and "parrotia.rb" not in body


def test_oldest_section_does_not_include_reference_definitions():
    assert extract(CHANGELOG, "1.0.0") == "### Added\n- Old feature."


def test_missing_version_fails_instead_of_publishing_history():
    with pytest.raises(ValueError, match="No changelog entry"):
        render(CHANGELOG, "v9.0.0", ["package.whl"])


def test_no_installer_links_are_invented():
    body = render(CHANGELOG, "1.0.0", ["parrotia-1.0.0-py3-none-any.whl"])
    assert "Python package" in body
    assert "macOS" not in body and "Windows" not in body


def test_empty_artifacts_fail():
    with pytest.raises(ValueError, match="No downloadable"):
        render(CHANGELOG, "v2.0.0", [])


def test_linux_downloads_identify_architecture():
    assets = [
        "parrotia_2.0.0_amd64.deb",
        "parrotia_2.0.0_arm64.deb",
        "parrotia-2.0.0-1.x86_64.rpm",
        "parrotia-2.0.0-1.aarch64.rpm",
    ]
    body = render(CHANGELOG, "2.0.0", assets)
    for label in (
        "Debian / Ubuntu · x86-64",
        "Debian / Ubuntu · ARM64",
        "Fedora / RPM · x86-64",
        "Fedora / RPM · ARM64",
    ):
        assert label in body
    for asset in assets:
        assert body.count(f"/{asset})") == 1


def test_windows_row_recommends_the_store_over_the_unsigned_installer():
    body = render(CHANGELOG, "v2.0.0", ["ParrotIA-2.0.0-windows-x64-setup.exe"])
    store = body.index("Microsoft Store (recommended)")
    installer = body.index("not code-signed")
    assert store < installer
    assert "https://apps.microsoft.com/detail/9NXSSCQKW2XR" in body
    assert "/v2.0.0/ParrotIA-2.0.0-windows-x64-setup.exe" in body


def test_gpu_editions_get_their_own_rows():
    assets = [
        "ParrotIA-2.0.0-windows-x64-setup.exe",
        "ParrotIA-2.0.0-windows-x64-cuda-setup.exe",
        "parrotia_2.0.0_amd64.deb",
        "parrotia-cuda_2.0.0_amd64.deb",
        "parrotia-2.0.0-1.x86_64.rpm",
        "parrotia-cuda-2.0.0-1.x86_64.rpm",
    ]
    body = render(CHANGELOG, "2.0.0", assets)
    for asset in assets:
        assert body.count(f"/{asset})") == 1
    rows = body.splitlines()

    def row(asset):
        return next(line for line in rows if f"/{asset})" in line)

    assert "NVIDIA GPU edition" in row("ParrotIA-2.0.0-windows-x64-cuda-setup.exe")
    assert "NVIDIA GPU edition" in row("parrotia-cuda_2.0.0_amd64.deb")
    assert "NVIDIA GPU edition" in row("parrotia-cuda-2.0.0-1.x86_64.rpm")
    assert "NVIDIA GPU edition" not in row("ParrotIA-2.0.0-windows-x64-setup.exe")
    assert "NVIDIA GPU edition" not in row("parrotia_2.0.0_amd64.deb")
    assert body.count("Microsoft Store (recommended)") == 1
