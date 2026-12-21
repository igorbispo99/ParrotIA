"""Audio Transcriber — a local, free, GUI Whisper transcription tool.

Run with:  parrotia-gui   (or:  python -m parrotia.app)
"""

from __future__ import annotations

import queue
import sys
import threading
import time
import traceback
from pathlib import Path
from tkinter import (
    BooleanVar,
    PhotoImage,
    StringVar,
    TclError,
    Text,
    messagebox,
    ttk,
)
from typing import Optional

import customtkinter as ctk
from PIL import Image
from tkinterdnd2 import COPY, DND_FILES, REFUSE_DROP, TkinterDnD

from . import __version__, _dialogs, _settings, formats
from .i18n import language_label, set_language, t
from ._inputs import collect_audio_files, resolve_inputs
from ._progress import BYTES, ProgressUpdate, describe
from ._reveal import show_files_later
from ._theme import (
    BADGES,
    TEAL_DARK,
    WINDOW_BG,
    ControlTheme,
    Progress,
    ThemedWindow,
    apply_desktop_scale,
    calm_polling,
)
from .resources import (
    APP_ID,
    LICENSE_URL,
    PRIVACY_URL,
    PROJECT_URL,
    bundled_notices,
    open_path,
    open_url,
    set_window_icon,
)
from .transcriber import (
    LANGUAGES,
    SUPPORTED_EXTENSIONS,
    TranscriptionCancelled,
    TranscriptionResult,
    Transcriber,
    backend_options,
)

ctk.set_appearance_mode("System")
ctk.set_default_color_theme("blue")
calm_polling()


def _audio_filetypes() -> "list[tuple[str, str]]":
    return [
        (t("Audio / Video"), " ".join(f"*{ext}" for ext in SUPPORTED_EXTENSIONS)),
        (t("All files"), "*.*"),
    ]


def _download_notice(model: str, size: str) -> str:
    if size:
        return t(
            "Downloading model '{model}' ({size}) — first time setup, please wait…",
            model=model,
            size=size,
        )
    return t(
        "Downloading model '{model}' — first time setup, please wait…", model=model
    )


class TranscriberApp(ThemedWindow, ctk.CTk, TkinterDnD.DnDWrapper):
    def __init__(self) -> None:
        set_language()  # follow the operating system's language
        self._events: "queue.Queue[tuple]" = queue.Queue()
        initial_appearance = None
        if sys.platform == "linux":
            from ._desktop import linux_appearance

            initial_appearance = linux_appearance()
            ctk.set_appearance_mode(initial_appearance or "Light")
        # Use Tk's normalized X11 class explicitly so it stays consistent with
        # StartupWMClass across Tk versions. Keep the canonical ID elsewhere.
        window_class = APP_ID.capitalize() if sys.platform == "linux" else APP_ID
        super().__init__(className=window_class)
        if sys.platform == "darwin":
            # Finder's "Open With" sends files as an event, also at launch. Queue
            # them from the start; they are handled once the window is built.
            self.createcommand(
                "::tk::mac::OpenDocument",
                lambda *paths: self._events.put(("open", paths)),
            )
        apply_desktop_scale(self)

        self.title(t("ParrotIA — Local Audio & Video Transcriber"))
        set_window_icon(self)
        # Never open taller than the screen: on a short or heavily scaled
        # display a fixed 820 would push the Transcribe button off-screen.
        self.geometry(f"860x{min(820, self._screen_limit())}")
        self.minsize(700, min(640, self._screen_limit()))
        self.configure(fg_color=WINDOW_BG)

        if sys.platform == "darwin":
            from ._inference_process import ProcessTranscriber

            self._transcriber = ProcessTranscriber()
        else:
            self._transcriber = Transcriber()
        # Models/devices offered depend on the installed inference backend.
        # (Not ``_options``: that would shadow tkinter.Misc._options.)
        self._backend_opts = backend_options(self._transcriber.backend)
        self._worker: Optional[threading.Thread] = None
        self._cancel_event = threading.Event()
        self._result: Optional[TranscriptionResult] = None
        self._total_jobs = 0
        self._bar_pulsing = False
        # (prefix, update, monotonic time received) behind the status line,
        # redrawn as its time left counts down.
        self._progress_status: Optional[tuple[str, ProgressUpdate, float]] = None
        self._closing = False
        self._running = False
        self._input_files: tuple[Path, ...] = ()
        self._input_error = ""
        self._dnd_available = False
        self._drop_error = ""
        self._shutdown_complete = threading.Event()

        self._control_theme = ControlTheme(self)
        self._build_ui()
        self._theme_listeners = (self._on_theme,)
        self._control_theme.apply_widgets()
        self.after_idle(self._fit_minsize)
        self.bind("<Configure>", self._on_window_configure, add="+")
        self._setup_drop_target()
        self._appearance_watcher = None
        if sys.platform == "linux":
            from ._desktop import AppearanceWatcher

            self._appearance_watcher = AppearanceWatcher(
                lambda mode: self._events.put(("appearance", mode)), initial_appearance
            )
        self._event_poll = self.after(100, self._drain_events)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        if sys.platform == "darwin":
            self.createcommand("::tk::mac::Quit", self._on_close)

    # ----------------------------------------------------------------- UI ---
    # Every widget below is a native ttk/Tk widget drawn by Tk in C. Avoid
    # CustomTkinter widgets here: each one redraws a canvas in Python on every
    # resize event, which made the window lag and leave trails.
    def _build_ui(self) -> None:
        theme = self._control_theme
        px = theme.px
        self._gutter = px(16)
        self.grid_columnconfigure(0, weight=1)
        # The transcript grows with the window but keeps a few lines visible.
        self._preview_min = px(70)
        self._slots: "dict[object, int]" = {}
        self.grid_rowconfigure(3, weight=1, minsize=self._preview_min)

        self._build_hero()

        # --- Input selection (files, folders, or a native drop) -------------
        # A row of its own so the parrot icon can sit to the left of the card
        # when the window is too short for the full banner.
        input_row = ttk.Frame(self, style="Window.TFrame")
        input_row.grid(row=1, column=0, sticky="ew")
        input_row.grid_columnconfigure(1, weight=1)
        self._input_row = input_row
        self._mini_image = PhotoImage(master=self)
        self._mini_size = 0
        self.mini_logo = ttk.Label(
            input_row, image=self._mini_image, style="Window.TLabel"
        )
        file_frame = ttk.Frame(input_row, style="Dropidle.TFrame")
        file_frame.grid(
            row=0, column=1, sticky="ew", padx=self._gutter, pady=(0, px(10))
        )
        self.input_card = file_frame
        self._drop_tone = "idle"
        file_frame.grid_columnconfigure(0, weight=1)
        self.drop_hint = ttk.Label(
            file_frame,
            text=t(
                "Drag and drop audio/video files or folders anywhere in this window."
            ),
            style="Hint.TLabel",
            anchor="w",
            justify="left",
        )
        self.drop_hint.grid(
            row=0, column=0, columnspan=3, sticky="ew", padx=px(12), pady=(px(9), px(8))
        )
        # Wrap the hint to the card's width, only when that width changes.
        file_frame.bind("<Configure>", self._wrap_drop_hint, add="+")

        self.input_var = StringVar(master=self)
        self.file_entry = ttk.Entry(
            file_frame,
            name="input_path",
            font=theme.font,
            textvariable=self.input_var,
            takefocus=True,
        )
        self.file_entry.grid(
            row=1, column=0, sticky="ew", padx=(px(12), px(8)), pady=(0, px(12))
        )
        self.files_btn = self._action_button(
            file_frame, t("Files…"), self._browse_input
        )
        self.files_btn.grid(row=1, column=1, padx=(0, px(6)), pady=(0, px(12)))
        self.folder_btn = self._action_button(
            file_frame, t("Folder…"), self._browse_folder
        )
        self.folder_btn.grid(row=1, column=2, padx=(0, px(12)), pady=(0, px(12)))
        self.input_var.trace_add("write", self._input_edited)

        # --- Options, output formats and folder ----------------------------
        options = self._card(row=2)
        self.options_card = options
        for col in (1, 3):
            options.grid_columnconfigure(col, weight=1, uniform="option")
        self._heading(options, t("Options"), row=0, columnspan=4)

        opts = self._backend_opts
        self.model_var = StringVar(master=self, value=opts.default_model)
        # Language names are shown in their own language; map labels to codes.
        self._language_codes = {language_label(c): c for c in LANGUAGES.values()}
        self.language_var = StringVar(master=self, value=language_label(None))
        self.device_var = StringVar(master=self, value=opts.devices[0])
        self.compute_var = StringVar(master=self, value=opts.compute_types[0])

        self._add_option(
            options, 1, 0, t("Model"), opts.models, self.model_var, "model"
        )
        self._add_option(
            options,
            1,
            2,
            t("Language"),
            list(self._language_codes),
            self.language_var,
            "language",
        )
        self._add_option(
            options, 2, 0, t("Device"), opts.devices, self.device_var, "device"
        )
        self._add_option(
            options, 2, 2, t("Compute"), opts.compute_types, self.compute_var, "compute"
        )

        ttk.Separator(options).grid(
            row=3, column=0, columnspan=4, sticky="ew", padx=px(12), pady=px(6)
        )
        self._heading(options, t("Save as"), row=4, columnspan=4)
        formats_row = ttk.Frame(options)
        formats_row.grid(row=5, column=0, columnspan=4, sticky="w", padx=px(8))
        self.format_vars: "dict[str, BooleanVar]" = {}
        defaults = {"txt", "md", "srt"}
        for i, fmt in enumerate(formats.WRITERS):
            var = BooleanVar(master=self, value=fmt in defaults)
            ttk.Checkbutton(
                formats_row, text=fmt.upper(), variable=var, takefocus=True
            ).grid(row=0, column=i, padx=px(4), pady=px(2))
            self.format_vars[fmt] = var

        out_row = ttk.Frame(options)
        out_row.grid(
            row=6,
            column=0,
            columnspan=4,
            sticky="ew",
            padx=px(12),
            pady=(px(4), px(12)),
        )
        out_row.grid_columnconfigure(0, weight=1)
        out_heading = ttk.Frame(out_row)
        out_heading.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, px(3)))
        out_heading.grid_columnconfigure(0, weight=1)
        ttk.Label(
            out_heading, text=t("Output folder (optional)"), style="Muted.TLabel"
        ).grid(row=0, column=0, sticky="w")
        self.open_folder_var = BooleanVar(
            master=self, value=_settings.get("open_folder")
        )
        ttk.Checkbutton(
            out_heading,
            name="open_folder",
            text=t("Open folder when finished"),
            variable=self.open_folder_var,
            command=lambda: _settings.save("open_folder", self.open_folder_var.get()),
            takefocus=True,
        ).grid(row=0, column=1, sticky="e")
        self.outdir_entry = ttk.Entry(
            out_row, name="output_folder", takefocus=True, font=theme.font
        )
        self.outdir_entry.grid(row=1, column=0, sticky="ew", padx=(0, px(8)))
        self._action_button(
            out_row, t("Choose output folder…"), self._browse_outdir
        ).grid(row=1, column=1)

        # --- Preview --------------------------------------------------------
        preview_card = self._card(row=3, expand=True)
        self.preview_card = preview_card
        preview_card.grid_columnconfigure(0, weight=1)
        preview_card.grid_rowconfigure(1, weight=1)
        self._heading(preview_card, t("Transcript"), row=0)
        # A field-styled frame gives the Text widget rounded corners and a
        # focus outline that match the entries.
        box = ttk.Frame(preview_card, style="Field.TFrame")
        box.grid(row=1, column=0, sticky="nsew", padx=px(12), pady=(0, px(12)))
        box.grid_columnconfigure(0, weight=1)
        box.grid_rowconfigure(0, weight=1)
        self.preview = Text(
            box,
            name="transcript",
            wrap="word",
            takefocus=True,
            height=4,
            width=40,
            relief="flat",
            borderwidth=0,
            highlightthickness=0,
            padx=px(8),
            pady=px(6),
            undo=False,
        )
        scroll = ttk.Scrollbar(box, command=self.preview.yview, takefocus=False)
        self.preview.configure(yscrollcommand=scroll.set)
        self.preview.grid(row=0, column=0, sticky="nsew", padx=(px(4), 0), pady=px(4))
        scroll.grid(row=0, column=1, sticky="ns", padx=px(3), pady=px(6))
        self.preview.bind("<FocusIn>", lambda _e: box.state(["focus"]), add="+")
        self.preview.bind("<FocusOut>", lambda _e: box.state(["!focus"]), add="+")
        # Handle traversal before the Text class bindings consume Tab.
        self.preview.bind(
            "<<NextWindow>>", lambda event: self._leave_preview(forward=True)
        )
        self.preview.bind(
            "<<PrevWindow>>", lambda event: self._leave_preview(forward=False)
        )
        if self.tk.call("tk", "windowingsystem") == "x11":
            self.preview.bind(
                "<ISO_Left_Tab>", lambda event: self._leave_preview(forward=False)
            )
        self._set_preview(t("Your transcript will land right here…"))

        # --- Actions --------------------------------------------------------
        bar = ttk.Frame(self, style="Window.TFrame")
        self.transcribe_btn = self._action_button(
            bar, t("Transcribe"), self._start_transcription, style="Primary.TButton"
        )
        self.transcribe_btn.pack(side="left")
        self.cancel_btn = self._action_button(
            bar, t("Cancel"), self._cancel_transcription, style="Cancel.TButton"
        )
        self.cancel_btn.configure(state="disabled", takefocus=False)
        self.cancel_btn.pack(side="right")
        bar.grid(
            row=4, column=0, sticky="ew", padx=self._gutter - px(3), pady=(0, px(4))
        )

        # --- Progress / status ---------------------------------------------
        self.progress = Progress(self, takefocus=False)
        self.progress.grid(
            row=5, column=0, sticky="ew", padx=self._gutter, pady=(px(2), px(4))
        )

        self._status_text = StringVar(master=self, value=t("Ready when you are."))
        self.status = ttk.Entry(
            self,
            name="transcription_status",
            style="Status.TEntry",
            font=theme.font,
            textvariable=self._status_text,
            state="readonly",
            takefocus=True,
        )
        self.status.grid(
            row=6, column=0, sticky="ew", padx=self._gutter - px(6), pady=(0, px(2))
        )

        # --- Links: privacy statement, license/source and bundled notices ---
        footer = ttk.Frame(self, style="Window.TFrame")
        footer.grid(
            row=7, column=0, sticky="ew", padx=self._gutter - px(9), pady=(0, px(8))
        )
        for label, command in (
            (t("Privacy"), lambda: open_url(PRIVACY_URL)),
            (t("License and source"), lambda: open_url(LICENSE_URL)),
            (t("Third-party notices"), self._show_notices),
        ):
            self._action_button(footer, label, command, style="Link.TButton").pack(
                side="left"
            )
        self.version_label = ttk.Label(
            footer,
            name="version",
            text=f"v{__version__}",
            style="WindowMuted.TLabel",
        )
        self.version_label.pack(side="right", padx=(0, px(9)))

    def _on_theme(self, theme: ControlTheme) -> None:
        """Re-render the few scale-dependent images that are not styles."""
        size = theme.px(56)
        if getattr(self, "_logo_size", None) != size:
            self._logo_size = size
            logo = self._logo_source.resize((size, size), Image.Resampling.LANCZOS)
            flat = Image.new("RGB", logo.size, TEAL_DARK)
            flat.paste(logo, mask=logo.getchannel("A"))
            header = f"P6 {size} {size} 255 ".encode()
            self._logo.configure(data=header + flat.tobytes(), format="ppm")
        for label, (_text, color) in zip(self._badge_labels, BADGES):
            label.configure(image=theme.images[f"Dot.{color}"])
        self._preview_min = theme.px(70)
        self.grid_rowconfigure(
            3, minsize=self._preview_min if self.preview_card.winfo_manager() else 0
        )
        self._hint_width = None
        self._wrap_drop_hint()
        if self.mini_logo.winfo_manager():
            self._render_mini_logo()
        if getattr(self, "_logo_size", None) and self.winfo_ismapped():
            self.after_idle(self._fit_minsize)

    def _collapsible(self) -> "list[tuple[object, int]]":
        """Optional parts of the window, in the order they are kept as space
        shrinks, with their vertical padding. The input row, the action bar,
        progress and status are never collapsed."""
        px = self._control_theme.px
        return [
            (self.options_card, px(10)),
            (self.hero, px(24)),
            (self.preview_card, px(10)),
        ]

    def _measure(self) -> int:
        """Height needed by the always-visible parts; refreshes the cached
        height of each optional part that is currently shown."""
        self.update_idletasks()
        essential = self.winfo_reqheight()
        for widget, pad in self._collapsible():
            if widget.winfo_manager():
                slot = widget.winfo_reqheight() + pad
                if widget is self.preview_card:
                    slot = max(self._preview_min, slot)
                self._slots[widget] = slot
                essential -= slot
        return essential

    def _measure_width(self) -> int:
        """Narrowest width that keeps every control readable. The drop hint
        and the badges wrap, so they do not count; the options card does, and
        it is remembered while hidden so the minimum does not jump around."""
        px = self._control_theme.px
        self.update_idletasks()
        if self.options_card.winfo_manager():
            self._options_width = self.options_card.winfo_reqwidth()
        # The input row: entry, two buttons and their paddings.
        input_row = (
            self.file_entry.winfo_reqwidth()
            + self.files_btn.winfo_reqwidth()
            + self.folder_btn.winfo_reqwidth()
            + px(12 + 8 + 6 + 12)
            + px(24)  # card border/padding
        )
        widest = max(
            getattr(self, "_options_width", 0),
            input_row,
            *(
                w.winfo_reqwidth()
                for w in self.grid_slaves(column=0)
                if w
                not in (
                    self.hero,
                    self.options_card,
                    self.preview_card,
                    self._input_row,
                )
            ),
        )
        return widest + 2 * self._gutter

    def _fit_minsize(self) -> None:
        """Never let the window shrink below its essential content (it varies
        with the language, font and scale). Everything else collapses, see
        ``_update_compact``."""
        try:
            reverse = getattr(self, "_reverse_window_scaling", lambda v: v)
            wanted = int(reverse(self._measure())) + 1
            size = (
                int(reverse(self._measure_width())) + 1,
                min(wanted, self._screen_limit()),
            )
            # Only touch the window manager when it changes: on macOS every
            # wm minsize call re-applies the window constraints and redraws.
            if size != getattr(self, "_applied_minsize", None):
                self._applied_minsize = size
                self.minsize(*size)
            self._update_compact()
        except TclError:
            pass  # closed meanwhile

    def _on_window_configure(self, event) -> None:
        # Never lay out from inside the resize event itself: forcing a layout
        # pass there makes macOS Tk 8.6 redraw endlessly. Do it once, when idle.
        if event.widget is self and not getattr(self, "_compact_pending", False):
            self._compact_pending = True
            self.after_idle(self._run_compact)

    def _run_compact(self) -> None:
        self._compact_pending = False
        try:
            self._update_compact()
        except TclError:
            pass  # closed meanwhile

    def _render_mini_logo(self) -> None:
        """Draw the icon as tall as the input card so the two line up."""
        self.update_idletasks()
        # Capped: a long translated hint wraps onto extra lines and would
        # otherwise make the icon huge.
        px = self._control_theme.px
        size = min(px(88), max(px(48), self.input_card.winfo_reqheight()))
        if size == self._mini_size:
            return
        self._mini_size = size
        logo = self._logo_source.resize((size, size), Image.Resampling.LANCZOS)
        flat = Image.new("RGB", logo.size, TEAL_DARK)
        flat.paste(logo, mask=logo.getchannel("A"))
        header = f"P6 {size} {size} 255 ".encode()
        self._mini_image.configure(data=header + flat.tobytes(), format="ppm")

    def _set_mini_logo(self, on: bool) -> None:
        """Replace the banner by just the parrot icon, left of the input card."""
        px = self._control_theme.px
        if on:
            self._render_mini_logo()
            self.mini_logo.grid(
                row=0, column=0, padx=(self._gutter, 0), pady=(0, px(10))
            )
            self.input_card.grid_configure(padx=(px(10), self._gutter))
        else:
            self.mini_logo.grid_remove()
            self.input_card.grid_configure(padx=self._gutter)

    def _update_compact(self) -> None:
        """Keep the path field and Transcribe button visible at any window
        size. As the window gets shorter the options and then the header are
        replaced by the parrot icon; the transcript takes whatever room is left (so there is never
        an empty gap) and is hidden when even a small one does not fit."""
        height = self.winfo_height()
        if height <= 1:
            return
        budget = height - self._measure()
        margin = self._control_theme.px(12)
        used = 0
        keep = True
        for widget, _pad in self._collapsible()[:-1]:  # options, then header
            slot = self._slots.get(widget, 0)
            shown = bool(widget.winfo_manager())
            # Extra margin before re-showing avoids flicker at the threshold.
            keep = keep and used + slot <= budget - (0 if shown else margin)
            if keep:
                used += slot
            if keep and not shown:
                widget.grid()
            elif not keep and shown:
                widget.grid_remove()
            if widget is self.hero and keep == bool(self.mini_logo.winfo_manager()):
                self._set_mini_logo(not keep)
        preview = self.preview_card
        shown = bool(preview.winfo_manager())
        fits = budget - used >= self._preview_min + (0 if shown else margin)
        if fits and not shown:
            preview.grid()
        elif not fits and shown:
            preview.grid_remove()
        self.grid_rowconfigure(
            3, minsize=self._preview_min if preview.winfo_manager() else 0
        )

    def _screen_limit(self) -> int:
        """Tallest usable window (in logical pixels): the screen height minus
        room for the title bar and taskbar/dock/panel."""
        try:
            reverse = getattr(self, "_reverse_window_scaling", lambda v: v)
            return max(360, int(reverse(self.winfo_screenheight())) - 90)
        except TclError:
            return 820

    def _wrap_drop_hint(self, _event=None) -> None:
        width = self.input_card.winfo_width() - self._control_theme.px(32)
        if width > 50 and width != getattr(self, "_hint_width", None):
            self._hint_width = width
            self.drop_hint.configure(wraplength=width)
            # Wrapping changes the content height, and so the minimum height.
            self.after_idle(self._fit_minsize)

    @staticmethod
    def _action_button(parent, label, command, **kwargs) -> ttk.Button:
        button = ttk.Button(
            parent, text=label, command=command, takefocus=True, **kwargs
        )

        def activate(_event):
            button.invoke()
            return "break"

        button.bind("<Return>", activate)
        button.bind("<KP_Enter>", activate)
        return button

    def _leave_preview(self, *, forward: bool) -> str:
        target = self.preview.tk_focusNext() if forward else self.preview.tk_focusPrev()
        target.focus_set()
        return "break"

    def _show_notices(self) -> None:
        notices = bundled_notices()
        if notices is not None:
            open_path(notices)
        else:
            messagebox.showinfo(
                t("Third-party notices"),
                t(
                    "The installed app includes THIRD_PARTY_NOTICES.txt next to its "
                    "executable. Source and license: {url}",
                    url=PROJECT_URL,
                ),
            )

    # --- Reusable visual building blocks (parrot-themed) --------------------
    def _build_hero(self) -> None:
        """A branded banner-style header: parrot logo, wordmark and badges."""
        theme = self._control_theme
        px = theme.px
        hero = ttk.Frame(self, style="Hero.TFrame")
        self.hero = hero
        hero.grid(
            row=0, column=0, sticky="ew", padx=self._gutter, pady=(px(14), px(10))
        )
        hero.grid_columnconfigure(1, weight=1)

        # A bitmap avoids color-emoji font crashes in older Linux Tk builds.
        with Image.open(Path(__file__).with_name("assets") / "parrotia.png") as logo:
            self._logo_source = logo.convert("RGBA")
        self._logo = PhotoImage(master=self)
        ttk.Label(hero, image=self._logo, style="Hero.TLabel").grid(
            row=0, column=0, rowspan=3, sticky="n", padx=(px(14), px(12)), pady=px(12)
        )

        wordmark = ttk.Frame(hero, style="HeroInner.TFrame")
        wordmark.grid(row=0, column=1, sticky="w", pady=(px(8), 0))
        ttk.Label(wordmark, text="Parrot", style="HeroTitle.TLabel").pack(side="left")
        ttk.Label(wordmark, text="IA", style="HeroAccent.TLabel").pack(side="left")
        ttk.Label(
            hero, text=t("Local Audio & Video Transcriber"), style="HeroSub.TLabel"
        ).grid(row=1, column=1, sticky="w")

        # Badges flow onto a second line when a translation doesn't fit.
        self._badges = ttk.Frame(hero, style="HeroInner.TFrame")
        self._badges.grid(
            row=2, column=1, sticky="ew", padx=(0, px(12)), pady=(px(8), px(12))
        )
        self._badge_labels = [
            ttk.Label(
                self._badges,
                text=" " + t(text),
                image=theme.images[f"Dot.{color}"],
                compound="left",
                style="Badge.TLabel",
            )
            for text, color in BADGES
        ]
        self._badge_rows: "tuple[tuple[int, int], ...]" = ()
        self._badges.bind("<Configure>", self._flow_badges, add="+")
        self._flow_badges()

    def _flow_badges(self, _event=None) -> None:
        """Lay badges out left to right, wrapping when a row is full."""
        gap = self._control_theme.px(6)
        available = self._badges.winfo_width()
        if available <= 1:
            available = 10**6  # not laid out yet: one row
        spots, x, y, height = [], 0, 0, 0
        for label in self._badge_labels:
            width, row_height = label.winfo_reqwidth(), label.winfo_reqheight()
            if x and x + width > available:
                x, y = 0, y + height + gap
            spots.append((x, y))
            x += width + gap
            height = max(height, row_height)
        if tuple(spots) == self._badge_rows:
            return
        self._badge_rows = tuple(spots)
        for label, (x, y) in zip(self._badge_labels, spots):
            label.place(x=x, y=y)
        self._badges.configure(height=y + height)

    def _card(
        self, row: int, *, expand: bool = False, style: str = "Card.TFrame"
    ) -> ttk.Frame:
        card = ttk.Frame(self, style=style)
        px = self._control_theme.px
        card.grid(
            row=row,
            column=0,
            sticky="nsew" if expand else "ew",
            padx=self._gutter,
            pady=(0, px(10)),
        )
        return card

    def _heading(self, parent, text: str, row: int, columnspan: int = 1) -> None:
        px = self._control_theme.px
        ttk.Label(parent, text=text, anchor="w", style="Heading.TLabel").grid(
            row=row,
            column=0,
            columnspan=columnspan,
            sticky="w",
            padx=px(12),
            pady=(px(8), px(4)),
        )

    def _add_option(self, parent, row, col, label, values, variable, name) -> None:
        px = self._control_theme.px
        ttk.Label(parent, text=label, anchor="w", style="Muted.TLabel").grid(
            row=row, column=col, sticky="w", padx=(px(12), px(8)), pady=px(4)
        )
        ttk.Combobox(
            parent,
            name=name,  # stable and ASCII: Tk widget names ignore the UI language
            font=self._control_theme.font,
            values=values,
            textvariable=variable,
            state="readonly",
            takefocus=True,
            width=14,
        ).grid(row=row, column=col + 1, sticky="ew", padx=(0, px(12)), pady=px(4))

    # ------------------------------------------------------------ actions ---
    def _setup_drop_target(self) -> None:
        try:
            # CTk owns the root. Attach TkDnD to that root instead of creating
            # a second Tk interpreter (which breaks CTk on macOS).
            self.TkdndVersion = TkinterDnD.require(self)
            self.drop_target_register(DND_FILES)
            self.dnd_bind("<<DropEnter>>", self._drag_over)
            self.dnd_bind("<<DropPosition>>", self._drag_over)
            self.dnd_bind("<<DropLeave>>", self._drag_leave)
            self.dnd_bind("<<Drop:DND_Files>>", self._drop_files)
            self._dnd_available = True
        except (RuntimeError, TclError) as exc:
            # A missing native extension must not make the whole GUI unusable.
            # Package smoke tests require this feature, so broken bundles fail QA.
            cause = exc.__cause__ or exc.__context__
            self._drop_error = f"{exc}: {cause}" if cause is not None else str(exc)
        self._reset_drop_feedback()

    def _set_drop_tone(self, tone: str, text: str) -> None:
        """Show the drop zone as idle, a valid drag hovering, or an error."""
        if tone != self._drop_tone:
            self._drop_tone = tone
            self.input_card.configure(style=f"Drop{tone}.TFrame")
        style = {"idle": "Hint", "hover": "HintHover", "error": "HintError"}[tone]
        self.drop_hint.configure(text=text, style=f"{style}.TLabel")

    def _reset_drop_feedback(self) -> None:
        tone = "idle"
        if self._running:
            text = t(
                "Transcribing — you can drop another selection when this batch finishes."
            )
        elif self._input_error:
            text = self._input_error
            tone = "error"
        elif not self._dnd_available:
            text = t("Drag and drop unavailable. Choose files with Files… or Folder….")
        elif self._input_files:
            count = len(self._input_files)
            text = (
                t("1 file ready. Click Transcribe to start.")
                if count == 1
                else t("{count} files ready. Click Transcribe to start.", count=count)
            )
        else:
            text = t(
                "Drag and drop audio/video files or folders anywhere in this window."
            )
        self._set_drop_tone(tone, text)

    def _input_edited(self, *_args) -> None:
        # A manually entered path replaces a previous multi-file selection.
        self._input_files = ()
        self._input_error = ""
        self._reset_drop_feedback()

    def _select_inputs(self, paths: list[Path]) -> bool:
        try:
            jobs = resolve_inputs(paths)
        except (OSError, ValueError) as exc:
            self._input_error = str(exc)
            self._reset_drop_feedback()
            return False
        label = (
            str(jobs[0])
            if len(jobs) == 1
            else f"{len(jobs)} files: " + ", ".join(p.name for p in jobs)
        )
        self.input_var.set(label)
        self._input_files = tuple(jobs)
        self._reset_drop_feedback()
        return True

    def open_files(self, paths) -> bool:
        """Select files passed by a file manager, exactly as if dropped here."""
        if self._closing or self._running or not paths:
            return False
        return self._select_inputs([Path(p) for p in paths])

    def _drag_over(self, _event) -> str:
        if self._closing or self._running:
            return REFUSE_DROP
        self._set_drop_tone(
            "hover", t("Release to select audio/video files — then click Transcribe.")
        )
        return COPY

    def _drag_leave(self, _event) -> None:
        if not self._closing:
            self._reset_drop_feedback()

    def _drop_files(self, event) -> str:
        if self._closing or self._running:
            return REFUSE_DROP
        try:
            # Native data is a Tcl list, not whitespace-delimited text. This
            # preserves spaces, braces, Unicode and Windows path separators.
            paths = [Path(p) for p in self.tk.splitlist(event.data)]
        except TclError:
            self._input_error = t("Could not read dropped files.")
            self._reset_drop_feedback()
            return REFUSE_DROP
        return COPY if self._select_inputs(paths) else REFUSE_DROP

    # Choosers are asynchronous on Linux (desktop portal), so results arrive
    # through callbacks; the window keeps repainting while one is open.
    def _browse_input(self) -> None:
        def chosen(paths) -> None:
            if paths and not (self._closing or self._running):
                self._select_inputs([Path(p) for p in paths])

        _dialogs.ask_open_files(
            self, t("Select audio or video"), _audio_filetypes(), chosen
        )

    def _browse_folder(self) -> None:
        def chosen(path) -> None:
            if path and not (self._closing or self._running):
                # Keep a folder as a folder so its contents refresh at start.
                self.input_var.set(path)

        _dialogs.ask_directory(self, t("Select a folder of audio/video files"), chosen)

    _collect_audio_files = staticmethod(collect_audio_files)

    def _browse_outdir(self) -> None:
        def chosen(path) -> None:
            if path and not self._closing:
                self.outdir_entry.delete(0, "end")
                self.outdir_entry.insert(0, path)

        _dialogs.ask_directory(self, t("Select output folder"), chosen)

    def _start_transcription(self) -> None:
        if self._closing or self._running or (self._worker and self._worker.is_alive()):
            return

        raw_path = self.file_entry.get().strip().strip('"')
        try:
            # Revalidate at start in case a selected file has since disappeared.
            inputs = self._input_files or ([Path(raw_path)] if raw_path else [])
            jobs = resolve_inputs(inputs)
        except (OSError, ValueError) as exc:
            messagebox.showwarning(t("Invalid input"), str(exc))
            return

        selected_formats = [f for f, v in self.format_vars.items() if v.get()]
        if not selected_formats:
            messagebox.showwarning(
                t("No format"), t("Select at least one output format.")
            )
            return
        outdir_raw = self.outdir_entry.get().strip().strip('"')

        self._total_jobs = len(jobs)
        self._cancel_event.clear()
        self._set_running(True)
        self._set_preview("")

        params = dict(
            model=self.model_var.get(),
            language=self._language_codes[self.language_var.get()],
            device=self.device_var.get(),
            compute_type=self.compute_var.get(),
        )

        # Check if model needs downloading (first-time setup)
        needs_download = not Transcriber.is_model_cached(
            params["model"], self._transcriber.backend
        )
        self._progress_status = None
        if needs_download:
            size = self._backend_opts.model_sizes.get(params["model"], "")
            self._set_status(_download_notice(params["model"], size))
            self._set_bar(None)
        else:
            self._set_status(
                t("Starting… ({count} files)", count=self._total_jobs)
                if self._total_jobs > 1
                else t("Starting…")
            )
            self._set_bar(0.0)
        self._worker = threading.Thread(
            target=self._run_worker,
            args=(jobs, params, selected_formats, outdir_raw),
            daemon=True,
        )
        self._worker.start()

    def _cancel_transcription(self) -> None:
        self._cancel_event.set()
        self._progress_status = None
        self._set_status(t("Cancelling…"))

    # ------------------------------------------------------------- worker ---
    def _run_worker(
        self,
        jobs: "list[Path]",
        params: dict,
        selected_formats: "list[str]",
        outdir_raw: str,
    ) -> None:
        """Transcribe every file in ``jobs`` in turn, on this worker thread.

        Progress is reported as an overall fraction across all files; a
        per-file failure is collected and the batch continues. Output files are
        written here (pure disk I/O on a snapshot of the settings, so no Tk
        widgets are touched off the main thread).
        """
        total = len(jobs)
        written_all: "list[Path]" = []
        errors: "list[tuple[Path, str]]" = []
        try:
            for index, source in enumerate(jobs):
                if self._cancel_event.is_set():
                    self._events.put(("cancelled",))
                    return

                base, span = index / total, 1 / total

                def report(update: ProgressUpdate, _i=index, _name=source.name) -> None:
                    overall = base + span * update.fraction
                    prefix = f"[{_i + 1}/{total}] {_name} — " if total > 1 else ""
                    self._events.put(
                        ("progress", overall, prefix, update, time.monotonic())
                    )

                try:
                    result = self._transcriber.transcribe(
                        str(source),
                        on_progress=report,
                        cancel_event=self._cancel_event,
                        **params,
                    )
                    written = self._write_result(
                        result, source, selected_formats, outdir_raw
                    )
                except TranscriptionCancelled:
                    self._events.put(("cancelled",))
                    return
                except Exception as exc:  # don't let one bad file abort the batch
                    errors.append((source, str(exc)))
                    continue

                written_all.extend(written)
                self._events.put(("file_done", source, result, written))

            self._events.put(("batch_done", written_all, errors, total))
        except Exception as exc:  # truly unexpected — surface in the GUI thread
            self._events.put(("error", exc, traceback.format_exc()))

    @staticmethod
    def _write_result(
        result: TranscriptionResult,
        source: Path,
        selected_formats: "list[str]",
        outdir_raw: str,
    ) -> "list[Path]":
        outdir = Path(outdir_raw) if outdir_raw else source.parent
        outdir.mkdir(parents=True, exist_ok=True)
        stem = source.stem
        written = []
        for fmt in selected_formats:
            extension, writer = formats.WRITERS[fmt]
            target = outdir / f"{stem}{extension}"
            target.write_text(writer(result), encoding="utf-8")
            written.append(target)
        return written

    def _drain_events(self) -> None:
        self._event_poll = None
        if self._closing:
            return
        try:
            while not self._closing:
                event = self._events.get_nowait()
                self._handle_event(event)
        except queue.Empty:
            pass
        if not self._closing:
            self._render_progress_status()
            self._event_poll = self.after(100, self._drain_events)

    def _handle_event(self, event: tuple) -> None:
        kind = event[0]
        if kind == "appearance":
            ctk.set_appearance_mode(event[1])
        elif kind == "open":
            self.open_files(event[1])
        elif kind == "progress":
            _, overall, prefix, update, received = event
            stats = update.stats
            if stats is not None and stats.unit == BYTES:
                self._set_bar(stats.fraction)  # the model download on its own
            elif overall == 0:
                # Before the first file's audio: downloading with no size
                # yet, or loading the model. Neither has a measurable fraction.
                self._set_bar(None)
            else:
                self._set_bar(overall)
            if not self._cancel_event.is_set():  # keep "Cancelling…" in view
                self._progress_status = (prefix, update, received)
                self._render_progress_status()
        elif kind == "file_done":
            self._on_file_done(event[1], event[2])
        elif kind == "batch_done":
            self._on_batch_done(event[1], event[2], event[3])
        elif kind == "not_shown":
            messagebox.showinfo(event[1], event[2])
        elif kind == "cancelled":
            self._set_running(False)
            self._set_bar(0.0)
            self._set_status(t("Cancelled."))
        elif kind == "error":
            self._set_running(False)
            self._set_bar(0.0)
            self._set_status(t("Error."))
            messagebox.showerror(t("Transcription failed"), str(event[1]))

    def _on_file_done(self, source: Path, result: TranscriptionResult) -> None:
        # Show the just-finished transcript; in batch mode prefix a small header
        # so it's clear which file the preview belongs to.
        self._result = result
        text = formats.to_txt(result)
        if self._total_jobs > 1:
            text = f"▸ {source.name}\n\n{text}"
        self._set_preview(text)

    def _show_saved(self, written: "list[Path]", title: str, message: str) -> None:
        """Select the new files in their folder, or list them in a message.

        The message is for users who turned the folder off, and for desktops
        where it cannot be opened.
        """
        if not self.open_folder_var.get():
            messagebox.showinfo(title, message)
            return

        def done(shown: bool) -> None:
            if not shown:
                self._events.put(("not_shown", title, message))

        show_files_later(written, done)

    def _on_batch_done(self, written: "list[Path]", errors: list, total: int) -> None:
        self._set_running(False)
        self._set_bar(1.0)
        ok = total - len(errors)

        if total == 1 and not errors:
            self._set_status(
                t("Done. Saved: {files}", files=", ".join(p.name for p in written))
            )
            self._show_saved(
                written,
                t("Transcription complete"),
                t("Saved files:\n{files}", files="\n".join(str(p) for p in written)),
            )
            return

        self._set_status(
            t(
                "Done — {ok}/{total} files transcribed, {failed} failed.",
                ok=ok,
                total=total,
                failed=len(errors),
            )
            if errors
            else t(
                "Done — {ok}/{total} files transcribed, all saved.",
                ok=ok,
                total=total,
            )
        )
        lines = [
            t(
                "Transcribed {ok} of {total} file(s); saved {saved} output file(s).",
                ok=ok,
                total=total,
                saved=len(written),
            )
        ]
        if not errors:
            self._show_saved(written, t("Batch complete"), "\n".join(lines))
            return
        lines.append("")
        lines.append(t("Failed:"))
        lines.extend(f"  • {src.name}: {msg}" for src, msg in errors)
        if written and self.open_folder_var.get():
            show_files_later(written)
        messagebox.showinfo(t("Batch complete"), "\n".join(lines))

    # -------------------------------------------------------------- state ---
    def _set_running(self, running: bool) -> None:
        self._running = running
        if not running:
            self._progress_status = None
        focus = self.focus_get()
        self.transcribe_btn.configure(
            state="disabled" if running else "normal", takefocus=not running
        )
        self.cancel_btn.configure(
            state="normal" if running else "disabled", takefocus=running
        )
        for widget in (self.file_entry, self.files_btn, self.folder_btn):
            widget.configure(
                state="disabled" if running else "normal", takefocus=not running
            )
        if running and focus == self.transcribe_btn:
            self.cancel_btn.focus_set()
        elif not running and focus == self.cancel_btn:
            self.transcribe_btn.focus_set()
        self._reset_drop_feedback()

    def _set_status(self, message: str) -> None:
        message = message.replace("📥 ", "")
        if self._status_text.get() != message:
            self._status_text.set(message)

    def _render_progress_status(self) -> None:
        """Show the latest progress, with its time left counted down to now."""
        if self._progress_status is None:
            return
        prefix, update, received = self._progress_status
        self._set_status(prefix + describe(update, time.monotonic() - received))

    def _set_bar(self, fraction: Optional[float]) -> None:
        """Show ``fraction`` (0..1), or a moving bar when it is unknown (None)."""
        pulsing = fraction is None
        if pulsing != self._bar_pulsing:
            self._bar_pulsing = pulsing
            if pulsing:
                self.progress.configure(mode="indeterminate")
                self.progress.start()
            else:
                self.progress.stop()
                self.progress.configure(mode="determinate")
        if fraction is not None:
            self.progress.set(fraction)

    def _set_preview(self, text: str) -> None:
        self.preview.configure(state="normal")
        self.preview.delete("1.0", "end")
        self.preview.insert("1.0", text)
        self.preview.configure(state="disabled")

    def _on_close(self) -> None:
        if self._closing:
            return
        self._closing = True
        watcher = getattr(self, "_appearance_watcher", None)
        if watcher is not None:
            watcher.stop()
        self._cancel_event.set()
        self.transcribe_btn.configure(state="disabled", takefocus=False)
        self.cancel_btn.configure(state="disabled", takefocus=False)
        self.progress.stop()
        self._set_status(t("Closing — cancelling transcription…"))

        def shutdown() -> None:
            try:
                if getattr(self._transcriber, "isolated", False):
                    self._transcriber.close()
                if self._worker is not None:
                    self._worker.join()
                if not getattr(self._transcriber, "isolated", False):
                    self._transcriber.close()
            finally:
                self._shutdown_complete.set()

        threading.Thread(target=shutdown, name="ParrotIA shutdown", daemon=True).start()
        self.after(50, self._finish_close)

    def _finish_close(self) -> None:
        if not self._shutdown_complete.is_set():
            self.after(50, self._finish_close)
            return
        if self._event_poll is not None:
            self.after_cancel(self._event_poll)
            self._event_poll = None
        self.destroy()

    def destroy(self) -> None:
        watcher = getattr(self, "_appearance_watcher", None)
        if watcher is not None:
            watcher.stop()
        super().destroy()


def main(argv=None) -> None:
    """Open the window, selecting any files passed on the command line.

    File managers start the app this way on Linux and in the Microsoft Store
    edition. macOS sends an event instead (see ``TranscriberApp.__init__``).
    """
    args = sys.argv[1:] if argv is None else argv
    app = TranscriberApp()
    app.open_files([arg for arg in args if not arg.startswith("-")])
    app.mainloop()


if __name__ == "__main__":
    import multiprocessing

    multiprocessing.freeze_support()
    main()
