"""The message pump's translation layer.

The one component that knows SDK message types. Everything downstream —
the service, the transport, the browser — sees AIC-DC events only, so an
SDK upgrade that renames a message class touches this file and nothing
else (``specs5/3-engine/session.md`` § Message Taxonomy → UI).

Deliberately pure: :class:`TurnTranslator` does no I/O and holds no
client reference, so the whole taxonomy can be tested by feeding it
constructed SDK objects. :mod:`aic_dc.claude_code.session` owns the async
iteration; this owns the meaning.

Three properties are easy to get wrong and are therefore spelled out:

- **Nothing is dropped.** An unknown system subtype or an unknown content
  block goes to a generic path. A CLI upgrade that adds a block kind must
  degrade to "shown but not specially styled", never to silence.
- **Usage is cumulative within the turn, and only within it.** Each
  assistant message reports what its own API call used; ``turnUsage``
  carries the running sum for the turn, model by model. Nothing here ever
  emits a session total — that is ``model_usage``'s scope, and the result
  message says so where it passes it through.
- **Chunks are cumulative within a block, not across the turn.** The
  native engine re-sent the whole turn on every token, which made drops
  harmless but is quadratic on long agentic turns. Each event now carries
  a block identity and that block's content so far.
- **Subclasses before superclass.** Six SDK message types subclass
  ``SystemMessage`` (the four ``Task*Message``, ``HookEventMessage``,
  ``MirrorErrorMessage``). Dispatching on ``SystemMessage`` first would
  swallow all of them.

Reference: ``specs-reference/3-engine/session.md`` § Schemas — the event
payload shapes below are that document's, field for field.
"""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Numeric constants (specs-reference/3-engine/session.md § Numeric constants)
# ---------------------------------------------------------------------------

# A one-line rendering of a tool's input. No longer the *tool card's* header
# — the browser builds that one now, from the ``input`` the card already
# carries, because it wants repo-relative paths and the rule for naming a
# file on screen lives there (``specs5/next.md`` § C3). What is left is the
# permission layer's, which needs the same shape before any browser is
# involved. Same number as the browser's ``TOOL_SUMMARY_CHARS``, by
# coincidence rather than by contract: nothing renders both.
TOOL_INPUT_SUMMARY_CHARS = 200

# Tool result body: whichever limit is hit first. `truncated` and
# `full_bytes` accompany the preview so the UI can offer "show all".
TOOL_RESULT_PREVIEW_CHARS = 4000
TOOL_RESULT_PREVIEW_LINES = 120

# Terminal reasons that mean the user (or a budget) stopped the turn
# rather than the model finishing it.
CANCELLED_TERMINAL_REASONS = frozenset({"aborted_streaming", "aborted_tools"})

# Tool name → the input keys that name the file it writes, in the order to
# try. Used to attribute file changes to a tool result before the
# PostToolUse hook lands in a later phase; the hook is authoritative once
# it exists.
#
# **All three engine vocabularies live in this one table**, and that is the
# point rather than an accident of tidying. The names do not collide — no
# Claude tool is called `edit_file` and no SDK tool is called
# `replace_file_content` — so one table can hold them all, and one table
# cannot disagree with itself. The same reasoning `agy/tools.py` records
# for merging its tool classes into the shared ones, and the same failure
# if it is not done: a browsed Antigravity transcript would attribute no
# files at all, silently, while the live turn attributed them fine.
#
# `generate_image` is the reason the values are tuples: it exists in both
# Antigravity vocabularies under two different argument names.
_FILE_WRITING_TOOLS: dict[str, tuple[str, ...]] = {
    # Claude Code.
    "Write": ("file_path",),
    "Edit": ("file_path",),
    "MultiEdit": ("file_path",),
    "NotebookEdit": ("notebook_path",),
    # Antigravity, through the SDK's `BuiltinTools` (AG-2).
    "create_file": ("file_path",),
    "edit_file": ("file_path",),
    # Antigravity, through `agy` (AG-14). The argument names are the CLI's
    # own PascalCase; see `agy/tools.py` for the full vocabulary and for
    # why the two products agree on arguments and differ on tool names.
    "write_to_file": ("TargetFile",),
    "replace_file_content": ("TargetFile",),
    "multi_replace_file_content": ("TargetFile",),
    "notebook_edit": ("TargetFile",),
    # In both, under two spellings.
    "generate_image": ("output_path", "OutputPath"),
}

# Which id names a subagent row, in the order to try. Same precedence the
# browser uses (`rowKey` in webapp/src/chat-panel/blocks.js) so a replayed
# row lands on the same key as the live events that follow it: `task_id` is
# the only id every Task* message carries, `agent_id` names the transcript,
# and the spawning `Task` call is the last resort.
_SUBAGENT_KEY_FIELDS = ("task_id", "agent_id", "tool_use_id")

# Task types that are tasks but not subagents, so their Task* messages are
# dropped instead of becoming rows and tabs.
#
# The CLI models a long-running `Bash` command as a task of its own —
# `task_type="local_bash"`, one per command past its backgrounding threshold —
# and those tasks arrive through the same four `Task*` messages a subagent
# does. Observed live on 2026-08-17: a `sleep 9` in the main conversation
# emitted `started` (with the command as its description) then `notification`,
# and one turn that delegated four subagents produced sixteen of these. The SDK
# types the field `str | None` and documents no vocabulary, so this set is an
# observation rather than a contract — which is why the check latches on the
# task id below: `TaskProgressMessage` has no `task_type` field at all, so only
# the first message of a bash task says what it is.
_NON_SUBAGENT_TASK_TYPES = frozenset({"local_bash"})

# A `local_bash` task id, by the CLI's own definition — for the one message
# about a shell that reaches us with no `task_type` and no `task_started`
# before it.
#
# Restart the server while a background command runs and the CLI process dies
# with it. On `--resume` the new CLI finds the command in the transcript with
# no completion record and reports it dead: a `task_notification` with
# `status="stopped"` and the summary *"Orphaned by a previous Claude Code
# process exit…"*, carrying `task_id` and `tool_use_id` but no `task_type`.
# Its `task_started` went to the previous server, so the latch never saw it,
# and the notification became a settled subagent tab holding nothing but its
# own id (specs5/known-issues.md § *A server restart turns every background
# command it kills into an empty subagent tab*). The summary cannot tell a
# shell from an agent — the bulk text is the same for both.
#
# The id can. CLI 2.1.325 mints every task id from one table — `local_bash`
# "b", `local_agent` "a", `local_workflow` "w", `monitor_mcp` "m", … — as the
# prefix and eight base-36 characters, and validates its own ids against the
# same rule. An agent's task id is its seventeen-character agent id instead,
# so it cannot match. Like `_NON_SUBAGENT_TASK_TYPES` this is an observation
# rather than a contract; unlike it, it needs no earlier message.
_SHELL_TASK_ID = re.compile(r"b[0-9a-z]{8}")

# The fields a subagent row accumulates across the four Task* messages.
# `type` is deliberately absent: it names the *event*, and a snapshot row
# describes the task rather than the last thing that happened to it.
_SUBAGENT_FIELDS = (
    "task_id",
    "agent_id",
    "tool_use_id",
    "description",
    "task_type",
    "subagent_type",
    "prompt",
    "status",
    "last_tool_name",
    "usage",
    "summary",
    "output_file",
)

# The four token counters an assistant message's `usage` carries, in the
# API's own snake_case — this dict is the raw one the CLI passes through,
# not the camelCase the result message's `model_usage` uses. Both spellings
# are read by the browser (`usageSplit` in webapp/src/turn-cost.js), so
# they are forwarded as they arrive rather than translated here.
#
# Summed, not replaced: each step of an agentic turn is its own API call
# with its own usage, and the turn's cost is their sum — which is also how
# the CLI arrives at the running total that `turn_model_usage` is
# differenced out of, so the live figure converges on the final one.
_USAGE_COUNTERS = (
    "input_tokens",
    "output_tokens",
    "cache_creation_input_tokens",
    "cache_read_input_tokens",
)


# ---------------------------------------------------------------------------
# Events
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Event:
    """One server-push call to ``AcApp.<name>`` on every browser.

    ``turn_scoped`` events take the originating request ID as their first
    argument; the rest are session-wide and take only the payload.
    """

    name: str
    payload: Any
    turn_scoped: bool = True


# ---------------------------------------------------------------------------
# Internal per-turn bookkeeping
# ---------------------------------------------------------------------------


@dataclass
class _Block:
    """A rendered block in the transcript, and its emission state."""

    block_id: str
    kind: str  # "text" | "thinking" | "tool" | "system"
    # Highest seq emitted for this block; -1 until the first chunk, so the
    # first one the browser sees is 0.
    seq: int = -1
    content: str = ""
    done: bool = False
    # The tool card, for kind == "tool". Held here so a reconnecting
    # client can re-render the card from the block list alone.
    tool: dict[str, Any] | None = None
    # The subagent that produced this block — the SDK's
    # `parent_tool_use_id`, i.e. the `Task` call that spawned it. None for
    # the main scope. Held on the block, not just on the tool card, because
    # a subagent narrates in text too and that text has to be attributable:
    # it renders under the subagent's row and in the subagent's own tab
    # (specs5/5-webapp/chat.md § Streaming State Keyed by Request ID).
    agent_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """The ``RenderedBlock`` replay shape for a reconnecting client."""
        return {
            "block_id": self.block_id,
            "kind": self.kind,
            "seq": max(self.seq, 0),
            "content": self.content,
            "tool": self.tool,
            "agent_id": self.agent_id,
        }


@dataclass
class _ToolCall:
    """A tool call awaiting its result."""

    tool_use_id: str
    name: str
    input: dict[str, Any]
    started_at: float
    agent_id: str | None = None
    resolved: bool = False


@dataclass
class TurnStats:
    """Pump-local accounting that no SDK message carries on its own."""

    tool_calls: int = 0
    permission_prompts: int = 0
    files_modified: list[str] = field(default_factory=list)
    mirror_gap: bool = False


class TurnTranslator:
    """Translates one turn's SDK messages into AIC-DC events.

    One instance per turn. Feed it every message from
    ``receive_response()`` in arrival order and emit whatever it returns.

    Parameters
    ----------
    request_id:
        The browser's request ID for this turn. Every turn-scoped event
        carries it, and it prefixes every content block's identity.
    clock:
        Monotonic clock, injectable so tool-duration assertions in tests
        do not depend on wall time.
    wall_clock:
        Wall clock, injectable for the same reason. Separate from ``clock``
        because the two answer different questions and only one of them may
        step: a *duration* must be monotonic or an NTP correction mid-call
        can report a result arriving before its own request, while a card's
        ``invoked_at`` has to be a time a reader can compare against the
        clock on their wall. Neither is derivable from the other.
    non_subagent_tasks:
        The latch backing :meth:`_is_not_a_subagent`, shared across the
        session's turns. **This translator knows one turn; a backgrounded
        `Bash` command does not.** Only ``TaskStartedMessage`` carries
        ``task_type``, so the latch is the only thing that recognises the
        rest of a bash task's events — and the command outlives the turn
        that launched it, so its ``task_notification`` lands on a *later*
        turn's translator. Left turn-local, that translator has an empty
        latch and an untyped notification, and the shell command becomes a
        subagent row and a tab. Passing the session's set is what makes the
        latch outlive the turn. Defaults to a private set, so a translator
        built on its own (every test, any one-turn use) behaves as before.
    """

    def __init__(
        self,
        request_id: str,
        *,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
        non_subagent_tasks: set[str] | None = None,
    ) -> None:
        self.request_id = request_id
        self._clock = clock
        self._wall_clock = wall_clock

        self.session_id: str | None = None
        self.cancelled = False
        self.complete = False
        self.stats = TurnStats()

        # block_id → block. Ordered by insertion, which is arrival order,
        # which is the order the transcript renders in.
        self._blocks: dict[str, _Block] = {}
        self._block_counter = 0

        # (agent scope, streaming message id, content index) → block_id.
        # Keyed this way rather than on StreamEvent.uuid because that uuid
        # identifies the *event*, not the message it belongs to.
        self._partial_blocks: dict[tuple[str, str, int], str] = {}
        # agent scope → the message id currently streaming in that scope.
        self._streaming_message: dict[str, str] = {}
        # The CLI delivers one API message as several AssistantMessages, one
        # content block each, all sharing the message id — so a block's
        # position in its AssistantMessage is not its stream index. These
        # recover it: (scope, message id) → blocks delivered so far, and
        # AssistantMessage uuid → the stream index its first block sits at
        # (so a re-delivered one lands on the same blocks, not new ones).
        self._delivered_blocks: dict[tuple[str, str], int] = {}
        self._delivery_offset: dict[str, int] = {}

        self._tools: dict[str, _ToolCall] = {}
        # task key → the accumulated row for one subagent. Kept for the same
        # reason as the blocks: a browser that refreshes mid-turn has to find
        # the tab strip the way it left it, and a subagent running at that
        # moment is invisible until the turn ends otherwise
        # (specs5/5-webapp/subagent-browser.md § Refresh and Reconnect).
        self._subagents: dict[str, dict[str, Any]] = {}
        # task keys of tasks that are not subagents, latched on the one message
        # that says so. Session-scoped when the caller supplies it, because a
        # backgrounded shell command finishes in a turn later than the one that
        # started it — see the class docstring. One short id per slow command,
        # so it costs nothing to keep for the run.
        self._non_subagent_tasks: set[str] = (
            set() if non_subagent_tasks is None else non_subagent_tasks
        )
        # tool_use_ids a permission dialog was shown for. Written by
        # note_permission_prompt, read when the card is built.
        self._gated: set[str] = set()
        # tool_use_id → pointers to the pictures its result held. Written by
        # note_result_images, read when the result is built.
        self._result_images: dict[str, list[dict[str, Any]]] = {}
        # model → this turn's token counters so far, summed over the
        # assistant messages that reported them. See _note_usage.
        self._usage: dict[str, dict[str, int]] = {}
        # message ids already counted, so a message the pump sees twice
        # cannot double the turn's tokens.
        self._usage_counted: set[str] = set()
        self.user_message_id: str | None = None

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def translate(self, message: Any) -> list[Event]:
        """Translate one SDK message into zero or more events.

        Never raises for an unrecognised message: an exception here would
        abort the pump mid-turn, and the SDK's message set grows.
        """
        try:
            return self._dispatch(message)
        except Exception:
            logger.exception(
                "Failed to translate %s for request %s; continuing",
                type(message).__name__,
                self.request_id,
            )
            return []

    def note_permission_prompt(self, tool_use_id: str | None = None) -> None:
        """Record that a permission dialog was shown during this turn.

        Called by the permission layer rather than derived from a
        message, because a prompt is a thing AIC-DC did, not a thing the
        engine reported. Feeds the click-through metric in R-12.

        With a ``tool_use_id``, the tool card for that call is marked
        ``gated`` in place, so a client that reconnects after the dialog
        was answered still sees which calls were asked about. No event is
        emitted: the card's own ``toolUse`` event has already gone out and
        the live signal is the dialog itself.
        """
        self.stats.permission_prompts += 1
        if not tool_use_id:
            return
        # Recorded either way: the control request can arrive before the
        # assistant message that carries the card, in which case the card
        # is born gated instead of being patched afterwards.
        self._gated.add(tool_use_id)
        block = self._blocks.get(tool_use_id)
        if block is not None and block.tool is not None:
            block.tool = {**block.tool, "gated": True}

    def note_result_images(self, tool_use_id: str, refs: list[dict[str, Any]]) -> None:
        """Keep the pointers to the pictures a tool answered with.

        Called by the service when the transcript mirror takes the reply
        entry, because a pointer names that entry's uuid and no SDK message
        carries it. The browsers connected now hear ``toolResultImages``; a
        browser that reloads mid-turn has only :meth:`rendered_blocks`, so
        the card has to carry the pointers as well, under the same
        ``image_refs`` key a card restored from the transcript uses.

        The entry and the result race, so both orders are handled: a card
        that already has its result is patched here, and a result that
        comes later picks the pointers up in ``_tool_result``. The result
        dict is replaced rather than changed in place, because the
        ``toolResult`` event already sent holds the same object.
        """
        known = self._result_images.setdefault(tool_use_id, [])
        known.extend(ref for ref in refs if ref not in known)
        if not known:
            return
        block = self._blocks.get(tool_use_id)
        if block is None or block.tool is None or "result" not in block.tool:
            return
        result = {**block.tool["result"], "image_refs": list(known)}
        block.tool = {**block.tool, "result": result}

    def rendered_blocks(self) -> list[dict[str, Any]]:
        """Replay payload for a client that reconnects mid-turn."""
        return [b.to_dict() for b in self._blocks.values()]

    def rendered_subagents(self) -> list[dict[str, Any]]:
        """The turn's subagent rows, for a client that reconnects mid-turn.

        Each entry is the same shape a live ``subagentEvent`` carries, so
        the browser folds it in through the same path and tab creation stays
        idempotent. Two fields beyond what the spec's snapshot lists:

        ``terminal``
            The engine's own verdict that the task ended, so the browser
            need not duplicate the SDK's status vocabulary — which grows —
            to decide whether a feed is still live.
        ``tool_use_id``
            The ``Task`` call that spawned the subagent. Replayed blocks
            carry it as their ``agent_id``, and it is what joins them to
            this row; without it the reconnected tab would be created empty
            beside blocks it could not claim.
        """
        return [dict(row) for row in self._subagents.values()]

    def response_text(self) -> str:
        """Assistant text for this turn, its text blocks in order.

        Runs are separated by a blank line where the text does not already
        separate itself. A plain ``"".join`` produced
        ``"I'll read the file.SPAWNED"`` — an agentic turn speaks once before
        each tool call, and those are separate blocks with no trailing
        whitespace to join them on. That string is not what the transcript
        renders (the browser draws the blocks), but it *is* what the result's
        ``response`` field carries, which becomes the settled message's
        ``content`` — the text the copy button copies, the 🔊 button reads and
        search matches. So the join is a user-visible decision, not a
        formatting detail.

        The separator is conditional rather than unconditional because two
        text blocks inside a *single* assistant message are usually one
        sentence split in two, and the model's own trailing space is the
        evidence: joining those with a blank line would invent a paragraph
        break that was never written. Inserting only at a boundary with no
        whitespace on either side gets both cases right without needing to
        know which message each block came from.
        """
        out: list[str] = []
        for block in self._blocks.values():
            if block.kind != "text" or not block.content:
                continue
            if out and not out[-1][-1:].isspace() and not block.content[:1].isspace():
                out.append("\n\n")
            out.append(block.content)
        return "".join(out)

    def turn_usage(self) -> dict[str, dict[str, int]]:
        """Token counters for this turn so far, per model.

        The same ``turn_model_usage`` shape the result message ends up
        carrying, so the browser renders a running figure and a final one
        through one code path — and deliberately the same *name*, because
        it is the same scope: this turn, never the session
        (``webapp/src/turn-cost.js`` is the reader, and the distinction it
        polices is exactly that one).

        Served to two callers: ``_note_usage`` pushes it mid-turn, and
        ``ActiveTurn.to_dict`` hands it to a client that connects mid-turn,
        which would otherwise show a blank counter until the next assistant
        message landed — tens of seconds on a long tool call.
        """
        return {model: dict(counters) for model, counters in self._usage.items()}

    # ------------------------------------------------------------------
    # Dispatch
    # ------------------------------------------------------------------

    def _dispatch(self, message: Any) -> list[Event]:
        from claude_agent_sdk import (
            AssistantMessage,
            ConversationResetMessage,
            HookEventMessage,
            MirrorErrorMessage,
            RateLimitEvent,
            ResultMessage,
            StreamEvent,
            SystemMessage,
            TaskNotificationMessage,
            TaskProgressMessage,
            TaskStartedMessage,
            TaskUpdatedMessage,
            UserMessage,
        )

        # SystemMessage subclasses first — see the module docstring.
        if isinstance(message, TaskStartedMessage):
            return self._task_event("started", message)
        if isinstance(message, TaskProgressMessage):
            return self._task_event("progress", message)
        if isinstance(message, TaskUpdatedMessage):
            return self._task_event("updated", message)
        if isinstance(message, TaskNotificationMessage):
            return self._task_event("notification", message)
        if isinstance(message, HookEventMessage):
            return self._hook_event(message)
        if isinstance(message, MirrorErrorMessage):
            return self._mirror_error(message)

        if isinstance(message, SystemMessage):
            return self._system_message(message)
        if isinstance(message, AssistantMessage):
            return self._assistant_message(message)
        if isinstance(message, UserMessage):
            return self._user_message(message)
        if isinstance(message, StreamEvent):
            return self._stream_event(message)
        if isinstance(message, RateLimitEvent):
            return self._rate_limit(message)
        if isinstance(message, ResultMessage):
            return self._result(message)
        if isinstance(message, ConversationResetMessage):
            # Not in the spec's taxonomy — present in the SDK's Message
            # union, so it can arrive. The engine reset the conversation
            # underneath us, which is worth showing rather than dropping.
            return [
                Event(
                    "systemEvent",
                    {
                        "subtype": "conversation_reset",
                        "data": {
                            "new_conversation_id": getattr(
                                message, "new_conversation_id", None
                            )
                        },
                    },
                )
            ]

        logger.warning(
            "Unknown SDK message type %s; routed to the generic channel",
            type(message).__name__,
        )
        return [
            Event(
                "systemEvent",
                {"subtype": "unknown_message", "data": {"type": type(message).__name__}},
            )
        ]

    # ------------------------------------------------------------------
    # System messages
    # ------------------------------------------------------------------

    def _system_message(self, message: Any) -> list[Event]:
        subtype = getattr(message, "subtype", "") or ""
        data = getattr(message, "data", None) or {}

        if subtype == "init":
            # A CLI-owned dict, not a typed SDK object: read with .get()
            # and keep the original under `raw` for the debug view.
            self.session_id = data.get("session_id") or self.session_id
            return [
                Event(
                    "sessionStarted",
                    {
                        "session_id": data.get("session_id"),
                        "model": data.get("model"),
                        "cwd": data.get("cwd"),
                        "tools": data.get("tools") or [],
                        "mcp_servers": data.get("mcp_servers") or [],
                        "slash_commands": data.get("slash_commands") or [],
                        "permission_mode": data.get("permissionMode")
                        or data.get("permission_mode"),
                        "raw": data,
                    },
                )
            ]

        if subtype == "compact_boundary":
            # There is no CompactBoundary class in the SDK; the subtype
            # falls through to a generic SystemMessage, so the payload is
            # untyped and read defensively. The CLI nests it under
            # compact_metadata; older shapes put it at the top level.
            meta = data.get("compact_metadata") or data
            return [
                Event(
                    "compactionEvent",
                    {
                        "stage": "compact_boundary",
                        "pre_tokens": meta.get("pre_tokens"),
                        "post_tokens": meta.get("post_tokens"),
                        "trigger": meta.get("trigger"),
                        "raw": data,
                    },
                )
            ]

        if subtype == "status":
            events = self._status_event(data)
            if events is not None:
                return events

        if subtype == "background_tasks_changed":
            tasks = _background_tasks(data.get("tasks"))
            if tasks is not None:
                return [Event("backgroundTasks", {"tasks": tasks}, turn_scoped=False)]

        logger.debug("Generic system message subtype=%s", subtype)
        return [Event("systemEvent", {"subtype": subtype, "data": data})]

    def _status_event(self, data: dict[str, Any]) -> list[Event] | None:
        """A ``status`` frame, when it is about compaction.

        The CLI's own status channel, and the only *live* report of a
        compaction the stream carries. Its shape (read from the binary's
        schema for the SDK output union, not from a capture)::

            {subtype: "status", status: "compacting" | "requesting" | null,
             permissionMode?, compact_result?: "success" | "failed",
             compact_error?}

        Two frames per compaction: ``status="compacting"`` when it starts,
        and ``status=null`` carrying ``compact_result`` when it ends.

        Both matter, for reasons the ``PreCompact`` hook cannot cover:

        - **The start is the honest one.** The hook fires for the CLI's
          *speculative* background compaction too — precomputed well ahead
          of the threshold, with the same ``trigger="auto"``, and often
          discarded without ever compacting anything. This frame is emitted
          only when the session is actually waiting.
        - **There is no other report of failure.** A compaction that fails
          emits no ``compact_boundary``, so a UI holding an indicator until
          the boundary retracts it would hold it forever.

        Every other status — ``requesting``, a bare ``permissionMode``
        change — is not ours, and returning ``None`` sends it down the
        generic channel unchanged.
        """
        status = data.get("status")
        result = data.get("compact_result")
        if status == "compacting":
            return [
                Event(
                    "compactionEvent",
                    {"stage": "compaction_started", "raw": data},
                )
            ]
        if result in ("success", "failed"):
            return [
                Event(
                    "compactionEvent",
                    {
                        "stage": "compaction_ended",
                        "result": result,
                        # Gated behind an internal check on the CLI side, so
                        # a failure can arrive with no error text at all.
                        "error": data.get("compact_error"),
                        "raw": data,
                    },
                )
            ]
        return None

    def _hook_event(self, message: Any) -> list[Event]:
        data = getattr(message, "data", None) or {}
        return [
            Event(
                "hookEvent",
                {
                    "phase": getattr(message, "subtype", None),
                    "hook_event_name": getattr(message, "hook_event_name", None)
                    or data.get("hook_event_name"),
                    "tool_name": data.get("tool_name"),
                    "outcome": data.get("outcome"),
                    "exit_code": data.get("exit_code"),
                    "raw": data,
                },
            )
        ]

    def _mirror_error(self, message: Any) -> list[Event]:
        """A ``SessionStore.append`` batch failed: the mirror has a gap.

        Non-fatal — the turn continues, and the engine's own transcript is
        unaffected. The service folds this into its ``EngineHealth``
        record before broadcasting, which is why the payload is partial
        and the event is not turn-scoped.
        """
        self.stats.mirror_gap = True
        key = getattr(message, "key", None)
        logger.warning(
            "Mirrored transcript gap for request %s: %s",
            self.request_id,
            getattr(message, "error", ""),
        )
        return [
            Event(
                "engineHealth",
                {
                    "mirror_gap": True,
                    "error": getattr(message, "error", ""),
                    "key": list(key) if isinstance(key, (list, tuple)) else key,
                },
                turn_scoped=False,
            )
        ]

    def _task_event(self, kind: str, message: Any) -> list[Event]:
        """One of the four ``Task*Message`` types → ``subagentEvent``."""
        from claude_agent_sdk import TERMINAL_TASK_STATUSES

        data = getattr(message, "data", None) or {}
        patch = getattr(message, "patch", None) or {}
        # `updated` carries its status inside the patch; the dataclass
        # hoists it to .status but only when present in the patch.
        status = getattr(message, "status", None) or patch.get("status")
        usage = getattr(message, "usage", None)
        payload = {
            "type": kind,
            "task_id": getattr(message, "task_id", None),
            # A task's agent_id is the transcript key; the CLI
            # reports it in the payload rather than the dataclass.
            "agent_id": data.get("agent_id") or patch.get("agent_id"),
            "tool_use_id": getattr(message, "tool_use_id", None),
            "description": getattr(message, "description", None)
            or patch.get("description")
            or "",
            "task_type": getattr(message, "task_type", None),
            # Two different "types" ride on these messages and only one of
            # them names the agent. `task_type` is the *transport* kind —
            # "local_agent", "local_bash" — which is what
            # `_NON_SUBAGENT_TASK_TYPES` filters on and is identical on every
            # subagent row. The agent's own kind ("Explore", "general-purpose")
            # arrives as `subagent_type`, which the SDK dataclasses do not
            # hoist, so it has to be read off the raw payload. Captured from a
            # headless CLI run on 2026-08-25: `task_started` carried
            # `{"task_type": "local_agent", "subagent_type": "Explore"}`.
            "subagent_type": data.get("subagent_type") or patch.get("subagent_type"),
            # What the subagent was asked, verbatim. Only `task_started` sends
            # it and the SDK dataclass does not hoist it either. Captured from
            # a headless CLI run on 2026-11-07; the tab draws it as the card
            # its feed answers (`seedPrompt` in subagent-tabs.js).
            "prompt": data.get("prompt"),
            "status": status,
            "last_tool_name": getattr(message, "last_tool_name", None),
            "usage": dict(usage) if usage else None,
            "summary": getattr(message, "summary", None),
            "output_file": getattr(message, "output_file", None),
            # A task can reach a terminal status via `updated`
            # with no `notification` at all — stop_task() reports
            # status="killed" that way — so the tab's activity LED
            # keys on this flag from either message.
            "terminal": bool(status) and status in TERMINAL_TASK_STATUSES,
        }
        if self._is_not_a_subagent(payload):
            return self._background_launch(kind, payload)
        self._record_subagent(payload)
        return [Event("subagentEvent", payload)]

    @staticmethod
    def _background_launch(kind: str, payload: dict[str, Any]) -> list[Event]:
        """Which tool call started a shell task — the one thing kept of it.

        A shell task is not a subagent and gets no row or tab, but the
        background-work chip needs to say *which command* is running, and the
        CLI's ``background_tasks_changed`` entries name a task without the
        call that started it. Only ``task_started`` carries that, as
        ``tool_use_id``, and the call's card is where the command is written
        down. The session folds this into the set and does not forward it
        (``session.py`` § ``_fold_session_state``).

        Only the start: every later message about the task is already known
        by the time it arrives, or (an orphan) is about a command that is not
        running.
        """
        task_id = payload.get("task_id")
        tool_use_id = payload.get("tool_use_id")
        if kind != "started" or not (
            isinstance(task_id, str)
            and task_id
            and isinstance(tool_use_id, str)
            and tool_use_id
        ):
            return []
        return [
            Event(
                "backgroundTaskStarted",
                {"task_id": task_id, "tool_use_id": tool_use_id},
                turn_scoped=False,
            )
        ]

    @staticmethod
    def _task_key(payload: dict[str, Any]) -> str | None:
        """The id a task is filed under, by ``_SUBAGENT_KEY_FIELDS`` precedence."""
        return next(
            (
                payload[name]
                for name in _SUBAGENT_KEY_FIELDS
                if isinstance(payload.get(name), str) and payload[name]
            ),
            None,
        )

    def _is_not_a_subagent(self, payload: dict[str, Any]) -> bool:
        """Whether this task is one of the kinds that is not a subagent.

        A slow `Bash` command is a task, and every event about it looks like a
        subagent's until you read ``task_type`` (see
        ``_NON_SUBAGENT_TASK_TYPES``). Dropping them here rather than in the
        browser keeps one rule in one place: the row in the turn, the tab in the
        strip, its status LED, the reconnect snapshot and the Context tab's
        subagent inventory all read what this method lets through.

        The id is remembered because only the first message carries the type —
        a bash task's `progress` and `notification` events say nothing about
        what they belong to, and a row created by one of those would be a
        subagent tab for half a shell command.

        The memory is the *session's*, not this turn's, for the reason in the
        class docstring: a backgrounded command's `notification` arrives after
        the turn that started it has ended.
        """
        key = self._task_key(payload)
        task_id = payload.get("task_id")
        if payload.get("task_type") in _NON_SUBAGENT_TASK_TYPES or (
            isinstance(task_id, str) and _SHELL_TASK_ID.fullmatch(task_id)
        ):
            if key is not None:
                self._non_subagent_tasks.add(key)
            return True
        return key is not None and key in self._non_subagent_tasks

    def _record_subagent(self, payload: dict[str, Any]) -> None:
        """Fold one ``subagentEvent`` payload into the turn's row for that task.

        The same accumulation the browser does in ``applySubagentEvent``, for
        the same reason and by the same rules: each of the four ``Task*``
        messages reports only the fields it knows about, so a later event must
        patch the row rather than replace it — an ``updated`` carrying just a
        status would otherwise blank the description the tab is labelled with.
        Only truthy values patch, and ``terminal`` latches once set: a task
        that ended stays ended even if a trailing message omits the status.

        ``description`` is the exception: the *first* one wins. The CLI
        overwrites it as the task runs — ``task_started`` names the task,
        then each ``task_progress`` replaces it with the current activity —
        so patching would leave a reconnecting browser headed with whatever
        the subagent happened to be doing when the socket came back. The
        activity is still reported, as ``last_tool_name``. Same rule as
        ``applySubagentEvent`` in webapp/src/chat-panel/blocks.js, because a
        row rebuilt from this snapshot and one folded from the live events
        must not disagree about what the subagent was asked.
        """
        key = self._task_key(payload)
        if key is None:
            return
        row = self._subagents.get(key)
        if row is None:
            row = {"key": key}
            self._subagents[key] = row
        for name in _SUBAGENT_FIELDS:
            value = payload.get(name)
            if value and not (name == "description" and row.get("description")):
                row[name] = value
        row.setdefault("description", "")
        if payload.get("terminal"):
            row["terminal"] = True
        else:
            row.setdefault("terminal", False)

    def _rate_limit(self, message: Any) -> list[Event]:
        info = getattr(message, "rate_limit_info", None)
        # Logged whole, because the modelled fields have turned out not to be
        # the whole story. A real record observed 2026-08-29 carried a window,
        # a reset time and an overage rejection with **no `utilization`**,
        # while the CLI's own `/usage` showed 37% for that same window — so
        # the CLI has a figure this event does not carry, and `raw` is the
        # only place a field we do not model could be hiding. One line at
        # debug per transition, which is rare by construction.
        #
        # `specs5/5-webapp/viewers-hud.md` § The Rate-Limit Channel Is An
        # Alarm, Not A Usage Panel.
        logger.debug("Rate-limit record from the CLI: %r", getattr(info, "raw", None))
        return [
            Event(
                "rateLimit",
                {
                    "status": getattr(info, "status", None),
                    "rate_limit_type": getattr(info, "rate_limit_type", None),
                    # Unix seconds, not ISO and not milliseconds.
                    "resets_at": getattr(info, "resets_at", None),
                    "utilization": getattr(info, "utilization", None),
                    "overage_status": getattr(info, "overage_status", None),
                    "overage_resets_at": getattr(info, "overage_resets_at", None),
                    "overage_disabled_reason": getattr(
                        info, "overage_disabled_reason", None
                    ),
                    # Sent by the CLI and **not modelled by the SDK**, so it
                    # is read off `raw` rather than the dataclass. Observed
                    # 2026-08-29 in a real payload; worth carrying because
                    # `overage_status` alone cannot tell "you have overage and
                    # are not on it" from "you are on it right now".
                    "is_using_overage": (getattr(info, "raw", None) or {}).get(
                        "isUsingOverage"
                    ),
                    "raw": getattr(info, "raw", None) or {},
                },
            )
        ]

    # ------------------------------------------------------------------
    # Assistant and user messages
    # ------------------------------------------------------------------

    def _assistant_message(self, message: Any) -> list[Event]:
        """A completed assistant message: finalise each of its blocks.

        Arrives after the partial stream for the same message, so blocks
        are matched back to the identities the partials already used —
        the browser must not render a second copy of text it animated.
        The completed content is authoritative: a dropped delta is
        corrected here rather than persisting as a hole.
        """
        from claude_agent_sdk import (
            ServerToolResultBlock,
            ServerToolUseBlock,
            TextBlock,
            ThinkingBlock,
            ToolResultBlock,
            ToolUseBlock,
        )

        scope = getattr(message, "parent_tool_use_id", None) or ""
        message_key = getattr(message, "message_id", None) or getattr(
            message, "uuid", None
        )
        events: list[Event] = []
        content = getattr(message, "content", None) or []
        offset = self._stream_offset(scope, message, len(content))

        for index, block in enumerate(content, start=offset):
            if isinstance(block, TextBlock):
                events.extend(
                    self._finalise_text_block(
                        scope, message_key, index, "text", block.text
                    )
                )
            elif isinstance(block, ThinkingBlock):
                events.extend(
                    self._finalise_text_block(
                        scope, message_key, index, "thinking", block.thinking
                    )
                )
            elif isinstance(block, ToolUseBlock):
                events.extend(self._tool_use(block.id, block.name, block.input, scope))
            elif isinstance(block, ServerToolUseBlock):
                # A tool the API ran server-side (web_search, advisor, …).
                # Same card, no permission gate, no MCP server.
                events.extend(
                    self._tool_use(
                        block.id, block.name, block.input, scope, server_tool=True
                    )
                )
            elif isinstance(block, ToolResultBlock):
                events.extend(
                    self._tool_result(
                        block.tool_use_id, block.content, bool(block.is_error)
                    )
                )
            elif isinstance(block, ServerToolResultBlock):
                events.extend(
                    self._tool_result(block.tool_use_id, block.content, False)
                )
            else:
                events.extend(self._unknown_block(scope, message_key, index, block))

        events.extend(self._note_usage(message))

        error = getattr(message, "error", None)
        if error:
            # An API-level failure the assistant message reports directly
            # (authentication_failed, billing_error, …). The result
            # message will also carry it, but the transcript should show
            # where in the turn it happened.
            events.append(
                Event(
                    "systemEvent",
                    {
                        "subtype": "assistant_error",
                        "data": {"error": error, "model": getattr(message, "model", None)},
                    },
                )
            )
        return events

    def _stream_offset(self, scope: str, message: Any, count: int) -> int:
        """The stream index of this AssistantMessage's first block.

        Zero for a message delivered whole. For one the CLI split per block
        — a ``[thinking, thinking]`` reply arrives as two single-block
        messages sharing one id — it is the number of blocks already
        delivered under that id. Without it every piece finalised at index
        0: the second thinking block's text was written into the first one
        as well, and the transcript showed the same thinking twice.
        """
        message_key = getattr(message, "message_id", None) or ""
        uuid = getattr(message, "uuid", None)
        if not message_key:
            return 0
        if uuid and uuid in self._delivery_offset:
            return self._delivery_offset[uuid]
        key = (scope, message_key)
        offset = self._delivered_blocks.get(key, 0)
        self._delivered_blocks[key] = offset + count
        if uuid:
            self._delivery_offset[uuid] = offset
        return offset

    def _note_usage(self, message: Any) -> list[Event]:
        """A completed assistant message's token counters → ``turnUsage``.

        This is the whole live counter. The CLI reports usage per finished
        assistant message and nowhere else — partial stream events carry
        content, not counters — so the browser's figure steps up once per
        message rather than ticking per token: several times on an agentic
        turn, once on a one-shot answer. Saying "so far" beside it is the
        renderer's job (``webapp/src/chat-panel/block-render.js``); getting
        it out of the SDK at all is this method's.

        Subagent messages are counted with the rest. They carry a
        ``parent_tool_use_id`` and often a cheaper model, and they are what
        makes a delegating turn expensive — a counter that skipped them
        would sit still through the most costly part of the turn. Keying on
        the model rather than on the scope is what lets the browser show
        which one did the work.

        No event when the message reports nothing usable: the payload is
        the running total, so pushing an unchanged one would repaint the
        counter to say the same thing.
        """
        usage = getattr(message, "usage", None)
        if not isinstance(usage, dict):
            return []
        # An id the pump could see twice — a message re-delivered by a
        # reconnecting SDK client — must not be counted twice. Without an
        # id there is nothing to dedupe on, and under-counting a turn is
        # worse than the double it protects against, so it is counted.
        message_key = getattr(message, "message_id", None) or getattr(
            message, "uuid", None
        )
        if message_key:
            if message_key in self._usage_counted:
                return []
            self._usage_counted.add(message_key)
        deltas: dict[str, int] = {}
        for name in _USAGE_COUNTERS:
            value = usage.get(name)
            # `bool` is an `int` in Python and a counter of True is a bug
            # upstream, not one token.
            if isinstance(value, bool) or not isinstance(value, int | float):
                continue
            if value <= 0:
                continue
            deltas[name] = int(value)
        if not deltas:
            return []
        model = str(getattr(message, "model", None) or "unknown")
        counters = self._usage.setdefault(model, {})
        for name, value in deltas.items():
            counters[name] = counters.get(name, 0) + value
        return [Event("turnUsage", {"turn_model_usage": self.turn_usage()})]

    def _user_message(self, message: Any) -> list[Event]:
        """Tool results, plus the replay of the user's own message.

        ``--replay-user-messages`` (the mandatory partner of file
        checkpointing) echoes each user message back with the ID that
        ``rewind_files()`` takes. That echo must not be rendered — the
        browser drew the user's message before the turn started.
        """
        from claude_agent_sdk import ToolResultBlock

        origin = getattr(message, "origin", None) or {}
        content = getattr(message, "content", None)

        if isinstance(content, str) or (origin or {}).get("kind") == "human":
            self._capture_user_message_id(message)
            return []

        events: list[Event] = []
        for block in content or []:
            if isinstance(block, ToolResultBlock):
                events.extend(
                    self._tool_result(
                        block.tool_use_id, block.content, bool(block.is_error)
                    )
                )
            else:
                # A non-result block in a user message is the replay of a
                # multimodal user turn (text plus images). Not rendered,
                # but its ID is the rewind checkpoint.
                self._capture_user_message_id(message)
        return events

    def _capture_user_message_id(self, message: Any) -> None:
        """Remember the first replayed user-message ID of the turn."""
        if self.user_message_id is None:
            uuid = getattr(message, "uuid", None)
            if uuid:
                self.user_message_id = uuid

    # ------------------------------------------------------------------
    # Streaming partials
    # ------------------------------------------------------------------

    def _stream_event(self, message: Any) -> list[Event]:
        """Token-level deltas → cumulative per-block chunks."""
        event = getattr(message, "event", None) or {}
        event_type = event.get("type")
        scope = getattr(message, "parent_tool_use_id", None) or ""

        if event_type == "message_start":
            msg_id = ((event.get("message") or {}).get("id")) or ""
            self._streaming_message[scope] = msg_id
            return []

        if event_type == "content_block_start":
            index = event.get("index")
            kind = ((event.get("content_block") or {}).get("type")) or "text"
            if index is None:
                return []
            if _stream_kind(kind) == "tool":
                # A tool call gets no block here. Its block identity is the
                # SDK's `tool_use_id`, assigned by `_tool_use` when the
                # completed assistant message arrives with the card, and a
                # `{request_id}:b{n}` opened now could never become that
                # block — it would sit in `_blocks` for the rest of the turn
                # holding `tool: None`.
                #
                # Which is invisible live (a block with no card emits no
                # chunk, so nothing is ever pushed for it) and visible on
                # reconnect, where `rendered_blocks()` replays the whole map:
                # the browser drew one headless, nameless, permanently
                # pending card in front of every real tool card on the turn.
                # Opening it bought the arrival-order slot for a card that
                # never claimed it.
                return []
            # Opening the block here (rather than on first delta) is what
            # makes an empty text block appear in arrival order.
            self._partial_block(scope, index, _stream_kind(kind))
            return []

        if event_type == "content_block_delta":
            index = event.get("index")
            delta = event.get("delta") or {}
            text = delta.get("text") or delta.get("thinking") or ""
            if index is None or not text:
                # input_json_delta streams a tool's arguments; the card
                # is emitted with the complete input from the assistant
                # message, so partial JSON has nowhere useful to go.
                return []
            kind = "thinking" if delta.get("type") == "thinking_delta" else "text"
            block = self._partial_block(scope, index, kind)
            block.content += text
            return [self._chunk_event(block)]

        if event_type == "content_block_stop":
            index = event.get("index")
            if index is None:
                return []
            key = (scope, self._streaming_message.get(scope, ""), index)
            block_id = self._partial_blocks.get(key)
            if block_id is None:
                return []
            block = self._blocks[block_id]
            if block.done:
                return []
            block.done = True
            return [self._chunk_event(block)]

        # message_delta / message_stop / anything new: protocol framing
        # with no transcript meaning.
        return []

    def _partial_block(self, scope: str, index: int, kind: str) -> _Block:
        """Find or open the block for a streaming ``(scope, index)``."""
        key = (scope, self._streaming_message.get(scope, ""), index)
        block_id = self._partial_blocks.get(key)
        if block_id is None:
            block = self._open_block(kind, scope)
            self._partial_blocks[key] = block.block_id
            return block
        return self._blocks[block_id]

    # ------------------------------------------------------------------
    # Block finalisation
    # ------------------------------------------------------------------

    def _finalise_text_block(
        self,
        scope: str,
        message_key: str | None,
        index: int,
        kind: str,
        content: str,
    ) -> list[Event]:
        key = (scope, message_key or self._streaming_message.get(scope, ""), index)
        block_id = self._partial_blocks.get(key)
        if block_id is None:
            # No partials for this block — either streaming is off or the
            # block never produced a delta. Open it now.
            block = self._open_block(kind, scope)
            self._partial_blocks[key] = block.block_id
        else:
            block = self._blocks[block_id]

        already_final = block.done and block.content == content
        block.content = content
        block.done = True
        if already_final:
            return []
        return [self._chunk_event(block)]

    def _unknown_block(
        self, scope: str, message_key: str | None, index: int, block: Any
    ) -> list[Event]:
        """Render a block kind this build does not know about.

        Shown, not styled, and never silent: an SDK that grows a seventh
        block type should degrade to a visible JSON blob rather than
        losing part of the assistant's answer.
        """
        kind_name = type(block).__name__
        logger.warning("Unknown assistant content block %s; rendering generically", kind_name)
        try:
            body = json.dumps(_block_fields(block), indent=2, default=str)
        except Exception:
            body = repr(block)
        return self._finalise_text_block(
            scope,
            message_key,
            index,
            "text",
            f"```json\n// unrecognised content block: {kind_name}\n{body}\n```",
        )

    def _open_block(self, kind: str, agent_id: str | None = None) -> _Block:
        """Assign a new block identity: ``{request_id}:b{n}``."""
        block = _Block(
            block_id=f"{self.request_id}:b{self._block_counter}",
            kind=kind,
            agent_id=agent_id or None,
        )
        self._block_counter += 1
        self._blocks[block.block_id] = block
        return block

    def _chunk_event(self, block: _Block) -> Event:
        block.seq += 1
        name = "thinkingChunk" if block.kind == "thinking" else "streamChunk"
        return Event(
            name,
            {
                "block_id": block.block_id,
                "seq": block.seq,
                "content": block.content,
                "done": block.done,
                # Which scope said this. Null for the main conversation; a
                # `Task` call's id when a subagent is speaking, which is what
                # routes the text under its row and into its tab.
                "agent_id": block.agent_id,
            },
        )

    # ------------------------------------------------------------------
    # Tool cards
    # ------------------------------------------------------------------

    def _tool_use(
        self,
        tool_use_id: str,
        name: str,
        tool_input: dict[str, Any],
        scope: str,
        *,
        server_tool: bool = False,
    ) -> list[Event]:
        if tool_use_id in self._tools:
            # The same assistant message can be re-delivered; one card per
            # call, keyed by the SDK's own id.
            return []
        self._tools[tool_use_id] = _ToolCall(
            tool_use_id=tool_use_id,
            name=name,
            input=tool_input or {},
            started_at=self._clock(),
            agent_id=scope or None,
        )
        self.stats.tool_calls += 1
        card = {
            "tool_use_id": tool_use_id,
            "name": name,
            "server": mcp_server_name(name),
            # No `input_summary`. The header's one-liner is rendered from
            # `input` in the browser, where repo paths can be shortened
            # (`specs5/next.md` § C3) — a second, pre-joined copy of the
            # same dict would only be the version that could not be.
            "input": tool_input or {},
            "status": "pending",
            # When the call was made, ISO 8601 UTC. The only fact on a
            # *pending* card that says anything about time: `duration_ms`
            # arrives with the result, so until then a call that has hung and
            # a call that answered in 30ms render identically, which is the
            # gap this closes. Set here rather than on `_ToolCall` because
            # the card is what crosses the wire, and read from the wall clock
            # rather than `started_at` because that one is monotonic — a
            # process-local number no browser can turn into a time of day.
            "invoked_at": _iso_utc(self._wall_clock()),
            # True when the permission layer showed a dialog for this call.
            # Usually set by note_permission_prompt after the card exists;
            # true here when the control request beat the message carrying it.
            "gated": tool_use_id in self._gated,
            "agent_id": scope or None,
            "server_tool": server_tool,
        }
        # Tool cards use the SDK's tool_use_id as their block identity,
        # because the result references it — no correlation table needed
        # on either side.
        self._blocks[tool_use_id] = _Block(
            block_id=tool_use_id,
            kind="tool",
            done=False,
            tool=card,
            agent_id=scope or None,
        )
        return [Event("toolUse", card)]

    def _tool_result(
        self, tool_use_id: str, content: Any, is_error: bool
    ) -> list[Event]:
        call = self._tools.get(tool_use_id)
        if call is not None:
            if call.resolved:
                return []
            call.resolved = True
            duration_ms = int((self._clock() - call.started_at) * 1000)
        else:
            # A result for a call we never saw. Emit it anyway — the
            # browser can attach it by id — but say so, because it means
            # the pump missed an assistant message.
            logger.warning(
                "Tool result for unknown tool_use_id %s in request %s",
                tool_use_id,
                self.request_id,
            )
            duration_ms = 0

        text = flatten_tool_result(content)
        preview, truncated = truncate_tool_result(text)
        files = _files_modified(call, is_error)
        for path in files:
            if path not in self.stats.files_modified:
                self.stats.files_modified.append(path)

        payload = {
            "tool_use_id": tool_use_id,
            "status": "error" if is_error else "ok",
            "preview": preview,
            "truncated": truncated,
            "full_bytes": len(text.encode("utf-8")),
            "duration_ms": duration_ms,
            "files_modified": files,
        }
        images = self._result_images.get(tool_use_id)
        if images:
            # Only when there are some, as on a restored card.
            payload["image_refs"] = list(images)

        block = self._blocks.get(tool_use_id)
        if block is not None:
            block.done = True
            if block.tool is not None:
                # So a client that reconnects after the result renders the
                # card resolved rather than stuck on "pending".
                block.tool = {**block.tool, "status": payload["status"], "result": payload}

        return [Event("toolResult", payload)]

    # ------------------------------------------------------------------
    # Result
    # ------------------------------------------------------------------

    def _result(self, message: Any) -> list[Event]:
        """``ResultMessage`` → ``streamComplete``: the turn footer."""
        self.complete = True
        self.session_id = getattr(message, "session_id", None) or self.session_id
        terminal_reason = getattr(message, "terminal_reason", None)
        cancelled = self.cancelled or (terminal_reason in CANCELLED_TERMINAL_REASONS)

        model_usage = getattr(message, "model_usage", None)
        result: dict[str, Any] = {
            "session_id": self.session_id,
            "response": self.response_text() or (getattr(message, "result", None) or ""),
            "subtype": getattr(message, "subtype", None),
            "terminal_reason": terminal_reason,
            "is_error": bool(getattr(message, "is_error", False)),
            "num_turns": getattr(message, "num_turns", 0),
            "duration_ms": getattr(message, "duration_ms", 0),
            "duration_api_ms": getattr(message, "duration_api_ms", 0),
            # Per-turn, unlike the two fields below — and main-agent-loop
            # only, so it excludes the subagents that make a turn expensive.
            "usage": getattr(message, "usage", None),
            # Per-model, camelCase keys, passed through as the SDK gives
            # them: a turn that used a subagent on a cheaper model reports
            # both models here. **Cumulative across the session**, not this
            # turn's — the CLI's own schema says so, and
            # `EngineSession._price_for` adds the per-turn difference beside
            # it rather than reinterpreting this field.
            "model_usage": {k: dict(v) for k, v in (model_usage or {}).items()} or None,
            # Also cumulative: the session's running estimate, not this
            # turn's cost. See aic_dc.claude_code.cost.
            "total_cost_usd": getattr(message, "total_cost_usd", None),
            "tool_calls": self.stats.tool_calls,
            "permission_prompts": self.stats.permission_prompts,
            "files_modified": list(self.stats.files_modified),
            "cancelled": cancelled,
            "mirror_gap": self.stats.mirror_gap,
            # Ours, not the SDK's: the ID rewind_files() takes, so the UI
            # can offer undo on this turn's user message.
            "user_message_id": self.user_message_id,
        }
        for name in ("permission_denials", "deferred_tool_use", "api_error_status", "errors"):
            value = getattr(message, name, None)
            if value:
                result[name] = _plain(value)
        if result.get("deferred_tool_use"):
            # Only a PreToolUse hook returning "defer" produces this, and
            # none of AIC-DC's does, so it means a hook started making
            # decisions that are not its to make.
            logger.warning(
                "Result carries deferred_tool_use; a hook returned a permission "
                "decision, which shadows can_use_tool"
            )
        return [Event("streamComplete", result)]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _iso_utc(epoch_seconds: float) -> str:
    """Epoch seconds → ISO 8601 UTC, or ``""`` for a clock that answered junk.

    UTC with an explicit offset rather than a naive local string, because the
    reader may not be on this machine — a collaborating browser two timezones
    away renders the offset into its own local time, and a naive string would
    have it reading a stall that had not happened yet.

    ISO rather than epoch milliseconds because it is what the rest of this
    system puts on the wire for a point in time (the transcript's own
    ``timestamp``, ``expires_at`` on a permission request), and one convention
    means one parser on the browser side.
    """
    try:
        return datetime.fromtimestamp(epoch_seconds, tz=timezone.utc).isoformat()
    except (OverflowError, OSError, ValueError):
        # An injected or broken clock. The card is worth more without a time
        # than it is with a wrong one, and the browser already treats an
        # absent `invoked_at` as "no time to show".
        logger.warning("Unusable wall-clock reading for a tool card: %r", epoch_seconds)
        return ""


def _background_tasks(raw: Any) -> list[dict[str, Any]] | None:
    """The entries of a ``background_tasks_changed`` snapshot, or None.

    The CLI sends the whole set of work running in the background every time
    it changes, ending with ``[]``. Measured on 2026-12-18 against CLI 2.1.325
    (``scripts/probe_background_tasks.py``, ``scripts/probe_monitor_wake.py``):

    - a ``Monitor`` and a ``run_in_background`` Bash command are both
      ``task_type="local_bash"``, and nothing in the entry tells them apart;
    - a background subagent is ``local_agent`` and adds ``subagent_type``;
    - a subagent's own foreground Bash is *not* listed, although it emits a
      ``task_started`` of its own.

    Entries also carry a ``run_id``, which nothing here reads, and a
    ``parent_task_id`` naming the subagent task that launched the work, absent
    when main did — kept, because a command a subagent started is written down
    in that subagent's tab rather than Main's. What no entry carries is the
    tool call that started the work; the session adds it
    (``backgroundTaskStarted``). A payload with no list returns None rather
    than ``[]``: an unreadable snapshot is not evidence that the work stopped.
    """
    if not isinstance(raw, list):
        return None

    def text(value: Any) -> str | None:
        return value if isinstance(value, str) and value else None

    tasks: list[dict[str, Any]] = []
    for entry in raw:
        if not isinstance(entry, dict) or text(entry.get("task_id")) is None:
            continue
        tasks.append(
            {
                "task_id": entry["task_id"],
                "task_type": text(entry.get("task_type")),
                "description": text(entry.get("description")),
                "subagent_type": text(entry.get("subagent_type")),
                "parent_task_id": text(entry.get("parent_task_id")),
            }
        )
    return tasks


def _stream_kind(content_block_type: str) -> str:
    """Map a streaming ``content_block.type`` to a rendered block kind."""
    if content_block_type == "thinking":
        return "thinking"
    if content_block_type in ("tool_use", "server_tool_use"):
        return "tool"
    return "text"


def mcp_server_name(tool_name: str) -> str | None:
    """Extract the MCP server from an ``mcp__<server>__<tool>`` name."""
    if not tool_name.startswith("mcp__"):
        return None
    parts = tool_name.split("__")
    return parts[1] if len(parts) >= 3 else None


def summarise_tool_input(tool_input: dict[str, Any] | None) -> str:
    """One-line, length-capped rendering of a tool's input.

    The permission layer's, not the tool card's — ``summarise_request``
    falls back to this for a dialog headline when the call is not a write,
    an exec or a plan, and ``build_command_payload`` when an execution call
    carries no ``command`` key. Both need a sentence before a browser is in
    the picture, which is why this stays server-side.

    The tool card header used to be built here too and is not any more
    (``specs5/next.md`` § C3): that one wants repo-relative paths, the rule
    for shortening them lives in the browser, and the card ships its whole
    ``input`` regardless. Nothing renders both strings, so they are free to
    differ — do not re-point the card at this function to save a copy.
    """
    if not tool_input:
        return ""
    parts = []
    for key, value in tool_input.items():
        rendered = value if isinstance(value, str) else json.dumps(value, default=str)
        parts.append(f"{key}={rendered}")
    summary = " ".join(" ".join(str(p).split()) for p in parts)
    if len(summary) > TOOL_INPUT_SUMMARY_CHARS:
        return summary[: TOOL_INPUT_SUMMARY_CHARS - 1] + "…"
    return summary


def truncate_tool_result(text: str) -> tuple[str, bool]:
    """Cap a tool result at the character or line limit, whichever first."""
    lines = text.splitlines()
    truncated = False
    if len(lines) > TOOL_RESULT_PREVIEW_LINES:
        text = "\n".join(lines[:TOOL_RESULT_PREVIEW_LINES])
        truncated = True
    if len(text) > TOOL_RESULT_PREVIEW_CHARS:
        text = text[:TOOL_RESULT_PREVIEW_CHARS]
        truncated = True
    return text, truncated


def flatten_tool_result(content: Any) -> str:
    """Flatten a tool result's content to text for previewing.

    Public because history rendering flattens the same shape read back off
    disk. Two implementations of this would show a user a different preview
    for a live result and for the same result reopened tomorrow.

    An image becomes ``[image]``, not its JSON. Dumped, a ``Read`` of a
    picture was a wall of base64 cut off at the preview limit, which shows
    nobody anything. The picture itself reaches the card by pointer
    (``history.tool_result_image_refs``).
    """
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(_flatten_part(item) for item in content)
    if isinstance(content, dict):
        return _flatten_part(content)
    return str(content)


def _flatten_part(item: Any) -> str:
    """One item of a tool result's content, as preview text."""
    if not isinstance(item, dict):
        return str(item)
    if item.get("type") == "image":
        return IMAGE_PLACEHOLDER
    return item.get("text") or json.dumps(item, default=str)


IMAGE_PLACEHOLDER = "[image]"
"""What an image in a tool result reads as in the card's text preview."""


def files_written_by(tool_name: str, tool_input: dict[str, Any] | None) -> list[str]:
    """Paths a tool call writes, deduced from the call's own input.

    The one home for the tool-name → path-key table, for **every** engine.
    History rendering has to attribute files the same way the live path
    does, and the narrow name is the honest one: this sees only the file
    tools, so a file changed by ``Bash`` or ``run_command`` is not in the
    answer (CC-18).

    Attribution from the *input* is itself a stopgap — the ``PostToolUse``
    hook reports what was actually written and supersedes this once it
    lands — but it must be the same stopgap in both directions.
    """
    keys = _FILE_WRITING_TOOLS.get(tool_name)
    if not keys or not tool_input:
        return []
    for key in keys:
        path = tool_input.get(key)
        if isinstance(path, str) and path:
            return [path]
    return []


def _files_modified(call: _ToolCall | None, is_error: bool) -> list[str]:
    """:func:`files_written_by` for a live call, which may have failed."""
    if call is None or is_error:
        return []
    return files_written_by(call.name, call.input)


def _block_fields(block: Any) -> dict[str, Any]:
    """Best-effort field dict for an unrecognised content block."""
    import dataclasses

    if dataclasses.is_dataclass(block):
        return dataclasses.asdict(block)
    if isinstance(block, dict):
        return block
    return {
        name: getattr(block, name)
        for name in dir(block)
        if not name.startswith("_") and not callable(getattr(block, name, None))
    }


def _plain(value: Any) -> Any:
    """Coerce an SDK dataclass into something JSON-serialisable."""
    import dataclasses

    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return dataclasses.asdict(value)
    if isinstance(value, list):
        return [_plain(v) for v in value]
    return value
