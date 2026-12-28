"""Tests for aic_dc.claude_code.hooks — conversion phase 4.

The hook is bookkeeping, and the properties worth pinning are the ones
that fail silently:

- **It never decides anything.** A ``PostToolUse`` hook that returns a
  ``permissionDecision`` shadows ``can_use_tool``, and the permission
  dialog then never appears again for the rest of the session — with no
  error anywhere. The empty return is the invariant. The ``Bash``
  ``PreToolUse`` hook is the exception (CC-25): it may answer ``ask``,
  which adds a dialog, and nothing else.
- **It never raises.** An exception in a hook is reported to the agent as
  a failure of a tool call that actually succeeded, so it retries a write
  that already landed.
- **It coalesces, and it can be forced to finish.** Eight writes in a turn
  must not mean eight whole-index rebuilds; and an agent that writes a
  file and immediately asks for the symbol map must not race itself.
- **It broadcasts, so the file tree follows the agent.** Without this the
  tree silently drifts from the disk for the rest of the session — the
  CLI's ``Write`` never passes through ``Repo``.

The other registration, ``PreCompact``, is one broadcast and the same two
invariants. It earns a hook because the stream's own ``compact_boundary``
arrives *after* the compaction pause, so it can only explain a stall the
user has already read as a hang.
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
import time

import pytest

from aic_dc.claude_code.hooks import (
    ACCEPT_EDITS_COMMANDS,
    CONSULT_TOOL_MATCHER,
    DEBOUNCE_SECONDS,
    PATH_KEYS,
    SHELL_TOOL_MATCHER,
    WRITE_TOOL_MATCHER,
    Reindexer,
    ask_for_file_commands,
    build_consultation_anchor_hook,
    build_hook_matchers,
    build_post_shell_hook,
    build_post_tool_use_hook,
    build_pre_compact_hook,
    extract_written_paths,
)
from aic_dc.claude_code.messages import Event


class FakeIndex:
    """Records the batches it is asked to re-index, and what it calls stale."""

    def __init__(self, error=None, indexed=None, stale=(), stale_error=None):
        self.batches: list[list[str]] = []
        self.error = error
        self._indexed = indexed
        self._stale = list(stale)
        self.stale_error = stale_error
        # Counted, not just recorded: the point of the flag is that the
        # sweep happens once per shell command, not once per flush.
        self.stale_calls = 0

    def reindex_files(self, paths):
        self.batches.append(list(paths))
        if self.error is not None:
            raise self.error
        return list(paths) if self._indexed is None else list(self._indexed)

    def find_stale_files(self):
        self.stale_calls += 1
        if self.stale_error is not None:
            raise self.stale_error
        return list(self._stale)


class FakeDocBuilder:
    """``note_file_written``, with the True/False contract the tally reads."""

    def __init__(self, interesting=(".md",)):
        self.calls: list[str] = []
        self.interesting = interesting

    def note_file_written(self, rel_path):
        self.calls.append(rel_path)
        return rel_path.endswith(tuple(self.interesting))


class Broadcasts:
    def __init__(self):
        self.events: list[Event] = []

    async def __call__(self, event):
        self.events.append(event)


def post_tool_use_input(path, tool_name="Write", key="file_path"):
    """The shape the CLI hands a ``PostToolUse`` callback."""
    return {
        "hook_event_name": "PostToolUse",
        "tool_name": tool_name,
        "tool_input": {key: path, "content": "x = 1\n"},
        "tool_response": {"filePath": path},
        "tool_use_id": "toolu_01",
    }


@pytest.fixture
def index():
    return FakeIndex()


@pytest.fixture
def docs():
    return FakeDocBuilder()


@pytest.fixture
def broadcasts():
    return Broadcasts()


@pytest.fixture
def reindexer(tmp_path, index, docs, broadcasts):
    return Reindexer(
        symbol_index=lambda: index,
        doc_builder=docs,
        broadcast=broadcasts,
        repo_root=tmp_path,
        debounce=0.01,
    )


# ---------------------------------------------------------------------------
# The invariant
# ---------------------------------------------------------------------------


class TestItDecidesNothing:
    async def test_the_hook_returns_an_empty_dict(self, reindexer, tmp_path):
        """Anything else can shadow `can_use_tool` and ungate the session."""
        hook = build_post_tool_use_hook(reindexer)
        answer = await hook(
            post_tool_use_input(str(tmp_path / "a.py")), "toolu_01", {"signal": None}
        )
        assert answer == {}

    async def test_no_control_field_appears_on_any_path(
        self, reindexer, tmp_path, caplog
    ):
        """Including the failure paths, which is where one would sneak in."""
        hook = build_post_tool_use_hook(reindexer)
        cases = [
            post_tool_use_input(str(tmp_path / "a.py")),
            post_tool_use_input("/elsewhere/a.py"),
            {"tool_name": "Write", "tool_input": {}},
            {"tool_name": "Write"},
            {},
            None,
        ]
        for case in cases:
            assert await hook(case, "toolu_01", {"signal": None}) == {}

    def test_bash_is_not_treated_as_a_write_tool(self):
        """It is matched (CC-18), but never by the path-reading hook:
        `PostToolUse` gives us a command, not the files it touched."""
        assert WRITE_TOOL_MATCHER == "Write|Edit|MultiEdit|NotebookEdit"
        assert "Bash" not in WRITE_TOOL_MATCHER
        assert SHELL_TOOL_MATCHER == "Bash"

    def test_the_matcher_mapping_subscribes_to_three_events(self, reindexer):
        matchers = build_hook_matchers(reindexer)
        assert sorted(matchers) == ["PostToolUse", "PreCompact", "PreToolUse"]
        assert matchers["PostToolUse"][0].matcher == WRITE_TOOL_MATCHER
        assert len(matchers["PostToolUse"][0].hooks) == 1

    def test_the_write_and_shell_paths_register_separately(self, reindexer):
        """One alternation would give both tools the same hook, and the
        whole point is that they need different ones."""
        posts = build_hook_matchers(reindexer)["PostToolUse"]
        assert [m.matcher for m in posts] == [
            WRITE_TOOL_MATCHER,
            SHELL_TOOL_MATCHER,
        ]
        assert posts[0].hooks[0] is not posts[1].hooks[0]

    def test_precompact_registers_without_a_tool_matcher(self, reindexer):
        """The field filters on a tool name, and this event has none."""
        matcher = build_hook_matchers(reindexer)["PreCompact"][0]
        assert matcher.matcher is None
        assert len(matcher.hooks) == 1

    def test_pretooluse_watches_only_the_shell_without_a_consultant(self, reindexer):
        """The shadowing hazard is specifically PreToolUse's, so as few
        tools as possible reach it."""
        (matcher,) = build_hook_matchers(reindexer)["PreToolUse"]
        assert matcher.matcher == SHELL_TOOL_MATCHER
        assert matcher.hooks == [ask_for_file_commands]


class TestAcceptEditsStillAsksAboutTheShell:
    """CC-25 — the CLI runs these unasked in `acceptEdits`; we ask."""

    @staticmethod
    async def decision(command, mode="acceptEdits"):
        answer = await ask_for_file_commands(
            {
                "permission_mode": mode,
                "tool_name": "Bash",
                "tool_input": {"command": command},
                "tool_use_id": "toolu_01",
            },
            "toolu_01",
            {"signal": None},
        )
        if answer == {}:
            return None
        output = answer["hookSpecificOutput"]
        assert output["hookEventName"] == "PreToolUse"
        assert output["permissionDecisionReason"]
        return output["permissionDecision"]

    def test_the_list_is_the_documented_one(self):
        """The seven at code.claude.com/docs/en/permission-modes."""
        assert set(ACCEPT_EDITS_COMMANDS) == {
            "mkdir", "touch", "rm", "rmdir", "mv", "cp", "sed",
        }

    @pytest.mark.parametrize("name", ACCEPT_EDITS_COMMANDS)
    async def test_each_command_is_asked_about(self, name):
        assert await self.decision(f"{name} data") == "ask"

    @pytest.mark.parametrize(
        "command",
        [
            "rm -rf data",
            "LANG=C timeout 5 rm -rf data",
            "npm test && rm -rf data",
            "ls\nrm -rf data",
            "/bin/rm -rf data",
            # The shell removes quoting before it looks for the command.
            "\\rm -rf data",
            "r''m -rf data",
            'r"m" -rf data',
            "r\\m -rf data",
            "r\\\nm -rf data",
        ],
    )
    async def test_it_is_found_wherever_it_is_in_the_line(self, command):
        assert await self.decision(command) == "ask"

    @pytest.mark.parametrize(
        "command", ["ls -la", "npm test", "git status", "find data -delete", "farm it"]
    )
    async def test_other_commands_are_left_to_the_cli(self, command):
        """An `ask` outranks allow rules and the CLI's read-only commands,
        so asking here would prompt for `ls`. `find -delete` does open a
        dialog, by the CLI's own decision."""
        assert await self.decision(command) is None

    @pytest.mark.parametrize(
        "command",
        [
            "sed -n '1,40p' src/a.py",
            "sed -n '1,40p;60,$p' src/a.py",
            'sed -n "1,40p" src/a.py',
            "sed -n 12p a.py b-c.py",
            "grep -n x a.py | sed -n 1,40p",
            "sed -n 1,40p a.py 2>/dev/null; ls",
        ],
    )
    async def test_printing_lines_with_sed_is_not_asked_about(self, command):
        """It changes nothing, and it is how an agent reads part of a file."""
        assert await self.decision(command) is None

    @pytest.mark.parametrize(
        "command",
        [
            "sed -i s/a/b/ a.py",
            "sed -n -i 1,40p a.py",
            "sed -n 1,40p -i a.py",
            "sed -n 1,40p a.py -i",
            "sed -n 1,40p a.py '-i'",
            "sed -n 1,40p 'a;b' -i",
            "sed -n 1,40p a.py \\\n -i",
            "sed -n 1,40p *",
            "sed -n '1,40w b.py' a.py",
            'sed -n "$p" a.py',
            "sed -n 1,40p a.py > b.py",
            "sed -n 1,40p a.py &> b.py",
            "sed -n 1,40p a.py; rm a.py",
        ],
    )
    async def test_a_sed_that_could_write_is(self, command):
        assert await self.decision(command) == "ask"

    @pytest.mark.parametrize(
        "command",
        [
            "echo x > notes.txt",
            "echo x>notes.txt",
            "echo x >> notes.txt",
            "echo x >| notes.txt",
            "echo x &> notes.txt",
            "echo x >& notes.txt",
            "> notes.txt",
            "cat a.txt > notes.txt",
            "ls 2>/dev/null > notes.txt",
            "ls > notes.txt 2>&1",
            "ls 2> errors.txt",
            "npm test > out.log",
            "echo x > 'my notes.txt'",
            "ls\necho x > notes.txt",
            "echo x \\\n > notes.txt",
            # Not `/dev/null`, and not a descriptor.
            "echo x > /dev/null.txt",
            "echo x > /dev/null'x'",
            "echo x > /dev/null\\\nx",
            "echo x >&1x",
            # The quotes close before the redirect.
            "echo 'a' > notes.txt 'b'",
            "echo \"it's\" > notes.txt 'b'",
            "echo \\' > notes.txt \\'",
            'echo "\\"" > notes.txt "b"',
            # Quoting this does not follow, where a slip would hide one.
            "echo $'\\'' > notes.txt 'b'",
            "echo $$'\\' > notes.txt 'b'",
            "ls # it's\necho x > notes.txt # '",
            "cat <<A\nit's\nA\necho x > notes.txt 'b'",
            'echo "$(echo x > notes.txt)"',
            'echo "`echo x > notes.txt`"',
            "echo \"${x:-\"'\"}\" > notes.txt '",
            "echo 'open > notes.txt",
        ],
    )
    async def test_a_redirect_into_a_file_is_asked_about(self, command):
        """The CLI ran `echo x > notes.txt` unasked (next.md § C19)."""
        assert await self.decision(command) == "ask"

    @pytest.mark.parametrize(
        "command",
        [
            "ls 2>/dev/null",
            "ls > /dev/null 2>&1",
            "ls >/dev/null; pwd",
            "(ls 2>/dev/null)",
            "ls &>/dev/null",
            "ls 2>&1 | head",
            "echo x >&2",
            "ls 2>&-",
            "ls \\\n  2>/dev/null",
            "wc -l < notes.txt",
            "grep '>' notes.txt",
            'grep "a -> b" notes.txt',
            "grep -E '\\bfoo\\b.*=>' notes.txt",
            "grep \\> notes.txt",
            "git log --format='%an <%ae>' -n 5",
            'git log --format="$fmt <%ae>" 2>/dev/null',
            "awk '$1 > 3' notes.txt",
            "echo $(git rev-parse HEAD 2>/dev/null)",
        ],
    )
    async def test_a_redirect_that_opens_no_file_is_not(self, command):
        assert await self.decision(command) is None

    async def test_a_long_command_is_read_quickly(self):
        """The hook runs on the event loop, before every shell command."""
        started = time.perf_counter()
        for piece in ("a 'b' ", '"', "\\x", "$", "> /dev/null ", "sed -n 1p a "):
            await self.decision(piece * 20_000)
        assert time.perf_counter() - started < 5

    @pytest.mark.parametrize(
        "mode", ["default", "plan", "bypassPermissions", "dontAsk", "auto"]
    )
    async def test_the_other_modes_are_not_touched(self, mode):
        assert await self.decision("rm -rf data", mode=mode) is None
        assert await self.decision("echo x > notes.txt", mode=mode) is None

    async def test_an_unnamed_mode_is_asked_about(self):
        """The SDK types `permission_mode` as optional."""
        assert await self.decision("rm -rf data", mode=None) == "ask"
        assert await self.decision("ls", mode=None) is None

    @pytest.mark.parametrize(
        "payload",
        [
            None,
            {},
            {"permission_mode": "acceptEdits"},
            {"permission_mode": "acceptEdits", "tool_input": None},
            {"permission_mode": "acceptEdits", "tool_input": {"command": 7}},
        ],
    )
    async def test_an_unreadable_call_is_asked_about(self, payload):
        """Raising would let the command run."""
        answer = await ask_for_file_commands(payload, None, None)
        assert answer["hookSpecificOutput"]["permissionDecision"] == "ask"


class TestTheConsultationAnchorHook:
    """AG-28 — the consultation tools' registration, and the rules on it.

    It exists to copy down a `tool_use_id` that is visible nowhere else:
    an in-process MCP handler is called with its arguments and no context
    object, so without this the consultation cannot learn which tool card
    invoked it. Everything asserted here is about it staying *only* that.
    """

    class Recorder:
        def __init__(self):
            self.notes = []

        def note_tool_use(self, tool_name, tool_input, tool_use_id):
            self.notes.append((tool_name, tool_input, tool_use_id))

    def test_it_registers_only_when_a_bridge_is_passed(self, reindexer):
        bridge = self.Recorder()
        matchers = build_hook_matchers(reindexer, consultant_bridge=lambda: bridge)
        assert [m.matcher for m in matchers["PreToolUse"]] == [
            SHELL_TOOL_MATCHER,
            CONSULT_TOOL_MATCHER,
        ]

    def test_the_matcher_names_only_the_two_antigravity_tools(self):
        """Narrow on purpose: this is the event that can ungate a tool,
        and these two write files and bill a separate account."""
        assert CONSULT_TOOL_MATCHER.split("|") == [
            "mcp__aic-dc-antigravity__second_opinion",
            "mcp__aic-dc-antigravity__generate_image",
        ]
        for tool in ("Bash", "Write", "Edit", "Task", "mcp__aic-dc__symbol_map"):
            assert tool not in CONSULT_TOOL_MATCHER

    async def test_it_returns_an_empty_dict_on_every_path(self):
        """A `permissionDecision` here would shadow `can_use_tool` and
        the dialog for these two tools would never appear again."""
        bridge = self.Recorder()
        hook = build_consultation_anchor_hook(lambda: bridge)
        cases = [
            {
                "tool_name": "mcp__aic-dc-antigravity__second_opinion",
                "tool_input": {"question": "Well?"},
                "tool_use_id": "toolu_01",
            },
            {"tool_name": "mcp__aic-dc-antigravity__second_opinion"},
            {"tool_input": {"question": "Well?"}},
            {},
            None,
        ]
        for case in cases:
            assert await hook(case, "toolu_01", {"signal": None}) == {}

    async def test_it_returns_an_empty_dict_when_the_bridge_throws(self):
        def boom():
            raise RuntimeError("no consultant")

        hook = build_consultation_anchor_hook(boom)
        assert await hook({"tool_name": "x"}, "toolu_01", {"signal": None}) == {}

    async def test_it_returns_an_empty_dict_when_noting_throws(self, caplog):
        class Broken:
            def note_tool_use(self, *_):
                raise RuntimeError("staged nothing")

        hook = build_consultation_anchor_hook(lambda: Broken())
        with caplog.at_level(logging.WARNING):
            assert await hook({"tool_name": "x"}, "toolu_01", {}) == {}
        assert "could not note" in caplog.text.lower()

    async def test_it_passes_the_call_through_to_the_bridge(self):
        bridge = self.Recorder()
        hook = build_consultation_anchor_hook(lambda: bridge)
        await hook(
            {
                "tool_name": "mcp__aic-dc-antigravity__second_opinion",
                "tool_input": {"question": "Well?"},
                "tool_use_id": "toolu_01ABC",
            },
            "toolu_01ABC",
            {"signal": None},
        )
        assert bridge.notes == [
            (
                "mcp__aic-dc-antigravity__second_opinion",
                {"question": "Well?"},
                "toolu_01ABC",
            )
        ]

    async def test_the_payloads_id_wins_over_the_callback_argument(self):
        """`PreToolUseHookInput.tool_use_id` is required; the callback
        argument is typed optional, so it is the weaker source."""
        bridge = self.Recorder()
        hook = build_consultation_anchor_hook(lambda: bridge)
        await hook(
            {"tool_name": "t", "tool_input": {}, "tool_use_id": "toolu_PAYLOAD"},
            None,
            {},
        )
        assert bridge.notes[0][2] == "toolu_PAYLOAD"

    async def test_a_missing_bridge_is_not_an_error(self):
        """The bridge is absent whenever Antigravity is unconfigured, and
        it is read late, so `None` is an ordinary answer."""
        hook = build_consultation_anchor_hook(lambda: None)
        assert await hook({"tool_name": "t"}, "toolu_01", {}) == {}


class TestItNeverRaises:
    async def test_a_broken_broadcast_is_swallowed(self, reindexer, tmp_path, caplog):
        async def boom(event):
            raise RuntimeError("no clients")

        hook = build_post_tool_use_hook(reindexer, boom)
        with caplog.at_level(logging.WARNING):
            assert await hook(
                post_tool_use_input(str(tmp_path / "a.py")), None, None
            ) == {}
        assert "hook failed" in caplog.text

    async def test_a_failing_reindex_leaves_the_index_as_it_was(
        self, tmp_path, docs, caplog
    ):
        index = FakeIndex(error=RuntimeError("tree-sitter fell over"))
        reindexer = Reindexer(
            symbol_index=lambda: index, doc_builder=docs, repo_root=tmp_path
        )
        reindexer.note_writes([str(tmp_path / "a.py")])
        with caplog.at_level(logging.WARNING):
            await reindexer.flush()
        assert "re-index failed" in caplog.text
        # The doc half still ran: one subsystem's failure is not the other's.
        assert docs.calls == ["a.py"]


# ---------------------------------------------------------------------------
# Path extraction
# ---------------------------------------------------------------------------


class TestPathExtraction:
    def test_it_reads_both_path_keys(self):
        assert extract_written_paths({"file_path": "a.py"}) == ["a.py"]
        assert extract_written_paths({"notebook_path": "a.ipynb"}) == ["a.ipynb"]
        assert set(PATH_KEYS) == {"file_path", "notebook_path"}

    def test_an_unexpected_shape_yields_nothing(self):
        """A wire format we did not expect means re-index nothing, not raise."""
        assert extract_written_paths(None) == []
        assert extract_written_paths("a.py") == []
        assert extract_written_paths({}) == []
        assert extract_written_paths({"file_path": 7}) == []
        assert extract_written_paths({"file_path": ""}) == []

    def test_duplicates_are_dropped(self):
        both = {"file_path": "a.py", "notebook_path": "a.py"}
        assert extract_written_paths(both) == ["a.py"]

    async def test_an_absolute_path_becomes_repo_relative(
        self, reindexer, tmp_path, index
    ):
        """Every index is keyed on repo-relative paths, and so is the tree."""
        (tmp_path / "pkg").mkdir()
        reindexer.note_writes([str(tmp_path / "pkg" / "a.py")])
        await reindexer.flush()
        assert index.batches == [["pkg/a.py"]]

    async def test_a_write_outside_the_repo_is_dropped_quietly(
        self, reindexer, index, broadcasts, caplog
    ):
        """The agent is allowed to write to /tmp; there is just nothing of
        ours to update when it does."""
        with caplog.at_level(logging.DEBUG):
            assert reindexer.note_writes(["/tmp/scratch.py"]) == []
        await reindexer.flush()
        assert index.batches == []
        assert broadcasts.events == []


# ---------------------------------------------------------------------------
# Coalescing and flushing
# ---------------------------------------------------------------------------


class TestFreshness:
    async def test_a_burst_of_writes_becomes_one_rebuild(
        self, reindexer, tmp_path, index
    ):
        """Each re-index ends in two whole-index passes; eight of them for
        one multi-file edit is the thing the debounce exists to prevent."""
        for name in ("a.py", "b.py", "c.py"):
            reindexer.note_writes([str(tmp_path / name)])
        await reindexer.flush()
        assert index.batches == [["a.py", "b.py", "c.py"]]

    async def test_the_debounce_fires_on_its_own(self, reindexer, tmp_path, index):
        """A browser must see the tree refresh without a tool call."""
        reindexer.note_writes([str(tmp_path / "a.py")])
        for _ in range(200):
            if index.batches:
                break
            await asyncio.sleep(0.01)
        assert index.batches == [["a.py"]]

    async def test_flush_beats_the_debounce(self, tmp_path, index):
        """The tool must not wait out the timer, and must not double up."""
        reindexer = Reindexer(
            symbol_index=lambda: index, repo_root=tmp_path, debounce=30.0
        )
        reindexer.note_writes([str(tmp_path / "a.py")])
        await reindexer.flush()
        assert index.batches == [["a.py"]]
        # And the cancelled timer does not fire a second, empty rebuild.
        await asyncio.sleep(0.05)
        assert index.batches == [["a.py"]]

    async def test_flush_with_nothing_pending_is_a_no_op(self, reindexer, index):
        await reindexer.flush()
        assert index.batches == []

    async def test_flush_waits_for_a_rebuild_already_in_flight(self, tmp_path):
        """Otherwise a tool reads the index mid-rebuild and answers from it."""
        # threading, not asyncio, primitives: the rebuild runs in an
        # executor thread, and `asyncio.Event.set` from another thread does
        # not reliably wake the loop.
        started = threading.Event()
        release = threading.Event()
        finished: list[str] = []

        class SlowIndex:
            def reindex_files(self, paths):
                started.set()
                release.wait(5)
                finished.append("done")
                return list(paths)

        reindexer = Reindexer(
            symbol_index=lambda: SlowIndex(), repo_root=tmp_path, debounce=0.001
        )
        reindexer.note_writes([str(tmp_path / "a.py")])
        for _ in range(500):
            if started.is_set():
                break
            await asyncio.sleep(0.01)
        assert started.is_set()

        waiter = asyncio.ensure_future(reindexer.flush())
        await asyncio.sleep(0.05)
        assert not waiter.done()
        release.set()
        await waiter
        assert finished == ["done"]

    async def test_a_flush_does_not_abandon_the_batch_a_drain_is_holding(
        self, tmp_path
    ):
        """The drain takes its batch off the queue before it rebuilds, so a
        flush that cancelled it mid-rebuild would lose those files with no
        trace — and then report the index fresh."""
        release = threading.Event()
        seen: list[list[str]] = []

        class SlowIndex:
            def reindex_files(self, paths):
                seen.append(list(paths))
                release.wait(5)
                return list(paths)

        reindexer = Reindexer(
            symbol_index=lambda: SlowIndex(), repo_root=tmp_path, debounce=0.001
        )
        reindexer.note_writes([str(tmp_path / "a.py")])
        for _ in range(500):
            if seen:
                break
            await asyncio.sleep(0.01)

        waiter = asyncio.ensure_future(reindexer.flush())
        await asyncio.sleep(0.05)
        release.set()
        await waiter
        # The one file that was mid-rebuild is accounted for, exactly once.
        assert seen == [["a.py"]]
        assert reindexer.take_reindexed() == ["a.py"]

    async def test_the_debounced_path_survives_a_broken_drain(
        self, tmp_path, caplog
    ):
        """Nobody awaits the debounced drain, so nobody would see it raise:
        without a guard it becomes a stray "never retrieved" much later."""

        class BrokenDocs:
            def note_file_written(self, rel_path):
                raise RuntimeError("doc index fell over")

        reindexer = Reindexer(
            symbol_index=lambda: None,
            doc_builder=BrokenDocs(),
            repo_root=tmp_path,
            debounce=0.001,
        )
        with caplog.at_level(logging.WARNING):
            reindexer.note_writes([str(tmp_path / "a.py")])
            for _ in range(200):
                if "Debounced re-index failed" in caplog.text:
                    break
                await asyncio.sleep(0.01)
        assert "doc index fell over" in caplog.text
        # And the reindexer is still usable afterwards.
        await reindexer.flush()

    async def test_writes_landing_during_a_rebuild_are_not_lost(
        self, tmp_path, index
    ):
        """The second round is what catches them."""
        reindexer = Reindexer(
            symbol_index=lambda: index, repo_root=tmp_path, debounce=30.0
        )
        reindexer.note_writes([str(tmp_path / "a.py")])
        await reindexer.flush()
        reindexer.note_writes([str(tmp_path / "b.py")])
        await reindexer.flush()
        assert index.batches == [["a.py"], ["b.py"]]

    def test_a_queue_with_no_loop_survives_until_the_next_flush(
        self, tmp_path, index
    ):
        """`note_writes` off the loop cannot arm a timer; nothing is lost.

        Synchronous on purpose — the point is that there is no running loop
        when the write is noted, which is the case for a caller of our own
        rather than for the hook.
        """
        reindexer = Reindexer(symbol_index=lambda: index, repo_root=tmp_path)
        assert reindexer.note_writes([str(tmp_path / "a.py")]) == ["a.py"]
        assert index.batches == []
        asyncio.run(reindexer.flush())
        assert index.batches == [["a.py"]]

    def test_the_debounce_default_is_sub_second(self):
        """Long enough to coalesce an edit, short enough not to be felt."""
        assert 0 < DEBOUNCE_SECONDS < 1


# ---------------------------------------------------------------------------
# What it tells the rest of the system
# ---------------------------------------------------------------------------


class TestBroadcast:
    async def test_it_pushes_files_modified_session_wide(
        self, reindexer, tmp_path, broadcasts
    ):
        """The file tree is the same tree for every watching browser,
        including one that did not send this turn."""
        hook = build_post_tool_use_hook(reindexer, broadcasts)
        await hook(post_tool_use_input(str(tmp_path / "pkg.py")), None, None)
        assert [e.name for e in broadcasts.events] == ["filesModified"]
        event = broadcasts.events[0]
        assert event.payload == ["pkg.py"]
        assert event.turn_scoped is False

    async def test_nothing_is_pushed_for_a_write_we_cannot_place(
        self, reindexer, broadcasts
    ):
        hook = build_post_tool_use_hook(reindexer, broadcasts)
        await hook(post_tool_use_input("/elsewhere/a.py"), None, None)
        assert broadcasts.events == []

    async def test_a_notebook_edit_is_picked_up_too(
        self, reindexer, tmp_path, broadcasts
    ):
        hook = build_post_tool_use_hook(reindexer, broadcasts)
        await hook(
            post_tool_use_input(
                str(tmp_path / "nb.ipynb"),
                tool_name="NotebookEdit",
                key="notebook_path",
            ),
            None,
            None,
        )
        assert broadcasts.events[0].payload == ["nb.ipynb"]


# ---------------------------------------------------------------------------
# PreCompact — the pause the stream reports too late
# ---------------------------------------------------------------------------


class TestPreCompact:
    """Why this is a hook at all.

    The stream does announce compaction — ``compact_boundary``, which
    ``messages.py`` turns into ``compactionEvent`` — but it arrives when
    compaction has *finished*. On a long session that is tens of seconds
    after the silence began, so the only thing it can explain is a stall
    the user has already read as a hang. This fires before the pause.
    """

    def input_data(self, trigger="auto", **extra):
        """The shape the CLI hands a ``PreCompact`` callback."""
        return {
            "hook_event_name": "PreCompact",
            "session_id": "sess-1",
            "transcript_path": "/tmp/sess-1.jsonl",
            "trigger": trigger,
            "custom_instructions": None,
            **extra,
        }

    async def test_it_announces_the_compaction(self, broadcasts):
        hook = build_pre_compact_hook(broadcasts)
        assert await hook(self.input_data(), None, None) == {}
        event = broadcasts.events[0]
        assert event.name == "systemEvent"
        assert event.payload["subtype"] == "pre_compact"
        assert event.payload["data"]["trigger"] == "auto"

    async def test_it_stays_turn_scoped(self, broadcasts):
        """Not because it belongs to a turn — because of the arity.

        ``_broadcast`` dispatches a session-wide event as
        ``systemEvent(payload)`` and a turn-scoped one as
        ``systemEvent(request_id, payload)``. The shell's handler takes
        the pair, so a session-wide event here would arrive with the
        payload bound to ``requestId`` and never reach the toast.
        """
        hook = build_pre_compact_hook(broadcasts)
        await hook(self.input_data(), None, None)
        assert broadcasts.events[0].turn_scoped is True

    async def test_a_manual_compaction_says_so(self, broadcasts):
        """`/compact` rather than a full context window."""
        hook = build_pre_compact_hook(broadcasts)
        await hook(self.input_data(trigger="manual"), None, None)
        assert broadcasts.events[0].payload["data"]["trigger"] == "manual"

    async def test_custom_instructions_are_carried(self, broadcasts):
        hook = build_pre_compact_hook(broadcasts)
        await hook(
            self.input_data(custom_instructions="keep the API notes"), None, None
        )
        data = broadcasts.events[0].payload["data"]
        assert data["custom_instructions"] == "keep the API notes"

    async def test_an_unexpected_shape_still_announces_the_pause(self, broadcasts):
        """A missing trigger is no reason to leave the user with silence."""
        hook = build_pre_compact_hook(broadcasts)
        for case in ({}, {"hook_event_name": "PreCompact"}, None, "nonsense"):
            broadcasts.events.clear()
            assert await hook(case, None, None) == {}
            assert broadcasts.events[0].payload["subtype"] == "pre_compact"
            assert broadcasts.events[0].payload["data"]["trigger"] is None

    async def test_it_decides_nothing(self, broadcasts):
        """Observational like its neighbour, and for the same reason."""
        hook = build_pre_compact_hook(broadcasts)
        assert await hook(self.input_data(), None, None) == {}

    async def test_it_never_raises(self, caplog):
        async def boom(event):
            raise RuntimeError("no clients")

        hook = build_pre_compact_hook(boom)
        with caplog.at_level(logging.WARNING):
            assert await hook(self.input_data(), None, None) == {}
        assert "PreCompact" in caplog.text

    async def test_no_broadcast_is_not_a_failure(self):
        """Constructed without one in tests, and in a headless run."""
        hook = build_pre_compact_hook(None)
        assert await hook(self.input_data(), None, None) == {}


class TestReindexedTally:
    async def test_it_reports_what_was_actually_refreshed(
        self, tmp_path, docs
    ):
        """`files_reindexed` in the turn footer is the frontend's only
        evidence that the agent's edits reached the indexes."""
        index = FakeIndex(indexed=["a.py"])
        reindexer = Reindexer(
            symbol_index=lambda: index, doc_builder=docs, repo_root=tmp_path
        )
        reindexer.note_writes([
            str(tmp_path / "a.py"),
            str(tmp_path / "notes.md"),
            str(tmp_path / "data.bin"),
        ])
        await reindexer.flush()
        # a.py from the symbol index, notes.md from the doc builder, and
        # data.bin from neither — which is the point of asking them both.
        assert reindexer.take_reindexed() == ["a.py", "notes.md"]

    async def test_the_tally_is_taken_not_accumulated(
        self, reindexer, tmp_path
    ):
        """A list that grew across a session would re-claim old files."""
        reindexer.note_writes([str(tmp_path / "a.py")])
        await reindexer.flush()
        assert reindexer.take_reindexed() == ["a.py"]
        assert reindexer.take_reindexed() == []

    async def test_a_missing_index_still_lets_the_doc_half_run(
        self, tmp_path, docs
    ):
        """Startup order: writes can land before the symbol index exists."""
        reindexer = Reindexer(
            symbol_index=lambda: None, doc_builder=docs, repo_root=tmp_path
        )
        reindexer.note_writes([str(tmp_path / "notes.md")])
        await reindexer.flush()
        assert docs.calls == ["notes.md"]
        assert reindexer.take_reindexed() == ["notes.md"]


# ---------------------------------------------------------------------------
# Freshness after a shell command — CC-18
# ---------------------------------------------------------------------------


def post_shell_input(command="sed -i s/a/b/ a.py"):
    """The shape the CLI hands the hook for a `Bash` call.

    Note what it contains and the hook ignores: the command line. That
    is the input CC-18 rejected parsing, and it is present here so a
    future heuristic that starts reading it fails a test.
    """
    return {
        "hook_event_name": "PostToolUse",
        "tool_name": "Bash",
        "tool_input": {"command": command, "description": "edit a file"},
        "tool_response": {"stdout": "", "stderr": "", "interrupted": False},
        "tool_use_id": "toolu_02",
    }


class TestShellHookDoesNoWork:
    async def test_it_returns_an_empty_dict(self, reindexer):
        """Same invariant as every other hook here."""
        hook = build_post_shell_hook(reindexer)
        assert await hook(post_shell_input(), "toolu_02", None) == {}

    async def test_a_shell_call_alone_reindexes_nothing(
        self, reindexer, index
    ):
        """The objection to hooking Bash was that an `ls` would re-index.

        It does not: the hook sets a flag, and until something reads an
        index there is no sweep and no re-index.
        """
        hook = build_post_shell_hook(reindexer)
        for _ in range(5):
            await hook(post_shell_input("ls"), None, None)
        assert index.stale_calls == 0
        assert index.batches == []

    async def test_the_command_line_is_never_parsed_for_paths(
        self, reindexer, index, tmp_path
    ):
        """A command naming a file must not queue that file by name.

        If it did, the heuristic CC-18 rejected would be back — and it
        would be wrong for pipelines, xargs and anything behind a script.
        """
        hook = build_post_shell_hook(reindexer)
        await hook(post_shell_input("sed -i s/a/b/ a.py"), None, None)
        await reindexer.flush()
        # The sweep ran, found nothing (FakeIndex reports no stale files),
        # and so nothing was re-indexed. `a.py` was never inferred.
        assert index.stale_calls == 1
        assert index.batches == []

    async def test_a_broken_flag_is_swallowed(self, caplog):
        class Exploding(Reindexer):
            def note_shell_ran(self):
                raise RuntimeError("nope")

        hook = build_post_shell_hook(Exploding())
        with caplog.at_level(logging.WARNING):
            assert await hook(post_shell_input(), None, None) == {}
        assert "shell hook failed" in caplog.text


class TestShellSweep:
    async def test_a_flush_after_a_shell_call_reindexes_what_moved(
        self, tmp_path, docs
    ):
        """The whole feature: a `sed -i` reaches the index."""
        index = FakeIndex(stale=["a.py", "b.py"])
        reindexer = Reindexer(
            symbol_index=lambda: index, doc_builder=docs, repo_root=tmp_path
        )
        reindexer.note_shell_ran()
        await reindexer.flush()
        assert index.batches == [["a.py", "b.py"]]

    async def test_a_sweep_that_finds_nothing_does_not_touch_the_index(
        self, reindexer, index
    ):
        """`reindex_files` ends in two whole-index passes. An unchanged
        repo must not pay for them."""
        reindexer.note_shell_ran()
        await reindexer.flush()
        assert index.stale_calls == 1
        assert index.batches == []

    async def test_the_flag_is_cleared_by_the_sweep(self, reindexer, index):
        """Otherwise every later flush re-stats the whole known set."""
        reindexer.note_shell_ran()
        await reindexer.flush()
        await reindexer.flush()
        await reindexer.flush()
        assert index.stale_calls == 1

    async def test_a_later_shell_call_earns_a_new_sweep(
        self, reindexer, index
    ):
        reindexer.note_shell_ran()
        await reindexer.flush()
        reindexer.note_shell_ran()
        await reindexer.flush()
        assert index.stale_calls == 2

    async def test_swept_files_join_the_writes_in_one_batch(
        self, tmp_path, docs
    ):
        """A turn that writes and shells should still be one drain."""
        index = FakeIndex(stale=["swept.py"])
        reindexer = Reindexer(
            symbol_index=lambda: index, doc_builder=docs, repo_root=tmp_path
        )
        reindexer.note_writes([str(tmp_path / "written.py")])
        reindexer.note_shell_ran()
        await reindexer.flush()
        assert index.batches == [["swept.py", "written.py"]]

    async def test_the_sweep_precedes_the_drain(self, tmp_path, docs):
        """A flush that drained first would answer from the index it was
        about to discover was stale."""
        index = FakeIndex(stale=["swept.py"])
        reindexer = Reindexer(
            symbol_index=lambda: index, doc_builder=docs, repo_root=tmp_path
        )
        reindexer.note_shell_ran()
        await reindexer.flush()
        # One batch, containing the swept file — not an empty first drain
        # followed by a second one that noticed.
        assert index.batches == [["swept.py"]]

    async def test_a_missing_index_keeps_the_flag_for_later(
        self, tmp_path, docs
    ):
        """Writes and shell calls can land while the index is still built.

        The build reads the disk as it is now, so nothing is lost — but
        the flag must survive, because a command landing *during* the
        build is not covered by it.
        """
        index = FakeIndex(stale=["a.py"])
        current = None
        reindexer = Reindexer(
            symbol_index=lambda: current, doc_builder=docs, repo_root=tmp_path
        )
        reindexer.note_shell_ran()
        await reindexer.flush()
        assert index.stale_calls == 0
        current = index
        await reindexer.flush()
        assert index.batches == [["a.py"]]

    async def test_a_failing_sweep_costs_freshness_not_the_turn(
        self, tmp_path, docs, caplog
    ):
        index = FakeIndex(stale_error=OSError("no such directory"))
        reindexer = Reindexer(
            symbol_index=lambda: index, doc_builder=docs, repo_root=tmp_path
        )
        reindexer.note_shell_ran()
        with caplog.at_level(logging.WARNING):
            await reindexer.flush()
        assert "sweep failed" in caplog.text
        assert index.batches == []

    async def test_a_failed_sweep_does_not_retry_forever(
        self, tmp_path, docs, caplog
    ):
        """The flag is cleared before the scan, so a sweep that raises
        does not re-arm itself into a loop on every later flush."""
        index = FakeIndex(stale_error=OSError("gone"))
        reindexer = Reindexer(
            symbol_index=lambda: index, doc_builder=docs, repo_root=tmp_path
        )
        reindexer.note_shell_ran()
        with caplog.at_level(logging.WARNING):
            await reindexer.flush()
            await reindexer.flush()
        assert index.stale_calls == 1


class TestShellFreshnessEndToEnd:
    """The real index, the real reindexer, the real hook.

    Everything above this point runs against `FakeIndex`, which proves
    the wiring and not the effect. Twice in this project a check has
    turned out to be quietly inert and both were found by running the
    thing rather than reading it, so CC-18's claim — a `sed -i` reaches
    the symbol map — gets asserted against tree-sitter.
    """

    @pytest.fixture
    def real(self, tmp_path):
        from aic_dc.symbol_index.index import SymbolIndex
        from aic_dc.symbol_index.parser import TreeSitterParser

        if not TreeSitterParser().is_available("python"):
            pytest.skip("tree_sitter_python not installed")
        return SymbolIndex(repo_root=tmp_path)

    @staticmethod
    def _rewrite(path, content):
        """Write, then force a distinct mtime — a fast test can land
        inside one filesystem timestamp tick."""
        path.write_text(content, encoding="utf-8")
        stamp = path.stat().st_mtime + 10
        os.utime(path, (stamp, stamp))

    async def test_a_shell_edit_reaches_the_symbol_map(
        self, tmp_path, real
    ):
        source = tmp_path / "a.py"
        source.write_text("def before(): pass\n", encoding="utf-8")
        real.index_repo(["a.py"])
        assert "before" in real.get_symbol_map()

        # The agent runs `sed -i`. Nothing tells the index anything.
        self._rewrite(source, "def after(): pass\n")

        reindexer = Reindexer(symbol_index=lambda: real, repo_root=tmp_path)
        hook = build_post_shell_hook(reindexer)
        await hook(post_shell_input("sed -i s/before/after/ a.py"), None, None)

        # ...and then an MCP tool reads an index, which is the flush.
        await reindexer.flush()

        symbol_map = real.get_symbol_map()
        assert "after" in symbol_map
        assert "before" not in symbol_map

    async def test_without_the_shell_hook_the_map_stays_wrong(
        self, tmp_path, real
    ):
        """The counter-test, so the one above cannot pass for free.

        Same edit, same flush, no `Bash` hook — the stale answer this
        whole phase exists to remove.
        """
        source = tmp_path / "a.py"
        source.write_text("def before(): pass\n", encoding="utf-8")
        real.index_repo(["a.py"])
        self._rewrite(source, "def after(): pass\n")

        reindexer = Reindexer(symbol_index=lambda: real, repo_root=tmp_path)
        await reindexer.flush()

        assert "before" in real.get_symbol_map()

    async def test_a_shell_deletion_leaves_the_map(self, tmp_path, real):
        """An `mv` away or an `rm`: the symbols must go with the file."""
        (tmp_path / "a.py").write_text("def gone(): pass\n", encoding="utf-8")
        (tmp_path / "b.py").write_text("def kept(): pass\n", encoding="utf-8")
        real.index_repo(["a.py", "b.py"])

        (tmp_path / "a.py").unlink()

        reindexer = Reindexer(symbol_index=lambda: real, repo_root=tmp_path)
        hook = build_post_shell_hook(reindexer)
        await hook(post_shell_input("rm a.py"), None, None)
        await reindexer.flush()

        symbol_map = real.get_symbol_map()
        assert "gone" not in symbol_map
        assert "kept" in symbol_map
        assert real.get_indexed_files() == ["b.py"]
