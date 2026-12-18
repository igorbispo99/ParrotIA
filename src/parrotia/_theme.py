"""ParrotIA's appearance for native, keyboard-accessible Tk controls.

Every surface (cards, header, badges, buttons, fields, progress bar) is a ttk
widget whose background is an image element. Tk slices those images into nine
parts and stretches them in C, so resizing the window never runs Python drawing
code. (CustomTkinter widgets redraw a canvas in Python on every ``<Configure>``
event, which left visible trails while resizing, especially on X11.)

Images are rendered once per appearance/DPI change, already composited onto the
colour they sit on. Fully opaque photo images are copied straight to the
window; images with translucent pixels force Tk on X11 to read back and blend
the screen on every redraw. Tk's portable image elements also keep the same
controls and class bindings on Linux, Windows and macOS, even when a confined
package cannot see the desktop theme.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import sys
import tkinter as tk
from tkinter import font, ttk

import customtkinter as ctk
from PIL import Image, ImageDraw

TEAL_DARK = "#0E7C7B"
GREEN = "#1FAE6B"
GREEN_HI = "#17935A"
GOLD = "#F4B740"
BLUE = "#2D7DD2"
BLUE_HI = "#246CB8"
CORAL = "#EF5B5B"
# Button fills keep white labels readable (WCAG AA for bold text).
PRIMARY = "#15824F"
PRIMARY_HI = "#106B40"
DANGER = "#D64545"
DANGER_HI = "#B93636"

WINDOW_BG = ("#E8F6F4", "#0B2B2C")
CARD_BG = ("#FFFFFF", "#10393A")
CARD_SOFT = ("#F3FBFA", "#0E3233")
LINE = ("#CFE5E1", "#22504F")
INK = ("#0E3233", "#EAF6F4")
MUTED = ("#56716E", "#8FB7B5")
# Text-on-surface variants of the brand colours, readable in both modes.
GREEN_TEXT = ("#11794A", "#5AD69B")
CORAL_TEXT = ("#C53030", "#FF8A80")
FOCUS = ("#B7791F", GOLD)
HERO_TEXT = "#D3EEEB"

# Typeface preference on Linux, where Tk's "sans-serif" is often a poor match
# for the desktop. The first installed family wins.
_LINUX_FAMILIES = (
    "Inter",
    "Adwaita Sans",
    "Cantarell",
    "Ubuntu",
    "Noto Sans",
    "Roboto",
    "DejaVu Sans",
)

# Opaque images need the colour behind them. Elements are listed with the
# surface they are placed on.
_ON_WINDOW = ("Primary", "Cancel", "Link", "Trough")
_ON_CARD = ("Button", "Field", "Check")

# Image states for buttons, most specific first (ttk uses the first match).
BUTTON_STATES = (
    "disabled",
    "pressed focus",
    "active focus",
    "focus",
    "pressed",
    "active",
)

# Logical sizes shared by images and styles.
ACTION_PADDING = 12
BADGE_PADDING = 4
SCROLL_WIDTH = 10
BAR_HEIGHT = 8

# Drop-zone tones: idle, a valid drag hovering, or a rejected selection.
DROP_TONES = {"idle": BLUE, "hover": GREEN, "error": CORAL}
# Frame styles drawn as a flat fill with image corners and edges, and the
# shape each one uses. Painting a large photo image is slow in Tk on macOS
# (about 80 ms per resize step for the main window with tiled centres), while
# a flat fill costs almost nothing on every platform.
SURFACES = (
    ("Card.TFrame", "Card"),
    ("Hero.TFrame", "Hero"),
    ("Field.TFrame", "Field"),
    *((f"Drop{tone}.TFrame", f"Drop.{tone}") for tone in DROP_TONES),
)
# Logical length of a surface's edge strips: longer edges take more copies.
STRIP_LENGTH = 1536
SURFACE_PIECES = (
    # (piece, layout sticky). Edges first, so the corners are painted over
    # the ends of the edge strips.
    ("n", "new"),
    ("s", "sew"),
    ("w", "nsw"),
    ("e", "nse"),
    ("nw", "nw"),
    ("ne", "ne"),
    ("sw", "sw"),
    ("se", "se"),
)


def _blend(color: str, over: str, alpha: float) -> str:
    """``color`` at ``alpha`` opacity over ``over`` as an opaque hex colour."""
    a = [int(color[i : i + 2], 16) for i in (1, 3, 5)]
    b = [int(over[i : i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(
        f"{round(x * alpha + y * (1 - alpha)):02X}" for x, y in zip(a, b)
    )


def _xft_dpi(root) -> "float | None":
    """The desktop's ``Xft.dpi`` resource, which GNOME/KDE set when scaled."""
    name = ctypes.util.find_library("X11") or "libX11.so.6"
    x11 = ctypes.CDLL(name)
    x11.XOpenDisplay.restype = ctypes.c_void_p
    x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
    x11.XResourceManagerString.restype = ctypes.c_char_p
    x11.XResourceManagerString.argtypes = [ctypes.c_void_p]
    x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
    display = x11.XOpenDisplay(root.winfo_screen().encode())
    if not display:
        return None
    try:
        resources = (x11.XResourceManagerString(display) or b"").decode(
            errors="replace"
        )
    finally:
        x11.XCloseDisplay(display)
    for line in resources.splitlines():
        key, _, value = line.partition(":")
        if key.strip() == "Xft.dpi":
            try:
                return float(value)
            except ValueError:
                return None
    return None


def x11_desktop_scale(root) -> float:
    """The X11 desktop's scale factor from ``Xft.dpi``, or 1 on other platforms.

    GNOME and KDE advertise the desktop scale through ``Xft.dpi`` (192 on a
    200% desktop) while CustomTkinter's Linux scaling stays at 1.
    """
    try:
        if root.tk.call("tk", "windowingsystem") != "x11":
            return 1.0
        dpi = _xft_dpi(root)
        if not dpi:
            return 1.0
        factor = dpi / (72 * float(root.tk.call("tk", "scaling")))
    except Exception:  # noqa: BLE001 -- keep Tk's defaults
        return 1.0
    # Ignore rounding noise and implausible values.
    return round(factor, 2) if 1.1 <= factor <= 4 else 1.0


def x11_text_factor(root, *, family: "str | None" = None) -> float:
    """How much larger than requested Tk draws pixel-sized fonts on X11.

    Newer Tk/Xft builds convert negative pixel sizes into points at Tk's own
    96 dpi and let Xft draw them at ``Xft.dpi`` (2x larger on a 200% desktop).
    Older builds (such as core24's Tk 8.6.14 in the Snap) pass negative sizes
    to Xft as literal pixels, so text is not enlarged by Xft at all. Measure
    a pixel font against the equivalent point font to tell which one this Tk
    does, instead of guessing from ``Xft.dpi`` alone.
    """
    desktop = x11_desktop_scale(root)
    if desktop == 1.0:
        return 1.0
    try:
        tk_scaling = float(root.tk.call("tk", "scaling"))
        points = max(1, round(100 / tk_scaling))
        kwargs = {"root": root}
        if family:
            kwargs["family"] = family
        px_height = font.Font(size=-100, **kwargs).metrics("linespace")
        pt_height = font.Font(size=points, **kwargs).metrics("linespace")
        if not px_height or not pt_height:
            return 1.0
        factor = desktop * (px_height / pt_height)
    except Exception:  # noqa: BLE001 -- keep Tk's defaults
        return 1.0
    # Ignore rounding noise and implausible values.
    return round(factor, 2) if 1.1 <= factor <= 4 else 1.0


def apply_desktop_scale(root) -> None:
    """Scale the whole UI with the X11 desktop, as Windows/macOS already do."""
    factor = x11_desktop_scale(root)
    if factor != 1.0:
        ctk.set_widget_scaling(factor)
        ctk.set_window_scaling(factor)
        # CustomTkinter pins min/max size to the current size for a second
        # after a scale change. Nothing is laid out yet: unpin right away so
        # the window's initial geometry isn't clamped.
        unpin = getattr(root, "_set_scaled_min_max", None)
        if unpin is not None:
            unpin()


def ui_family(root) -> str:
    if sys.platform == "win32":
        return "Segoe UI"
    default = font.Font(root=root, name="TkDefaultFont", exists=True).actual("family")
    if sys.platform == "darwin":
        return default
    families = set(font.families(root))
    return next((name for name in _LINUX_FAMILIES if name in families), default)


class ControlTheme:
    """Renders ParrotIA's ttk styles at the window's current scale and mode."""

    def __init__(self, root):
        self.root = root
        self.style = ttk.Style(root)
        # One image set per theme. A theme's image elements have fixed
        # border slices; re-rendering their images at another scale would
        # leave old themes with images smaller than their borders, which
        # makes Tk's tiling loop spin forever.
        self._image_sets: "dict[str, dict[str, tk.PhotoImage]]" = {}
        self.images: dict[str, tk.PhotoImage] = {}
        self.borders: dict[str, object] = {}
        # Interior colour of each surface drawn with ``pieces``.
        self.fills: dict[str, str] = {}
        family = ui_family(root)
        self.text_factor = x11_text_factor(root, family=family)

        def make(size, weight="normal"):
            return font.Font(root=root, family=family, size=-size, weight=weight)

        # (font, logical pixel size); sizes follow the widget scale.
        self._fonts = {
            "font": (make(13), 13),
            "small_font": (make(11, "bold"), 11),
            "heading_font": (make(14, "bold"), 14),
            "action_font": (make(15, "bold"), 15),
            "title_font": (make(26, "bold"), 26),
        }
        for name, (value, _size) in self._fonts.items():
            setattr(self, name, value)
        self.refresh()

    # ---------------------------------------------------------- helpers ---
    def px(self, value):
        return max(1, round(value * self.scale))

    def color(self, value):
        return value[self.mode] if isinstance(value, tuple) else value

    def _put(self, name: str, image: Image.Image) -> None:
        """Store an opaque PIL image in a Tk photo, updating it in place."""
        if name not in self.images:
            self.images[name] = tk.PhotoImage(master=self.root)
        width, height = image.size
        # PPM needs no compression and Tk decodes it natively.
        header = f"P6 {width} {height} 255 ".encode()
        self.images[name].configure(
            data=header + image.convert("RGB").tobytes(), format="ppm"
        )

    def _shape(
        self,
        name: str,
        *,
        bg: str,
        fill: str,
        radius: float,
        size: "tuple[float, float] | None" = None,
        border: "tuple[float, float] | None" = None,
        outline: "str | None" = None,
        line: float = 1,
        inset: float = 0,
        ring: "str | None" = None,
        mark: "str | None" = None,
        chevron: "str | None" = None,
        box_width: "float | None" = None,
        centre: float = 16,
        pieces: bool = False,
    ) -> None:
        """Draw a rounded rectangle, anti-aliased by 4x supersampling.

        Measurements are logical pixels. Without ``size`` the image is a
        stretchable 9-slice tile: its border just covers the rounded corners
        and the ``centre`` is never empty. Large surfaces use a large centre,
        so Tk copies few tiles when it stretches them. ``border`` is (horizontal, vertical) for images
        stretched along one axis. A ``ring`` is drawn at the outer edge with
        ``inset`` space before the fill, so focus never changes a size.

        With ``pieces`` the four corners and four edge strips are also stored
        as separate images (``name.nw`` … ``name.e``) for surface layouts that
        paint the interior as a flat ``fill`` instead of tiling the centre.
        """
        edge = radius + inset + 1
        if size is None:
            size = (2 * edge + centre, 2 * edge + centre)
            border = (edge, edge)
        if border is None:
            self.borders[name] = 0
        else:
            x, y = (self.px(b) if b else 0 for b in border)
            self.borders[name] = (x, y, x, y)
        k = 4
        width, height = self.px(size[0]), self.px(size[1])
        image = Image.new("RGB", (width * k, height * k), bg)
        draw = ImageDraw.Draw(image)

        def u(value):
            return round(value * self.scale * k)

        if ring:
            draw.rounded_rectangle(
                (0, 0, image.width - 1, image.height - 1),
                radius=u(radius + inset),
                outline=ring,
                width=u(2),
            )
        right = image.width - 1 - u(inset) if box_width is None else u(box_width) - 1
        box = (u(inset), u(inset), right, image.height - 1 - u(inset))
        if chevron is None:
            draw.rounded_rectangle(
                box,
                radius=u(radius),
                fill=fill,
                outline=outline,
                width=u(line) if outline else 0,
            )
        if mark:
            draw.line(
                [(u(6), u(12)), (u(10), u(16)), (u(17), u(8))],
                fill=mark,
                width=u(2.2),
                joint="curve",
            )
        if chevron:
            cx, cy = image.width / 2, image.height / 2
            draw.line(
                [(cx - u(4.5), cy - u(2)), (cx, cy + u(2.5)), (cx + u(4.5), cy - u(2))],
                fill=chevron,
                width=u(2),
                joint="curve",
            )
        image = image.resize((width, height), Image.Resampling.LANCZOS)
        self._put(name, image)
        if pieces:
            self._put_pieces(name, image, fill)

    def _put_pieces(self, name: str, image: Image.Image, fill: str) -> None:
        """Store a surface's corners and edges as separate images.

        Corners keep the 9-slice border size. Each edge keeps only the rows
        (or columns) that differ from the fill, which is just the outline,
        and is repeated to a long strip so Tk paints it in one copy. Every
        image copy is slow on macOS, so a surface costs eight small copies
        instead of one per tile.
        """
        self.fills[name] = fill
        width, height = image.size
        bx, by = self.borders[name][:2]
        right, bottom = width - bx, height - by
        for piece, box in (
            ("nw", (0, 0, bx, by)),
            ("ne", (right, 0, width, by)),
            ("sw", (0, bottom, bx, height)),
            ("se", (right, bottom, width, height)),
        ):
            self._put(f"{name}.{piece}", image.crop(box))
        flat = Image.new("RGB", (1, 1), fill).getpixel((0, 0))
        length = self.px(STRIP_LENGTH)
        for piece, box, vertical, from_end in (
            ("n", (bx, 0, right, by), False, False),
            ("s", (bx, bottom, right, height), False, True),
            ("w", (0, by, bx, bottom), True, False),
            ("e", (right, by, width, bottom), True, True),
        ):
            edge = image.crop(box)
            if vertical:
                edge = edge.transpose(Image.Transpose.TRANSPOSE)
            # Rows from the outer edge inwards; keep up to the last that is
            # not plain fill (at least one).
            rows = [
                edge.crop((0, y, edge.width, y + 1)).getcolors(1)
                != [(edge.width, flat)]
                for y in range(edge.height)
            ]
            if from_end:
                rows.reverse()
            keep = max([i + 1 for i, differs in enumerate(rows) if differs], default=1)
            top = edge.height - keep if from_end else 0
            edge = edge.crop((0, top, edge.width, top + keep))
            strip = Image.new("RGB", (max(length, edge.width), keep))
            for x in range(0, strip.width, edge.width):
                strip.paste(edge, (x, 0))
            if vertical:
                strip = strip.transpose(Image.Transpose.TRANSPOSE)
            self._put(f"{name}.{piece}", strip)

    def _pill_radius(self, text_font, padding: float, inset: float = 0) -> float:
        """The corner radius that makes a control of this text height a pill."""
        height = text_font.metrics("linespace") + 2 * self.px(padding)
        return height / self.scale / 2 - inset - 1

    # --------------------------------------------------------- refresh ---
    def refresh(self):
        self.mode = 1 if ctk.get_appearance_mode() == "Dark" else 0
        self.scale = ctk.ScalingTracker.get_widget_scaling(self.root)
        c = self.color
        window, card, soft, line = map(c, (WINDOW_BG, CARD_BG, CARD_SOFT, LINE))
        ink, muted, focus = map(c, (INK, MUTED, FOCUS))
        for value, size in self._fonts.values():
            # Xft already enlarges text by the desktop scale; don't repeat it.
            value.configure(size=-max(1, round(size * self.scale / self.text_factor)))
        # Image sizes depend on the scale and on the pill controls' text
        # heights; light and dark images of one size share a theme.
        self.theme_name = "ParrotIA-" + "-".join(
            f"{value:g}"
            for value in (
                self.scale,
                self.action_font.metrics("linespace"),
                self.small_font.metrics("linespace"),
            )
        )
        self.images = self._image_sets.setdefault(self.theme_name, {})

        # Surfaces.
        big = {"centre": 64, "pieces": True}
        self._shape("Card", bg=window, fill=card, radius=14, outline=line, **big)
        for tone, color in DROP_TONES.items():
            self._shape(
                f"Drop.{tone}",
                bg=window,
                fill=card,
                radius=14,
                outline=color,
                line=2,
                **big,
            )
        self._shape("Hero", bg=window, fill=TEAL_DARK, radius=18, **big)
        badge = _blend("#FFFFFF", TEAL_DARK, 0.14)
        self._shape(
            "Badge",
            bg=TEAL_DARK,
            fill=badge,
            radius=self._pill_radius(self.small_font, BADGE_PADDING),
        )
        for color in {color for _text, color in BADGES}:
            self._shape(f"Dot.{color}", size=(8, 8), bg=badge, fill=color, radius=4)

        # Buttons: fill colour per state, with a focus ring and fixed inset.
        pill = self._pill_radius(self.action_font, ACTION_PADDING, inset=3)
        for name, bg, fill, hover, radius in (
            ("Button", card, BLUE, BLUE_HI, 8),
            ("Primary", window, PRIMARY, PRIMARY_HI, pill),
            ("Cancel", window, DANGER, DANGER_HI, pill),
            ("Link", window, window, soft, 7),
        ):
            for state in ("",) + BUTTON_STATES:
                self._shape(
                    name + (f".{state}" if state else ""),
                    bg=bg,
                    fill=soft
                    if state == "disabled" and name != "Link"
                    else hover
                    if "pressed" in state or "active" in state
                    else fill,
                    radius=radius,
                    inset=3,
                    ring=focus if "focus" in state else None,
                )

        # Text fields (entries, dropdowns and the transcript box).
        for state, outline, width in (
            ("", line, 1),
            ("hover", BLUE, 1),
            ("disabled", line, 1),
            ("focus", BLUE, 2),
        ):
            self._shape(
                "Field" + (f".{state}" if state else ""),
                bg=card,
                fill=window if state == "disabled" else soft,
                radius=8,
                outline=outline,
                line=width,
                **big,  # also the transcript box
            )
        for state, color in (("", muted), ("disabled", line), ("active", ink)):
            self._shape(
                "Arrow" + (f".{state}" if state else ""),
                size=(28, 20),
                bg=soft,
                fill=soft,
                radius=0,
                chevron=color,
            )
        for state in ("", "disabled", "selected focus", "selected", "focus", "active"):
            selected = "selected" in state
            self._shape(
                "Check" + (f".{state}" if state else ""),
                size=(29, 22),  # the box plus a gap before the label
                box_width=22,
                bg=card,
                fill=(line if "disabled" in state else PRIMARY) if selected else soft,
                radius=6,
                outline=focus
                if "focus" in state
                else BLUE
                if state == "active"
                else muted,
                line=2 if "focus" in state else 1.5,
                mark="#FFFFFF" if selected else None,
            )
        # Thin bars stretch along one axis only.
        for state in ("", "pressed", "active"):
            self._shape(
                "Thumb" + (f".{state}" if state else ""),
                size=(SCROLL_WIDTH, 28),
                border=(0, 6),
                bg=soft,
                fill=BLUE if state else _blend(c(MUTED), soft, 0.6),
                radius=SCROLL_WIDTH / 2,
            )
        bar = dict(size=(26, BAR_HEIGHT), border=(5, 0), radius=BAR_HEIGHT / 2)
        self._shape("Trough", bg=window, fill=line, **bar)
        self._shape("Bar", bg=line, fill=GREEN, **bar)

        self._install_layouts()
        self._configure_styles(window, card, soft, line, ink, muted)
        self.apply_widgets()

    # ---------------------------------------------------------- layouts ---
    def _install_layouts(self):
        # Image-element border slices are fixed at creation. Keep one theme
        # per scale and pill size so rounded corners remain smooth when
        # moving between DPIs.
        theme = self.theme_name
        if theme in self.style.theme_names():
            if self.style.theme_use() != theme:
                self.style.theme_use(theme)
            return
        self.style.theme_create(theme, parent="clam")
        self.style.theme_use(theme)

        def element(name, image, states=()):
            options = {"border": self.borders[image], "padding": 0}
            if self.borders[image] and all(self.borders[image]):
                # A stretchable image must not impose its own size: by
                # default ttk uses the border as padding and the image's
                # size as a minimum, which inflates every control. (Thin
                # bars keep their thickness from the image.)
                options.update(width=0, height=0)
            self.style.element_create(
                f"ParrotIA.{name.lower()}",
                "image",
                self.images[image],
                *((state, self.images[f"{image}.{state}"]) for state in states),
                sticky="nsew",
                **options,
            )

        buttons = BUTTON_STATES
        element("Badge", "Badge")
        element("Button", "Button", buttons)
        element("Primary", "Primary", buttons)
        element("Cancel", "Cancel", buttons)
        element("Link", "Link", buttons)
        element("Field", "Field", ("disabled", "focus", "hover"))
        element("Arrow", "Arrow", ("disabled", "active"))
        element(
            "Check",
            "Check",
            ("disabled", "selected focus", "selected", "focus", "active"),
        )
        element("Thumb", "Thumb", ("pressed", "active"))
        element("Trough", "Trough")
        # ttk's progressbar sizes the element whose name ends in "pbar".
        element("Pbar", "Bar")

        def boxed(element_name, padding, inner):
            return [
                (
                    f"ParrotIA.{element_name}",
                    {
                        "sticky": "nsew",
                        "children": [
                            (padding, {"sticky": "nsew", "children": inner}),
                        ],
                    },
                )
            ]

        for style, name in (
            ("TButton", "button"),
            ("Primary.TButton", "primary"),
            ("Cancel.TButton", "cancel"),
            ("Link.TButton", "link"),
        ):
            self.style.layout(
                style,
                boxed(name, "Button.padding", [("Button.label", {"sticky": "nsew"})]),
            )
        self.style.layout(
            "Badge.TLabel",
            boxed("badge", "Label.padding", [("Label.label", {"sticky": "nsew"})]),
        )
        # Surfaces: a flat fill (the style's background) with the shape's
        # corners and edge strips on top. Only the thin outline is an image.
        for style, image in SURFACES:
            prefix = "ParrotIA." + image.replace(".", "_")
            layout = [("Surface.fill", {"sticky": "nsew"})]
            for piece, sticky in SURFACE_PIECES:
                self.style.element_create(
                    f"{prefix}.{piece}",
                    "image",
                    self.images[f"{image}.{piece}"],
                    sticky="nsew",
                    border=0,
                    padding=0,
                )
                layout.append((f"{prefix}.{piece}", {"sticky": sticky}))
            self.style.layout(style, layout)
        self.style.layout(
            "TEntry",
            boxed("field", "Entry.padding", [("Entry.textarea", {"sticky": "nsew"})]),
        )
        self.style.layout(
            "Status.TEntry",
            boxed("link", "Entry.padding", [("Entry.textarea", {"sticky": "nsew"})]),
        )
        # The arrow sits inside the padding so it never covers the outline.
        self.style.layout(
            "TCombobox",
            boxed(
                "field",
                "Combobox.padding",
                [
                    ("ParrotIA.arrow", {"side": "right", "sticky": ""}),
                    ("Combobox.textarea", {"sticky": "nsew"}),
                ],
            ),
        )
        self.style.layout(
            "TCheckbutton",
            [
                (
                    "Checkbutton.padding",
                    {
                        "sticky": "nsew",
                        "children": [
                            ("ParrotIA.check", {"side": "left", "sticky": ""}),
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
        self.style.layout(
            "Horizontal.TProgressbar",
            [
                (
                    "ParrotIA.trough",
                    {
                        "sticky": "nsew",
                        "children": [
                            ("ParrotIA.pbar", {"side": "left", "sticky": "ns"})
                        ],
                    },
                )
            ],
        )

    # ----------------------------------------------------------- styles ---
    def _configure_styles(self, window, card, soft, line, ink, muted):
        px, style = self.px, self.style
        style.configure(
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
            focuscolor=card,
        )
        # Containers and text.
        style.configure("TFrame", background=card)
        style.configure("Window.TFrame", background=window)
        style.configure("HeroInner.TFrame", background=TEAL_DARK)
        style.configure("TSeparator", background=line)
        style.configure("Card.TFrame", padding=px(4))
        for tone in DROP_TONES:
            style.configure(f"Drop{tone}.TFrame", padding=px(4))
        style.configure("Field.TFrame", padding=px(2))
        style.configure("Hero.TFrame", padding=px(4))
        for surface, image in SURFACES:
            style.configure(surface, background=self.fills[image])
        style.configure("TLabel", background=card, foreground=ink)
        style.configure("Window.TLabel", background=window, foreground=ink)
        style.configure("WindowMuted.TLabel", background=window, foreground=muted)
        style.configure(
            "Brand.TLabel",
            background=window,
            foreground=self.color(GREEN_TEXT),
            font=self.title_font,
        )
        style.configure("Muted.TLabel", foreground=muted)
        style.configure("Heading.TLabel", font=self.heading_font)
        style.configure(
            "WindowHeading.TLabel",
            background=window,
            foreground=ink,
            font=self.heading_font,
        )
        style.configure("Hint.TLabel", font=self.heading_font)
        style.configure(
            "HintHover.TLabel",
            font=self.heading_font,
            foreground=self.color(GREEN_TEXT),
        )
        style.configure(
            "HintError.TLabel",
            font=self.heading_font,
            foreground=self.color(CORAL_TEXT),
        )
        style.configure("Hero.TLabel", background=TEAL_DARK, foreground="#FFFFFF")
        style.configure(
            "HeroTitle.TLabel",
            background=TEAL_DARK,
            foreground="#FFFFFF",
            font=self.title_font,
        )
        style.configure(
            "HeroAccent.TLabel",
            background=TEAL_DARK,
            foreground=GOLD,
            font=self.title_font,
        )
        style.configure("HeroSub.TLabel", background=TEAL_DARK, foreground=HERO_TEXT)
        style.configure(
            "Badge.TLabel",
            background=_blend("#FFFFFF", TEAL_DARK, 0.14),
            foreground="#FFFFFF",
            font=self.small_font,
            padding=(px(10), px(BADGE_PADDING), px(11), px(BADGE_PADDING)),
        )
        # Buttons.
        style.configure(
            "TButton",
            foreground="#FFFFFF",
            anchor="center",
            padding=(px(15), px(9)),
        )
        style.map("TButton", foreground=[("disabled", muted)])
        style.configure(
            "Primary.TButton",
            background=window,
            font=self.action_font,
            width=-12,  # negative: a minimum, so long translations still fit
            padding=(px(28), px(ACTION_PADDING)),
        )
        style.configure(
            "Cancel.TButton",
            background=window,
            font=self.action_font,
            width=-7,
            padding=(px(22), px(ACTION_PADDING)),
        )
        style.configure(
            "Link.TButton",
            background=window,
            foreground=muted,
            padding=(px(9), px(5)),
        )
        style.map(
            "Link.TButton",
            foreground=[("disabled", muted), ("active", ink), ("focus", ink)],
        )
        # Fields.
        style.configure("TEntry", padding=(px(10), px(7)))
        style.configure("TCombobox", padding=(px(10), px(7), px(4), px(7)))
        # Override clam's native read-only/disabled grey field maps.
        for name in ("TEntry", "TCombobox"):
            style.map(
                name,
                fieldbackground=[("disabled", window), ("readonly", soft)],
                foreground=[("disabled", muted), ("readonly", ink)],
                selectbackground=[("!focus", soft), ("focus", BLUE)],
                selectforeground=[("!focus", ink), ("focus", "#FFFFFF")],
            )
        style.configure(
            "Status.TEntry",
            background=window,
            fieldbackground=window,
            foreground=muted,
            padding=(px(6), px(3)),
        )
        style.map(
            "Status.TEntry",
            fieldbackground=[("readonly", window)],
            foreground=[("readonly", muted)],
        )
        style.configure(
            "TCheckbutton",
            padding=(px(2), px(3), px(8), px(3)),
            indicatormargin=(0, 0, px(7), 0),
        )
        style.map(
            "TCheckbutton",
            background=[("active", card)],
            foreground=[("disabled", muted)],
        )
        style.configure(
            "Vertical.TScrollbar",
            width=px(SCROLL_WIDTH),
            arrowsize=px(SCROLL_WIDTH),
            borderwidth=0,
            troughcolor=soft,
            background=soft,
        )
        style.configure(
            "Horizontal.TProgressbar",
            thickness=px(BAR_HEIGHT),
            borderwidth=0,
            background=window,
        )

    def apply_widgets(self):
        """Apply colours to classic Tk widgets and notify the window.

        Styles reach ttk widgets automatically. Dropdown lists and Text
        widgets are classic Tk widgets and need their options set directly.
        """
        root = self.root
        soft, ink = self.color(CARD_SOFT), self.color(INK)
        root.option_add("*TCombobox*Listbox.background", soft)
        root.option_add("*TCombobox*Listbox.foreground", ink)
        root.option_add("*TCombobox*Listbox.selectBackground", BLUE)
        root.option_add("*TCombobox*Listbox.selectForeground", "#FFFFFF")
        root.option_add("*TCombobox*Listbox.font", self.font)
        root.option_add("*TCombobox*Listbox.borderWidth", 0)
        root.option_add("*TCombobox*Listbox.highlightThickness", 0)
        root.option_add("*TCombobox*Listbox.activeStyle", "none")
        # Existing dropdowns must also follow a live appearance change.
        for combo in self._comboboxes(root):
            listbox = f"{combo}.popdown.f.l"
            # Some macOS Tk versions use a native menu instead of a listbox.
            if root.tk.call("winfo", "exists", listbox):
                root.tk.call(
                    listbox,
                    "configure",
                    "-background",
                    soft,
                    "-foreground",
                    ink,
                    "-font",
                    self.font,
                )
        for name in ("preview", "log"):
            text = getattr(root, name, None)
            if text is not None:
                text.configure(
                    background=soft,
                    foreground=ink,
                    selectbackground=BLUE,
                    selectforeground="#FFFFFF",
                    inactiveselectbackground=self.color(LINE),
                    insertbackground=ink,
                    highlightthickness=0,
                    borderwidth=0,
                    font=self.font,
                )
        for callback in getattr(root, "_theme_listeners", ()):
            callback(self)

    def _comboboxes(self, parent):
        for child in parent.winfo_children():
            if isinstance(child, ttk.Combobox):
                yield child
            else:
                yield from self._comboboxes(child)


# Banner-style feature badges: (label, colour of the leading dot).
BADGES = (
    ("Local processing", "#5FD3C9"),
    ("Private audio", "#7DB8F2"),
    ("Fast & Easy", GOLD),
    ("Powered by Whisper", "#4FD192"),
)


class Progress(ttk.Progressbar):
    """A ttk progress bar with the ``set(fraction)`` call the windows use."""

    def __init__(self, master, **kwargs) -> None:
        super().__init__(master, maximum=100, mode="determinate", **kwargs)

    def set(self, fraction: float) -> None:
        self.configure(value=max(0.0, min(1.0, fraction)) * 100)

    def start(self, interval: int = 20) -> None:
        super().start(interval)


class ThemedWindow:
    """Mixin for ``ctk.CTk`` roots: re-render the theme on mode/DPI changes."""

    def _set_appearance_mode(self, mode_string):
        super()._set_appearance_mode(mode_string)
        if hasattr(self, "_control_theme"):
            self._control_theme.refresh()

    def _set_scaling(self, new_widget_scaling, new_window_scaling):
        super()._set_scaling(new_widget_scaling, new_window_scaling)
        if hasattr(self, "_control_theme"):
            self._control_theme.refresh()


def calm_polling() -> None:
    """Reduce CustomTkinter's background timers.

    The appearance tracker re-reads the system theme every 30 ms by default.
    Once a second is plenty for a theme switch and keeps the event loop idle.
    """
    tracker = getattr(ctk, "AppearanceModeTracker", None)
    if tracker is not None and getattr(tracker, "update_loop_interval", 0) < 500:
        tracker.update_loop_interval = 500
