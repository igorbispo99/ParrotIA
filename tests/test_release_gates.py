"""Publication must depend on every tested desktop and Store package."""

import re
from pathlib import Path

import pytest

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github/workflows"


def release_jobs():
    text = (WORKFLOWS / "release.yml").read_text(encoding="utf-8")
    parts = re.split(r"(?m)^  ([a-z][a-z0-9_-]*):\n", text.split("jobs:\n", 1)[1])
    return dict(zip(parts[1::2], parts[2::2]))


@pytest.mark.parametrize("publisher", ["release", "pypi"])
def test_publication_waits_for_all_package_gates(publisher):
    jobs = release_jobs()

    def ancestors(job):
        match = re.search(r"(?m)^    needs: (.+)$", jobs[job])
        if match is None:
            return set()
        parents = set(match[1].strip("[]").replace(" ", "").split(","))
        return parents.union(*(ancestors(parent) for parent in parents))

    required = {"ci", "windows", "linux", "macos", "snap", "msix"}
    assert required <= ancestors(publisher)
    # Without always(), GitHub also requires every dependency to succeed.
    assert re.search(
        r"(?m)^    if: startsWith\(github.ref, 'refs/tags/v'\)$", jobs[publisher]
    )
    assert "always()" not in jobs[publisher]


@pytest.mark.parametrize("gate", ["ci", "windows", "linux", "macos", "snap", "msix"])
def test_every_release_gate_uses_a_callable_tested_workflow(gate):
    job = release_jobs()[gate]
    match = re.search(r"(?m)^    uses: \./\.github/workflows/(.+)$", job)
    assert match, gate
    workflow = (WORKFLOWS / match[1]).read_text(encoding="utf-8")
    assert re.search(r"(?m)^  workflow_call:", workflow), match[1]
