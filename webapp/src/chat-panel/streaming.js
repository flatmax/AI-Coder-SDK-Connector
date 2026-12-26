// Stream lifecycle handlers for the ChatPanel.
//
// Every event the Claude Code engine emits for a turn lands here, gets routed
// to the tab that owns the turn, and folds into that tab's block state. The
// module owns *when* state changes; `blocks.js` owns what the change means and
// `block-render.js` owns how it looks.
//
// Handlers, roughly in the order a turn produces them:
//
//   - `onSessionStarted`  — the engine's `init`: model, cwd, tools, mode
//   - `onStreamChunk`     — assistant text, block-keyed
//   - `onThinkingChunk`   — reasoning, same routing, different kind
//   - `onToolUse`         — a tool card
//   - `onPermissionRequest` / `onPermissionResolved` — the amber lock and what
//     came of it, matched to their card by `tool_use_id`
//   - `onToolResult`      — the result, attached by `tool_use_id`
//   - `onSubagentEvent`   — a `Task` row's description, status, usage
//   - `onStreamComplete`  — freeze the blocks onto a settled message, footer
//     and terminal-reason badge included
//   - `onRateLimit`, `onEngineHealth`, `onSystemEvent`, `onHookEvent` — out of
//     band, routed per specs5/5-webapp/chat.md § Engine Event Routing
//
// Why functional with `panel` as a parameter: matches the pattern established
// in tabs.js — the chat-panel module is too large to fit on one prototype, and
// Lit's reactive-property machinery doesn't compose cleanly with multi-class
// inheritance. Functional modules with explicit `panel` parameters keep the
// dependencies visible.
//
// Architectural contracts preserved here:
//
//   - Streaming state keyed by request ID. Each tab has its own `streams` Map
//     and its own block state; this module routes by request ID via
//     `findTabForRequest`, and to a turn parked with its background subagents
//     still running via `findBackgroundTurn` — an older turn's events keep
//     arriving after the next one starts, and they are that turn's.
//
//   - Chunks are cumulative *within a block*, not across a turn. The old
//     contract — every chunk carries the whole accumulated turn, so any one
//     chunk could rebuild the view — is gone. A chunk can rebuild its block
//     and nothing more, which is why `stageChunk` takes a block id and a `seq`
//     rather than a string.
//
//   - Chunks coalesced per animation frame. Rapid-fire chunks (every few ms)
//     don't trigger Lit re-renders faster than 60Hz. The synchronous drain
//     inside `onStreamChunk` is insurance against rAF starvation (tab
//     backgrounded, panel briefly display:none); both paths drain the same
//     staging map, so whichever runs second finds it empty.

import { setBackgroundTasks } from './background-tasks.js';
import {
  applyPermissionOutcome,
  applyReplayBlocks,
  applySubagentEvent,
  applyToolResult,
  applyToolUse,
  collectFilesModified,
  drainChunks,
  freezeBlocks,
  makeTurnBlocks,
  markAwaitingPermission,
  isConsultationWarning,
  noteConsultationNotice,
  noteConsultationPosture,
  resetTurnBlocks,
  stageChunk,
  subagentRowFor,
} from './blocks.js';
import {
  findSubagentTab,
  mirrorSubagentBlocks,
  settleLiveSubagentTabs,
  syncSubagentTab,
} from './subagent-tabs.js';
import {
  findBackgroundTurn,
  findTabForRequest,
  loadSubagentFeedIfEmpty,
  tabIsFollowingUp,
} from './tabs.js';
import { formatResetTime, limitTypeLabel } from '../rate-limit.js';

// ---------------------------------------------------------------
// Turn outcome (LED row state)
// ---------------------------------------------------------------

/**
 * Derive the LED-row outcome for one completed turn.
 *
 * The old version read our own apply pipeline's `EditResult` list. There is no
 * such list any more — the agent owns its edits and reports them as tool
 * results — so the inputs are the engine's own verdict on the turn:
 *
 *   - `is_error` — the turn failed. Red, whatever else it managed first.
 *   - `terminal_reason` — a turn that stopped for a bad reason (`max_turns`,
 *     a refusal, an engine fault) is not clean even when `is_error` is false.
 *   - `permission_denials` — not an error. A denied call is the permission
 *     system working; the LED staying green is the honest signal.
 *
 * A cancelled turn is reported `clean`: the user stopped it deliberately and a
 * red LED would read as a fault. `files.length` fills `appliedCount`, which
 * the tooltip renders as "N edits applied" — with Claude Code that means "N
 * files the turn modified", which is the same question the tooltip was always
 * answering.
 *
 * Returns the shape stored on `tab.lastEditOutcome`:
 * `{status: 'clean'|'error', appliedCount, failureReason}`.
 */
export function computeTurnOutcome(result, files) {
  const modified = Array.isArray(files) ? files : [];
  const appliedCount = modified.length;
  if (!result || typeof result !== 'object') {
    return { status: 'clean', appliedCount, failureReason: null };
  }
  if (result.cancelled) {
    return { status: 'clean', appliedCount, failureReason: null };
  }
  if (result.is_error) {
    return {
      status: 'error',
      appliedCount,
      failureReason: engineErrorReason(result),
    };
  }
  const reason = result.terminal_reason;
  if (typeof reason === 'string' && reason && reason !== 'completed') {
    return {
      status: 'error',
      appliedCount,
      failureReason: reason.replace(/_/g, ' '),
    };
  }
  return { status: 'clean', appliedCount, failureReason: null };
}

/**
 * A short diagnostic for a failed turn.
 *
 * `errors` is the CLI's own list and reads best when present. `api_error_status`
 * is an HTTP status on a turn whose subtype is still "success" — the one case
 * where the interesting fact is a number rather than a sentence.
 */
export function engineErrorReason(result) {
  const errors = Array.isArray(result?.errors) ? result.errors : [];
  const first = errors.find((e) => typeof e === 'string' && e);
  if (first) return first;
  if (Number.isFinite(result?.api_error_status)) {
    return `API error ${result.api_error_status}`;
  }
  if (typeof result?.subtype === 'string' && result.subtype) {
    return result.subtype.replace(/_/g, ' ');
  }
  return 'the turn failed';
}

// ---------------------------------------------------------------
// Run timer (assistant elapsed-time display)
// ---------------------------------------------------------------

/**
 * Re-render cadence for the live run timer, in ms. 250ms is
 * frequent enough that the one-decimal seconds display
 * advances smoothly to the eye, but far cheaper than the
 * per-chunk render rate — each tick is a single
 * requestUpdate.
 */
const RUN_TIMER_TICK_MS = 250;

/**
 * Start the panel-level run-timer ticker.
 *
 * One interval drives every tab's live elapsed counter. The
 * render path computes elapsed from
 * ``Date.now() - tab.streamStartedAt`` on each pass, so the
 * tick only needs to kick a dirty-check — it never mutates
 * state itself.
 *
 * Idempotent: calling it while already running is a no-op.
 * Self-stopping: once no tab has a live ``streamStartedAt``
 * the interval clears itself, so an idle panel holds no
 * timer.
 */
export function startStreamTimerTick(panel) {
  if (panel._streamTimerInterval != null) return;
  panel._streamTimerInterval = setInterval(() => {
    let anyActive = false;
    for (const tab of panel._tabs.values()) {
      if (hasLiveTimer(tab)) {
        anyActive = true;
        break;
      }
    }
    if (anyActive) {
      panel.requestUpdate();
    } else {
      stopStreamTimerTick(panel);
    }
  }, RUN_TIMER_TICK_MS);
}

/**
 * Stop the panel-level run-timer ticker. Called when no tab
 * has a live timer left, and on panel teardown from events.js's
 * detach path.
 *
 * Kicks one last render on the way out. Two displays read this
 * interval as their licence to show a live number — the run
 * timer itself, and a pending tool card's elapsed
 * (`renderToolTime` in block-render.js) — and withdrawing the
 * licence silently would leave whichever of them was on screen
 * frozen at its final value, still reading as though it were
 * advancing. The stranded-tool-card case is the one that needs
 * it: a turn that dies holding a pending call keeps that card
 * on screen afterwards, and it is the card most likely to be
 * stared at.
 */
export function stopStreamTimerTick(panel) {
  if (panel._streamTimerInterval != null) {
    clearInterval(panel._streamTimerInterval);
    panel._streamTimerInterval = null;
    panel.requestUpdate?.();
  }
}

/**
 * Stop the run-timer ticker if (and only if) no tab still has
 * a live timer. Called from the completion / error paths after
 * a tab's ``streamStartedAt`` is cleared so the interval doesn't
 * outlive the last running stream.
 */
export function maybeStopStreamTimerTick(panel) {
  for (const tab of panel._tabs.values()) {
    if (hasLiveTimer(tab)) return;
  }
  stopStreamTimerTick(panel);
}

/**
 * Whether a tab has a clock on screen that the ticker must keep advancing:
 * the turn it is streaming, or a settled turn main is following up on.
 */
function hasLiveTimer(tab) {
  return (tab.streamStartedAt != null && tab.streaming) || tabIsFollowingUp(tab);
}

// ---------------------------------------------------------------
// Routing
// ---------------------------------------------------------------

/**
 * The tab that owns a request, including one whose turn has just finished.
 *
 * Post-turn housekeeping — a compaction boundary, a late system event, a
 * permission resolution racing the result message — runs asynchronously after
 * `streamComplete`, by which time `currentRequestId` is already null. The spec
 * is explicit that the handler accepts both the current and the most recently
 * completed request ID (specs5/5-webapp/chat.md § Engine Event Routing).
 *
 * Returns `{tabId, tab, live, turn}` or null. `live` distinguishes "this turn
 * is still running" from "this is a straggler", which matters because a
 * straggler must not restart the streaming card. `turn` is the block state the
 * event folds into — the tab's own, or a parked background turn's.
 */
export function findTabForRecentRequest(panel, requestId) {
  if (!requestId) return null;
  const owner = liveOwner(panel, requestId);
  if (owner) {
    return {
      tabId: owner.tabId,
      tab: owner.tab,
      live: !owner.background,
      turn: owner.turn,
    };
  }
  for (const [tabId, tab] of panel._tabs) {
    if (tab.lastRequestId === requestId) {
      return { tabId, tab, live: false, turn: tab.turnBlocks };
    }
  }
  return null;
}

/**
 * Resolve the turn a live event belongs to and note whether its tab is active.
 * Returns null for a request no tab owns — a collaborator's stream reaching
 * our panel, or an event for a turn we already tore down.
 *
 * `turn` is the block state to fold into and `source` what the subagent-tab
 * helpers read it from: the tab itself for the turn it is streaming, or the
 * parked record for a turn whose background subagents outlived it
 * (`background: true`).
 */
function liveOwner(panel, requestId) {
  if (!requestId) return null;
  const tabId = findTabForRequest(panel, requestId);
  if (tabId) {
    const tab = panel._tabs.get(tabId);
    if (!tab) return null;
    return {
      tabId,
      tab,
      active: tabId === panel._activeTabId,
      turn: tab.turnBlocks,
      source: tab,
      background: false,
    };
  }
  const parked = findBackgroundTurn(panel, requestId);
  if (!parked) return null;
  return {
    tabId: parked.tabId,
    tab: parked.tab,
    active: parked.tabId === panel._activeTabId,
    turn: parked.turn.turnBlocks,
    source: parked.turn,
    background: true,
  };
}

/**
 * Move a tab's lingering turn aside before the next one starts.
 *
 * A turn whose result left background subagents running keeps
 * `currentRequestId` and `turnBlocks` after its presentation settles, because
 * that is where the subagents' remaining work arrives. The next send used to
 * overwrite both — dropping every later event for the older turn, and handing
 * its subagents' blocks to the new one. Parking it keeps both turns whole:
 * each event goes to the turn whose request id it carries.
 *
 * Returns whether a turn was parked.
 */
export function parkBackgroundTurn(tab) {
  const requestId = tab?.currentRequestId;
  if (!requestId || tab.streaming) return false;
  // A follow-up in progress is not carried along: the send hands main to the
  // new turn, and the CLI folds the prompt into the reply main was writing.
  tab.backgroundTurns.set(requestId, {
    requestId,
    turnBlocks: tab.turnBlocks,
    followUpStartedAt: null,
  });
  tab.turnBlocks = makeTurnBlocks();
  tab.currentRequestId = null;
  tab.followUpStartedAt = null;
  return true;
}

/**
 * Mark a tab's blocks dirty.
 *
 * Block state mutates in place — `blocks.js` patches the same records the
 * renderer already holds, because that is what makes a chunk an O(1) update
 * instead of a list rebuild. Lit cannot see an in-place mutation, so a bare
 * `requestUpdate()` is the correct signal: it schedules unconditionally rather
 * than diffing a property that never changed identity.
 *
 * Every fold also mirrors the turn's subagent blocks into their own tabs
 * (`subagent-tabs.js`), because a block belongs to two places at once: the row
 * inside this turn and the feed the subagent has its own tab for.
 *
 * Only the active tab repaints — and the active tab may be a subagent's rather
 * than the one that owns the request, which is why the mirror pass reports
 * whether it changed anything on screen. A background tab's blocks are still
 * updated; they render when the user switches to it.
 */
function markBlocksDirty(panel, owner) {
  const mirrored = mirrorSubagentBlocks(panel, owner.source);
  if (owner.active || mirrored) panel.requestUpdate();
}

/**
 * Notice main working on a turn whose result has already landed.
 *
 * A turn that leaves a background subagent running settles at its first
 * result: footer drawn, spinner stopped. When the subagent hands back, the
 * CLI wakes main to act on the report, and that reply can run for a minute
 * of tool calls before its `continuation` result revises the footer. Its
 * blocks were always folded into the turn, but nothing drew them — the
 * subagent's tab had gone green, Main showed a finished card, and the HUD
 * popped up out of apparent silence.
 *
 * Main-scope output (no `agent_id`) on a settled turn is that reply, so it
 * stamps the start of the follow-up; `renderMessage` draws the card live from
 * then until `settleTurnMessage` clears it.
 */
function noteFollowUp(panel, owner, requestId, agentId) {
  if (agentId) return;
  const { tab, source } = owner;
  const settled = owner.background
    || (tab.currentRequestId === requestId && !tab.streaming);
  if (!settled || source.followUpStartedAt != null) return;
  source.followUpStartedAt = Date.now();
  startStreamTimerTick(panel);
  panel.requestUpdate();
}

// ---------------------------------------------------------------
// Text and thinking chunks
// ---------------------------------------------------------------

/**
 * Handle a `stream-chunk` window event: assistant text for one block.
 *
 * Payload is `{block_id, seq, content, done}` with content cumulative within
 * the block. Staged rather than applied so a burst coalesces into one repaint
 * per frame; a chunk whose `seq` is stale for its block is discarded by
 * `stageChunk` and never reaches the renderer.
 */
export function onStreamChunk(panel, event) {
  routeChunk(panel, event.detail || {}, 'text');
}

/**
 * Handle a `thinking-chunk` window event.
 *
 * Same routing and the same block-keyed staging as text — the only difference
 * is the kind, which decides whether the block renders as prose or as a
 * collapsed thinking region.
 */
export function onThinkingChunk(panel, event) {
  routeChunk(panel, event.detail || {}, 'thinking');
}

function routeChunk(panel, detail, kind) {
  const requestId = detail.requestId;
  // `chunk` is the block-keyed payload. `content` is accepted as an alias so a
  // shell that still forwards the old positional name keeps working during the
  // conversion rather than silently dropping every chunk.
  const payload = detail.chunk ?? detail.content;
  if (!requestId || !payload || typeof payload !== 'object') return;
  const owner = liveOwner(panel, requestId);
  if (!owner) return;
  const { tab } = owner;
  if (!stageChunk(owner.turn, payload, kind)) return;
  noteFollowUp(panel, owner, requestId, payload.agent_id);
  scheduleFlush(panel);
  // Apply synchronously in addition to scheduling the rAF coalesce. The rAF
  // caps re-render rate for rapid chunks; the sync path is insurance against
  // rAF starvation (backgrounded tab, panel briefly display:none). Both drain
  // the same staging map, so whichever runs second finds it empty.
  if (owner.background || (requestId === tab.currentRequestId && tab.streaming)) {
    if (drainChunks(owner.turn)) markBlocksDirty(panel, owner);
  }
}

/**
 * Schedule (or coalesce) a deferred drain of every tab's staged chunks.
 *
 * One rAF active at a time; calls before it fires are no-ops, since the
 * pending rAF will see every write made in the meantime. Drains all tabs —
 * a background tab's blocks stay current without costing a repaint.
 */
export function scheduleFlush(panel) {
  if (panel._rafHandle != null) return;
  panel._rafHandle = requestAnimationFrame(() => {
    panel._rafHandle = null;
    let activeChanged = false;
    const activeTab = panel._tabs.get(panel._activeTabId);
    for (const tab of panel._tabs.values()) {
      // A parked turn's subagents are still streaming into it.
      const sources = [tab, ...(tab.backgroundTurns?.values() ?? [])];
      for (const source of sources) {
        if (!drainChunks(source.turnBlocks)) continue;
        if (tab === activeTab) activeChanged = true;
        // A drained chunk can be the first one for a block produced inside a
        // subagent, so the mirror runs on the same frame — otherwise the
        // subagent's tab would sit on "Working…" until the next tool event.
        if (mirrorSubagentBlocks(panel, source)) activeChanged = true;
      }
    }
    if (activeChanged) panel.requestUpdate();
  });
}

// ---------------------------------------------------------------
// Live token counter
// ---------------------------------------------------------------

/**
 * Handle a `turn-usage` window event: the turn's token counters so far.
 *
 * The payload is the whole running total (`{turn_model_usage}`), so it replaces
 * what the tab held rather than adding to it — the engine does the summing,
 * because it is the side that knows which assistant messages it has already
 * counted.
 *
 * Repaints for the owning tab only, and unlike a chunk it does not go through
 * the rAF staging: these arrive once per assistant message, a few times a turn,
 * so there is no burst to coalesce.
 *
 * A subagent's tab shows no counter of its own. The figure is the whole turn's,
 * including the subagent's own tokens, and it belongs on the card that claims
 * the turn.
 */
export function onTurnUsage(panel, event) {
  const { requestId, usage } = event.detail || {};
  if (!requestId) return;
  const owner = liveOwner(panel, requestId);
  if (!owner) return;
  const models = usage && typeof usage === 'object'
    ? usage.turn_model_usage
    : null;
  if (!models || typeof models !== 'object') return;
  owner.turn.usage = usage;
  if (owner.active && !owner.background) panel.requestUpdate();
}

// ---------------------------------------------------------------
// Tool cards
// ---------------------------------------------------------------

/**
 * Handle a `tool-use` window event: a tool card for the turn.
 *
 * Cards are keyed by the SDK's `tool_use_id` and appear in arrival order,
 * interleaved with the text and thinking blocks around them.
 */
export function onToolUse(panel, event) {
  const { requestId, data } = event.detail || {};
  const owner = liveOwner(panel, requestId);
  if (!owner || !data) return;
  if (!applyToolUse(owner.turn, data)) return;
  noteFollowUp(panel, owner, requestId, data.agent_id);
  markBlocksDirty(panel, owner);
}

/**
 * Handle a `tool-result` window event.
 *
 * Attaches to its card by `tool_use_id`. A result for a card we never saw is
 * dropped by `applyToolResult` rather than rendered headless.
 */
export function onToolResult(panel, event) {
  const { requestId, data } = event.detail || {};
  const owner = liveOwner(panel, requestId);
  if (!owner || !data) return;
  if (applyToolResult(owner.turn, data)) markBlocksDirty(panel, owner);
}

// ---------------------------------------------------------------
// Permission gating of tool cards
// ---------------------------------------------------------------

/**
 * Handle a `permission-request` window event.
 *
 * The dialog is its own component and owns the decision; this handler only
 * marks the tool card amber so the transcript shows *why* the turn stopped
 * moving. The payload carries `tool_use_id`, so no correlation table is needed.
 *
 * Session-wide rather than turn-scoped, so the request ID comes from the
 * payload and may name a turn that has just finished — a permission request
 * outliving its own `streamComplete` is possible when the engine is torn down
 * mid-ask.
 */
export function onPermissionRequest(panel, event) {
  const data = event.detail || {};
  const toolUseId = data.tool_use_id;
  if (!toolUseId) return;
  const owner = findTabForRecentRequest(panel, data.request_id);
  if (!owner) return;
  if (markAwaitingPermission(owner.turn, toolUseId)) {
    if (owner.tabId === panel._activeTabId) panel.requestUpdate();
  }
}

/**
 * Handle a `permission-resolved` window event.
 *
 * Allow clears the lock and the call goes back to pending. Anything else — a
 * denial, a timeout, a shutdown — records the reason on the card, because the
 * agent was given that same reason and the transcript should show what it was
 * told.
 */
export function onPermissionResolved(panel, event) {
  const data = event.detail || {};
  if (!data.tool_use_id) return;
  const owner = findTabForRecentRequest(panel, data.request_id);
  if (!owner) return;
  if (applyPermissionOutcome(owner.turn, data)) {
    if (owner.tabId === panel._activeTabId) panel.requestUpdate();
  }
}

/**
 * Handle a `permission-mode-changed` broadcast.
 *
 * The selector flips here and only here. It never updates optimistically: the
 * mode is engine state, a `set_permission_mode` call can be refused, and a
 * selector showing `acceptEdits` while the engine is in `default` is a lie
 * about what the next tool call will do
 * (specs5/5-webapp/chat.md § Permission Mode Selector).
 */
export function onPermissionModeChanged(panel, event) {
  const data = event.detail || {};
  const mode = typeof data.mode === 'string' ? data.mode : null;
  if (!mode) return;
  panel._permissionMode = mode;
  panel._permissionModePending = false;
}

// ---------------------------------------------------------------
// Session and subagents
// ---------------------------------------------------------------

/**
 * Handle a `session-started` window event — the engine's `init` message.
 *
 * Carries the model, cwd, the tool and MCP inventories, the slash commands the
 * CLI knows, and the permission mode the session actually started in. The mode
 * is adopted here rather than assumed, so a session resumed into `acceptEdits`
 * shows `acceptEdits`.
 */
export function onSessionStarted(panel, event) {
  const { data } = event.detail || {};
  if (!data || typeof data !== 'object') return;
  panel._sessionInfo = data;
  if (typeof data.permission_mode === 'string' && data.permission_mode) {
    panel._permissionMode = data.permission_mode;
  }
  panel.requestUpdate();
}

/**
 * Handle a `subagent-event` window event.
 *
 * Folds into the row for its task. Rows are patched, never replaced — fields
 * arrive spread across four message types and a later event with fewer fields
 * must not blank what an earlier one supplied.
 *
 * The row is only half of it. Every event also syncs the subagent's own tab in
 * the strip (`subagent-tabs.js`), so a subagent doing minutes of work has a
 * feed of its own instead of interleaving with the turn the user is reading —
 * specs5/5-webapp/subagent-browser.md § Tab Strip. Both views come from this
 * one event and the same block records; the row is the evidence the delegation
 * happened, the tab is where its work is legible.
 */
export function onSubagentEvent(panel, event) {
  const { requestId, data } = event.detail || {};
  const owner = liveOwner(panel, requestId);
  if (!owner || !data) return;
  const turn = owner.turn;
  if (!applySubagentEvent(turn, data)) return;
  const synced = syncSubagentTab(
    panel,
    requestId,
    subagentRowFor(turn, data),
    owner.source,
  );
  markBlocksDirty(panel, owner);
  if (!synced) return;
  // The strip, the LED row and the tab's own label all just changed, and none
  // of them is a reactive property — `_tabs` is a Map mutated in place.
  if (synced.created) startStreamTimerTick(panel);
  panel.requestUpdate();
}

// ---------------------------------------------------------------
// Out-of-band engine events
// ---------------------------------------------------------------

/**
 * Handle a `rate-limit` window event.
 *
 * Warning on `allowed_warning`, error on `rejected`, both naming when the
 * limit resets — a rate-limit notice with no reset time tells the user they
 * are blocked without telling them for how long, which is the least useful
 * half of the message (specs5/5-webapp/chat.md § Engine Event Routing).
 *
 * `allowed` is the ordinary case and says nothing.
 */
export function onRateLimit(panel, event) {
  const { data } = event.detail || {};
  if (!data || typeof data !== 'object') return;
  const status = data.status;
  if (status !== 'allowed_warning' && status !== 'rejected') return;
  // The window's name in the same words the HUD's section uses, so a toast
  // and the section it sends the reader to do not name one limit two ways.
  const named = limitTypeLabel(data.rate_limit_type);
  const kind = named ? `${named} limit` : 'Rate limit';
  const resets = formatResetTime(data.resets_at);
  const when = resets ? ` — resets ${resets}` : '';
  if (status === 'rejected') {
    panel._emitToast(`⏱️ ${kind} reached${when}`, 'error');
  } else {
    panel._emitToast(`⏱️ Approaching the ${kind}${when}`, 'warning');
  }
}

/**
 * Handle an `engine-health` window event.
 *
 * No toast. A mirror gap means this turn did not reach the repo-local
 * transcript, which is a standing condition rather than an interruption — the
 * health banner owns saying so, and the affected turn's footer carries its own
 * marker.
 *
 * `detail` *is* the payload here, with no `{requestId, data}` envelope around
 * it: engine health is session-wide (`turn_scoped=False` on the engine side),
 * so the shell has no request id to pair it with.
 */
export function onEngineHealth(panel, event) {
  const data = event.detail;
  // Arrays are excluded rather than tolerated: this is a whole-record
  // replacement, so anything that is not a record would drop a real warning
  // in favour of nothing.
  if (!data || typeof data !== 'object' || Array.isArray(data)) return;
  panel._engineHealth = data;
  // A downed engine runs nothing in the background: the commands were its
  // children. The server sends no set of its own to say so — this report is
  // the news — and the next process starts with nothing running.
  if (data.connected === false) setBackgroundTasks(panel, []);
}

/**
 * The `system-event` subtypes that say something to the *user*, and what.
 *
 * Returns null for everything else, which is most of them and deliberately:
 * `unknown_step`, `unknown_message` and `step_unreadable` are forward-compat
 * diagnostics about *our* reader rather than about the user's turn, and they
 * have a home already in `.aic-dc/engine-errors.jsonl` and the Debug section.
 * Putting them in the transcript would spend the reader's attention on our
 * bookkeeping.
 *
 * The three here are the opposite: each is the engine explaining, in its own
 * words, something that happened to the turn in front of the user.
 *
 * `text` goes in the transcript and `toast` is the glance. They differ on
 * purpose — the same lesson `pre_compact` taught below, from the other
 * direction. A toast expires in about three seconds; a rate-limit message
 * naming a retry delay is worth more than three seconds, and the user may not
 * be looking. So the durable copy carries the engine's whole message and the
 * toast carries only enough to send them to it.
 *
 * @param {string} subtype
 * @param {object} data — the subtype's own payload
 * @returns {{text: string, toast: string, severity: string}|null}
 */
export function systemNotice(subtype, data) {
  const payload = data && typeof data === 'object' ? data : {};
  const message = typeof payload.message === 'string' ? payload.message.trim() : '';
  if (subtype === 'engine_error') {
    // The HTTP code earns its place: 429 is the free tier's request ceiling
    // and the single most likely reason an Antigravity turn dies mid-way,
    // and it reads very differently from a 500.
    const code = Number.isFinite(payload.http_code) && payload.http_code
      ? ` (HTTP ${payload.http_code})`
      : '';
    return {
      text: `The engine reported an error${code}: ${message || 'no message was given.'}`,
      toast: '❌ The engine reported an error',
      severity: 'error',
      collapse: true,
    };
  }
  if (subtype === 'consultation_posture') {
    // The standing condition, raised once at the head of every
    // consultation tab before the model has said anything. Its counterpart
    // for the asking model is the first sentence of the bridge's grounding
    // header, which is unconditional for the same reason: the consultation
    // that *tries* to read a file and is stopped announces itself, and the
    // one that answers from its weights without trying does not. A tab
    // that only speaks on a refusal is silent in exactly the second case.
    //
    // No toast. This is true of every consultation, and a toast on each
    // one is a notification the reader learns to dismiss — which would
    // also cost the `consultation_ungrounded` toast beside it, where a
    // retrieval really was attempted and lost.
    return {
      text: message
        || 'A second opinion runs with no tools and no repository access.',
      severity: 'info',
    };
  }
  if (subtype === 'consultation_breach') {
    // The inverse of `consultation_ungrounded`, and the only notice in this
    // file that should never fire: a tool a consultation was not permitted
    // to use came back with output rather than an error, so it ran. The card
    // beside it renders `agy`'s own success, truthfully, which is exactly
    // why this has to be louder than the card.
    //
    // Not folded into `engine_error`, which was the first cut. That entry
    // prefixes "The engine reported an error", and the engine reported no
    // error — this app did, about the engine. It also sets `collapse`, so a
    // later error of that subtype in the same turn would quietly replace
    // the one row saying containment failed.
    return {
      text: message
        || 'A tool ran inside a second opinion that permits none: the '
          + 'consultation gate did not hold.',
      toast: '⚠️ A consultation escaped its gate',
      severity: 'error',
    };
  }
  if (subtype === 'consultation_unverified') {
    // The third thing a barred call can end as, beside refused and escaped:
    // this app could not establish which. No refusal mark came back with it
    // and no output did either — rejected upstream, or killed between the
    // request and the result. The row beside `consultation_ungrounded` says
    // "nothing was read", which is a fact about a refusal and a fabrication
    // about a call nobody watched finish, so the two cannot share a branch.
    //
    // Warning rather than error: nothing is known to have gone wrong. It is
    // the certainty that is missing, not the containment.
    //
    // No `collapse`, for `consultation_ungrounded`'s reason — raised once
    // per consultation, so there is no second row to supersede, and setting
    // it would let a later consultation in the same turn erase this one.
    return {
      text: message
        || 'This consultation reached for a tool and ended without saying '
          + 'what came back from it.',
      toast: '❔ A consultation call went unaccounted for',
      severity: 'warning',
    };
  }
  if (subtype === 'consultation_ungrounded') {
    // AG-R-22. The gate held and the model narrated around it: asked for a
    // page it could not fetch, `agy` has been measured both declining
    // honestly and answering with invented page contents, from the same
    // policy and the same shape of prompt. So the app says that a retrieval
    // came back empty, because it is the only party that knows for certain
    // and the answer above cannot be trusted to mention it.
    //
    // The sentence names no tool, and the fallback below must not either:
    // this is raised once, at the first such call, with further refused
    // cards rendering beneath it, so any list in it is an inventory that
    // has stopped being kept. The names are on the cards.
    //
    // `collapse` is deliberately absent. These are one per consultation by
    // construction — the pump raises it at the first refusal and not again
    // — so there is never a second card to supersede, and setting it would
    // let a second consultation in the same turn overwrite the first's
    // card, erasing the record of an answer still sitting above it.
    //
    // It carries an `agent_id`, so the row below routes it into the
    // consultation's own tab. Main is not left silent: the answer handed
    // back opens with the same statement in the bridge's voice, and that is
    // the first paragraph of the `second_opinion` result card.
    return {
      text: message
        || 'This consultation reached for a tool and got nothing back: a '
          + 'second opinion runs with no tools and no repository access.',
      toast: '🚫 The consultation had no tools',
      severity: 'warning',
    };
  }
  if (subtype === 'turn_timeout') {
    const seconds = Number.isFinite(payload.seconds) ? payload.seconds : null;
    const bound = seconds === null ? '' : ` after ${Math.round(seconds)}s`;
    return {
      text:
        `The turn was abandoned${bound} because it exceeded this engine's `
        + 'time limit. Anything it had already done stands — including any '
        + 'file it had already written.',
      toast: '⏱️ The turn timed out',
      severity: 'error',
      collapse: true,
    };
  }
  if (subtype === 'stop_acknowledged') {
    // ⏹ landed and the screen is now final. Without this the freeze reads
    // as a hang: text simply stops arriving, which is also what a model
    // thinking looks like, and the turn's own "stopped" badge cannot
    // appear until the turn ends — which is the part taking the time.
    //
    // No action and no toast. There is nothing for the reader to decide
    // yet, and a toast would fire on every stop; the escalation belongs to
    // `stop_ignored` below, which only appears if the wind-down drags.
    // `collapse` so that a stop during a second turn replaces this rather
    // than stacking a second copy of the same sentence.
    return {
      text:
        'Stopped. The engine is finishing the reply it had already '
        + 'started — nothing further will be shown, and anything it '
        + 'had already done stands.',
      toast: '',
      severity: 'info',
      collapse: true,
    };
  }
  if (subtype === 'stop_ignored') {
    // The user pressed ⏹ and the turn kept going. Two causes, one
    // experience, and the card says which because the two call for
    // different things from the reader:
    //
    //   `revived` — a `Stop` hook this app does not own answered
    //   `continue`, putting back a loop the gate had ended. Measured as a
    //   ping-pong at roughly two model invocations a second, so it is
    //   spending money while it says this (`risks.md` AG-R-16).
    //
    //   otherwise — the turn is producing prose, which asks permission for
    //   nothing and so cannot be starved. It runs to its own end and costs
    //   only the words (AG-19's residual gap).
    //
    // The action is offered rather than taken. Restarting ends the session
    // the user is holding, which is why AG-19 makes it theirs to choose.
    const seconds = Number.isFinite(payload.seconds)
      ? `${Math.round(payload.seconds)}s`
      : 'a while';
    const why = payload.revived
      ? 'Something outside AIC⚡DC is restarting it each time the stop takes '
        + 'effect — most likely a `Stop` hook in your own `hooks.json`. It is '
        + 'calling the model repeatedly while this message is on screen.'
      : 'The turn is writing a reply rather than using tools, and a reply '
        + 'cannot be interrupted part-way. It will finish on its own.';
    return {
      text: `You stopped this turn ${seconds} ago and it has not ended. ${why}`,
      toast: '⏹ The turn has not stopped',
      severity: 'warning',
      collapse: true,
      // Restarting resumes the same conversation, so the context survives;
      // what is lost is the turn in flight, which is the one the user has
      // already asked to be rid of.
      action: payload.revived
        ? { label: 'Force restart the engine', method: 'ClaudeCodeService.restart_session' }
        : null,
    };
  }
  if (subtype === 'engine_notice' && message) {
    // The harness speaking rather than the model. `steps.py` routes it here
    // instead of into a text block precisely so it is not rendered as the
    // assistant's prose — which only works if something renders it at all.
    return { text: message, toast: '', severity: 'info' };
  }
  return null;
}

/**
 * Handle a `system-event` window event.
 *
 * `conversation_reset` — the engine dropped the conversation underneath us.
 * The user's next turn will start from nothing, so saying so is the difference
 * between a surprise and an explanation.
 *
 * **Everything else used to fall off the end of this function**, and the
 * phase-4 live run is what made that visible. A turn died on a free-tier
 * `429`; the engine reported it as a step addressed to `TARGET_USER` carrying
 * the quota, the limit and *"Please retry in 29.957436016s"*; `steps.py`
 * translated it faithfully into an `engine_error`; and the chat rendered two
 * tool cards and a stop, with no badge, no message and no advice. The
 * bridge's own docstring in `app-shell/index.js` says these are "surfaced
 * rather than swallowed, because a silently dropped message type is how a CLI
 * upgrade breaks the UI invisibly" — which was the intent, and this handler
 * was where it stopped being true.
 *
 * The mechanism is not engine-specific even though the run that found it was:
 * this is the shared chat panel, so any engine's `engine_error` met the same
 * silence. Only the *frequency* is Antigravity's, because the free tier caps
 * at 20 requests.
 *
 * **A failing turn reports one failure, not one card per attempt.** Measured
 * against a live 429 on 2026-09-03: a single rate limit produced *four*
 * cards totalling ~4,500 characters, because the engine retries and each
 * attempt reports the same failure with a little more gRPC detail than the
 * last. Four walls of `map[@type:type.googleapis.com/google.rpc.QuotaFailure…]`
 * is its own kind of unreadable — the opposite failure to the silence this
 * handler was written to fix, and no better. So a `collapse` notice replaces
 * the previous card of its own subtype within the same turn instead of
 * stacking, and the last telling wins because it is the most complete.
 *
 * The trade is stated rather than hidden: two genuinely different errors in
 * one turn leave only the second on screen. The full sequence is in the
 * server log either way, and a turn's outcome is its last error. Subtypes
 * without `collapse` — `engine_notice` — always append, because two harness
 * notices are two facts and collapsing them would lose one.
 *
 * **An event that names an agent is that agent's, not the session's.** Every
 * block on the stream is scoped by `agent_id` and drawn in the matching
 * subagent tab; this handler was the last producer not to honour that, so a
 * consultation's own warning landed in Main while its tab — which held the
 * cards the warning was about — said nothing. Scoped events are routed;
 * unscoped ones are the session speaking and stay in Main. A scoped event
 * whose tab is closed falls back to Main rather than being dropped.
 *
 * `pre_compact` deliberately does not toast. The compaction it announces runs
 * for tens of seconds; the toast expired after three, so the stall it existed
 * to explain was unexplained for most of its duration.
 * `aic-compaction-progress` reads the same event off the same window channel
 * and holds an indicator until the engine retracts it — see
 * compaction-progress.js. Toasting as well would announce one compaction
 * twice, in two places, with two lifetimes; and it would announce the CLI's
 * speculative background compaction, which fires the same hook and stalls
 * nothing, as though the session were waiting.
 */
export function onSystemEvent(panel, event) {
  const { data, requestId } = event.detail || {};
  const subtype = data?.subtype;
  if (subtype === 'conversation_reset') {
    panel._emitToast('The engine reset the conversation', 'warning');
    return;
  }
  const notice = systemNotice(subtype, data?.data);
  if (!notice) return;

  // An event about one subagent belongs in that subagent's tab, beside the
  // cards it is about — the same scoping every block on the payload's
  // `agent_id` already gets, which this handler was the last producer not to
  // honour. Only events that carry one are moved; everything else is the
  // session speaking and stays in Main. A scoped event whose tab is not open
  // — a consultation the user closed, a reconnect mid-turn — falls back to
  // Main rather than being dropped, because an unsaid warning is worse than
  // one in the wrong place.
  const agentId = typeof data?.data?.agent_id === 'string' ? data.data.agent_id : '';

  // A consultation notice is also the container's standing condition, so it
  // is recorded before it is placed. Recorded *as well as*, not instead of:
  // the row still goes where it went, because the tab is still the full view
  // and a banner on the inline card is not a reason to stop saying it there.
  // The banner is what reaches a reader who never opens the tab, which under
  // inline-as-default is most of them (AG-29).
  noteConsultationPosture(panel, agentId, subtype, notice);
  // And, for the three that are warnings rather than framing, onto the card
  // itself. See below for why that replaces the Main fallback rather than
  // joining it.
  const onCard = noteConsultationNotice(panel, agentId, subtype, notice);
  // From the subtype, not from whether anything was recorded: a *repeat* of a
  // warning records nothing and must still not fall through to Main.
  const cardOnly = !!agentId && isConsultationWarning(subtype);

  const scoped = agentId ? findSubagentTab(panel, agentId) : null;
  // A consultation warning with no tab does **not** fall back to Main any
  // more. The fallback above is a safety net for a scoped event with nowhere
  // to go, and it was written when every consultation had a tab, so "nowhere"
  // meant a tab the user had closed. Under inline-as-default a consultation
  // has no tab until it is asked for, so that exception would become the
  // normal path and every refusal would file itself as a top-level row in the
  // main transcript — detached from the stream that caused it, and reading as
  // though the parent turn had been refused rather than the consultant.
  //
  // The card is the third surface, and it is the one the reader is already
  // looking at. The toast still fires, which is what covers a warning raised
  // while the reader is scrolled away.
  const messages = scoped ? scoped.tab.messages : panel.messages;

  const turn = requestId ?? null;
  const last = messages[messages.length - 1];
  // A card-only notice appends nothing, so this guard cannot see a repeat of
  // one — `noteConsultationNotice` is what deduplicates those, and it already
  // reported whether this text was new. A repeat must not re-toast.
  if (cardOnly && !scoped && !onCard) return;
  if (last?.system_event && last.content === notice.text) return;

  // `system_event: true` is what `renderMessage` reads for the label and the
  // styling — **not** `role`, which only distinguishes You from Assistant.
  // A `{role: 'system'}` message renders under an "Assistant" heading, which
  // is precisely the attribution `steps.py` routes these away from a text
  // block to avoid. Matches the five other producers of engine-authored rows
  // (`events.js`, `tabs.js`, `subagent-tabs.js`).
  const row = {
    role: 'user',
    content: notice.text,
    system_event: true,
    // Carried so a retry can find the card it supersedes. Prefixed like the
    // other engine-authored fields rather than named `subtype`, which the
    // result payloads already use for something else.
    system_subtype: subtype,
    system_request: turn,
    // An escalation the card offers and does not take. Only `stop_ignored`
    // sets one today; `renderMessage` draws a button for whatever is here.
    system_action: notice.action || null,
  };
  const supersedes =
    notice.collapse
    && last?.system_event
    && last.system_subtype === subtype
    && last.system_request === turn;
  const next = supersedes
    ? [...messages.slice(0, -1), row]
    : [...messages, row];
  if (scoped) {
    scoped.tab.messages = next;
  } else if (!cardOnly) {
    panel.messages = next;
  }

  // The toast is the glance and fires once per distinct report; a retry that
  // only refines the card it replaces does not re-interrupt the reader.
  // The toast fires whichever surface took the row, and that is the point of
  // it for a scoped one: the tab is opt-in, so a reader who never opens it is
  // told something happened by the only channel that reaches every reader.
  if (notice.toast && !supersedes) panel._emitToast(notice.toast, notice.severity);
  panel.requestUpdate();
}

/**
 * Handle a `hook-event` window event.
 *
 * Hooks are the user's own configuration running, and narrating each one would
 * turn a configured workflow into a stream of notifications. One case earns a
 * word: a hook that *blocked* something explains a tool call the user is about
 * to see fail.
 *
 * `PreCompact` is deliberately not one of them, though the compaction notice is
 * real — the `systemEvent` our own PreCompact hook broadcasts drives
 * `aic-compaction-progress`. Toasting here as well would announce one compaction
 * twice over, and more than that in principle: `hookEvent` carries a `phase`,
 * so one hook run reports itself as `hook_started` and again as
 * `hook_response`.
 */
export function onHookEvent(panel, event) {
  const { data } = event.detail || {};
  if (!data || typeof data !== 'object') return;
  if (data.outcome === 'block' || data.outcome === 'blocked') {
    const tool = data.tool_name ? ` ${data.tool_name}` : '';
    panel._emitToast(`🪝 A hook blocked${tool}`, 'warning');
  }
}

// ---------------------------------------------------------------
// Stream complete
// ---------------------------------------------------------------

/**
 * Handle a `stream-complete` window event.
 *
 * Freezes the turn: its blocks, its subagent rows, and the result summary the
 * footer renders, all copied onto one settled assistant message so a later
 * event cannot rewrite history the user has already read.
 *
 * `content` is the engine's `response`, which is the concatenation of the
 * turn's *text* blocks only. That matters beyond convenience — copy, paste and
 * read-aloud all read `content`, and thinking is excluded structurally rather
 * than by each of those remembering to filter it.
 *
 * A turn that produced no blocks at all still appends a message when it
 * errored: an empty transcript with a red LED gives the user nothing to read.
 *
 * A turn can end more than once — see `settleTurnMessage`. When it ends again
 * after the next turn has started, it has been parked (`parkBackgroundTurn`)
 * and `settleBackgroundTurn` revises it without touching the running turn.
 */
export function onStreamComplete(panel, event) {
  const { requestId, result } = event.detail || {};
  if (!requestId) return;
  // Task ids this result did *not* end — see `settleLiveSubagentTabs` and the
  // teardown below. Absent on a synthetic footer the browser built itself, and
  // on any engine older than the background drain, so an empty list is the
  // safe reading: tear the turn down exactly as before.
  const backgroundTasks = Array.isArray(result?.background_tasks)
    ? result.background_tasks.filter((id) => typeof id === 'string' && id)
    : [];
  const ownerTabId = findTabForRequest(panel, requestId);
  if (!ownerTabId) {
    settleBackgroundTurn(panel, requestId, result, backgroundTasks);
    return;
  }
  const ownerTab = panel._tabs.get(ownerTabId);
  if (!ownerTab) return;
  const ownerIsActive = ownerTabId === panel._activeTabId;

  if (requestId === ownerTab.currentRequestId) {
    const turn = ownerTab.turnBlocks;
    const startedAt = ownerTab.streamStartedAt;
    // `user_message_id` identifies the turn for `rewind_files`. Stamped onto
    // the user message that started it, because that is the card the undo
    // affordance belongs on — "put the files back the way they were before I
    // asked this". A continuation's user message is long settled, and the
    // last one in the tab may by now belong to a later turn.
    if (
      !result?.continuation
      && typeof result?.user_message_id === 'string'
      && result.user_message_id
    ) {
      stampUserMessageId(ownerTab, result.user_message_id);
    }
    const files = settleTurnMessage(panel, ownerTab, ownerTab, requestId, result, {
      durationMs: typeof startedAt === 'number'
        ? Math.max(0, Date.now() - startedAt)
        : null,
    });

    ownerTab.lastEditOutcome = computeTurnOutcome(result, files);
    // Subagent tabs settle with the turn, *except* the ones the engine says
    // are still running. A result message ends a turn, not the run — a
    // background subagent outlives the turn that spawned it — so one still
    // marked live here is either a task whose terminal event never arrived
    // (outcome *unknown*, never "completed", per
    // specs5/5-webapp/subagent-browser.md § Status LEDs) or one still working.
    // Only `background_tasks` distinguishes them. The tabs stay in the strip
    // until the turn that owns them finishes.
    settleLiveSubagentTabs(
      panel,
      requestId,
      ownerTab.lastEditOutcome.status === 'error',
      backgroundTasks,
    );
    // A subagent tab the user is *currently reading* that settles with an
    // empty feed fills from its transcript now, rather than making them click
    // away and back to trigger the read the active-tab setter would have done.
    // The active tab alone, so a turn that fanned out to twelve empty tabs
    // costs one read and not twelve — the same rule § Refresh and Reconnect
    // applies to reconnects.
    loadSubagentFeedIfEmpty(panel, panel._activeTabId);
    // The turn's *presentation* is finished either way — footer rendered,
    // spinner stopped, composer released — but a turn with background work
    // still on the stream keeps the state that work arrives through: emptying
    // `turnBlocks` or clearing `currentRequestId` would route the subagent's
    // remaining blocks nowhere and its tab would stay as empty as it looked
    // before the engine started following it. The next send parks it
    // (`parkBackgroundTurn`) rather than overwriting it.
    if (backgroundTasks.length === 0) {
      resetTurnBlocks(turn);
      ownerTab.currentRequestId = null;
    }
    ownerTab.streaming = false;
    ownerTab.streamingContent = '';
    ownerTab.streamStartedAt = null;
    maybeStopStreamTimerTick(panel);
    // Remember the completed request ID so post-turn housekeeping — a
    // compaction boundary, a late permission resolution — still routes here.
    ownerTab.lastRequestId = requestId;
    panel.requestUpdate();
  }

  ownerTab.streams.delete(requestId);
  if (!ownerIsActive) panel.requestUpdate();
}

/**
 * A result for a turn parked behind a newer one.
 *
 * Its background subagents finished, or main answered their notification: the
 * engine revises that turn's footer with a `continuation` result. Everything
 * here touches the parked record and the settled message alone — the tab's
 * streaming state, run timer and edit LED belong to whichever turn is running
 * now, and a stale result must not stop it.
 */
function settleBackgroundTurn(panel, requestId, result, backgroundTasks) {
  const parked = findBackgroundTurn(panel, requestId);
  if (!parked) return;
  const { tab, turn } = parked;
  settleTurnMessage(panel, tab, turn, requestId, result, { durationMs: null });
  if (result?.is_error) emitEngineErrorToast(panel, result);
  settleLiveSubagentTabs(
    panel,
    requestId,
    Boolean(result?.is_error),
    backgroundTasks,
  );
  loadSubagentFeedIfEmpty(panel, panel._activeTabId);
  if (backgroundTasks.length === 0) tab.backgroundTurns.delete(requestId);
  panel.requestUpdate();
}

/**
 * Fold a turn's blocks and result into its settled assistant message.
 *
 * `source` is where the turn's blocks live — the tab for the turn it is
 * streaming, or a parked record. Appends the message, or revises the one a
 * continuation already settled. Returns the files the turn modified.
 *
 * A result can arrive more than once for a request: a background subagent
 * outlives the turn's result and main is woken for a follow-up, which ends in
 * a result flagged `continuation` (`session.py` § `_complete`). Those revise
 * the message rather than appending a second one — every field on the payload
 * is cumulative over the request, so a second message would repeat the whole
 * turn under a second footer, and the subagent row with it.
 */
function settleTurnMessage(panel, tab, source, requestId, result, { durationMs }) {
  // Whatever main was following up on, this result is its end.
  source.followUpStartedAt = null;
  // Drain anything staged but not yet applied: the engine can send the
  // result immediately after its last chunk, before the rAF fires.
  drainChunks(source.turnBlocks);
  // Last chance to mirror: the turn's blocks are emptied once it settles, and
  // a subagent's final tool result can arrive on the same tick as the result.
  mirrorSubagentBlocks(panel, source);

  const turn = source.turnBlocks;
  const blocks = freezeBlocks(turn);
  const subagents = [...turn.subagents.values()].map((row) => ({ ...row }));
  // Union of the engine's own list and the one recovered from the blocks.
  // The result message is authoritative when it arrives, but a turn that
  // ended badly may carry tool results it never summarised.
  const files = [...new Set([
    ...(Array.isArray(result?.files_modified) ? result.files_modified : []),
    ...collectFilesModified(blocks),
  ])].filter((path) => typeof path === 'string' && path);
  const content = typeof result?.response === 'string' ? result.response : '';

  const settled = {
    role: 'assistant',
    // The request this turn answered, so a continuation can find the message
    // it has to revise. Nothing else reads it.
    requestId,
    content,
    blocks,
    subagents,
    files,
    turn: result && typeof result === 'object' ? { ...result } : {},
    terminalReason: result?.terminal_reason ?? null,
    ...(durationMs != null ? { durationMs } : {}),
  };
  const revising = result?.continuation ? findSettledTurn(tab, requestId) : -1;
  if (revising >= 0) {
    const previous = tab.messages[revising];
    tab.messages = [
      ...tab.messages.slice(0, revising),
      {
        ...settled,
        // The run timer stopped when the turn's presentation finished, so
        // there is no new wall-clock reading to take. The first one measured
        // what the user waited for and is the one the ⏱ chip means.
        ...(previous.durationMs != null ? { durationMs: previous.durationMs } : {}),
      },
      ...tab.messages.slice(revising + 1),
    ];
  } else if (blocks.length > 0 || content || result?.is_error) {
    tab.messages = [...tab.messages, settled];
  }

  if (source === tab) {
    if (result?.is_error) emitEngineErrorToast(panel, result);
    if (result?.deferred_tool_use) emitDeferredToolToast(panel, result);
  }
  return files;
}

/**
 * The index of the settled assistant message for a request, or -1.
 *
 * Walks backwards because the answer is almost always the last message, and
 * because a turn that revises itself may have had system or user messages
 * appended after it — a commit notice, a collaborator's prompt.
 */
function findSettledTurn(tab, requestId) {
  for (let i = tab.messages.length - 1; i >= 0; i -= 1) {
    const message = tab.messages[i];
    if (message?.role === 'assistant' && message.requestId === requestId) return i;
  }
  return -1;
}

/**
 * Stamp `user_message_id` onto the most recent user message in a tab.
 *
 * Walks backwards to the last user message rather than assuming it is the last
 * message: by the time a result arrives the assistant message for the turn may
 * already be appended, and on a collaborator's client the ordering is whatever
 * the broadcasts delivered.
 */
function stampUserMessageId(tab, userMessageId) {
  for (let i = tab.messages.length - 1; i >= 0; i -= 1) {
    const message = tab.messages[i];
    if (message?.role !== 'user') continue;
    if (message.user_message_id) return;
    tab.messages = [
      ...tab.messages.slice(0, i),
      { ...message, user_message_id: userMessageId },
      ...tab.messages.slice(i + 1),
    ];
    return;
  }
}

/**
 * Toast for a turn the engine reported as failed.
 *
 * One toast, naming what the engine said. There is no provider-error
 * classifier on this path — the CLI owns the retry and the classification, and
 * inventing a taxonomy on top of `errors[]` would put our guess in front of
 * its answer.
 */
export function emitEngineErrorToast(panel, result) {
  panel._emitToast(`❌ ${engineErrorReason(result)}`, 'error');
}

/**
 * Toast for a turn that ended with a tool call deferred.
 *
 * The call did not run and will not run: the turn ended holding it. Silence
 * here reads as a turn that simply chose not to act.
 */
export function emitDeferredToolToast(panel, result) {
  const deferred = result?.deferred_tool_use;
  const name = deferred && typeof deferred === 'object' && deferred.name
    ? ` (${deferred.name})`
    : '';
  panel._emitToast(`⏸️ A tool call was deferred${name}`, 'warning');
}

// ---------------------------------------------------------------
// Reconnect replay
// ---------------------------------------------------------------

/**
 * Rebuild a tab's live turn from an `active_streams[]` entry.
 *
 * Replay is block state, not a chunk log — what the engine keeps is each
 * block's latest content, so a user who refreshed mid-turn sees the turn as it
 * stands rather than an empty card waiting for the next token. The next live
 * chunk for a block is compared against the snapshot's `seq`, so replay does
 * not reopen the door to stale chunks.
 *
 * An entry flagged `background` is an older turn whose result is already
 * settled but whose background subagents are still running: it comes back
 * parked (`parkBackgroundTurn`), with its blocks and none of the streaming
 * state — the composer, spinner and run timer belong to the turn in flight.
 *
 * Returns what the turn's blocks now live in — the tab, or the parked record —
 * so the caller can rebuild the subagent tabs from it; null for a malformed
 * entry.
 */
export function resumeStreamBlocks(panel, tab, stream) {
  if (!tab || !stream || typeof stream !== 'object') return null;
  const requestId = stream.request_id;
  if (typeof requestId !== 'string' || !requestId) return null;
  if (stream.background) {
    const parked = { requestId, turnBlocks: makeTurnBlocks() };
    applyReplayBlocks(parked.turnBlocks, stream.blocks);
    tab.backgroundTurns.set(requestId, parked);
    return parked;
  }
  applyReplayBlocks(tab.turnBlocks, stream.blocks);
  // The counter as it stood, for the same reason the blocks come back: the
  // next push is a whole assistant message away, and a reconnect in the middle
  // of a long tool call would otherwise read as a turn that had spent nothing.
  const usage = stream.usage;
  tab.turnBlocks.usage =
    usage && typeof usage === 'object' && usage.turn_model_usage
      ? usage
      : null;
  tab.streaming = true;
  tab.currentRequestId = requestId;
  tab.streams.set(requestId, { sticky: true });
  // The engine reports when the turn began; without it the elapsed counter
  // would restart from the reconnect and under-report the run.
  const startedAt = Number(stream.started_at);
  tab.streamStartedAt = Number.isFinite(startedAt) && startedAt > 0
    ? startedAt * 1000
    : Date.now();
  return tab;
}

// The retry banner lived here until conversion phase 3. AIC⚡DC's own
// completion wrapper slept between attempts and pushed `streamRetry` before
// each sleep, so the panel drew a countdown bar to prove the UI hadn't
// frozen. The CLI retries inside the subprocess and never narrates it; what
// it does report is a `rateLimit` message, which `onRateLimit` above turns
// into a notice carrying the real reset time. A countdown we cannot source
// would be an invented number.

// ---------------------------------------------------------------
// Passive observer for user messages
// ---------------------------------------------------------------

/**
 * Handle a `user-message` window event.
 *
 * The server broadcasts user messages to every client. If we are the sender we
 * already added it optimistically in `send`, so the echo is ignored. If we are
 * a collaborator (no in-flight request) the message is added so it appears
 * before the streaming response arrives.
 *
 * The broadcast used to carry a `files` list — the sender's checkbox selection,
 * echoed so collaborators saw the same file hints. Both ends of that channel
 * are gone (``specs5/plan/decisions.md`` CC-21); a collaborator who wants to
 * know which files the turn is about reads the prompt, where they are now
 * named. Note that the `files` on an *assistant* message is a different thing
 * entirely — the files the agent modified — and is untouched.
 */
export function onUserMessage(panel, event) {
  const data = event.detail || {};
  // Our own echo is the request we are running. A turn parked with background
  // work keeps its request id without being ours to answer for, so a
  // collaborator's prompt arriving meanwhile is still theirs to show.
  if (data.request_id) {
    if (liveOwner(panel, data.request_id)) return;
  } else if (panel._currentRequestId) {
    return;
  }
  const content = data.content ?? '';
  if (!content) return;
  panel.messages = [
    ...panel.messages,
    {
      role: 'user',
      content,
      ...(data.request_id ? { request_id: data.request_id } : {}),
    },
  ];
  if (data.request_id) {
    adoptObservedTurn(panel, data.request_id);
  }
}

/**
 * Take a turn this panel did not send as its own — a collaborator's prompt
 * from another browser, or a peer's (CC-23).
 *
 * No tab here owns its request id, so `liveOwner` would drop every chunk and
 * the result with it: the observer saw the prompt and none of the answer, and
 * its composer kept offering Send instead of Stop, until a reload read the
 * turn back from the transcript. The server admits one turn at a time and
 * broadcasts `userMessage` before starting it, so an unowned id here is the
 * turn about to run. Adopted into `main` exactly as a reconnect adopts a
 * running turn, so the reply streams and settles like any other.
 */
function adoptObservedTurn(panel, requestId) {
  const tab = panel._tabs.get('main');
  if (!tab) return;
  if (tab.streaming && tab.currentRequestId === tab.wakeRequestId) {
    // Main was answering a wake-up. The CLI folds the peer's prompt into that
    // reply, and the server closes the wake turn right after this broadcast
    // with what it had drawn — so it is parked, not dropped, for that close
    // to find.
    tab.streams.delete(tab.currentRequestId);
    tab.streaming = false;
    tab.streamingContent = '';
    tab.streamStartedAt = null;
  }
  adoptTurn(panel, tab, requestId);
}

/**
 * Take a turn no browser sent into `tab`, as a reconnect adopts a running one.
 *
 * A turn already lingering there for its background work is parked first, so
 * its remaining events still have somewhere to go.
 */
function adoptTurn(panel, tab, requestId) {
  parkBackgroundTurn(tab);
  resetTurnBlocks(tab.turnBlocks);
  resumeStreamBlocks(panel, tab, {
    request_id: requestId,
    blocks: [],
    started_at: Date.now() / 1000,
  });
  startStreamTimerTick(panel);
  panel.requestUpdate();
}

/**
 * What the wake-up note says when the server cannot name what woke main.
 *
 * A `Monitor` event reaches the stream with nothing saying which monitor
 * fired; a reload reads the name back from the transcript.
 */
const WAKE_FALLBACK = 'Main was woken by a background event';

/**
 * Handle a `wake-turn-started` window event: main answering a wake-up with
 * nobody's turn waiting on it.
 *
 * A `Monitor` event or a backgrounded command finishing wakes main after the
 * turn that armed it has settled. The server gives that reply a request id of
 * its own (`session.py` § `_open_wake_turn`), and without adopting it here
 * `liveOwner` dropped every event of it — tool calls, edits, the answer —
 * until a reload drew them from the transcript (specs5/known-issues.md).
 *
 * Drawn the way the reload draws it: a `🤖` note saying what woke main, then
 * main's reply as a turn of its own. A panel running a turn of its own keeps
 * it, and gets the note alone — the server folds the reply into that turn.
 */
export function onWakeTurnStarted(panel, event) {
  const { requestId, data } = event.detail || {};
  if (typeof requestId !== 'string' || !requestId) return;
  if (liveOwner(panel, requestId)) return;
  const tab = panel._tabs.get('main');
  if (!tab) return;
  const summary = typeof data?.summary === 'string' && data.summary.trim()
    ? data.summary.trim()
    : WAKE_FALLBACK;
  // On `main` rather than through `panel.messages`, which is whichever tab is
  // in front — a subagent's, if that is what the user is reading.
  tab.messages = [
    ...tab.messages,
    { role: 'user', content: `🤖 ${summary}`, system_event: true },
  ];
  if (tab.streaming) {
    panel.requestUpdate();
    return;
  }
  tab.wakeRequestId = requestId;
  adoptTurn(panel, tab, requestId);
}

// ---------------------------------------------------------------
// Stream-start error handling
// ---------------------------------------------------------------

/**
 * Handle a synchronous error response from ``chat_streaming``.
 *
 * The service resolves with an error dict rather than rejecting, for the gates
 * it can check before launching: no engine, a turn already in flight, a
 * non-localhost caller, an empty message. Appends the reason as an assistant
 * message so the failure sits inline with the user message that caused it,
 * clears streaming state, and leaves the tab open to retry.
 *
 * Owning-tab outcome write: ``send()`` flips ``panel._streaming`` (the
 * active-tab reactive surface) but doesn't touch the per-tab ``tab.streaming``
 * / ``tab.lastEditOutcome`` state the LED row reads. Without writing those
 * here, a stream-start error leaves the LED at its prior outcome — green if a
 * previous turn succeeded — even though this turn never started.
 */
export function handleStreamStartError(panel, requestId, errorMsg) {
  panel._streaming = false;
  panel._streamingContent = '';
  panel._currentRequestId = null;
  panel._streams.delete(requestId);
  panel._streamStartedAt = null;

  const ownerTab = panel._tabs.get(panel._activeTabId);
  if (ownerTab) {
    ownerTab.streaming = false;
    ownerTab.streamingContent = '';
    ownerTab.currentRequestId = null;
    ownerTab.streams.delete(requestId);
    ownerTab.streamStartedAt = null;
    resetTurnBlocks(ownerTab.turnBlocks);
    ownerTab.lastEditOutcome = {
      status: 'error',
      appliedCount: 0,
      failureReason: errorMsg || 'the turn failed to start',
    };
  }
  maybeStopStreamTimerTick(panel);

  // "A turn is already in flight" fires when the user sends before the
  // post-reconnect resume has finished adopting the running turn. Narrow
  // window, but real on a slow connection — and the useful thing to say is
  // what to do about it, not just that it happened.
  let displayMsg = errorMsg;
  if (typeof errorMsg === 'string' && /already in flight|already running/i.test(errorMsg)) {
    displayMsg = (
      `${errorMsg}\n\n`
      + 'A previous turn is still running on the server. Wait for it to '
      + 'finish — the panel picks it up when the next chunk arrives — or '
      + 'interrupt it with Stop.'
    );
    panel._emitToast(
      'A turn is still running — wait for it or press Stop',
      'warning',
    );
  }
  panel.messages = [
    ...panel.messages,
    { role: 'assistant', content: `**Error:** ${displayMsg}` },
  ];
  panel.requestUpdate();
}

/**
 * Report a slash command the engine has no meaning for.
 *
 * `chat_streaming` refuses these rather than sending them as prose — a
 * `/compact` typed at the box must not reach the model as the word "/compact"
 * (specs5/5-webapp/chat.md § Invariants). The equivalent, when the service
 * names one, is the actionable half of the message.
 */
export function handleUnsupportedSlash(panel, result) {
  const command = typeof result?.command === 'string' ? result.command : '';
  const message = typeof result?.message === 'string' && result.message
    ? result.message
    : `${command || 'That command'} isn't supported here.`;
  const equivalent = typeof result?.equivalent === 'string' && result.equivalent
    ? `\n\nUse ${result.equivalent} instead.`
    : '';
  // `system_event: true`, not `role: 'system'`. This row said the engine had
  // no meaning for a command and rendered it under an "Assistant" heading,
  // because `renderMessage` reads the flag and treats every non-`user` role
  // as the assistant. The same slip the engine-error rows above were written
  // to avoid, one function away.
  panel.messages = [
    ...panel.messages,
    { role: 'user', content: `${message}${equivalent}`, system_event: true },
  ];
  panel._emitToast(message, 'warning');
}
