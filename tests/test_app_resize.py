"""Sweep the window from its minimum to the full screen and check that the
essential controls stay visible, inside the window and usable at every size."""

from __future__ import annotations

import os
import subprocess
import sys
from tkinter import ttk

import pytest

try:
    probe = subprocess.run(
        [sys.executable, "-c", "import tkinter as tk; r = tk.Tk(); r.destroy()"],
        capture_output=True,
        text=True,
        timeout=20,
    )
    display_error = (
        None if probe.returncode == 0 else probe.stderr or str(probe.returncode)
    )
except (OSError, subprocess.TimeoutExpired) as exc:
    display_error = str(exc)

if display_error is not None and (
    os.getenv("PARROTIA_REQUIRE_GUI_TESTS") == "1"
    or os.getenv("PARROTIA_REQUIRE_DISPLAY") == "1"
):
    raise RuntimeError(f"Tk display required for GUI tests: {display_error}")

pytestmark = [
    pytest.mark.skipif(
        display_error is not None,
        reason="No display available (headless CI without Xvfb)",
    ),
    # The Tk bundled with Python 3.9 on macOS aborts the whole process when a
    # window is resized repeatedly; newer Tk builds are fine.
    pytest.mark.skipif(
        sys.platform == "darwin" and sys.version_info < (3, 10),
        reason="Tk on macOS with Python 3.9 crashes while resizing",
    ),
]

# One Tk root per process (like test_app.py): creating and destroying many
# roots in one process crashes some macOS Tk builds. The label language comes
# from the environment so other languages run in child processes below.
LANGUAGE = os.getenv("PARROTIA_SWEEP_LANG", "en")
OTHER_LANGUAGES = ("de", "ru", "pt")


@pytest.fixture(scope="module")
def _app():
    from parrotia import i18n
    from parrotia.app import TranscriberApp

    previous = i18n.current_language()
    i18n.set_language(LANGUAGE)
    instance = TranscriberApp()
    instance.deiconify()
    instance.update()
    yield instance
    instance.destroy()
    i18n.set_language(previous)


@pytest.fixture()
def window(_app):
    _settle(_app, 860, 820)  # same starting point for every test
    return _app


def _steps(low: int, high: int, count: int) -> list[int]:
    high = max(low, high)
    return sorted({low + (high - low) * i // (count - 1) for i in range(count)})


def _inside(widget, app) -> bool:
    left, top = app.winfo_rootx(), app.winfo_rooty()
    return (
        widget.winfo_rootx() >= left
        and widget.winfo_rooty() >= top
        and widget.winfo_rootx() + widget.winfo_width() <= left + app.winfo_width()
        and widget.winfo_rooty() + widget.winfo_height() <= top + app.winfo_height()
    )


def _controls(parent):
    for child in parent.winfo_children():
        if isinstance(child, (ttk.Button, ttk.Entry, ttk.Combobox, ttk.Checkbutton)):
            yield child
        else:
            yield from _controls(child)


def _settle(app, width: int, height: int) -> None:
    app.geometry(f"{width}x{height}")
    for _ in range(3):  # layout changes can trigger another layout pass
        app.update()
    # Wrapping text at this width can raise the minimum height; the window
    # manager then enforces it, so re-apply the request once it is known.
    _w, min_h = (int(v) for v in app.tk.call("wm", "minsize", app._w))
    if app.winfo_height() < min_h:
        app.geometry(f"{width}x{max(height, _logical(app, min_h) + 1)}")
        for _ in range(3):
            app.update()


def _logical(app, pixels: int) -> int:
    reverse = getattr(app, "_reverse_window_scaling", lambda v: v)
    return int(reverse(pixels))


def _check(app, where: str) -> None:
    essential = {
        "path field": app.file_entry,
        "files button": app.files_btn,
        "folder button": app.folder_btn,
        "transcribe button": app.transcribe_btn,
        "cancel button": app.cancel_btn,
        "progress": app.progress,
        "status": app.status,
    }
    for name, widget in essential.items():
        assert widget.winfo_viewable(), f"{name} hidden at {where}"
        assert _inside(widget, app), f"{name} clipped at {where}"
    # Every visible control, in whatever optional section is shown, is whole.
    for widget in _controls(app):
        if widget.winfo_viewable():
            assert _inside(widget, app), f"{widget} clipped at {where}"
    # The brand is always present: the banner or, when short, the icon.
    banner, icon = bool(app.hero.winfo_manager()), bool(app.mini_logo.winfo_manager())
    assert banner != icon, f"banner={banner} icon={icon} at {where}"
    if icon:
        assert icon and app.mini_logo.winfo_viewable()
        # The icon sits to the left of the input card and does not overlap it.
        assert (
            app.mini_logo.winfo_rootx() + app.mini_logo.winfo_width()
            <= app.input_card.winfo_rootx()
        ), f"icon overlaps the input card at {where}"
    # The action buttons never overlap each other.
    assert (
        app.transcribe_btn.winfo_rootx() + app.transcribe_btn.winfo_width()
        <= app.cancel_btn.winfo_rootx()
    ), f"action buttons overlap at {where}"
    # The input row's controls sit side by side in order.
    assert (
        app.file_entry.winfo_rootx() + app.file_entry.winfo_width()
        <= app.files_btn.winfo_rootx()
        <= app.folder_btn.winfo_rootx()
    ), f"input row overlaps at {where}"
    # Sections are stacked in order, never overlapping vertically.
    stack = [
        w
        for w in (
            app.hero,
            app._input_row,
            app.options_card,
            app.preview_card,
            app.transcribe_btn.master,
            app.progress,
            app.status,
        )
        if w.winfo_viewable()
    ]
    for above, below in zip(stack, stack[1:]):
        assert above.winfo_rooty() + above.winfo_height() <= below.winfo_rooty(), (
            f"{above} overlaps {below} at {where}"
        )


def test_window_works_at_every_size(window):
    app = window
    min_w, min_h = (int(v) for v in app.tk.call("wm", "minsize", app._w))
    screen_w, screen_h = app.winfo_screenwidth(), app.winfo_screenheight()
    assert min_w <= screen_w and min_h <= screen_h, "minimum exceeds the screen"

    widths = _steps(_logical(app, min_w), _logical(app, screen_w), 6)
    heights = _steps(_logical(app, min_h), _logical(app, screen_h), 9)
    seen_states = set()
    for width in widths:
        for height in heights:
            _settle(app, width, height)
            # The window manager may keep the title bar on screen; test what
            # we actually got, but never below the declared minimum.
            assert app.winfo_width() >= min_w - 1
            assert app.winfo_height() >= min_h - 1
            where = f"{app.winfo_width()}x{app.winfo_height()} ({width}x{height})"
            _check(app, where)
            seen_states.add(
                (
                    bool(app.hero.winfo_manager()),
                    bool(app.options_card.winfo_manager()),
                    bool(app.preview_card.winfo_manager()),
                )
            )
    # The sweep must actually cross the collapse thresholds.
    assert len(seen_states) > 1, seen_states


def test_sections_come_back_when_the_window_grows_again(window):
    app = window
    min_w, min_h = (int(v) for v in app.tk.call("wm", "minsize", app._w))
    width = _logical(app, min_w) + 200
    tall = min(_logical(app, app.winfo_screenheight()) - 120, 820)
    _settle(app, width, tall)
    full = (
        bool(app.hero.winfo_manager()),
        bool(app.options_card.winfo_manager()),
        bool(app.preview_card.winfo_manager()),
    )
    _settle(app, width, _logical(app, min_h))
    assert not app.options_card.winfo_manager()
    assert not app.preview_card.winfo_manager()
    _settle(app, width, tall)
    # The transcript takes only what is left over and has a hysteresis band,
    # so compare the fixed-size sections, which are deterministic.
    assert (
        bool(app.hero.winfo_manager()),
        bool(app.options_card.winfo_manager()),
    ) == full[:2]
    _check(app, "after growing back")


def test_shrinking_keeps_typed_path_and_state(window):
    app = window
    app.input_var.set("C:/audio/meeting.mp3")
    app.outdir_entry.insert(0, "C:/out")
    min_w, min_h = (int(v) for v in app.tk.call("wm", "minsize", app._w))
    _settle(app, _logical(app, min_w), _logical(app, min_h))
    assert app.input_var.get() == "C:/audio/meeting.mp3"
    _settle(app, 860, 820)
    assert app.outdir_entry.get() == "C:/out"


@pytest.mark.parametrize("language", OTHER_LANGUAGES)
def test_sweep_in_other_languages(language):
    """Longer or non-Latin labels change the minimum size: repeat the sweep."""
    if os.getenv("PARROTIA_SWEEP_LANG"):
        pytest.skip("already running as a child process")
    env = dict(os.environ, PARROTIA_SWEEP_LANG=language)
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            __file__,
            "-q",
            "-x",
            "-p",
            "no:cacheprovider",
            "-k",
            "not other_languages",
        ],
        env=env,
        capture_output=True,
        text=True,
        timeout=600,
    )
    assert result.returncode == 0, result.stdout[-3000:] + result.stderr[-1000:]
