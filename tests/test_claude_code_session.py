"""Tests for aic_dc.claude_code.session — conversion phase 1.

Offline: ``ClaudeSDKClient`` is replaced with a fake, so no CLI is spawned
and no tokens are spent. What is under test is *timing* — the behaviours
the module docstring calls load-bearing:

- **One client, never silently re-created.** A lost session stays lost and
  offers resume; reconnecting behind the user's back produces a
  conversation with amnesia.
- **The pump always runs to a result.** Cancel is a flag plus
  ``interrupt()``; an engine crash still emits a synthetic
  ``streamComplete`` so the UI can clear its spinner.
- **A turn outlives its consumer.** An ``emit`` that raises must not
  truncate a turn the engine is still running.

Plus the two turn-input rules that are cheap to lose: framing carries
paths and never file content (CC-14), and images go through ``query()``'s
verbatim dict path.
"""

from __future__ import annotations

import asyncio
import base64
import inspect
import json
from dataclasses import fields
from types import SimpleNamespace

import pytest
from claude_agent_sdk import (
    AssistantMessage,
    ResultMessage,
    SystemMessage,
    TaskNotificationMessage,
    TaskStartedMessage,
    TaskUpdatedMessage,
    TextBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)

from aic_dc.claude_code import session as session_module
from aic_dc.claude_code import token_refresh
from aic_dc.claude_code.engine_config import EngineConfig
from aic_dc.claude_code.health import CliResolution, EngineStartupError
from aic_dc.claude_code.messages import Event
from aic_dc.claude_code.session import (
    CONNECT_TIMEOUT,
    INTERRUPT_DRAIN_TIMEOUT,
    EngineNotReadyError,
    EngineSession,
    SessionLostError,
    Turn,
    TurnInProgressError,
    ViewerFraming,
    build_content_blocks,
    build_framing,
    compose_prompt,
)

REQUEST_ID = "1736956800000-a1b2c3"
PNG = "data:image/png;base64," + base64.b64encode(b"\x89PNG fake").decode()


def result_message(**overrides):
    fields = {
        "subtype": "success",
        "duration_ms": 10,
        "duration_api_ms": 8,
        "is_error": False,
        "num_turns": 1,
        "session_id": "sess-1",
    }
    fields.update(overrides)
    return ResultMessage(**fields)


def text_turn(message="hello", **kwargs):
    return Turn(request_id=REQUEST_ID, message=message, **kwargs)


DEFAULT_MESSAGES = [
    SystemMessage(subtype="init", data={"session_id": "sess-1", "model": "m"}),
    AssistantMessage(content=[TextBlock(text="Hi")], model="m", message_id="msg_1"),
    result_message(),
]


class FakeClient:
    """Stands in for ``ClaudeSDKClient``: records calls, replays messages.

    ``messages`` may hold SDK message objects or callables; a callable is
    invoked when the pump reaches it, which is how a mid-stream failure or
    a mid-stream assertion is injected.

    The two receive methods share one cursor, because the real client's
    stream is a buffer *it* owns: ``receive_response()`` returning at a
    result does not discard what is behind it, and the next iterator
    resumes rather than replaying. The background drain depends on exactly
    that, so a fake that replayed from the top would pass a test the SDK
    would fail.
    """

    instances: list[FakeClient] = []

    def __init__(self, options=None):
        self.options = options
        self.messages = list(DEFAULT_MESSAGES)
        self.connect_calls = 0
        self.disconnect_calls = 0
        self.interrupt_calls = 0
        self.queries: list[object] = []
        self.connect_error: BaseException | None = None
        self.connect_delay = 0.0
        self.interrupt_error: BaseException | None = None
        self.control_calls: list[tuple[str, tuple]] = []
        self.context_usage = {"total_tokens": 1000}
        self.mcp_status = {"servers": []}
        self.server_info = {"commands": []}
        # The SDK's own initial value. Set on connect() when a resume
        # materialises a temp CLAUDE_CONFIG_DIR — see resume_cleanup.
        self._materialized = None
        FakeClient.instances.append(self)

    async def connect(self):
        self.connect_calls += 1
        if self.connect_delay:
            await asyncio.sleep(self.connect_delay)
        if self.connect_error is not None:
            raise self.connect_error

    async def disconnect(self):
        self.disconnect_calls += 1

    async def query(self, prompt, session_id="default"):
        if hasattr(prompt, "__aiter__"):
            self.queries.append([item async for item in prompt])
        else:
            self.queries.append(prompt)

    @property
    def messages(self):
        return self._messages

    @messages.setter
    def messages(self, value):
        """Assigning a script rewinds; appending to one does not.

        A test that hands the client a new list is staging the next turn,
        which on the real client is a new run's worth of messages.
        """
        self._messages = value
        self._cursor = 0

    async def receive_response(self):
        """To the first result message and no further, like the SDK's."""
        async for message in self.receive_messages():
            yield message
            if isinstance(message, ResultMessage):
                return

    async def receive_messages(self):
        """Everything, from wherever the last iterator stopped."""
        while self._cursor < len(self.messages):
            message = self.messages[self._cursor]
            self._cursor += 1
            if callable(message):
                produced = message()
                if inspect.isawaitable(produced):
                    produced = await produced
                if produced is not None:
                    yield produced
                continue
            yield message

    async def interrupt(self):
        self.interrupt_calls += 1
        if self.interrupt_error is not None:
            raise self.interrupt_error

    async def set_permission_mode(self, mode):
        self.control_calls.append(("set_permission_mode", (mode,)))

    async def set_model(self, model):
        self.control_calls.append(("set_model", (model,)))

    async def rewind_files(self, user_message_id):
        self.control_calls.append(("rewind_files", (user_message_id,)))

    async def stop_task(self, task_id):
        self.control_calls.append(("stop_task", (task_id,)))

    async def get_context_usage(self):
        return self.context_usage

    async def get_mcp_status(self):
        return self.mcp_status

    async def reconnect_mcp_server(self, name):
        self.control_calls.append(("reconnect_mcp_server", (name,)))

    async def toggle_mcp_server(self, name, enabled):
        self.control_calls.append(("toggle_mcp_server", (name, enabled)))

    async def get_server_info(self):
        return self.server_info


@pytest.fixture(autouse=True)
def fake_sdk(monkeypatch):
    """Replace CLI resolution and the SDK client for every test here."""
    FakeClient.instances.clear()
    monkeypatch.setattr(
        session_module,
        "resolve_cli",
        lambda cli_path: CliResolution(
            path=cli_path or "/fake/claude", source="bundled", version="2.1.229"
        ),
    )
    import claude_agent_sdk

    monkeypatch.setattr(claude_agent_sdk, "ClaudeSDKClient", FakeClient)
    return FakeClient


@pytest.fixture
async def engine(tmp_path):
    """A connected session on a fake client, disconnected afterwards."""
    session = EngineSession(tmp_path, EngineConfig(), clock=lambda: "2026-08-14T00:00:00Z")
    await session.connect()
    yield session
    await session.disconnect()


def client_of(engine):
    return FakeClient.instances[-1]


async def collect(engine, turn=None):
    """Run a turn, returning (events, result)."""
    events: list[Event] = []

    async def emit(event):
        events.append(event)

    result = await engine.run_turn(turn or text_turn(), emit)
    return events, result


# ---------------------------------------------------------------------------
# Turn framing
# ---------------------------------------------------------------------------


class TestFraming:
    def test_a_plain_turn_is_sent_verbatim(self):
        """No framing means the prompt is exactly what the user typed."""
        assert build_framing(text_turn()) == ""
        assert compose_prompt(text_turn("hello")) == "hello"

    def test_a_turn_has_no_file_list_to_frame(self):
        """CC-21: the picker inserts a path into the prompt rather than
        handing us a set to describe out here."""
        assert "files" not in {f.name for f in fields(Turn)}

    def test_framing_is_wrapped_so_it_is_distinguishable(self):
        """The model must be able to tell our words from the user's."""
        framing = build_framing(text_turn(viewer=ViewerFraming("a.py")))
        assert framing.startswith("<aic-dc-ui-context>")
        assert framing.endswith("</aic-dc-ui-context>")

    def test_the_viewer_contributes_a_path_and_a_range(self):
        framing = build_framing(
            text_turn(viewer=ViewerFraming("src/a.py", start_line=10, end_line=20))
        )
        assert "src/a.py (lines 10-20 selected)" in framing

    def test_a_single_line_reads_as_a_cursor(self):
        framing = build_framing(
            text_turn(viewer=ViewerFraming("src/a.py", start_line=10, end_line=10))
        )
        assert "cursor on line 10" in framing

    def test_a_viewer_without_a_range_is_just_the_path(self):
        framing = build_framing(text_turn(viewer=ViewerFraming("src/a.py")))
        assert "- src/a.py\n" in framing + "\n"
        assert "line" not in framing.split("editor pane:")[1]

    def test_review_facts_are_included_when_review_is_active(self):
        framing = build_framing(
            text_turn(
                review={
                    "active": True,
                    "branch": "feature",
                    "base_branch": "main",
                    "merge_base": "abc123",
                }
            )
        )
        assert "Code review is active" in framing
        assert "base branch: main" in framing
        assert "merge base: abc123" in framing

    def test_inactive_review_contributes_nothing(self):
        assert build_framing(text_turn(review={"active": False, "branch": "x"})) == ""

    def test_framing_never_carries_file_content(self):
        """CC-14: the agent reads files with its own tools, not through us."""
        framing = build_framing(
            text_turn(
                viewer=ViewerFraming("src/a.py", start_line=1, end_line=999),
                review={"active": True, "branch": "feature"},
            )
        )
        # Every list item is a path and a range, never a file body: the
        # only thing that could smuggle content in is a `- ` line.
        items = [line for line in framing.splitlines() if line.startswith("- ")]
        assert items == ["- src/a.py (lines 1-999 selected)", "- branch: feature"]

    def test_framing_precedes_the_users_words(self):
        prompt = compose_prompt(
            text_turn("fix this", viewer=ViewerFraming("a.py"))
        )
        assert prompt.index("<aic-dc-ui-context>") < prompt.index("fix this")
        assert prompt.endswith("fix this")


class TestViewerFraming:
    def test_from_dict_reads_the_rpc_payload(self):
        viewer = ViewerFraming.from_dict(
            {"path": "src/a.py", "start_line": 3, "end_line": 9}
        )
        assert viewer == ViewerFraming("src/a.py", 3, 9)

    def test_string_line_numbers_are_coerced(self):
        """They arrive from JavaScript, which is loose about this."""
        assert ViewerFraming.from_dict({"path": "a", "start_line": "3"}).start_line == 3

    @pytest.mark.parametrize(
        "payload", [None, {}, {"path": ""}, {"path": 42}, "src/a.py", []]
    )
    def test_a_bad_shape_yields_no_framing(self, payload):
        """A malformed viewer must not fail the turn."""
        assert ViewerFraming.from_dict(payload) is None

    def test_bad_line_numbers_drop_to_null(self):
        viewer = ViewerFraming.from_dict(
            {"path": "a", "start_line": True, "end_line": "nope"}
        )
        assert viewer.start_line is None
        assert viewer.end_line is None


# ---------------------------------------------------------------------------
# Images
# ---------------------------------------------------------------------------


class TestContentBlocks:
    def test_images_precede_the_text_block(self):
        blocks = build_content_blocks(text_turn("what is this?", images=[PNG]))
        assert [b["type"] for b in blocks] == ["image", "text"]
        assert blocks[0]["source"]["media_type"] == "image/png"
        assert blocks[0]["source"]["type"] == "base64"
        assert blocks[1]["text"] == "what is this?"

    def test_the_base64_payload_is_passed_through_unchanged(self):
        blocks = build_content_blocks(text_turn(images=[PNG]))
        assert blocks[0]["source"]["data"] == PNG.split(",", 1)[1]

    def test_text_only_turns_still_get_a_text_block(self):
        assert build_content_blocks(text_turn("hi")) == [{"type": "text", "text": "hi"}]

    @pytest.mark.parametrize(
        "bad",
        [
            "https://example.com/a.png",
            "data:image/png;base64",
            "data:text/plain;base64,aGk=",
            "data:image/png;base64,",
            42,
        ],
    )
    def test_an_unusable_image_is_dropped_not_fatal(self, bad):
        """A bad paste must lose the image, not the turn."""
        blocks = build_content_blocks(text_turn("hi", images=[bad]))
        assert [b["type"] for b in blocks] == ["text"]

    def test_framing_still_applies_to_an_image_turn(self):
        blocks = build_content_blocks(
            text_turn("hi", images=[PNG], viewer=ViewerFraming("a.py"))
        )
        assert "<aic-dc-ui-context>" in blocks[-1]["text"]

    async def test_an_image_turn_uses_the_verbatim_dict_path(self, engine):
        """query() JSON-encodes each dict as given, so blocks survive."""
        await collect(engine, text_turn("look", images=[PNG]))
        sent = client_of(engine).queries[0]
        assert isinstance(sent, list) and len(sent) == 1
        message = sent[0]
        assert message["type"] == "user"
        assert message["message"]["role"] == "user"
        assert [b["type"] for b in message["message"]["content"]] == ["image", "text"]
        assert message["parent_tool_use_id"] is None

    async def test_a_text_turn_uses_the_string_path(self, engine):
        await collect(engine, text_turn("look"))
        assert client_of(engine).queries == ["look"]

    async def test_a_verbatim_turn_is_marked_client_composed(self, engine):
        """The string path cannot carry the mark, so a verbatim turn takes
        the dict path even with no images."""
        await collect(engine, text_turn("see @/etc/passwd", verbatim=True))
        [message] = client_of(engine).queries[0]
        assert message["client_composed"] is True
        assert message["message"]["content"] == [
            {"type": "text", "text": "see @/etc/passwd"}
        ]

    async def test_an_image_turn_is_not_marked_client_composed(self, engine):
        """The user's own turn keeps `@path` and slash commands."""
        await collect(engine, text_turn("look", images=[PNG]))
        assert "client_composed" not in client_of(engine).queries[0][0]


# ---------------------------------------------------------------------------
# Connect
# ---------------------------------------------------------------------------


class TestConnect:
    async def test_connect_records_health_and_reports_ready(self, tmp_path):
        session = EngineSession(tmp_path, EngineConfig())
        assert session.ready is False
        await session.connect()
        assert session.connected is True
        assert session.ready is True
        assert session.health.cli_version == "2.1.229"
        assert session.health.cli_source == "bundled"
        assert session.health.last_error is None

    async def test_connect_refreshes_the_access_token_first(self, tmp_path, monkeypatch):
        """Before the SDK materialises a temp config dir and snapshots the
        token into it — the copy has `refreshToken` stripped, so a token
        captured here short is one the CLI child can never renew."""
        calls = []

        async def fake_ensure_fresh(**kwargs):
            calls.append(kwargs)
            return token_refresh.RefreshOutcome(ok=True, attempted=False)

        monkeypatch.setattr(token_refresh, "ensure_fresh", fake_ensure_fresh)
        session = EngineSession(tmp_path, EngineConfig())
        await session.connect()
        await session.disconnect()

        assert len(calls) == 1
        # The binary connect just version-checked, not whatever discovery
        # would find a moment later.
        assert calls[0]["cli_path"] == "/fake/claude"
        assert calls[0]["cwd"] == tmp_path

    async def test_a_failed_refresh_still_connects(self, tmp_path, monkeypatch):
        """A pre-flight check that could refuse a session which would have
        worked is worse than the expiry it guards against."""

        async def failing(**kwargs):
            return token_refresh.RefreshOutcome(
                ok=False, attempted=True, detail="could not refresh"
            )

        monkeypatch.setattr(token_refresh, "ensure_fresh", failing)
        session = EngineSession(tmp_path, EngineConfig())
        await session.connect()

        assert session.connected is True
        assert "could not refresh" in session.health.degradations
        await session.disconnect()

    async def test_a_working_refresh_withdraws_an_earlier_failure(
        self, tmp_path, monkeypatch
    ):
        """This runs on every watchdog tick as well as at connect, so the
        banner an earlier failure left has to be able to come down. A user who
        renews the credential in a terminal fixes the condition and tells
        nobody; the next refresh is the only thing in a position to notice.

        The outcome under test carries a detail of its own — the *refreshed*
        sentence — which is the case a withdrawal folded into the reporting
        branch would have missed.
        """

        async def working(**kwargs):
            return token_refresh.RefreshOutcome(
                ok=True, attempted=True, detail="Access token renewed."
            )

        monkeypatch.setattr(token_refresh, "ensure_fresh", working)
        session = EngineSession(tmp_path, EngineConfig())
        session.health.note_degradation(token_refresh.REFRESH_FAILED_DETAIL)
        session.health.note_degradation(token_refresh.LOGIN_REQUIRED_DETAIL)
        session.health.note_degradation("The aic-dc repo tools did not start.")

        await session.connect()

        assert token_refresh.REFRESH_FAILED_DETAIL not in session.health.degradations
        assert token_refresh.LOGIN_REQUIRED_DETAIL not in session.health.degradations
        # And nothing else was swept up with them.
        assert session.health.degradations == ["The aic-dc repo tools did not start."]
        await session.disconnect()

    async def test_a_raising_refresh_still_connects(self, tmp_path, monkeypatch):
        async def boom(**kwargs):
            raise RuntimeError("credential store on fire")

        monkeypatch.setattr(token_refresh, "ensure_fresh", boom)
        session = EngineSession(tmp_path, EngineConfig())
        await session.connect()

        assert session.connected is True
        await session.disconnect()

    async def test_disconnect_stops_the_token_watchdog(self, tmp_path):
        """It can be sitting in a refresh subprocess; a cancel it never
        observes would leave a CLI running past the session."""
        session = EngineSession(tmp_path, EngineConfig())
        await session.connect()
        watchdog = session._token_watchdog_task
        assert watchdog is not None

        await session.disconnect()

        assert watchdog.done()
        assert session._token_watchdog_task is None

    async def test_a_turn_hands_the_child_a_token_renewed_elsewhere(
        self, engine, tmp_path, monkeypatch
    ):
        """Observed 2026-11-09: a laptop slept past the child's expiry, the
        user renewed `~/.claude` in a terminal, and every turn still failed
        with a 401 because nothing copied the new token across until the
        watchdog's sleep ended. The turn itself is the moment that matters."""
        now_ms = token_refresh._now_ms()
        parent = tmp_path / "parent.json"
        parent.write_text(json.dumps({"claudeAiOauth": {
            "accessToken": "fresh", "refreshToken": "secret",
            "expiresAt": now_ms + 8 * 3600 * 1000,
        }}))
        child_dir = tmp_path / "child"
        child_dir.mkdir()
        (child_dir / ".credentials.json").write_text(json.dumps({"claudeAiOauth": {
            "accessToken": "stale", "expiresAt": now_ms - 17 * 3600 * 1000,
        }}))
        monkeypatch.setattr(session_module, "subscription_credential_path", lambda: parent)
        engine._materialized_dir = child_dir

        await collect(engine)

        child = json.loads((child_dir / ".credentials.json").read_text())["claudeAiOauth"]
        assert child["accessToken"] == "fresh"
        assert "refreshToken" not in child

    async def test_the_token_watchdog_never_sleeps_past_its_ceiling(
        self, engine, tmp_path, monkeypatch
    ):
        """A sleep counts on the monotonic clock, which stops during suspend,
        so an eight-hour sleep is an eight-*awake*-hour sleep. Short ones
        re-read the wall clock."""
        parent = tmp_path / "parent.json"
        parent.write_text(json.dumps({"claudeAiOauth": {
            "expiresAt": token_refresh._now_ms() + 8 * 3600 * 1000,
        }}))
        monkeypatch.setattr(session_module, "subscription_credential_path", lambda: parent)
        slept = []

        async def fake_sleep(seconds):
            slept.append(seconds)
            engine._client = None  # ends the loop after one tick

        monkeypatch.setattr(session_module.asyncio, "sleep", fake_sleep)
        client = engine._client
        try:
            await engine._token_watchdog()
        finally:
            engine._client = client

        assert slept == [session_module.TOKEN_WATCHDOG_MAX_SLEEP]

    async def test_session_id_is_null_until_the_init_message(self, engine):
        """connect() completes the handshake; the ID comes with the turn."""
        assert engine.session_id is None
        await collect(engine)
        assert engine.session_id == "sess-1"

    async def test_the_probed_binary_is_the_one_configured_to_run(self, engine):
        assert client_of(engine).options.cli_path == "/fake/claude"

    async def test_a_repoless_session_gets_checkpointing(self, engine):
        """Nothing to mirror into, so undo is free to be on."""
        assert client_of(engine).options.enable_file_checkpointing is True
        assert engine.file_checkpointing is True

    async def test_a_mirrored_session_connects_without_checkpointing(self, tmp_path):
        """The SDK refuses the pair, and refuses it *at connect* — keeping
        both would cost the session rather than only the undo."""
        session = EngineSession(tmp_path, EngineConfig(), session_store=object())
        await session.connect()
        assert client_of(session).options.enable_file_checkpointing is False
        assert session.file_checkpointing is False
        await session.disconnect()

    async def test_checkpointing_is_answerable_before_connect(self, tmp_path):
        """The RPC refusal has to work on a cold engine too."""
        assert EngineSession(tmp_path, EngineConfig()).file_checkpointing is True
        assert (
            EngineSession(tmp_path, EngineConfig(), session_store=object())
        ).file_checkpointing is False

    async def test_a_second_connect_does_not_replace_the_client(self, engine):
        """One client, never silently re-created."""
        await engine.connect()
        assert len(FakeClient.instances) == 1

    async def test_a_connect_failure_is_a_startup_error(self, tmp_path, monkeypatch):
        def boom(options=None):
            client = FakeClient(options)
            client.connect_error = RuntimeError("no such file")
            return client

        import claude_agent_sdk

        monkeypatch.setattr(claude_agent_sdk, "ClaudeSDKClient", boom)
        session = EngineSession(tmp_path, EngineConfig())
        with pytest.raises(EngineStartupError, match="no such file"):
            await session.connect()
        assert session.connected is False
        assert session.health.last_error == "no such file"
        # The half-started client is torn down rather than leaked.
        assert FakeClient.instances[-1].disconnect_calls == 1

    async def test_a_hung_connect_times_out_and_names_the_cause(
        self, tmp_path, monkeypatch
    ):
        """A first-run login prompt is the case this exists for."""
        monkeypatch.setattr(session_module, "CONNECT_TIMEOUT", 0.01)

        def slow(options=None):
            client = FakeClient(options)
            client.connect_delay = 5
            return client

        import claude_agent_sdk

        monkeypatch.setattr(claude_agent_sdk, "ClaudeSDKClient", slow)
        session = EngineSession(tmp_path, EngineConfig())
        with pytest.raises(EngineStartupError, match="first-run login"):
            await session.connect()
        assert "timed out" in session.health.last_error

    async def test_resume_is_recorded_before_the_first_turn(self, tmp_path):
        """So get_current_state() is right immediately, not only after a turn."""
        session = EngineSession(tmp_path, EngineConfig())
        await session.connect(resume="prev-session")
        assert session.session_id == "prev-session"
        assert FakeClient.instances[-1].options.resume == "prev-session"

    async def test_a_fork_does_not_claim_the_origins_id(self, tmp_path):
        """A fork mints a *new* ID that only the init message knows. Recording
        the origin would name the wrong session and point a restart's
        auto-resume at the one the user forked away from."""
        session = EngineSession(tmp_path, EngineConfig())
        await session.connect(resume="prev-session", fork_session=True)
        assert session.session_id is None
        assert FakeClient.instances[-1].options.fork_session is True

    async def test_reset_forgets_which_session_this_was(self, engine):
        """Unlike disconnect, which keeps the ID so a lost session can be
        resumed — the opposite of what starting a fresh one means."""
        engine._last_session_id = "prev-session"
        engine._session_lost = True
        await engine.reset()
        assert engine.session_id is None
        assert engine.connected is False
        # A fresh session is not a lost one; `admit` must not refuse its
        # first turn.
        assert engine._session_lost is False

    async def test_a_resumed_connect_registers_its_temp_config_dir(
        self, tmp_path, monkeypatch
    ):
        """Otherwise Ctrl-C abandons it: the signal handler exits via
        ``os._exit`` and never reaches the ``disconnect()`` the SDK cleans
        up in. One directory per launch cycle, holding a transcript copy
        and a live access token."""
        from aic_dc.claude_code import resume_cleanup

        registry: set = set()
        monkeypatch.setattr(resume_cleanup, "_DIRS", registry)
        config_dir = tmp_path / "claude-resume-xyz"
        materialized = SimpleNamespace(config_dir=config_dir)
        original = FakeClient.connect

        async def connect(self):
            """Materialise on connect, the way the real client does."""
            await original(self)
            self._materialized = materialized

        monkeypatch.setattr(FakeClient, "connect", connect)
        session = EngineSession(tmp_path, EngineConfig())
        await session.connect(resume="prev-session")

        assert registry == {config_dir}

    async def test_a_fresh_connect_registers_nothing(self, tmp_path, monkeypatch):
        """No resume, no materialised directory, nothing to clean up."""
        from aic_dc.claude_code import resume_cleanup

        registry: set = set()
        monkeypatch.setattr(resume_cleanup, "_DIRS", registry)
        session = EngineSession(tmp_path, EngineConfig())
        await session.connect()

        assert registry == set()

    async def test_the_connect_timeout_is_the_documented_sixty_seconds(self):
        """The bundled binary's cold first exec is the slow case."""
        assert CONNECT_TIMEOUT == 60.0

    async def test_disconnect_clears_the_client(self, engine):
        await engine.disconnect()
        assert engine.connected is False
        assert engine.ready is False
        assert client_of(engine).disconnect_calls == 1

    async def test_disconnect_is_idempotent(self, engine):
        await engine.disconnect()
        await engine.disconnect()
        assert client_of(engine).disconnect_calls == 1


# ---------------------------------------------------------------------------
# Admission
# ---------------------------------------------------------------------------


class TestAdmission:
    def test_a_turn_before_connect_is_not_ready(self, tmp_path):
        session = EngineSession(tmp_path, EngineConfig())
        with pytest.raises(EngineNotReadyError, match="still starting"):
            session.admit(REQUEST_ID)

    async def test_a_turn_needs_a_request_id(self, engine):
        with pytest.raises(ValueError, match="request ID"):
            engine.admit("")

    async def test_a_second_turn_is_rejected_not_queued(self, engine):
        """Queuing reads as a hang; the user's intent is stop-and-replace."""
        reached = asyncio.Event()
        gate = asyncio.Event()

        async def pause():
            reached.set()
            await gate.wait()

        client = client_of(engine)
        client.messages = [DEFAULT_MESSAGES[0], pause, *DEFAULT_MESSAGES[1:]]
        task = asyncio.create_task(engine.run_turn(text_turn()))
        await reached.wait()

        with pytest.raises(TurnInProgressError, match=REQUEST_ID):
            engine.admit("1736956800001-zzzzzz")
        gate.set()
        await task
        assert engine.streaming_active is False

    async def test_a_lost_session_offers_resume_rather_than_reconnect(self, engine):
        client = client_of(engine)
        client.messages = [_raise(ConnectionResetError("broken pipe"))]
        await collect(engine)
        with pytest.raises(SessionLostError, match="resume"):
            engine.admit(REQUEST_ID)
        # Not silently re-created: a fresh session would have no context.
        assert len(FakeClient.instances) == 1

    async def test_the_active_turn_slot_is_cleared_after_a_failure(self, engine):
        client = client_of(engine)
        client.messages = [_raise(RuntimeError("boom"))]
        await collect(engine)
        assert engine.streaming_active is False


# ---------------------------------------------------------------------------
# The pump
# ---------------------------------------------------------------------------


class TestPump:
    async def test_a_turn_emits_its_channels_and_returns_the_result(self, engine):
        events, result = await collect(engine)
        assert [e.name for e in events] == [
            "sessionStarted",
            "streamChunk",
            "streamComplete",
        ]
        assert result["response"] == "Hi"
        assert result["is_error"] is False
        assert result["cancelled"] is False

    async def test_an_emit_failure_does_not_truncate_the_turn(self, engine):
        """A closed WebSocket must not stop work the engine is still doing."""
        seen = []

        async def emit(event):
            seen.append(event.name)
            raise RuntimeError("socket closed")

        result = await engine.run_turn(text_turn(), emit)
        assert seen == ["sessionStarted", "streamChunk", "streamComplete"]
        assert result["response"] == "Hi"

    async def test_a_turn_runs_with_no_consumer_at_all(self, engine):
        """The transcript accumulates server-side for a later reconnect."""
        result = await engine.run_turn(text_turn(), None)
        assert result["response"] == "Hi"

    async def test_mirror_errors_are_upgraded_to_the_full_health_record(self, engine):
        from claude_agent_sdk import MirrorErrorMessage

        client = client_of(engine)
        client.messages = [
            DEFAULT_MESSAGES[0],
            MirrorErrorMessage(subtype="mirror_error", data={}, error="disk full"),
            *DEFAULT_MESSAGES[1:],
        ]
        events, result = await collect(engine)
        health = next(e for e in events if e.name == "engineHealth")
        assert health.turn_scoped is False
        # The translator only knows the turn; these are session facts.
        assert health.payload["cli_version"] == "2.1.229"
        assert health.payload["mirror_gaps"] == 1
        assert health.payload["last_error"] == "disk full"
        assert engine.health.mirror_gaps == 1
        assert result["mirror_gap"] is True

    async def test_an_engine_crash_still_completes_the_stream(self, engine):
        """Otherwise the browser keeps a spinner it can never clear."""
        client = client_of(engine)
        client.messages = [DEFAULT_MESSAGES[0], _raise(RuntimeError("kaboom"))]
        events, result = await collect(engine)
        assert [e.name for e in events][-1] == "streamComplete"
        assert result["is_error"] is True
        assert result["terminal_reason"] == "engine_error"
        assert result["errors"] == ["kaboom"]
        # An engine error is not a lost session: the client is still usable.
        assert engine.connected is True

    async def test_a_broken_pipe_loses_the_session_and_says_so(self, engine):
        client = client_of(engine)
        client.messages = [_raise(ConnectionResetError("broken pipe"))]
        events, result = await collect(engine)
        assert result["terminal_reason"] == "session_lost"
        assert engine.connected is False
        # The health broadcast follows the completion, so the UI can show why.
        assert [e.name for e in events][-2:] == ["streamComplete", "engineHealth"]

    async def test_a_partial_response_survives_the_failure(self, engine):
        """What the user already saw is in the result, not discarded."""
        client = client_of(engine)
        client.messages = [
            DEFAULT_MESSAGES[0],
            DEFAULT_MESSAGES[1],
            _raise(RuntimeError("boom")),
        ]
        _, result = await collect(engine)
        assert result["response"] == "Hi"

    async def test_a_stream_that_ends_without_a_result_is_a_failure(self, engine):
        """receive_response() only does this if the stream closed under it."""
        client = client_of(engine)
        client.messages = [DEFAULT_MESSAGES[0]]
        _, result = await collect(engine)
        assert result["is_error"] is True
        assert result["terminal_reason"] == "session_lost"
        assert "before the turn finished" in result["errors"][0]

    async def test_cancelling_the_pump_task_does_not_report_a_clean_finish(self, engine):
        """The turn is still running inside the CLI; say so."""
        started = asyncio.Event()

        async def hang():
            started.set()
            await asyncio.sleep(30)

        client = client_of(engine)
        client.messages = [DEFAULT_MESSAGES[0], hang, *DEFAULT_MESSAGES[1:]]
        task = asyncio.create_task(engine.run_turn(text_turn()))
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert engine.streaming_active is False

    async def test_the_session_id_persists_after_the_turn(self, engine):
        await collect(engine)
        assert engine.session_id == "sess-1"
        assert engine.streaming_active is False


# ---------------------------------------------------------------------------
# What the turn cost, as opposed to what the session has spent
# ---------------------------------------------------------------------------


class TestTurnCost:
    """The engine reports cost cumulatively; the browser wants this turn's.

    The difference lives here rather than in the translator because the
    baseline is session state and a ``TurnTranslator`` only ever sees one
    turn — the same reason ``engineHealth`` is folded in by the pump.
    """

    async def one_turn(self, engine, **result_fields):
        client = client_of(engine)
        client.messages = [DEFAULT_MESSAGES[0], DEFAULT_MESSAGES[1], result_message(**result_fields)]
        events, result = await collect(engine)
        return next(e for e in events if e.name == "streamComplete").payload

    async def test_a_completion_carries_the_turns_own_cost(self, engine):
        payload = await self.one_turn(engine, total_cost_usd=0.21)
        assert payload["turn_cost_usd"] == 0.21
        assert payload["turn_cost_basis"] == "measured"

    async def test_the_engines_cumulative_figure_is_left_alone_beside_it(self, engine):
        """Both readings ship, under names that cannot be confused: the
        Session section of the Context tab wants the running total."""
        payload = await self.one_turn(engine, total_cost_usd=0.21)
        assert payload["total_cost_usd"] == 0.21

    async def test_the_second_turn_is_priced_against_the_first(self, engine):
        await self.one_turn(engine, total_cost_usd=0.21)
        payload = await self.one_turn(engine, total_cost_usd=0.30)
        assert payload["turn_cost_usd"] == pytest.approx(0.09, abs=1e-9)
        assert payload["total_cost_usd"] == 0.30

    async def test_per_model_usage_is_differenced_too(self, engine):
        """Keys are the engine's camelCase, straight off the wire schema —
        ``model_usage`` is passed through untranslated, so the ledger and
        every renderer downstream read the same spelling."""
        await self.one_turn(
            engine,
            total_cost_usd=0.10,
            model_usage={"m": {"inputTokens": 100, "outputTokens": 20, "costUSD": 0.10}},
        )
        payload = await self.one_turn(
            engine,
            total_cost_usd=0.30,
            model_usage={"m": {"inputTokens": 180, "outputTokens": 45, "costUSD": 0.30}},
        )
        assert payload["turn_model_usage"]["m"]["inputTokens"] == 80
        assert payload["turn_model_usage"]["m"]["outputTokens"] == 25
        assert payload["turn_model_usage"]["m"]["costUSD"] == pytest.approx(0.20, abs=1e-9)
        # The engine's own cumulative map is still there under its own name.
        assert payload["model_usage"]["m"]["inputTokens"] == 180

    async def test_a_reconnect_starts_the_baseline_over(self, engine):
        """The CLI's ledger is per-process and, in its own words, resumed
        sessions start fresh — so carrying ours across a connect would
        price the new session's first turn as a refund."""
        await self.one_turn(engine, total_cost_usd=0.40)
        await engine.disconnect()
        await engine.connect()
        payload = await self.one_turn(engine, total_cost_usd=0.05)
        assert payload["turn_cost_usd"] == 0.05
        assert payload["turn_cost_basis"] == "measured"

    async def test_a_turn_that_cost_nothing_extra_says_so_with_a_zero(self, engine):
        await self.one_turn(engine, total_cost_usd=0.40)
        payload = await self.one_turn(engine, total_cost_usd=0.40)
        assert payload["turn_cost_usd"] == 0.0
        assert payload["turn_cost_basis"] == "measured"

    async def test_a_crash_footer_is_unpriced_not_free(self, engine):
        """The synthetic completion the pump writes when the engine dies
        has no cost of its own, and the turn may have spent plenty before
        we lost track of it."""
        client = client_of(engine)
        client.messages = [DEFAULT_MESSAGES[0], _raise(RuntimeError("kaboom"))]
        events, result = await collect(engine)
        assert result["turn_cost_usd"] is None
        assert result["turn_cost_basis"] == "unpriced"

    async def test_spend_lost_to_a_crash_lands_on_the_next_priced_turn(self, engine):
        await self.one_turn(engine, total_cost_usd=0.40)
        client = client_of(engine)
        client.messages = [DEFAULT_MESSAGES[0], _raise(RuntimeError("kaboom"))]
        await collect(engine)
        payload = await self.one_turn(engine, total_cost_usd=0.60)
        assert payload["turn_cost_usd"] == pytest.approx(0.20, abs=1e-9)


# ---------------------------------------------------------------------------
# When a run of mirror gaps stops being bad luck
# ---------------------------------------------------------------------------


class TestMirrorGapEscalation:
    """The banner needs to know when to stop calling it bad luck.

    The rule lives on ``EngineHealth`` and not in the browser, for the
    reason the disk warning's one-shot does: one owner, so a second copy
    cannot disagree (``specs5/1-foundation/configuration.md`` § App
    Config — "how many mirror-append failures are tolerated before the
    health banner escalates").
    """

    def health(self, **kwargs):
        from aic_dc.claude_code.health import EngineHealth

        return EngineHealth(**kwargs)

    def test_a_clean_mirror_is_not_escalated(self):
        assert self.health().to_dict()["mirror_gaps_escalated"] is False

    def test_the_default_tolerates_a_run_of_three(self):
        from aic_dc.claude_code.health import DEFAULT_MIRROR_GAP_TOLERANCE

        h = self.health()
        for _ in range(DEFAULT_MIRROR_GAP_TOLERANCE):
            h.note_mirror_gap()
        assert h.to_dict()["mirror_gaps_escalated"] is False
        h.note_mirror_gap()
        assert h.to_dict()["mirror_gaps_escalated"] is True

    def test_a_zero_tolerance_escalates_on_the_first(self):
        """A real answer, not a broken one: "tell me about the first gap"."""
        h = self.health(mirror_gap_tolerance=lambda: 0)
        assert h.to_dict()["mirror_gaps_escalated"] is False
        h.note_mirror_gap()
        assert h.to_dict()["mirror_gaps_escalated"] is True

    def test_it_is_read_at_serialisation_not_at_construction(self):
        """`app.json` reloads without a restart, so the value cannot be
        pinned when the session is built."""
        tolerance = [10]
        h = self.health(mirror_gap_tolerance=lambda: tolerance[0])
        for _ in range(3):
            h.note_mirror_gap()
        assert h.to_dict()["mirror_gaps_escalated"] is False
        tolerance[0] = 1
        assert h.to_dict()["mirror_gaps_escalated"] is True

    def test_a_broken_tolerance_is_not_a_way_to_silence_a_broken_mirror(self):
        from aic_dc.claude_code.health import DEFAULT_MIRROR_GAP_TOLERANCE

        def boom():
            raise RuntimeError("no config")

        for source in (boom, lambda: None, lambda: "three", lambda: -5):
            h = self.health(mirror_gap_tolerance=source)
            for _ in range(DEFAULT_MIRROR_GAP_TOLERANCE + 1):
                h.note_mirror_gap()
            assert h.to_dict()["mirror_gaps_escalated"] is True, source

    async def test_the_broadcast_carries_it(self, engine):
        from claude_agent_sdk import MirrorErrorMessage

        engine.health.mirror_gap_tolerance = lambda: 0
        client = client_of(engine)
        client.messages = [
            DEFAULT_MESSAGES[0],
            MirrorErrorMessage(subtype="mirror_error", data={}, error="disk full"),
            *DEFAULT_MESSAGES[1:],
        ]
        events, _ = await collect(engine)
        health = next(e for e in events if e.name == "engineHealth")
        assert health.payload["mirror_gaps_escalated"] is True


# ---------------------------------------------------------------------------
# Capabilities the session started without
# ---------------------------------------------------------------------------


class TestStartupDegradation:
    """What the health record says about a session that started short.

    Sentences rather than flags, for the reason the disk warning is a
    sentence: the words belong to whoever knows what was lost, and a
    browser turning a flag into prose would be a second owner of the
    meaning (``specs5/3-engine/mcp-bridge.md`` § Availability and
    Degradation).
    """

    def health(self, **kwargs):
        from aic_dc.claude_code.health import EngineHealth

        return EngineHealth(**kwargs)

    def test_a_whole_session_has_nothing_to_report(self):
        assert self.health().to_dict()["degradations"] == []

    def test_a_loss_is_carried_to_the_browser(self):
        h = self.health()
        h.note_degradation("The aic-dc repo tools did not start.")
        assert h.to_dict()["degradations"] == ["The aic-dc repo tools did not start."]

    def test_two_losses_keep_the_order_they_were_noted_in(self):
        h = self.health()
        h.note_degradation("first")
        h.note_degradation("second")
        assert h.degradations == ["first", "second"]

    def test_the_same_loss_twice_is_not_two_losses(self):
        """A standing condition, not an event: it is re-reported on every
        health push, and the banner keys its dismissal on what it showed."""
        h = self.health()
        h.note_degradation("no bridge")
        h.note_degradation("no bridge")
        assert h.degradations == ["no bridge"]

    def test_nothing_to_say_says_nothing(self):
        h = self.health()
        for empty in ("", "   ", "\n"):
            h.note_degradation(empty)
        assert h.degradations == []

    def test_the_dict_hands_over_a_copy(self):
        """The payload is serialised and broadcast; a later note must not
        edit a dict that has already gone out."""
        h = self.health()
        h.note_degradation("no bridge")
        payload = h.to_dict()
        h.note_degradation("no hook")
        assert payload["degradations"] == ["no bridge"]

    def test_a_condition_that_stops_standing_can_be_withdrawn(self):
        """Most losses here are settled at connect and last the session. The
        access-token refresh is re-run every watchdog tick, so a failure that
        succeeds twenty minutes later has to be able to take its sentence
        back — a banner nothing can clear is a stale banner."""
        h = self.health()
        h.note_degradation("could not refresh the token")
        h.clear_degradation("could not refresh the token")
        assert h.degradations == []

    def test_withdrawing_touches_only_the_sentence_it_names(self):
        """Why note and clear both key on the exact text: a caller may only
        retire what it can name, so no clearing path can silence another
        subsystem's loss."""
        h = self.health()
        h.note_degradation("no bridge")
        h.note_degradation("could not refresh the token")
        h.clear_degradation("could not refresh the token")
        assert h.degradations == ["no bridge"]

    def test_withdrawing_something_never_noted_is_not_an_error(self):
        """The ordinary case: every successful refresh withdraws both of its
        sentences, and on almost every one of them neither was ever there."""
        h = self.health()
        h.note_degradation("no bridge")
        h.clear_degradation("could not refresh the token")
        assert h.degradations == ["no bridge"]


# ---------------------------------------------------------------------------
# The CLI's own stderr
# ---------------------------------------------------------------------------


class TestCliStderr:
    """Diagnostics that existed and reached nobody.

    Unset, ``options.stderr`` leaves the subprocess inheriting the
    server's stderr, so a failing CLI explains itself into whatever
    terminal launched AIC-DC — which for a desktop launch is nowhere.
    Registering the callback pipes it instead, which is why the callback
    both logs and records: the terminal must not *lose* what it had.
    """

    def health(self, **kwargs):
        from aic_dc.claude_code.health import EngineHealth

        return EngineHealth(**kwargs)

    def test_a_quiet_cli_has_nothing_to_report(self):
        assert self.health().to_dict()["cli_stderr"] == []

    def test_a_line_is_carried_to_the_browser(self):
        h = self.health()
        h.note_cli_stderr("node: out of memory")
        assert h.to_dict()["cli_stderr"] == ["node: out of memory"]

    def test_only_the_tail_is_kept(self):
        from aic_dc.claude_code.health import CLI_STDERR_TAIL

        h = self.health()
        for i in range(CLI_STDERR_TAIL + 5):
            h.note_cli_stderr(f"line {i}")
        lines = h.to_dict()["cli_stderr"]
        assert len(lines) == CLI_STDERR_TAIL
        # Trimmed from the front: the newest lines are the ones that
        # explain what just happened.
        assert lines[-1] == f"line {CLI_STDERR_TAIL + 4}"
        assert lines[0] == "line 5"

    def test_a_repeated_line_is_not_collapsed(self):
        """Unlike a degradation: forty repeats is the fact worth seeing."""
        h = self.health()
        for _ in range(3):
            h.note_cli_stderr("warning: retrying")
        assert h.cli_stderr == ["warning: retrying"] * 3

    def test_an_enormous_line_is_cut(self):
        """One minified bundle in a trace must not become the payload."""
        from aic_dc.claude_code.health import CLI_STDERR_LINE_CHARS

        h = self.health()
        h.note_cli_stderr("x" * (CLI_STDERR_LINE_CHARS * 3))
        line = h.cli_stderr[0]
        assert len(line) == CLI_STDERR_LINE_CHARS + 1
        assert line.endswith("…")

    def test_blank_lines_are_dropped(self):
        h = self.health()
        for empty in ("", "   ", "\n"):
            h.note_cli_stderr(empty)
        assert h.cli_stderr == []

    def test_the_dict_hands_over_a_copy(self):
        h = self.health()
        h.note_cli_stderr("first")
        payload = h.to_dict()
        h.note_cli_stderr("second")
        assert payload["cli_stderr"] == ["first"]

    async def test_the_session_registers_a_sink_with_the_sdk(self, engine):
        """Registering it is what makes the SDK pipe stderr at all."""
        assert client_of(engine).options.stderr == engine._note_cli_stderr

    async def test_a_line_from_the_cli_reaches_the_health_record(self, engine):
        engine._note_cli_stderr("Error: ENOSPC")
        assert engine.health.to_dict()["cli_stderr"] == ["Error: ENOSPC"]

    async def test_the_line_is_logged_as_the_clis_own(self, engine, caplog):
        """The terminal keeps what it had before the callback existed."""
        import logging

        with caplog.at_level(logging.INFO):
            engine._note_cli_stderr("node: bad option")
        assert "node: bad option" in caplog.text
        assert "CLI stderr" in caplog.text

    async def test_our_own_failure_here_is_not_silent(self, engine, caplog):
        """The SDK swallows exceptions from this callback at debug level.

        So a bug in it would otherwise be invisible: no log, no lines, and
        no clue why the banner is empty during exactly the failure it was
        built for.
        """
        import logging

        def boom(_line):
            raise RuntimeError("no room")

        engine.health.note_cli_stderr = boom
        with caplog.at_level(logging.WARNING):
            engine._note_cli_stderr("something")
        assert "CLI stderr" in caplog.text


# ---------------------------------------------------------------------------
# Reconnect replay
# ---------------------------------------------------------------------------


class TestActiveStreams:
    async def test_no_active_stream_when_idle(self, engine):
        assert engine.active_streams() == []

    async def test_a_mid_turn_client_replays_from_server_state(self, engine):
        """A turn's lifetime is independent of any WebSocket."""
        reached = asyncio.Event()
        release = asyncio.Event()

        async def pause():
            reached.set()
            await release.wait()

        client = client_of(engine)
        client.messages = [
            DEFAULT_MESSAGES[0],
            DEFAULT_MESSAGES[1],
            pause,
            DEFAULT_MESSAGES[2],
        ]
        task = asyncio.create_task(engine.run_turn(text_turn()))
        await reached.wait()

        streams = engine.active_streams()
        assert len(streams) == 1
        assert streams[0]["request_id"] == REQUEST_ID
        assert streams[0]["session_id"] == "sess-1"
        assert streams[0]["started_at"] == "2026-08-14T00:00:00Z"
        assert streams[0]["blocks"][0]["content"] == "Hi"

        release.set()
        await task
        assert engine.active_streams() == []

    async def test_a_live_subagent_is_in_the_snapshot(self, engine):
        """Otherwise a refresh mid-fan-out loses the tab the subagent lives in."""
        reached = asyncio.Event()
        release = asyncio.Event()

        async def pause():
            reached.set()
            await release.wait()

        client = client_of(engine)
        client.messages = [
            DEFAULT_MESSAGES[0],
            TaskStartedMessage(
                subtype="task_started",
                data={"agent_id": "agent-7"},
                task_id="task-1",
                description="Explore the repo",
                uuid="u",
                session_id="sess-1",
                tool_use_id="toolu_1",
                task_type="Explore",
            ),
            pause,
            *DEFAULT_MESSAGES[1:],
        ]
        task = asyncio.create_task(engine.run_turn(text_turn()))
        await reached.wait()

        subagents = engine.active_streams()[0]["subagents"]
        assert len(subagents) == 1
        assert subagents[0]["agent_id"] == "agent-7"
        assert subagents[0]["description"] == "Explore the repo"
        # The `Task` call joins the row to the blocks the subagent produced.
        assert subagents[0]["tool_use_id"] == "toolu_1"
        assert subagents[0]["terminal"] is False

        release.set()
        await task

    async def test_the_live_token_counter_is_in_the_snapshot(self, engine):
        """Why the engine accumulates the counter rather than the browser: a
        client that reloaded mid-turn has no record of the assistant messages
        already counted, and would otherwise show a blank counter until the
        next one landed — tens of seconds on a long tool call."""
        reached = asyncio.Event()
        release = asyncio.Event()

        async def pause():
            reached.set()
            await release.wait()

        client = client_of(engine)
        client.messages = [
            DEFAULT_MESSAGES[0],
            AssistantMessage(
                content=[TextBlock(text="Hi")],
                model="claude-opus-5",
                message_id="msg_1",
                usage={"input_tokens": 900, "output_tokens": 100},
            ),
            pause,
            DEFAULT_MESSAGES[2],
        ]
        task = asyncio.create_task(engine.run_turn(text_turn()))
        await reached.wait()

        # The same `turn_model_usage` key the pushed event and the result
        # message use, so one reader in the browser serves all three.
        assert engine.active_streams()[0]["usage"] == {
            "turn_model_usage": {
                "claude-opus-5": {"input_tokens": 900, "output_tokens": 100}
            }
        }

        release.set()
        await task

    async def test_the_snapshot_counter_is_empty_before_any_usage(self, engine):
        """An empty map, not a missing key: the browser's replay reads the
        field unconditionally, and a turn can pause before its first message."""
        reached = asyncio.Event()
        release = asyncio.Event()

        async def pause():
            reached.set()
            await release.wait()

        client = client_of(engine)
        client.messages = [DEFAULT_MESSAGES[0], pause, *DEFAULT_MESSAGES[1:]]
        task = asyncio.create_task(engine.run_turn(text_turn()))
        await reached.wait()

        assert engine.active_streams()[0]["usage"] == {"turn_model_usage": {}}

        release.set()
        await task

    async def test_a_permission_prompt_attaches_to_the_turn_in_flight(self, engine):
        """The broker knows nothing about turns; this is the whole bridge."""
        reached = asyncio.Event()
        release = asyncio.Event()

        async def pause():
            reached.set()
            await release.wait()

        client = client_of(engine)
        client.messages = [DEFAULT_MESSAGES[0], pause, DEFAULT_MESSAGES[2]]
        task = asyncio.create_task(engine.run_turn(text_turn()))
        await reached.wait()

        assert engine.active_request_id == REQUEST_ID
        assert engine.note_permission_prompt("toolu_1") == REQUEST_ID

        release.set()
        await task
        assert engine.active_request_id is None

    async def test_a_prompt_with_no_turn_is_not_an_error(self, engine):
        """A control request can outlive its turn. Losing the attribution is
        acceptable; raising into the SDK's callback is not."""
        assert engine.active_request_id is None
        assert engine.note_permission_prompt("toolu_1") is None


# ---------------------------------------------------------------------------
# Cancellation
# ---------------------------------------------------------------------------


class TestInterrupt:
    async def test_interrupting_nothing_is_not_an_error(self, engine):
        assert await engine.interrupt(REQUEST_ID) == {"status": "idle"}

    async def test_a_cancelled_turn_still_drains_to_a_result(self, engine):
        """Skipping the drain routes this turn's tail into the next turn's UI."""
        reached = asyncio.Event()
        release = asyncio.Event()

        async def pause():
            reached.set()
            await release.wait()

        client = client_of(engine)
        client.messages = [
            DEFAULT_MESSAGES[0],
            pause,
            result_message(terminal_reason="aborted_streaming", subtype="error_during_execution"),
        ]
        events: list[Event] = []

        async def emit(event):
            events.append(event)

        task = asyncio.create_task(engine.run_turn(text_turn(), emit))
        await reached.wait()
        assert await engine.interrupt(REQUEST_ID) == {
            "status": "interrupting",
            "request_id": REQUEST_ID,
        }
        release.set()
        result = await task

        assert client.interrupt_calls == 1
        assert result["cancelled"] is True
        assert result["terminal_reason"] == "aborted_streaming"
        assert [e.name for e in events][-1] == "streamComplete"

    async def test_a_stale_stop_for_another_request_is_ignored(self, engine):
        reached = asyncio.Event()
        release = asyncio.Event()

        async def pause():
            reached.set()
            await release.wait()

        client = client_of(engine)
        client.messages = [DEFAULT_MESSAGES[0], pause, *DEFAULT_MESSAGES[1:]]
        task = asyncio.create_task(engine.run_turn(text_turn()))
        await reached.wait()

        assert await engine.interrupt("1736956800001-zzzzzz") == {
            "status": "not_active",
            "request_id": "1736956800001-zzzzzz",
        }
        assert client.interrupt_calls == 0

        release.set()
        result = await task
        assert result["cancelled"] is False

    async def test_a_second_stop_click_is_a_no_op(self, engine):
        reached = asyncio.Event()
        release = asyncio.Event()

        async def pause():
            reached.set()
            await release.wait()

        client = client_of(engine)
        client.messages = [DEFAULT_MESSAGES[0], pause, *DEFAULT_MESSAGES[1:]]
        task = asyncio.create_task(engine.run_turn(text_turn()))
        await reached.wait()

        await engine.interrupt(REQUEST_ID)
        await engine.interrupt(REQUEST_ID)
        assert client.interrupt_calls == 1

        release.set()
        await task

    async def test_a_failing_interrupt_is_reported_to_the_caller(self, engine):
        reached = asyncio.Event()
        release = asyncio.Event()

        async def pause():
            reached.set()
            await release.wait()

        client = client_of(engine)
        client.interrupt_error = RuntimeError("no response to control request")
        client.messages = [DEFAULT_MESSAGES[0], pause, *DEFAULT_MESSAGES[1:]]
        task = asyncio.create_task(engine.run_turn(text_turn()))
        await reached.wait()

        answer = await engine.interrupt(REQUEST_ID)
        assert "no response to control request" in answer["error"]

        release.set()
        await task

    async def test_a_turn_that_never_drains_loses_the_session(self, engine, monkeypatch):
        """Better a clean failure than reading the next turn over this tail."""
        monkeypatch.setattr(session_module, "INTERRUPT_DRAIN_TIMEOUT", 0.01)
        reached = asyncio.Event()
        release = asyncio.Event()

        async def pause():
            reached.set()
            await release.wait()

        client = client_of(engine)
        client.messages = [DEFAULT_MESSAGES[0], pause, *DEFAULT_MESSAGES[1:]]
        task = asyncio.create_task(engine.run_turn(text_turn()))
        await reached.wait()
        await engine.interrupt(REQUEST_ID)
        await asyncio.sleep(0.05)

        assert engine.connected is False
        assert "did not stop within" in engine.health.last_error
        assert client.disconnect_calls == 1

        release.set()
        await task
        with pytest.raises(SessionLostError):
            engine.admit(REQUEST_ID)

    async def test_the_watchdog_is_cancelled_by_a_turn_that_does_drain(self, engine):
        """Otherwise it fires 30s into the *next* turn and kills the session."""
        reached = asyncio.Event()
        release = asyncio.Event()

        async def pause():
            reached.set()
            await release.wait()

        client = client_of(engine)
        client.messages = [DEFAULT_MESSAGES[0], pause, *DEFAULT_MESSAGES[1:]]
        task = asyncio.create_task(engine.run_turn(text_turn()))
        await reached.wait()
        await engine.interrupt(REQUEST_ID)
        release.set()
        await task
        await asyncio.sleep(0)
        assert engine.connected is True

    def test_the_drain_timeout_is_the_documented_thirty_seconds(self):
        assert INTERRUPT_DRAIN_TIMEOUT == 30.0


# ---------------------------------------------------------------------------
# Live controls
# ---------------------------------------------------------------------------


class TestLiveControls:
    async def test_permission_mode_switches_without_reconnecting(self, engine):
        assert engine.permission_mode == "default"
        assert await engine.set_permission_mode("plan") == "plan"
        assert engine.permission_mode == "plan"
        assert ("set_permission_mode", ("plan",)) in client_of(engine).control_calls
        assert len(FakeClient.instances) == 1

    async def test_an_unknown_permission_mode_is_refused_locally(self, engine):
        with pytest.raises(ValueError, match="yolo"):
            await engine.set_permission_mode("yolo")
        assert client_of(engine).control_calls == []

    async def test_model_switches_and_none_restores_the_default(self, engine):
        assert await engine.set_model("claude-opus-5") == "claude-opus-5"
        assert engine.model == "claude-opus-5"
        assert await engine.set_model(None) is None
        assert engine.model is None

    async def test_context_usage_passes_through_as_a_plain_dict(self, engine):
        """It is a TypedDict, so it is already JSON-ready."""
        assert await engine.get_context_usage() == {"total_tokens": 1000}

    async def test_mcp_status_passes_through(self, engine):
        assert await engine.get_mcp_status() == {"servers": []}

    async def test_server_info_passes_through(self, engine):
        assert await engine.get_server_info() == {"commands": []}

    async def test_the_remaining_controls_reach_the_client(self, engine):
        await engine.rewind_files("msg-uuid-1")
        await engine.stop_task("task-1")
        await engine.reconnect_mcp_server("aic-dc")
        await engine.toggle_mcp_server("aic-dc", False)
        assert client_of(engine).control_calls == [
            ("rewind_files", ("msg-uuid-1",)),
            ("stop_task", ("task-1",)),
            ("reconnect_mcp_server", ("aic-dc",)),
            ("toggle_mcp_server", ("aic-dc", False)),
        ]

    def test_a_control_before_connect_is_not_ready(self, tmp_path):
        session = EngineSession(tmp_path, EngineConfig())
        with pytest.raises(EngineNotReadyError):
            asyncio.run(session.get_context_usage())

    async def test_a_control_on_a_lost_session_offers_resume(self, engine):
        client = client_of(engine)
        client.messages = [_raise(ConnectionResetError("broken pipe"))]
        await collect(engine)
        with pytest.raises(SessionLostError, match="resume"):
            await engine.get_context_usage()


# ---------------------------------------------------------------------------
# adopt_config — what a session restart needs
# ---------------------------------------------------------------------------


class TestAdoptConfig:
    """``engine.json`` is read once, so re-reading it is the only way a
    saved ``effort`` or ``cli_path`` can reach the CLI."""

    async def test_the_next_connect_builds_from_the_new_config(self, tmp_path):
        session = EngineSession(tmp_path, EngineConfig(effort="low"))
        session.adopt_config(EngineConfig(effort="max"))
        await session.connect()
        assert FakeClient.instances[-1].options.effort == "max"
        await session.disconnect()

    async def test_a_hand_set_mode_goes_back_to_the_file(self, engine):
        """Deliberate, not a side effect: the mode is live state a
        mid-session switch may have moved away from the file, and a restart
        is "start the session this file describes". Keeping the override
        would make the restart's own confirmation wrong about it."""
        await engine.set_permission_mode("bypassPermissions")
        await engine.disconnect()
        engine.adopt_config(EngineConfig(permission_mode="plan"))
        assert engine.permission_mode == "plan"

    async def test_an_unnamed_mode_falls_back_to_default(self, engine):
        await engine.set_permission_mode("acceptEdits")
        await engine.disconnect()
        engine.adopt_config(EngineConfig())
        assert engine.permission_mode == "default"

    async def test_a_hand_set_model_goes_back_to_the_file(self, engine):
        await engine.set_model("claude-opus-5")
        await engine.disconnect()
        engine.adopt_config(EngineConfig(model="claude-sonnet-5"))
        assert engine.model == "claude-sonnet-5"
        engine.adopt_config(EngineConfig())
        assert engine.model is None

    async def test_adopting_while_connected_is_refused(self, engine):
        """Options are read at connect time, so a swap under a live client
        would change what ``permission_mode`` reports without changing
        anything the CLI is doing."""
        with pytest.raises(RuntimeError, match="while connected"):
            engine.adopt_config(EngineConfig(permission_mode="plan"))
        assert engine.permission_mode == "default"
        assert engine.config.permission_mode is None


# ---------------------------------------------------------------------------
# Connection-failure classification
# ---------------------------------------------------------------------------


class TestConnectionFailureClassification:
    @pytest.mark.parametrize(
        "exc",
        [
            ConnectionResetError("reset"),
            BrokenPipeError("pipe"),
            SessionLostError("gone"),
        ],
    )
    def test_transport_failures_mean_the_subprocess_is_gone(self, exc):
        assert session_module._is_connection_failure(exc) is True

    def test_the_sdk_errors_we_name_still_exist(self):
        """Matched by name, so a rename must be noticed here, not in prod."""
        import claude_agent_sdk

        for name in ("CLIConnectionError", "ProcessError", "CLIJSONDecodeError"):
            assert hasattr(claude_agent_sdk, name), name

    def test_a_real_sdk_transport_error_is_classified(self):
        from claude_agent_sdk import CLIConnectionError

        assert session_module._is_connection_failure(CLIConnectionError("x")) is True

    @pytest.mark.parametrize("exc", [ValueError("nope"), KeyError("k")])
    def test_ordinary_errors_do_not_lose_the_session(self, exc):
        assert session_module._is_connection_failure(exc) is False


def _raise(exc):
    """A message-list entry that raises when the pump reaches it."""

    def _fail():
        raise exc

    return _fail


def task_started(task_id="task-1", *, task_type="local_agent", agent_id="agent-7"):
    return TaskStartedMessage(
        subtype="task_started",
        data={"agent_id": agent_id},
        task_id=task_id,
        description="Audit the tests",
        uuid="u",
        session_id="sess-1",
        tool_use_id=f"toolu_{task_id}",
        task_type=task_type,
    )


def task_notification(task_id="task-1"):
    return TaskNotificationMessage(
        subtype="task_notification",
        data={"agent_id": "agent-7"},
        task_id=task_id,
        status="completed",
        output_file="/tmp/out.md",
        summary="done",
        uuid="u2",
        session_id="sess-1",
        tool_use_id=f"toolu_{task_id}",
    )


def task_updated(task_id="task-1", status="completed"):
    return TaskUpdatedMessage(
        subtype="task_updated",
        data={"agent_id": "agent-7"},
        task_id=task_id,
        patch={"status": status},
        status=status,
        session_id="sess-1",
        uuid="u3",
    )


class TestBackgroundDrain:
    """A result message ends a turn, not the run.

    The SDK is explicit about it — "Result received with N task(s) in
    flight; keeping stdin open" — and goes on emitting for the background
    tasks still running, plus main's own reply once a task notification
    wakes it. ``receive_response()`` stops at the result regardless, so
    stopping with it left every one of those messages unread until some
    later turn happened to consume them: an empty subagent tab, an activity
    LED stuck on "status unknown at turn end", a permission request
    attributed to no turn, and main's closing answer missing.

    What makes the symptom subtle is that nothing was *lost*. The stream is
    a buffer the client owns, so the messages sat in it. What was lost was
    *when* they arrived.
    """

    async def drained(self, engine, messages):
        """Run a turn on ``messages``, then let its drain finish."""
        events: list[Event] = []

        async def emit(event):
            events.append(event)

        client = client_of(engine)
        client.messages = messages
        result = await engine.run_turn(text_turn(), emit)
        drain = engine._drain
        if drain is not None:
            await drain
        return events, result

    async def test_a_background_subagents_life_is_read_past_the_result(self, engine):
        """The bug, end to end: everything after the turn's result was unread
        while the CLI wrote all of it to the transcript, so a background
        subagent's work appeared only if the user reloaded the page."""
        events, _ = await self.drained(
            engine,
            [
                DEFAULT_MESSAGES[0],
                task_started(),
                result_message(),
                # Everything below here used to go unread.
                AssistantMessage(
                    content=[TextBlock(text="`git log` says")],
                    model="m",
                    message_id="msg_late",
                ),
                task_notification(),
                result_message(),
            ],
        )
        late = [e for e in events if e.payload.get("content") == "`git log` says"]
        assert late, "the subagent's own output never reached the browser"
        assert [e.payload["type"] for e in events if e.name == "subagentEvent"] == [
            "started",
            "notification",
        ]

    async def test_the_drain_ends_on_a_result_with_nothing_left_in_flight(self, engine):
        """The SDK's own definition of the run ending, so the stream is given
        back rather than held until the next turn takes it."""
        await self.drained(
            engine,
            [task_started(), result_message(), task_notification(), result_message()],
        )
        assert engine._drain is not None
        assert engine._drain.done()

    async def test_a_second_background_task_keeps_the_drain_going(self, engine):
        """One task finishing is not the run finishing. The intermediate
        result is main replying to the first notification, not the end."""
        events, _ = await self.drained(
            engine,
            [
                task_started("task-1"),
                task_started("task-2"),
                result_message(),
                task_notification("task-1"),
                result_message(),  # main answered the first notification
                task_notification("task-2"),
                result_message(),  # now nothing is left
            ],
        )
        kinds = [e.payload["task_id"] for e in events if e.name == "subagentEvent"]
        assert kinds == ["task-1", "task-2", "task-1", "task-2"]

    async def test_a_continuation_result_is_emitted_and_says_that_it_is_one(self, engine):
        """Main's reply to a task notification arrives in a result of its own,
        and the browser has already settled a message for this turn — so the
        flag is what tells it to revise that message rather than append a
        second one. Swallowing the result instead lost the reply entirely: it
        was consumed, folded into the turn's blocks, and rendered nowhere."""
        events, first = await self.drained(
            engine,
            [
                task_started(),
                result_message(),
                AssistantMessage(
                    content=[TextBlock(text="The background agent finished.")],
                    model="m",
                    message_id="msg_late",
                ),
                task_notification(),
                result_message(),
            ],
        )
        footers = [e.payload for e in events if e.name == "streamComplete"]
        assert len(footers) == 2
        assert first.get("continuation") is None
        assert footers[1]["continuation"] is True
        # Cumulative over the request, which is what makes revising the
        # settled message the right move rather than appending to it.
        assert "The background agent finished." in footers[1]["response"]

    async def test_only_the_last_continuation_says_the_run_has_ended(self, engine):
        """The service repeats its post-turn housekeeping on this flag, and a
        turn can produce several continuations — one per result while tasks
        are still in flight. Flagging every one would refetch the context and
        the file tree on each, for a run that is not over."""
        events, first = await self.drained(
            engine,
            [
                task_started(task_id="task-1"),
                task_started(task_id="task-2"),
                result_message(),
                # One task done, one still going: the run continues.
                task_notification(task_id="task-1"),
                result_message(),
                task_notification(task_id="task-2"),
                result_message(),
            ],
        )
        footers = [e.payload for e in events if e.name == "streamComplete"]
        # The first result is the turn's own; it is not a continuation and
        # carries no flag, because `_run_turn` does the housekeeping for it.
        assert first.get("background_finished") is None
        flags = [f.get("background_finished") for f in footers[1:]]
        assert flags[-1] is True
        assert all(flag is False for flag in flags[:-1])

    async def test_every_result_of_one_turn_reports_that_turns_whole_cost(self, engine):
        """The footer the browser ends up rendering is built from the last
        result it receives, and a background subagent spends most of its
        tokens after the first one. Pricing each result against the previous
        would leave that spend in a footer nothing renders."""
        events, _ = await self.drained(
            engine,
            [
                task_started(),
                result_message(total_cost_usd=0.10),
                task_notification(),
                result_message(total_cost_usd=0.30),
            ],
        )
        costs = [e.payload["turn_cost_usd"] for e in events if e.name == "streamComplete"]
        assert costs == [pytest.approx(0.10), pytest.approx(0.30)]
        # And the next turn starts from the last total seen, not from this
        # turn's anchor — the background work must not be charged twice.
        _, later = await self.drained(engine, [result_message(total_cost_usd=0.34)])
        assert later["turn_cost_usd"] == pytest.approx(0.04, abs=1e-9)

    async def test_every_result_of_one_turn_reports_that_turns_whole_effort(self, engine):
        """`duration_ms` and `num_turns` describe the result carrying them, so
        the same reasoning as the cost applies: the browser renders the last
        result, and passing these through unchanged had the footer read
        "2.7s · 1 engine turn" for a turn that spent four times that across
        two of them."""
        events, _ = await self.drained(
            engine,
            [
                task_started(),
                result_message(duration_ms=4581, duration_api_ms=4000, num_turns=1),
                task_notification(),
                result_message(duration_ms=2718, duration_api_ms=2500, num_turns=1),
            ],
        )
        footers = [e.payload for e in events if e.name == "streamComplete"]
        assert [f["duration_ms"] for f in footers] == [4581, 7299]
        assert [f["duration_api_ms"] for f in footers] == [4000, 6500]
        assert [f["num_turns"] for f in footers] == [1, 2]

    async def test_the_next_turn_counts_only_itself(self, engine):
        """The accumulator belongs to the turn, so it cannot leak into the
        next one — which would make every turn look longer than the last."""
        await self.drained(
            engine,
            [
                task_started(),
                result_message(duration_ms=4581),
                task_notification(),
                result_message(duration_ms=2718),
            ],
        )
        _, later = await self.drained(engine, [result_message(duration_ms=90)])
        assert later["duration_ms"] == 90
        assert later["num_turns"] == 1

    async def test_an_ordinary_turn_reports_the_engines_own_figures(self, engine):
        """A turn that ends once must be untouched by the arithmetic."""
        _, result = await self.drained(engine, list(DEFAULT_MESSAGES))
        assert result["duration_ms"] == 10
        assert result["duration_api_ms"] == 8
        assert result["num_turns"] == 1

    async def test_a_counter_the_engine_did_not_send_is_not_invented(self, engine):
        """A missing counter stays missing on the first result — summing from
        nothing would report a zero where the engine reported no figure."""
        _, result = await self.drained(
            engine, [result_message(duration_ms=None, num_turns=None)]
        )
        assert result["duration_ms"] is None
        assert result["num_turns"] is None

    async def test_a_continuation_keeps_what_the_first_result_did_report(self, engine):
        """The turn's measured effort must not be lost because a later result
        came through without a figure."""
        events, _ = await self.drained(
            engine,
            [
                task_started(),
                result_message(duration_ms=4581, num_turns=1),
                task_notification(),
                result_message(duration_ms=None, num_turns=None),
            ],
        )
        footers = [e.payload for e in events if e.name == "streamComplete"]
        assert footers[1]["duration_ms"] == 4581
        assert footers[1]["num_turns"] == 1

    async def test_a_completion_names_the_tasks_it_did_not_end(self, engine):
        """The browser settles live subagent tabs at the result and cannot
        otherwise tell "its terminal event never arrived" from "it is still
        working" — and calling the second the first is what puts an amber
        "status unknown" LED on a subagent that goes on to succeed."""
        _, result = await self.drained(
            engine,
            [task_started(), result_message(), task_notification(), result_message()],
        )
        assert result["background_tasks"] == ["task-1"]

    async def test_a_turn_that_ended_everything_says_so_with_an_empty_list(self, engine):
        _, result = await self.drained(
            engine, [task_started(), task_notification(), result_message()]
        )
        assert result["background_tasks"] == []
        assert engine._background == {}

    async def test_an_ordinary_turn_is_not_followed(self, engine):
        """Nothing in flight, nothing to follow: the common case is untouched."""
        await self.drained(engine, list(DEFAULT_MESSAGES))
        assert engine._background == {}
        assert engine._owners == {}

    async def test_a_bash_task_is_not_a_reason_to_keep_reading(self, engine):
        """A slow shell command is a task too, but the engine does not hold
        the run open for one — only ``DEFERRING_TASK_TYPES`` do."""
        _, result = await self.drained(
            engine, [task_started(task_type="local_bash"), result_message()]
        )
        assert result["background_tasks"] == []
        assert engine._background == {}

    async def test_a_bash_task_stays_filtered_in_the_turns_after_it(self, engine):
        """The session owns the latch, so a slow command that finishes two
        turns later is still a shell command and not a subagent.

        This is the whole path the 2026-09-08 report exercised: because the
        engine does *not* hold the run open for a bash task (the test above),
        its turn ends, and its ``task_notification`` is read by whichever turn
        is current when the command exits. That turn's translator has to
        recognise it, and it can only do that from the session's latch —
        ``TaskNotificationMessage`` has no ``task_type`` field.
        """
        await self.drained(
            engine, [task_started("b1", task_type="local_bash"), result_message()]
        )
        assert engine._non_subagent_tasks == {"b1"}

        events, _ = await self.drained(
            engine, [task_notification("b1"), result_message()]
        )
        assert [e.name for e in events if e.name == "subagentEvent"] == []

    async def test_a_kill_ends_the_drain_with_no_notification_at_all(self, engine):
        """`stop_task()` reports `status: "killed"` through `updated` and sends
        no notification, so a terminal status has to count on its own."""
        await self.drained(
            engine,
            [
                task_started(),
                result_message(),
                task_updated(status="killed"),
                result_message(),
            ],
        )
        assert engine._drain.done()

    async def test_a_cancelled_turn_is_not_followed(self, engine):
        """Stop is the user saying they are done with this work."""
        client = client_of(engine)
        client.messages = [task_started(), result_message()]

        async def cancel_mid_turn():
            await engine.interrupt(REQUEST_ID)

        client.messages = [task_started(), cancel_mid_turn, result_message()]
        await engine.run_turn(text_turn())
        assert engine._background == {}

    async def test_the_next_turn_takes_the_stream_back(self, engine):
        """Two iterators over one stream would split its messages between
        them, so the drain has to be gone — not merely asked to go — before
        the next turn's pump starts."""
        release = asyncio.Event()

        async def hang():
            await release.wait()

        client = client_of(engine)
        client.messages = [task_started(), result_message(), hang]
        await engine.run_turn(text_turn())
        drain = engine._drain
        assert drain is not None and not drain.done()

        client.messages = list(DEFAULT_MESSAGES)
        await engine.run_turn(text_turn())
        assert drain.cancelled()
        # And a fresh one reads between this turn and the next.
        assert engine._drain is not drain

    async def test_a_disconnect_ends_the_drain(self, engine):
        """Otherwise shutdown waits on a task reading a stream that is going."""
        release = asyncio.Event()

        async def hang():
            await release.wait()

        client = client_of(engine)
        client.messages = [task_started(), result_message(), hang]
        await engine.run_turn(text_turn())
        drain = engine._drain
        await engine.disconnect()
        assert drain.cancelled()
        assert engine._drain is None

    async def test_a_failing_drain_does_not_raise_out_of_a_detached_task(self, engine):
        """The turn is long over; losing a background agent's tail is worth
        strictly less than an unretrieved exception."""
        events, _ = await self.drained(
            engine,
            [task_started(), result_message(), _raise(RuntimeError("boom"))],
        )
        assert engine._drain.exception() is None
        # The turn's own footer still went out before any of this.
        assert [e.name for e in events].count("streamComplete") == 1

    async def test_a_notification_finishes_a_task_with_no_status(self, engine):
        """What the parent agent is woken by is the notification, so it counts
        as finished on its own — the SDK's rule, and ours has to match or the
        drain outlives the run."""
        active = session_module.ActiveTurn(
            request_id=REQUEST_ID,
            translator=session_module.TurnTranslator(REQUEST_ID),
            started_at="2026-08-14T00:00:00Z",
        )
        active.note_task_flight(
            {"type": "started", "task_id": "t", "task_type": "local_agent"}
        )
        assert active.tasks_in_flight == {"t"}
        active.note_task_flight({"type": "notification", "task_id": "t"})
        assert active.tasks_in_flight == set()

    def test_the_sdks_deferring_task_types_still_match_ours(self):
        """Copied rather than imported because it is private, which only works
        if a divergence is noticed here."""
        from claude_agent_sdk._internal.query import DEFERRING_TASK_TYPES

        assert session_module.DEFERRING_TASK_TYPES == DEFERRING_TASK_TYPES


class TestTurnRouting:
    """Each message goes to the turn that owns it, not the turn that is current.

    The engine admits a new turn while a background subagent is still
    working — waiting for it would defeat the point of running one — so the
    stream carries two turns' messages at once. Measured against the CLI on
    2026-09-23: a subagent's messages keep naming the spawning ``Task`` call
    after the next turn has started, and main's reply to a notification
    starts with a fresh ``init`` and ends with a result of its own.
    """

    SECOND = "1736956800000-d4e5f6"

    def spawn(self):
        """Turn one's script: spawn a background subagent and return."""
        return [
            DEFAULT_MESSAGES[0],
            AssistantMessage(
                content=[
                    ToolUseBlock(
                        id="toolu_task-1",
                        name="Agent",
                        input={"prompt": "audit", "run_in_background": True},
                    )
                ],
                model="m",
                message_id="msg_spawn",
            ),
            task_started(),
            AssistantMessage(content=[TextBlock(text="Launched.")], model="m", message_id="m1"),
            result_message(),
        ]

    @staticmethod
    def said(text, parent=None, message_id="msg_x"):
        return AssistantMessage(
            content=[TextBlock(text=text)],
            model="m",
            parent_tool_use_id=parent,
            message_id=message_id,
        )

    async def two_turns(self, engine, second, *, settle=True):
        first_events: list[Event] = []
        second_events: list[Event] = []

        async def first_emit(event):
            first_events.append(event)

        async def second_emit(event):
            second_events.append(event)

        client = client_of(engine)
        client.messages = self.spawn()
        await engine.run_turn(text_turn(), first_emit)
        await engine._stop_background_drain()
        assert REQUEST_ID in engine._background
        client.messages = second
        await engine.run_turn(Turn(request_id=self.SECOND, message="next"), second_emit)
        if settle and engine._drain is not None:
            await engine._drain
        return first_events, second_events

    @staticmethod
    def texts(events):
        return [e.payload.get("content") for e in events if e.name == "streamChunk"]

    @staticmethod
    def footers(events):
        return [e.payload for e in events if e.name == "streamComplete"]

    async def test_a_subagents_messages_reach_the_turn_that_spawned_it(self, engine):
        first, second = await self.two_turns(
            engine,
            [
                DEFAULT_MESSAGES[0],
                self.said("subagent at work", parent="toolu_task-1"),
                self.said("Hi", message_id="msg_2"),
                result_message(),
            ],
        )
        assert "subagent at work" in str(self.texts(first) + [e.payload for e in first])
        assert "subagent at work" not in str([e.payload for e in second])
        assert len(self.footers(second)) == 1
        assert self.footers(second)[0].get("continuation") is None

    async def test_a_nested_tool_call_follows_its_subagent(self, engine):
        """A subagent's own tool call is registered to its turn, so the task
        the CLI opens for it — keyed only by that call — routes there too."""
        inner = AssistantMessage(
            content=[ToolUseBlock(id="toolu_inner", name="Bash", input={"command": "sleep 1"})],
            model="m",
            parent_tool_use_id="toolu_task-1",
            message_id="msg_inner",
        )
        nested = task_started("bash-9", task_type="local_bash", agent_id="")
        nested.tool_use_id = "toolu_inner"
        await self.two_turns(
            engine,
            [DEFAULT_MESSAGES[0], inner, nested, result_message()],
        )
        assert engine._owners.get("bash-9") is not None
        assert engine._owners["bash-9"].request_id == REQUEST_ID

    async def test_a_notification_inside_another_turn_closes_its_own(self, engine):
        """The CLI answers it within the running turn, so the spawning turn
        never gets a result of its own — without a synthetic one it would
        stay open for ever."""
        first, second = await self.two_turns(
            engine,
            [
                DEFAULT_MESSAGES[0],
                task_notification(),
                self.said("Hi", message_id="msg_2"),
                result_message(),
            ],
        )
        closing = self.footers(first)[-1]
        assert closing["continuation"] is True
        assert closing["background_finished"] is True
        assert closing["background_tasks"] == []
        assert len(self.footers(second)) == 1
        assert engine._background == {}

    async def test_a_synthetic_close_carries_the_sessions_current_total(self, engine):
        """A browser adopts `total_cost_usd` from every result as the session's
        running total, so replaying the older turn's figure would wind it back."""
        first = self.spawn()
        first[-1] = result_message(total_cost_usd=0.10)
        client = client_of(engine)
        client.messages = first
        events: list[Event] = []

        async def emit(event):
            events.append(event)

        await engine.run_turn(text_turn(), emit)
        await engine._stop_background_drain()
        client.messages = [
            DEFAULT_MESSAGES[0],
            task_notification(),
            result_message(total_cost_usd=0.25),
        ]
        await engine.run_turn(Turn(request_id=self.SECOND, message="next"))
        closing = self.footers(events)[-1]
        assert closing["total_cost_usd"] == pytest.approx(0.25)
        # Its own turn's cost is still its own.
        assert closing["turn_cost_usd"] == pytest.approx(0.10)

    async def test_an_unprompted_reply_answers_the_turn_that_woke_it(self, engine):
        first, second = await self.two_turns(
            engine,
            [
                DEFAULT_MESSAGES[0],
                self.said("Second answer", message_id="msg_2"),
                result_message(),
                # Read by the drain, after the second turn has ended.
                task_notification(),
                DEFAULT_MESSAGES[0],
                self.said("The audit is done", message_id="msg_3"),
                result_message(),
            ],
        )
        assert len(self.footers(second)) == 1
        assert "The audit is done" not in self.footers(second)[0]["response"]
        closing = self.footers(first)[-1]
        assert closing["continuation"] is True
        assert closing["background_finished"] is True
        assert "The audit is done" in closing["response"]

    async def test_sending_finishes_a_turn_whose_work_is_already_done(self, engine):
        """A notification read between turns wakes main, but a prompt sent
        before main's reply is folded into it — so the new turn takes main,
        and the finished turn is closed there and then."""
        first_events: list[Event] = []

        async def first_emit(event):
            first_events.append(event)

        client = client_of(engine)
        client.messages = self.spawn() + [task_notification()]
        await engine.run_turn(text_turn(), first_emit)
        await engine._drain
        assert engine._woken is not None
        client.messages = list(DEFAULT_MESSAGES)
        result = await engine.run_turn(Turn(request_id=self.SECOND, message="next"))
        assert self.footers(first_events)[-1]["background_finished"] is True
        assert result.get("continuation") is None
        assert engine._background == {}

    async def test_a_late_message_for_a_retired_turn_is_dropped(self, engine):
        _, second = await self.two_turns(
            engine,
            [
                DEFAULT_MESSAGES[0],
                task_notification(),
                result_message(),
                self.said("stale", parent="toolu_task-1", message_id="msg_late"),
                DEFAULT_MESSAGES[0],
                self.said("Hi", message_id="msg_2"),
                result_message(),
            ],
            settle=False,
        )
        assert "stale" not in str([e.payload for e in second])

    async def test_a_background_turn_is_replayed_to_a_reconnecting_client(self, engine):
        client = client_of(engine)
        client.messages = self.spawn()
        await engine.run_turn(text_turn())
        streams = engine.active_streams()
        assert [s["request_id"] for s in streams] == [REQUEST_ID]
        assert streams[0]["background"] is True

    async def test_a_picture_is_replayed_on_the_card_of_the_turn_that_read_it(
        self, engine
    ):
        """Two turns are live and each read a picture: the older one through
        its background subagent. A reload finds each on its own turn."""

        def read(tool_use_id, parent=None):
            return [
                AssistantMessage(
                    content=[
                        ToolUseBlock(
                            id=tool_use_id, name="Read", input={"file_path": "/tmp/b.png"}
                        )
                    ],
                    model="m",
                    parent_tool_use_id=parent,
                    message_id=f"msg_{tool_use_id}",
                ),
                UserMessage(
                    content=[ToolResultBlock(tool_use_id=tool_use_id, content="ok")],
                    parent_tool_use_id=parent,
                ),
            ]

        def ref(tool_use_id):
            return {
                "session_id": "sess-1",
                "entry_uuid": f"u-{tool_use_id}",
                "block": 0,
                "item": 0,
                "media_type": "image/png",
                "tool_use_id": tool_use_id,
            }

        snapshots = []

        async def reload():
            engine.note_result_images([ref("toolu_inner"), ref("toolu_main")])
            snapshots.append(engine.active_streams())

        await self.two_turns(
            engine,
            [
                DEFAULT_MESSAGES[0],
                *read("toolu_inner", parent="toolu_task-1"),
                *read("toolu_main"),
                reload,
                result_message(),
            ],
        )
        pictures = {
            stream["request_id"]: [
                r["tool_use_id"]
                for block in stream["blocks"]
                for r in ((block["tool"] or {}).get("result") or {}).get("image_refs", [])
            ]
            for stream in snapshots[0]
        }
        assert pictures == {REQUEST_ID: ["toolu_inner"], self.SECOND: ["toolu_main"]}

    async def test_a_picture_with_no_turn_to_show_it_is_dropped(self, engine):
        engine.note_result_images([{"tool_use_id": "toolu_gone"}])
        assert engine.active_streams() == []

    async def test_a_subagents_permission_prompt_is_its_turns(self, engine):
        release = asyncio.Event()
        asked: list[str | None] = []

        async def ask():
            asked.append(engine.note_permission_prompt("toolu_x", agent_id="agent-7"))
            release.set()

        await self.two_turns(
            engine, [DEFAULT_MESSAGES[0], ask, result_message()]
        )
        assert asked == [REQUEST_ID]

    async def test_a_continuation_after_a_newer_turn_keeps_its_own_cost(self, engine):
        """The ledger is anchored at the newer turn, so re-pricing the older
        one there would report the newer turn's spend as its own."""
        client = client_of(engine)
        client.messages = self.spawn()
        client.messages[-1] = result_message(total_cost_usd=0.10)
        events: list[Event] = []

        async def emit(event):
            events.append(event)

        await engine.run_turn(text_turn(), emit)
        await engine._stop_background_drain()
        client.messages = [
            DEFAULT_MESSAGES[0],
            result_message(total_cost_usd=0.15),
            task_notification(),
            DEFAULT_MESSAGES[0],
            result_message(total_cost_usd=0.20),
        ]
        second = await engine.run_turn(Turn(request_id=self.SECOND, message="next"))
        await engine._drain
        assert second["turn_cost_usd"] == pytest.approx(0.05)
        assert self.footers(events)[-1]["turn_cost_usd"] == pytest.approx(0.10)


# ---------------------------------------------------------------------------
# A wake-up after the turn that armed it has finished
# ---------------------------------------------------------------------------


def bash_notification(task_id="bash-1", summary='Background command "sleep 8" completed (exit code 0)'):
    """A backgrounded command finishing, as the CLI reported it on 2026-12-17."""
    return TaskNotificationMessage(
        subtype="task_notification",
        data={},
        task_id=task_id,
        status="completed",
        output_file=f"/tmp/{task_id}.output",
        summary=summary,
        uuid="u4",
        session_id="sess-1",
        tool_use_id=f"toolu_{task_id}",
    )


class TestWakeTurns:
    """Main answering something nobody sent, after every turn has settled.

    A ``Monitor`` event, a backgrounded ``Bash`` command finishing, a monitor
    expiring: the CLI wakes main for each, and main replies — often with tool
    calls that edit files. Measured with ``scripts/probe_monitor_wake.py``
    on 2026-12-17, a Monitor event arrives as a fresh ``init``, then the reply
    and a result, with no message saying what woke it; a background command
    is preceded by its ``task_notification``.

    Routed to the turn that armed it, the reply went to a request the browser
    had already torn down, which dropped every event of it: nine tool calls
    and two edited files appeared only on reload
    (``specs5/known-issues.md``). Such a reply is now a turn of its own, under
    a request id the server mints and announces.
    """

    WAKE_PREFIX = "wake-"

    @pytest.fixture
    async def engine(self, tmp_path):
        self.wake_events: dict[str, list[Event]] = {}

        def turn_emitter(request_id):
            events = self.wake_events.setdefault(request_id, [])

            async def emit(event):
                events.append(event)

            return emit

        session = EngineSession(
            tmp_path,
            EngineConfig(),
            clock=lambda: "2026-12-17T00:00:00Z",
            turn_emitter=turn_emitter,
        )
        await session.connect()
        yield session
        await session.disconnect()

    def armed(self):
        """A turn that starts a Monitor and settles."""
        return [
            DEFAULT_MESSAGES[0],
            AssistantMessage(
                content=[
                    ToolUseBlock(
                        id="toolu_mon",
                        name="Monitor",
                        input={"command": "tail -F x", "description": "probe"},
                    )
                ],
                model="m",
                message_id="msg_arm",
            ),
            task_started("mon-1", task_type="local_bash", agent_id=""),
            AssistantMessage(content=[TextBlock(text="armed")], model="m", message_id="m1"),
            result_message(total_cost_usd=0.10),
        ]

    @staticmethod
    def reply(text="got it", cost=0.13):
        return [
            DEFAULT_MESSAGES[0],
            AssistantMessage(content=[TextBlock(text=text)], model="m", message_id="msg_w"),
            result_message(total_cost_usd=cost),
        ]

    async def run(self, engine, script):
        events: list[Event] = []

        async def emit(event):
            events.append(event)

        client_of(engine).messages = script
        await engine.run_turn(text_turn(), emit)
        if engine._drain is not None:
            await engine._drain
        return events

    def woken(self):
        assert len(self.wake_events) == 1, self.wake_events
        [(request_id, events)] = self.wake_events.items()
        return request_id, events

    async def test_a_monitor_event_gets_a_turn_of_its_own(self, engine):
        first = await self.run(engine, self.armed() + self.reply())
        request_id, events = self.woken()
        assert request_id.startswith(self.WAKE_PREFIX)
        assert request_id != REQUEST_ID
        assert events[0].name == "wakeTurnStarted"
        chunks = [e.payload.get("content") for e in events if e.name == "streamChunk"]
        assert "got it" in chunks
        footers = [e.payload for e in events if e.name == "streamComplete"]
        assert len(footers) == 1
        assert footers[0].get("continuation") is None
        assert footers[0]["wake"] is True
        # Nothing of it reached the turn that armed the monitor.
        assert "got it" not in str([e.payload for e in first])
        assert len([e for e in first if e.name == "streamComplete"]) == 1

    async def test_a_monitor_event_says_nothing_about_itself(self, engine):
        """The stream carries no summary for one, so none is invented."""
        await self.run(engine, self.armed() + self.reply())
        _, events = self.woken()
        assert events[0].payload["summary"] is None

    async def test_a_finished_command_is_named_by_its_notification(self, engine):
        """The notification routes to the retired turn and is dropped there,
        so its summary has to be caught on the way past."""
        notice = bash_notification("mon-1")
        await self.run(engine, self.armed() + [task_updated("mon-1"), notice] + self.reply())
        _, events = self.woken()
        assert events[0].payload["summary"] == notice.summary
        assert events[0].payload["task_id"] == "mon-1"

    async def test_a_notification_names_only_the_wake_up_that_follows_it(self, engine):
        await self.run(
            engine,
            self.armed()
            + [bash_notification("mon-1")]
            + self.reply("first", 0.12)
            + self.reply("second", 0.14),
        )
        summaries = [
            events[0].payload["summary"] for events in self.wake_events.values()
        ]
        assert summaries == [bash_notification().summary, None]

    async def test_each_wake_up_is_its_own_turn(self, engine):
        await self.run(engine, self.armed() + self.reply("one", 0.12) + self.reply("two", 0.15))
        assert len(self.wake_events) == 2

    async def test_a_wake_up_is_priced_from_its_own_start(self, engine):
        await self.run(engine, self.armed() + self.reply(cost=0.13))
        _, events = self.woken()
        footer = [e.payload for e in events if e.name == "streamComplete"][0]
        assert footer["turn_cost_usd"] == pytest.approx(0.03)

    async def test_a_turn_still_following_a_subagent_keeps_its_follow_ups(self, engine):
        """Not every unprompted reply is a new turn: a subagent's report is
        answered inside the turn that spawned it, which the browser still
        holds open for exactly that."""
        script = TestTurnRouting().spawn() + [task_notification()] + self.reply("audit done")
        first = await self.run(engine, script)
        assert self.wake_events == {}
        closing = [e.payload for e in first if e.name == "streamComplete"][-1]
        assert closing["continuation"] is True
        assert "audit done" in closing["response"]

    async def test_without_an_emitter_the_reply_is_routed_as_before(self, tmp_path):
        session = EngineSession(tmp_path, EngineConfig(), clock=lambda: "t")
        await session.connect()
        try:
            client_of(session).messages = self.armed() + self.reply()
            await session.run_turn(text_turn())
            await session._drain
            assert session._main.request_id == REQUEST_ID
        finally:
            await session.disconnect()

    async def pause_mid_wake(self, engine, tail):
        """Arm, settle, and stop the drain partway into main's wake-up reply."""
        hold = asyncio.Event()

        async def pause():
            await hold.wait()

        script = self.armed() + [
            DEFAULT_MESSAGES[0],
            AssistantMessage(content=[TextBlock(text="partial")], model="m", message_id="msg_p"),
            pause,
        ] + tail
        client_of(engine).messages = script
        await engine.run_turn(text_turn())
        for _ in range(20):
            if self.wake_events:
                break
            await asyncio.sleep(0)
        return self.woken()

    async def test_a_wake_up_in_progress_is_replayed_as_the_live_stream(self, engine):
        request_id, _ = await self.pause_mid_wake(engine, [])
        streams = engine.active_streams()
        assert [s["request_id"] for s in streams] == [request_id]
        assert not streams[0].get("background")
        assert engine.active_request_id == request_id

    async def test_stop_reaches_a_wake_up_in_progress(self, engine):
        request_id, _ = await self.pause_mid_wake(engine, [])
        answer = await engine.interrupt(request_id)
        assert answer == {"status": "interrupting", "request_id": request_id}
        assert client_of(engine).interrupt_calls == 1

    async def test_a_wake_up_that_never_stops_still_clears_its_spinner(
        self, engine, monkeypatch
    ):
        """The watchdog takes the drain down with the session, and the drain
        was the only thing that would have closed it."""
        monkeypatch.setattr(session_module, "INTERRUPT_DRAIN_TIMEOUT", 0.01)
        request_id, events = await self.pause_mid_wake(engine, [])
        client = client_of(engine)

        async def disconnect():
            # The SDK's own suspends while the CLI process exits, which is
            # where a cancel pending on the watchdog would land.
            await asyncio.sleep(0)
            client.disconnect_calls += 1

        client.disconnect = disconnect
        await engine.interrupt(request_id)
        await asyncio.sleep(0.05)
        assert engine.connected is False
        # Closing the wake turn must not cut the watchdog short of this.
        assert client.disconnect_calls == 1
        footers = [e.payload for e in events if e.name == "streamComplete"]
        assert len(footers) == 1
        assert footers[0]["is_error"] is True
        assert footers[0]["cancelled"] is True

    async def test_a_dialog_raised_mid_wake_belongs_to_it(self, engine):
        """The CLI can ask before the drain has read the call it asks about."""
        request_id, _ = await self.pause_mid_wake(engine, [])
        assert engine.note_permission_prompt("toolu_not_yet_read") == request_id

    async def test_a_prompt_sent_mid_wake_closes_it_and_takes_the_rest(self, engine):
        """The CLI folds a prompt into the reply main is writing, so the reply's
        remainder and its one result are the new turn's."""
        request_id, events = await self.pause_mid_wake(
            engine,
            [
                AssistantMessage(content=[TextBlock(text="rest")], model="m", message_id="msg_r"),
                result_message(total_cost_usd=0.2),
            ],
        )
        client = client_of(engine)
        second: list[Event] = []

        async def emit(event):
            second.append(event)

        # Not re-scripted: the new turn reads on from the cursor, past the
        # pause, which is where the real stream would be.
        result = await engine.run_turn(Turn(request_id="1736956800000-ffffff", message="x"), emit)
        assert client._cursor == len(client.messages)
        footers = [e.payload for e in events if e.name == "streamComplete"]
        assert len(footers) == 1
        assert footers[0]["wake"] is True
        assert "partial" in footers[0]["response"]
        assert result.get("continuation") is None
        assert "rest" in result["response"]
        assert engine.active_streams() == []

    async def test_a_stream_that_ends_mid_wake_still_clears_its_spinner(self, engine):
        script = self.armed() + [
            DEFAULT_MESSAGES[0],
            AssistantMessage(content=[TextBlock(text="partial")], model="m", message_id="msg_p"),
        ]
        await self.run(engine, script)
        _, events = self.woken()
        footer = [e.payload for e in events if e.name == "streamComplete"][-1]
        assert footer["is_error"] is True
        assert footer["wake"] is True


# ---------------------------------------------------------------------------
# The rate-limit record survives a reload
# ---------------------------------------------------------------------------


class TestRateLimitState:
    """The same lesson as `TestCompactionState`, over a much longer gap.

    A compaction lasts tens of seconds, so the window in which a reload loses
    the fact is small. The CLI emits a rate limit only when the status
    *changes* — the SDK's own docstring says so — so a browser that reloads
    between transitions has nothing to show for as long as the status holds:
    hours, on a seven-day window, and possibly right up to the rejection the
    figure exists to give warning of.

    The HUD's Rate limits section is the subscription-mode replacement for a
    cost figure (`specs5/plan/risks.md` § R-6), so "nothing to show" is not a
    cosmetic outcome there.
    """

    def fold(self, engine, event):
        """Push one translated event through the session's folding step."""
        active = SimpleNamespace(
            translator=SimpleNamespace(session_id="s-1"),
            request_id="req-1",
            tasks_in_flight=set(),
            accrue=lambda result: result,
            priced=None,
            note_task_flight=lambda payload: None,
        )
        return engine._fold_session_state(active, event)

    def record(self, **overrides):
        payload = {
            "status": "allowed_warning",
            "rate_limit_type": "five_hour",
            "resets_at": 1_800_000_000,
            "utilization": 0.82,
            "overage_status": None,
            "overage_resets_at": None,
            "overage_disabled_reason": None,
            "raw": {},
        }
        payload.update(overrides)
        return Event("rateLimit", payload)

    async def test_an_untouched_session_has_no_record(self, engine):
        assert engine.rate_limit is None

    async def test_a_pushed_record_is_remembered(self, engine):
        self.fold(engine, self.record())
        assert engine.rate_limit["utilization"] == 0.82
        assert engine.rate_limit["rate_limit_type"] == "five_hour"

    async def test_the_event_is_still_forwarded_unchanged(self, engine):
        """Folding records; it must not swallow. The chat panel's toast is
        still driven by the broadcast — this only adds the snapshot."""
        out = self.fold(engine, self.record())
        assert out.name == "rateLimit"
        assert out.payload["status"] == "allowed_warning"

    async def test_a_later_record_replaces_the_earlier_one(self, engine):
        self.fold(engine, self.record(utilization=0.42))
        self.fold(engine, self.record(utilization=0.99, status="rejected"))
        assert engine.rate_limit["utilization"] == 0.99
        assert engine.rate_limit["status"] == "rejected"

    async def test_the_record_is_copied_out(self, engine):
        """A caller that mutates what it was handed must not edit the
        session's own copy — this is served to every client that connects."""
        self.fold(engine, self.record())
        handed = engine.rate_limit
        handed["utilization"] = 0.0
        assert engine.rate_limit["utilization"] == 0.82

    async def test_a_turn_ending_does_not_clear_it(self, engine):
        """Unlike a compaction, which never outlives its turn. A five-hour
        window is not a property of the turn that happened to observe it."""
        self.fold(engine, self.record())
        self.fold(engine, Event("streamComplete", {}))
        assert engine.rate_limit is not None

    async def test_disconnect_does_not_clear_it(self, tmp_path):
        """The engine going away does not give the tokens back.

        `compaction_state` clears here because it is a claim about what the
        engine is *doing*; this is a claim about the account, and it stays
        true across the restart the browser outlives.
        """
        session = EngineSession(
            tmp_path, EngineConfig(), clock=lambda: "2026-08-14T00:00:00Z"
        )
        await session.connect()
        self.fold(session, self.record())
        await session.disconnect()
        assert session.rate_limit is not None

    async def test_expiry_is_not_decided_here(self, engine):
        """`resets_at` in the past is served as-is.

        Whether the window has closed is the browser's question: a pushed
        record has to be aged client-side regardless, so a second test here
        could only come to disagree with it (`specs5/next.md` § C3).
        """
        self.fold(engine, self.record(resets_at=1))
        assert engine.rate_limit["resets_at"] == 1

    async def test_a_second_window_does_not_overwrite_the_first(self, engine):
        """The defect this keying fixes.

        An account has several windows open at once — the CLI's own `/usage`
        draws a gauge for each — and each arrives as its own record. With one
        slot the seven-day event replaced the five-hour one, so the browser
        could only ever show whichever transitioned last, and a five-hour
        figure silently became a seven-day figure under the same heading.
        """
        self.fold(engine, self.record())
        self.fold(engine, self.record(rate_limit_type="seven_day", utilization=0.09))

        kinds = {r["rate_limit_type"]: r["utilization"] for r in engine.rate_limits}
        assert kinds == {"five_hour": 0.82, "seven_day": 0.09}

    async def test_a_newer_record_for_one_window_replaces_only_that_window(self, engine):
        self.fold(engine, self.record())
        self.fold(engine, self.record(rate_limit_type="seven_day", utilization=0.09))
        self.fold(engine, self.record(utilization=0.95))

        kinds = {r["rate_limit_type"]: r["utilization"] for r in engine.rate_limits}
        assert kinds == {"five_hour": 0.95, "seven_day": 0.09}

    async def test_the_singular_reading_is_the_newest_arrival(self, engine):
        """What the HUD shows, and it is unchanged by the keying.

        Recency rather than "the most constrained": the HUD's section reports
        a *transition*, and the window that just transitioned is the one worth
        interrupting for whatever its utilisation says.
        """
        self.fold(engine, self.record(utilization=0.95))
        self.fold(engine, self.record(rate_limit_type="seven_day", utilization=0.09))
        assert engine.rate_limit["rate_limit_type"] == "seven_day"

    async def test_an_untyped_record_is_kept_rather_than_dropped(self, engine):
        """The enum is the CLI's to extend, so an unknown shape still counts."""
        self.fold(engine, self.record(rate_limit_type=None, utilization=0.4))
        assert [r["utilization"] for r in engine.rate_limits] == [0.4]
        assert engine.rate_limit["utilization"] == 0.4

    async def test_a_model_scoped_weekly_window_is_its_own_row(self, engine):
        """`Current week (Fable)` in the CLI's panel — a third open window."""
        self.fold(engine, self.record())
        self.fold(engine, self.record(rate_limit_type="seven_day"))
        self.fold(engine, self.record(rate_limit_type="seven_day_opus"))
        assert len(engine.rate_limits) == 3


# ---------------------------------------------------------------------------
# Compaction survives a reload
# ---------------------------------------------------------------------------


class TestCompactionState:
    """A broadcast is not a record.

    The compaction indicator was driven entirely by live `compactionEvent`
    broadcasts, so a browser refreshed *during* the pause reconnected into a
    session that looked idle while the engine was still summarising. On a long
    session that is tens of seconds of apparently hung UI — the exact failure
    the indicator exists to prevent, reintroduced by the one action a user
    watching a silent UI is most likely to take.

    Same class as the compaction divider phase 2 shipped client-side only.
    """

    def fold(self, engine, stage, **payload):
        """Push one translated event through the session's folding step."""
        active = SimpleNamespace(
            translator=SimpleNamespace(session_id="s-1"),
            request_id="req-1",
            tasks_in_flight=set(),
            accrue=lambda result: result,
            priced=None,
            note_task_flight=lambda payload: None,
        )
        return engine._fold_session_state(
            active, Event("compactionEvent", {"stage": stage, **payload})
        )

    async def test_an_idle_session_is_not_compacting(self, engine):
        assert engine.compaction_state is None

    async def test_a_start_frame_is_remembered(self, engine):
        self.fold(engine, "compaction_started")
        state = engine.compaction_state
        assert state is not None
        assert state["elapsed_seconds"] >= 0

    async def test_the_end_frame_clears_it(self, engine):
        self.fold(engine, "compaction_started")
        self.fold(engine, "compaction_ended", result="success")
        assert engine.compaction_state is None

    async def test_a_failed_compaction_also_clears_it(self, engine):
        """The only report a failure produces. Holding the flag past it
        would leave every later browser a spinner for a pause that ended."""
        self.fold(engine, "compaction_started")
        self.fold(engine, "compaction_ended", result="failed")
        assert engine.compaction_state is None

    async def test_a_boundary_alone_does_not_start_one(self, engine):
        """Microcompaction reports a boundary with no pause behind it.

        Starting on it would hand a reloading browser an indicator for a
        compaction that never made anyone wait — and, worse, one with no
        end frame coming to clear it.
        """
        self.fold(engine, "compact_boundary", pre_tokens=100)
        assert engine.compaction_state is None

    async def test_the_event_is_still_forwarded_unchanged(self, engine):
        """Folding records; it must not swallow. The live indicator is
        still driven by the broadcast — this only adds the snapshot."""
        out = self.fold(engine, "compaction_started")
        assert out.name == "compactionEvent"
        assert out.payload["stage"] == "compaction_started"

    async def test_elapsed_grows(self, engine, monkeypatch):
        """A settable clock rather than a list of ticks: this patches the
        real `time.monotonic`, so anything else that reads it during the
        test must keep getting an answer."""
        now = [100.0]
        monkeypatch.setattr(session_module.time, "monotonic", lambda: now[0])
        self.fold(engine, "compaction_started")
        assert engine.compaction_state["elapsed_seconds"] == pytest.approx(0.0)
        now[0] = 142.5
        assert engine.compaction_state["elapsed_seconds"] == pytest.approx(42.5)

    async def test_a_turn_ending_clears_a_stuck_compaction(self, engine):
        """A compaction never outlives its turn.

        Without this, a turn that died mid-compaction leaves the flag set and
        every browser connecting afterwards is handed a spinner for something
        that stopped when the engine went away.
        """
        self.fold(engine, "compaction_started")
        active = SimpleNamespace(
            translator=SimpleNamespace(session_id="s-1"),
            request_id="req-1",
            tasks_in_flight=set(),
            accrue=lambda result: result,
            priced=None,
            note_task_flight=lambda payload: None,
        )
        engine._fold_session_state(active, Event("streamComplete", {}))
        assert engine.compaction_state is None

    async def test_disconnect_clears_it(self, tmp_path):
        """Nothing is compacting once there is no engine, and the browser
        outlives the process — it will ask for state before the first turn."""
        session = EngineSession(
            tmp_path, EngineConfig(), clock=lambda: "2026-08-14T00:00:00Z"
        )
        await session.connect()
        self.fold(session, "compaction_started")
        assert session.compaction_state is not None
        await session.disconnect()
        assert session.compaction_state is None


def background_snapshot(*tasks):
    """The CLI's whole set of running background work, as measured on
    2026-12-18 (``scripts/probe_background_tasks.py``)."""
    return SystemMessage(
        subtype="background_tasks_changed",
        data={
            "type": "system",
            "subtype": "background_tasks_changed",
            "tasks": [
                {
                    "task_id": task_id,
                    "run_id": f"run-{task_id}",
                    "task_type": "local_bash",
                    "description": f"watching {task_id}",
                }
                for task_id in tasks
            ],
        },
    )


class TestBackgroundTasks:
    """What is running in the background, held for the browser that asks.

    A ``Monitor`` or a backgrounded command outlives the turn that started it
    and wakes main when it fires — while nothing on screen said anything was
    running (``specs5/known-issues.md``). The CLI sends the whole set every
    time it changes; the session keeps the latest so a browser that reloads
    while a monitor runs learns of it without waiting for the next change,
    which may be hours away.
    """

    def fold(self, engine, tasks):
        active = SimpleNamespace(
            translator=SimpleNamespace(session_id="s-1"),
            request_id="req-1",
            tasks_in_flight=set(),
            accrue=lambda result: result,
            priced=None,
            note_task_flight=lambda payload: None,
        )
        return engine._fold_session_state(
            active, Event("backgroundTasks", {"tasks": tasks}, turn_scoped=False)
        )

    @staticmethod
    def task(task_id="b1", description="probe"):
        return {
            "task_id": task_id,
            "task_type": "local_bash",
            "description": description,
            "subagent_type": None,
        }

    @classmethod
    def held(cls, task_id="b1", tool_use_id=None):
        """`task` as the session holds and sends it: with its starting call."""
        return {**cls.task(task_id), "tool_use_id": tool_use_id}

    def launch(self, engine, task_id="b1", tool_use_id="toolu_b1"):
        active = SimpleNamespace(
            translator=SimpleNamespace(session_id="s-1"),
            request_id="req-1",
            tasks_in_flight=set(),
            accrue=lambda result: result,
            priced=None,
            note_task_flight=lambda payload: None,
        )
        return engine._fold_session_state(
            active,
            Event(
                "backgroundTaskStarted",
                {"task_id": task_id, "tool_use_id": tool_use_id},
                turn_scoped=False,
            ),
        )

    async def test_an_untouched_session_runs_nothing(self, engine):
        assert engine.background_tasks == []

    async def test_a_snapshot_is_remembered_and_still_forwarded(self, engine):
        out = self.fold(engine, [self.task()])
        assert engine.background_tasks == [self.held()]
        assert out.name == "backgroundTasks"
        assert out.turn_scoped is False
        assert out.payload == {"tasks": [self.held()]}

    async def test_each_snapshot_replaces_the_last(self, engine):
        """Whole sets, not deltas: no start has to be paired with a stop."""
        self.fold(engine, [self.task("b1"), self.task("b2")])
        self.fold(engine, [self.task("b2")])
        assert [t["task_id"] for t in engine.background_tasks] == ["b2"]
        self.fold(engine, [])
        assert engine.background_tasks == []

    async def test_the_set_is_copied_out(self, engine):
        self.fold(engine, [self.task()])
        engine.background_tasks[0]["description"] = "edited"
        engine.background_tasks.clear()
        assert engine.background_tasks == [self.held()]

    async def test_a_turn_ending_does_not_clear_it(self, engine):
        """Outliving the turn is what makes it background work."""
        self.fold(engine, [self.task()])
        self.fold(engine, [self.task()])
        active = SimpleNamespace(
            translator=SimpleNamespace(session_id="s-1"),
            request_id="req-1",
            tasks_in_flight=set(),
            accrue=lambda result: result,
            priced=None,
            note_task_flight=lambda payload: None,
        )
        engine._fold_session_state(active, Event("streamComplete", {}))
        assert engine.background_tasks == [self.held()]

    async def test_the_snapshot_that_ends_it_arrives_between_turns(self, engine):
        """The empty set follows the task's notification, after the turn
        that started it has settled, so it is the drain that reads it."""
        client = client_of(engine)
        client.messages = [
            DEFAULT_MESSAGES[0],
            background_snapshot("b1"),
            DEFAULT_MESSAGES[1],
            result_message(),
            background_snapshot(),
        ]
        events, _ = await collect(engine)
        assert engine._drain is not None
        await engine._drain
        sets = [e.payload["tasks"] for e in events if e.name == "backgroundTasks"]
        assert [[t["task_id"] for t in s] for s in sets] == [["b1"], []]
        assert engine.background_tasks == []

    async def test_a_lost_engine_runs_nothing(self, engine):
        """Its background commands went with it. The live side needs no event
        of its own: the `engineHealth` that reports the loss says it."""
        self.fold(engine, [self.task()])
        client_of(engine).messages = [_raise(ConnectionResetError("broken pipe"))]
        await collect(engine)
        assert engine.connected is False
        assert engine.background_tasks == []

    async def test_disconnect_clears_it(self, tmp_path):
        session = EngineSession(
            tmp_path, EngineConfig(), clock=lambda: "2026-12-18T00:00:00Z"
        )
        await session.connect()
        self.fold(session, [self.task()])
        await session.disconnect()
        assert session.background_tasks == []

    async def test_a_new_process_starts_with_nothing_running(self, engine):
        """Nothing a previous process started can still be running — the
        rule `connect` already applies to the turns it forgets."""
        self.fold(engine, [self.task()])
        engine._forget_turns()
        assert engine.background_tasks == []

    # -- Which call started each task -------------------------------------

    async def test_a_start_after_the_set_sends_it_again_with_its_call(self, engine):
        """The measured order: the set lists the task first, and only the
        `task_started` behind it says which card the command is written on."""
        first = self.fold(engine, [self.task()])
        assert first.payload == {"tasks": [self.held()]}
        again = self.launch(engine, "b1", "toolu_b1")
        assert again.name == "backgroundTasks"
        assert again.turn_scoped is False
        assert again.payload == {"tasks": [self.held("b1", "toolu_b1")]}
        assert engine.background_tasks == [self.held("b1", "toolu_b1")]

    async def test_a_start_before_the_set_is_kept_for_it(self, engine):
        """The other order is not measured, and costs nothing to allow."""
        assert self.launch(engine, "b1", "toolu_b1") is None
        out = self.fold(engine, [self.task()])
        assert out.payload == {"tasks": [self.held("b1", "toolu_b1")]}

    async def test_a_start_is_never_forwarded_as_itself(self, engine):
        """The browser knows the set and nothing else."""
        self.fold(engine, [self.task("b2")])
        assert self.launch(engine, "b1", "toolu_b1") is None

    async def test_a_later_set_keeps_the_calls_it_already_has(self, engine):
        self.fold(engine, [self.task("b1")])
        self.launch(engine, "b1", "toolu_b1")
        out = self.fold(engine, [self.task("b1"), self.task("b2")])
        assert out.payload["tasks"] == [
            self.held("b1", "toolu_b1"),
            self.held("b2", None),
        ]

    async def test_a_finished_task_forgets_its_call(self, engine):
        """Pruned only once it has left the set, so the map stays as small as
        what is running."""
        self.fold(engine, [self.task("b1")])
        self.launch(engine, "b1", "toolu_b1")
        self.fold(engine, [])
        assert engine._background_launches == {}

    async def test_a_new_process_forgets_the_calls_too(self, engine):
        self.fold(engine, [self.task()])
        self.launch(engine, "b1", "toolu_b1")
        engine._forget_turns()
        assert engine._background_launches == {}

    async def test_a_backgrounded_command_reaches_the_browser_with_its_call(
        self, engine
    ):
        """End to end through the translator, in the order the CLI sends:
        the set, then the start. Two sets reach the browser, the second
        naming the call, and nothing else about the shell does."""
        client = client_of(engine)
        client.messages = [
            DEFAULT_MESSAGES[0],
            background_snapshot("b9jwi8ri1"),
            task_started("b9jwi8ri1", task_type="local_bash", agent_id=""),
            DEFAULT_MESSAGES[1],
            result_message(),
        ]
        events, _ = await collect(engine)
        sets = [e.payload["tasks"] for e in events if e.name == "backgroundTasks"]
        assert [[t["tool_use_id"] for t in s] for s in sets] == [
            [None],
            ["toolu_b9jwi8ri1"],
        ]
        assert not [
            e for e in events if e.name in ("backgroundTaskStarted", "subagentEvent")
        ]
        assert engine.background_tasks[0]["tool_use_id"] == "toolu_b9jwi8ri1"
