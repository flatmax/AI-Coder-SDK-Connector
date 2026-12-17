"""Reading a mirrored transcript back as something a browser can render.

The store holds the CLI's own transcript, verbatim and opaque. This module
turns it into the ``MessageDict`` list the chat panel already renders — the
same shape the live pump produces, so a reopened session looks like the one
the user watched happen.

**Rendering happens here, at read time, never at write time.** A tool card's
input summary and a truncated result preview are display decisions; writing
them into storage would be a second version of the truth that can disagree
with the first (``specs5/3-engine/history.md`` § What the Browser Reads).

Two things about the shape of the CLI's transcript drive most of the code
below, and both were established by reading real transcripts rather than
from documentation:

- **One entry per content block.** An assistant API message whose content is
  ``[thinking, tool_use]`` is written as *two* entries sharing one
  ``message.id``, each carrying a single-element ``content`` list and a copy
  of the same ``usage``. So entry granularity already is block granularity,
  and per-message facts must be deduplicated by ``message.id`` before they
  are summed.
- **Tool results arrive as ``user`` entries** whose content is a
  ``tool_result`` block. A "user message" in the transcript is therefore
  either something a human typed or a tool reporting back, and only the
  former starts a new turn.

What the transcript does **not** hold is a result entry: there is no
``terminal_reason``, no ``num_turns`` and no ``total_cost_usd`` anywhere in
it. The turn footer is rebuilt from what is there — per-model usage, tool
counts, wall-clock duration from the prompt to the turn's last entry — and
the fields that cannot be recovered are omitted rather than guessed. See
``specs-reference/3-engine/history.md`` § Browse rendering.

Governing spec: ``specs5/3-engine/history.md``.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

from aic_dc import framing
from aic_dc.claude_code.messages import (
    files_written_by,
    flatten_tool_result,
    mcp_server_name,
    truncate_tool_result,
)

if TYPE_CHECKING:
    from claude_agent_sdk import SessionMessage, SessionStore

logger = logging.getLogger(__name__)


# The session list's ``preview`` field. Long enough to tell two sessions
# apart in a row of a list, short enough not to wrap it.
PREVIEW_CHARS = 100

# The framing wrapper `framing.build` puts around UI context. It is stripped
# on the way out: the model needed it, the user did not write it, and showing
# it would bury every historical prompt under a context blob.
#
# **Imported rather than spelled.** These were literals here and in
# `session.build_framing`, and the two had to agree exactly — a wrapper
# edited on one side only leaves the block in every browsed prompt with
# nothing reporting it. The aliases stay because they are what this module's
# own tests and readers use.
_FRAMING_OPEN = framing.FRAMING_OPEN
_FRAMING_CLOSE = framing.FRAMING_CLOSE

# How the CLI opens the prompt it writes when it compacts a conversation.
# Matched as a prefix because the entry's own `isCompactSummary` flag does
# not survive the SDK's parser: a `SessionMessage` carries only `type`,
# `uuid`, `session_id`, `message` and `parent_tool_use_id`, so by the time
# the fold sees it the summary is an ordinary user message.
#
# This is the CLI's wording, not ours, so it can change under us. When it
# does, the fallback below catches it: a session long enough to have
# compacted has an `ai_title`, and `info.summary` is a real title.
_COMPACT_PREAMBLE = "This session is being continued from a previous conversation"

# How the CLI opens the message it wakes the main agent with when a
# background subagent finishes. A prefix again, and for the same reason: the
# entry's `origin.kind` marker does not survive the SDK's parser either, and
# a preview reads messages rather than entries. `_task_notification_card`
# does have the entry and uses the marker.
_NOTIFICATION_OPEN = "<task-notification>"

# Text that tells one session row from another not at all — either because
# it is identical in every session, or because it is machine plumbing nobody
# would recognise their conversation by. They are checked together rather
# than separately because the failure they cause is one failure: a session
# list whose rows cannot be distinguished.
_BOILERPLATE = (_FRAMING_OPEN, _COMPACT_PREAMBLE, _NOTIFICATION_OPEN)


class ImageUnavailable(Exception):
    """No image at that pointer, with a reason the user can act on.

    Raised rather than returned because every caller answers a browser and
    turns it into the same ``{"error": ...}`` shape; a sentinel return would
    make the reason optional to check.
    """


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------


async def load_session(
    store: SessionStore,
    session_id: str,
    directory: str,
    *,
    events: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """One session's transcript, rendered, with its events interleaved.

    The conversation itself comes from the SDK's parser, which owns the
    ``parentUuid`` chain walk and the visibility rules — the entry shape is
    the CLI's internal union and is exactly the kind of thing that changes
    underneath a reader.

    The raw entries are read as well, for the two facts the parser drops
    and that browsing needs: each entry's ``timestamp``, and the
    ``compact_boundary`` system entries that mark where the model's memory
    was condensed. That is a lookup of two auxiliary fields by uuid, not a
    second parse of the conversation.
    """
    from claude_agent_sdk import get_session_messages_from_store

    messages = await get_session_messages_from_store(store, session_id, directory)
    if not messages:
        return []

    from claude_agent_sdk import project_key_for_directory

    key = {
        "project_key": project_key_for_directory(directory),
        "session_id": session_id,
    }
    try:
        entries = await store.load(key) or []
    except OSError:
        # The transcript was readable a moment ago (the parser just used
        # it), so this is a race with a delete rather than a broken
        # session. Render the conversation without timestamps.
        logger.warning("Could not re-read %s for timestamps", session_id)
        entries = []

    return render_messages(
        messages, entries, events or [], session_id=session_id
    )


async def list_sessions(
    store: SessionStore,
    directory: str,
    *,
    limit: int | None = None,
    index: Any = None,
) -> list[dict[str, Any]]:
    """The session list, most recently modified first.

    Two SDK calls per listing. The first is cheap — with our store's
    summary sidecars it costs one batch read and no per-session loads — and
    supplies the title, the first prompt and the creation time. The second
    is one parse per listed session, and is what makes ``message_count``
    exact; ``limit`` is therefore the bound on the work this does.

    The derived index caches the *finished row*, keyed by the transcript's
    mtime, so the second call happens only for sessions that changed — in
    practice the one being talked in. What is cached is the parser's own
    answer rather than a second way of counting messages, because a cache
    that recomputed the count its own way would be a second number for one
    fact (``specs5/3-engine/history.md`` § The Derived Index). Without an
    index every row is recomputed, which the spec sanctions: a cold index
    is a performance problem, never a correctness one.
    """
    from claude_agent_sdk import (
        get_session_messages_from_store,
        list_sessions_from_store,
    )

    infos = await list_sessions_from_store(store, directory, limit=limit)
    cache = await index.cached_summaries() if index is not None else {}
    summaries: list[dict[str, Any]] = []
    computed = False
    for info in infos:
        cached = cache.get(info.session_id)
        if cached is not None:
            summaries.append(cached)
            continue
        try:
            messages = await get_session_messages_from_store(
                store, info.session_id, directory
            )
        except OSError:
            logger.warning("Could not read session %s while listing", info.session_id)
            messages = []
        summary = summarise_session(info, messages)
        summaries.append(summary)
        if index is not None:
            await index.remember_summary(info.session_id, summary)
            computed = True
    if computed:
        await index.save()
    return summaries


def summarise_session(
    info: Any, messages: list[SessionMessage]
) -> dict[str, Any]:
    """The nine-field summary a session row is drawn from.

    ``total_cost_usd`` is always ``None``: cost is not in the transcript and
    the CLI computes it from a pricing table we do not have. ``None`` renders
    as no cost at all, which is the honest outcome — a missing cost must never
    print as ``$0.00``. It is *not* null because of subscription billing, as
    this docstring used to say: the CLI's wire schema types the field as a
    plain number with no null branch, so on a live result there is always a
    figure and every null in this codebase is one AIC⚡DC wrote itself (see
    :mod:`aic_dc.claude_code.cost`).

    ``first_role`` is structurally ``"user"``: a transcript begins with the
    prompt that created the session, and a post-compaction continuation
    begins with the compact summary, which is also a user entry. It is kept
    because the session-row renderer reads it.

    ``preview`` is read from the *parsed messages*, not from the sidecar's
    ``first_prompt``, and that ordering is load-bearing. The CLI truncates
    ``first_prompt`` to 200 characters — and AIC⚡DC's ``<aic-dc-ui-context>``
    framing is longer than that, so the truncation lands *inside* the
    framing block and the closing tag never appears in the field.
    :func:`strip_framing` needs that tag, takes its "opened and never
    closed" branch, and returns the boilerplate unchanged. Since the framing
    opens identically on every prompt, every row in the session list read as
    the same 100 characters of our own prose — and ``session-preview`` is
    the only thing that distinguishes one row from another. Verified against
    a real CLI-written transcript; ``first_prompt_locked`` in the sidecar
    means it never improves on its own.

    So: the user's own words first, via the parser the rest of this module
    reads through (``specs5/3-engine/history.md`` § What the Browser Reads),
    where the whole prompt is present and the framing can actually be
    stripped. The CLI's generated ``summary`` is the fallback — it is a real
    title, and a session whose transcript will not parse has no words to
    quote — with the truncated field last rather than never, because
    something specific to the session beats "(empty)", and both sidecar
    fields filtered through :func:`_readable` so neither can reintroduce the
    boilerplate the first candidate exists to avoid.

    The same bug has a second source, found the same way and fixed in
    :func:`_first_prompt`: a compacted session's parsed messages begin with
    the CLI's compaction summary, whose opening sentence is also identical
    everywhere. Reading the messages is not sufficient on its own; reading
    the *human's* messages is.
    """
    preview = (
        _first_prompt(messages)
        or _readable(info.summary)
        or _readable(info.first_prompt)
    )
    return {
        "session_id": info.session_id,
        "timestamp": _iso_from_epoch_ms(info.created_at),
        "message_count": len(messages),
        "preview": preview[:PREVIEW_CHARS],
        "first_role": "user" if messages else "",
        # Every session in the store loaded above; a row with no messages
        # is one whose transcript is gone or unparseable, which is exactly
        # what the browser labels non-resumable rather than failing on.
        "resumable": bool(messages),
        "total_cost_usd": None,
        **session_label_fields(info),
    }


def session_label_fields(info: Any) -> dict[str, str]:
    """A session's ``title`` and ``tag``, as the row and the label RPC carry them.

    ``title`` is the SDK's ``custom_title``, which is already the right
    precedence: a title the user gave wins over the one the CLI generates
    (``aiTitle``), and the CLI generates one for nearly every session — so
    most rows have a real name without anyone renaming them. Empty, never
    ``None``, so the browser tests one falsy value rather than two.
    """
    return {
        "title": getattr(info, "custom_title", None) or "",
        "tag": getattr(info, "tag", None) or "",
    }


async def load_image(
    store: SessionStore,
    session_id: str,
    directory: str,
    *,
    entry_uuid: str,
    block: int,
    item: int | None = None,
) -> str:
    """One image block's bytes, as a data URI the browser can display.

    The counterpart to the pointers :func:`_user_message` renders instead of
    the bytes. A session with a handful of screenshots is megabytes of
    base64; sending it to every client on every history load — and again on
    every reconnect — would make opening a session cost more than having the
    conversation did.

    Read from the raw entries rather than through the SDK's parser: the
    parser's job is the conversation, and this is a byte lookup by uuid and
    block index. Both come from a pointer we rendered, so a miss means the
    session was deleted or rewritten under the browser, not that the caller
    guessed.

    ``item`` addresses an image *inside* a ``tool_result`` block: a
    ``Read`` of a picture, or a screenshot an MCP tool returned. The
    result's ``content`` is a list of its own, so one index is not enough
    to reach it (:func:`tool_result_image_refs` renders those pointers).
    """
    from claude_agent_sdk import project_key_for_directory

    key = {
        "project_key": project_key_for_directory(directory),
        "session_id": session_id,
    }
    entry = await _find_entry(store, key, entry_uuid)
    if entry is None:
        raise ImageUnavailable("That message is no longer in the transcript")
    content = (entry.get("message") or {}).get("content")
    if not isinstance(content, list) or not 0 <= block < len(content):
        raise ImageUnavailable("That message no longer has that block")
    target = content[block]
    if item is not None:
        inner = (
            target.get("content")
            if isinstance(target, dict) and target.get("type") == "tool_result"
            else None
        )
        if not isinstance(inner, list) or not 0 <= item < len(inner):
            raise ImageUnavailable("That tool result no longer has that image")
        target = inner[item]
    return _data_uri(target)


async def _find_entry(
    store: SessionStore, key: dict[str, Any], entry_uuid: str
) -> dict[str, Any] | None:
    """The entry a rendered pointer addresses, wherever under the session it is.

    The main transcript first, then the subagent transcripts. A pointer
    carries only ``(session_id, entry_uuid, block)`` — the shape the RPC
    documents — so an image inside a subagent's prompt has to be findable
    without one, and the alternative of widening every pointer with a subpath
    would change the browser's contract to save a read that only happens on
    a miss.
    """
    try:
        entries = await store.load(key) or []
    except OSError as exc:
        raise ImageUnavailable(
            f"Could not read session {key.get('session_id')}"
        ) from exc
    for entry in entries:
        if isinstance(entry, dict) and entry.get("uuid") == entry_uuid:
            return entry

    try:
        subkeys = await store.list_subkeys(key)
    except OSError:
        return None
    for subpath in sorted(subkeys):
        if _agent_id_of(subpath) is None:
            continue
        try:
            sub_entries = await store.load({**key, "subpath": subpath}) or []
        except OSError:
            continue
        for entry in sub_entries:
            if isinstance(entry, dict) and entry.get("uuid") == entry_uuid:
                return entry
    return None


def _data_uri(block: Any) -> str:
    """An image block as something an ``<img src>`` accepts."""
    if not isinstance(block, dict) or block.get("type") != "image":
        raise ImageUnavailable("That block is not an image")
    source = block.get("source") or {}
    kind = source.get("type")
    if kind == "base64":
        media_type = source.get("media_type") or "image/png"
        data = source.get("data")
        if not isinstance(data, str) or not data:
            raise ImageUnavailable("That image has no data")
        return f"data:{media_type};base64,{data}"
    if kind == "url":
        # Not something AIC-DC writes — it pastes base64 — but the API
        # accepts URL sources, so the CLI can have written one. Handing the
        # URL back is the same one-line answer for the browser.
        url = source.get("url")
        if isinstance(url, str) and url:
            return url
    raise ImageUnavailable(f"Unsupported image source {kind!r}")


async def list_subagents(
    store: SessionStore, session_id: str, directory: str
) -> list[dict[str, Any]]:
    """The subagent transcripts a session produced, one row per tab.

    Keyed by SDK agent ID, which is both identity and storage routing: the
    native engine's positional ``agent_idx`` has no counterpart here and no
    positional index appears in any path or record.

    ``description`` and ``task_id`` are optional in the reference shape and
    optional here for a storage reason: they live in the CLI's
    ``agent-<id>.meta.json`` sidecar, which never appears in the ``.jsonl``
    the CLI writes to disk. The CLI does send it to a *live* mirror as a
    synthetic ``agent_metadata`` entry inside the subagent's own frame — so a
    session we mirrored has them, and a session imported from disk does not.
    They are therefore reported when present and omitted when not, rather
    than being declared unavailable. ``preview`` is always there: the opening
    words of the prompt the subagent was given, which is what a description
    summarises anyway.

    The subpaths come from one ``list_subkeys`` read rather than from
    ``list_subagents_from_store``, which applies the same naming rule and
    then discards the subpath it derived the ID from. Nested workflow
    subagents (``subagents/workflows/<run>/agent-<id>``) are therefore
    listed with the path they actually live at.
    """
    from claude_agent_sdk import (
        get_subagent_messages_from_store,
        project_key_for_directory,
    )

    key = {
        "project_key": project_key_for_directory(directory),
        "session_id": session_id,
    }
    subagents: list[dict[str, Any]] = []
    for subpath in sorted(await store.list_subkeys(key)):
        agent_id = _agent_id_of(subpath)
        if agent_id is None:
            continue
        # Two reads per subagent: the parser's, and ours for the metadata
        # entry it filters out. Parsing the entries we already hold would
        # need the SDK's private entries-to-messages function, and reaching
        # into internals to save a read is the trade this module refuses
        # everywhere else. The derived index will cache the listing outright.
        messages = await get_subagent_messages_from_store(
            store, session_id, agent_id, directory
        )
        entries = await _load_subagent_entries(store, key, subpath, agent_id)
        row: dict[str, Any] = {
            "agent_id": agent_id,
            "subpath": subpath,
            "message_count": len(messages),
            "preview": _first_prompt(messages)[:PREVIEW_CHARS],
        }
        metadata = _subagent_metadata(entries)
        if metadata.get("description"):
            row["description"] = metadata["description"]
        if metadata.get("toolUseId"):
            row["task_id"] = metadata["toolUseId"]
        if metadata.get("agentType"):
            row["agent_type"] = metadata["agentType"]
        subagents.append(row)
    return subagents


async def load_subagent(
    store: SessionStore, session_id: str, directory: str, *, agent_id: str
) -> list[dict[str, Any]]:
    """One subagent's transcript, rendered like any other conversation.

    Rendered rather than raw, which the reference shape
    (``list[SessionStoreEntry]``) does not say: a subagent tab draws through
    the same panel code as the main transcript, and handing the browser raw
    entries would put the CLI's internal discriminated union in the
    frontend — the thing every other read path here exists to keep out of
    it. Recorded in ``specs5/plan/delivery.md``.

    No events are interleaved: ``events.jsonl`` records belong to the
    session, and attributing a commit to whichever subagent happened to be
    running would invent a fact.

    The one read here that passes ``tail_may_be_running``: a background
    subagent goes on writing its transcript after the turn that spawned it
    has ended, so its last call may be genuinely in flight while this reads
    it, and marking that one interrupted would be the mirror image of the
    bug the flag exists for.
    """
    from claude_agent_sdk import (
        get_subagent_messages_from_store,
        project_key_for_directory,
    )

    messages = await get_subagent_messages_from_store(
        store, session_id, agent_id, directory
    )
    if not messages:
        return []
    key = {
        "project_key": project_key_for_directory(directory),
        "session_id": session_id,
    }
    subpath = await _subagent_subpath(store, key, agent_id)
    entries = (
        await _load_subagent_entries(store, key, subpath, agent_id)
        if subpath
        else []
    )
    return render_messages(
        messages, entries, [], session_id=session_id, tail_may_be_running=True
    )


async def _subagent_subpath(
    store: SessionStore, key: dict[str, Any], agent_id: str
) -> str | None:
    """Where a subagent's transcript actually lives under its session.

    Not ``f"subagents/agent-{agent_id}"``: a subagent spawned inside a
    workflow is stored at ``subagents/workflows/<runId>/agent-<id>``, and
    guessing the flat path would silently read nothing for exactly those.
    """
    try:
        subkeys = await store.list_subkeys(key)
    except OSError:
        logger.warning("Could not list subagents of %s", key.get("session_id"))
        return None
    for subpath in sorted(subkeys):
        if _agent_id_of(subpath) == agent_id:
            return subpath
    return None


async def _load_subagent_entries(
    store: SessionStore, key: dict[str, Any], subpath: str, agent_id: str
) -> list[dict[str, Any]]:
    """A subagent's raw entries — for timestamps and the metadata entry.

    The same two facts the parser drops that :func:`load_session` re-reads
    for, plus the ``agent_metadata`` entry the parser filters out by design.
    """
    try:
        return await store.load({**key, "subpath": subpath}) or []
    except OSError:
        logger.warning("Could not read subagent %s", agent_id)
        return []


def _subagent_metadata(entries: list[dict[str, Any]]) -> dict[str, Any]:
    """The mirrored ``.meta.json`` sidecar, if the CLI sent one.

    Last one wins, matching the SDK's own rule when it writes the sidecar
    back out in ``materialize_resume_session``.
    """
    metadata: dict[str, Any] = {}
    for entry in entries:
        if isinstance(entry, dict) and entry.get("type") == "agent_metadata":
            metadata = entry
    return metadata


def is_subagent_subpath(subpath: Any) -> bool:
    """Whether :func:`_find_entry` searches this subpath's transcript.

    Public so a caller announcing pointers into one can ask first rather
    than announce something :func:`load_image` will not find.
    """
    return isinstance(subpath, str) and _agent_id_of(subpath) is not None


def _agent_id_of(subpath: str) -> str | None:
    """The agent ID a subagent subpath addresses, or ``None`` if it is not one.

    The rule the SDK applies in ``list_subagents_from_store``: under
    ``subagents/``, the last component is ``agent-<id>``.
    """
    if not subpath.startswith("subagents/"):
        return None
    name = subpath.rsplit("/", 1)[-1]
    if not name.startswith("agent-"):
        return None
    return name[len("agent-") :] or None


def _first_prompt(messages: list[SessionMessage]) -> str:
    """The first human-authored text in a conversation, for a preview.

    Skips the compaction summary. The SDK's parser starts a compacted
    session's message list *at* the compact boundary, so the first user
    message of every compacted session is the CLI's summary — which opens
    with the same fixed sentence every time. Taken literally that reproduces
    the bug :func:`summarise_session` documents, in a second guise: every
    compacted session previewing the same prose, and long sessions are
    exactly the ones a user has most reason to find again. Skipped, the loop
    reaches the first thing the user typed *after* the compaction, which is
    their own words and specific to the session.

    Skips a background agent's task-notification for the same reason, in a
    third guise. Ordinarily one cannot be first — the prompt that spawned the
    agent comes before it — but a compacted session whose subagent notified
    after the boundary has one as the first user message the loop can see, and
    a session row previewing a task id and an output path names nothing a user
    could recognise.
    """
    for message in messages:
        body = getattr(message, "message", None) or {}
        if body.get("role") != "user":
            continue
        content = body.get("content")
        if isinstance(content, str):
            text = strip_framing(content).strip()
            if text and not text.startswith(_BOILERPLATE):
                return text
            continue
        if isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and block.get("type") == "text":
                    text = strip_framing(str(block.get("text") or "")).strip()
                    if text and not text.startswith(_BOILERPLATE):
                        return text
    return ""


def _readable(text: str | None) -> str:
    """A sidecar field, unless it is prose every session shares.

    The sidecar's two candidate fields are not guaranteed to hold anything
    the user would recognise: ``first_prompt`` is truncated mid-framing, and
    the SDK's ``summary`` falls back to that same first prompt when the CLI
    has generated no title yet. Filtered here so the invariant the tests
    state — no preview opens with boilerplate — holds for the fallbacks too
    and not only for the parsed messages.
    """
    stripped = (text or "").strip()
    return "" if stripped.startswith(_BOILERPLATE) else stripped


# ---------------------------------------------------------------------------
# Deletion
# ---------------------------------------------------------------------------


async def delete_session(
    store: SessionStore,
    session_id: str,
    directory: str,
) -> None:
    """Remove one session's transcript, its sidecar and its subagents.

    That cascade is entirely the store's (``RepoSessionStore.delete``): a
    subagent transcript whose parent is gone is unreachable through every
    RPC we expose, and a summary sidecar without a transcript would put a
    row in the session list that cannot be opened. Missing is not an
    error, so deleting twice is the same as deleting once.

    What is deliberately *not* here is the rest of the cascade — the
    session's events and its index rows. Those two files are the service's,
    and neither is derived from this one, so the RPC coordinates all three
    rather than letting one collaborator reach into the others
    (``specs5/3-engine/history.md`` § One Store, One Index, One Events Log).
    """
    from claude_agent_sdk import project_key_for_directory

    await store.delete(
        {
            "project_key": project_key_for_directory(directory),
            "session_id": session_id,
        }
    )


# ---------------------------------------------------------------------------
# Titles and tags
# ---------------------------------------------------------------------------


async def session_label(
    store: SessionStore,
    session_id: str,
    directory: str,
) -> dict[str, str] | None:
    """One session's ``{session_id, title, tag}``, or ``None`` if it has no transcript.

    The SDK folds the transcript the same way the listing does, so this
    is the row's answer for one session without parsing every message.
    """
    from claude_agent_sdk import get_session_info_from_store

    info = await get_session_info_from_store(store, session_id, directory)
    if info is None:
        return None
    return {"session_id": session_id, **session_label_fields(info)}


async def rename_session(
    store: SessionStore,
    session_id: str,
    title: str,
    directory: str,
) -> None:
    """Give a session a title, through the SDK's own mutation.

    Appends a ``custom-title`` entry, the record the CLI's ``/rename``
    writes, so a resumed session carries its title into the CLI too.
    Append-only like every other write to the store: the last title wins,
    and the SDK raises ``ValueError`` on an empty one rather than reading
    it as "clear".
    """
    from claude_agent_sdk import rename_session_via_store

    await rename_session_via_store(store, session_id, title, directory)


async def tag_session(
    store: SessionStore,
    session_id: str,
    tag: str | None,
    directory: str,
) -> None:
    """Tag a session, or clear its tag with ``None``. Append-only, last wins."""
    from claude_agent_sdk import tag_session_via_store

    await tag_session_via_store(store, session_id, tag, directory)


_UNCHANGED: Any = object()


async def relabel_session(
    store: SessionStore,
    session_id: str,
    directory: str,
    *,
    title: Any = _UNCHANGED,
    tag: Any = _UNCHANGED,
) -> dict[str, Any]:
    """Rename and/or tag one session, answering the label it now has.

    The RPC half both engines share; what is left to each service is the
    localhost gate and the broadcast. The session must already have a
    transcript: the store would happily create a file holding nothing but
    a title, and that file would list as a session with no conversation in
    it. An empty or blank tag clears it, which is what an emptied input
    means; an empty title is refused, because the SDK has no "clear" for
    one and the CLI's title would simply come back.

    Answers ``{session_id, title, tag}`` read back from the store, so the
    caller broadcasts what the SDK actually stored (it strips both and
    sanitises the tag) rather than what was asked for.
    """
    if not session_id:
        return {"error": "A session ID is required", "reason": "no_session_id"}
    if title is not _UNCHANGED:
        title = str(title or "").strip()
        if not title:
            return {"error": "A title cannot be empty", "reason": "empty_title"}
    if tag is not _UNCHANGED:
        tag = str(tag or "").strip() or None
    if await session_label(store, session_id, directory) is None:
        return {"error": f"No session {session_id}", "reason": "not_found"}
    try:
        if title is not _UNCHANGED:
            await rename_session(store, session_id, title, directory)
        if tag is not _UNCHANGED:
            await tag_session(store, session_id, tag, directory)
    except ValueError as exc:
        return {"error": str(exc), "reason": "invalid"}
    label = await session_label(store, session_id, directory)
    if label is None:  # deleted between the two reads
        return {"error": f"No session {session_id}", "reason": "not_found"}
    return label


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------


def render_messages(
    messages: list[SessionMessage],
    entries: list[dict[str, Any]],
    events: list[dict[str, Any]],
    *,
    session_id: str,
    tail_may_be_running: bool = False,
) -> list[dict[str, Any]]:
    """Parsed messages plus raw entries plus our events → one message list.

    Pure, and deliberately so: the whole taxonomy is testable by handing it
    constructed inputs, which is the same arrangement
    :class:`~aic_dc.claude_code.messages.TurnTranslator` uses for the live
    path.

    Assistant entries are folded into turns, because that is what the panel
    renders: one card per turn carrying an ordered block list, not one card
    per API message. A turn runs from a human prompt to the next one.

    ``tail_may_be_running`` exempts the *last* turn from
    :meth:`_Turn._mark_interrupted`, and only :func:`load_subagent` sets it.
    A transcript is a record of what has already happened, so a call in it
    with no result is a call that never returned — except in the one
    conversation whose tail is still being written while it is read: a
    background subagent's, which outlives the turn that spawned it
    (``specs5/3-engine/permissions.md`` § Waiting for an Answer). Nothing on
    disk says whether that subagent is still going — the CLI's sidecar
    carries a description and a tool-use id, not a status, and there is
    deliberately no liveness registry here to ask — so the tail of one is
    left as it was found rather than declared dead on a guess. Every earlier
    turn is closed by the prompt after it and is marked whatever this says.
    """
    by_uuid = {
        entry["uuid"]: entry
        for entry in entries
        if isinstance(entry, dict) and isinstance(entry.get("uuid"), str)
    }

    rendered: list[dict[str, Any]] = []
    turn: _Turn | None = None
    # When the prompt that opened the current turn was submitted, so the
    # turn's duration spans what the user actually waited for — the same
    # thing the live path's `duration_ms` measures.
    asked_at: str | None = None

    for message in messages:
        entry = by_uuid.get(getattr(message, "uuid", "") or "", {})
        body = getattr(message, "message", None) or {}
        if getattr(message, "type", None) == "user":
            if _is_tool_reply(body):
                if turn is not None:
                    turn.absorb_results(body, entry)
                continue
            if turn is not None:
                rendered.append(turn.freeze())
                turn = None
            divider = _compaction_divider(entry, by_uuid)
            if divider is not None:
                rendered.append(divider)
            # A background agent's wake-up is a user entry the user did not
            # write. It still ends the turn above it and opens the one below —
            # that is how the transcript records it — but it is a system note,
            # not a prompt.
            notification = _task_notification_card(entry, body)
            rendered.append(
                notification
                if notification is not None
                else _user_message(message, entry, session_id)
            )
            timestamp = entry.get("timestamp")
            asked_at = timestamp if isinstance(timestamp, str) else None
        else:
            if turn is None:
                turn = _Turn(asked_at, session_id)
            turn.absorb(body, entry)

    if turn is not None:
        rendered.append(turn.freeze(still_running=tail_may_be_running))

    return _interleave(rendered, events)


def image_refs_for_entry(
    content: Any, session_id: str, entry_uuid: str
) -> list[dict[str, Any]]:
    """Pointers to the image blocks in one user message's content.

    ``block`` is the index in the content list **as stored**, images and
    text alike, because that is what :func:`load_image` seeks by. Counting
    only the images would be a shorter list that addressed the wrong bytes.

    One function so there is one definition of that index. A browsed
    transcript renders these (:func:`_user_message`) and so does the live
    turn, where the service builds them off the mirrored entry as it is
    written — the ``uuid`` a pointer needs does not exist any earlier.

    An entry with no ``uuid`` yields nothing: a pointer that cannot be
    resolved is worse than an image the browser knows it has not got.
    """
    if not isinstance(content, list) or not entry_uuid or not session_id:
        return []
    refs: list[dict[str, Any]] = []
    for index, block in enumerate(content):
        if not isinstance(block, dict) or block.get("type") != "image":
            continue
        source = block.get("source")
        refs.append(
            {
                "session_id": session_id,
                "entry_uuid": entry_uuid,
                "block": index,
                "media_type": (source or {}).get("media_type") or "",
            }
        )
    return refs


def tool_result_image_refs(
    content: Any, session_id: str, entry_uuid: str
) -> list[dict[str, Any]]:
    """Pointers to the images inside one tool-reply entry's results.

    A ``Read`` of a picture answers with the picture, and so does a browser
    screenshot: the bytes sit in the ``tool_result`` block's own content
    list. Flattened for the card's preview they would be base64 text cut
    off at the preview limit, which shows nothing, and inlined they would
    cost what :func:`_user_message`'s pointers exist to avoid. So they are
    pointed at too.

    ``block`` is the ``tool_result``'s index in the entry's content and
    ``item`` the image's index inside that result, both as stored, which
    is what :func:`load_image` seeks by. ``tool_use_id`` is the card the
    image belongs to. The live turn hears these as ``toolResultImages``,
    after the entry is written, and has nothing else to match them by.

    One function, for the same reason as :func:`image_refs_for_entry`: a
    browsed transcript and the live turn must address the same bytes.
    """
    if not isinstance(content, list) or not entry_uuid or not session_id:
        return []
    refs: list[dict[str, Any]] = []
    for index, block in enumerate(content):
        if not isinstance(block, dict) or block.get("type") != "tool_result":
            continue
        tool_use_id = block.get("tool_use_id")
        inner = block.get("content")
        if not isinstance(tool_use_id, str) or not isinstance(inner, list):
            continue
        for position, part in enumerate(inner):
            if not isinstance(part, dict) or part.get("type") != "image":
                continue
            refs.append(
                {
                    "session_id": session_id,
                    "entry_uuid": entry_uuid,
                    "block": index,
                    "item": position,
                    "media_type": (part.get("source") or {}).get("media_type") or "",
                    "tool_use_id": tool_use_id,
                }
            )
    return refs


def _user_message(
    message: SessionMessage, entry: dict[str, Any], session_id: str
) -> dict[str, Any]:
    """One human prompt, with its framing removed and its images pointed at.

    Image blocks are replaced by references rather than data URIs. A session
    with a handful of screenshots is megabytes of base64, and a history load
    that carried them would send all of it to every client on every open;
    ``history_image`` fetches one on demand.
    """
    body = getattr(message, "message", None) or {}
    content = body.get("content")
    text_parts: list[str] = []

    if isinstance(content, str):
        text_parts.append(content)
    elif isinstance(content, list):
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                text_parts.append(str(block.get("text") or ""))
    image_refs = image_refs_for_entry(
        content, session_id, getattr(message, "uuid", "") or ""
    )

    rendered: dict[str, Any] = {
        "role": "user",
        "content": strip_framing("\n".join(part for part in text_parts if part)),
    }
    if image_refs:
        rendered["image_refs"] = image_refs
    if entry.get("isCompactSummary"):
        # Not something the user typed: the CLI's own summary of everything
        # it dropped, replayed as a user turn because that is how the model
        # receives it. Marked so the panel can style it as a system note
        # rather than attribute it to the person reading it.
        rendered["compact_summary"] = True
    timestamp = entry.get("timestamp")
    if isinstance(timestamp, str):
        rendered["timestamp"] = timestamp
    return rendered


def strip_framing(text: str) -> str:
    """Drop the ``<aic-dc-ui-context>`` block AIC-DC prepended to a prompt.

    The framing is ours, not the user's, and a history that showed it would
    read as though the user typed their file selection out by hand every
    turn.

    The selected-file list inside it is *not* recovered into ``files``:
    parsing our own generated prose back into structure would be a second
    reading of something the browser can get from the derived index, and a
    reworded header sentence would turn a correct render into a wrong one.
    """
    if not text.startswith(_FRAMING_OPEN):
        return text
    end = text.find(_FRAMING_CLOSE)
    if end == -1:
        # Framing that was opened and never closed. Left alone: truncating
        # at a guess could cut into the user's own words.
        return text
    return text[end + len(_FRAMING_CLOSE) :].lstrip("\n")


def _is_tool_reply(body: dict[str, Any]) -> bool:
    """Whether a ``user`` entry is a tool reporting back rather than a human.

    A tool reply's content is a list of ``tool_result`` blocks and nothing
    else. A human's is a string, or a list carrying text and images.
    """
    content = body.get("content")
    if not isinstance(content, list) or not content:
        return False
    return all(
        isinstance(block, dict) and block.get("type") == "tool_result"
        for block in content
    )


def _tagged(text: str, tag: str) -> str | None:
    """The body of one ``<tag>…</tag>`` in a notification, or ``None``.

    Not an XML parse, because the payload is not XML: ``<result>`` holds the
    subagent's prose, which routinely contains ``<`` and unbalanced markup of
    its own. A non-greedy scan for the matching close tag is what the CLI's
    own format supports, and a field it cannot find is one this card leaves
    out rather than guesses at.
    """
    match = re.search(rf"<{tag}>(.*?)</{tag}>", text, re.DOTALL)
    if match is None:
        return None
    body = match.group(1).strip()
    return body or None


def _task_notification_card(
    entry: dict[str, Any], body: dict[str, Any]
) -> dict[str, Any] | None:
    """A background agent's wake-up, as a system note rather than a prompt.

    The CLI wakes the main agent by *sending it a user message*, so a turn
    that delegated to a background subagent has a `user` entry in the middle
    of it that nobody typed. Rendered as a prompt it was the worst row in the
    transcript: labelled "YOU", carrying a raw task id, a `toolu_…` tool-use
    id, a `/tmp/claude-…` output path, an explainer addressed to the model
    about how notifications work, and three unlabelled integers that ran
    together into one meaningless number.

    ``origin.kind`` is the CLI's own discriminator for these, so nothing here
    has to sniff the content to know what it is reading — the parse is only
    for the fields worth showing. What is left out is deliberate: the ids and
    the output path are plumbing, the note is written for the model, and the
    ``<result>`` is the subagent's own answer, which the assistant's next turn
    restates and the subagent's transcript holds in full.

    Live, a subagent's wake-up draws no row: it happens inside the turn the
    browser has already settled, and the answer arrives as a continuation of
    it (``specs5/3-engine/session.md`` § *A result message ends a turn*). The
    replay shows the seam because the transcript records one — this is where
    the turn on disk actually breaks. A wake-up with no turn waiting on it —
    a ``Monitor`` event, a background command finishing — is the exception:
    the browser draws its own ``🤖`` note for it live (``onWakeTurnStarted``),
    because main's reply to it is a turn of its own.
    """
    origin = entry.get("origin")
    if not isinstance(origin, dict) or origin.get("kind") != "task-notification":
        return None
    content = body.get("content")
    if not isinstance(content, str):
        return None

    # The CLI's own sentence about what finished, e.g. `Agent "Describe
    # calc.py" finished`. Without it there is nothing to name the agent by
    # but the task id, which is better than an unattributed row.
    headline = _tagged(content, "summary")
    if headline is None:
        task_id = _tagged(content, "task-id")
        headline = (
            f"Background agent `{task_id}` finished"
            if task_id
            else "A background agent finished"
        )
    status = _tagged(content, "status")
    # `completed` is what the headline already says. Anything else — killed,
    # failed — is the point of the row.
    if status and status != "completed":
        headline = f"{headline} — **{status}**"

    stats: list[str] = []
    usage = _tagged(content, "usage") or ""
    tokens = _int_tagged(usage, "subagent_tokens")
    if tokens is not None:
        stats.append(f"{tokens:,} tokens")
    tools = _int_tagged(usage, "tool_uses")
    if tools is not None:
        stats.append(f"{tools} tool {'call' if tools == 1 else 'calls'}")
    duration = _int_tagged(usage, "duration_ms")
    if duration is not None:
        stats.append(f"{duration / 1000:.1f}s")

    card: dict[str, Any] = {
        "role": "user",
        "content": f"🤖 {headline}" + (f" ({', '.join(stats)})" if stats else ""),
        "system_event": True,
    }
    timestamp = entry.get("timestamp")
    if isinstance(timestamp, str):
        card["timestamp"] = timestamp
    return card


def _int_tagged(text: str, tag: str) -> int | None:
    """One ``<tag>`` read as a count. Absent or non-numeric reads as absent."""
    body = _tagged(text, tag)
    if body is None:
        return None
    try:
        return int(body)
    except ValueError:
        return None


def _compaction_divider(
    entry: dict[str, Any], by_uuid: dict[str, dict[str, Any]]
) -> dict[str, Any] | None:
    """The divider that belongs immediately before a compact summary.

    A ``compact_boundary`` entry is a ``system`` entry, so the SDK's parser
    drops it — correctly, since it is not a message. It is still in the
    chain, as the parent of the compact-summary user entry the CLI writes
    next, and that parent link is how the divider gets placed without a
    second chain walk of our own.

    ``compactMetadata`` is camelCase on disk and the panel's renderer takes
    snake_case, so the three fields it reads are translated here rather
    than passed through.
    """
    parent = entry.get("parentUuid")
    if not isinstance(parent, str):
        return None
    boundary = by_uuid.get(parent)
    if boundary is None or boundary.get("subtype") != "compact_boundary":
        return None
    meta = boundary.get("compactMetadata") or {}
    divider: dict[str, Any] = {
        "role": "user",
        "content": str(boundary.get("content") or "Conversation compacted"),
        "system_event": True,
        "compaction": {
            "pre_tokens": meta.get("preTokens"),
            "post_tokens": meta.get("postTokens"),
            "trigger": meta.get("trigger"),
        },
    }
    timestamp = boundary.get("timestamp")
    if isinstance(timestamp, str):
        divider["timestamp"] = timestamp
    return divider


# ---------------------------------------------------------------------------
# Turns
# ---------------------------------------------------------------------------


class _Turn:
    """One assistant turn under construction, from its transcript entries.

    Mirrors what ``freezeBlocks`` produces on the live path, field for
    field, because both feed the same renderer: a settled assistant message
    carrying an ordered ``blocks`` list, the files it touched, and a footer
    summary. Anything the transcript cannot supply is left out, never
    defaulted — an invented ``terminal_reason`` of "completed" would badge
    a turn as having finished cleanly on no evidence.
    """

    def __init__(
        self, asked_at: str | None = None, session_id: str | None = None
    ) -> None:
        # The prompt's timestamp, when there is one. A turn that produced a
        # single entry has no internal span to measure, and reporting 0 ms
        # for it would read as instantaneous.
        self._asked_at = asked_at
        # For pointers to the images a tool answered with. Without it the
        # cards render as before, with no pictures.
        self._session_id = session_id or ""
        self.blocks: list[dict[str, Any]] = []
        # tool_use_id → the block, so a result arriving in a later entry is
        # attached by the SDK's own id with no correlation table.
        self._tools: dict[str, dict[str, Any]] = {}
        # tool_use_id → the ISO timestamp of the entry that opened it, so a
        # call's duration is the real gap between call and result.
        self._started: dict[str, str] = {}
        # message.id → its usage, deduplicated: the CLI repeats one API
        # message's usage on every entry it split that message into, so
        # summing entries would multiply a turn's tokens by its block count.
        self._usage: dict[str, tuple[str, dict[str, Any]]] = {}
        self._first_timestamp: str | None = None
        self._last_timestamp: str | None = None
        self._tool_calls = 0
        self._files: list[str] = []
        self._text: list[str] = []
        # tool_use_id → the subagent row that spawn call stands for. Keyed by
        # the call rather than by `agent_id`, because the id arrives later,
        # in the call's result.
        self._subagents: dict[str, dict[str, Any]] = {}

    # -- accumulation ---------------------------------------------------

    def absorb(self, body: dict[str, Any], entry: dict[str, Any]) -> None:
        """Fold one assistant entry's content blocks into the turn."""
        self._note_time(entry)
        message_id = body.get("id")
        usage = body.get("usage")
        if isinstance(message_id, str) and isinstance(usage, dict):
            self._usage[message_id] = (str(body.get("model") or ""), usage)

        uuid = str(entry.get("uuid") or "")
        content = body.get("content")
        if not isinstance(content, list):
            return
        for index, block in enumerate(content):
            if not isinstance(block, dict):
                continue
            self._absorb_block(block, uuid, index, entry)

    def _absorb_block(
        self, block: dict[str, Any], uuid: str, index: int, entry: dict[str, Any]
    ) -> None:
        kind = block.get("type")
        if kind == "text":
            text = str(block.get("text") or "")
            self._text.append(text)
            self.blocks.append(_text_block(f"{uuid}:{index}", "text", text))
        elif kind == "thinking":
            self.blocks.append(
                _text_block(f"{uuid}:{index}", "thinking", str(block.get("thinking") or ""))
            )
        elif kind in ("tool_use", "server_tool_use"):
            self._absorb_tool_use(block, entry, server_tool=kind == "server_tool_use")
        elif kind == "tool_result":
            # An assistant entry carrying a result is unusual but legal;
            # route it the same way so the card resolves either way.
            self._attach_result(block, entry)
        else:
            # Never silent. A CLI that grows a block kind this build has
            # never seen must degrade to a visible blob rather than to a
            # hole in the middle of an answer.
            logger.warning("Unknown transcript content block %r; rendering as JSON", kind)
            self.blocks.append(
                _text_block(
                    f"{uuid}:{index}",
                    "text",
                    "```json\n"
                    f"// unrecognised content block: {kind}\n"
                    f"{json.dumps(block, indent=2, default=str)}\n```",
                )
            )

    def _absorb_tool_use(
        self, block: dict[str, Any], entry: dict[str, Any], *, server_tool: bool
    ) -> None:
        tool_use_id = block.get("id")
        if not isinstance(tool_use_id, str) or not tool_use_id:
            return
        if tool_use_id in self._tools:
            return
        name = str(block.get("name") or "")
        tool_input = block.get("input")
        if not isinstance(tool_input, dict):
            tool_input = {}
        self._tool_calls += 1

        if _is_subagent_spawn(name):
            self._note_subagent(tool_use_id, tool_input)

        if _is_todo_write(name):
            # One live plan per turn, not fifteen snapshots. The superseded
            # cards stay in the list because dropping them would renumber
            # block order; the renderer skips them.
            for existing in self.blocks:
                if existing["kind"] == "tool" and _is_todo_write(
                    (existing.get("tool") or {}).get("name") or ""
                ):
                    existing["superseded"] = True

        # The transcript's own timestamp for the entry carrying the call, which
        # is the same fact the live path reads off its wall clock — so a card
        # keeps its invocation time across a refresh instead of having one only
        # while the turn that made it is still streaming. Passed through
        # verbatim rather than reformatted: the CLI writes ISO 8601 and
        # re-rendering it could only lose precision or invent it.
        timestamp = entry.get("timestamp")
        invoked_at = timestamp if isinstance(timestamp, str) else ""

        card = {
            "tool_use_id": tool_use_id,
            "name": name,
            "server": mcp_server_name(name),
            # No `input_summary`, matching the live card — the browser
            # builds the header from `input` (`specs5/next.md` § C3), which
            # is also what gives a card read back off a transcript the same
            # header it had while the turn was streaming.
            "input": tool_input,
            "status": "pending",
            "invoked_at": invoked_at,
            # The transcript records denials, never that a dialog was shown
            # and answered, so this is set only where there is evidence.
            "gated": False,
            "agent_id": None,
            "server_tool": server_tool,
        }
        rendered = {
            "block_id": tool_use_id,
            "kind": "tool",
            "seq": 0,
            "content": "",
            "done": False,
            "agent_id": None,
            "tool": card,
            "result": None,
            "gated": False,
            "denial": None,
            "superseded": False,
        }
        self.blocks.append(rendered)
        self._tools[tool_use_id] = rendered
        if invoked_at:
            self._started[tool_use_id] = invoked_at

    def _note_subagent(self, tool_use_id: str, tool_input: dict[str, Any]) -> None:
        """Open a subagent row for one spawn call.

        A turn that delegated used to come back from disk with no evidence
        that it had: ``freeze`` reported an empty ``subagents`` list, so a
        refreshed page lost the row, the summary and — because "View
        subagents" counts that list — every way into the transcripts the
        subagents wrote, while the same turn still showed them before the
        reload. The transcript can answer this after all. The spawn call is
        right there in the turn, and it carries what a row is mostly made of.

        What the live path has and this does not: status, the last tool, token
        usage, and the subagent's closing summary. Those are reported by
        ``Task*`` messages, which are events rather than transcript entries,
        and nothing on disk holds them. They are left out rather than
        defaulted, the same rule the rest of this class follows — a row
        claiming ``completed`` on no evidence is the failure worth avoiding,
        and a subagent that was killed would wear it.

        ``terminal`` is the one field asserted without a transcript to read it
        from, and it is safe because it is a statement about the *turn*: this
        one ended, whatever its subagents were doing at the time, so no row
        restored from it may spin.
        """
        description = tool_input.get("description")
        subagent_type = tool_input.get("subagent_type")
        self._subagents[tool_use_id] = {
            "key": tool_use_id,
            "task_id": None,
            "tool_use_id": tool_use_id,
            "agent_id": None,
            "description": description if isinstance(description, str) else "",
            "subagent_type": subagent_type if isinstance(subagent_type, str) else None,
            "terminal": True,
        }

    def absorb_results(self, body: dict[str, Any], entry: dict[str, Any]) -> None:
        """Attach a tool-reply entry's results to the calls they answer."""
        self._note_time(entry)
        content = body.get("content") or []
        uuid = entry.get("uuid")
        images: dict[str, list[dict[str, Any]]] = {}
        for ref in tool_result_image_refs(
            content, self._session_id, uuid if isinstance(uuid, str) else ""
        ):
            images.setdefault(ref["tool_use_id"], []).append(ref)
        for block in content:
            if isinstance(block, dict) and block.get("type") == "tool_result":
                self._attach_result(
                    block, entry, images.get(block.get("tool_use_id") or "", [])
                )

    def _attach_result(
        self,
        block: dict[str, Any],
        entry: dict[str, Any],
        image_refs: list[dict[str, Any]] | None = None,
    ) -> None:
        tool_use_id = block.get("tool_use_id")
        if not isinstance(tool_use_id, str):
            return
        rendered = self._tools.get(tool_use_id)
        if rendered is None:
            # A result whose call is in an earlier turn, or whose entry was
            # lost. Dropped rather than rendered on its own: a card with no
            # header reads as a rendering bug.
            logger.debug("Tool result for %s has no call in this turn", tool_use_id)
            return

        text = flatten_tool_result(block.get("content"))
        preview, truncated = truncate_tool_result(text)
        is_error = bool(block.get("is_error"))
        name = (rendered.get("tool") or {}).get("name") or ""
        row = self._subagents.get(tool_use_id)
        if row is not None and row.get("agent_id") is None:
            # A backgrounded spawn answers with the agent's id; a synchronous
            # one answers with the subagent's output and names no id at all.
            # The row is kept either way — it is still the evidence the turn
            # delegated — and one without an id renders without the button
            # into a transcript we could not address.
            match = _AGENT_ID_IN_RESULT.search(text)
            if match:
                row["agent_id"] = match.group(1)
        files = [] if is_error else files_written_by(name, rendered["tool"]["input"])
        for path in files:
            if path not in self._files:
                self._files.append(path)

        payload = {
            "tool_use_id": tool_use_id,
            "status": "error" if is_error else "ok",
            "preview": preview,
            "truncated": truncated,
            "full_bytes": len(text.encode("utf-8")),
            "duration_ms": _elapsed_ms(
                self._started.get(tool_use_id), entry.get("timestamp")
            ),
            "files_modified": files,
        }
        if image_refs:
            # Only when there are some, like a prompt's `image_refs`: the
            # live payload has no such key, and the two should differ only
            # where the transcript knows more.
            payload["image_refs"] = image_refs
        rendered["result"] = payload
        rendered["done"] = True
        rendered["tool"] = {
            **rendered["tool"],
            "status": payload["status"],
            "result": payload,
        }

        denial_kind = entry.get("toolDenialKind")
        if denial_kind:
            # The user (or a rule they set) stopped this call. That outranks
            # the error-shaped result it produced, because "error" would
            # hide who caused it.
            rendered["gated"] = True
            rendered["tool"] = {**rendered["tool"], "gated": True}
            rendered["denial"] = {
                "action": "deny",
                "reason": preview,
                # Live, this names the client that answered the dialog. The
                # transcript records the kind of rule instead, which is a
                # different fact, so the field is left empty rather than
                # filled with something that reads like an answer.
                "resolvedBy": "",
            }

    def _mark_interrupted(self) -> None:
        """Every call in this turn that never came back, saying so.

        A card is opened ``pending`` and upgraded when its ``tool_result``
        arrives. A card still pending when the turn freezes is one whose
        result is never coming: the turn is over — that is what freezing it
        means — and the store is a mirror of the CLI's own writes, so the
        transcript holds every entry there will ever be for it. Left
        ``pending``, the browser draws it as *Running*, with a pulsing dot
        and a clock counting up from an invocation two days ago
        (``STATUS_TITLE`` and ``RUNNING_STATUSES``, ``block-render.js``).

        Asserted on the same evidence as ``terminal`` in
        :meth:`_note_subagent`, and it is the same kind of statement: one
        about the *turn* rather than about the call. Nothing restored from a
        turn that ended may spin.

        The permission dialog is what made it worth fixing. A pending
        ``can_use_tool`` lives in ``PermissionBroker._pending`` and in an
        ``asyncio.Future``, both of which die with the process, taking the
        ``permission_id`` that was the only way to answer it — so no restart
        can put that dialog back on screen, and the request the SDK was
        waiting on died with the CLI that raised it. What the user was left
        looking at was an ``AskUserQuestion`` card reporting *Running*, which
        reads as "the question is still open, the dialog is coming". The
        truth is the opposite, and it is actionable: that turn ended
        unanswered, and the question only comes back if the agent is asked
        for it again. *Found 2026-09-16, after a restart mid-dialog.*
        """
        for rendered in self._tools.values():
            if rendered.get("result") is not None:
                continue
            # `done` too: it means "no more content will arrive for this
            # block", and for this one nothing ever will. A block left
            # unfinished in a settled message is the same lie in the field
            # the renderer happens not to read today.
            rendered["done"] = True
            rendered["tool"] = {**rendered["tool"], "status": "interrupted"}

    def _note_time(self, entry: dict[str, Any]) -> None:
        timestamp = entry.get("timestamp")
        if not isinstance(timestamp, str):
            return
        if self._first_timestamp is None:
            self._first_timestamp = timestamp
        self._last_timestamp = timestamp

    # -- freezing -------------------------------------------------------

    def freeze(self, *, still_running: bool = False) -> dict[str, Any]:
        """The settled assistant message for this turn.

        ``still_running`` says the turn may not be over after all, which is
        true of exactly one thing a transcript can hold: the tail of a
        background subagent's, read while the subagent is still writing it
        (:func:`render_messages`). It suppresses
        :meth:`_mark_interrupted` and nothing else.

        The usage map goes out as ``turn_model_usage``, not ``model_usage``:
        it is summed from *this turn's* transcript entries, whereas a live
        result's ``model_usage`` is the session running total the engine
        reports (:mod:`aic_dc.claude_code.cost`). One name per scope, so a
        renderer cannot read a cumulative figure as a per-turn one — which is
        precisely what a browsed turn and a live turn used to disagree about.
        """
        if not still_running:
            self._mark_interrupted()

        model_usage: dict[str, dict[str, Any]] = {}
        for model, usage in self._usage.values():
            bucket = model_usage.setdefault(model, {})
            for field in (
                "input_tokens",
                "output_tokens",
                "cache_creation_input_tokens",
                "cache_read_input_tokens",
            ):
                value = usage.get(field)
                if isinstance(value, int):
                    bucket[field] = bucket.get(field, 0) + value

        summary: dict[str, Any] = {
            "tool_calls": self._tool_calls,
            # Distinct API messages, which is what the footer's "engine
            # turns" counts. Not `num_turns` from a result message — there
            # is none — but the same quantity, counted from its source.
            "num_turns": len(self._usage),
            "files_modified": list(self._files),
        }
        if model_usage:
            summary["turn_model_usage"] = model_usage
        duration = _elapsed_ms(
            self._asked_at or self._first_timestamp, self._last_timestamp
        )
        if duration:
            summary["duration_ms"] = duration

        message: dict[str, Any] = {
            "role": "assistant",
            # Blank-line joined, not concatenated. A turn's text arrives as
            # one block per API message, so prose before a tool call and
            # prose after it are two entries here — and joining on "" ran
            # them together mid-sentence ("read the file first.Added the
            # docstring"). `blocks` keeps them apart, which is why the
            # resumed chat always looked right and only the preview and
            # the search snippet showed the seam.
            "content": "\n\n".join(part for part in self._text if part),
            "blocks": self.blocks,
            "subagents": list(self._subagents.values()),
            "files": list(self._files),
            "turn": summary,
            # Absent from the transcript. Null draws no badge at all, which
            # the panel documents as the deliberate behaviour: a badge
            # claiming a clean finish is worse than no badge.
            "terminalReason": None,
        }
        if self._first_timestamp:
            message["timestamp"] = self._first_timestamp
        return message


def _text_block(block_id: str, kind: str, content: str) -> dict[str, Any]:
    return {
        "block_id": block_id,
        "kind": kind,
        "seq": 0,
        "content": content,
        "done": True,
        "agent_id": None,
    }


def _is_todo_write(name: str) -> bool:
    return name == "TodoWrite" or name.endswith("__TodoWrite")


# The tool that spawns a subagent. Two names because the CLI renamed it:
# transcripts written before the rename say `Task`, current ones say `Agent`,
# and both are on disk in sessions users still resume.
_SUBAGENT_TOOLS = frozenset({"Task", "Agent"})


def _is_subagent_spawn(name: str) -> bool:
    return name in _SUBAGENT_TOOLS or any(
        name.endswith(f"__{tool}") for tool in _SUBAGENT_TOOLS
    )


# `agentId: a9f5687c0b6a0904f` inside the spawn call's result. The CLI writes
# it as prose wrapped in a warning not to quote it to the user, so there is no
# structured field to read — this is the only place a turn's transcript names
# the subagent it started, and without it a restored row has no way into the
# transcript the subagent wrote.
_AGENT_ID_IN_RESULT = re.compile(r"\bagentId:\s*([A-Za-z0-9_-]+)")


# ---------------------------------------------------------------------------
# Events
# ---------------------------------------------------------------------------


def _interleave(
    rendered: list[dict[str, Any]], events: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Merge our operational events into the transcript by timestamp.

    A stable merge, and the transcript wins a tie: a commit recorded in the
    same millisecond as the message that triggered it belongs after it.

    An event with no usable timestamp goes to the end rather than to the
    front, so a malformed record cannot claim to predate the conversation.
    """
    if not events:
        return rendered

    cards = [_event_message(record) for record in events]
    cards = [card for card in cards if card is not None]
    if not cards:
        return rendered

    merged = [(_sort_key(m), 0, i, m) for i, m in enumerate(rendered)]
    merged += [(_sort_key(c), 1, i, c) for i, c in enumerate(cards)]
    merged.sort(key=lambda item: item[:3])
    return [item[3] for item in merged]


def _event_message(record: dict[str, Any]) -> dict[str, Any] | None:
    """One ``events.jsonl`` record as a system-event card."""
    if not isinstance(record, dict):
        return None
    content = record.get("content")
    if not isinstance(content, str):
        return None
    card: dict[str, Any] = {
        "role": "user",
        "content": content,
        "system_event": True,
        "event": record.get("event"),
    }
    for source, target in (("timestamp", "timestamp"), ("request_id", "request_id")):
        value = record.get(source)
        if isinstance(value, str) and value:
            card[target] = value
    return card


def _sort_key(message: dict[str, Any]) -> tuple[int, float]:
    """``(has_timestamp, epoch_seconds)`` — untimestamped sorts last."""
    stamp = _parse_iso(message.get("timestamp"))
    if stamp is None:
        return (1, 0.0)
    return (0, stamp)


# ---------------------------------------------------------------------------
# Time
# ---------------------------------------------------------------------------


def _parse_iso(value: Any) -> float | None:
    """ISO 8601 → epoch seconds, tolerating the CLI's trailing ``Z``."""
    if not isinstance(value, str) or not value:
        return None
    text = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def _elapsed_ms(start: Any, end: Any) -> int:
    """Milliseconds between two ISO timestamps; ``0`` when either is absent.

    Never negative. Entries are written in order, but a clock step during a
    turn should not make a duration read as though the result preceded the
    call.
    """
    first = _parse_iso(start)
    last = _parse_iso(end)
    if first is None or last is None:
        return 0
    return max(0, int((last - first) * 1000))


def _iso_from_epoch_ms(value: Any) -> str:
    """Epoch milliseconds → ISO 8601, or ``""`` when there is no time."""
    if not isinstance(value, int) or value <= 0:
        return ""
    return datetime.fromtimestamp(value / 1000, tz=timezone.utc).isoformat()
