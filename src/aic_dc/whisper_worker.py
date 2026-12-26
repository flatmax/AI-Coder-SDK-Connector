"""The Whisper worker process: ``python -m aic_dc.whisper_worker '<settings>'``.

Started by :class:`aic_dc.transcriber.Transcriber`, which explains why it is a
separate process (the server's ``MKL_NUM_THREADS=1``, which cuts CTranslate2 to
one thread for its matrix maths). One JSON object per
line in each direction:

- out, while starting: ``{"event": "progress", "phase": "downloading", "done",
  "total"}`` (bytes, at most twice a second) while the model downloads, then
  ``{"event": "progress", "phase": "loading"}`` once its files are on disk
- out, once: ``{"event": "ready", "model", "load_seconds", "running_on"}`` after
  the model loads, or ``{"event": "error", "error"}`` if it cannot, then exit
- in: ``{"id", "op": "transcribe", "audio": <b64 int16 PCM>, "language"}``
- out: ``{"id", "text", "language", "seconds"}`` or ``{"id", "error"}``; with
  ``"no_speech": true`` and no text when the voice detector heard no speech in
  the clip, or Whisper answered with punctuation alone

Requests are answered one at a time, in order. The worker exits when stdin
closes — which is also what happens when the server dies, however it dies.

stdout carries only the protocol: file descriptor 1 is pointed at stderr
before anything is imported, so a library that prints — from Python or from
native code — cannot corrupt a reply.

Which engine runs the model
===========================
faster-whisper on an NVIDIA GPU, else whisper.cpp on another Vulkan GPU
(:mod:`aic_dc.whisper_cpp`), else faster-whisper on the CPU. Chosen before
anything is downloaded, because the two take different model files.

Why the download is a step of its own
=====================================
``WhisperModel("large-v3-turbo")`` downloads ~1.6 GB on first use and then
loads it, and says nothing during either; the user waited a minute and a half
for the first dictation with nothing to show why. So the worker downloads
first, through faster-whisper's own ``download_model`` (same repository, same
files, same cache), and hands ``WhisperModel`` the directory. That splits the
wait into two phases the browser can name, and lets the download report bytes.

The bytes come from huggingface_hub. ``snapshot_download`` (1.x) builds two
byte-counting bars from the ``tqdm_class`` it is given: bytes written to disk
and bytes off the network (:class:`_DownloadProgress` says why it reads both).
faster-whisper passes its ``disabled_tqdm``, a module global read at call
time, so the worker swaps in a bar that reports (:func:`_reporting_bar`). A
faster-whisper or huggingface_hub that does not work this way downloads
exactly as before, without the bytes.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from collections.abc import Callable
from typing import Any

#: Seconds between download progress lines. The server only keeps the latest,
#: and the browser asks for it once a second.
_PROGRESS_INTERVAL_S = 0.5

#: huggingface_hub's description of its network-bytes bar, whose total is a
#: guess that grows as bytes arrive. The other byte bar has the real total.
_NETWORK_BAR = "Downloading bytes"


class _DownloadProgress:
    """Turns huggingface_hub's two byte bars into ``progress`` lines.

    Called from the download threads with whichever bar the hub updated.
    Neither bar is enough alone. Measured 2026-12-22 (huggingface_hub 1.32,
    hf_xet, the 78 MB ``tiny`` model): the disk bar moved only as each file
    finished — 0.5 MB, then all 78 MB five seconds later — while the network
    bar moved 35 times in between, against the files' summed size. So the
    count is the larger of the two and the total is the disk bar's, which is
    exact. Nothing is sent while that count equals the total. That happens
    once a download is complete, when ``loading`` follows at once, and at its
    start, before the large file has added its size. Sent then, the browser
    would show 100% before it shows 1%.

    Both bars are read live on every call, never remembered as numbers: the
    hub raises the disk bar's total as each file starts without updating it,
    so a copy taken at its last update says the download is already done.
    """

    def __init__(self, send: Callable[[dict[str, Any]], None]) -> None:
        self._send = send
        self._lock = threading.Lock()
        self._last = 0.0
        self._bars: dict[str, Any] = {}

    def __call__(self, bar: Any) -> None:
        if getattr(bar, "unit", None) != "B":
            return  # the "Fetching N files" counter
        with self._lock:
            # Told apart when first seen: the hub renames both at the end.
            # By identity: tqdm's == compares screen positions.
            if not any(seen is bar for seen in self._bars.values()):
                desc = str(getattr(bar, "desc", "") or "")
                self._bars["network" if desc.startswith(_NETWORK_BAR) else "disk"] = bar
            disk_done, disk_total = _count(self._bars.get("disk"))
            net_done, net_total = _count(self._bars.get("network"))
            total = disk_total or net_total
            done = min(max(disk_done, net_done), total)
            now = time.monotonic()
            if done >= total or now - self._last < _PROGRESS_INTERVAL_S:
                return
            self._last = now
        self._send({
            "event": "progress", "phase": "downloading",
            "done": done, "total": total,
        })


def _count(bar: Any) -> tuple[int, int]:
    """A bar's ``(n, total)`` now, or zeros for one not seen yet."""
    if bar is None:
        return 0, 0
    return int(getattr(bar, "n", 0) or 0), int(getattr(bar, "total", 0) or 0)


def _reporting_bar(report: Callable[[Any], None]) -> type:
    """A real tqdm that draws nothing and calls ``report`` on every update.

    A subclass of tqdm itself rather than a stand-in, so whatever else the hub
    reads off a bar (``format_dict``, ``desc``, the shared lock) is there.
    """
    from tqdm import tqdm

    sink = open(os.devnull, "w")  # noqa: SIM115 - lives as long as the process

    class _ReportingBar(tqdm):
        # No monitor thread: there is nothing on screen for it to keep fresh.
        monitor_interval = 0

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            kwargs.pop("name", None)  # the hub's, which plain tqdm refuses
            # Disabled bars stop counting, and HF_HUB_DISABLE_PROGRESS_BARS
            # (set by the server so nothing reaches its log) would disable it.
            kwargs["disable"] = False
            kwargs["file"] = sink
            super().__init__(*args, **kwargs)

        def update(self, n: float | None = 1) -> bool | None:
            shown = super().update(n)
            report(self)
            return shown

    return _ReportingBar


def _fetch_model(name: str, send: Callable[[dict[str, Any]], None]) -> str:
    """The model's directory, downloaded first when it is not cached.

    Returns ``name`` itself when it is already a directory, or when this
    faster-whisper has no ``download_model`` — ``WhisperModel`` then downloads
    it as it always has, without progress.
    """
    if os.path.isdir(name):
        return name
    try:
        from faster_whisper import utils
    except ImportError:
        return name
    download = getattr(utils, "download_model", None)
    if download is None:
        return name
    if hasattr(utils, "disabled_tqdm"):
        utils.disabled_tqdm = _reporting_bar(_DownloadProgress(send))
    return download(name)


def _cuda_present() -> bool:
    try:
        import ctranslate2

        return ctranslate2.get_cuda_device_count() > 0
    except Exception:  # noqa: BLE001 - no answer is no GPU
        return False


def _load_model(
    settings: dict[str, Any], send: Callable[[dict[str, Any]], None],
) -> tuple[Any, str]:
    """The loaded model and what it runs on, in words for the log."""
    name = settings.get("model") or "large-v3-turbo"
    device = settings.get("device") or "auto"
    threads = int(settings.get("cpu_threads") or 0)

    if device == "vulkan" or (device == "auto" and not _cuda_present()):
        from aic_dc import whisper_cpp

        gpu = whisper_cpp.find_gpu()
        if gpu and whisper_cpp.has_model(name):
            try:
                path = whisper_cpp.fetch_model(
                    name, _reporting_bar(_DownloadProgress(send)),
                )
                send({"event": "progress", "phase": "loading"})
                model = whisper_cpp.WhisperCppModel(path, threads=threads)
                return model, f"{gpu} (whisper.cpp)"
            except Exception as exc:  # noqa: BLE001 - the CPU still works
                if device == "vulkan":
                    raise
                print(f"whisper.cpp failed, using the CPU: {exc}", file=sys.stderr)
        elif device == "vulkan":
            raise RuntimeError(
                f"whisper.cpp has no model called {name!r}" if gpu else
                "whisper_device is vulkan, but whisper-server is not installed "
                "or found no Vulkan GPU"
            )

    from faster_whisper import WhisperModel

    path = _fetch_model(name, send)
    send({"event": "progress", "phase": "loading"})
    model = WhisperModel(
        path,
        device=device,
        compute_type=settings.get("compute_type") or "int8",
        cpu_threads=threads,
    )
    used = getattr(getattr(model, "model", None), "device", None) or device
    return model, f"{used} (faster-whisper)"


def main(argv: list[str]) -> int:
    # The protocol keeps the real stdout; fd 1 itself becomes stderr, so
    # native code writing to it (not only Python's print) lands in the log.
    sys.stdout.flush()
    protocol = os.fdopen(os.dup(1), "w", buffering=1)
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    # Progress is sent from the hub's download threads.
    send_lock = threading.Lock()

    def send(message: dict) -> None:
        line = json.dumps(message) + "\n"
        with send_lock:
            protocol.write(line)
            protocol.flush()

    try:
        settings = json.loads(argv[1]) if len(argv) > 1 else {}
    except ValueError as exc:
        send({"event": "error", "error": f"bad settings: {exc}"})
        return 2

    started = time.monotonic()
    try:
        model, running_on = _load_model(settings, send)
    except Exception as exc:  # noqa: BLE001 - reported to the parent
        send({"event": "error", "error": f"{type(exc).__name__}: {exc}"})
        return 1
    send({
        "event": "ready",
        "model": settings.get("model"),
        "load_seconds": round(time.monotonic() - started, 2),
        "running_on": running_on,
    })

    from aic_dc.transcriber import run_transcription

    beam_size = max(1, int(settings.get("beam_size") or 5))
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            request = json.loads(line)
        except ValueError:
            continue
        rid = request.get("id")
        if request.get("op") != "transcribe":
            send({"id": rid, "error": f"unknown op {request.get('op')!r}"})
            continue
        reply = run_transcription(
            model, request.get("audio") or "", request.get("language"), beam_size,
        )
        send({"id": rid, **reply})
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
