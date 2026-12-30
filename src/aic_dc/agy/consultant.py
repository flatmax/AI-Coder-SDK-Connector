"""Antigravity as a consultant, over the transport that reaches the paid account.

The ``agy`` counterpart of :mod:`aic_dc.antigravity.consultant`, and
[AG-16](../../../specs5/plan-ag/decisions.md#ag-16) is why it exists at
all. Both drive the same product and answer the same two questions —
``second_opinion`` and ``generate_image`` — through the same
:class:`~aic_dc.antigravity.bridge.ConsultantBridge`. What differs is
which account pays, and that turned out to decide whether the feature
works.

Why a second consultant rather than a better first one
======================================================
The SDK consultant authenticates with a Gemini API key, and on the free
tier of one of those:

- **every image model reports ``limit: 0``** — not a throttle, an
  allowance of zero, so ``generate_image`` has never once returned an
  image since it was built ([AG-12](../../../specs5/plan-ag/decisions.md#ag-12));
- **agent requests are capped at 20 per model per day**, which an
  afternoon of verification reaches;
- and what is left arrives *slowly*, because free-tier traffic is queued
  behind paid rather than refused.

``agy`` authenticates by OAuth against the owner's Google account, which
carries a paid subscription. It is the same product, the same model
family and the same ``generate_image`` tool — reached over a pipe instead
of a wheel, and billed to a plan that has an allowance. So this is not a
second implementation of a working feature; it is the first
implementation that can run.

``claude_code/service.py`` said, in as many words, *"There is no agy
equivalent — the CLI has no one-shot consultation mode"*. That was
written when nothing here drove ``agy`` at all. It is wrong twice over:
``agy`` runs headlessly per prompt, and phase 8 already built the
process, the stream reader and the gate this module composes.

Containment, which is the whole of the design
=============================================
The SDK consultant contains itself by **enabling** only the tools a
consultation needs — ``FINISH``, plus ``GENERATE_IMAGE`` for an image —
so the agent is not merely refused the rest, it never has them.

That option does not exist here. ``agy``'s tool set is the binary's: 57
tools, including ``run_command``, the browser suite and ``invoke_subagent``,
and the flag that would let AIC⚡DC review them
(``--dangerously-skip-permissions`` plus our hook) is on rather than off,
because ``agy``'s own headless posture auto-denies instead of asking.

So the restriction moves to the gate, as a
:class:`~aic_dc.agy.gate_server.StaticPolicy`: the consultation's
conversation is claimed in the registry exactly as a session's is, and
every call it makes is answered from a fixed allowlist with **no dialog**.
A second opinion is allowed nothing; an image generation is allowed
``generate_image``. Everything else is denied with a sentence the model
reads, which is the mechanism that turns a refusal into "answer the
question" rather than into a search for another route (AG-R-11, used the
useful way round).

**The claim is mandatory, and this refuses to run without the hook
installed.** An unclaimed conversation is passed straight through by the
hook — correctly, since that is how the user's own ``agy`` sessions stay
untouched — and an unclaimed consultation is therefore an agent with 57
tools, ``--dangerously-skip-permissions``, and the repository as its
working directory. That is not a degraded consultation; it is the thing
AG-5 exists to prevent, so :attr:`AgyConsultant.available` is false
without the gate and the tools are not offered at all.

What it borrows, and what it must not
=====================================
AG-R-9 warned that a consultant grown into an engine adapter is all cost
and no reuse. This is the same relationship in the opposite direction and
the risk does not apply: the engine was built first, and this *consumes*
it — :class:`~aic_dc.agy.session.AgySession` for the process and the
frames, :class:`~aic_dc.agy.steps.AgyTranslator` for the rendering, and
:func:`~aic_dc.antigravity.consultant.verify_image_write` for whether to
believe a write. Nothing here is a second copy of any of those.

It borrowed a fourth, :func:`~aic_dc.claude_code.messages.files_written_by`,
for which file a ``generate_image`` call wrote — and the first live run
showed that question has no answer in that table, because the tool takes
no path argument on either transport. See
:func:`~aic_dc.agy.roots.brain_dir`.

The one thing it deliberately does *not* borrow is the turn's close.
``AgySession.stream_turn`` ends by emitting ``streamComplete``, which
carries a request id and tells the browser a turn is over — and the turn
that is open is the *Claude* turn holding this tool call. So this reads
:meth:`~aic_dc.agy.session.AgySession.stream_frames` and lets the bridge
settle the tab, which is the one event a consultation is entitled to end.

Governing spec: ``specs5/plan-ag/`` — AG-16, AG-7, AG-13, AG-5, AG-R-3.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import logging
import os
import re
import shutil
import tempfile
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

from aic_dc.agy import install, roots, subagents
from aic_dc.agy.gate_server import AgyGateServer, StaticPolicy
from aic_dc.agy.session import (
    AgyNotInstalledError,
    AgySession,
    PromptNotSentError,
)
from aic_dc.agy.steps import (
    TERMINAL_STATES,
    AgyTranslator,
    _error_message,
    locate_generated_image,
    subagent_entries,
    unwrap,
)
from aic_dc.antigravity.consultant import (
    ConsultationError,
    ImageResult,
    verify_image_write,
)
from aic_dc.antigravity.credentials import Credentials, agy_credentials
from aic_dc.antigravity.web import public_url_call

logger = logging.getLogger(__name__)

#: How long a second opinion may take before the process is killed.
#:
#: Higher than the SDK consultant's 120s, and for a reason that is not
#: "be generous": that number was chosen against a free-tier queue where
#: the whole wait lands before the first token, and this transport does
#: not queue. What it has instead is an *agent loop* — ``agy`` is a CLI
#: that thinks, may reach for a tool, is refused, and reasons about the
#: refusal — so the budget has to cover a conversation rather than a
#: model call.
#:
#: It is still a bound rather than a preference. A Claude turn is blocked
#: on this call for its whole duration, and a second opinion that takes
#: four minutes has already stopped being worth waiting for.
DEFAULT_TIMEOUT_SECONDS = 180.0

#: The same, for an image.
#:
#: Longer because generation is a tool call *inside* that loop and the
#: whole loop has to fit: the model decides on a prompt, calls
#: ``generate_image``, waits for the picture, and then reports where it
#: put it. The SDK path never measured this end to end on a funded key,
#: so this is a first bound to be corrected by the first real run rather
#: than a figure with evidence behind it.
DEFAULT_IMAGE_TIMEOUT_SECONDS = 300.0

#: How long a consultation may take on a model that thinks for minutes.
#:
#: :data:`DEFAULT_TIMEOUT_SECONDS` was sized for the pinned Flash model,
#: and became wrong the day the model became a Settings control: the
#: timeout stayed a constant while the model moved, so choosing Gemini 4
#: Argon killed every large consultation at three minutes and called it
#: "did not answer". Argon on high effort is reported to reason silently
#: for 8–11 minutes on a large prompt and to take 15–20 to finish, and
#: Google's own guidance is an HTTP timeout of at least 15–20 minutes.
#: Those figures came from a user's research on 2026-10-25 and have not
#: been measured on this transport yet — the first real Argon run should
#: correct this number, as it was meant to correct the image one.
#:
#: The cost is the one :data:`DEFAULT_TIMEOUT_SECONDS` names: the asking
#: Claude turn is blocked for the whole call. Choosing Argon is choosing
#: that wait, so the bound follows the choice rather than refusing it.
#: Claude Code's own MCP tool-call bound does not interfere — it defaults
#: to ~28h (``MCP_TOOL_TIMEOUT``, 2.1.299), and an in-process ``sdk``
#: server has no idle timeout.
SLOW_MODEL_TIMEOUT_SECONDS = 1200.0

#: Substrings of a model id that mean :data:`SLOW_MODEL_TIMEOUT_SECONDS`.
#:
#: Matched on the name rather than listed exactly, because effort is baked
#: into the name on this surface and every Argon tier should get the
#: longer bound. ``-high`` alone is deliberately *not* a marker: 180s was
#: measured against ``gemini-3.8-flash-high``, the pin until 2026-12-31.
#: The pin since then, ``gemini-4-hydrogen-high``, keeps that bound, and
#: how long it can stay silent on a large prompt has not been measured.
SLOW_MODEL_MARKERS = ("argon",)

#: The most one consultation may run, however steadily it is sending.
#:
#: The bounds above are **silence** bounds, not wall clocks, since
#: 2026-10-26: every frame restarts the clock, so a consultation is only
#: stopped once ``agy`` has sent nothing for that long. A fixed deadline
#: killed replies that were visibly streaming — an Argon-high consultation
#: that day was still sending its answer at 19 minutes, 57 s inside a
#: 1200 s bound. Keeping each model's old figure as its silence bound makes
#: this never stricter than before, whether or not ``agy`` emits anything
#: while a model thinks, which has not been measured.
#:
#: This ceiling is what a watchdog alone would lose: a backend that keeps
#: sending without ever finishing — the silent-retry quota burn reported
#: in antigravity-cli #594 — would otherwise hold the asking turn forever.
#: Raised to the silence bound when a configured one exceeds it.
CONSULTATION_CEILING_SECONDS = 3600.0


def timeout_for_model(model: str | None) -> float:
    """The default silence bound for a consultation on ``model``.

    How long ``agy`` may send nothing before the consultation is stopped;
    see :data:`CONSULTATION_CEILING_SECONDS` for the bound on the whole.

    ``None`` — the account holder's own choice — gets the ordinary bound,
    because this module cannot see which model that is. A user who
    inherits an Argon selection sets ``engines.consultant_timeout_seconds``.
    """
    name = (model or "").lower()
    if any(marker in name for marker in SLOW_MODEL_MARKERS):
        return SLOW_MODEL_TIMEOUT_SECONDS
    return DEFAULT_TIMEOUT_SECONDS

#: The model a consultation runs on, pinned.
#:
#: **This was `None` until 2026-09-09**, meaning "whatever the account
#: holder chose in ``agy``'s own settings" — inheriting a decision rather
#: than an accident, which read as the right default until someone asked
#: *which model is this actually calling?* and the code could not answer.
#: Two things came out of that ([AG-R-15](../../../specs5/plan-ag/risks.md#ag-r-15)):
#:
#: - ``agy models`` at 1.1.27 offers ``claude-sonnet-4-6``,
#:   ``claude-opus-4-6-thinking`` and ``gpt-oss-120b-medium`` alongside the
#:   Gemini entries. Inheriting the account's choice therefore inherits the
#:   possibility that a *second opinion* is Claude reviewing Claude — which
#:   is the one thing [AG-13](../../../specs5/plan-ag/decisions.md#ag-13)
#:   exists to prevent, arriving silently through a settings file this app
#:   does not own. A pinned Google model closes that by construction.
#: - The account was on *Low* effort. The point of a second opinion is a
#:   **capable** independent one — the README says exactly this about the
#:   SDK transport's pin — and effort is baked into the name on this
#:   surface, so choosing the model is choosing the tier.
#:
#: The SDK consultant's pin exists for a different reason (a free-tier
#: latency ladder) and its value is lower for that reason. This one is
#: about identity and depth, on a subscription that can run it.
#:
#: ``None`` still means "agy's own default" and remains the escape hatch:
#: the parameter is not removed, so a caller or a future config key can
#: hand back the inherited behaviour without touching this module.
#:
#: **Raised from ``gemini-3.8-flash-high`` on 2026-12-31**, at the user's
#: decision, because ``agy`` 1.6.6 no longer offers that model and exits
#: before ``init`` when asked for it
#: ([AG-R-40](../../../specs5/plan-ag/risks.md#ag-r-40)). A pinned name
#: goes stale whenever the vendor retires a model; ``agy models`` lists
#: what is offered now.
DEFAULT_MODEL = "gemini-4-hydrogen-high"

#: Tool names allowed under every consultation policy.
#:
#: ``finish`` is how the model says it is done. It is control rather than
#: capability — the SDK's own vocabulary classes it ``read``, and it
#: touches neither the tree nor the machine — and denying it would refuse
#: the agent its way of stopping, which is a refusal that reads as a hang.
#: Allowing a name the CLI may not have costs nothing; denying one it does
#: costs the consultation.
CONTROL_TOOLS = frozenset({"finish"})

#: What a second opinion may look things up with
#: ([AG-36](../../../specs5/plan-ag/decisions.md#ag-36)): a web search, and
#: a read of a public page. Both retrieve from outside this machine, which
#: is the line the policy draws — the repository and the local network
#: stay out of reach, and ``read_url_content`` is held to it by
#: :func:`~aic_dc.antigravity.web.public_url_call`, since a URL is the one
#: argument that can point a web read back at this computer.
#:
#: Optional, unlike :data:`CONTROL_TOOLS`: a binary that does not offer
#: them still runs a consultation, it just cannot look anything up. See
#: :func:`_missing_from_binary`.
WEB_TOOLS = frozenset({"search_web", "read_url_content"})

#: What the model is told when it reaches for a tool a consultation does
#: not have. Prose rather than a code, because it is read by a model
#: deciding what to do next, and the thing we want it to do next is
#: *answer*.
_WEB_ONLY_REASON = (
    "This is a one-shot consultation inside another agent's session, not "
    "a session of your own. You may search the web and read public web "
    "pages, and nothing else: you have no repository access and cannot "
    "read local files, local or private-network addresses, or run "
    "commands. Answer from the question, the context you were given and "
    "what you can look up, in prose, and do not look for another way to "
    "read or change files."
)

_IMAGE_ONLY_REASON = (
    "This is a one-shot image generation inside another agent's session. "
    "You may call generate_image, or hand the request to the built-in "
    "image-generator subagent, and nothing else. Generate the image, say "
    "where it was saved in your final reply, and do nothing else — do not "
    "read, search, send messages, or run commands."
)

#: The one subagent an image consultation may start
#: ([AG-R-37](../../../specs5/plan-ag/risks.md#ag-r-37)). From ``agy``
#: 1.5.29 the model does not call ``generate_image`` itself: it hands the
#: request to this built-in subagent, which makes the call in a
#: conversation of its own.
IMAGE_SUBAGENT = "image-generator"


def _image_generator_only(args: Any) -> bool:
    """Whether an ``invoke_subagent`` call starts only image generators.

    Both of the argument shapes ``agy`` has written are read. 1.5.29 sends
    one subagent flat, ``{"Prompt", "Role", "TypeName"}``; the October
    builds sent a ``Subagents`` list, one entry per subagent. Any entry that
    names another type refuses the whole call, and so does a list with no
    entries, because a call that starts nothing recognisable is not the
    image delegation this policy exists to allow.

    This is not what contains the subagent. The gate does that: the
    subagent's conversation is claimed under this same policy the moment
    it is announced, so it is held to the same allowlist whatever its
    type. The condition stops the consultation from starting
    a general-purpose agent that the policy would then have to refuse one
    tool at a time.
    """
    if not isinstance(args, dict):
        return False
    entries = args.get("Subagents")
    if entries is None:
        return args.get("TypeName") == IMAGE_SUBAGENT
    if "TypeName" in args and args.get("TypeName") != IMAGE_SUBAGENT:
        return False
    return (
        isinstance(entries, list)
        and bool(entries)
        and all(
            isinstance(entry, dict) and entry.get("TypeName") == IMAGE_SUBAGENT
            for entry in entries
        )
    )


#: Where ``agy`` puts an image, because the caller cannot say. Imported
#: from :mod:`aic_dc.agy.steps`, which holds both it and the locator and
#: says why the path has to be collected rather than requested. It was
#: defined here until the engine needed the same collection, and is still
#: named here — and passed explicitly to
#: :func:`~aic_dc.agy.steps.locate_generated_image` — so this module's
#: tests can redirect the directory without reaching into another one.

#: A second opinion: prose in, prose out, and web lookups along the way.
SECOND_OPINION_POLICY = StaticPolicy.of(
    {*WEB_TOOLS, *CONTROL_TOOLS},
    _WEB_ONLY_REASON,
    conditions={"read_url_content": public_url_call},
)

#: An image: ``generate_image``, which is the capability the call exists
#: for, and the delegation ``agy`` 1.5.29 makes it through
#: ([AG-R-37](../../../specs5/plan-ag/risks.md#ag-r-37)).
IMAGE_POLICY = StaticPolicy.of(
    {"generate_image", "invoke_subagent", *CONTROL_TOOLS},
    _IMAGE_ONLY_REASON,
    conditions={"invoke_subagent": _image_generator_only},
)


def _web_only_or_fail(policy: StaticPolicy) -> StaticPolicy:
    """Refuse to launch a second opinion under a policy that reaches this machine.

    The header the asking model receives says, in this app's voice, that
    the consultation could look things up on the web and had no
    repository access — and that sentence is true of
    :data:`SECOND_OPINION_POLICY` only because its entries are
    :data:`CONTROL_TOOLS`, which retrieve nothing, and :data:`WEB_TOOLS`,
    whose page read is held to public URLs. Nothing in the type system
    says so. A future edit adding a read tool "just for consultations",
    or dropping the URL condition, would leave the header asserting
    something false with every test still green: there is no refusal to
    notice and no breach to raise, because the call would be *permitted*.

    A raise rather than an ``assert``, which is not pedantry: ``assert``
    is stripped from the bytecode under ``python -O``, so an invariant
    written that way is absent from exactly the builds that run
    unattended.
    """
    extra = set(policy.allowed) - set(CONTROL_TOOLS) - set(WEB_TOOLS)
    if extra:
        raise ConsultationError(
            "A second opinion cannot be launched: its policy permits "
            + ", ".join(sorted(extra))
            + ". The answer is handed back under a header saying nothing "
            "was read from this machine, and that sentence is only true "
            "while the allowlist holds nothing beyond web lookups."
        )
    conditioned = {name for name, _ in policy.conditions}
    if "read_url_content" in policy.allowed and "read_url_content" not in conditioned:
        raise ConsultationError(
            "A second opinion cannot be launched: its policy permits "
            "read_url_content with no URL condition, so a file:// or "
            "localhost URL would read this machine."
        )
    return policy


def _missing_from_binary(
    policy: StaticPolicy, advertised: Iterable[str]
) -> tuple[str, ...]:
    """Permitted tool names this ``agy`` binary did not advertise.

    The whole of [AG-R-22](../../../specs5/plan-ag/risks.md#ag-r-22)'s
    renamed-control-tool defence, and it is a set subtraction because
    that is all the evidence supports. ``agy``'s ``init`` frame lists its
    tools by name before any prompt is sent, so this costs nothing to
    compute and nothing to run — no extra turn, no subscription spend, and
    no probe script anyone has to remember to re-run after an upgrade.

    **Empty ``advertised`` yields nothing**, per
    :attr:`~aic_dc.agy.session.AgySession.advertised_tools`: a binary that
    named no tools has told us nothing about its vocabulary, and reading
    that as *every permitted tool is missing* would fire this on every
    consultation against an older ``agy`` — an alarm on a working setup,
    which teaches a reader to ignore the next one.

    Generalised over the policy rather than written against
    :data:`CONTROL_TOOLS`, so :data:`IMAGE_POLICY` gets the same check for
    free: a renamed ``generate_image`` strands
    :meth:`AgyConsultant.generate_image` exactly the way a renamed
    ``finish`` strands a second opinion, and there is no reason for the
    first to be diagnosable and the second not.
    """
    names = frozenset(advertised)
    if not names:
        return ()
    # The web tools are a capability rather than a need: a binary without
    # them still ends its turn, and calling them missing would attach the
    # "no way to end its turn" sentence to a consultation that had one.
    # `invoke_subagent` likewise: a binary that generates images directly
    # never needs it.
    optional = WEB_TOOLS | {"invoke_subagent"}
    return tuple(sorted(frozenset(policy.allowed) - optional - names))


def _renamed_tool_note(names: Iterable[str]) -> str:
    """The sentence attached wherever an unadvertised tool explains a failure.

    One wording, two call sites — the timeout and the empty answer — since
    a reader comparing the consultation's tab against the answer handed
    back should not have to reconcile two accounts of one fact.

    It names the missing tools and stops. No advice to the asking model
    about retrying, because a rename is not transient and a retry would
    spend the same tokens for the same silence; and no guess at what the
    tool was renamed *to*, because guessing is the thing the allowlist
    exists to refuse.
    """
    return (
        f" This `agy` build does not advertise {_listed(names)}, which "
        "this consultation was permitted and needs — most likely the CLI "
        "renamed it, so the consultation had no way to end its turn. This "
        "is a version mismatch in AIC-DC rather than anything the "
        "question did wrong; tell the user."
    )


def _empty_answer_reason(translator: Any) -> str:
    """Why a consultation produced no prose, told with its tool calls in it.

    **The two surfaces have to say the same thing, and on this path they
    did not.** P28's malformed-call arm spent the whole turn on a tool
    call the vendor rejected and wrote nothing: the tab correctly showed
    ``consultation_unverified``, and the asking model was handed *"Antigravity
    returned an empty answer"* — a sentence that reads as a transport
    hiccup and invites a retry. The one surface an agent is actually
    blocked on was the surface that lost the containment event.

    It matters beyond tidiness because a call with no output is not a
    call with no effect: an unverified ``read_url_content`` can carry
    data out in a URL whether or not a page comes back, and an unverified
    ``run_command`` can write to the disk without printing. The prose
    being empty says nothing about either.
    """
    escaped = tuple(getattr(translator, "breached_tools", ()) or ())
    unknown = tuple(getattr(translator, "unverified_tools", ()) or ())
    #: Appended rather than branched on, and last, because it is a fact
    #: about the *binary* rather than about anything the consultation did:
    #: a containment failure still leads, since a tool that ran despite the
    #: policy is worse news than one that was never there to run.
    missing = tuple(getattr(translator, "unadvertised_tools", ()) or ())
    note = _renamed_tool_note(missing) if missing else ""
    opening = (
        "Antigravity returned an empty answer. The consultation ran and "
        "produced no prose, which usually means the model spent the turn "
        "reaching for tools it does not have here."
    )
    if escaped:
        return (
            f"{opening} It is not only that: {_listed(escaped)} ran despite "
            f"the policy that permits nothing beyond web lookups, so this "
            f"consultation had a containment failure as well as an empty "
            f"answer. Tell the user.{note}"
        )
    if unknown:
        return (
            f"{opening} And {_listed(unknown)} ended in a way this app "
            f"cannot account for — neither a refusal it can recognise as "
            f"its own nor a reported result — so do not treat the empty "
            f"answer as evidence that nothing happened.{note}"
        )
    return f"{opening}{note}"


@contextlib.contextmanager
def _naming_the_kept_root(config_root: Path) -> Iterator[None]:
    """Add to a failure where its working files are.

    For use inside ``roots.ephemeral(..., keep_on_error=True)``, which keeps
    the root but tells only the log.
    """
    try:
        yield
    except ConsultationError as exc:
        raise ConsultationError(
            f"{exc} Its working files are kept at {config_root} "
            "until the next start."
        ) from exc


def _listed(names: Iterable[str]) -> str:
    """``a``, ``a and b``, ``a, b and c`` — tool names for a sentence."""
    items = [str(name) for name in names if str(name)]
    if not items:
        return "a tool it did not name"
    if len(items) == 1:
        return items[0]
    return f"{', '.join(items[:-1])} and {items[-1]}"


#: A silence at least this long is logged when the frame that ends it
#: arrives, so a long consultation leaves a record of where it went quiet.
SILENCE_LOG_SECONDS = 60.0


class _FrameClock:
    """When a consultation's frames arrived, from the prompt onward.

    Exists to answer one question a timeout could not: was the model still
    sending something, or had it gone silent? On 2026-10-25 an Argon-high
    consultation ran to its 1200s bound showing only "Antigravity is
    working", and nothing recorded whether frames kept arriving — so a
    model still thinking and a hung backend (antigravity-cli #594) read the
    same. The answer decides whether an inactivity watchdog can replace the
    wall clock for slow models, which is why this measures before anything
    is built on it.
    """

    def __init__(self, clock: Any = None) -> None:
        self._now = clock or asyncio.get_running_loop().time
        self._started = self._now()
        self._last = self._started
        self._first: float | None = None
        self._longest = 0.0
        self.count = 0
        self.events: dict[str, int] = {}

    def note(self, frame: dict[str, Any]) -> None:
        now = self._now()
        gap = now - self._last
        event = str(frame.get("event") or "?") if isinstance(frame, dict) else "?"
        if gap >= SILENCE_LOG_SECONDS:
            logger.info(
                "agy consultation: silent for %.0fs, then sent %r (frame %d)",
                gap,
                event,
                self.count + 1,
            )
        self._longest = max(self._longest, gap)
        if self._first is None:
            self._first = now - self._started
        self._last = now
        self.count += 1
        self.events[event] = self.events.get(event, 0) + 1

    def summary(self) -> str:
        """One sentence, for the log and for the timeout message."""
        now = self._now()
        if self._first is None:
            return (
                f"No frame arrived in {now - self._started:.0f}s after the "
                "prompt was sent."
            )
        kinds = ", ".join(
            f"{name} ×{n}" for name, n in sorted(self.events.items())
        )
        return (
            f"{self.count} frame{'' if self.count == 1 else 's'} ({kinds}); "
            f"the first after "
            f"{self._first:.0f}s, the last {now - self._last:.0f}s ago, and "
            f"the longest silence {max(self._longest, now - self._last):.0f}s."
        )


@dataclasses.dataclass
class _Flight:
    """One consultation in flight, and what stopping it needs.

    A record per consultation rather than a slot per consultant. The
    shipped shape held one ``_session`` and one ``_cancelled`` flag for
    every consultation at once, and both were wrong for two in flight: ⏹
    on either row closed whichever process had started most recently, and
    the flag it set was then read by *both* runs, so a consultation that
    completed normally reported itself stopped.

    The caller keeps its own reference, which is what lets ``_run`` read
    ``cancelled`` after the registry entry has been dropped — the check
    that turns a closed process into "stopped before it answered" runs
    after the teardown that drops it.
    """

    #: The live session, while there is one. ``None`` until the process is
    #: up and again once it is closed.
    session: AgySession | None = None
    #: Set by :meth:`AgyConsultant.cancel`, read by the run it belongs to.
    #: Per consultation because it is the difference between a stopped
    #: answer and a finished one.
    cancelled: bool = False


class AgyConsultant:
    """One-shot ``agy`` calls, from inside a Claude Code turn.

    The same four-method contract
    :class:`~aic_dc.antigravity.consultant.Consultant` has, because
    :class:`~aic_dc.antigravity.bridge.ConsultantBridge` holds one or the
    other and must not know which.

    Parameters
    ----------
    repo_root:
        The single workspace root (AG-10). Passed to ``agy`` as
        ``--add-dir`` by the session, which is what puts the agent *in*
        the repository rather than in ``agy``'s own scratch directory —
        the actual cause of AG-R-3, and the reason a generated image can
        land somewhere the file tree can see.
    config_dir:
        Where the gate's socket and the conversation registry live. The
        same directory the engine's gate uses, because the hook reads the
        registry from one place.
    model:
        :data:`DEFAULT_MODEL`, pinned since 2026-09-09. This read "left
        unset, so it inherits the account holder's own choice, which is
        inheriting a decision rather than an accident" — and the accident
        it did not consider is that ``agy``'s model menu includes Claude
        and GPT-OSS entries, so the inherited decision could quietly make
        a *second* opinion a first one (AG-R-15). ``None`` still means
        "agy's own default" for a caller that wants it back.
    timeout_seconds:
        ``None`` by default, meaning "follow the model": resolved per
        consultation by :meth:`_resolve_timeout`, because the model is.
        A number pins it, ahead of ``app.json``, which is what tests and
        direct callers want.
    """

    def __init__(
        self,
        repo_root: Path | str,
        *,
        config_dir: Path | str | None = None,
        model: str | None = DEFAULT_MODEL,
        config: Any = None,
        executable: str = "agy",
        timeout_seconds: float | None = None,
        image_timeout_seconds: float = DEFAULT_IMAGE_TIMEOUT_SECONDS,
    ) -> None:
        self._repo_root = Path(repo_root).resolve()
        self._config_dir = Path(
            config_dir or Path.home() / ".config" / "aic-dc"
        )
        self._model = model
        self._config = config
        self._executable = executable
        self._timeout = timeout_seconds
        self._image_timeout = image_timeout_seconds
        #: Consultations in flight, by the id their caller gave them. Held
        #: so :meth:`cancel` has something to stop, and keyed rather than
        #: slotted so that ⏹ on one row cannot close another
        #: consultation's process.
        self._live: dict[str, _Flight] = {}
        #: Only for a caller that supplied no id of its own — see
        #: :meth:`_key`.
        self._minted = 0
        self._counter = 0
        # Litter from a process that was killed mid-consultation, taken out
        # here because this is the first place in the program that knows
        # where it lives. Latched to the first call — see the function.
        roots.sweep_consultations(self._config_dir)
        # And the pre-AG-21 hook in the user's own tree, for a user who
        # only ever consults and never connects the engine — the service
        # does the same on connect, and neither path can assume the other
        # ran.
        if install.retire_global():
            logger.info(
                "Removed the pre-AG-21 gate from %s: consultations run in "
                "their own root",
                install.GLOBAL_HOOKS,
            )

    def _resolve_model(self) -> str | None:
        """The model for the consultation about to run.

        **Read per consultation rather than at construction**, which is
        what makes the Settings control live. ``app.json`` is in
        ``settings.py``'s reloadable set, so a save followed by
        ``reload_app_config`` drops the cache and the next second opinion
        uses the new model — no restart, and no separate "applies on
        restart" disposition to explain in the UI.

        A construction-time ``model=`` still wins when no config was
        supplied, which is what every test and every direct caller does.
        """
        if self._config is None:
            return self._model
        try:
            return self._config.consultant_model
        except Exception:  # noqa: BLE001 - a bad config must not lose the answer
            logger.warning(
                "Could not read engines.consultant_model; using %s", self._model
            )
            return self._model

    def _resolve_timeout(self, model: str | None) -> float:
        """The bound for a consultation about to run on ``model``.

        A construction-time number first, then
        ``engines.consultant_timeout_seconds``, then the model's own
        default from :func:`timeout_for_model`. Read per consultation for
        the reason :meth:`_resolve_model` is: a bound captured at
        construction is the constant that went stale when the model became
        a Settings control.
        """
        if self._timeout is not None:
            return float(self._timeout)
        if self._config is not None:
            try:
                chosen = getattr(self._config, "consultant_timeout_seconds", None)
            except Exception:  # noqa: BLE001 - a bad config must not lose the answer
                logger.warning(
                    "Could not read engines.consultant_timeout_seconds; "
                    "using the model's default"
                )
                chosen = None
            if chosen is not None:
                return float(chosen)
        return timeout_for_model(model)

    # ------------------------------------------------------------------
    # What the bridge asks before it offers the tools
    # ------------------------------------------------------------------

    @property
    def credentials(self) -> Credentials:
        """Who pays, in the shape the browser already renders.

        Not a Gemini key and not a Vertex project: ``agy`` holds its own
        OAuth, which is the entire reason this transport exists (AG-14).
        Reported through the same object so the Context tab and the log
        line naming the credential source need no branch.
        """
        return agy_credentials(shutil.which(self._executable) is not None)

    @property
    def gate_status(self) -> dict[str, Any]:
        """Whether a consultation *could* be gated, from the one authority.

        **Not an installation state any more** (AG-21). A consultation gets
        a fresh config root and writes its own hook into it, so there is no
        standing file whose contents could be reported — asking
        :func:`~aic_dc.agy.install.status` about a directory that will not
        exist until the next consultation starts would answer ``absent``
        for a gate that is going to work perfectly.

        What is reportable is whether the command would run, which is the
        thing that actually failed in the frozen-binary incident. ``ready``
        or ``unrunnable``.
        """
        report = dict(install.installable(self._config_dir))
        report["agy_present"] = shutil.which(self._executable) is not None
        return report

    @property
    def available(self) -> bool:
        """Whether a consultation can be attempted at all.

        **Two conditions, and the second is not a nicety.** Without a hook
        that runs, our claim on the conversation means nothing: the gate
        would never be asked, and a consultation would run as an unreviewed
        agent with the binary's whole tool set and the repository as its
        cwd. AG-9's "hidden rather than stubbed" is the mild reason to
        answer false here; AG-5 is the real one.

        The second condition used to read ``state == "current"`` against
        the user's global hooks file. It reads ``state == "ready"`` against
        a probe now, because AG-21 moved the file into a root that is
        created per consultation — the question changed from *is it
        installed* to *will it install*.
        """
        return (
            shutil.which(self._executable) is not None
            and self.gate_status.get("state") == "ready"
        )

    def make_translator(
        self, request_id: str, agent_id: str | None = None
    ) -> AgyTranslator:
        """The pump this transport's raw frames must go through.

        The bridge builds the tab and needs a translator for it, and the
        translator that can read these frames is this one — so it asks
        the consultant rather than naming a class. That is the whole of
        what makes :class:`~aic_dc.antigravity.bridge.ConsultantBridge`
        transport-agnostic: one event vocabulary reaching the browser,
        two readers producing it, and no branch in between.
        """
        return AgyTranslator(request_id, agent_id=agent_id)

    # ------------------------------------------------------------------
    # Consultations
    # ------------------------------------------------------------------

    def _key(self, consultation_id: str | None) -> str:
        """The registry key for one consultation.

        The caller's own id whenever there is one, because that is what ⏹
        sends: the bridge mints it for the row, so a stop can only reach
        the right process if both sides agree on the name. A direct caller
        — a probe, a test — has no row and no id, and gets a minted key so
        that two of them still cannot collide in the registry.

        **Not read off the observer**, though the observer is threaded
        through the same calls and could carry it. The observer is a sink,
        and no sink here is load-bearing: a consultation with no browser
        attached must still be stoppable, so identity arrives as an
        argument rather than as a property of who happens to be watching.
        """
        if consultation_id:
            return str(consultation_id)
        self._minted += 1
        return f"local-{id(self):x}-{self._minted}"

    async def second_opinion(
        self,
        question: str,
        context: str = "",
        observer: Any = None,
        consultation_id: str | None = None,
    ) -> str:
        """Ask Antigravity one question and return its answer as text.

        Web lookups and no repository access (AG-36) — ``context`` is how
        the caller supplies what it already read. Two independent agents
        disagreeing about a diff is information; one agent given a second
        chance to browse the repository is not. A datasheet or a changelog
        is another matter, and that is what the web tools are for.

        ``consultation_id`` is what :meth:`cancel` will be given for this
        call, and omitting it means "nothing will ask for this one by
        name".
        """
        question = (question or "").strip()
        if not question:
            raise ConsultationError("A second opinion needs a question to answer.")

        prompt = question if not context.strip() else f"{question}\n\n{context.strip()}"
        # **One config root per consultation, removed when it ends**
        # (AG-21). A consultation has no history, no resumption and no
        # second turn, so it has no use for a root that outlives it — and
        # a fresh one means two consultations cannot collide over the one
        # file that decides what their agent may do. Kept when it fails, as
        # the image root is: AG-R-36's root went with the nineteen minutes
        # that ended in an overflow, and an empty answer is checked inside
        # the block so it counts as a failure here too.
        model = self._resolve_model()
        with roots.ephemeral(self._config_dir, keep_on_error=True) as config_root:
            with _naming_the_kept_root(config_root):
                translator, _ = await self._run(
                    prompt,
                    policy=_web_only_or_fail(SECOND_OPINION_POLICY),
                    observer=observer,
                    model=model,
                    timeout=self._resolve_timeout(model),
                    config_root=config_root,
                    consultation_id=consultation_id,
                )
                answer = translator.response_text().strip()
                if not answer:
                    raise ConsultationError(_empty_answer_reason(translator))
        return answer

    async def generate_image(
        self,
        prompt: str,
        output_name: str = "",
        aspect_ratio: str = "",
        observer: Any = None,
        consultation_id: str | None = None,
    ) -> ImageResult:
        """Generate an image, collect it into the repository, and verify it.

        The capability AG-1 exists for, on the account that can pay for
        it. The verification is
        :func:`~aic_dc.antigravity.consultant.verify_image_write` — shared
        with the SDK path rather than restated, because "the tool said it
        succeeded" is not evidence on *either* transport and AG-R-3 was
        measured on this one.

        **Collected, not requested**, and that is the correction the first
        real run bought. ``agy``'s ``generate_image``
        takes a *name*, not a path, so asking it to write inside the
        repository asks for something the tool cannot do — and the first
        run showed what the model does when asked anyway: it reached for
        ``run_command`` to move the file, which the policy denied and
        should. So the prompt no longer asks, and the file is copied here
        afterwards, where the file tree and the viewer can reach it.

        The caller's ``output_name`` therefore names the file rather than
        placing it, and **the extension the harness actually produced
        wins**: asking for ``icon.png`` and receiving JPEG bytes yields
        ``icon.jpg``, because a ``.png`` holding a JPEG is a second lie
        told to make the first one tidy.

        **The call may not be on this stream at all.** From ``agy`` 1.5.29
        the model hands the request to the ``image-generator`` subagent,
        whose steps go to a conversation of its own, so the
        ``generate_image`` call is read back from that subagent's
        transcript (:func:`_delegated_image_call`). The picture still lands
        in *this* conversation's directory, measured 2026-12-11, so it is
        collected from the same place either way
        ([AG-R-37](../../../specs5/plan-ag/risks.md#ag-r-37)).
        """
        prompt = (prompt or "").strip()
        if not prompt:
            raise ConsultationError("Image generation needs a prompt.")

        instruction = [prompt]
        if output_name.strip():
            instruction.append(f"Name the image {Path(output_name.strip()).stem}.")
        if aspect_ratio.strip():
            instruction.append(f"Use aspect ratio {aspect_ratio.strip()}.")
        instruction.append(
            "Generate the image and then stop. Do not try to move, copy or "
            "save it anywhere — that is done for you."
        )

        # The root has to outlive the turn by exactly one step: the image
        # is *collected* rather than requested, so it is still inside this
        # root when `agy` exits. Collecting after the `with` would tidy the
        # picture away before copying it. Kept when anything here raises,
        # because those errors name a directory inside it and a reader who
        # goes to look should find something there.
        # Never shorter than a text consultation on the same model: the
        # image loop runs on that model too, so a slow model is slow here.
        model = self._resolve_model()
        image_timeout = max(self._image_timeout, self._resolve_timeout(model))
        with (
            roots.ephemeral(self._config_dir, keep_on_error=True) as config_root,
            _naming_the_kept_root(config_root),
        ):
            translator, frames = await self._run(
                " ".join(instruction),
                policy=IMAGE_POLICY,
                observer=observer,
                model=model,
                timeout=image_timeout,
                config_root=config_root,
                consultation_id=consultation_id,
            )
            summary = translator.response_text().strip()
            call = _image_call(frames) or _delegated_image_call(
                frames, roots.brain_dir(config_root)
            )
            if call is None:
                # No tool call at all: the honest reading is that prose
                # claimed a picture nobody generated, which is what this
                # wording says.
                return verify_image_write("", self._repo_root, summary)
            failure = _image_failure(call)
            if failure:
                # The call was made and did not produce a picture, which
                # is neither "nothing was called" nor "generated and lost":
                # collecting here would blame the collector for a refusal.
                said = f" Antigravity said: {summary}" if summary else ""
                raise ConsultationError(f"{failure}{said}")
            collected = self._collect(call, frames, output_name, config_root)
            _show_collected(observer, translator, call, collected)
            summary = _without_scratch_paths(summary, config_root, collected, self._repo_root)
        return verify_image_write(collected, self._repo_root, summary)

    def _collect(
        self,
        call: dict[str, Any],
        frames: list[dict[str, Any]],
        output_name: str,
        config_root: Path,
    ) -> str:
        """Copy the generated image into the repository, and say where.

        Raises rather than returning ``""`` when the file cannot be found,
        because the two failures send a reader to different places: an
        empty path means *no image was generated*, and this means *one was
        generated and we could not collect it* — which is a defect in this
        function or a change in where ``agy`` writes, not a failed turn.
        """
        conversation_id = _conversation_id(frames)
        info = call.get("tool_info")
        info = info if isinstance(info, dict) else {}
        params = info.get("parameters")
        params = params if isinstance(params, dict) else {}
        image_name = str(params.get("ImageName") or params.get("image_name") or "")

        # `allow_newest` because a consultation is one process holding one
        # conversation for the length of one call, so nothing else writes
        # into that directory. The engine, whose conversation outlives the
        # turn, must not pass it.
        brain = roots.brain_dir(config_root)
        source = locate_generated_image(
            brain, conversation_id, image_name, allow_newest=True
        )
        if source is None:
            raise ConsultationError(
                f"Antigravity reported generating an image named "
                f"{image_name!r} and it could not be found under "
                f"{brain / (conversation_id or '?')}. "
                "Its generate_image call reported no error, so either the "
                "image was never written or it was written somewhere this "
                "app does not look."
            )

        relative = Path(output_name.strip() or source.name)
        destination = (self._repo_root / relative).with_suffix(source.suffix)
        try:
            destination = destination.resolve()
        except OSError as exc:
            raise ConsultationError(
                f"Could not resolve a destination for the image: {exc}"
            ) from exc
        if not destination.is_relative_to(self._repo_root):
            # The caller's own name escaped the repository. Distinguished
            # from AG-R-3 deliberately: nothing was diverted, we were asked
            # to put it there.
            raise ConsultationError(
                f"The requested image name resolves to {destination}, outside "
                f"the repository at {self._repo_root}."
            )
        try:
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)
        except OSError as exc:
            raise ConsultationError(
                f"Antigravity generated {source} and it could not be copied "
                f"into the repository: {exc}"
            ) from exc
        return str(destination)

    async def cancel(self, consultation_id: str | None = None) -> bool:
        """Stop a running consultation. Safe when there is none.

        **This kills the process, where the engine's ⏹ deliberately does
        not.** ``AgySession.cancel`` starves a turn by refusing its tool
        calls, because ending the process there would end a *session* the
        user is still holding — and it states its own limit: a turn
        producing only prose asks permission for nothing and cannot be
        starved.

        A consultation is one process for one call, so that trade is not
        the one in front of us: there is no session to lose, and starving
        would be exactly useless here since a second opinion is prose by
        construction and is already allowed nothing. Killing is the only
        thing that stops it, and it stops it completely.

        **Named, because a row is named.** ⏹ is pressed on one row and
        sends that row's task id, so this kills that consultation's process
        and no other — which matters more here than on the SDK transport,
        because what is stopped is a subprocess and stopping the wrong one
        loses an answer the user was waiting for. An unknown id returns
        ``False``, which ``stop_task`` renders as ``not_running``.

        ``None`` stops every live consultation, which is what a caller
        holding no id means: a probe or a test drives one at a time. The
        bridge never sends it.
        """
        if consultation_id is None:
            flights = list(self._live.values())
        else:
            flight = self._live.get(str(consultation_id))
            flights = [flight] if flight is not None else []
        stopped = False
        for flight in flights:
            session = flight.session
            if session is None:
                continue
            # Flagged before the close, and on the flight rather than on
            # the consultant: the run this belongs to reads it to tell a
            # process that was killed from one that finished, and a shared
            # flag told every concurrent run the same story.
            flight.cancelled = True
            try:
                await session.close()
            except Exception:  # noqa: BLE001 - a cancel that fails is not fatal
                logger.exception("Stopping the agy consultation failed")
                continue
            stopped = True
        return stopped

    # ------------------------------------------------------------------
    # The single call site
    # ------------------------------------------------------------------

    async def _run(
        self,
        prompt: str,
        *,
        policy: StaticPolicy,
        observer: Any,
        model: str | None,
        timeout: float,
        config_root: Path,
        consultation_id: str | None = None,
    ) -> tuple[AgyTranslator, list[dict[str, Any]]]:
        """Spawn, ask one thing, drain it, and shut down.

        The whole subprocess surface this module touches, in one method,
        so the boundary is checkable by reading it rather than the file.

        The translator is the *bridge's*, so the frames are translated
        exactly once and the tab and the answer are two readings of one
        pass.

        **The sink is resolved once, here, and never consulted again.**
        This loop used to ask ``if observer is not None`` per frame and
        translate for itself when the answer was no — which made the
        presence of a browser decide which code assembled the reply, and
        two assemblers of one answer are two things that can disagree.
        They did: ``specs5/known-issues.md`` § *An empty consultation tab*.
        The bridge now always supplies an observer, and the fallback below
        is construction rather than a branch, so a direct caller passing
        ``None`` gets the same single pass with nothing attached to it.
        """
        if not self.available:
            raise ConsultationError(self._unavailable_reason())

        translator = (
            getattr(observer, "translator", None) or self.make_translator("")
        )
        # **Here rather than in `make_translator`, because this is the only
        # place the policy and the translator are both in scope.** It is
        # what lets the pump say what a failed call cost the answer
        # without reading `agy`'s error prose: a tool that is not on this
        # list cannot have run, so a failed call of one retrieved nothing,
        # and a card for it is finished whatever state word arrives
        # afterwards (AG-R-22).
        #
        # The policy's `MARK` used to be passed with it, to separate calls
        # *this app* refused from ones that failed before reaching the
        # gate. It was the wrong instrument for both jobs it was given —
        # see `AgyTranslator._is_barred`. It came back for the narrower of
        # the two, and came back *stamped*: the mark is a fixed string
        # that this repository's own files contain, so recognising a
        # refusal by it is a content test that a gate failure plus a read
        # of this source would pass. `stamped()` mints a token for this
        # consultation alone and puts it at the head of every refusal the
        # gate sends, which is the same test made unforgeable.
        policy = policy.stamped()
        translator.note_consultation(policy.allowed, policy.refusals)
        #: One call per frame, whoever is or is not watching. An observer
        #: translates *and* pushes; a bare translator only translates.
        feed = observer if observer is not None else translator.translate
        frames: list[dict[str, Any]] = []

        # **No `config_root`, deliberately** (AG-24). The master's gate is
        # given one so that `agy`'s read of its own MCP tool schema is
        # admitted by policy rather than by nothing having scoped reads yet;
        # a consultation is given none, so that admission does not exist
        # here. Two reasons, and either would be enough: a consultation is
        # offered no MCP server, so it has no schema to read; and a read
        # granted around the static policy would falsify the header the
        # asking model is handed — see `_web_only_or_fail`.
        gate = AgyGateServer(
            self._socket_path(), policy=policy, config_dir=self._config_dir
        )
        # **The hook goes into this consultation's own root** (AG-21). It
        # used to rely on the entry in the user's global
        # `~/.gemini/config/hooks.json`, which is what made the gate's
        # correctness a property of somebody else's configuration file —
        # and what forced the fail-open fallback, since a hook that could
        # not run would otherwise have broken the user's own interactive
        # sessions. Written per root rather than once, because the root is
        # new every time and an unhooked root is an ungated agent.
        report = install.install(self._config_dir, path=roots.hooks_file(config_root))
        if report.get("state") != "current":
            raise ConsultationError(
                "The consultation could not be gated: "
                + str(report.get("detail") or report.get("state"))
                + " Antigravity is not run without a gate, because the "
                "policy that denies it tools is the gate."
            )
        session = AgySession(
            self._repo_root,
            gate=gate,
            # Resolved by the caller, once, so the bound and the model it
            # was chosen for cannot disagree after a mid-call config save.
            model=model,
            executable=self._executable,
            config_root=config_root,
        )
        # This consultation's own record, registered from here rather than
        # from the top of the method because until there is a process there
        # is nothing for ⏹ to stop — which is what the cleared slot used to
        # say, and it said it for every consultation at once. Held locally
        # as well: the two `cancelled` checks below read it, and one of them
        # runs after the teardown has dropped the entry.
        key = self._key(consultation_id)
        flight = _Flight(session=session)
        self._live[key] = flight
        stream: Any = None
        clock: _FrameClock | None = None
        loop = asyncio.get_running_loop()
        ceiling = max(CONSULTATION_CEILING_SECONDS, timeout)
        hard_deadline = loop.time() + ceiling
        watchdog: asyncio.Timeout | None = None

        def rearm() -> None:
            # The silence bound from now, never past the ceiling.
            watchdog.reschedule(min(loop.time() + timeout, hard_deadline))

        try:
            async with asyncio.timeout(timeout) as watchdog:
                await session.start()
                # **The handshake is the only free look at the vendor's
                # vocabulary** (AG-R-22). `init` has arrived and no prompt
                # has been sent, so comparing the allowlist against what
                # `agy` says it has costs no turn and no subscription
                # spend. What it buys is a name for the worst silent
                # failure this transport has: if the CLI renames `finish`,
                # every consultation runs to the bridge timeout with
                # nothing to show for the tokens, and neither the tab nor
                # the answer would have said why.
                #
                # Nothing is permitted or refused on the strength of it.
                # See `_missing_from_binary` and
                # `AgyTranslator.note_unadvertised`.
                missing = _missing_from_binary(policy, session.advertised_tools)
                if missing:
                    logger.warning(
                        "This agy build does not advertise %s, which this "
                        "consultation permits. If it renamed the tool, the "
                        "consultation cannot end its own turn and will run "
                        "to the timeout (AG-R-22).",
                        ", ".join(missing),
                    )
                    translator.note_unadvertised(missing)
                stream = session.stream_frames(prompt)
                clock = _FrameClock()
                # From the prompt, not from the spawn: `init` has its own
                # bound, and a slow start should not eat the model's.
                rearm()
                async for frame in stream:
                    rearm()
                    clock.note(frame)
                    frames.append(frame)
                    # The only pass over the stream. `response_text()`
                    # reads back what this accumulated, so skipping it for
                    # any reason shortens the answer and not just the tab.
                    feed(frame)
        except TimeoutError as exc:
            # The one place a renamed control tool actually shows up, and
            # until 2026-09-14 the place that said least about it: a
            # consultation with no way to end its turn reaches exactly this
            # line, and "did not answer within 120s" is indistinguishable
            # from a slow model. Read off the translator rather than
            # recomputed, so the tab and the answer cannot disagree.
            missing = tuple(getattr(translator, "unadvertised_tools", ()) or ())
            # Which bound fired, because they mean different things: a
            # silence is a model that stopped sending, the ceiling is one
            # that never stopped.
            when = watchdog.when() if watchdog is not None else None
            if when is not None and when >= hard_deadline:
                what = (
                    f"Antigravity was still working after {ceiling:.0f}s, "
                    "the most one consultation may run."
                )
            elif clock is not None and clock.count:
                what = (
                    f"Antigravity went quiet: nothing arrived for "
                    f"{timeout:.0f}s after its last frame."
                )
            else:
                what = f"Antigravity did not answer within {timeout:.0f}s."
            raise ConsultationError(
                f"{what} The consultation was abandoned and its process "
                "stopped."
                + (_renamed_tool_note(missing) if missing else "")
                # What the stream did while the clock ran, so "still
                # thinking" and "went silent" stop reading the same.
                + (f" {clock.summary()}" if clock is not None else "")
            ) from exc
        except AgyNotInstalledError as exc:
            raise ConsultationError(str(exc)) from exc
        except PromptNotSentError as exc:
            raise ConsultationError(
                f"The consultation could not be started: {exc}"
            ) from exc
        except ConsultationError:
            raise
        except Exception as exc:  # noqa: BLE001 - reported as prose, always
            if flight.cancelled:
                raise ConsultationError(
                    "The consultation was stopped before it answered."
                ) from exc
            raise ConsultationError(
                f"The consultation failed: {' '.join(str(exc).split())[:400]}"
                # How far it got, for every failure and not only a timeout:
                # AG-R-36's overflow came after nineteen minutes of frames,
                # and the message said nothing of them.
                + (f" {clock.summary()}" if clock is not None else "")
            ) from exc
        finally:
            # Dropped before the teardown, so ⏹ cannot aim a close at a
            # session that is already closing — and cannot report
            # `stopping` for a consultation that is over.
            self._live.pop(key, None)
            if clock is not None:
                logger.info("agy consultation ended: %s", clock.summary())
            if stream is not None:
                # A timeout abandons the loop mid-frame, and an async
                # generator left suspended runs its `finally` whenever the
                # collector gets to it. Closed here so the turn latch is
                # released before the process is.
                await stream.aclose()
            # Closes the process *and* the gate, which releases the
            # registry claim. A consultation that left its claim standing
            # would make the hook deny the user's own next `agy` session
            # on a socket nobody is listening to.
            await session.close()

        if flight.cancelled:
            raise ConsultationError("The consultation was stopped before it answered.")
        return translator, frames

    def _socket_path(self) -> Path:
        """A socket of its own, per consultation, and a *short* one.

        Not under ``config_dir`` beside the engine's
        ``agy-sessions/gate.sock``, and the reason is a hard limit rather
        than a preference: a unix socket path is bounded at around 107
        bytes by ``sockaddr_un``, and exceeding it fails at ``bind`` with
        ``AF_UNIX path too long`` — which surfaces here as a consultation
        that failed for no reason the user can act on. The engine's path
        is short because ``~/.config/aic-dc`` is short; nothing guarantees
        that, since ``config_dir`` is configurable, and a consultation
        adds two more path segments on top of it.

        So it lives in the system temp directory under a name built from
        the process, the object and a counter — unique enough for two
        bridges in one process, and short whatever the user's
        configuration looks like. Nothing persists: the socket exists for
        one call and :meth:`AgyGateServer.stop` unlinks it. The registry
        entry carries this path to the hook, so where it lives is
        immaterial as long as both processes can reach it.

        Found by a test whose ``tmp_path`` was long enough to trip the
        limit, which is the cheapest possible way to have learned it.
        """
        self._counter += 1
        return Path(tempfile.gettempdir()) / (
            f"aic-dc-c{os.getpid()}-{id(self):x}-{self._counter}.sock"
        )

    def _unavailable_reason(self) -> str:
        """Why this could not run, in the words the model should relay."""
        if shutil.which(self._executable) is None:
            return (
                f"{self._executable!r} is not on PATH, so the Antigravity "
                "consultant cannot run over the CLI transport."
            )
        report = self.gate_status
        return (
            "The AIC-DC permission gate cannot run here (it reports "
            f"{report.get('state')!r}), so a consultation could not be "
            "gated before it ran. "
            + str(report.get("detail") or "")
        ).strip()


def choose_consultant(
    repo_root: Path | str,
    *,
    config_dir: Path | str | None = None,
    transport: str = "auto",
    enabled: Iterable[str] | None = None,
    config: Any = None,
) -> tuple[Any, str]:
    """The consultant to mount, and one sentence saying why.

    Returns ``(None, reason)`` when neither transport can run, and the
    reason is written to be *logged at the user*: the first version of the
    SDK mount told a user who already had a key to go and set one, which
    is a diagnostic that sends someone to fix the wrong thing.

    **Why this lives in the ``agy`` package** rather than beside the SDK
    consultant it also constructs: ``agy`` already imports ``antigravity``
    and the reverse would be a cycle. The choice belongs above both, and
    of the two packages only this one is above the other.

    ``auto`` prefers ``agy`` whenever it can run, because the alternative
    is a metered key whose free tier cannot generate an image at all.
    It falls through to the SDK when the CLI is absent or its gate is not
    installed — a fallback rather than a refusal, since a second opinion
    on a metered key is still a second opinion.

    ``enabled`` is AG-17's engine policy, and the two arguments compose by
    **intersection**: the policy decides *whether* this install may reach
    Antigravity at all, ``transport`` decides *which* way given that it
    may. So naming a transport the policy excludes yields no consultant
    rather than an override — a preference cannot widen a policy, which is
    the only ordering that makes the policy one.

    Consulting it here rather than at the mount point is deliberate. This
    function is where "can we reach Antigravity" is already answered, and
    a second place asking the same question is a second place that can
    forget to.
    """
    from aic_dc import capabilities
    from aic_dc.antigravity.consultant import Consultant

    permitted = (
        set(capabilities.ENGINES) if enabled is None else {str(n) for n in enabled}
    )
    if not permitted & {capabilities.AGY, capabilities.ANTIGRAVITY}:
        return None, (
            "app.json's engines.enabled does not permit any Antigravity "
            "engine, so this install offers no second opinion and no image "
            "generation. This is a configured policy rather than a missing "
            "credential (AG-17)."
        )

    agy_consultant = AgyConsultant(repo_root, config_dir=config_dir, config=config)
    sdk_consultant = Consultant(repo_root)
    if capabilities.AGY not in permitted:
        # Reported as unusable for the same reason a missing binary is,
        # and through the same channel: every caller below already knows
        # how to say why a transport is not available, and a policy is
        # one more why.
        agy_consultant = _Excluded(
            "app.json's engines.enabled does not permit the agy transport"
        )
    if capabilities.ANTIGRAVITY not in permitted:
        sdk_consultant = _Excluded(
            "app.json's engines.enabled does not permit the Antigravity SDK "
            "transport"
        )

    if transport == "agy":
        if agy_consultant.available:
            return agy_consultant, "the agy CLI, named by app.json"
        return None, (
            "app.json names the agy consultant transport, and "
            f"{agy_consultant._unavailable_reason()}"
        )
    if transport == "sdk":
        if sdk_consultant.available:
            return sdk_consultant, "the Antigravity SDK, named by app.json"
        return None, (
            "app.json names the SDK consultant transport, and "
            f"{_sdk_reason(sdk_consultant)}"
        )

    if agy_consultant.available:
        return agy_consultant, (
            "the agy CLI, on the account's own subscription — preferred "
            "over an API key because a free-tier key cannot generate "
            "images at all (AG-12)"
        )
    if sdk_consultant.available:
        return sdk_consultant, (
            "the Antigravity SDK on a Gemini key; the agy transport was "
            f"not usable because {agy_consultant._unavailable_reason()}"
        )
    return None, (
        "neither transport is usable: "
        f"{agy_consultant._unavailable_reason()} And "
        f"{_sdk_reason(sdk_consultant)}"
    )


def _sdk_reason(consultant: Any) -> str:
    """Why the SDK consultant cannot run, in one clause.

    The SDK consultant has no ``_unavailable_reason`` of its own — its
    two absences are AG-R-8's missing credential and AG-R-10's missing
    wheel, and it reports them through ``credentials.source`` and
    ``sdk_installed()`` rather than as a sentence. Composed here rather
    than added there, because this is the only caller that has to
    explain a *choice* between transports.
    """
    excluded = getattr(consultant, "reason", None)
    if excluded:
        return f"{excluded}."
    return (
        "the SDK transport has no Gemini API key or Vertex project, or no "
        "google-antigravity wheel to run one with (AG-R-8, AG-R-10)."
    )


class _Excluded:
    """A transport the engine policy does not permit (AG-17).

    Stands where a consultant would, answering the two questions the
    chooser asks of one — ``available`` and why not — so a policy
    exclusion travels the same path as a missing binary instead of
    needing a branch at every comparison. It has no other methods,
    deliberately: anything that got hold of one of these and tried to
    consult with it should fail loudly rather than silently do nothing.
    """

    available = False

    def __init__(self, reason: str) -> None:
        self.reason = reason

    def _unavailable_reason(self) -> str:
        return self.reason


def _image_call(frames: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The last ``generate_image`` step in a consultation, or ``None``.

    **Not** :func:`~aic_dc.claude_code.messages.files_written_by`, which is
    what this used to be and which is a table of tools to their *path
    arguments*. ``generate_image`` has none on either transport, so the
    shared table cannot answer this question and adding a third spelling to
    it would encode the wrong belief rather than fix it. See
    :func:`~aic_dc.agy.roots.brain_dir`.

    The last one wins because a turn may generate more than once and the
    caller asked for an image, singular — the most recent is the one the
    prose is about.

    **Folded across the step's frames**, because one call arrives as
    several ``step_update`` frames sharing a ``step_index`` and the last of
    them need not repeat what the first said: a settling frame that omits
    ``parameters`` left this reading ``ImageName`` as ``''``. The latest
    state, error and output win; parameters are kept from whichever frame
    carried them.
    """
    found: dict[str, Any] | None = None
    found_index: Any = object()
    for frame in frames:
        step = unwrap(frame, "step_update")
        if step is None or step.get("step_type") != "tool":
            continue
        info = step.get("tool_info")
        info = info if isinstance(info, dict) else {}
        if str(step.get("tool_name") or info.get("name") or "") != "generate_image":
            continue
        index = step.get("step_index")
        earlier = found if found is not None and index == found_index else None
        found_index = index
        if earlier is None:
            found = {**step, "tool_info": dict(info)}
            continue
        merged = {**earlier["tool_info"], **info}
        params = info.get("parameters")
        if not isinstance(params, dict) or not params:
            merged["parameters"] = earlier["tool_info"].get("parameters")
        found = {**earlier, **step, "tool_info": merged}
    return found


def _delegated_image_call(
    frames: list[dict[str, Any]], brain_dir: Path
) -> dict[str, Any] | None:
    """The ``generate_image`` call a subagent made for this consultation.

    ``agy`` 1.5.29 delegates image generation to its ``image-generator``
    subagent, and **the subagent's steps never reach the parent's stream**
    (the finding :mod:`aic_dc.agy.subagents` was written for). So
    :func:`_image_call` finds nothing on a successful delegated generation,
    and the consultation used to report *"generated no image file"* about
    a picture sitting in its own directory. The parent's ``subagent`` step
    names each child's conversation, and each child's transcript holds the
    call and its result. Both were measured on 2026-12-11
    ([AG-R-37](../../../specs5/plan-ag/risks.md#ag-r-37)).

    Returns the same shape :func:`_image_call` does, so
    :func:`_image_failure` and :meth:`AgyConsultant._collect` read it
    unchanged. Every child is read, not only those typed
    ``image-generator``, because :data:`IMAGE_POLICY` refuses any other
    type before it starts.

    **The last call that succeeded wins, and only then the last call.** The
    parent retries: the 2026-12-11 probe started a second subagent after
    the first hit a 503. A success followed by a failed retry still left a
    picture to collect, and reporting the failure would discard it.
    """
    children: list[str] = []
    for frame in frames:
        step = unwrap(frame, "step_update")
        if step is None or step.get("step_type") != "subagent":
            continue
        for entry in subagent_entries(step):
            child = entry.get("conversation_id")
            if isinstance(child, str) and child and child not in children:
                children.append(child)
    calls: list[dict[str, Any]] = []
    for child in children:
        path = subagents.transcript_path(child, brain_dir=brain_dir)
        if path is not None:
            calls.extend(_transcript_image_calls(subagents.read_records(path), child))
    if not calls:
        return None
    succeeded = [call for call in calls if call["state"] == "DONE"]
    return (succeeded or calls)[-1]


def _transcript_image_calls(
    records: list[dict[str, Any]], conversation_id: str
) -> list[dict[str, Any]]:
    """Every ``generate_image`` call in one transcript, with its outcome.

    A call is one entry in a ``PLANNER_RESPONSE`` record's ``tool_calls``,
    and its result is the first later record whose ``step_index`` is the
    call's own plus one plus the entry's position, which is the arithmetic
    :mod:`aic_dc.agy.subagents` reads results by. On 1.5.29 a failed result
    carries ``status: "ERROR"`` and an ``error`` string; a successful one
    carries ``status: "DONE"`` and its prose.

    A call with no result record keeps an empty ``state``, which
    :func:`_image_failure` reads as no failure, so the picture is still
    looked for. That is a transcript read a moment before its last line
    was written, and the file on disk is better evidence than its absence.
    """
    calls: list[dict[str, Any]] = []
    pending: dict[int, dict[str, Any]] = {}
    for record in records:
        index = record.get("step_index")
        if isinstance(index, int) and index in pending:
            call = pending.pop(index)
            status = str(record.get("status") or "")
            error = record.get("error")
            if error or status == "ERROR":
                call["state"] = "ERROR"
                call["tool_info"]["error"] = error or "no reason was given"
            else:
                call["state"] = status
                call["tool_info"]["output"] = str(record.get("content") or "")
        if record.get("type") != "PLANNER_RESPONSE" or not isinstance(index, int):
            continue
        tool_calls = record.get("tool_calls")
        if not isinstance(tool_calls, list):
            continue
        for position, entry in enumerate(tool_calls):
            if not isinstance(entry, dict) or entry.get("name") != "generate_image":
                continue
            args = entry.get("args")
            call = {
                "state": "",
                "conversation_id": conversation_id,
                "tool_info": {
                    "name": "generate_image",
                    "parameters": dict(args) if isinstance(args, dict) else {},
                },
            }
            calls.append(call)
            pending[index + 1 + position] = call
    return calls


def _show_collected(
    observer: Any, translator: AgyTranslator, call: dict[str, Any], path: str
) -> None:
    """Put the collected image's card in the consultation's tab.

    Rendering only, so it never fails the consultation: the image is
    already in the repository and verified next, whatever happens here.
    An observer without ``push`` is a direct caller with no tab.
    """
    push = getattr(observer, "push", None)
    if not callable(push):
        return
    try:
        push(translator.image_collected(call, path))
    except Exception:  # noqa: BLE001 - a tab is worth less than an image
        logger.exception("Could not show the collected image %s in its tab", path)


def _without_scratch_paths(
    summary: str, config_root: Path, collected: str, repo_root: Path
) -> str:
    """The model's closing words, with its links into the root replaced.

    ``agy`` ends a generation by linking the file where *it* saved it,
    inside this consultation's root, as a ``file://`` URL. Measured
    2026-12-12 through the app:
    ``[red_circle_….jpg](file:///…/consultations/c-61wa_du8/…/red_circle_….jpg)``.
    That root is deleted as soon as this call returns, so the link handed
    the asking model a dead path beside the real one. Each such path is
    replaced with the repository path the image was copied to.
    """
    if not summary:
        return summary
    try:
        shown = str(Path(collected).resolve().relative_to(repo_root))
    except ValueError:
        shown = collected
    root = re.escape(str(config_root))
    # A path ends at whitespace or a closing bracket or quote, and never on
    # punctuation: in "saved at /…/red_circle.jpg." the full stop is the
    # sentence's.
    pattern = rf"(?:file://)?{root}(?:[^\s)\]>\"'`]*[^\s)\]>\"'`.,;:!?])?"
    return re.sub(pattern, lambda _match: shown, summary)


def _image_failure(call: dict[str, Any]) -> str:
    """Why a ``generate_image`` call produced no picture, or ``""``.

    Read before anything is collected, so that a call ``agy`` reported as
    failed — a rejected aspect ratio, a refused prompt, a quota — is told
    as that, with the vendor's reason, rather than as an image that went
    missing after a successful generation.
    """
    info = call.get("tool_info")
    info = info if isinstance(info, dict) else {}
    state = str(call.get("state") or "")
    if state == "ERROR" or "error" in info:
        reason = _error_message(info) or "no reason was given"
        return f"Antigravity's generate_image call failed: {reason}."
    if state == "CANCELED":
        return "Antigravity's generate_image call was cancelled."
    if state and state not in TERMINAL_STATES:
        return (
            f"Antigravity's generate_image call never finished (its last "
            f"reported state was {state})."
        )
    return ""


def _conversation_id(frames: list[dict[str, Any]]) -> str:
    """The conversation these frames belong to, from whichever carries it.

    Three frame shapes carry it and they disagree about depth: ``init``
    has it at the top level, ``result`` inside its payload, and a
    ``step_update`` inside the step. Read from all of them rather than
    from the session, because what has to match is the directory ``agy``
    named after *this* conversation.
    """
    for frame in frames:
        nested = [value for value in frame.values() if isinstance(value, dict)]
        for candidate in (frame, *nested):
            found = candidate.get("conversation_id")
            if isinstance(found, str) and found:
                return found
    return ""


