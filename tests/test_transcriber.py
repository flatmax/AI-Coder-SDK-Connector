"""Tests for aic_dc.transcriber and aic_dc.whisper_worker — Whisper dictation.

Three layers:

- The service against a fake worker: loading, ``loading`` answers, errors.
- ``run_transcription`` against a fake model: the options that matter
  (language, no carried-over text, VAD trimming) are asserted, not assumed.
- The real worker process and pipe, against a stub ``faster_whisper``
  package put first on its ``PYTHONPATH`` — the protocol, the thread caps
  being lifted, and stdout staying clean, without a 1.6 GB model.
- The same process against a stub ``whisper-server`` program — which engine
  is chosen, and that the server never outlives the worker.
"""

from __future__ import annotations

import asyncio
import base64
import os
import signal
import struct
import sys
import textwrap
from types import SimpleNamespace

import pytest

from aic_dc import transcriber as tr
from aic_dc import whisper_cpp as wc
from aic_dc import whisper_worker as ww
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


async def test_a_load_says_what_it_is_doing():
    gate = asyncio.Event()
    service = _service(gate=gate)
    state = await service.prepare()
    assert state["phase"] == "starting"
    assert state["elapsed"] >= 0
    assert "downloaded" not in state
    await asyncio.sleep(0)  # _load runs and creates the worker
    FakeWorker.instances[0].progress = {
        "phase": "downloading", "done": 400, "total": 1000,
    }
    state = service.is_available()
    assert (state["phase"], state["downloaded"], state["download_total"]) == (
        "downloading", 400, 1000,
    )
    FakeWorker.instances[0].progress = {"phase": "loading"}
    assert service.is_available()["phase"] == "loading"
    assert "downloaded" not in service.is_available()
    gate.set()
    await service._load_task
    done = service.is_available()
    assert done["loaded"] is True
    assert not {"phase", "elapsed", "downloaded"} & done.keys()


async def test_a_retried_load_does_not_report_the_failed_worker():
    service = _service(fail_start="no such model")
    await service.prepare()
    with pytest.raises(WorkerError):
        await service._load_task
    FakeWorker.instances[0].progress = {"phase": "loading"}
    state = await service.prepare()
    assert state["phase"] == "starting"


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


@pytest.fixture
def hears_speech(monkeypatch):
    """The gate held open, for clips a few samples long."""
    monkeypatch.setattr(tr, "has_speech", lambda audio: True)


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


def test_run_decodes_pcm_and_passes_options(hears_speech):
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


def test_run_gives_an_english_only_model_no_language(hears_speech):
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


def test_run_never_gives_the_model_a_clip_without_speech(monkeypatch):
    pytest.importorskip("numpy")
    monkeypatch.setattr(tr, "has_speech", lambda audio: False)
    model = FakeModel(text=" Thank you.")
    out = run_transcription(model, _pcm([1, 2]), "en-AU", 5)
    assert out["text"] == "" and out["no_speech"] is True
    assert model.calls == []


@pytest.mark.parametrize("answer, typed", [
    (" .", ""), (" ...", ""), (" ♪", ""), (" 7.", "7."), (" 是。", "是。"),
])
def test_run_drops_an_answer_with_no_words_in_it(hears_speech, answer, typed):
    pytest.importorskip("numpy")
    out = run_transcription(FakeModel(text=answer), _pcm([1, 2]), None, 5)
    assert out["text"] == typed
    assert out.get("no_speech", False) is (typed == "")


def test_run_model_failure_is_returned_not_raised(hears_speech):
    pytest.importorskip("numpy")

    class Broken(FakeModel):
        def transcribe(self, audio, **kwargs):
            raise RuntimeError("boom")

    out = run_transcription(Broken(), _pcm([1, 2, 3]), None, 5)
    assert "boom" in out["error"]


# ---------------------------------------------------------------------------
# Download progress, inside the worker
# ---------------------------------------------------------------------------


def _bar(desc, n, total, unit="B"):
    return SimpleNamespace(desc=desc, n=n, total=total, unit=unit)


def test_download_progress_follows_the_network_against_the_disk_total(monkeypatch):
    """The shape measured with hf_xet: the disk bar moves only per file."""
    clock = [100.0]
    monkeypatch.setattr(ww.time, "monotonic", lambda: clock[0])
    sent: list[tuple[int, int]] = []
    progress = ww._DownloadProgress(lambda m: sent.append((m["done"], m["total"])))
    disk = _bar("Reconstructing (incomplete total...)", 0, 5_000)
    net = _bar("Downloading bytes", 0, 5_000)

    progress(_bar("Fetching 4 files", 1, 4, unit="it"))
    disk.n = 5_000  # the small files, before the large one adds its size
    progress(disk)
    assert sent == []  # 100% before 1% would be worse than nothing

    disk.total = net.total = 80_000  # raised without an update
    net.n = 9_000
    progress(net)
    net.n = 12_000
    clock[0] += 0.1
    progress(net)  # throttled
    clock[0] += 0.5
    progress(net)
    assert sent == [(9_000, 80_000), (12_000, 80_000)]

    net.n, disk.n = 80_000, 80_000
    disk.desc = net.desc = "Download complete"  # renamed: still told apart
    clock[0] += 1
    progress(disk)
    progress(net)
    assert sent == [(9_000, 80_000), (12_000, 80_000)]  # loading follows


def test_reporting_bar_counts_even_when_told_to_draw_nothing():
    pytest.importorskip("tqdm")
    seen: list[int] = []
    bar_class = ww._reporting_bar(lambda bar: seen.append(bar.n))
    bar = bar_class(total=10, unit="B", desc="x", name="hub", disable=True)
    bar.update(3)
    bar.update(4)
    bar.close()
    assert seen == [3, 7]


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

#: faster_whisper.utils as the worker uses it: a download that drives the
#: ``disabled_tqdm`` global, which the worker must have replaced.
_STUB_UTILS = textwrap.dedent('''
    class disabled_tqdm:
        def __init__(self, *args, **kwargs):
            raise AssertionError("the worker did not replace disabled_tqdm")

    def download_model(name):
        bar = disabled_tqdm(desc="Downloading bytes", unit="B", total=1000)
        bar.update(400)
        bar.close()
        return name
''')


#: faster_whisper.vad: a second of speech if any sample is not zero.
_STUB_VAD = textwrap.dedent('''
    class VadOptions:
        def __init__(self, **kwargs):
            pass

    def get_speech_timestamps(audio, options):
        return [{"start": 0, "end": 16000}] if audio.any() else []
''')


@pytest.fixture
def stub_whisper(tmp_path, monkeypatch):
    pytest.importorskip("numpy")
    pkg = tmp_path / "faster_whisper"
    pkg.mkdir()
    (pkg / "__init__.py").write_text(_STUB)
    (pkg / "tokenizer.py").write_text("_LANGUAGE_CODES = ('en', 'de')\n")
    (pkg / "utils.py").write_text(_STUB_UTILS)
    (pkg / "vad.py").write_text(_STUB_VAD)
    (tmp_path / "ctranslate2.py").write_text(
        "import os\n"
        "def get_cuda_device_count():\n"
        "    return int(os.environ.get('STUB_CUDA', 0))\n"
    )
    # No whisper-server but the one a test puts here: a developer's own would
    # otherwise be found, and used.
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    monkeypatch.setenv("PATH", str(bin_dir))
    src = os.path.dirname(os.path.dirname(tr.__file__))
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join([str(tmp_path), src]))
    # What main.py does to the server, which the worker must undo.
    monkeypatch.setenv("OPENBLAS_NUM_THREADS", "1")
    monkeypatch.setenv("OMP_NUM_THREADS", "1")
    yield tmp_path
    tr.kill_workers()


async def test_worker_process_round_trip(stub_whisper):
    worker = tr._Worker({**tr.DEFAULT_SETTINGS, "cpu_threads": 6})
    await worker.start()
    assert worker.progress == {"phase": "loading"}
    try:
        reply = await worker.request(
            {"op": "transcribe", "audio": _pcm([1, 2, 3, 4]), "language": "en-AU"},
        )
        assert reply["text"] == "n=4 omp=6 blas=None"
        assert reply["language"] == "en"
        two = await asyncio.gather(*(
            worker.request({"op": "transcribe", "audio": _pcm([1] * n)})
            for n in (5, 6)
        ))
        assert [r["text"].split()[0] for r in two] == ["n=5", "n=6"]
    finally:
        worker.kill()


def test_worker_reports_the_download_then_the_load(stub_whisper):
    import json
    import subprocess
    import sys

    out = subprocess.run(
        [sys.executable, "-m", "aic_dc.whisper_worker",
         json.dumps(tr.DEFAULT_SETTINGS)],
        stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60,
    )
    events = [json.loads(line) for line in out.stdout.splitlines()]
    assert events[:2] == [
        {"event": "progress", "phase": "downloading", "done": 400, "total": 1000},
        {"event": "progress", "phase": "loading"},
    ], out.stderr
    assert events[2]["event"] == "ready"
    assert len(events) == 3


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


# ---------------------------------------------------------------------------
# whisper.cpp: the real worker process, against a stub whisper-server
# ---------------------------------------------------------------------------

_STUB_SERVER = textwrap.dedent('''\
    #!{python}
    import json, os, sys, wave
    from email.parser import BytesParser
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from io import BytesIO

    here = os.path.dirname(os.path.abspath(__file__))
    if "--help" in sys.argv:
        print(open(os.path.join(here, "gpus")).read())
        sys.exit(0)
    with open(os.path.join(here, "pids"), "a") as f:
        f.write(f"{{os.getpid()}}\\n")
    args = dict(zip(sys.argv[1:], sys.argv[2:]))
    if "broken" in args["-m"]:
        sys.exit(3)
    print("a transcript on stdout")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            assert self.path == args["--request-path"] + "/inference"
            body = self.rfile.read(int(self.headers["Content-Length"]))
            head = f"Content-Type: {{self.headers['Content-Type']}}\\r\\n\\r\\n"
            parts = BytesParser().parsebytes(head.encode() + body).get_payload()
            form = {{p.get_param("name", header="content-disposition"):
                    p.get_payload(decode=True) for p in parts}}
            with wave.open(BytesIO(form.pop("file"))) as w:
                assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (16000, 1, 2)
                frames = w.getnframes()
            if frames == 3:
                os._exit(9)
            fields = " ".join(f"{{k}}={{v.decode()}}" for k, v in sorted(form.items()))
            reply, status = {{"text": f" n={{frames}}\\n {{fields}}\\n"}}, 200
            if frames == 4:
                reply, status = {{"error": "failed to process audio"}}, 500
            data = json.dumps(reply).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    HTTPServer((args["--host"], int(args["--port"])), Handler).serve_forever()
''')

_RADEON = (
    "ggml_vulkan: Found 1 Vulkan devices:\n"
    "ggml_vulkan: 0 = AMD Radeon 860M Graphics (RADV KRACKAN1) (radv) | uma: 1 | fp16: 1\n"
)


@pytest.fixture
def stub_server(stub_whisper):
    """A whisper-server on PATH that found a Radeon, and a model file."""
    if sys.platform != "linux":
        pytest.skip("whisper.cpp is used on Linux only")
    bin_dir = stub_whisper / "bin"
    server = bin_dir / "whisper-server"
    server.write_text(_STUB_SERVER.format(python=sys.executable))
    server.chmod(0o755)
    (bin_dir / "gpus").write_text(_RADEON)
    model = stub_whisper / "ggml-test.bin"
    model.write_bytes(b"")
    return SimpleNamespace(bin=bin_dir, model=str(model), settings={
        **tr.DEFAULT_SETTINGS, "model": str(model),
    })


def _pids(stub) -> list[int]:
    path = stub.bin / "pids"
    return [int(n) for n in path.read_text().split()] if path.exists() else []


async def _gone(pid: int) -> bool:
    for _ in range(100):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        await asyncio.sleep(0.02)
    return False


async def test_whisper_cpp_is_used_on_a_vulkan_gpu(stub_server):
    worker = tr._Worker(stub_server.settings)
    await worker.start()
    try:
        assert worker.running_on == "AMD Radeon 860M Graphics (whisper.cpp)"
        reply = await worker.request(
            {"op": "transcribe", "audio": _pcm([1] * 8), "language": "en-AU"},
        )
        # Segments joined, the clip's length untouched.
        assert reply["text"] == "n=8 beam_size=5 language=en response_format=json"
        reply = await worker.request({"op": "transcribe", "audio": _pcm([1] * 8)})
        assert "language=auto" in reply["text"]
    finally:
        worker.kill()


async def test_a_clip_with_speech_in_it_is_sent_whole(stub_server):
    worker = tr._Worker(stub_server.settings)
    await worker.start()
    try:
        quiet_ends = [0] * 5000 + [9] * 10 + [0] * 5000
        reply = await worker.request({"op": "transcribe", "audio": _pcm(quiet_ends)})
        assert reply["text"].startswith("n=10010 ")
        assert "no_speech" not in reply
    finally:
        worker.kill()


async def test_a_clip_without_speech_is_never_sent(stub_server, caplog):
    caplog.set_level("INFO", logger=tr.__name__)
    service = Transcriber(SimpleNamespace(speech_config=stub_server.settings))
    try:
        # Four samples would be answered with an error if they were sent.
        out = await service.transcribe(_pcm([0] * 4))
        assert out["text"] == "" and "no_speech" not in out
        assert "no speech heard" in caplog.text
        assert service.is_available()["running_on"].startswith("AMD Radeon")
    finally:
        service._worker.kill()


async def test_a_whisper_server_error_is_reported_and_survived(stub_server):
    worker = tr._Worker(stub_server.settings)
    await worker.start()
    try:
        reply = await worker.request({"op": "transcribe", "audio": _pcm([1] * 4)})
        assert "failed to process audio" in reply["error"]
        reply = await worker.request({"op": "transcribe", "audio": _pcm([1] * 5)})
        assert reply["text"].startswith("n=5")
        assert len(_pids(stub_server)) == 1
    finally:
        worker.kill()


async def test_a_dead_whisper_server_is_restarted(stub_server):
    worker = tr._Worker(stub_server.settings)
    await worker.start()
    try:
        os.kill(_pids(stub_server)[0], signal.SIGKILL)
        reply = await worker.request({"op": "transcribe", "audio": _pcm([1] * 5)})
        assert reply["text"].startswith("n=5")
        # A clip that kills it every time is an error, not a loop.
        reply = await worker.request({"op": "transcribe", "audio": _pcm([1] * 3)})
        assert "error" in reply
        assert len(_pids(stub_server)) == 3
    finally:
        worker.kill()


async def test_killing_the_worker_takes_whisper_server_with_it(stub_server):
    worker = tr._Worker(stub_server.settings)
    await worker.start()
    pid = _pids(stub_server)[0]
    os.kill(pid, 0)  # running
    worker.kill()
    assert await _gone(pid)


@pytest.mark.parametrize("why, settings, gpus, cuda", [
    ("an NVIDIA GPU is present", {}, _RADEON, "1"),
    ("the CPU was asked for", {"device": "cpu"}, _RADEON, "0"),
    ("Vulkan found nothing", {}, "ggml_vulkan: No devices found.\n", "0"),
    ("whisper.cpp does not publish the model", {"model": "distil-large-v3"}, _RADEON, "0"),
])
async def test_faster_whisper_is_used_when(
    stub_server, monkeypatch, why, settings, gpus, cuda,
):
    (stub_server.bin / "gpus").write_text(gpus)
    monkeypatch.setenv("STUB_CUDA", cuda)
    worker = tr._Worker({**stub_server.settings, **settings})
    await worker.start()
    try:
        assert "(faster-whisper)" in worker.running_on, why
        assert _pids(stub_server) == []
    finally:
        worker.kill()


async def test_a_whisper_cpp_that_will_not_start_falls_back(stub_server, tmp_path):
    broken = tmp_path / "broken.bin"
    broken.write_bytes(b"")
    settings = {**stub_server.settings, "model": str(broken)}
    worker = tr._Worker(settings)
    await worker.start()
    worker.kill()
    assert "(faster-whisper)" in worker.running_on
    # Asked for by name, it is an error rather than a slow surprise.
    with pytest.raises(WorkerError, match="whisper-server exited with 3"):
        await tr._Worker({**settings, "device": "vulkan"}).start()


async def test_vulkan_asked_for_without_a_gpu_says_so(stub_server):
    (stub_server.bin / "gpus").write_text("")
    with pytest.raises(WorkerError, match="found no Vulkan GPU"):
        await tr._Worker({**stub_server.settings, "device": "vulkan"}).start()


def test_whisper_cpp_model_names(tmp_path):
    assert wc.has_model("large-v3-turbo") and wc.has_model("turbo")
    assert not wc.has_model("distil-large-v3")
    assert not wc.has_model(str(tmp_path / "absent.bin"))


def test_whisper_cpp_downloads_only_its_own_file(tmp_path, monkeypatch):
    hub = pytest.importorskip("huggingface_hub")
    calls = []

    def snapshot_download(repo, **kwargs):
        calls.append((repo, kwargs["allow_patterns"], kwargs["tqdm_class"]))
        return str(tmp_path)

    monkeypatch.setattr(hub, "snapshot_download", snapshot_download)
    with pytest.raises(FileNotFoundError, match="ggml-large-v3-turbo.bin"):
        wc.fetch_model("turbo", list)
    (tmp_path / "ggml-large-v3-turbo.bin").write_bytes(b"")
    assert wc.fetch_model("turbo", list) == str(tmp_path / "ggml-large-v3-turbo.bin")
    assert calls[0] == ("ggerganov/whisper.cpp", ["ggml-large-v3-turbo.bin"], list)


def test_the_real_voice_detector_refuses_noise():
    np = pytest.importorskip("numpy")
    pytest.importorskip("faster_whisper")
    pytest.importorskip("onnxruntime")
    t = np.arange(32000, dtype=np.float32) / 16000
    hum = 0.3 * np.sin(2 * np.pi * 50 * t)
    assert not tr.has_speech(np.zeros(32000, dtype=np.float32))
    assert not tr.has_speech(hum.astype(np.float32))


@pytest.mark.parametrize("frames, sure, speech", [
    ([], 0.9, False),
    ([10], 0.99, False),  # one frame is a knock or a creak, however voice-like
    ([10, 11, 12, 13], 0.6, True),
    ([10, 20, 30, 40], 0.6, True),  # a word's loud parts need not touch
    (range(10, 40), 0.4, False),
])
def test_speech_takes_more_than_a_moment(monkeypatch, frames, sure, speech):
    """The real faster-whisper arithmetic, over a made-up detector."""
    np = pytest.importorskip("numpy")
    vad = pytest.importorskip("faster_whisper.vad")
    probs = np.full(63, 0.05)
    probs[list(frames)] = sure
    monkeypatch.setattr(vad, "get_vad_model", lambda: lambda audio: probs)
    assert tr.has_speech(np.zeros(32000, dtype=np.float32)) is speech
