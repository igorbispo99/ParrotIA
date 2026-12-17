"""Installed-app diagnostics for the native TkDnD library and event bindings."""

from __future__ import annotations

import tempfile
from pathlib import Path

from tkinterdnd2 import COPY, DND_FILES


def check_drop_support(app) -> dict:
    """Exercise a fresh app through TkDnD's Tcl dispatcher, without OS gestures.

    Called by frozen-app and installed-Snap smoke tests. Requiring the native
    package catches missing/wrong-architecture libraries; dispatching through
    Tcl also checks registration, child-widget targeting and event substitution.
    No model is loaded and no transcription is started.
    """
    if not app._dnd_available:
        raise RuntimeError("Native drag and drop unavailable: " + app._drop_error)
    call = app.tk.call
    native_types = call("tkdnd::platform_specific_types", DND_FILES)
    target = getattr(app.file_entry, "_entry", app.file_entry)._w
    source = "parrotia-drop-check"
    try:
        with tempfile.TemporaryDirectory(prefix="parrotia-drop-") as directory:
            files = [
                Path(directory) / name for name in ("áudio {1}.wav", "video 2.MP4")
            ]
            for path in files:
                path.touch()
            call("tkdnd::generic::SetDroppedData", "")
            call(
                "tkdnd::generic::HandleEnter",
                target,
                source,
                native_types,
                (),
                (COPY,),
                (),
            )
            action = call("tkdnd::generic::HandlePosition", target, source, (), 0, 0)
            if (
                action != COPY
                or str(app.input_card.cget("style")) != "Drophover.TFrame"
            ):
                raise RuntimeError("Drop hover feedback did not activate")
            call("tkdnd::generic::SetDroppedData", tuple(map(str, files)))
            action = call("tkdnd::generic::HandleDrop", target, source, (), 0, 0, 0)
            if action != COPY or app._input_files != tuple(p.resolve() for p in files):
                raise RuntimeError("Dropped files did not reach the batch selection")
            call("tkdnd::generic::HandleLeave")
            if str(app.input_card.cget("style")) != "Dropidle.TFrame":
                raise RuntimeError("Drop highlight was not cleared")
            return {
                "tkdnd": str(call("package", "require", "tkdnd")),
                "files_selected": len(files),
                "hover_feedback": "ok",
                "tcl_dispatch": "ok",
            }
    finally:
        call("tkdnd::generic::HandleLeave")
        app.input_var.set("")
