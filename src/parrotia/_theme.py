"""ParrotIA's appearance for native, keyboard-accessible Tk controls.

Use Tk's portable image elements instead of the host's platform theme. This
keeps the same controls and class bindings on Linux, Windows and macOS, even
when a confined package cannot see the desktop theme. Images are drawn at the
current widget scale and updated in place on appearance/DPI changes.
"""

from __future__ import annotations

import io
import tkinter as tk
from tkinter import font, ttk

import customtkinter as ctk
from PIL import Image, ImageDraw

TEAL_DARK = "#0E7C7B"
GREEN = "#1FAE6B"
GREEN_HI = "#17935A"
GOLD = "#F4B740"
BLUE = "#2D7DD2"
CORAL = "#EF5B5B"

WINDOW_BG = ("#E8F6F4", "#0B2B2C")
CARD_BG = ("#FFFFFF", "#10393A")
CARD_SOFT = ("#F3FBFA", "#0E3233")
INK = ("#0E3233", "#EAF6F4")
MUTED = ("#5A7572", "#8FB7B5")


class ControlTheme:
    def __init__(self, root):
        self.root = root
        self.style = ttk.Style(root)
        self.images: dict[str, tk.PhotoImage] = {}
        self.font = font.Font(
            root=root, family=ctk.ThemeManager.theme["CTkFont"]["family"], size=-13
        )
        self.action_font = font.Font(
            root=root, family=self.font.actual("family"), size=-15, weight="bold"
        )
        self.refresh()

    def _install_layouts(self):
        # Image-element border slices are fixed at creation. Keep one layout
        # per scale so rounded corners remain smooth when moving between DPIs.
        name = f"ParrotIA-{self.scale:g}"
        if name in self.style.theme_names():
            if self.style.theme_use() != name:
                self.style.theme_use(name)
            return
        self.style.theme_create(name, parent="clam")
        self.style.theme_use(name)
        for name, states in (
            ("Button", ("disabled", "focus", "pressed", "active")),
            ("Primary", ("disabled", "focus", "pressed", "active")),
            ("Cancel", ("disabled", "focus", "pressed", "active")),
            ("Link", ("disabled", "focus", "pressed", "active")),
            ("Field", ("disabled", "focus")),
            ("Check", ("disabled", "selected focus", "selected", "focus", "active")),
            ("Arrow", ("disabled", "active")),
            ("Thumb", ("pressed", "active")),
        ):
            self.style.element_create(
                f"ParrotIA.{name.lower()}",
                "image",
                self.images[name],
                *((state, self.images[f"{name}.{state}"]) for state in states),
                border=0
                if name in ("Check", "Arrow")
                else self.px(
                    19
                    if name in ("Primary", "Cancel")
                    else 5
                    if name == "Thumb"
                    else 10
                ),
                padding=0,
                sticky="nsew",
            )
        for name, element in (
            ("TButton", "Button"),
            ("Primary.TButton", "Primary"),
            ("Cancel.TButton", "Cancel"),
            ("Link.TButton", "Link"),
        ):
            self.style.layout(
                name,
                [
                    (
                        f"ParrotIA.{element.lower()}",
                        {
                            "sticky": "nsew",
                            "children": [
                                (
                                    "Button.padding",
                                    {
                                        "sticky": "nsew",
                                        "children": [
                                            ("Button.label", {"sticky": "nsew"})
                                        ],
                                    },
                                )
                            ],
                        },
                    )
                ],
            )
        self.style.layout(
            "TEntry",
            [
                (
                    "ParrotIA.field",
                    {
                        "sticky": "nsew",
                        "children": [
                            (
                                "Entry.padding",
                                {
                                    "sticky": "nsew",
                                    "children": [
                                        ("Entry.textarea", {"sticky": "nsew"})
                                    ],
                                },
                            )
                        ],
                    },
                )
            ],
        )
        self.style.layout(
            "TCombobox",
            [
                (
                    "ParrotIA.field",
                    {
                        "sticky": "nsew",
                        "children": [
                            ("ParrotIA.arrow", {"side": "right", "sticky": "ns"}),
                            (
                                "Combobox.padding",
                                {
                                    "sticky": "nsew",
                                    "children": [
                                        ("Combobox.textarea", {"sticky": "nsew"})
                                    ],
                                },
                            ),
                        ],
                    },
                )
            ],
        )
        status_layout = self.style.layout("TEntry")
        status_layout[0] = ("ParrotIA.link", status_layout[0][1])
        self.style.layout("Status.TEntry", status_layout)
        self.style.layout(
            "TCheckbutton",
            [
                (
                    "Checkbutton.padding",
                    {
                        "sticky": "nsew",
                        "children": [
                            ("ParrotIA.check", {"side": "left", "sticky": "w"}),
                            ("Checkbutton.label", {"side": "left", "sticky": "w"}),
                        ],
                    },
                )
            ],
        )
        self.style.layout(
            "Vertical.TScrollbar",
            [
                (
                    "Vertical.Scrollbar.trough",
                    {
                        "sticky": "ns",
                        "children": [("ParrotIA.thumb", {"sticky": "nsew"})],
                    },
                )
            ],
        )

    def px(self, value):
        return max(1, round(value * self.scale))

    def color(self, value):
        return value[self.mode] if isinstance(value, tuple) else value

    def _image(self, name, fill, outline=None, *, kind="box", mark=None):
        # Supersampling keeps curves and the chevron smooth without relying on
        # the shape font or XRender (both have failed on virtualized Snap hosts).
        width, height = (32, 32) if kind in ("arrow", "pill") else (28, 28)
        if kind == "pill":
            width = height = 40
        elif kind == "check":
            width = 34
        if kind == "thumb":
            width = 12
        size = (self.px(width), self.px(height))
        image = Image.new("RGBA", (size[0] * 3, size[1] * 3))
        draw = ImageDraw.Draw(image)

        def unit(value):
            return round(value * self.scale * 3)

        draw.rounded_rectangle(
            (
                unit(1),
                unit(1),
                unit(27) if kind == "check" else image.width - unit(1),
                image.height - unit(1),
            ),
            radius=unit(18 if kind == "pill" else 5 if kind == "thumb" else 6),
            fill=fill,
            outline=outline,
            width=unit(2),
        )
        if kind == "arrow":
            draw.line(
                [(unit(11), unit(13)), (unit(16), unit(18)), (unit(21), unit(13))],
                fill="#FFFFFF",
                width=unit(2),
                joint="curve",
            )
        elif mark:
            draw.line(
                [(unit(7), unit(14)), (unit(12), unit(19)), (unit(21), unit(9))],
                fill=mark,
                width=unit(2),
                joint="curve",
            )
        image = image.resize(size, Image.Resampling.LANCZOS)
        data = io.BytesIO()
        image.save(data, format="PNG")
        if name not in self.images:
            self.images[name] = tk.PhotoImage(master=self.root)
        self.images[name].configure(data=data.getvalue(), format="png")

    def refresh(self):
        self.mode = 1 if ctk.get_appearance_mode() == "Dark" else 0
        self.scale = ctk.ScalingTracker.get_widget_scaling(self.root)
        card, soft, ink, muted = map(self.color, (CARD_BG, CARD_SOFT, INK, MUTED))
        window = self.color(WINDOW_BG)
        self.font.configure(size=-self.px(13))
        self.action_font.configure(size=-self.px(15))
        for name, fill, hover in (
            ("Button", BLUE, "#246CB8"),
            ("Primary", GREEN, GREEN_HI),
            ("Cancel", CORAL, "#D94848"),
            ("Link", window, soft),
        ):
            for state in ("", "disabled", "pressed", "active", "focus"):
                color = (
                    soft
                    if state == "disabled"
                    else hover
                    if state in ("pressed", "active")
                    else fill
                )
                self._image(
                    name + (f".{state}" if state else ""),
                    color,
                    GOLD if state == "focus" else None,
                    kind="pill" if name in ("Primary", "Cancel") else "box",
                )
        for state in ("", "disabled", "focus"):
            self._image(
                "Field" + (f".{state}" if state else ""),
                soft,
                GOLD if state == "focus" else BLUE if not state else muted,
            )
        for state in ("", "disabled", "selected focus", "selected", "focus", "active"):
            selected = "selected" in state
            self._image(
                "Check" + (f".{state}" if state else ""),
                GREEN if selected else soft,
                GOLD if "focus" in state else GREEN if state == "active" else muted,
                mark="#FFFFFF" if selected else None,
                kind="check",
            )
        for state in ("", "disabled", "active"):
            self._image(
                "Arrow" + (f".{state}" if state else ""),
                muted if state == "disabled" else GREEN_HI if state else GREEN,
                kind="arrow",
            )
        for state in ("", "pressed", "active"):
            self._image(
                "Thumb" + (f".{state}" if state else ""),
                BLUE if state else muted,
                kind="thumb",
            )
        self._install_layouts()
        self.style.configure(
            ".",
            font=self.font,
            background=card,
            foreground=ink,
            fieldbackground=soft,
            troughcolor=soft,
            selectbackground=BLUE,
            selectforeground="#FFFFFF",
            insertcolor=ink,
            borderwidth=0,
        )
        self.style.configure(
            "TButton",
            foreground="#FFFFFF",
            anchor="center",
            padding=(self.px(14), self.px(9)),
        )
        self.style.map("TButton", foreground=[("disabled", muted)])
        self.style.configure(
            "Primary.TButton",
            background=window,
            font=self.action_font,
            width=13,
            padding=(self.px(28), self.px(12)),
        )
        self.style.configure(
            "Cancel.TButton",
            background=window,
            width=8,
            padding=(self.px(20), self.px(13)),
        )
        self.style.configure(
            "Link.TButton",
            background=window,
            foreground=muted,
            padding=(self.px(6), self.px(3)),
        )
        self.style.configure("TEntry", padding=(self.px(10), self.px(8)))
        self.style.configure(
            "TCombobox", padding=(self.px(10), self.px(6)), arrowsize=self.px(32)
        )
        # Override clam's native read-only/disabled grey field maps.
        for name in ("TEntry", "TCombobox"):
            self.style.map(
                name,
                fieldbackground=[("disabled", soft), ("readonly", soft)],
                foreground=[("disabled", muted), ("readonly", ink)],
            )
        self.style.configure(
            "Status.TEntry",
            background=window,
            fieldbackground=window,
            foreground=muted,
            padding=(self.px(3), self.px(3)),
        )
        self.style.map(
            "Status.TEntry",
            fieldbackground=[("readonly", window)],
            foreground=[("readonly", muted)],
        )
        self.style.configure(
            "TCheckbutton",
            padding=(0, self.px(2)),
            indicatormargin=(0, 0, self.px(6), 0),
        )
        self.style.map(
            "TCheckbutton",
            background=[("active", card)],
            foreground=[("disabled", muted)],
        )
        self.style.configure(
            "Vertical.TScrollbar",
            width=self.px(12),
            borderwidth=0,
            bordercolor=soft,
            lightcolor=soft,
            darkcolor=soft,
            troughcolor=soft,
            background=soft,
        )
        self.root.option_add("*TCombobox*Listbox.background", soft)
        self.root.option_add("*TCombobox*Listbox.foreground", ink)
        self.root.option_add("*TCombobox*Listbox.selectBackground", BLUE)
        self.root.option_add("*TCombobox*Listbox.selectForeground", "#FFFFFF")
        self.root.option_add("*TCombobox*Listbox.font", self.font)
        # Existing dropdowns must also follow a live appearance change.
        for combo in self._comboboxes(self.root):
            listbox = f"{combo}.popdown.f.l"
            # Some macOS Tk versions use a native menu instead of a listbox.
            if self.root.tk.call("winfo", "exists", listbox):
                self.root.tk.call(
                    listbox, "configure", "-background", soft, "-foreground", ink
                )
        if hasattr(self.root, "preview"):
            self.root.preview.configure(
                background=soft,
                foreground=ink,
                selectbackground=BLUE,
                selectforeground="#FFFFFF",
                insertbackground=ink,
                highlightbackground=soft,
                highlightcolor=GOLD,
                font=self.font,
            )

    def _comboboxes(self, parent):
        for child in parent.winfo_children():
            if isinstance(child, ttk.Combobox):
                yield child
            else:
                yield from self._comboboxes(child)
