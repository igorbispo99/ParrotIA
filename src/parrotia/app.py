"""Audio Transcriber — a local, free, GUI Whisper transcription tool.

Run with:  parrotia-gui   (or:  python -m parrotia.app)
"""

from __future__ import annotations

import queue
import sys
import threading
import traceback
from pathlib import Path
from typing import List, Optional

import customtkinter as ctk
from tkinter import filedialog, messagebox
from PIL import Image

from . import formats
from .i18n import language_label, set_language, t
from .resources import set_window_icon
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

# --- Brand palette, drawn from banner.png ----------------------------------
# A tropical macaw over a teal sea: parrot-green body, golden belly, sky-blue
# wings and a coral face. These few colours give the whole UI its personality.
TEAL_DARK = "#0E7C7B"  # the sea behind the parrot
GREEN = "#1FAE6B"  # parrot body  -> primary "go" actions
GREEN_HI = "#17935A"
GOLD = "#F4B740"  # golden belly -> the "IA" in the wordmark, highlights
BLUE = "#2D7DD2"  # wing blue    -> secondary buttons / inputs
CORAL = "#EF5B5B"  # parrot face  -> cancel / destructive
CORAL_HI = "#D94848"

# Tuple colours are (light-mode, dark-mode) so the theme adapts to the system.
# Reverse-DNS application ID shared by the desktop entry, icon and AppStream
# metadata (packaging/linux/io.github.igorbispo99.ParrotIA.*).
APP_ID = "io.github.igorbispo99.ParrotIA"

WINDOW_BG = ("#E8F6F4", "#0B2B2C")
CARD_BG = ("#FFFFFF", "#10393A")
CARD_SOFT = ("#F3FBFA", "#0E3233")
INK = ("#0E3233", "#EAF6F4")
MUTED = ("#5A7572", "#8FB7B5")

# Banner-style feature badges: (English label, colour). Labels are translated
# when the UI is built, once the language is known.
_BADGES = [
    ("Local processing", TEAL_DARK),
    ("Private audio", BLUE),
    ("Fast & Easy", GOLD),
    ("Powered by Whisper", GREEN),
]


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


def _fit(text: str, minimum: int) -> int:
    """Button width that fits ``text`` — translations are often longer."""
    return max(minimum, ctk.CTkFont().measure(text) + 36)


class TranscriberApp(ctk.CTk):
    def __init__(self) -> None:
        # The Tk class name becomes the X11/XWayland WM_CLASS instance, letting
        # desktops match the window to the installed launcher of the same ID.
        super().__init__(className=APP_ID)

        set_language()  # follow the operating system's language
        self.title(t("ParrotIA — Local Audio & Video Transcriber"))
        set_window_icon(self)
        self.geometry("860x820")
        self.minsize(740, 680)
        self.configure(fg_color=WINDOW_BG)

        self._transcriber = Transcriber()
        # Models/devices offered depend on the installed inference backend.
        # (Not ``_options``: that would shadow tkinter.Misc._options.)
        self._backend_opts = backend_options(self._transcriber.backend)
        self._worker: Optional[threading.Thread] = None
        self._cancel_event = threading.Event()
        self._events: "queue.Queue[tuple]" = queue.Queue()
        self._result: Optional[TranscriptionResult] = None
        self._total_jobs = 0
        self._downloading = False

        self._build_ui()
        self.after(100, self._drain_events)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ----------------------------------------------------------------- UI ---
    def _build_ui(self) -> None:
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(4, weight=1)

        self._build_hero()

        # --- Input selection (a single file, or a whole folder) -------------
        file_frame = self._card(row=1)
        file_frame.grid_columnconfigure(0, weight=1)
        self._heading(file_frame, t("Choose audio or video"), row=0)

        self.file_entry = ctk.CTkEntry(
            file_frame,
            height=38,
            border_color=BLUE,
            placeholder_text=t("Pick a file — or a whole folder to batch them all…"),
        )
        self.file_entry.grid(row=1, column=0, sticky="ew", padx=(14, 8), pady=(0, 14))
        ctk.CTkButton(
            file_frame,
            text=t("File…"),
            width=_fit(t("File…"), 84),
            height=38,
            fg_color=BLUE,
            hover_color="#246CB8",
            command=self._browse_input,
        ).grid(row=1, column=1, padx=(0, 6), pady=(0, 14))
        ctk.CTkButton(
            file_frame,
            text=t("Folder…"),
            width=_fit(t("Folder…"), 92),
            height=38,
            fg_color=BLUE,
            hover_color="#246CB8",
            command=self._browse_folder,
        ).grid(row=1, column=2, padx=(0, 14), pady=(0, 14))

        # --- Options --------------------------------------------------------
        options = self._card(row=2)
        for col in (1, 3):
            options.grid_columnconfigure(col, weight=1)
        self._heading(options, t("Options"), row=0, columnspan=4)

        opts = self._backend_opts
        self.model_var = ctk.StringVar(value=opts.default_model)
        # Language names are shown in their own language; map labels back to codes.
        self._language_codes = {language_label(c): c for c in LANGUAGES.values()}
        self.language_var = ctk.StringVar(value=language_label(None))
        self.device_var = ctk.StringVar(value=opts.devices[0])
        self.compute_var = ctk.StringVar(value=opts.compute_types[0])

        self._add_option(options, 1, 0, t("Model"), opts.models, self.model_var)
        self._add_option(
            options, 1, 2, t("Language"), list(self._language_codes), self.language_var
        )
        self._add_option(options, 2, 0, t("Device"), opts.devices, self.device_var)
        self._add_option(
            options, 2, 2, t("Compute"), opts.compute_types, self.compute_var
        )

        # --- Output formats + folder ---------------------------------------
        output = self._card(row=3)
        output.grid_columnconfigure(0, weight=1)
        self._heading(output, t("Save as"), row=0)

        formats_row = ctk.CTkFrame(output, fg_color="transparent")
        formats_row.grid(row=1, column=0, sticky="w", padx=8)
        self.format_vars: "dict[str, ctk.BooleanVar]" = {}
        defaults = {"txt", "md", "srt"}
        for i, fmt in enumerate(formats.WRITERS):
            var = ctk.BooleanVar(value=fmt in defaults)
            ctk.CTkCheckBox(
                formats_row,
                text=fmt.upper(),
                variable=var,
                width=70,
                fg_color=GREEN,
                hover_color=GREEN_HI,
            ).grid(row=0, column=i, padx=6, pady=4)
            self.format_vars[fmt] = var

        out_row = ctk.CTkFrame(output, fg_color="transparent")
        out_row.grid(row=2, column=0, sticky="ew", padx=8, pady=(4, 12))
        out_row.grid_columnconfigure(0, weight=1)
        self.outdir_entry = ctk.CTkEntry(
            out_row,
            height=38,
            border_color=BLUE,
            placeholder_text=t("Output folder (defaults to source folder)"),
        )
        self.outdir_entry.grid(row=0, column=0, sticky="ew", padx=(4, 8))
        ctk.CTkButton(
            out_row,
            text=t("Choose…"),
            width=_fit(t("Choose…"), 110),
            height=38,
            fg_color=BLUE,
            hover_color="#246CB8",
            command=self._browse_outdir,
        ).grid(row=0, column=1, padx=(0, 4))

        # --- Preview --------------------------------------------------------
        preview_card = self._card(row=4, weight_row=1)
        preview_card.grid_columnconfigure(0, weight=1)
        preview_card.grid_rowconfigure(1, weight=1)
        self._heading(preview_card, t("Transcript"), row=0)
        self.preview = ctk.CTkTextbox(
            preview_card,
            wrap="word",
            fg_color=CARD_SOFT,
            border_width=0,
        )
        self.preview.grid(row=1, column=0, sticky="nsew", padx=12, pady=(0, 12))
        self.preview.insert("1.0", t("Your transcript will land right here…"))
        self.preview.configure(state="disabled")

        # --- Action bar -----------------------------------------------------
        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.grid(row=5, column=0, sticky="ew", padx=16, pady=(0, 8))
        bar.grid_columnconfigure(1, weight=1)

        self.transcribe_btn = ctk.CTkButton(
            bar,
            # Older Linux Tk builds can crash on color emoji in button fonts.
            text=t("Transcribe"),
            width=_fit(t("Transcribe"), 170),
            height=44,
            corner_radius=22,
            font=ctk.CTkFont(size=15, weight="bold"),
            fg_color=GREEN,
            hover_color=GREEN_HI,
            command=self._start_transcription,
        )
        self.transcribe_btn.grid(row=0, column=0, sticky="w")

        self.cancel_btn = ctk.CTkButton(
            bar,
            text=t("Cancel"),
            width=_fit(t("Cancel"), 110),
            height=44,
            corner_radius=22,
            fg_color=CORAL,
            hover_color=CORAL_HI,
            command=self._cancel_transcription,
            state="disabled",
        )
        self.cancel_btn.grid(row=0, column=2, sticky="e")

        # --- Progress / status ---------------------------------------------
        self.progress = ctk.CTkProgressBar(self, progress_color=GREEN, height=10)
        self.progress.grid(row=6, column=0, sticky="ew", padx=16, pady=(0, 4))
        self.progress.set(0.0)

        self.status = ctk.CTkLabel(
            self, text=t("Ready when you are."), anchor="w", text_color=MUTED
        )
        self.status.grid(row=7, column=0, sticky="ew", padx=16, pady=(0, 12))

    # --- Reusable visual building blocks (parrot-themed) --------------------
    def _build_hero(self) -> None:
        """A branded banner-style header: parrot logo, wordmark and badges."""
        hero = ctk.CTkFrame(self, fg_color=TEAL_DARK, corner_radius=16)
        hero.grid(row=0, column=0, sticky="ew", padx=16, pady=(16, 12))
        hero.grid_columnconfigure(1, weight=1)

        # A bitmap avoids color-emoji font crashes in older Linux Tk builds.
        with Image.open(Path(__file__).with_name("assets") / "parrotia.png") as logo:
            self._logo = ctk.CTkImage(light_image=logo.copy(), size=(64, 64))
        ctk.CTkLabel(hero, text="", image=self._logo).grid(
            row=0, column=0, rowspan=2, padx=(20, 10), pady=(16, 14)
        )

        wordmark = ctk.CTkFrame(hero, fg_color="transparent")
        wordmark.grid(row=0, column=1, sticky="w", padx=(0, 16), pady=(18, 0))
        ctk.CTkLabel(
            wordmark,
            text="Parrot",
            text_color="#FFFFFF",
            font=ctk.CTkFont(size=30, weight="bold"),
        ).grid(row=0, column=0)
        ctk.CTkLabel(
            wordmark,
            text="IA",
            text_color=GOLD,
            font=ctk.CTkFont(size=30, weight="bold"),
        ).grid(row=0, column=1)

        ctk.CTkLabel(
            hero,
            text=t("Local Audio & Video Transcriber"),
            text_color="#C9E9E6",
            font=ctk.CTkFont(size=13),
        ).grid(row=1, column=1, sticky="w", padx=(0, 16), pady=(0, 6))

        badges = ctk.CTkFrame(hero, fg_color="transparent")
        badges.grid(row=2, column=0, columnspan=2, sticky="w", padx=18, pady=(2, 16))
        for i, (text, color) in enumerate(_BADGES):
            ctk.CTkLabel(
                badges,
                text=f"  {t(text)}  ",
                height=26,
                corner_radius=13,
                fg_color=color,
                text_color="#FFFFFF",
                font=ctk.CTkFont(size=11, weight="bold"),
            ).grid(row=0, column=i, padx=(0, 8))

    def _card(self, row: int, weight_row: bool = False) -> ctk.CTkFrame:
        card = ctk.CTkFrame(self, fg_color=CARD_BG, corner_radius=14)
        sticky = "nsew" if weight_row else "ew"
        card.grid(row=row, column=0, sticky=sticky, padx=16, pady=(0, 12))
        return card

    def _heading(self, parent, text: str, row: int, columnspan: int = 1) -> None:
        ctk.CTkLabel(
            parent,
            text=text,
            anchor="w",
            text_color=INK,
            font=ctk.CTkFont(size=14, weight="bold"),
        ).grid(
            row=row, column=0, columnspan=columnspan, sticky="w", padx=14, pady=(12, 8)
        )

    def _add_option(self, parent, row, col, label, values, variable) -> None:
        ctk.CTkLabel(parent, text=label, anchor="w", text_color=MUTED).grid(
            row=row, column=col, sticky="w", padx=(14, 6), pady=10
        )
        ctk.CTkOptionMenu(
            parent,
            values=values,
            variable=variable,
            height=34,
            fg_color=TEAL_DARK,
            button_color=GREEN,
            button_hover_color=GREEN_HI,
        ).grid(row=row, column=col + 1, sticky="ew", padx=(0, 14), pady=10)

    # ------------------------------------------------------------ actions ---
    def _browse_input(self) -> None:
        path = filedialog.askopenfilename(
            title=t("Select audio or video"), filetypes=_audio_filetypes()
        )
        if path:
            self.set_input(path)

    def _browse_folder(self) -> None:
        path = filedialog.askdirectory(
            title=t("Select a folder of audio/video files")
        )
        if path:
            self.set_input(path)

    def set_input(self, path: str) -> None:
        """Show ``path`` (a file or folder) as the input to transcribe."""
        self.file_entry.delete(0, "end")
        self.file_entry.insert(0, path)

    @staticmethod
    def _collect_audio_files(folder: Path) -> "list[Path]":
        """Supported audio/video files directly inside ``folder``, sorted."""
        exts = {ext.lower() for ext in SUPPORTED_EXTENSIONS}
        return sorted(
            p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in exts
        )

    def _browse_outdir(self) -> None:
        path = filedialog.askdirectory(title=t("Select output folder"))
        if path:
            self.outdir_entry.delete(0, "end")
            self.outdir_entry.insert(0, path)

    def _start_transcription(self) -> None:
        if self._worker and self._worker.is_alive():
            return

        raw_path = self.file_entry.get().strip().strip('"')
        if not raw_path:
            messagebox.showwarning(
                t("No input"), t("Please choose an audio file or a folder first.")
            )
            return
        path = Path(raw_path)

        # Resolve the input to a list of files to transcribe: a single file, or
        # every supported audio/video file directly inside a chosen folder.
        if path.is_dir():
            jobs = self._collect_audio_files(path)
            if not jobs:
                messagebox.showwarning(
                    t("No audio files"),
                    t(
                        "No supported audio/video files were found in:\n{path}",
                        path=raw_path,
                    ),
                )
                return
        elif path.is_file():
            jobs = [path]
        else:
            messagebox.showerror(
                t("Not found"), t("No such file or folder:\n{path}", path=raw_path)
            )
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
        if needs_download:
            self._downloading = True
            size = self._backend_opts.model_sizes.get(params["model"], "")
            self._set_status(_download_notice(params["model"], size))
            self.progress.configure(mode="indeterminate")
            self.progress.start()
        else:
            self._downloading = False
            self._set_status(
                t("Starting… ({count} files)", count=self._total_jobs)
                if self._total_jobs > 1
                else t("Starting…")
            )
            self.progress.set(0.0)
        self._worker = threading.Thread(
            target=self._run_worker,
            args=(jobs, params, selected_formats, outdir_raw),
            daemon=True,
        )
        self._worker.start()

    def _cancel_transcription(self) -> None:
        self._cancel_event.set()
        self._set_status(t("Cancelling…"))

    # ------------------------------------------------------------- worker ---
    def _run_worker(
        self,
        jobs: "list[Path]",
        params: dict,
        selected_formats: "list[str]",
        outdir_raw: str,
    ) -> None:
        """Transcribe every file in ``jobs`` in turn, on this daemon thread.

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

                def report(frac: float, msg: str, _i=index, _name=source.name) -> None:
                    overall = base + span * frac
                    prefix = f"[{_i + 1}/{total}] {_name} — " if total > 1 else ""
                    self._events.put(("progress", overall, prefix + msg))

                try:
                    result = self._transcriber.transcribe(
                        str(source),
                        progress_callback=report,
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
            formats.write_output(target, writer(result))
            written.append(target)
        return written

    def _drain_events(self) -> None:
        try:
            while True:
                event = self._events.get_nowait()
                self._handle_event(event)
        except queue.Empty:
            pass
        self.after(100, self._drain_events)

    def _handle_event(self, event: tuple) -> None:
        kind = event[0]
        if kind == "progress":
            _, fraction, message = event
            if self._downloading and fraction > 0:
                # Model download/load complete — switch to normal progress.
                self._downloading = False
                self.progress.stop()
                self.progress.configure(mode="determinate")
            if not self._downloading:
                self.progress.set(fraction)
            self._set_status(message)
        elif kind == "file_done":
            self._on_file_done(event[1], event[2])
        elif kind == "batch_done":
            self._on_batch_done(event[1], event[2], event[3])
        elif kind == "cancelled":
            if self._downloading:
                self._downloading = False
                self.progress.stop()
                self.progress.configure(mode="determinate")
            self._set_running(False)
            self.progress.set(0.0)
            self._set_status(t("Cancelled."))
        elif kind == "error":
            if self._downloading:
                self._downloading = False
                self.progress.stop()
                self.progress.configure(mode="determinate")
            self._set_running(False)
            self.progress.set(0.0)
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

    def _on_batch_done(self, written: "list[Path]", errors: list, total: int) -> None:
        self._set_running(False)
        self.progress.set(1.0)
        ok = total - len(errors)

        if total == 1 and not errors:
            self._set_status(
                t("Done. Saved: {files}", files=", ".join(p.name for p in written))
            )
            messagebox.showinfo(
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
        if errors:
            lines.append("")
            lines.append(t("Failed:"))
            lines.extend(f"  • {src.name}: {msg}" for src, msg in errors)
        messagebox.showinfo(t("Batch complete"), "\n".join(lines))

    # -------------------------------------------------------------- state ---
    def _set_running(self, running: bool) -> None:
        self.transcribe_btn.configure(state="disabled" if running else "normal")
        self.cancel_btn.configure(state="normal" if running else "disabled")

    def _set_status(self, message: str) -> None:
        self.status.configure(text=message.replace("📥 ", ""))

    def _set_preview(self, text: str) -> None:
        self.preview.configure(state="normal")
        self.preview.delete("1.0", "end")
        self.preview.insert("1.0", text)
        self.preview.configure(state="disabled")

    def _on_close(self) -> None:
        self._cancel_event.set()
        self.destroy()


def main(argv: Optional[List[str]] = None) -> None:
    """Open the GUI, preloading a file or folder passed on the command line.

    Windows' "Open with" (and ``parrotia-gui talk.mp3``) supplies the path.
    """
    args = sys.argv[1:] if argv is None else argv
    app = TranscriberApp()
    initial = next((arg for arg in args if not arg.startswith("-")), None)
    if initial:
        app.set_input(initial)
    app.mainloop()


if __name__ == "__main__":
    main()
