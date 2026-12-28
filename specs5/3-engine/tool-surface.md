# Tool Surface and Hooks

Everything the agent *does* arrives as a tool call. This spec covers how tool activity is displayed,
how AIC⚡DC reacts to it (file broadcasts, re-indexing, viewer refresh), and the hook contract that
makes those reactions possible.

The companion surfaces are [permissions.md](permissions.md) (which tool calls are *asked about*) and
[mcp-bridge.md](mcp-bridge.md) (the tools AIC⚡DC itself provides).

## Display Comes From the Stream

Tool activity is rendered from two always-firing sources:

- **`ToolUseBlock` / `ToolResultBlock`** in the message stream — the authoritative record, correlated
  by `tool_use_id`.
- **The `PreToolUse` hook** — earlier than the stream in practice, so the card can appear the instant
  the agent commits to a call rather than after the block is emitted.

Never from `can_use_tool`, which only fires on the ask path. See
[permissions.md § can_use_tool Is Not a Display Channel](permissions.md#can_use_tool-is-not-a-display-channel).

### Tool cards

One card per call, in transcript order, collapsed by default:

- **Header** — tool name, a one-line summary of the input (the path for file tools, the command for
  `Bash`, the pattern for search tools), a state LED (pending, running, succeeded, failed, denied),
  and the time the call was invoked.
- **Expanded** — full input, full result, and duration. Long results are truncated with a "show all"
  affordance; the full text is always retrievable, because a truncated `Bash` output that hid the
  actual error is worse than a long card.
- **Failures are expanded by default.** A failed call is the one the user needs to see.

#### Has it stalled?

The header's time is what answers that, and it is on the header rather than in the expanded body
because the question is asked of a *column* of cards — which one has stopped moving — not of any
single one. Rightmost on the row, so thirty calls in a turn put their times in a column too.

A finished call already has its `duration_ms` in the footer, so the header answers **when**, not how
long. A call that has *not* finished has no duration at all and never will if it hangs, which is the
gap: without this, a `Bash` that wedged and a `Bash` that answered in 30ms render identically.

So while a call is still running — `pending`, or `awaiting` a permission decision — the header adds a
live elapsed beside the invocation time. Three constraints on that number, each of which is a way it
could otherwise lie:

- **It renders only while something is keeping it true.** The panel's run-timer interval is what
  re-computes it; when that interval is not running, the elapsed is withheld and the invocation time
  stands alone. A frozen counter still presenting itself as live is worse than no counter, and the
  reader can always subtract from their own clock. The interval kicks one final render as it stops, so
  the withdrawal is not deferred to whenever the panel next happens to redraw.
- **It is clamped at zero.** It subtracts the engine's clock reading from the browser's, so a skew
  between two machines — or a correction on either — must not report a call running for minus four
  seconds.
- **A denied call gets none.** That call never ran; time since it was proposed measures how long the
  user took to say no, which is a fact about the reader wearing a tool card's clothes.

The invocation time itself shows time-of-day alone for a call made today — the scanning case — and
gains its date once it is older, because a bare `14:32:07` on a card replayed from last week's session
invites exactly the arithmetic that would be wrong.

File-touching cards carry a click affordance that opens the touched file in the viewer at the changed
region — the transcript becomes a navigation surface, not just a log.

### `TodoWrite`

The agent's todo list is not rendered as a tool card. It is hoisted into a persistent checklist
pinned near the top of the turn, updated in place as the agent revises it. A todo list rendered as
twelve sequential cards is unreadable; rendered as one live list it is the best available answer to
"what is it doing and how far through is it?"

### Thinking

`ThinkingBlock` content renders in a collapsed region, honouring the configured display mode
(`summarized` or `omitted`). It is visually distinct from assistant text so a user skimming the
transcript is never unsure whether they are reading a conclusion or a deliberation.

## Hooks

AIC⚡DC registers hooks for **observation**, with one exception. They broadcast, re-index, and record.
They never return `allow` or `deny` — a `PreToolUse` hook returning `allow` skips `can_use_tool`
entirely, which would silently disable the permission dialog. The exception returns `ask`, which can
only add a dialog: it covers the shell commands `acceptEdits` would run unasked
([decisions § CC-25](../plan/decisions.md#cc-25)).

| Hook | AIC⚡DC uses it to |
|---|---|
| `PreToolUse` | Create the tool card immediately; start a timer for the duration display. On `Bash`, ask about the file commands and redirects `acceptEdits` would run. |
| `PostToolUse` | Detect file changes → broadcast, re-index, refresh the viewer. The main reaction point. |
| `PostToolUseFailure` | Mark the card failed and surface the error; expand it by default. |
| `UserPromptSubmit` | Record the turn boundary — the request-ID mapping in the derived index, and the turn's own events in `events.jsonl`. **Not** used to inject context — see [decisions § CC-6](../plan/decisions.md#cc-6--the-indexes-reach-claude-code-as-mcp-tools-not-as-prompt-text). |
| `PreCompact` | Broadcast that compaction *may* be about to happen, so the UI can show it rather than presenting an unexplained pause. A maybe rather than a start — the CLI runs it for speculative background compaction too; the engine's `status` frame is what confirms one. See [history.md § Compaction](history.md#compaction). |
| `Stop` | Turn boundary housekeeping; triggers `postResponseComplete`. |
| `SubagentStart` / `SubagentStop` | Create and retire subagent tabs. |
| `Notification` | Surface engine notifications as toasts. |
| `PermissionRequest` | Debug view and the prompts-per-turn metric. |

**Two of those are registered, and the rest are covered better elsewhere.** The table is what each event
would be *for*; the implementation subscribes to `PostToolUse` and `PreCompact` only, because most of the
rows describe facts the message stream already carries — a tool card comes from the assistant message's
own tool-use block, a failure from the `ToolResultBlock`, the turn's end from `ResultMessage`, subagents
from the four `Task*` messages, and the prompt from the fact that we sent it. `PreToolUse` and
`PermissionRequest` are refused on top of that, because a decision returned from either shadows
`can_use_tool` and silently ungates the session. `PreCompact` is the one row that beats the stream:
`compact_boundary` arrives when compaction has *finished*, and even the `status` frame that reports it
running arrives after the hook. The per-event reasons are the
`HOOK_EVENTS` table in `sdk_surface.py`, which the suite checks against what `hooks.py` actually
registers, in both directions — see [`../plan/sdk-surface.md`](../plan/sdk-surface.md).

`include_hook_events` is enabled so hook activity arrives as `HookEventMessage` and is inspectable in
the Context tab's debug view. A hook system that cannot be observed is a hook system that gets
debugged by print statement. Note that a `HookEventMessage` arrives **twice** per hook run — once as
`hook_started`, once as `hook_response` — so a browser branch keyed on the event name fires twice, which
is why the compaction toast is driven by the hook's own broadcast and not by the hook-event stream.

## Reacting to File Changes

The agent's writes are the event the rest of the app cares about most. On `PostToolUse` for a
file-mutating tool:

1. **Resolve the paths touched.** From the tool input, normalised repo-relative.
2. **Broadcast `filesModified`** with those paths. The file tree refreshes git status; the diff
   viewer reloads the file if it is open; the status LED updates.
3. **Re-index incrementally.** Only the touched paths, dispatched to the symbol index or document
   index by extension. Debounced, because an agent mid-refactor writes many files in quick
   succession.
4. **Re-run doc enrichment** for touched document files, in the background — the same deferred
   enrichment behaviour as before, now triggered by tool calls rather than by edit blocks.

### Snapshot discipline moves to tool-call boundaries

The native engine re-indexed at request boundaries and treated the indexes as read-only snapshots
within a request. That contract cannot survive: a single agentic turn may rewrite twenty files, and
there is no request boundary between the rewrite and the agent's next question.

The replacement contract: indexes are consistent snapshots **within a tool call**, and are refreshed
between calls. Concretely — a `symbol_map` call made after an `Edit` call returns a map that includes
the edit. Without this, our own MCP tool misleads the agent about code the agent itself just wrote,
which is worse than having no tool.

The debounce must therefore be bounded by the next `aic-dc` tool invocation: a pending re-index is
flushed synchronously before any index-reading tool answers.

## Checkpointing and Undo

With file checkpointing enabled (and the replay-user-messages flag, which is also required), each
user message becomes a restore point. The UI exposes an undo affordance on user messages:
`rewind_files(user_message_id)` restores every file to its state before that message.

This is a genuinely new capability — the anchored-edit pipeline had no undo, only git. It is
presented as "revert files to before this message", scoped to files, and explicitly does not rewind
the conversation, because a UI implying it rewound both when it rewound one would be actively
misleading.

## Bash and the Terminal Question

`Bash` output appears in tool cards, not in a terminal emulator. Long-running commands stream their
output into the card; `BashOutput` and `KillShell` calls attach to the same card.

AIC⚡DC does not ship a terminal. A user who wants a terminal has one — the point of the frontend is
the surfaces a terminal cannot provide. What it does provide is the thing a terminal makes hard:
clicking a path in command output to open it in the diff viewer.

## MCP Servers

Third-party MCP servers configured in the project are available to the agent and appear in the
Context tab's tool inventory. Their calls are gated by default (see
[permissions.md](permissions.md)) and rendered as tool cards with the server name shown, so a call
into an external system is never visually indistinguishable from a local file read.

Server health comes from `get_mcp_status()`; `reconnect_mcp_server()` and `toggle_mcp_server()` are
per-server controls on the Context tab's server rows, localhost-only. Reconnect is offered only to a
server reporting `failed` or `needs-auth`, and enabling a server asks for confirmation while disabling one
does not — the asymmetry is the docstring's own: enabling hands the agent tools it did not have.

Neither control is offered on an in-process SDK server — the row the CLI marks `scope: "dynamic"`, which
on this app means our own `aic-dc` bridge. The CLI accepts a disable there and then refuses both ways
back, so the row explains itself instead
([`../5-webapp/viewers-hud.md`](../5-webapp/viewers-hud.md) § MCP server actions).

## Invariants

- Tool cards are created from the message stream and `PreToolUse`, never from `can_use_tool`; the
  rendered card count for a given turn is independent of permission mode.
- No AIC⚡DC hook returns a `permissionDecision` other than `ask`.
- Every tool card reaches a terminal state (succeeded, failed, denied) or is explicitly marked
  abandoned when a turn is interrupted; no card stays pending forever.
- `tool_use_id` is the only correlation key between a call and its result.
- Every file-mutating tool call results in a `filesModified` broadcast naming the paths it touched.
- A pending incremental re-index is flushed before any `aic-dc` index-reading tool returns; an
  index-reading tool never reports state older than the most recent completed file-mutating tool
  call.
- Failed tool cards are expanded by default; successful ones are collapsed.
- Truncated tool results are always retrievable in full.
- A card's invocation time is read from a clock, never substituted: a card whose source carries no
  time renders no time, rather than borrowing the moment it was rendered.
- An elapsed counter is displayed only while something is re-computing it. No card ever shows a
  duration-like number that has stopped advancing while the call it describes has not.
- The undo affordance rewinds files only, and says so.
