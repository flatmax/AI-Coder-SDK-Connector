"""Tests for aic_dc.transcriber and aic_dc.whisper_worker — Whisper dictation.

Three layers:

- The service against a fake worker: loading, ``loading`` answers, errors.
- ``run_transcription`` against a fake model: the options that matter
  (language, no carried-over text, VAD trimming) are asserted, not assumed.
- The real worker process and pipe, against a stub ``faster_whisper``
  package put first on its ``PYTHONPATH`` — the protocol, the thread caps
  being lifted, and stdout staying clean, without a 1.6 GB model.
"""

from __future__ import annotations

import asyncio
import base64
import os
import struct
import textwrap
from types import SimpleNamespace

import pytest

from aic_dc import transcriber as tr
from aic_dc.transcriber import Transcriber, WorkerError, run_transcription


def _pcm(samples: list[int]) -> str:
    return base64.b64encode(struct.pack(f"<{len(samples)}h", *samples)).decode()


# ---------------------------------------------------------------------------
# The service, against a fake worker
# ---------------------------------------------------------------------------


class FakeWorker:
    instances: list["FakeWorker"] = []

    def __init__(self, settings, *, fail_start=None, gate=None, reply=None):
        self.settings = settings
        self.fail_start = fail_start
        self.gate = gate
        self.reply = reply or {"text": "hello world", "language": "en"}
        self.requests: list[dict] = []
        self.alive = False
        self.killed = False
        FakeWorker.instances.append(self)

    async def start(self):
        if self.gate is not None:
            await self.gate.wait()
        if self.fail_start:
            raise WorkerError(self.fail_start)
        self.alive = True

    async def request(self, payload):
        self.requests.append(payload)
        if isinstance(self.reply, Exception):
            raise self.reply
        return {"id": 1, **self.reply}

    def kill(self):
        self.killed = True
        self.alive = False


def _service(**worker_kwargs):
    FakeWorker.instances = []
    config = SimpleNamespace(speech_config={
        "model": "large-v3-turbo", "device": "cpu", "compute_type": "int8",
        "cpu_threads": 0, "beam_size": 5,
    })
    return Transcriber(
        config, worker_factory=lambda s: FakeWorker(s, **worker_kwargs),
    )


def test_unavailable_without_faster_whisper(monkeypatch):
    monkeypatch.setattr(tr, "_probe_faster_whisper", lambda: False)
    service = Transcriber(SimpleNamespace(speech_config={"model": "m"}))
    state = service.is_available()
    assert state["available"] is False
    assert "aic-dc[whisper]" in state["reason"]


async def test_transcribe_when_unavailable_is_an_error(monkeypatch):
    monkeypatch.setattr(tr, "_probe_faster_whisper", lambda: False)
    service = Transcriber(SimpleNamespace(speech_config={"model": "m"}))
    out = await service.transcribe(_pcm([0, 1, 2]))
    assert out["error"] == "unavailable"


def test_is_available_never_starts_a_worker():
    service = _service()
    assert service.is_available() == {
        "available": True, "model": "large-v3-turbo",
        "loaded": False, "loading": False,
    }
    assert FakeWorker.instances == []


async def test_prepare_starts_one_worker():
    service = _service()
    first = await service.prepare()
    assert first["loading"] is True
    await service._load_task
    again = await service.prepare()
    assert again["loaded"] is True and again["loading"] is False
    assert len(FakeWorker.instances) == 1
    assert FakeWorker.instances[0].settings["model"] == "large-v3-turbo"


async def test_failed_start_is_reported_then_retried():
    service = _service(fail_start="no such model")
    out = await service.transcribe(_pcm([100] * 10))
    assert "no such model" in out["error"]
    assert "no such model" in service.is_available()["error"]
    assert FakeWorker.instances[0].killed
    await service.transcribe(_pcm([100] * 10))
    assert len(FakeWorker.instances) == 2


async def test_slow_load_answers_loading_then_transcribes(monkeypatch):
    monkeypatch.setattr(tr, "_LOAD_WAIT_S", 0.01)
    gate = asyncio.Event()
    service = _service(gate=gate)
    out = await service.transcribe(_pcm([1] * 10))
    assert out["loading"] is True
    assert out["loaded"] is False
    gate.set()
    await service._load_task
    out = await service.transcribe(_pcm([1] * 10))
    assert out["text"] == "hello world"
    assert len(FakeWorker.instances) == 1


async def test_transcribe_forwards_audio_and_language():
    service = _service()
    audio = _pcm([0, 16384])
    out = await service.transcribe(audio, "en-AU")
    assert out["text"] == "hello world"
    assert "id" not in out
    assert "seconds" in out
    assert FakeWorker.instances[0].requests == [
        {"op": "transcribe", "audio": audio, "language": "en-AU"},
    ]


async def test_a_dead_worker_is_restarted_on_the_next_call():
    service = _service()
    await service.transcribe(_pcm([1, 2]))
    FakeWorker.instances[0].alive = False
    assert service.is_available()["loaded"] is False
    await service.transcribe(_pcm([1, 2]))
    assert len(FakeWorker.instances) == 2


async def test_worker_failure_is_returned_not_raised():
    service = _service(reply=WorkerError("segfault"))
    out = await service.transcribe(_pcm([1, 2, 3]))
    assert "segfault" in out["error"]


async def test_overlong_audio_is_refused_before_starting_anything():
    service = _service()
    too_long = "A" * ((tr.MAX_SECONDS * tr.SAMPLE_RATE * 2 + 100) * 4 // 3)
    out = await service.transcribe(too_long)
    assert "longer than" in out["error"]
    assert FakeWorker.instances == []


async def test_no_audio_is_an_error():
    service = _service()
    assert (await service.transcribe(""))["error"] == "no audio"
    assert (await service.transcribe(None))["error"] == "no audio"


def test_resolve_threads(monkeypatch):
    monkeypatch.setattr(os, "cpu_count", lambda: 16)
    assert tr.resolve_threads(0) == 8
    assert tr.resolve_threads(3) == 3
    monkeypatch.setattr(os, "cpu_count", lambda: None)
    assert tr.resolve_threads(0) == 2


def test_speech_config_defaults_and_bad_values():
    from aic_dc.config import ConfigManager

    cm = ConfigManager.__new__(ConfigManager)
    cm._app_config = {"speech": {"whisper_beam_size": "x", "whisper_model": ""}}
    cfg = cm.speech_config
    assert cfg["model"] == "large-v3-turbo"
    assert cfg["beam_size"] == 5
    assert cfg["compute_type"] == "int8"
    cm._app_config = {"speech": {"whisper_model": "small.en", "whisper_beam_size": 0}}
    cfg = cm.speech_config
    assert cfg["model"] == "small.en"
    assert cfg["beam_size"] == 1
    cm._app_config = {"speech": "nonsense"}
    assert cm.speech_config["model"] == "large-v3-turbo"


# ---------------------------------------------------------------------------
# run_transcription, against a fake model
# ---------------------------------------------------------------------------


class FakeModel:
    def __init__(self, text=" hello world", multilingual=True):
        self.text = text
        self.is_multilingual = multilingual
        self.calls: list[dict] = []

    def transcribe(self, audio, **kwargs):
        self.calls.append({"audio": audio, **kwargs})
        segments = iter([SimpleNamespace(text=self.text)])
        return segments, SimpleNamespace(language=kwargs.get("language") or "en")


@pytest.mark.parametrize("tag, code", [
    ("en-AU", "en"), ("en", "en"), ("pt_BR", "pt"), ("ZH-tw", "zh"),
    ("", None), (None, None), ("xx-YY", None),
])
def test_whisper_language_drops_the_region(tag, code):
    pytest.importorskip("faster_whisper")
    assert tr.whisper_language(tag) == code


def test_run_decodes_pcm_and_passes_options():
    np = pytest.importorskip("numpy")
    model = FakeModel()
    out = run_transcription(model, _pcm([0, 16384, -32768]), "en-AU", 5)
    assert out["text"] == "hello world"
    call = model.calls[0]
    assert call["audio"].dtype == np.float32
    assert list(call["audio"]) == [0.0, 0.5, -1.0]
    assert call["condition_on_previous_text"] is False
    assert call["vad_filter"] is True
    assert call["beam_size"] == 5


def test_run_gives_an_english_only_model_no_language():
    pytest.importorskip("numpy")
    model = FakeModel(multilingual=False)
    run_transcription(model, _pcm([1, 2]), "de-DE", 5)
    assert model.calls[0]["language"] is None


def test_run_empty_audio_is_empty_text():
    pytest.importorskip("numpy")
    model = FakeModel()
    out = run_transcription(model, base64.b64encode(b"\x01").decode(), None, 5)
    assert out["text"] == ""
    assert model.calls == []


def test_run_malformed_base64_is_an_error():
    pytest.importorskip("numpy")
    out = run_transcription(FakeModel(), "not base64!!", None, 5)
    assert "could not be decoded" in out["error"]


def test_run_model_failure_is_returned_not_raised():
    pytest.importorskip("numpy")

    class Broken(FakeModel):
        def transcribe(self, audio, **kwargs):
            raise RuntimeError("boom")

    out = run_transcription(Broken(), _pcm([1, 2, 3]), None, 5)
    assert "boom" in out["error"]


# ---------------------------------------------------------------------------
# The real worker process, against a stub faster_whisper
# ---------------------------------------------------------------------------

_STUB = textwrap.dedent('''
    import os, sys
    print("noise on stdout from python")
    os.write(1, b"noise on fd 1 from native code\\n")

    class _Seg:
        def __init__(self, text):
            self.text = text

    class _Info:
        language = "en"

    class WhisperModel:
        is_multilingual = True

        def __init__(self, name, **kwargs):
            if name == "missing":
                raise RuntimeError("model not found")
            self.kwargs = kwargs

        def transcribe(self, audio, **kwargs):
            if len(audio) == 3:
                os._exit(9)
            omp = os.environ.get("OMP_NUM_THREADS")
            blas = os.environ.get("OPENBLAS_NUM_THREADS")
            return iter([_Seg(f" n={len(audio)} omp={omp} blas={blas}")]), _Info()
''')


@pytest.fixture
def stub_whisper(tmp_path, monkeypatch):
    pytest.importorskip("numpy")
    pkg = tmp_path / "faster_whisper"
    pkg.mkdir()
    (pkg / "__init__.py").write_text(_STUB)
    (pkg / "tokenizer.py").write_text("_LANGUAGE_CODES = ('en', 'de')\n")
    src = os.path.dirname(os.path.dirname(tr.__file__))
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join([str(tmp_path), src]))
    # What main.py does to the server, which the worker must undo.
    monkeypatch.setenv("OPENBLAS_NUM_THREADS", "1")
    monkeypatch.setenv("OMP_NUM_THREADS", "1")
    yield
    tr.kill_workers()


async def test_worker_process_round_trip(stub_whisper):
    worker = tr._Worker({**tr.DEFAULT_SETTINGS, "cpu_threads": 6})
    await worker.start()
    try:
        reply = await worker.request(
            {"op": "transcribe", "audio": _pcm([1, 2, 3, 4]), "language": "en-AU"},
        )
        assert reply["text"] == "n=4 omp=6 blas=None"
        assert reply["language"] == "en"
        two = await asyncio.gather(*(
            worker.request({"op": "transcribe", "audio": _pcm([0] * n)})
            for n in (5, 6)
        ))
        assert [r["text"].split()[0] for r in two] == ["n=5", "n=6"]
    finally:
        worker.kill()


async def test_worker_load_failure_raises(stub_whisper):
    worker = tr._Worker({**tr.DEFAULT_SETTINGS, "model": "missing"})
    with pytest.raises(WorkerError, match="model not found"):
        await worker.start()


async def test_worker_death_fails_the_request(stub_whisper):
    worker = tr._Worker(dict(tr.DEFAULT_SETTINGS))
    await worker.start()
    with pytest.raises(WorkerError):
        await worker.request({"op": "transcribe", "audio": _pcm([1, 2, 3])})
    assert not worker.alive


async def test_service_end_to_end_with_the_worker(stub_whisper):
    service = Transcriber(SimpleNamespace(speech_config=dict(tr.DEFAULT_SETTINGS)))
    assert service.is_available()["available"] is True
    try:
        out = await service.transcribe(_pcm([7] * 8), "en-AU")
        assert out["text"].startswith("n=8")
        assert service.is_available()["loaded"] is True
    finally:
        service._worker.kill()


async def test_a_closing_loop_does_not_wait_on_a_live_worker(stub_whisper):
    """Cancelling the reader kills the worker instead of hanging on it."""
    worker = tr._Worker(dict(tr.DEFAULT_SETTINGS))
    await worker.start()
    for task in asyncio.all_tasks():
        if task is not asyncio.current_task():
            task.cancel()
    await asyncio.sleep(0.5)
    assert not worker.alive
