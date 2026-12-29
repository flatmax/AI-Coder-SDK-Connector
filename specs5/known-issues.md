# Known issues

The raw inbox — defects as they are noticed, unsorted. Triaged entries are carried into
[`next.md`](next.md) § C and leave here when they are fixed.

*Was empty as of 2026-08-29.* The prior entry — `specs-reference/5-webapp/viewers-hud.md` § *Cost
rendering* describing the pre-phase-6 HUD — was fixed the same day, and fixing it found two adjacent
sections stale from the same cause and one specified surface with nothing building it. See
[`next.md`](next.md) § B6.

*Empty again as of 2026-09-10.* The entry it held for one day — the token-refresh ladder reporting a
failure for a token that was fine — was fixed the same day it was reported, without passing through
§ C. It never needed triage: the report already carried the measurement, and the measurement was the
whole diagnosis. The reasoning, the two failures it separated and the third defect found underneath
it are in [`impl-history/work-log.md`](impl-history/work-log.md) § *Landed since*.

---

**The Settings tab's config editor laid out two pixels tall.** Reported 2026-09-11 from a live session:
*"in settings when I click on engine config and app config buttons, there is no way to edit the json
files."* ✅ *Fixed the same day — one CSS declaration in
[`settings-tab.js`](../webapp/src/settings-tab.js); the reasoning is in the comment above `.editor-area`
rather than repeated here.* Left in the inbox until the next reader confirms it in their own browser,
since the fix was verified by measurement rather than by looking at it.

`.editor-area` was `flex: 1; min-height: 0` inside a `:host` that is a column flex container with
`height: 100%` and `overflow-y: auto`. Everything above it — the retired note, the agy gate, permission
rules, model, consultant, the preference cards, the card grid — already overflowed the host without it:
**989px of content in a 473px box.** `flex: 1` is `flex-basis: 0%`, so the editor asked for no height and
there was no free space to give it; `min-height: 0` removed the minimum that would otherwise have let its
own 200px textarea hold it open, and `overflow: hidden` clipped what was left. It rendered at 2px — both
borders and nothing between them. `flex: 0 0 auto` measures 237px in the same place.

**Nothing was broken about the behaviour**, which is why this survived: `_openCard` fetched the content,
`_editorContent` held it, the card took its `active` ring, Ctrl+S would have saved. The editor was
present, populated and two pixels tall. **Every settings-tab unit test passed throughout**, and could not
have done otherwise — jsdom computes no layout, so "the rule is in the shadow root" is the most any of
them can assert. That is [`next.md`](next.md) § D's argument for the layout harness arriving from a
direction D2 did not list, and the harness
([`layout-harness.js`](../webapp/src/layout-harness.js)) had no settings scene. **It has one now** —
built the same day rather than held for a recurrence, because the tab is a column of panels that grows by
one every time the Settings spec does, and the next thing given `flex: 1` down there would have collapsed
the same way. `settings-editor` mounts the tab in a host short enough that the column overflows it, opens
a card by clicking it, and [`layout_probe.py`](../scripts/layout_probe.py) checks [8]–[10] assert the
overflow is present *before* asserting the editor clears its toolbar plus the textarea's declared 200px
floor. **The checks were shown to fail**: with `flex: 1; min-height: 0` put back, four of the eight report
the defect exactly as it shipped — editor 2px, 0px of a 200px textarea visible, and the roomy control
595px against the cramped 2px. The reasoning is in
[`5-webapp/settings.md`](5-webapp/settings.md) § *Step 3 Is Measured Now*.

---

**An empty consultation tab, for a consultation that succeeded.** Reported 2026-09-11 from a live
session, during a three-round architecture consultation: *"did the third opinion go through? when I
look at it, it is empty."* It had gone through. The answer was complete, was returned to the calling
turn, and is the source of
[`7-future/rearchitecture-review.md`](7-future/rearchitecture-review.md) and
[AG-20](plan-ag/decisions.md#ag-20). The tab rendered nothing.

**The two are not contradictory states, and that is the defect.** A consultation's text reaches the
browser and reaches the calling turn by *different paths over the same stream*:

- the **tab** is fed by `text_delta` frames, accumulated per index in `AgyTranslator`
  ([`steps.py`](../src/aic_dc/agy/steps.py) `_absorb_*`, around the `text_delta` branch) and pushed
  per step by `ConsultantBridge._observer`'s `observe`;
- the **tool result** is fed by `AgyTranslator.response_text()`, which prefers the prose assembled in
  the `result` frame and only falls back to the accumulated deltas.

So a turn whose deltas never arrive, or whose observer is closed when they do, yields a complete
answer and an empty tab, with nothing anywhere marking the difference. `bridge.py`'s docstring for
`_observer` already names this asymmetry as the reason the observer is an object rather than a
closure — *"the turn's prose arrives in a `result` frame the pump has already absorbed"* — but it
draws the conclusion for the consultant's benefit and not for the tab's.

**And it cannot be diagnosed from the record**, because both emit guards leave none:

```python
request_id = self._turn()
if self._emit is None or request_id is None:
    return          # bridge.py, in _push's caller and in _announce
```

Two candidate causes survive the evidence — no `text_delta` frames for that turn, or
`session.active_request_id` unset when the steps arrived — and no log line, counter or event
distinguishes them. Recorded that way deliberately: *which* of the two it was is unknown, and the
unknowability is the finding.

Three facts that were checked before any of the above was written, so a future reader does not repeat
them. The transcript at `~/.gemini/antigravity-cli/brain/<id>/.system_generated/logs/transcript_full.jsonl`
records `status: DONE` with content byte-identical to what the calling turn received. The consultation
was the third of three that day and the only empty one, so it is not a permanent breakage. And rounds
1 and 3 both contain a refused `tool_calls` step ahead of the prose while round 2 does not — the
`StaticPolicy` denial working as designed, and *not* the discriminator, since round 1 rendered.

This is the fourth entry in the pattern
[`7-future/rearchitecture-review.md`](7-future/rearchitecture-review.md) § *The recurrence worth more
than the ranking* collects: a component that was broken while nothing reported it. It is also the
realized defect that promotes consultant plumbing to rank 2 in that review — a consultation
re-implements streaming, tab lifecycle and cancellation beside the master engine's equivalents, so it
has a second rendering path that the master's tests do not cover, and it diverged.

**Fixed 2026-09-11**, in a way that does not depend on knowing which of the two causes it was, because
both were reachable and either could recur:

- **Translation is no longer conditional on there being somewhere to draw.** `observe` now calls
  `translator.translate(step)` first, unconditionally, and only then decides whether to emit. This was
  the more serious half: `AgyConsultant._run` hands frames to `observer(frame)` **instead of**
  `translator.translate(frame)` whenever a browser is attached
  ([`consultant.py`](../src/aic_dc/agy/consultant.py), the `if observer is not None` branch), so the
  observer held the only pass over the stream — and a closed emit gate was silently shortening the
  answer the model received, not just the tab.
- **A turn that streamed no text seeds its tab from its own answer.** `_seed_tab` emits one
  `streamChunk` in the shape the browser already renders, read from the same `response_text()` the
  tool result comes from, so the two cannot disagree about what was said. It is a fallback, not a
  footer: a turn whose deltas did arrive is left alone.
- **The silent guard now speaks, once per consultation.** A closed gate logs `emit=` and
  `request_id=` at warning level, which is the line that would have told us which candidate cause it
  was. Once, not per step, via a `muted` flag on the progress dict.

Three tests in `tests/test_antigravity_bridge.py` § *TestTheTabAndTheAnswerAgree*. The first two were
confirmed to fail against the bridge as it shipped — the reply is shortened, and the tab is empty; the
third passes there and exists to stop the seed being appended to a tab that already has text.

What is *not* fixed is the structural cause: the observer still carries both jobs, so a future guard
added for rendering reasons can still reach the answer. That is rank 2 of the review, and this entry is
the argument for it.

---

**A nameless, permanently-pending tool card in front of every real one, after a refresh.** Reported
2026-09-11 from a live session, with screenshots either side of a browser reload: *"before and after a
browser refresh. Extra blue LEDs sneaking in on empty cards."* Every Bash card in the reloaded
transcript had gained a card above it carrying a pulsing blue status dot, a disclosure caret, and
nothing else — no tool name, no invocation time, no input summary.

**The dot was honest; the card should not have existed.** Blue-pulsing is `status-pending`, which
[`toolStatus`](../webapp/src/chat-panel/blocks.js) returns for any tool block with no result — and
these had no result because they had no *call*. With partial streaming on, the CLI announces each
content block before sending any of it, and `TurnTranslator._stream_event`'s `content_block_start`
branch opened a `{request_id}:b{n}` block for the announcement whatever its type. For a `tool_use`
announcement that block was unreachable: a tool card's block identity is the SDK's `tool_use_id`, so
`_tool_use` writes `self._blocks[tool_use_id]` when the completed assistant message arrives and the
announcement block keeps `tool: None` for the rest of the turn. Two blocks per tool call, in arrival
order — the empty one first.

**Live it is inert, which is why it survived.** A block with no card emits no chunk, so nothing is ever
pushed for it and no connected browser can learn it exists. `rendered_blocks()` replays the whole map,
so it is exactly and only a client that reconnects mid-turn that is told about it — and
`applyReplayBlocks` faithfully drew what it was sent. Every replay test fed `AssistantMessage` objects
directly; not one replayed the streaming framing that precedes them, so the map under test never held
the extra blocks.

**Fixed 2026-09-11 at the source, and refused at the sink.**

- `content_block_start` opens no block for `tool_use` / `server_tool_use`
  ([`messages.py`](../src/aic_dc/claude_code/messages.py)). The slot it was buying arrival order for
  was one the card could never claim. Two tests in `tests/test_claude_code_messages.py` §
  `TestReplay`: one asserting a streamed tool call replays as one block, one asserting the text around
  it keeps its own slot, since skipping an index must not renumber what follows.
- `applyReplayBlocks` drops a replayed tool block that carries no card at all. Nothing can be drawn
  from one — the same reasoning `applyToolResult` already applies to a headless result, and an empty
  card is worse there because the reader cannot dismiss it.

Note what the engine's own `history.py` does with the mirror-image case: a `tool_result` whose call it
never saw is dropped, *"rendered on its own: a card with no header reads as a rendering bug."* The rule
was already written down. It was applied to results read off disk and not to blocks replayed from
memory.

---

**A top-level directory in the picker that is not on disk.** Reported 2026-09-17 from a live session
against `TLSSpeaker.ai`, with a screenshot of the tree and an `ls` of the repo root beside it: *"the
picker shows a directory I can't see."* The tree carried a folder named `"electronics` — with a
leading double quote — sorted immediately above the real `electronics`. ✅ *Fixed the same day in
[`tree.py`](../src/aic_dc/repo/tree.py); it never needed triage, since the screenshot and the `ls`
beside it were the whole diagnosis.*

**It is git's porcelain path quoting, read as a path.** Git wraps any pathname containing bytes
outside printable ASCII in double quotes and octal-escapes the offending bytes. `TLSSpeaker.ai` has
exactly one such file, and `git ls-files` prints it as:

    "electronics/FIR_board/FPGA_Tang_Primer_25k/Arora_V_docs/07_Chip_manual/EN/UG714-1.0.5E_Arora \342\205\244 25K FPGA Products Programming and Configuration Guide.pdf"

The Roman numeral Ⅴ (U+2164) in the filename is the whole cause. `get_file_tree`
([`tree.py`](../src/aic_dc/repo/tree.py)) builds its candidate set straight from that stdout with
`.splitlines()` and then splits each path on `/`, so `parts[0]` is `"electronics`. It differs from
`electronics` by one character, so it never resolves to the existing node — it gets its own top-level
directory and hangs the entire quoted branch underneath, down to a leaf whose name still holds the
escaped bytes and the closing quote.

**The module already knows about this quoting.** `_unquote_porcelain_path` sits forty lines above the
tree builder and is applied to `git status --porcelain` and `git diff --numstat` output. It was never
applied to the two `ls-files` reads — and those are the ones that build the tree.

**`get_flat_file_list` takes the same input and has the same gap, with the opposite symptom.** There
the quoted string fails `(self._root / rel).exists()`, so the file is dropped silently: the picker
invents a folder, while the doc-index and `index_repo` passes never see the file at all. One parse,
two subsystems, and the two failures point in opposite directions — which is why neither was noticed
from the other.

**Fixed with `-z`, not the existing helper.** `git ls-files -z` emits raw NUL-separated pathnames with
no quoting, which is the only form that survives the octal escapes.
`_unquote_porcelain_path` would turn `\342\205\244` into a literal backslash-three-digit run — a name
that neither matches the bytes on disk nor displays as Ⅴ, so the phantom folder would have become a
phantom filename that fails on open. Its own docstring says as much: *"Paths with truly exotic bytes
will display slightly mangled."* Both reads now go through one `_ls_files` helper carrying that
reasoning.

**Two tests, both shown to fail first.** `tests/test_repo/test_file_tree.py` had no case building a
tree over a non-ASCII filename — every fixture wrote ASCII names with `encoding="utf-8"`, which looks
like coverage and is not. The nearest thing, `test_get_file_tree_unquotes_paths_with_spaces`, passes
either way: `git ls-files` does **not** quote spaces, only `git status --porcelain` does, so that test
exercises the porcelain parser and never the tree read. The two new cases assert the phantom
directory is absent and the flat list keeps the file; reverted against the old `tree.py` they
reproduce both symptoms exactly. Verified against `TLSSpeaker.ai` itself: seven top-level
directories, no `"electronics`, and the leaf's `path` opens on disk.

**Still open — the status and numstat reads mangle the same file.** They go through
`_unquote_porcelain_path`, which leaves the octal run literal, so a path holding a non-ASCII byte
lands in `modified` / `untracked` / `deleted` in a form that no longer matches its own tree node and
its badge cannot render. Not reached by this fix because the `-z` forms restructure rename and copy
entries into separate NUL fields — `status -z` emits new-then-old as two fields with no ` -> `
separator, and `numstat -z` splits the rename's source and destination out behind the counts. That is
a parser change, not a flag change.

---

**The RPC WebSocket listened on every interface in solo mode, not on loopback.** Found 2026-11-06 while
reading what two sessions on one repo would share. ✅ *The bind is fixed — the `Origin` half below is not.*
`main.py` computed `bind_host = "127.0.0.1"` without `--collab` and handed it to `RpcServer`, which only
recorded it; its docstring said jrpc-oo "binds to localhost by default", which was the wrong belief.
jrpc-oo hardcodes `"0.0.0.0"`, and `MaxSizeJRPCServer.start` copied that line. Measured with `ss -ltnp`
the same day: all five running `aic-dc` processes on `0.0.0.0:18080`–`18084`, none with `--collab`, and a
TCP connect to the machine's own LAN address was accepted. The startup log printed `bind_host`, so it
reported loopback throughout, and `server.host` read back correctly, so every test passed: the lifecycle
tests mock the inner server. `host` now reaches the socket, `CollabServer` receives `bind_host`
explicitly, and `tests/test_rpc.py` § `TestBindAddress` asserts on real sockets. After the fix a live
server shows `127.0.0.1`, and the LAN address is refused, as it is on a full `aic-dc` launch. Instances
started before the fix keep the old bind until restarted. Not yet done: a connection from a second host
(the check above came from this machine), or a real `--collab` session from another machine, where only the
socket's bind is tested.

**Any website could reach the loopback port.** ✅ *Fixed 2026-11-06 for solo mode; `--collab` is deferred by
decision.* The bind did not stop the browser on this machine connecting on a page's behalf, since the
same-origin policy does not cover WebSockets. Measured the same day: a handshake to `127.0.0.1` with
`Origin: https://evil.example` was accepted, and solo mode has no admission flow, with `_check_localhost_only`
returning early while `_collab` is `None`. Measured to the handshake only; no RPC was attempted through it.
`MaxSizeJRPCServer.allowed_origins` now passes `LOOPBACK_ORIGINS` to `websockets.serve`, so that handshake
gets a 403. Any port, so SSH tunnels and Vite keep working, and no `Origin` is allowed for non-browser
clients. Verified the same day on a full `aic-dc` launch in a throwaway repo: the webapp connected in Chrome
from `localhost` and `127.0.0.1`, and a page at `http://evil.localhost` was refused, with the server logging
`403 Forbidden` and `invalid Origin header`. A page on `https://example.com` proves nothing either way: its
socket timed out and never reached the server, so Chrome held it first, probably at its local-network check.
Do not rely on that browser behaviour, which is why the server-side check exists. A refused handshake logs
`websockets.server` at ERROR with a full traceback, which is noisy but harmless.
**`CollabServer` sets it to `None`, so `--collab` is still open:** the rule it needs is in
[`4-features/collaboration.md`](4-features/collaboration.md) § *Origin Check*, and the work is in
[`next.md`](next.md) § E.

**Starting a second instance on the same repo is not refused, and it opens the first one's conversation.**
Found 2026-11-06. Ports probe upward so it starts cleanly, nothing detects the first instance, and
`_auto_resume` starts true, so `_most_recent_session_id` picks the newest transcript in the store — which
is the live one. The worse half is that review, `commit_all` and `reset_to_head` are guarded against a
running turn only in the browser (`stream-gate.js`), so a second instance's UI cannot see the first one's
turn: `commit_all` sweeps up its half-finished edits, `reset --hard` destroys them, and entering review
moves the tree under it. Read, not run. Worktrees avoid all of it, by the code's own keying, partly
confirmed below. Deferred on 2026-12-29 with a design; see [`next.md`](next.md) § E and the end of this entry.

**Partly run 2026-12-29**, in a throwaway repo, after the user asked to run a business-planning instance
beside a coding one in the same repo. *Same folder:* with one transcript in the store, a second store
over the same root offers that session as the one to resume, so the first half above is confirmed.
*Worktree:* two instances started side by side, each with its own `.aic-dc/`; the second had no session
to resume, and a `git add -A` and commit in the worktree left the first checkout's half-finished edit
alone. **Not covered:** no engine turn was sent in either, and the `commit_all`, `reset_to_head` and review
half is still read rather than run.

**Deferred, not built:** running two instances in one *folder*. Sized 2026-12-29 by reading. The user asked for the
peer version to be written down and picked up another time; nothing has been built and no option is approved.

- **Ask the other instance over the peer channel (recommended; the user's suggestion, 2026-12-29).** Keep one
  `.aic-dc/`. Transcripts are one file per session, `events.jsonl` is append-only and keyed by session, and
  the index and doc cache rebuild, so the only things two instances must not share are a session and a
  tree-wide git operation. Every live instance already writes a peer record naming its root, pid, port
  and token, whatever its master engine (`main.py`, at `peer.start()`; the peer spec's § Discovery says Claude
  only and is out of date). `PeerConversations.peers()` drops records on its own root, so they need a
  lookup of their own. Needs:
  - a third listener route, app to app, answering which session is on show, whether a turn is running and
    whether a review is open. No dialog and no model turn. **Not `ask_peer`**, which needs the other user's
    consent, is refused while that instance is busy, and replaces its session. It has to answer for the
    master engine, where `_peer_busy` and `_visible_session_id` on the Claude service answer only for Claude;
  - auto-resume that starts blank when a same-root peer is alive, and offers the newest session not on show there;
  - resume and `history_delete` refusing a session on show in a peer;
  - commit, reset and review refusing while a same-root peer has a turn running, and a turn refusing to
    start while a peer has a review open;
  - unique temp names in `history_index.py`, `session_store.py` and `doc_index/cache.py`, which all use a fixed
    `.tmp`, and `tex_preview`, which deletes the other instance's directory.

  Asking is not locking: there is a short gap between the answer and the act, two instances starting together
  need a tie-break (the older record wins), and a live peer that does not answer has to count as busy.
  An `flock` per session closes the gap but is more code and is absent on Windows.

  It also does not separate the files. `commit_all` stages everything, so a commit from one instance while the
  other is idle still takes the other's unfinished edits; the plan is a warning there, not a refusal. Rough
  size: 500–800 lines with tests, a guess from reading, against 1,000–1,300 for the lock version. The listener
  tests in `tests/test_peer.py` (`FakeHost`, `pair`) are the place to start.
- **`--instance NAME`** with its own state directory. It needs the same check before commit, reset and review,
  splits the history browser, and relies on the user remembering the flag. `ConfigManager.aic_dc_dir` is the
  one source for most of it; `doc_index/cache.py` and `repo/tex_preview.py` build the path themselves.
- **A second chat tab in one instance.** The largest: `ClaudeCodeService` holds one `EngineSession`, session-wide
  events carry no session id, and the webapp's other tabs are read-only by design.

None of the three stops an agent running `git add -A` or `git reset` through Bash. Only a worktree does, and it
works today with no code change; a `CLAUDE.md` line telling agents to stage only their own files helps. An
instance started before this lands can be seen but has no status route, and does not check before its own
commit or reset, so both have to be restarted on the new version.

---

**A session kept a lapsed access token after the laptop slept, and stayed broken after the parent was
renewed.** Observed 2026-11-09 on the `startup` instance (pid 8364, port 18080): every turn failed with
*"401 OAuth access token has expired"*, then *"OAuth token revoked"*, while `~/.claude/.credentials.json`
had just been renewed by a terminal `claude` (rewritten 17:17:50, ~8h of life) and a second AIC⚡DC
instance started after it worked.

**Measured.** The child's `CLAUDE_CONFIG_DIR` (`/tmp/claude-resume-x9ra84zl`) held a token that expired
~00:12, 17h earlier; its file was last written 2026-11-08 16:12 — a `propagate()`, so the watchdog was
alive then. `journalctl`: suspend 2026-11-08 21:51 → resume 2026-11-09 17:14. `CLOCK_MONOTONIC` was 10.6h
against `CLOCK_BOOTTIME` 33.1h.

**The wrong belief: that `_token_watchdog`'s sleep ends near the wall-clock time it computed.** It
computes `expiresAt − now − REFRESH_MARGIN_SECONDS` from the wall clock and hands it to `asyncio.sleep`,
which runs on the loop's monotonic clock, and on Linux that clock stops during suspend. The ~7.75h sleep
taken at 16:12 had 5.6h behind it at 21:51 and resumes counting at 17:14, so it wakes around 19:20 — long
after the token lapsed. Nothing else renews the child's copy: a turn that fails with 401 does not trigger
`ensure_fresh`/`propagate`, so a parent renewed by somebody else is invisible to the session until the
sleep ends. *Revoked* rather than *expired* on later turns is the terminal's 17:17 refresh rotating the
token family; it does not change the cause.

✅ **Fixed 2026-11-09, both halves.** `run_turn` now calls `_sync_access_token` — `ensure_fresh` then
`propagate` — before each turn is sent; it is two small file reads when nothing is due, and it lands
exactly where it matters after any suspend. The watchdog's sleep is capped at `TOKEN_WATCHDOG_MAX_SLEEP`
(300s), so it re-reads the wall clock rather than trusting one long monotonic sleep, and a parent renewed
by somebody else reaches the child within five minutes even with no turn sent. Either alone would have
recovered this instance by 17:18; the per-turn check is the one that does not depend on timing. Tests in
`tests/test_claude_code_session.py` (`test_a_turn_hands_the_child_a_token_renewed_elsewhere`,
`test_the_token_watchdog_never_sleeps_past_its_ceiling`), both shown to fail first. **Not done:** a turn that
fails with a 401 still does not trigger a retry; with the per-turn check that would only matter for a
token revoked mid-turn, which has not been seen. Left in the inbox until a live suspend/resume confirms it.

---

**The speech language is stored per port, not per browser.** Found 2026-12-08 while working out what two
instances of the app share. **Open.** The choice lives in `localStorage`
([`speech-language.js`](../webapp/src/speech-language.js)), which is scoped to an origin, and the origin
includes the port. `main.py` probes the webapp port upward from 18999, so a second instance is a different
origin: `en-AU` chosen in the first is not set in the second, which falls back to `navigator.language`.
The port goes by start order, not by repository, so the same project can also find a different choice
from one day to the next. Read, not run.

The wrong belief is in three places: [`5-webapp/speech.md`](5-webapp/speech.md) § *Speech Language* and
[`5-webapp/settings.md`](5-webapp/settings.md) § *Speech Language* both say per browser, and the Settings
panel's note says "Stored in this browser only". The reason for keeping it out of `app.json` still holds —
a collaborator's accent is not the host's. A cookie is the smallest candidate, since cookies on
`localhost` are not separated by port; nothing has been tried. Every other `localStorage` key in the
webapp has the same scope, and none of them has been checked for whether that matters.

---

**Main's reply to a `Monitor` event, or to any other wake-up that comes after a turn has finished, is
never drawn live.** Found 2026-12-17 by reading the code, after the user asked why they had never
seen a Monitor event reach the UI. ✅ *Fixed the same day, under unit tests only — see* **What
changed** *at the end. Left in the inbox until a restarted server shows a Monitor reply streaming
live, which nothing here has watched yet.*

**Observed.** RAMPlatter session `e816976c`, 2026-12-17 09:20–09:40Z, with no user prompt in that time.
The CLI woke main four times while the app was idle:

- 09:23:26: monitor `b9o8mkptw` event. Reply: "Count-exactness passes…".
- 09:24:09: monitor `bn48pd0w2` expiry notice. One-line reply.
- 09:25:14: `run_in_background` Bash `b8mg3q6x2` exit. Reply: **9 tool calls over 1m 22s**, including
  `sed -i` edits to `specs/NOTES.md` and `FPGA/README.md`, ending in a question asking the user to
  approve a design amendment.
- 09:40:18: expiry notice for `b9o8mkptw`.

The user saw none of it live. After a browser refresh, all four appear in order, each as a SYSTEM
note ("Monitor event: …", "Background command … completed (exit code 0)") followed by an ASSISTANT
message with its own footer. Checked in the refreshed page through Chrome DevTools. So the
background-Bash case below is confirmed as well, and so is the worst version of the gap: file edits and
a question that waits on the user, all invisible until a reload.

**The CLI side works.** RAMPlatter session `e816976c`, 08:57:30Z: Monitor `bn48pd0w2` fired, the CLI
queued `<task-notification>…<summary>Monitor event: "pacer reruns…"</summary><event>run 1:0:0 rc 0: 1
PASS, 0 errors</event>`, wrote it as a `user` entry with `origin: {kind: "task-notification", producer:
"session-task"}`, and main replied six seconds later with a Bash call and "Run 1 (full) passes…". The
user's next message, at 09:01, was "continue". That fits the reply never having been shown, but does not
prove it.

**The app drops it in the browser.** The chain:

1. A Monitor (like a backgrounded Bash, and with the same `b…` task-id prefix) is not a
   `DEFERRING_TASK_TYPES` task, so `ActiveTurn.note_task_flight` never adds it to `tasks_in_flight`.
   (`_is_not_a_subagent` also drops its `Task*` messages if it arrives as `local_bash`. Its actual
   `task_type` has not been captured.) The turn's result therefore carries `background_tasks: []`, and
   `EngineSession._complete` retires the turn.
2. In the browser, `onStreamComplete` with an empty `background_tasks` calls `resetTurnBlocks` and sets
   `currentRequestId = null`. The turn is not parked either: `parkBackgroundTurn` only runs on the next
   send, and only for a tab that still has a `currentRequestId`.
3. The event fires and the CLI wakes main. The drain (`_drain_background`) reads the reply, and
   `_route` gives main's unkeyed speech to `self._main`, which `_retire` leaves pointing at the
   retired turn. The events go out under the **old request id**, followed by a `streamComplete` with
   `continuation: true, background_finished: true`.
4. Every live handler in `chat-panel/streaming.js` starts with `liveOwner(panel, requestId)`. No tab
   owns that id and no parked turn holds it, so every chunk and tool event is dropped.
   `settleBackgroundTurn` finds nothing for the continuation result and returns.

The work happens (tools run, files change, the cost is spent), but nothing appears until a reload.
On reload, `history._task_notification_card` draws the wake-up as a system note and the reply after it.
An event that fires **while a turn is streaming** does show up, because the CLI folds it into that turn.

**The same gap, confirmed above:** a `run_in_background` Bash command that finishes after the turn has
settled. Monitor expiry notices are wake-ups too. The design in `specs5/3-engine/session.md` § *A result message ends a turn* and in
`noteFollowUp` only ever pictured background *subagents*, which keep the turn alive through
`background_tasks`. No spec mentions `Monitor`.

**The stream, measured.** `scripts/probe_monitor_wake.py` drives the bundled CLI (2.1.325) with the
app's streaming options and prints what arrives between turns. A Monitor is `task_type: local_bash`. Its
event wakes main as a fresh `init`, a `requesting` status, the reply and a result, with **no** task
notification and nothing naming the monitor. A backgrounded Bash command is announced first: a
`TaskNotificationMessage` whose `summary` is the CLI's own sentence (`Background command "…" completed
(exit code 0)`). The WebSocket frames were not captured; with the routing above, nothing else could
have happened to them.

**What changed.** Main's reply to a wake-up that nobody's turn is waiting on is now a turn of its own
(`EngineSession._open_wake_turn`). When main speaks unprompted and the turn it last spoke for has
retired, the session:

- mints a `wake-…` request id;
- starts the cost anchor there;
- broadcasts `wakeTurnStarted` ahead of the reply's first event. It carries the notification's
  `summary` when there was one, and `null` for a Monitor.

The browser (`onWakeTurnStarted`) adds a `🤖` system note, then adopts the request into `main` the way
it adopts a peer's turn. So the live view has the shape a reload shows. A turn still following a
background subagent keeps its follow-ups as before.

The edges:

- **Stop** reaches the wake turn.
- **Dialogs** raised during it are attributed to it.
- **A reconnect** replays it from `active_streams()`.
- **A prompt or peer turn mid-reply** closes it with what it drew. The CLI folds the prompt into
  that reply.
- **A stream that ends, a disconnect, or an expired Stop watchdog** closes it with an error footer, so
  no spinner is left.
- **The service** runs the permission sweep and `postResponseComplete` at its first result, as
  `_run_turn` does for a user turn.

Tests: `TestWakeTurns` (session), `TestWakeTurnHousekeeping` (service) and
`chat-panel/wake-turn.test.js`.

One behaviour is new and deliberate: while main answers a wake-up, the composer is held like any running
turn, and Stop ends the reply.

---

**Nothing shows that background work is running.** Reported 2026-12-18 from a live session, after main
had said a run was going on as a background job: *"apparently the system is monitoring in the background
but there's no indicator to me".* ✅ *Fixed the same day. The chip has been seen arriving live, in the user's
screenshot after a restart. Left in the inbox until it is also seen leaving when a real `Monitor`
ends.*

**The CLI already reported it; the app dropped it.** CLI 2.1.325 sends
`SystemMessage(subtype="background_tasks_changed", data={"tasks": [...]})`, which is the whole set again
every time it changes. The translator had no branch for that subtype, so it went to the generic
`systemEvent` channel, and nothing there draws it. The turn that started the work had settled, so the
next thing the user saw was main replying to something they had not asked. That is the gap the entry
above closed for the reply, but not for the wait before it.

**Measured** 2026-12-18 with [`probe_background_tasks.py`](../scripts/probe_background_tasks.py)
(haiku, one background `Bash` and one background `Task`):

- A `run_in_background` command is `task_type: "local_bash"`. A Monitor's `TaskStartedMessage` was
  measured as `local_bash` the day before (entry above). No field in the entry tells the two apart.
- A background subagent is `local_agent`, with `subagent_type`.
- The subagent's own foreground `Bash` (`owned_by_subagent`, not backgrounded) is **not** listed.
- The snapshot arrives before the matching `TaskStartedMessage`. A smaller one follows each
  `TaskNotificationMessage`, and the last is `[]`. That last one arrives between turns, which the
  always-on drain forwards.

**What changed.** The snapshot is its own session-wide event, `backgroundTasks {tasks}`
([`messages.py`](../src/aic_dc/claude_code/messages.py) `_background_tasks`). Each entry is
`task_id`, `task_type`, `description` and `subagent_type`. A payload that isn't a list stays a generic
`systemEvent` rather than being read as "nothing runs". The session keeps the last set (`background_tasks`)
and `get_current_state` serves it, because a Monitor on a quiet log can go hours without a push that a
reload would otherwise need. The set is cleared on `disconnect`, on a new CLI process
(`_forget_turns`) and on a lost engine. Background commands are children of the process, so all
three end them without the CLI saying so.

In the browser, a chip at the end of the LED row ([`background-tasks.js`](../webapp/src/chat-panel/background-tasks.js))
shows "1 running in background: <description>", or a count for several. Its tooltip lists each task as a
command or a `<type>` agent and says main wakes when one reports. Both a Monitor and a backgrounded
command show as "command", the one word true of each. A lost engine or a session swap clears the chip;
a push with no list leaves it alone.

**What the chip opens** (added the same day, after the user asked what the work was *doing*). A command
opens the `Bash` or `Monitor` card that started it, centred and briefly ringed, and that card's header
is the command. If a subagent started the command (`parent_task_id`), the card is in that subagent's tab.
An agent opens its own tab. With several running, a click expands the chip into one button per task, on
a line of its own in the strip. An entry with nowhere to go stays a button but does nothing: an agent
with no tab, or a command whose call isn't known yet.

The snapshot carries no `tool_use_id`, and it arrives *before* the `TaskStartedMessage` that does. So
the translator turns a shell's start into `backgroundTaskStarted {task_id, tool_use_id}`. The session
folds that into its set and re-sends the set, and never forwards the start itself
([`session.py`](../src/aic_dc/claude_code/session.py) `_with_launches`). An entry is briefly
`tool_use_id: null` in between. The card's `data-block-id` is the `tool_use_id`, both live and in
history.

Tests:

- `TestSystemMessages` (four `background` tests) and `TestBackgroundTasks` (session). Each of the
  session's three clears was mutated out and caught.
- The service snapshot-key test.
- `chat-panel/background-tasks.test.js`, including § opening what a task is doing. Seven mutations
  of the browser side were each caught: no tab switch, no scroll, the list never closing, the engine-loss
  path skipping the setter, `parent_task_id` ignored, an unjoined command going to Main, and no toggle.

---

**A server restart turns every background command it kills into an empty subagent tab.** Found
2026-12-18 from a live session. Right after the restart that brought in the chip above, the user saw
two tabs, `1 b80gkh90n` and `2 bm12qo9en`, each holding only `🤖 <id>`. They asked what the tabs were
doing. **Neither was doing anything.** The panel state (Chrome DevTools) showed both as
`status: "stopped"`, `task_type: null`, `description: ""`, with the summary *"Orphaned by a previous
Claude Code process exit and reported in an aggregate summary."* The one command still running,
`b9jwi8ri1`, was correctly in the chip and had no tab. ✅ *Fixed the same day, under unit tests. Seeing
it live needs a restart that kills a running background command.*

**Cause.** The restart killed the old CLI process along with its background shells. On `--resume` the
new CLI rebuilds them from the transcript (2.1.325, `Mi` near `"Orphaned by a previous…"` in the bundled
binary). It reports each one through `Qa`, a `task_notification` that carries `task_id`, `run_id`,
`tool_use_id`, `status`, `output_file` and `summary`, but **no `task_type`**. `_is_not_a_subagent`
recognises a shell only by the `local_bash` type on its `TaskStartedMessage`. That start message went to
the previous server, and its latch died with it, so the notification passed as a subagent and became a
settled amber tab with nothing to show.

**What could recognise it.** The summary can't: the bulk text is the same for orphaned shells, agents
and workflows. The id can. The CLI mints task ids from a fixed table (`local_bash:"b"`,
`local_agent:"a"`, `local_workflow:"w"`, `monitor_mcp:"m"`, …) as the prefix plus 8 base-36 characters.
It validates its own ids with that rule (`q$(type, id)`: length 9, prefix, base-36 tail). So
`^b[0-9a-z]{8}$` is a `local_bash` id by the CLI's own definition. That is still an observation rather
than a contract, the same standing as `_NON_SUBAGENT_TASK_TYPES`. Every live id seen so far fits:
`b80gkh90n`, `bm12qo9en`, `b9jwi8ri1`, and Monitors `b9o8mkptw` and `bn48pd0w2`. An agent's task id is
its 17-character agent id, for example `a9f1085e1adebc349`.

**Decision.** The user was asked whether to drop these orphans the way the latch drops a live shell, or
to give background commands tabs of their own. They chose to drop them, and to have the chip open the
card a command was started from instead (entry above, § What the chip opens).

**What changed.** `_is_not_a_subagent` also reads a task id matching `^b[0-9a-z]{8}$` as a shell, and
latches it like a typed one ([`messages.py`](../src/aic_dc/claude_code/messages.py) `_SHELL_TASK_ID`).
An orphaned *agent* still reports, because its id is not that shape. The rule only ever drops a task.
If the CLI changes its id scheme, a shell would come back as an empty tab, the symptom above. No
subagent would be lost.

Tests: `TestNonSubagentTasks`. These cover the orphan dropped, the orphan latched, an orphaned agent kept,
and the id shape at its edges (8 or 10 characters, upper case, an `a` prefix, a non-CLI id). Removing
the id rule was caught.

---

**Stop cannot reach main while it follows up on a subagent's report.** Raised 2026-12-20 from a live
session. The user saw the composer stay open, with a blue Send and a pulsing dot, while main worked
on a subagent's hand-back. They asked whether sending then was really safe. Not fixed. Nothing has
been measured yet.

**Sending is safe, by design.** `_take_main` hands main to the new turn at once. The CLI merges the
prompt into the reply already under way ([`3-engine/session.md`](3-engine/session.md) § overlapping
turns). The parked turn gets the synthetic closing result. `renderSendButton` in
[`rendering.js`](../webapp/src/chat-panel/rendering.js) and [`5-webapp/chat.md`](5-webapp/chat.md)
§ *Main's reply is shown while it runs* both state this.

**The gap is Stop.** `EngineSession.interrupt` looks only at `_active_turn` or `_live_wake()`.
`_active_turn` is cleared at the turn's first result. `_live_wake()` covers only a wake turn before
its first result. So once main follows up on a turn that is still waiting on background work, nothing
can interrupt it. `cancel_streaming` answers `idle`, and the browser shows no Stop. That rule is honest
about what the engine can do. The result is an inconsistency the user can see:

- **A wake turn** shows Stop and holds the composer. This is a background Bash or Monitor waking main
  after its turn has retired. The entry above calls this deliberate.
- **A follow-up on a live turn's subagent** shows Send with a dot, and there is no way to stop it.

**Open before building.** Two things are unknown:

- What `client.interrupt()` does when main is mid-reply and a background subagent is still running.
  Does it stop only main's generation, or does it also stop the subagent?
- Where the interrupted reply's result would go. The drain watchdog waits on `active.done`, which a
  settled turn has already set.

Measure both with a probe before widening `interrupt` to `self._main` while `_main_open`.

**`aic-dc --collab` does not start.** Found 2026-12-24 while building `--allow`. It exits with status 1
before the WebSocket server starts:

```
main.py: server.add_service(collab_instance)
AttributeError: 'CollabServer' object has no attribute 'add_service'
```

`add_service` belongs to the `RpcServer` wrapper. `CollabServer` is the inner jrpc-oo server and has only
`add_class`, and `main.run` registers every other service on `server` the same way. The tests build a
`CollabServer` directly and never go through `run`, so they pass. **Not fixed:** collaboration is paused
([`next.md`](next.md) § E), and this belongs with reopening it.

**One more to fix with it.** `antigravity/service.py` § `_localhost_available` calls
`collab.has_localhost_client()`, which `Collab` does not have. The exception is caught and the answer
becomes "yes", so a session with only remote participants would wait on a prompt nobody can answer. The
test passes because its stub has the method. The Claude service asks `get_connected_clients()` instead.

---

**Whisper on a GPU has been tried on one machine only.** Built 2026-12-24
([`5-webapp/speech.md`](5-webapp/speech.md) § *Which engine runs it*) and verified through the real service
on a Radeon 860M with recorded clips. **Still to check:**

- **An NVIDIA machine.** `auto` picks faster-whisper there because CTranslate2 counts the GPU, which it does
  without checking for cuBLAS and cuDNN. If they are missing, the expected result is an error on every
  utterance rather than a fallback. Read, not run.
- **A real microphone** through the voice gate. Look for `no speech heard` in the log if words go missing.

**Passed over:** CTranslate2's own ROCm wheels (GitHub releases, not PyPI). They are built for `gfx1150` and
`gfx1151` but not this machine's `gfx1152`, and need the ROCm libraries.

---

**One release, up to three version strings.** Found 2026-12-29 while looking at the macOS runner failures.
Each leg of the matrix in `.github/workflows/release.yml` runs *Compute version string* for itself, with
its own clock, and the release tag takes one leg's answer. Legs that start in different minutes bake
different versions. `2026.12.23-22.29-bb55c4d3` is tagged with the macOS leg's minute, but its Linux and
Windows legs had finished before 22:29. A retried macOS job widens the gap to however long it waited. The SHA
still matches, so a bug report can be traced. **Not fixed.** The fix is to compute the version once, in a
job the matrix `needs`, and have every leg write that value.
