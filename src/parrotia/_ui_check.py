"""Check the shared control theme in source and installed desktop packages."""

from __future__ import annotations

import json
import platform
import sys
from pathlib import Path
from tkinter import font, ttk

import customtkinter as ctk

from ._theme import BLUE, CARD_SOFT, DANGER, INK, PRIMARY, WINDOW_BG


def _elements(layout):
    for name, options in layout:
        yield name
        yield from _elements(options.get("children", ()))


def check_control_appearance(app) -> dict:
    """Fail package QA on native-theme fallback, missing images or tiny text.

    This does not need foreground focus, screen-capture permission, a model or
    a particular desktop theme. It exercises the actual Tcl layouts and PNG
    resources used by the controls, including live appearance and DPI changes.
    """
    style = ttk.Style(app)
    if not style.theme_use().startswith("ParrotIA-"):
        raise RuntimeError("ParrotIA controls fell back to an unstyled native theme")
    appearance = ctk.get_appearance_mode()
    scaling = ctk.ScalingTracker.widget_scaling
    # Before a withdrawn window has mapped, Tk can report a placeholder size.
    # Preserve CTk's requested logical dimensions instead. Its DPI callback
    # temporarily locks min/max to the current size on Windows and macOS.
    geometry = (
        app.geometry()
        if app.winfo_ismapped()
        else f"{app._current_width}x{app._current_height}"
    )
    theme = app._control_theme
    checks = []
    try:
        for scale in (1, 1.5, 2):
            ctk.set_widget_scaling(scale)
            for mode, index in (("Light", 0), ("Dark", 1)):
                ctk.set_appearance_mode(mode)
                app.update_idletasks()
                for name in (
                    "TButton",
                    "Primary.TButton",
                    "Cancel.TButton",
                    "TEntry",
                    "Status.TEntry",
                    "TCombobox",
                    "TCheckbutton",
                    "Vertical.TScrollbar",
                    "Horizontal.TProgressbar",
                    "Card.TFrame",
                    "Hero.TFrame",
                    "Badge.TLabel",
                ):
                    if not any(
                        element.startswith("ParrotIA.")
                        for element in _elements(style.layout(name))
                    ):
                        raise RuntimeError(f"Unstyled control layout: {name}")
                for name, color in (
                    ("Button", BLUE),
                    ("Primary", PRIMARY),
                    ("Cancel", DANGER),
                    ("Field", CARD_SOFT[index]),
                ):
                    image = theme.images[name]
                    pixel = tuple(
                        map(int, image.get(image.width() // 2, image.height() // 2))
                    )
                    expected = tuple(channel // 257 for channel in app.winfo_rgb(color))
                    if pixel != expected:
                        raise RuntimeError(
                            f"Incorrect {mode} control image: {name}: {pixel}"
                        )
                if (
                    app.preview.cget("background") != CARD_SOFT[index]
                    or app.preview.cget("foreground") != INK[index]
                ):
                    raise RuntimeError(f"Transcript did not follow {mode} appearance")
                if (
                    style.lookup("TCombobox", "fieldbackground", ("readonly",))
                    != CARD_SOFT[index]
                ):
                    raise RuntimeError(f"Dropdown did not follow {mode} appearance")
                if (
                    style.lookup("Status.TEntry", "fieldbackground", ("readonly",))
                    != WINDOW_BG[index]
                ):
                    raise RuntimeError(f"Status did not follow {mode} appearance")
                for widget in (
                    app.file_entry,
                    app.outdir_entry,
                    app.status,
                    *theme._comboboxes(app),
                ):
                    rendered_font = font.Font(root=app, font=widget.cget("font"))
                    if rendered_font.metrics("linespace") < 12 * theme.scale:
                        raise RuntimeError(f"Control text failed to scale: {widget}")
                checks.append({"appearance": mode, "scale": scale})
        return {
            "platform": sys.platform,
            "architecture": platform.machine(),
            "tk": str(app.tk.call("info", "patchlevel")),
            "customtkinter": ctk.__version__,
            "checks": checks,
        }
    finally:
        ctk.set_widget_scaling(scaling)
        ctk.set_appearance_mode(appearance)
        app._set_scaled_min_max()
        app.geometry(geometry)
        app.update_idletasks()


def main() -> None:
    from .app import TranscriberApp

    app = TranscriberApp()
    app.withdraw()
    try:
        report = check_control_appearance(app)
    finally:
        app.destroy()
    text = json.dumps(report, indent=2)
    if len(sys.argv) > 1:
        Path(sys.argv[1]).write_text(text + "\n", encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
