"""whisper.cpp on a Vulkan GPU, for the Whisper worker.

``specs5/5-webapp/speech.md`` § Which engine runs it. faster-whisper's PyPI
wheel uses NVIDIA GPUs and nothing else, so on an AMD or Intel GPU it runs on
the CPU. whisper.cpp reaches those through Vulkan. Measured 2026-12-24 on a
Radeon 860M, ``large-v3-turbo``, an 11 s clip: 4.5 s on the CPU, 1.5 s here.

It is driven through its own ``whisper-server`` program, from the system's
package, rather than Python bindings: the bindings' published wheels have no
Vulkan, and the struct their alternative would pass (``whisper_full_params``)
changes between releases. The server keeps the model loaded between
utterances; it listens on loopback only, on a free port, under a random path.
That path is what keeps a web page in the user's browser from reaching it —
its ``/load`` opens any file it is told to.

:class:`WhisperCppModel` has the part of faster-whisper's ``WhisperModel``
that :func:`aic_dc.transcriber.run_transcription` uses, so nothing past the
worker's choice of engine knows which one it has.
"""

from __future__ import annotations

import ctypes
import http.client
import io
import json
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import time
import wave
from types import SimpleNamespace
from typing import Any

_SERVER = "whisper-server"
_REPO = "ggerganov/whisper.cpp"

#: The names faster-whisper takes that whisper.cpp publishes too.
_ALIASES = {"large": "large-v3", "turbo": "large-v3-turbo"}
_MODELS = {
    "tiny", "tiny.en", "base", "base.en", "small", "small.en",
    "medium", "medium.en", "large-v1", "large-v2", "large-v3", "large-v3-turbo",
}

#: ``ggml_vulkan: 0 = AMD Radeon 860M Graphics (RADV KRACKAN1) (radv) | uma: …``
_GPU_LINE = re.compile(r"^ggml_vulkan: \d+ = (.+?)(?: \(| \|)", re.MULTILINE)

#: How long the model may take to load before the attempt is given up.
_START_TIMEOUT_S = 120.0

#: How sure the voice detector must be that a clip holds speech. Lower than its
#: usual 0.5, because losing a word costs more than transcribing a noise.
#: Measured 2026-12-24 on 0.3–0.8 s pieces of speech: 0.5 rejected 12–26% of
#: the clean ones, 0.2 rejected 2–5%, and 0.2 still refused all the hum,
#: thumps, clicks and brown noise tried (8 of 40 white-noise clips got through).
_SPEECH_THRESHOLD = 0.2


def find_gpu() -> str | None:
    """The Vulkan GPU whisper.cpp would use, or None if it would use none.

    Asks whisper.cpp itself, whose ``--help`` lists the devices first (under
    0.1 s, no model needed). It leaves out software Vulkan drivers. Linux only,
    because that is where :func:`_die_with_parent` works; without it a killed
    worker would leave the server holding the GPU.
    """
    server = shutil.which(_SERVER)
    if server is None or sys.platform != "linux":
        return None
    try:
        out = subprocess.run(
            [server, "--help"], stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=15,
        ).stdout.decode(errors="replace")
    except (OSError, subprocess.SubprocessError):
        return None
    match = _GPU_LINE.search(out)
    return match.group(1).strip() if match else None


def has_model(name: str) -> bool:
    """Whether ``name`` is a model whisper.cpp publishes, or a ``.bin`` file."""
    return _ALIASES.get(name, name) in _MODELS or (
        name.endswith(".bin") and os.path.isfile(name)
    )


def fetch_model(name: str, bar_class: type) -> str:
    """The model's file, downloaded first when it is not cached.

    Its own copy, ~1.6 GB for ``large-v3-turbo``: the format is not
    faster-whisper's. ``snapshot_download`` with one pattern, because that is
    the call whose progress bars the worker already knows how to read.
    """
    if name.endswith(".bin") and os.path.isfile(name):
        return name
    from huggingface_hub import snapshot_download

    filename = f"ggml-{_ALIASES.get(name, name)}.bin"
    folder = snapshot_download(_REPO, allow_patterns=[filename], tqdm_class=bar_class)
    path = os.path.join(folder, filename)
    if not os.path.isfile(path):
        # What the hub returns offline when only other models are cached.
        raise FileNotFoundError(f"{filename} is not downloaded and could not be fetched")
    return path


def has_speech(audio: Any) -> bool:
    """Whether a clip holds any speech at all.

    A question, never an edit: the clip goes to Whisper whole or not at all, so
    this cannot clip a word's start or cut a pause. It is needed because
    whisper.cpp answers noise with words — 4 s of silence came back as "you".
    """
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    return bool(get_speech_timestamps(audio, VadOptions(threshold=_SPEECH_THRESHOLD)))


class WhisperCppModel:
    """A running ``whisper-server``, called like a ``WhisperModel``."""

    def __init__(self, path: str, *, threads: int = 0) -> None:
        self.is_multilingual = not os.path.basename(path).endswith(".en.bin")
        self._path = path
        self._threads = threads
        self._start()

    def _start(self) -> None:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self._port = probe.getsockname()[1]
        self._root = f"/{secrets.token_urlsafe(16)}"
        command = [
            shutil.which(_SERVER) or _SERVER, "-m", self._path,
            "--host", "127.0.0.1", "--port", str(self._port),
            "--request-path", self._root,
            # faster-whisper's defaults: five candidates, and no "(coughs)".
            "--best-of", "5", "--suppress-nst",
        ]
        if self._threads > 0:
            command += ["--threads", str(self._threads)]
        self._proc = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,  # it prints every transcript
            preexec_fn=_die_with_parent(),
        )
        # It loads the model before it listens, so a connection means ready.
        deadline = time.monotonic() + _START_TIMEOUT_S
        while True:
            try:
                socket.create_connection(("127.0.0.1", self._port), 1).close()
                return
            except OSError:
                pass
            if self._proc.poll() is not None:
                raise RuntimeError(f"whisper-server exited with {self._proc.returncode}")
            if time.monotonic() > deadline:
                self.close()
                raise RuntimeError("whisper-server did not start in time")
            time.sleep(0.05)

    def close(self) -> None:
        if self._proc.poll() is None:
            self._proc.kill()
        self._proc.wait()

    def transcribe(
        self, audio: Any, *, language: str | None = None, beam_size: int = 5,
        vad_filter: bool = True, condition_on_previous_text: bool = False,
    ) -> tuple[list[Any], Any]:
        """``(segments, info)`` for 16 kHz mono float samples.

        ``vad_filter`` is :func:`has_speech`, which drops a clip or leaves it
        alone; faster-whisper's also cuts the silences out. ``info.language``
        is the language asked for: the server's short answer does not name the
        one it detected.
        """
        if condition_on_previous_text:
            raise ValueError("whisper-server starts every request afresh")
        if vad_filter and not has_speech(audio):
            return [], SimpleNamespace(language=language, no_speech=True)
        fields = {
            "language": language or ("auto" if self.is_multilingual else "en"),
            "beam_size": str(beam_size),
            "response_format": "json",
        }
        wav = _wav(audio)
        try:
            text = self._post(fields, wav)
        except (OSError, http.client.HTTPException):
            # Only a dead server is worth a second try, and only one.
            try:
                self._proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                raise
            self._start()
            text = self._post(fields, wav)
        # One line per segment; a segment brings its own leading space.
        text = text.replace("\n", "")
        return [SimpleNamespace(text=text)], SimpleNamespace(language=language)

    def _post(self, fields: dict[str, str], wav: bytes) -> str:
        body, content_type = _multipart(fields, wav)
        # No timeout: the server process gives a transcription 60 s and then
        # kills this one, and whisper-server with it.
        connection = http.client.HTTPConnection("127.0.0.1", self._port)
        try:
            connection.request(
                "POST", f"{self._root}/inference", body, {"Content-Type": content_type},
            )
            response = connection.getresponse()
            raw = response.read().decode(errors="replace")
        finally:
            connection.close()
        try:
            reply = json.loads(raw)
        except ValueError:
            reply = {}
        if response.status != 200 or not isinstance(reply.get("text"), str):
            detail = reply.get("error") or raw[:200]
            raise RuntimeError(f"whisper-server answered {response.status}: {detail}")
        return reply["text"]


def _die_with_parent() -> Any:
    """A ``preexec_fn`` that has the kernel kill the child when we die.

    The worker is killed outright, by the shutdown handler and by a request
    that hangs, and gets no chance to stop the server itself.
    """
    prctl = ctypes.CDLL(None, use_errno=True).prctl
    parent = os.getpid()

    def in_child() -> None:
        prctl(1, signal.SIGKILL)  # PR_SET_PDEATHSIG
        if os.getppid() != parent:  # we died before the line above
            os._exit(1)

    return in_child


def _wav(audio: Any) -> bytes:
    """Float samples in [-1, 1) as a 16 kHz mono 16-bit WAV file."""
    import numpy as np

    pcm = np.clip(np.round(audio * 32768.0), -32768, 32767).astype("<i2")
    out = io.BytesIO()
    with wave.open(out, "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(16000)
        file.writeframes(pcm.tobytes())
    return out.getvalue()


def _multipart(fields: dict[str, str], wav: bytes) -> tuple[bytes, str]:
    boundary = secrets.token_hex(16)
    parts = [
        f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'
        for name, value in fields.items()
    ]
    parts.append(
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
        f'filename="audio.wav"\r\nContent-Type: audio/wav\r\n\r\n'
    )
    body = "".join(parts).encode() + wav + f"\r\n--{boundary}--\r\n".encode()
    return body, f"multipart/form-data; boundary={boundary}"
