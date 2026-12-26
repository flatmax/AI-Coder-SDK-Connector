# RPC Method Inventory

Authoritative catalog of every RPC method in the system. Other specs reference methods by name rather
than re-listing them.

## Structure

- Methods are grouped by registered service (Repo, ClaudeCodeService, Settings, Collab, DocConvert, AcApp)
- Each entry records: name, direction (browser→server or server→browser), purpose, arguments, return shape, localhost-only flag
- Restricted methods (localhost-only in collaboration mode) are flagged explicitly
- Argument and return shapes live in [`specs-reference/1-foundation/rpc-inventory.md`](../../specs-reference/1-foundation/rpc-inventory.md); engine-specific shapes live in the [`specs-reference/3-engine/`](../../specs-reference/3-engine/) twins

## Service: Repo (browser → server)

- File I/O — get content (optionally at a version), write, create, exists, is-binary, base64 encode, read an image outside the repository (localhost only), delete
- Git staging — stage, unstage, discard changes
- File manipulation — rename file, rename directory
- Tree and listing — full file tree with git status, flat sorted file list
- Diffs — staged, unstaged, to-branch (two-dot), for a single review file
- Branches — current, list, list-all (local + remote), resolve ref, checkout (switch local, or create tracking branch from remote ref via DWIM; refuses dirty tree), commit graph (paginated), commit log range, parent of commit, merge-base
- Commits — commit, reset-hard, search commits, stage-all
- Review support — setup soft reset, exit review mode, changed files in review
- Clean check — working tree cleanliness
- Search — grep with regex / whole-word / ignore-case / context-lines flags
- TeX preview — make4ht availability check, compile to HTML

Unchanged by the conversion. The agent does not call these — it has its own file and git tools,
executed by the CLI (see [`../3-engine/tool-surface.md`](../3-engine/tool-surface.md)). Repo serves the
browser.

## Service: ClaudeCodeService (browser → server)

Replaces `LLMService`. The service class name is the RPC namespace, so the rename is visible on the
wire; nothing forwards the old namespace.

- State — engine state snapshot (mirrored messages, denied-read files, session id, repo name, init and engine-ready flags, streaming flag, active streams with per-block replay, permission mode, model, pending permissions, doc-index flags, review state, engine health)
- Engine health — connected flag, CLI path and version, SDK version and its CLI pin, credential source, MCP server health, mirror-gap count, last error
- Denied-read files — get, set. Written as `Read(path)` deny rules the CLI enforces. The only per-path list the picker owns — there is no file-selection pair beside it ([CC-21](../plan/decisions.md#cc-21))
- Turns — start streaming chat (request id, message, images, viewer framing), cancel streaming
- Live controls — set permission mode, set model, rewind files to a checkpoint, stop a subagent task, resolve a permission request
- Sessions — new session, resume session (optionally forking), restart session (localhost-only: re-reads `engine.json`, replaces the CLI subprocess, resumes the same conversation — see [`../3-engine/session.md` § Session Continuity](../3-engine/session.md#session-continuity))
- History — list sessions, load a session's messages, search history, delete a session (localhost-only), fetch one image's bytes by pointer. All read the one mirrored transcript through the SDK's parsers, never raw entries. There are no separate engine-session listing or deletion RPCs: with one store each would be a second answer to a question the history surface already answers
- Subagents — list subagent transcripts, get a subagent transcript
- Introspection — context usage, MCP server status, reconnect an MCP server, toggle an MCP server, server info (advertised commands, tools, output styles), the SDK surface report
- Slash commands — list the commands the `/` palette offers: the CLI's advertised list filtered and annotated with what selecting each one does and whether it stays available mid-turn. See [`../3-engine/session.md` § Slash Commands](../3-engine/session.md#slash-commands)
- Commit workflow — generate commit message, commit-all (background)
- Reset — reset-to-HEAD (records a system event)
- Review — check ready, start, end, get state, get file diff
- LSP — hover, definition, references, completions (coordinates are 1-indexed). Served from the surviving symbol index
- Viewer state — record the file the caller has open, so the turn framing and the `ui_state` tool can say
  where the user is looking. Localhost-only, because it is an input to the prompt. A falsy path clears
  it — closing the pane means the agent stops being pointed at a file nobody is on. Pushed by the shell
  as the viewers report their active file ([`../5-webapp/shell.md`](../5-webapp/shell.md)), and it is the
  **only** writer: `chat_streaming`'s `viewer` argument is always null and the service falls back to the
  last push, so one field has one source. The `start_line` / `end_line` parameters are accepted and
  rendered but never sent — see [`../next.md`](../next.md) § C7 for why the selection range is not wired
- Navigation — broadcast file navigation to all clients. **Never called** (verified 2026-08-28): the
  browser navigates through its own `navigate-file` window event and does not tell the server, so
  "all clients" is one client. Dominated by the collaboration pause — see [`../next.md`](../next.md) § E
- TeX — availability, compile

Deleted with the native engine: context breakdown by tier, manual cache rebuild, file map block,
mode get/switch/cross-reference, the seven URL methods, `load_session_into_context`,
`get_history_status`, and the four agent-turn methods (`get_turn_archive`, `get_agent_history`,
`close_agent_context`, `set_agent_selected_files`).

Deleted later, by [CC-21](../plan/decisions.md#cc-21): `get_selected_files` and `set_selected_files`.
`chat_streaming` lost its `files` parameter with them.

Deleted by [CC-22](../plan/decisions.md#cc-22--snippets-are-deleted-the--palette-replaces-them-user):
`get_snippets` on both services, and `get_review_snippets` on Settings. The `/` palette's
`list_commands` is the only composer-facing inventory now.

## Service: Settings (browser → server)

- Config read — get content for a whitelisted config type
- Config write — save content. Answers a per-field disposition — what changed, what that means for the running session, and which changed field has a live control elsewhere — so the browser can qualify its own success message. See [`../5-webapp/settings.md` § Save Behavior](../5-webapp/settings.md)
- Explicit reload — app config only. There is no engine-config reload: session options are assembled when the CLI subprocess starts, so applying one is `ClaudeCodeService.restart_session`
- Info — the config directory. Not the model: `engine.json`'s value is a request, and what is answering is `ClaudeCodeService.get_model`

The whitelist shrank with the prompt files it used to gate; see
[`configuration.md`](configuration.md).

## Service: Collab (browser → server, registered only with collaboration flag)

- Admission — admit pending client, deny pending client
- Registry — list connected clients
- Self-query — get own role (host/participant, localhost flag, client id)
- Share info — LAN IPs and WebSocket port for share URL construction

## Service: DocConvert (browser → server)

- Availability — dependency status (markitdown, LibreOffice, PyMuPDF, combined PDF pipeline)
- Scan — list convertible files with status badges (new, stale, current, conflict)
- Convert — start batch conversion (returns `{status: "started"}`, streams progress)

## Service: AcApp (server → browser)

Every turn-scoped event carries the originating request id. The authoritative payload shapes are in
[`specs-reference/3-engine/session.md` § Service: AcApp](../../specs-reference/3-engine/session.md#service-acapp--server--browser).

- Session lifecycle — session started (model, tool inventory, MCP health, resolved permission mode)
- Streaming — text chunk, thinking chunk, tool use, tool result. Each carries a block identity; content is cumulative within a block
- Turn completion — stream complete (usage, cost, duration, terminal reason), post-response complete (re-indexed files, fresh context usage)
- Engine state — compaction event, rate limit, hook event (debug view only), engine health
- Permissions — permission request, permission resolved, permission mode changed
- Subagents — subagent event (started, progress, updated, notification)
- Broadcast — files changed, user message (with request id and framing's file list), user message images (the pasted images' pointers, once the CLI has written the entry they name — see [`../4-features/images.md`](../4-features/images.md) § Engine Service Integration), commit result, session changed
- Startup — progress
- Navigation — navigate file
- Collaboration — admission request, admission result, client joined, client left, role changed
- Doc convert — progress updates

Deleted: `modeChanged`. The old `streamChunk` contract — full accumulated content per chunk — is
replaced by the block-identity contract; the event name survives, its semantics do not. See
[`../3-engine/session.md` § Chunk semantics change](../3-engine/session.md#chunk-semantics-change).

## Restriction Policy

- Every mutating method on ClaudeCodeService, Repo, Settings, DocConvert checks the caller's localhost status
- Non-localhost participants in collaboration mode receive `{error: "restricted", reason: ...}` for restricted calls
- Single-user mode (no collaboration flag) treats all callers as localhost
- **`resolve_permission` is restricted even though it is not obviously mutating.** It authorises arbitrary `Bash`, which makes it the most powerful method in the inventory. See [`../3-engine/permissions.md` § Collaboration and authority](../3-engine/permissions.md#collaboration-and-authority)
- Read-only introspection is unrestricted: a remote participant may watch a turn, read engine health, and inspect context usage. Watching is the point of collaboration. The exception is `Repo.get_outside_image`, which reads the host's disk beyond the repository and is localhost-only

## Method Naming Convention

- Service class name becomes the RPC namespace
- Method name follows after a dot (e.g., `Repo.get_file_content`, `ClaudeCodeService.chat_streaming`)
- Registered-in-browser methods follow the same pattern (e.g., `AcApp.streamChunk`)
- The namespace is derived from the Python class name, so renaming a service class is a wire-visible change and must be done deliberately

## Who Calls These

The catalog above says what exists. It does not say what is *reached*, and those are different
questions, because `add_service` publishes every public method on the five registered instances — the
RPC surface is not a list anybody wrote, it is whatever those classes happen to expose. Two things go
wrong because of that, and neither one breaks a build: a method written for a single Python caller
silently becomes an RPC, and an RPC that loses its last caller silently stays.

`tests/test_rpc_surface.py` partitions the surface three ways and asserts the partition, so a new
public method fails a test until somebody decides which bucket it is in:

| Bucket | How it is established | What an entry means |
|---|---|---|
| Called from the browser | **derived** — `webapp/src` is scanned for the quoted fully-qualified name | nothing is recorded; the scan is the evidence |
| `INTERNAL_ONLY` | **listed**, with the file that calls it from Python, and that call is checked | not a defect. The method works — it is an RPC nobody designed, whose docstring will not say what happens when a browser calls it |
| `DORMANT` | **listed**, with the reason nothing calls it | a decision in [`../next.md`](../next.md) § E, a queued item, or an admission that it is unused |

A fourth list runs the audit backwards. `UNEXPOSED` holds calls *from* `webapp/src` into a namespace no
service registers; it has one standing entry ([CC-12](../plan/decisions.md)'s inert preset selector) and
a second would be a new defect, because such a call fails as a transport error rather than as a missing
method and so reads as a dropped connection.

The scan's rule is narrow on purpose — a fully-qualified name inside quotes, on a line that is not a
comment. Both calling conventions spell it that way (`call['Repo.get_file_tree']` and
`this.rpcExtract('Repo.get_file_tree')`), and the one indirection, `rpc-mixin.js`'s `call[method]`,
takes the name from its caller, so there is nothing dynamic to miss. A test asserts the narrow scan and
a comment-inclusive one agree, because if they ever diverge the tables are wrong in the direction that
hides a dormant RPC.

**The audit is [`../next.md`](../next.md) § C5 and the test is its by-product**, which is why the tables
carry prose: the entry *is* the finding. **As the audit found it**, of 100 exposed methods 66 had a
browser caller, 22 were internal-only and 12 dormant. Most of the twelve confirmed something already
decided; three were findings, and two of those became queue items — § C7 (viewer framing has no writer on
either path) and § C8 (nothing ever calls `shutdown`). Both have since been built, which is what moved
the numbers below.

**The `DORMANT` list is ten from 2026-08-28** (and `INTERNAL_ONLY` 23, browser callers 67 — the total
does not move), and how it lost each of the two is the point of having it. § C7 wired
`set_viewer_state`; the commit that added the caller failed
`test_a_listed_method_is_not_called_from_the_browser`, which named the new call's file and line, so the
stale entry went in the same commit instead of surviving as an assertion that the gap it had just closed
was still open.

**What that told us and what it could not.** § C7's finding was *no writer*, and wiring one settled it as
far as this document can see: a method with a browser caller is not dormant. It was still doing nothing on
two engines of three, because the adapter that received the push never read what it stored — found
2026-09-14, [`../plan-ag/decisions.md` AG-33](../plan-ag/decisions.md#ag-33). An inventory of *calls*
cannot catch that, and neither can the test it generates. The residue is worth naming here rather than
only there: a live caller proves the wire, not the feature at the far end of it.

§ C8 wired `shutdown` from `main.py` and **nothing failed**, which is the other half of what the list is
worth knowing. The browser direction is asserted both ways; the Python direction is only asserted for
`INTERNAL_ONLY`, where an entry names a file and the call in it is checked. So a dormant method that
gains a *Python* caller keeps its entry until somebody moves it, and this one moved by hand after being
checked rather than assumed. The asymmetry is now written above `DORMANT`, together with why the obvious
repo-wide `.method(` scan is not the fix: it over-matches on names the tree shares, and `shutdown` is
its own counter-example — `self._executor.shutdown(wait=False)` in `doc_index/background.py` is a
different method spelled the same way.

The third needs no item and is recorded here instead. **`get_review_file_diff` is unused on both
services it exists on**, because review mode's own git arrangement already answers the question it asks:
the soft reset puts `HEAD` at the merge-base, so every review change is a staged modification and the
diff viewer's ordinary `Repo.get_file_content(path, 'HEAD')`-versus-working-tree pair *is* the review
diff ([`../4-features/code-review.md`](../4-features/code-review.md) § *Git State Machine — Entry
Sequence*, step 6). A unified diff
string has no consumer either way — the viewer hands two contents to Monaco. The entries above keep it
listed rather than promising a path nothing takes; deleting the pair is a separate decision from
recording that it is dead.

## Invariants

- Every method listed here is implemented exactly once on exactly one service
- No mutating method, and no permission resolution, is callable by a non-localhost participant
- Every server→browser event that belongs to a turn carries that turn's request id
- Adding a new RPC method requires updating this inventory
- **Every exposed method is accounted for as browser-called, internal-only, or dormant**, and a dormant
  one carries the reason nothing calls it. The surface is published by introspection, so "nobody
  decided to expose this" is never a defence
- **No call from `webapp/src` names a namespace no service registers.** The exception list is one entry
  long and each entry is checked to still exist
