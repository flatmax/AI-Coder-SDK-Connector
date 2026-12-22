"""The Whisper worker process: ``python -m aic_dc.whisper_worker '<settings>'``.

Started by :class:`aic_dc.transcriber.Transcriber`, which explains why it is a
separate process (the server's single-thread OpenMP cap). One JSON object per
line in each direction:

- out, once: ``{"event": "ready", "model", "load_seconds"}`` after the model
  loads, or ``{"event": "error", "error"}`` if it cannot, then exit
- in: ``{"id", "op": "transcribe", "audio": <b64 int16 PCM>, "language"}``
- out: ``{"id", "text", "language", "seconds"}`` or ``{"id", "error"}``

Requests are answered one at a time, in order. The worker exits when stdin
closes — which is also what happens when the server dies, however it dies.

stdout carries only the protocol: file descriptor 1 is pointed at stderr
before anything is imported, so a library that prints — from Python or from
native code — cannot corrupt a reply.
"""

from __future__ import annotations

import json
import os
import sys
import time


def main(argv: list[str]) -> int:
    # The protocol keeps the real stdout; fd 1 itself becomes stderr, so
    # native code writing to it (not only Python's print) lands in the log.
    sys.stdout.flush()
    protocol = os.fdopen(os.dup(1), "w", buffering=1)
    os.dup2(2, 1)
    sys.stdout = sys.stderr

    def send(message: dict) -> None:
        protocol.write(json.dumps(message) + "\n")
        protocol.flush()

    try:
        settings = json.loads(argv[1]) if len(argv) > 1 else {}
    except ValueError as exc:
        send({"event": "error", "error": f"bad settings: {exc}"})
        return 2

    started = time.monotonic()
    try:
        from faster_whisper import WhisperModel

        model = WhisperModel(
            settings.get("model") or "large-v3-turbo",
            device=settings.get("device") or "auto",
            compute_type=settings.get("compute_type") or "int8",
            cpu_threads=int(settings.get("cpu_threads") or 0),
        )
    except Exception as exc:  # noqa: BLE001 - reported to the parent
        send({"event": "error", "error": f"{type(exc).__name__}: {exc}"})
        return 1
    send({
        "event": "ready",
        "model": settings.get("model"),
        "load_seconds": round(time.monotonic() - started, 2),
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
