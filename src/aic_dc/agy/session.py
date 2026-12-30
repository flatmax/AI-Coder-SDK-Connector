"""One long-lived ``agy`` process, and the turns driven through it.

The last piece of [AG-14](../../../specs5/plan-ag/decisions.md#ag-14):
spawn, read ``init``, claim the conversation, then feed prompts and pump
the stream. The handshake is not a design choice — it is forced, and the
order is proved in ``scripts/probe_agy_gate.py``:

    spawn → read `init` → claim → prompt

A conversation id is unknown before ``init``, and a tool call cannot
precede the first prompt, so there is exactly one window in which to take
ownership. Claim late and the first tool call is waved through as somebody
else's session; claim early is impossible.

Cancellation, and the three layers it is made of
================================================
**There is no halt frame.** The input protocol accepts one event —
``user`` — and the binary answers anything else with *"unsupported stream
input message event"*. The SDK transport has ``conversation.cancel()``,
which sends a real ``halt_request``; there is no counterpart here. So ⏹ is
assembled out of what ``agy`` does offer, and AG-19 gives each layer the
job only it can do:

1. **The gate refuses.** Every tool call on this transport passes through
   :mod:`~aic_dc.agy.gate_server`, so from the moment ⏹ is pressed each
   call is denied with a reason naming the user's stop. This is what keeps
   protecting the working tree, and it is unchanged. It is the same
   mechanism the Claude adapter relies on — ``cancel_streaming`` denies
   the turn's open permissions *before* it interrupts, because a released
   dialog is what makes an interrupt actionable.
2. **``PostInvocation`` ends the loop.** The gate answers
   ``terminationBehavior: "terminate"`` while the stop is latched, so the
   loop stops *mechanically* rather than because the agent read its
   refusals and agreed to wind down. Measured 2026-09-10: the same prompt
   ran 4 invocations without it and exactly 1 with it.
3. **Killing the process is a user's escalation, never this module's.** It
   ends the whole session to stop one turn, and costs 3.7s to rebuild.
   :meth:`close` is that act, taken deliberately and separately.

**The residual gap is kept open on purpose.** ``PostInvocation`` fires
*between* invocations, so nothing stops token generation inside one — a
single-invocation prose answer runs to its natural end. Closing that would
mean killing the process, to save a few seconds of text from a turn that
holds no locks, runs no commands and touches no files.

So the handling is presentational, in the three parts AG-19 names.
:meth:`stream_turn` tells the translator the moment the latch is set, and
from there **frames are still read but stop becoming view** — the process
stays warm and usable for the next turn while the screen holds still. The
turn is badged stopped rather than pretending the words never arrived. And
a stop that outlasts :data:`STOP_OVERDUE_SECONDS` is reported once, with
the force-restart offered rather than taken.

Governing spec: ``specs5/plan-ag/`` — AG-14, AG-19; ``sdk-surface.md``
§ *The stream, measured in bidirectional mode*.
"""

from __future__ import annotations

import asyncio
import json
import logging
import shutil
import time
from collections import deque
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from aic_dc.agy import roots, scope
from aic_dc.agy.gate_server import AgyGateServer
from aic_dc.agy.steps import AgyTranslator, subagent_entries, unwrap
from aic_dc.claude_code.messages import Event

logger = logging.getLogger(__name__)

#: How long to wait for the ``init`` frame before giving up. Generous:
#: ``agy`` authenticates from the keyring and may refresh a token first,
#: and the failure this guards against is a hang, not a slow start.
INIT_TIMEOUT_SECONDS = 120.0

#: The longest single NDJSON frame the stdout reader will accept.
#:
#: asyncio's default is 64 KiB, and ``agy`` writes frames longer than that
#: in ordinary use: its ``result`` frame carries the *whole* reply again in
#: ``response``, after the deltas that streamed it, so any reply past about
#: 60 KB overflows on the frame that closes the turn. It did, on
#: 2026-10-26: a nineteen-minute consultation streamed its answer in full
#: and then failed with ``Separator is found, but chunk is longer than
#: limit``, which reached the caller as the whole of the consultation.
#: A fetched page in a tool result is the same shape. 64 MiB is a ceiling
#: against a runaway line, not a size anything is expected to reach.
STREAM_LIMIT_BYTES = 64 * 1024 * 1024

#: Passed to ``--print-timeout``. It bounds the whole turn, so it must
#: outlast any permission dialog — the default is 5m, which a user reading
#: a diff can exceed without trying.
#:
#: **It is also the only ceiling a turn has**, which is a much less
#: comfortable sentence. See :data:`STOP_OVERDUE_SECONDS`.
PRINT_TIMEOUT = "12h"

#: How long after ⏹ a turn may go on before the user is told it has not
#: stopped, and offered the escalation.
#:
#: **Not a timeout and not a cancellation.** Nothing is ended here; the
#: turn is reported, once, and what to do about it stays the user's — which
#: is [AG-19](../../../specs5/plan-ag/decisions.md#ag-19)'s rule that
#: killing the process is an explicit escalation rather than something this
#: app does behind a user who has not asked for it.
#:
#: Ten seconds because both things that get a turn here are much faster
#: than that when they work: an armed stop ends the loop in **one**
#: invocation, measured at 2.2s, and a revived loop cycles at roughly two
#: invocations a second ([AG-R-16](../../../specs5/plan-ag/risks.md#ag-r-16)).
#: A stop that has not landed in ten seconds is not a slow stop.
STOP_OVERDUE_SECONDS = 10.0

#: How many of ``agy``'s last stderr lines are kept for an error message, and
#: how much of the vendor's own words one message quotes. Short, because the
#: consultant cuts an error at 400 characters.
STDERR_TAIL_LINES = 5
VENDOR_QUOTE_CHARS = 200

#: How long an ``agy`` that closed its stdout before ``init`` gets to exit and
#: finish its stderr. A bound and not a wait to the end, because ``agy`` starts
#: a background updater that can hold the pipe open after it has gone.
EARLY_EXIT_GRACE_SECONDS = 2.0


class AgyNotInstalledError(RuntimeError):
    """``agy`` is not on PATH. A named failure rather than a traceback."""


class TurnInProgressError(RuntimeError):
    """One turn at a time, and the second one is refused rather than queued."""


class PromptNotSentError(RuntimeError):
    """The process would not take the prompt, so the turn never started.

    Distinct from a turn that failed: nothing ran, and nothing was
    written. :meth:`AgySession.stream_turn` converts it into the system
    event a browser can render; a Python caller catches it.
    """


def _tool_names(init: Any) -> frozenset[str]:
    """The tool names in an ``init`` payload, or nothing if it named none.

    Deliberately unfussy. Every shape that is not a list of names — a frame
    with no ``tools`` key, a payload that is not a mapping, a binary that
    starts declaring its inventory as objects instead of strings — reduces
    to the empty set, which :attr:`AgySession.advertised_tools` defines as
    *no claim*. The one thing this must never do is raise: it runs inside
    the handshake, and a session that cannot start because the inventory
    was shaped unexpectedly would be a far worse failure than not knowing
    the inventory.

    ``agy`` 1.2.2 sends strings (57 of them). The mapping arm is there
    because the SDK's own tool descriptions are objects, so a future
    binary aligning the two would otherwise take the inventory away
    silently.
    """
    if not isinstance(init, dict):
        return frozenset()
    names = init.get("tools")
    if not isinstance(names, (list, tuple)):
        return frozenset()
    found: set[str] = set()
    for name in names:
        if isinstance(name, dict):
            name = name.get("name")
        if isinstance(name, str) and name:
            found.add(name)
    return frozenset(found)


def _result_error(frame: dict[str, Any]) -> str:
    """The first line of a ``result`` frame's ``error``, or ``""``."""
    result = unwrap(frame, "result")
    error = result.get("error") if isinstance(result, dict) else None
    if not isinstance(error, str) or not error.strip():
        return ""
    return " ".join(error.strip().splitlines()[0].split())


class AgySession:
    """A conversation held open across turns.

    One process, not one per turn: ``agy`` reads newline-delimited prompts
    from stdin and keeps its context between them, which is the whole
    reason for driving it bidirectionally rather than with ``-p``.
    """

    def __init__(
        self,
        repo_root: Path | str,
        *,
        gate: AgyGateServer,
        model: str | None = None,
        executable: str = "agy",
        resume: str | None = None,
        config_root: Path | str | None = None,
        clock: Any = None,
    ) -> None:
        self._repo_root = Path(repo_root)
        self._gate = gate
        self._model = model
        self._executable = executable
        self._resume = resume or None
        #: The private ``HOME`` this process runs against (AG-21), or
        #: ``None`` to inherit the server's whole environment — which is
        #: what every session did before 2026-09-11, and what a test that
        #: only reads :meth:`_argv` still does.
        #:
        #: ``None`` is not a neutral default in production and is not
        #: treated as one: :meth:`start` says so in the log, because a
        #: session running against the user's own ``~/.gemini`` is the
        #: configuration the global fail-open hook existed for, and it
        #: should be visible when it happens rather than inferred later
        #: from where the files ended up.
        self._config_root = Path(config_root) if config_root else None
        self._proc: Any = None
        #: The end of what ``agy`` wrote to stderr, and the task reading it.
        #: See :meth:`_early_exit_reason`.
        self._stderr_tail: deque[str] = deque(maxlen=STDERR_TAIL_LINES)
        self._stderr_task: asyncio.Future[None] | None = None
        self._conversation_id: str | None = None
        #: The tool names ``agy`` advertised in its ``init`` frame. See
        #: :attr:`advertised_tools`.
        self._advertised: frozenset[str] = frozenset()
        self._turn_active = False
        self._cancelled = False
        self._clock = clock or time.monotonic
        #: When ⏹ was pressed on the turn in flight, or ``None``. The clock
        #: for :data:`STOP_OVERDUE_SECONDS`, and cleared with the turn.
        self._cancelled_at: float | None = None
        #: Whether this turn has already reported that its stop did not
        #: land. Once per turn: a turn being overridden produces frames
        #: continuously, and one card per frame would bury the message it
        #: is trying to deliver.
        self._reported_overdue = False

    @property
    def conversation_id(self) -> str | None:
        return self._conversation_id

    @property
    def started(self) -> bool:
        return self._proc is not None

    @property
    def advertised_tools(self) -> frozenset[str]:
        """The vendor's own vocabulary, as its ``init`` frame declared it.

        Free, and that is the whole reason it is kept. The ``init`` frame
        arrives before any prompt is sent, so reading the inventory out of
        it costs no model turn and no subscription spend — which is what
        makes it usable as a check on every launch rather than as something
        a probe script does occasionally by hand
        ([AG-R-22](../../../specs5/plan-ag/risks.md#ag-r-22)).

        **Empty means no claim, not "no tools".** A frame that carried no
        list, an older binary, or a test fixture that does not bother
        emitting one all land here as ``frozenset()``, and a caller
        comparing an allowlist against it must read that as *this cannot be
        checked* rather than as *everything is missing*. Getting that
        backwards would turn a silent binary into a false alarm on every
        consultation, which is worse than the silence.

        This is an **observation, never a permission**. Nothing in the app
        widens an allowlist because a name appeared here; a name the gate
        does not permit stays refused whether ``agy`` advertises it or not.
        The one thing the inventory buys is the ability to say *the tool
        this consultation was allowed to call is not a tool this binary
        has*, in the message where that fact explains the outcome.
        """
        return self._advertised

    @property
    def read_only(self) -> bool:
        """Whether this session can change the working tree.

        Part of the session contract ``AntigravityService`` reads —
        ``get_current_state`` and ``get_engine_status`` both do
        ``session.read_only``, and ``AgyService`` inherits both. Without
        this property **the whole app-state load failed** for an `agy`
        session with ``'AgySession' object has no attribute 'read_only'``,
        which is not a degraded panel but a browser that cannot render the
        engine at all. Reported from a live run on 2026-09-05.

        The answer is the gate, which is this transport's counterpart to
        the SDK's decide hook: ``agy`` runs with
        ``--dangerously-skip-permissions``, so its own headless layer is
        not gating anything and :class:`~aic_dc.agy.gate_server.AgyGateServer`
        is the only thing between the model and the tree. No gate would
        mean no way to review a write, and the honest answer then is that
        this session must not make them.
        """
        return self._gate is None

    def _argv(self) -> list[str]:
        argv = [
            self._executable,
            # `--print` takes a value, so the `=` form is required: the
            # bare flag silently swallows the next argument as the prompt.
            "--print=",
            "--input-format", "stream-json",
            "--output-format", "stream-json",
            # **The repository, as the agent's own working directory.**
            #
            # Not decoration, and `cwd=` on the subprocess is not a
            # substitute for it. Measured 2026-09-05 with everything else
            # held constant — same parent, same `git init`, same process
            # cwd — the tools run in different places:
            #
            #     with --add-dir : pwd -> /tmp/temp/wstest
            #     without        : pwd -> ~/.gemini/antigravity-cli/scratch
            #                      git rev-parse -> not a git repository
            #
            # So without this the agent is not in the user's repo at all.
            # It is in `agy`'s own scratch directory, with no git and no
            # project — and `agy`'s system prompt tells it that when it
            # needs somewhere to write, that scratch directory is the
            # place, and to suggest the user adopt it as their workspace.
            # Which is exactly what it did: asked to "create a helloworld
            # script" it wrote one to `scratch/hello_world/hello.py` and
            # reported success with a file:// link, because that *was* its
            # working directory.
            #
            # That is [AG-R-3](../../../specs5/plan-ag/risks.md#ag-r-3),
            # whose cause had been guessed at four times — trustedWorkspaces,
            # git-ness, emptiness, concurrency — and disproven four times.
            # Nothing was ever diverted. The agent wrote where it was, and
            # nobody had told it where to be.
            #
            # One directory, never a list: AG-10 is one repo root and one
            # working tree, and a second would give the diff viewer and
            # the file tree paths they cannot resolve.
            "--add-dir", str(self._repo_root),
            # The gate is the only gate on this transport. agy's own
            # headless layer auto-denies rather than asking, and would
            # refuse the turn before our hook ever ran. This removes a gate
            # that cannot ask, in favour of one that can.
            "--dangerously-skip-permissions",
            "--print-timeout", PRINT_TIMEOUT,
        ]
        if self._model:
            argv += ["--model", self._model]
        if self._resume:
            # Phase 5. `agy` restores the conversation's context itself,
            # from its own store — nothing here replays our mirror into a
            # prompt. The id is the one the `init` frame gave us when the
            # conversation was created, which is the same id the mirror
            # filed the transcript under.
            argv += ["--conversation", self._resume]
        # AG-R-14, and it goes last so that everything above describes the
        # `agy` invocation itself rather than the thing launching it.
        # Unchanged where the platform has no scope to offer.
        return scope.wrap(argv, getattr(self._gate, "scope_unit", None))

    async def start(self) -> str:
        """Spawn, read ``init``, and claim the conversation. Returns its id.

        Everything up to the claim happens before any prompt is sent, which
        is what makes the gate correct: by the time a tool call can exist,
        the hook already knows the conversation is ours.
        """
        if self._proc is not None:
            return self._conversation_id or ""

        await self._gate.start()
        # Asked before spawning, not inferred from the spawn failing. Under
        # a systemd scope the process that `exec` resolves is
        # `systemd-run`, which exists — so a missing `agy` no longer raises
        # `FileNotFoundError` and would surface as the opaque "exited
        # before sending its init frame", which is the diagnostic this
        # named error was written to replace. The `except` below stays, for
        # the unscoped path and for a `systemd-run` that goes missing
        # between the availability probe and here.
        if shutil.which(self._executable) is None:
            raise AgyNotInstalledError(
                f"{self._executable!r} is not on PATH, so the agy transport "
                "cannot start. Install the Antigravity CLI or choose another "
                "engine."
            )
        # **The environment is built, not inherited** (AG-21). `agy` reads
        # its whole configuration tree from `HOME`, so this is what puts
        # the conversation store, the brain directory and — critically —
        # the hooks file inside a root this app owns. The allowlist is the
        # other half: a spawn carrying the parent's environment hands
        # another vendor's agent every credential the developer has
        # exported, and moving the config root would have done nothing
        # about that.
        if self._config_root is not None:
            environment = roots.environment(self._config_root)
        else:
            environment = None
            logger.warning(
                "Starting agy with no private config root, so it will read "
                "and write the user's own ~/.gemini (AG-21)"
            )
        try:
            self._proc = await asyncio.create_subprocess_exec(
                *self._argv(),
                cwd=str(self._repo_root),
                env=environment,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                limit=STREAM_LIMIT_BYTES,
            )
        except FileNotFoundError as exc:
            raise AgyNotInstalledError(
                f"{self._executable!r} is not on PATH, so the agy transport "
                "cannot start. Install the Antigravity CLI or choose another "
                "engine."
            ) from exc

        # stderr is drained continuously rather than read at the end: a
        # full pipe blocks the child, and agy is chatty enough on stderr to
        # fill one. The output is logged, and its last lines are kept for
        # `_early_exit_reason`.
        self._stderr_tail.clear()
        self._stderr_task = asyncio.ensure_future(self._drain_stderr())

        vendor_error = ""
        try:
            async with asyncio.timeout(INIT_TIMEOUT_SECONDS):
                while True:
                    frame = await self._read_frame()
                    if frame is None:
                        reason = await self._early_exit_reason(vendor_error)
                        # Closed like the failures below, so that a dead
                        # process does not leave `started` true.
                        await self.close()
                        raise RuntimeError(reason)
                    # A run that fails this early still sends a `result`.
                    vendor_error = _result_error(frame) or vendor_error
                    init = unwrap(frame, "init")
                    if init is not None or frame.get("event") == "init":
                        self._conversation_id = str(
                            frame.get("conversation_id") or ""
                        )
                        self._advertised = _tool_names(init)
                        break
        except TimeoutError as exc:
            await self.close()
            raise RuntimeError(
                f"agy sent no init frame within {INIT_TIMEOUT_SECONDS:.0f}s"
            ) from exc

        if not self._conversation_id:
            await self.close()
            raise RuntimeError("agy's init frame carried no conversation id")

        if self._resume and self._conversation_id != self._resume:
            # A resume that quietly became a new conversation is the one
            # failure worth refusing to start over: the user asked to
            # continue, the context is gone, and nothing downstream would
            # say so — the turn would simply behave as though the agent had
            # forgotten everything. Reported as an error the caller can
            # show, with the id agy actually opened, since that is the
            # session the work would otherwise have gone into.
            opened = self._conversation_id
            await self.close()
            raise RuntimeError(
                f"agy was asked to resume conversation {self._resume} and "
                f"opened {opened} instead, so its context is not the one "
                f"that was asked for."
            )

        # The one window. After this the hook recognises our calls; before
        # it, it would pass them through as a stranger's.
        self._gate.claim(self._conversation_id, agy_pid=self._agy_pid)
        return self._conversation_id

    @property
    def _agy_pid(self) -> int | None:
        """The ``agy`` process this session's conversations run in.

        Recorded on every claim so a registry entry can outlive this host
        and still say whether anything is left to gate — our own child
        survives a killed parent, which is what separates an abandoned
        entry from an orphaned agent
        (:func:`aic_dc.agy.registry.entry_is_live`).
        """
        proc = self._proc
        return None if proc is None else proc.pid

    async def _read_frame(self) -> dict[str, Any] | None:
        """One NDJSON frame, or ``None`` at end of stream.

        A line that will not parse is skipped rather than fatal: this is a
        CLI that prints, and one stray non-JSON line should not end a
        conversation.
        """
        while True:
            line = await self._proc.stdout.readline()
            if not line:
                return None
            try:
                frame = json.loads(line.decode("utf-8"))
            except ValueError:
                logger.debug("Skipping a non-JSON line from agy: %r", line[:200])
                continue
            if isinstance(frame, dict):
                return frame

    async def _early_exit_reason(self, vendor_error: str) -> str:
        """Why ``agy`` went away before ``init``, as one line for a person.

        This said only that no ``init`` frame came, and the exit code and
        stderr went to the debug log. So a failed sign-in read as a protocol
        fault ([AG-R-40](../../../specs5/plan-ag/risks.md#ag-r-40)).

        ``vendor_error`` is the ``error`` of a ``result`` frame that came
        instead of ``init``, and it is quoted ahead of stderr. Both carry the
        reason, but a refused model's stderr ends in the list of every other
        model, so the end of it is not the reason.
        """
        waiting = {asyncio.ensure_future(self._proc.wait())}
        if self._stderr_task is not None:
            waiting.add(self._stderr_task)
        await asyncio.wait(waiting, timeout=EARLY_EXIT_GRACE_SECONDS)
        code = self._proc.returncode
        tail = " ".join(" ".join(self._stderr_tail).split())
        logger.warning(
            "agy exited before init, code %s. result error: %r. stderr ended: %r",
            code, vendor_error, tail,
        )
        if len(tail) > VENDOR_QUOTE_CHARS:
            tail = "…" + tail[-VENDOR_QUOTE_CHARS:]
        if len(vendor_error) > VENDOR_QUOTE_CHARS:
            vendor_error = vendor_error[:VENDOR_QUOTE_CHARS] + "…"
        said = vendor_error or tail
        ended = f" (exit code {code})" if code is not None else ""
        quoted = f" It said: {said.rstrip('.')}." if said else ""
        # Read from the vendor's prose, so it only picks our words around the
        # quote. What `agy` said is there either way.
        if "authentication" in said.lower():
            return (
                f"agy could not sign in, so it stopped before starting{ended}."
                f"{quoted} Run agy in a terminal to sign in, then try again."
            )
        return f"agy exited before sending its init frame{ended}.{quoted}"

    async def _drain_stderr(self) -> None:
        # Held here, because `close` clears `_proc` while this still reads.
        stderr = self._proc.stderr
        try:
            while True:
                line = await stderr.readline()
                if not line:
                    return
                text = line.decode("utf-8", "replace").rstrip()
                if text:
                    self._stderr_tail.append(text)
                logger.debug("agy stderr: %s", text)
        except Exception:  # noqa: BLE001 - draining must not kill a turn
            logger.debug("agy stderr drain ended", exc_info=True)

    async def stream_frames(self, prompt: str) -> AsyncIterator[dict[str, Any]]:
        """Send one prompt and yield its raw frames until ``result``.

        The reader, with no rendering in it. :meth:`stream_turn` is this
        plus a translator and the turn's close; the consultant
        (:mod:`aic_dc.agy.consultant`, AG-16) is this plus a translator
        and *no* close, because a consultation is not a turn — emitting a
        ``streamComplete`` for one would end the user's Claude turn in the
        browser, which is holding the tool call the consultation is
        answering.

        One reader rather than two: the frame loop, the turn latch and the
        gate's ``resume`` are the parts that must not diverge between the
        two callers, and a second copy of them is how the SDK transport's
        two fetch paths quietly stopped being copies.

        Raises rather than reporting when the prompt cannot be sent. The
        event-shaped version of that failure belongs to :meth:`stream_turn`,
        whose caller is a browser waiting on a stream; a consultation's
        caller is a Python ``await`` that can be told with an exception.
        """
        if self._proc is None:
            raise RuntimeError("the agy session has not been started")
        if self._turn_active:
            raise TurnInProgressError(
                "A turn is already running on this session. Stop it before "
                "sending another."
            )
        self._turn_active = True
        self._cancelled = False
        self._cancelled_at = None
        self._reported_overdue = False
        self._gate.resume()
        try:
            try:
                self._proc.stdin.write(
                    json.dumps(
                        {
                            "event": "user",
                            "message": {"role": "user", "content": prompt},
                        }
                    ).encode("utf-8")
                    + b"\n"
                )
                await self._proc.stdin.drain()
            except (
                BrokenPipeError,
                ConnectionResetError,
                RuntimeError,
                OSError,
            ) as exc:
                logger.warning("agy would not accept a prompt; the process is gone")
                raise PromptNotSentError(
                    "The agy process is no longer running, so the turn was "
                    "not sent. Restart the session."
                ) from exc

            while True:
                frame = await self._read_frame()
                if frame is None:
                    logger.warning("agy's stream ended mid-turn")
                    break
                # Before the yield, and before the translator: this is the
                # earliest instant this process can act on the frame, and
                # what it buys is the gate closing over the subagent
                # sooner. See `_gate_subagents`.
                self._gate_subagents(frame)
                yield frame
                if frame.get("event") == "result":
                    break
        finally:
            self._turn_active = False

    def _overdue_stop(self) -> Event | None:
        """One report, when a stop has not landed. AG-R-16, AG-19.

        ⏹ is layered and both layers can be outlasted. The gate refuses
        tool calls, which a prose-only turn never makes; the
        ``PostInvocation`` terminate ends the loop, which a ``Stop`` hook
        this app does not own can undo — measured 2026-09-12 as a
        ping-pong, eight invocations in sixteen seconds, bounded only by
        ``--print-timeout``. Both look identical from where the user sits:
        **they pressed stop and the turn is still going.**

        So this reports the condition rather than either cause, and reports
        it *once*. What it does not do is end anything. AG-19 demoted
        killing the process to an explicit escalation because it ends a
        session the user is holding, and a ceiling that fired
        automatically would eventually fire on a legitimate turn sitting in
        a permission dialog. The user is told, and the choice stays theirs.

        Checked per frame rather than on a timer, which bounds it honestly:
        a turn emitting nothing at all is a turn this cannot report on. Both
        conditions it exists for emit continuously — a revived loop cycles
        and a prose turn streams — so the case it misses is a turn that is
        not doing anything, which is a different problem with a different
        name (``--print-timeout``).
        """
        if not self._cancelled or self._reported_overdue:
            return None
        if self._cancelled_at is None:
            return None
        elapsed = self._clock() - self._cancelled_at
        if elapsed < STOP_OVERDUE_SECONDS:
            return None
        self._reported_overdue = True
        # The gate knows *why*, and only it does: a loop it has terminated
        # more than once is one something is putting back.
        revived = self._gate.was_revived(self._conversation_id or "")
        logger.warning(
            "The turn stopped %.0fs ago has not ended (revived=%s)",
            elapsed,
            revived,
        )
        return Event(
            "systemEvent",
            {
                "subtype": "stop_ignored",
                "data": {
                    "seconds": round(elapsed, 1),
                    # Two different stories for the user, and the honest
                    # one depends on this: a revived loop is somebody's
                    # hook overriding them, and the other is a turn that
                    # asks permission for nothing and cannot be starved.
                    "revived": revived,
                },
            },
        )

    def _gate_subagents(self, frame: dict[str, Any]) -> None:
        """Claim a subagent's conversation, so its tool calls reach the gate.

        **The hole this closes.** ``agy`` runs under
        ``--dangerously-skip-permissions``, so this host's gate is the only
        thing between the model and the tree — and the hook routes to it by
        *conversation id*, passing through everything unclaimed, which is
        what keeps a second session of the user's own out of our dialog
        (``probe_agy_isolation.py``). A subagent is given a conversation of
        its own. So until this existed, a delegation was a route around the
        permission dialog: ``invoke_subagent`` raised a dialog, the user
        approved *the spawn*, and every call the subagent then made — reads,
        commands and writes into the repository — was passed through
        unreviewed. Measured on 2026-09-09 by
        ``scripts/probe_agy_subagent_gate.py``, which denied everything but
        the delegation and watched the subagent's edit land anyway.

        AG-5's table puts the spawners in the *still asks* column because "a
        subagent inherits the tool set". It does inherit it; what it did not
        inherit was the gate.

        **Claimed on any announcement, and never released here.** The first
        cut read ``state`` the obvious way — claim on ``ACTIVE``, release on
        ``DONE`` — and the live re-run failed exactly as the unfixed code
        had. ``DONE`` on a ``subagent`` step means **the launch finished**,
        not the subagent: measured at ``duration_seconds: 0.10`` on a
        delegation whose work then ran for six more seconds, over frames
        the parent spent waiting on it. Some runs announce ``ACTIVE`` and
        ``DONE``, some only ``DONE``, so a release keyed on that word
        un-gates a subagent that is still working — and on the run that
        never says ``ACTIVE``, releases a claim that was never made.

        The subagent therefore stays claimed for the life of the session
        and is released by :meth:`AgyGateServer.stop`. Holding a claim
        costs one registry file; dropping one early costs the review.

        **The residue, stated rather than papered over:** ``agy`` spawns
        the child before it announces it, so a tool call made in that
        window reaches the hook before the claim is on disk and passes
        through. This side cannot close it — ``invoke_subagent``'s own
        arguments carry no conversation id, because the child does not
        exist when the dialog for the spawn is answered — and the honest
        mitigations are upstream: a parent id on the hook payload, or a
        way to spawn pre-claimed.
        """
        step = unwrap(frame, "step_update")
        if step is None or str(step.get("step_type") or "") != "subagent":
            return
        for entry in subagent_entries(step):
            child = str(entry.get("conversation_id") or "")
            if not child or child == self._conversation_id:
                continue
            try:
                # The subagent runs inside this session's own `agy`, so it
                # carries the same pid: an entry for the child is abandoned
                # exactly when the parent's is.
                self._gate.claim(child, agy_pid=self._agy_pid)
            except Exception:  # noqa: BLE001 - a turn must not die on this
                # Logged loudly: a claim that failed is a subagent running
                # ungated, which is the condition this method exists to
                # prevent and must not be silent.
                logger.exception(
                    "Could not claim the subagent conversation %s; its tool "
                    "calls will not reach the permission gate",
                    child,
                )

    async def stream_turn(
        self, prompt: str, *, translator: AgyTranslator
    ) -> AsyncIterator[Event]:
        """Send one prompt and yield its events until the ``result`` frame.

        Ends on ``result``, or on end-of-stream if the process died. Both
        close the turn out through the translator, because with no RPC
        reply left to carry a failure the event stream is the only channel
        there is — the lesson the SDK transport learned the hard way.
        """
        frames = self.stream_frames(prompt)
        try:
            async for frame in frames:
                # **Before the frame is translated, not after the loop.**
                # The pump uses this to stop turning frames into view
                # (AG-19's presentational half), which only works if it
                # knows before it renders the frame in hand. The call below
                # — after the loop, where this used to be the only one —
                # is still needed for a stop with no frame behind it, and
                # is idempotent with this.
                if self._cancelled:
                    translator.note_cancelled()
                for event in translator.translate(frame):
                    yield event
                overdue = self._overdue_stop()
                if overdue is not None:
                    yield overdue
        except PromptNotSentError as exc:
            # Reported as an event rather than raised, and then closed out
            # below: the browser is waiting on this stream and an exception
            # here would leave it spinning with no explanation.
            yield Event(
                "systemEvent",
                {
                    "subtype": "engine_error",
                    "data": {"message": str(exc)},
                },
            )
        finally:
            # **Closed explicitly, and this is not tidiness.** A caller
            # that stops early — ⏹ is exactly that — closes *this*
            # generator, which raises `GeneratorExit` at the yield above
            # and leaves the inner one suspended, its `finally` waiting on
            # a garbage collection that has not happened. The turn latch it
            # clears would still be set, so the next `stream_turn` would be
            # refused with `TurnInProgressError` on a session with no turn
            # running. Found by the test that stops a turn and starts
            # another; before the reader was split there was one generator
            # and no inner one to forget.
            await frames.aclose()

        # After the frames and before the footer, which is the only place
        # it can go: the turn's own `result` frame says `SUCCESS` for a
        # loop this app terminated, so nothing in the stream distinguishes
        # a stop from a turn that finished with nothing to say. The gate
        # was told, so the gate is asked.
        #
        # `_cancelled` first because it is the user's own act and is true
        # even when the stop only ever starved the turn; the gate's record
        # is the stronger fact where it exists, and is what makes the
        # difference visible in the log rather than only in the footer.
        if self._cancelled:
            if self._gate.was_terminated(self._conversation_id or ""):
                logger.info("The stopped turn's loop was ended by the gate")
            else:
                logger.info(
                    "The stopped turn ended without a termination: it was "
                    "starved, or it finished before the next invocation"
                )
            translator.note_cancelled()

        for event in translator.stream_complete():
            yield event

    async def cancel(self) -> None:
        """Latch the stop. See the module docstring for the three layers.

        This method is one line of work and two mechanisms, because the
        gate holds the latch that both of them read: every subsequent tool
        call is refused with a reason naming the user's stop, **and** the
        next ``PostInvocation`` answers ``terminate`` off the same flag.
        The refusal is what protects the tree; the termination is what
        makes the stop a mechanism rather than a request the agent may
        decline (AG-19).

        Still not a process kill, and the reason is unchanged: that would
        end a session the user is still holding. What it no longer relies
        on is the agent's cooperation.
        """
        if not self._turn_active:
            return
        self._cancelled = True
        self._cancelled_at = self._clock()
        self._gate.refuse_all(
            "The user stopped this turn in AIC-DC. Do not continue, and do "
            "not try another way of making this change."
        )

    async def close(self) -> None:
        """End the session. Never raises."""
        proc, self._proc = self._proc, None
        self._turn_active = False
        if proc is not None:
            try:
                if proc.stdin is not None and not proc.stdin.is_closing():
                    proc.stdin.close()
            except Exception:  # noqa: BLE001 - teardown must not raise
                logger.debug("agy stdin would not close", exc_info=True)
            try:
                await asyncio.wait_for(proc.wait(), timeout=10)
            except (TimeoutError, Exception):  # noqa: BLE001
                try:
                    proc.kill()
                except Exception:  # noqa: BLE001
                    logger.debug("agy would not terminate", exc_info=True)
        # The gate goes last, and releases ownership before closing its
        # socket — see AgyGateServer.stop.
        await self._gate.stop()
