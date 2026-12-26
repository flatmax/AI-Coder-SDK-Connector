"""Transcriber — local Whisper speech-to-text for dictation.

``specs5/5-webapp/speech.md`` § Whisper. The browser's Web Speech API sends
the user's audio to the browser vendor's cloud (Microsoft's for Edge,
Google's for Chrome). This service keeps it on the machine running AIC-DC:
the browser records each utterance and sends it here as 16 kHz mono PCM, and
Whisper turns it into text: faster-whisper, or whisper.cpp where that reaches a
GPU faster-whisper cannot (:mod:`aic_dc.whisper_worker` chooses).

Optional dependency
===================
``faster-whisper`` is the ``[whisper]`` extra. Without it
:meth:`Transcriber.is_available` says so and the webapp falls back to the
browser's recogniser — nothing else in the app depends on it. The probe is
``find_spec``, not an import: importing faster-whisper loads CTranslate2 and
PyAV, and the server process never needs either.

Why the model runs in a worker process
======================================
``main.py`` pins the BLAS and OpenMP thread counts to 1 before anything
loads, because threaded OpenBLAS segfaulted inside KeyBERT. The one of those
that slows Whisper is ``MKL_NUM_THREADS``: CTranslate2 does its matrix maths
in Intel MKL, which obeys that variable and ignores ``cpu_threads``.
``OMP_NUM_THREADS=1`` alone does no harm — CTranslate2 sets its own OpenMP
thread count from ``cpu_threads``.

Measured 2026-12-24 on an Intel Core Ultra X7 358H (16 cores, no
hyperthreading), quiet machine, ``large-v3-turbo`` int8, an 11 s clip, 8
threads, three runs each after the model had loaded:

=====================================  ===============
Limits set                             Transcription
=====================================  ===============
none                                   3.4–4.98 s
``OMP_NUM_THREADS=1`` only             4.56–4.89 s
``MKL_NUM_THREADS=1`` only             13.2–15.3 s
all five (what the server sets)        13.2–14.9 s
=====================================  ===============

An earlier explanation (2026-12-22) blamed ``OMP_NUM_THREADS``; it was the
MKL limit, which that run also inherited. Lifting the limits for the whole
server would undo the KeyBERT fix, so Whisper gets its own process
(:mod:`aic_dc.whisper_worker`) started without those variables. The same
boundary keeps the model's ~1.6 GB out of the server and a native crash in
it out of the editor.

The model loads on first use, never at startup: ``large-v3-turbo`` is about
1.6 GB to download the first time and a few seconds to load after that, and
a session that never dictates should pay neither.

Why loading answers ``loading`` rather than waiting
===================================================
The browser gives up on an RPC call after 75 seconds (``remoteTimeout`` in
``app-shell/index.js``), and a first download takes longer than that on most
connections. So :meth:`Transcriber.prepare` starts the worker and returns at
once, and :meth:`Transcriber.transcribe` waits for the load only up to
:data:`_LOAD_WAIT_S`; past that it answers ``{"loading": True}`` and the
browser asks again with the same audio. An utterance spoken while the model
downloads is late, not lost.

What the browser is told while it loads
=======================================
A first load is a minute or more of nothing happening, so while one runs
:meth:`Transcriber.is_available` says what it is doing: ``phase`` is
``starting`` (the worker is coming up and checking the model cache),
``downloading`` (with ``downloaded`` and ``download_total``, in bytes) or
``loading`` (the files are on disk and the model is going into memory), and
``elapsed`` is the seconds since the load began. The worker reports the
phases (:mod:`aic_dc.whisper_worker`); the browser asks once a second while a
load runs (``webapp/src/speech-engine.js``).

Collaborators
=============
Not localhost-gated. Transcribing audio changes nothing in the repo, and a
participant's dictation costs the host no more than their chat messages,
which already run the agent on the host's machine.
"""

from __future__ import annotations

import asyncio
import importlib.util
import itertools
import json
import logging
import os
import sys
import time
from collections import deque
from typing import Any

logger = logging.getLogger(__name__)

#: Sample rate the browser sends and Whisper expects.
SAMPLE_RATE = 16000

#: Longest utterance accepted, in seconds. The browser cuts at 28 s (Whisper's
#: window is 30 s); the slack is for a client that rounds differently. Past
#: this the request is refused rather than transcribed, because a caller
#: sending minutes of audio is not the dictation client.
MAX_SECONDS = 60

#: How long :meth:`Transcriber.transcribe` waits for a model still loading
#: before answering ``loading``. Well under the browser's 75 s call timeout.
_LOAD_WAIT_S = 45.0

#: How long one transcription may take before the worker is presumed wedged.
#: Under the browser's 75 s timeout, so the user hears why.
_REQUEST_TIMEOUT_S = 60.0

DEFAULT_SETTINGS: dict[str, Any] = {
    "model": "large-v3-turbo",
    "device": "auto",
    "compute_type": "int8",
    "cpu_threads": 0,
    "beam_size": 5,
}

#: What counts as speech: this much sound, in seconds, that the voice detector
#: is this sure of. Both matter. Until 2026-12-26 one 32 ms frame at 0.2 was
#: enough, and noise reaches that often: a third of the household noises tried
#: got through, and Whisper typed "Thank you." or worse for them. Whisper's own
#: confidence cannot catch it: it is as sure of those as of real speech.
#: The measurements are in ``specs5/5-webapp/speech.md`` § The noise gate.
_SPEECH_THRESHOLD = 0.5
_MIN_SPEECH_S = 0.12

#: Variables main.py sets to 1 for the KeyBERT fix, removed for the worker.
#: ``MKL_NUM_THREADS`` is the one that matters to CTranslate2 (see the module
#: docstring); the rest go too, so the worker's environment is not a puzzle.
_THREAD_CAPS = (
    "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "OMP_NUM_THREADS",
    "BLIS_NUM_THREADS", "VECLIB_MAXIMUM_THREADS",
)

#: Live worker processes, for :func:`kill_workers` at shutdown.
_WORKERS: set[Any] = set()


def _probe_faster_whisper() -> bool:
    if getattr(sys, "frozen", False):
        # A PyInstaller binary cannot start ``python -m`` for the worker,
        # and release builds do not bundle the extra anyway.
        return False
    try:
        return importlib.util.find_spec("faster_whisper") is not None
    except (ImportError, ValueError):
        return False


def resolve_threads(requested: int) -> int:
    """The worker's thread count: the setting, else half the CPUs.

    Half rather than all: on a Core Ultra X7 358H (16 cores, no
    hyperthreading, a mix of performance and efficiency cores) 8 threads beat
    16 (4.0 s against 4.9 s, 2026-12-22), and the editor and the agent want
    the rest.
    """
    if requested and requested > 0:
        return int(requested)
    return max(1, (os.cpu_count() or 4) // 2)


def kill_workers() -> None:
    """Kill every Whisper worker, synchronously. For the exit path.

    A worker also exits by itself when its stdin closes, which is what
    happens when the server dies; this is for the shutdown handler, which
    leaves through ``os._exit`` and should not leave a 1.6 GB process
    finishing a transcription nobody will read.
    """
    for proc in list(_WORKERS):
        try:
            if proc.returncode is None:
                proc.kill()
        except Exception:  # noqa: BLE001 - best effort at exit
            pass
    _WORKERS.clear()


class WorkerError(RuntimeError):
    """The worker failed to start, failed to load, or died."""


class _Worker:
    """One ``python -m aic_dc.whisper_worker`` process and its JSON-line pipe.

    Requests go down stdin one line each, answers come back on stdout one
    line each, matched by ``id``. The worker answers in order and handles
    one request at a time, so concurrent callers simply queue.
    """

    def __init__(self, settings: dict[str, Any]) -> None:
        self.settings = settings
        self._proc: asyncio.subprocess.Process | None = None
        self._ready: asyncio.Future | None = None
        self._pending: dict[int, asyncio.Future] = {}
        self._ids = itertools.count(1)
        self._stderr_tail: deque[str] = deque(maxlen=20)
        #: The worker's latest ``progress`` event, without ``event``.
        self.progress: dict[str, Any] = {"phase": "starting"}
        #: What the model runs on, once loaded: "cpu (faster-whisper)".
        self.running_on: str | None = None

    @property
    def alive(self) -> bool:
        return self._proc is not None and self._proc.returncode is None

    async def start(self) -> None:
        """Start the process; resolves once the model is loaded."""
        env = {k: v for k, v in os.environ.items() if k not in _THREAD_CAPS}
        threads = resolve_threads(int(self.settings.get("cpu_threads") or 0))
        env["OMP_NUM_THREADS"] = str(threads)
        env["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
        loop = asyncio.get_running_loop()
        self._ready = loop.create_future()
        self._proc = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "aic_dc.whisper_worker",
            json.dumps({**self.settings, "cpu_threads": threads}),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
        _WORKERS.add(self._proc)
        asyncio.ensure_future(self._read_stdout())
        asyncio.ensure_future(self._read_stderr())
        await self._ready

    async def request(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not self.alive or self._proc is None or self._proc.stdin is None:
            raise WorkerError("the Whisper worker is not running")
        rid = next(self._ids)
        future = asyncio.get_running_loop().create_future()
        self._pending[rid] = future
        line = json.dumps({"id": rid, **payload}) + "\n"
        try:
            self._proc.stdin.write(line.encode())
            await self._proc.stdin.drain()
            return await asyncio.wait_for(future, _REQUEST_TIMEOUT_S)
        except asyncio.TimeoutError:
            self.kill()
            raise WorkerError(
                f"Whisper took longer than {_REQUEST_TIMEOUT_S:.0f}s; restarted"
            ) from None
        except (BrokenPipeError, ConnectionResetError) as exc:
            raise WorkerError(f"the Whisper worker exited: {exc}") from exc
        finally:
            self._pending.pop(rid, None)

    def kill(self) -> None:
        if self._proc is not None and self._proc.returncode is None:
            try:
                self._proc.kill()
            except ProcessLookupError:
                pass

    def _why_it_died(self) -> str:
        tail = [ln for ln in self._stderr_tail if ln.strip()]
        return tail[-1] if tail else "the Whisper worker exited"

    async def _read_stdout(self) -> None:
        assert self._proc is not None and self._proc.stdout is not None
        try:
            async for raw in self._proc.stdout:
                try:
                    msg = json.loads(raw)
                except ValueError:
                    logger.debug("whisper worker: %s", raw.decode(errors="replace").rstrip())
                    continue
                event = msg.get("event")
                if event == "ready":
                    self.running_on = msg.get("running_on")
                    if self._ready and not self._ready.done():
                        self._ready.set_result(msg)
                elif event == "error":
                    if self._ready and not self._ready.done():
                        self._ready.set_exception(WorkerError(msg.get("error") or "load failed"))
                elif event == "progress":
                    self.progress = {k: v for k, v in msg.items() if k != "event"}
                else:
                    future = self._pending.get(msg.get("id"))
                    if future is not None and not future.done():
                        future.set_result(msg)
        except asyncio.CancelledError:
            # The loop is closing. Waiting below for a process whose stdin
            # is still open would never return, so take it down first.
            self.kill()
            raise
        finally:
            await self._proc.wait()
            _WORKERS.discard(self._proc)
            await asyncio.sleep(0)  # let stderr's reader take the last lines
            err = WorkerError(self._why_it_died())
            if self._ready and not self._ready.done():
                self._ready.set_exception(err)
            for future in self._pending.values():
                if not future.done():
                    future.set_exception(err)

    async def _read_stderr(self) -> None:
        assert self._proc is not None and self._proc.stderr is not None
        async for raw in self._proc.stderr:
            text = raw.decode(errors="replace").rstrip()
            self._stderr_tail.append(text)
            logger.debug("whisper worker: %s", text)


class Transcriber:
    """RPC service: ``Transcriber.is_available``, ``prepare``, ``transcribe``.

    ``worker_factory`` is for tests: it takes the resolved settings and
    returns an object shaped like :class:`_Worker` (``start``, ``request``,
    ``alive``, ``kill``).
    """

    def __init__(self, config: Any = None, worker_factory: Any = None) -> None:
        self._config = config
        self._worker_factory = worker_factory or _Worker
        self._worker: Any = None
        self._load_task: asyncio.Task | None = None
        self._load_error: str | None = None
        self._load_started: float | None = None
        self._loaded_at: float | None = None
        self._collab: Any = None

    # ------------------------------------------------------------------
    # Configuration
    # ------------------------------------------------------------------

    @property
    def _settings(self) -> dict[str, Any]:
        reader = getattr(self._config, "speech_config", None)
        if isinstance(reader, dict):
            return {**DEFAULT_SETTINGS, **reader}
        return dict(DEFAULT_SETTINGS)

    def _available(self) -> bool:
        return self._worker_factory is not _Worker or _probe_faster_whisper()

    @property
    def _loaded(self) -> bool:
        return (
            self._worker is not None
            and self._worker.alive
            and self._load_task is not None
            and self._load_task.done()
            and not self._load_task.cancelled()
            and self._load_task.exception() is None
        )

    # ------------------------------------------------------------------
    # RPC surface
    # ------------------------------------------------------------------

    def is_available(self) -> dict[str, Any]:
        """Whether Whisper can run here, and the state of its model.

        Cheap: a module lookup and some attribute reads. Never loads. While a
        load runs it also carries ``phase``, ``elapsed`` and, while the model
        downloads, ``downloaded`` and ``download_total`` (see the module
        docstring). Once loaded, ``running_on`` names the hardware and engine.
        """
        available = self._available()
        loading = self._load_task is not None and not self._load_task.done()
        out: dict[str, Any] = {
            "available": available,
            "model": self._settings["model"],
            "loaded": self._loaded,
            "loading": loading,
        }
        if not available:
            out["reason"] = (
                "faster-whisper is not installed — "
                'pip install "aic-dc[whisper]"'
            )
        elif self._load_error:
            out["error"] = self._load_error
        if loading:
            out.update(self._load_progress())
        elif out["loaded"] and getattr(self._worker, "running_on", None):
            out["running_on"] = self._worker.running_on
        return out

    async def prepare(self) -> dict[str, Any]:
        """Start the worker and its model load if not running. Returns at once.

        Called when dictation is switched on, so the load overlaps the user
        starting to speak. A failed load is retried by the next call.
        """
        if not self._available():
            return {"error": "unavailable", **self.is_available()}
        self._ensure_loading()
        return self.is_available()

    async def transcribe(
        self, audio_b64: str, language: str | None = None,
    ) -> dict[str, Any]:
        """Transcribe one utterance of base64 16 kHz mono int16 PCM.

        Returns ``{"text", "language", "seconds"}``; ``{"loading": True}``
        when the model is still loading after :data:`_LOAD_WAIT_S` (ask again
        with the same audio); or ``{"error": ...}``.
        """
        if not self._available():
            return {"error": "unavailable", **self.is_available()}
        if not isinstance(audio_b64, str) or not audio_b64:
            return {"error": "no audio"}
        # Checked on the encoded length, before anything is decoded or sent.
        if len(audio_b64) * 3 // 4 > MAX_SECONDS * SAMPLE_RATE * 2 + 4:
            return {"error": f"utterance longer than {MAX_SECONDS} s"}

        if not await self._wait_for_model():
            if self._load_error:
                return {"error": f"Whisper could not start: {self._load_error}"}
            return {"loading": True, **self.is_available()}

        started = time.monotonic()
        try:
            reply = await self._worker.request({
                "op": "transcribe",
                "audio": audio_b64,
                "language": language if isinstance(language, str) else None,
            })
        except WorkerError as exc:
            logger.warning("Whisper transcription failed: %s", exc)
            return {"error": f"transcription failed: {exc}"}
        reply.pop("id", None)
        if reply.pop("no_speech", False):
            # Said out loud, so a dictation that goes missing can be traced.
            logger.info("Whisper: no speech heard in a %.1f s clip; nothing typed",
                        len(audio_b64) * 3 / 4 / (SAMPLE_RATE * 2))
        if "error" not in reply:
            reply.setdefault("seconds", round(time.monotonic() - started, 3))
        return reply

    # ------------------------------------------------------------------
    # Worker lifecycle
    # ------------------------------------------------------------------

    def _ensure_loading(self) -> asyncio.Task | None:
        if self._loaded:
            return None
        if self._load_task is None or self._load_task.done():
            if self._worker is not None:
                self._worker.kill()
                # Until _load replaces it, so its progress is not reported.
                self._worker = None
            self._load_error = None
            self._load_started = time.monotonic()
            self._load_task = asyncio.ensure_future(self._load())
            # prepare() starts the load and does not await it; retrieving
            # the exception here keeps a failed load from being logged
            # again as "never retrieved". _load_error carries it.
            self._load_task.add_done_callback(
                lambda t: t.cancelled() or t.exception()
            )
        return self._load_task

    def _load_progress(self) -> dict[str, Any]:
        """The running load's ``phase`` and ``elapsed``, plus bytes if any."""
        progress = getattr(self._worker, "progress", None) or {}
        phase = progress.get("phase") or "starting"
        out: dict[str, Any] = {"phase": phase}
        if phase == "downloading":
            out["downloaded"] = int(progress.get("done") or 0)
            out["download_total"] = int(progress.get("total") or 0)
        if self._load_started is not None:
            out["elapsed"] = round(time.monotonic() - self._load_started, 1)
        return out

    async def _wait_for_model(self) -> bool:
        task = self._ensure_loading()
        if task is not None:
            try:
                await asyncio.wait_for(asyncio.shield(task), _LOAD_WAIT_S)
            except asyncio.TimeoutError:
                return False
            except Exception:  # noqa: BLE001 - recorded by _load
                return False
        return self._loaded

    async def _load(self) -> None:
        settings = self._settings
        started = time.monotonic()
        logger.info(
            "Starting Whisper (%s); the first use downloads the model…",
            settings["model"],
        )
        worker = self._worker_factory(settings)
        self._worker = worker
        try:
            await worker.start()
        except Exception as exc:  # noqa: BLE001 - surfaced through is_available
            self._load_error = str(exc) or type(exc).__name__
            logger.warning("Whisper (%s) failed to start: %s",
                           settings["model"], self._load_error)
            worker.kill()
            raise
        logger.info("Whisper (%s) ready in %.1fs on %s",
                    settings["model"], time.monotonic() - started,
                    getattr(worker, "running_on", None) or "an unnamed device")


# ---------------------------------------------------------------------------
# The work itself — run inside the worker process, kept here so it is
# importable and testable without starting one.
# ---------------------------------------------------------------------------


def whisper_language(tag: str | None) -> str | None:
    """Whisper's language code for a BCP-47 tag, or None to auto-detect.

    Whisper has no notion of region — ``en-AU`` and ``en-US`` are both
    ``en`` — so the region is dropped. A language Whisper does not know is
    left to auto-detection rather than refused.
    """
    if not isinstance(tag, str) or not tag.strip():
        return None
    base = tag.strip().replace("_", "-").split("-")[0].lower()
    try:
        from faster_whisper.tokenizer import _LANGUAGE_CODES
    except Exception:  # noqa: BLE001
        return base or None
    return base if base in _LANGUAGE_CODES else None


def decode_pcm16(audio_b64: str) -> Any:
    """Base64 little-endian int16 PCM → float32 numpy array in [-1, 1)."""
    import base64

    import numpy as np

    raw = base64.b64decode(audio_b64, validate=True)
    if len(raw) % 2:
        raw = raw[:-1]
    return np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0


def has_speech(audio: Any) -> bool:
    """Whether a clip holds enough speech to be worth transcribing.

    A question, never an edit: the clip goes to Whisper as it is or not at all.
    It is needed because Whisper answers noise with words, on either engine.
    """
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    # With no padding and no silence bridged, what comes back is exactly the
    # frames over the threshold, so adding them up is the time spent speaking.
    spoken = get_speech_timestamps(audio, VadOptions(
        threshold=_SPEECH_THRESHOLD, neg_threshold=_SPEECH_THRESHOLD,
        min_silence_duration_ms=0, speech_pad_ms=0,
    ))
    return sum(s["end"] - s["start"] for s in spoken) >= _MIN_SPEECH_S * SAMPLE_RATE


def run_transcription(
    model: Any, audio_b64: str, language: str | None, beam_size: int,
) -> dict[str, Any]:
    """One request, start to finish. Returns the reply dict; never raises."""
    started = time.monotonic()
    try:
        audio = decode_pcm16(audio_b64)
    except Exception as exc:  # noqa: BLE001 - malformed input
        return {"error": f"audio could not be decoded: {exc}"}
    if audio.size == 0:
        return {"text": "", "language": None, "seconds": 0.0}
    lang = whisper_language(language)
    if not getattr(model, "is_multilingual", True):
        lang = None
    try:
        if not has_speech(audio):
            return {
                "text": "", "language": lang, "no_speech": True,
                "seconds": round(time.monotonic() - started, 3),
            }
        segments, info = model.transcribe(
            audio,
            language=lang,
            beam_size=beam_size,
            # Each utterance stands alone; carrying text across them is how
            # Whisper ends up repeating a phrase forever.
            condition_on_previous_text=False,
            # Trims the silence the browser's detector left. whisper.cpp takes
            # the clip whole. Clips of only noise were dropped above.
            vad_filter=True,
        )
        text = "".join(segment.text for segment in segments).strip()
    except Exception as exc:  # noqa: BLE001 - reported, not raised
        return {"error": f"transcription failed: {exc}"}
    reply = {
        "text": text,
        "language": getattr(info, "language", None),
        "seconds": round(time.monotonic() - started, 3),
    }
    if not any(ch.isalnum() for ch in text):
        # "." is Whisper's other answer to noise.
        reply.update(text="", no_speech=True)
    return reply
