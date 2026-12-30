# Second Engine — Google Antigravity alongside Claude Code

**Status (2026-09-10, latest):** **⏹ on one subagent was built, measured working, and is still
unbuilt — because the handle arrives too late, not because the mechanism was missing.**
`AgyGateServer.refuse_conversation` aims the gate's starvation at a single conversation id, and
`scripts/probe_agy_subagent_stop.py` held it on a live turn: every one of the stopped subagent's later
calls denied, the parent's still reaching the dialog — same turn, two conversations, opposite
outcomes, which is the whole difference from `cancel_streaming`. The question that row ended on is
answered and the answer was awkward: `agy` reports a starved subagent **`DONE`**, not `CANCELED`, so
the LED would have gone green over a stop and the terminal word is now this host's
(`AgyTranslator.mark_stopped`). **Then the browser found nothing to press.** `agy` emits the
`subagent` step carrying `conversation_id` **once, and at `DONE`**; the live `invoke_subagent` frame
carries `Role`, `TypeName`, `Model`, `Workspace` and `Prompt` and no id, because the child does not
exist yet. So the identity a Stop button needs arrives *with the frame that ends the row*, and there
is no window in which the button can draw — [AG-R-14](risks.md#ag-r-14) residue 1 read a second way,
and one AG-18's move cannot close, because a button needs a name the user's click can carry and the
kernel has none either. `subagent_stop` therefore stays UNBUILT with its reason replaced: **it waits
on an identity, not a mechanism.** The same measurement corrected the row next door — `subagent_rows`
is titled *live* and on this transport the row arrives already terminal, while the child can go on
working after it (two calls did) — stated in the descriptor rather than left implied. 4,857 Python and
4,485 webapp tests green. See
[`delivery.md` § ⏹ on one subagent](delivery.md#-on-one-subagent-the-mechanism-works-and-the-handle-arrives-too-late-2026-09-10).

**Status (2026-09-10, night):** **the three findings the verification sitting turned up are fixed,
and one of the fixes was corrected by its own test before it shipped.** *(1)* The registry's
grandfather clause is closed: a **conversation** entry with a dead host and no `agy_pid` is now a
corpse, because the orphan's lifetime was measured this evening and is under a second, so such an
entry names a process that ended long ago. A **scope** entry is deliberately not covered — it is
written before `agy` exists, so an absent pid there is a session starting rather than an old file, and
that asymmetry is the whole of the change. On this machine the tripwire flipped: eight entries that
read `live` for ever now read as corpses and `owns_anything()` is `False`
([AG-R-14](risks.md#ag-r-14)). *(2)* **`agy` 1.2.0 advertises 57 tools and our table knew 14 of them.**
`scripts/probe_agy_tool_inventory.py` reads the list off the `init` frame — free, no model turn — and
is the tripwire [AG-R-2](risks.md#ag-r-2) has always specified for the wheel and never had for the
binary. Ten names were added to the write seam, and `sed_file` is the one to notice: AG-R-11 exists
because an agent refused an edit reached for `sed -i` through `run_command`, and this release makes
that a **tool of its own** that the seam did not name. Three more spellings of spawning
(`define_subagent`, `manage_subagents`, `browser_subagent`) joined it on AG-5's reasoning. **Nothing
was classified in the loosening direction**, because the `init` frame carries bare names with no
descriptions and `read` is the only class that *removes* a dialog; the remaining 33 are declared in
`SEEN_UNCLASSIFIED` so the probe's bucket is empty by declaration rather than by neglect. *(3)* The
usage HUD no longer titles an Antigravity session *"Claude Code"* — the literal was a fallback written
when there was one engine, and this engine reports neither of its two sources. **The correction worth
recording is inside (2):** the first cut declared `finish` unclassified and said the user meets a
modal for it, and a new invariant test refuted both — `finish` is `read` in the *SDK* half of the
merged table, which is the table that actually decides. The probe was asking the wrong one. 4,840
Python and 4,485 webapp tests green. See
[`delivery.md` § Three findings, closed](delivery.md#three-findings-closed--and-the-one-that-was-wrong-before-it-shipped-2026-09-10-latest).

**Status (2026-09-10, evening):** **the two things this directory was carrying as owed are measured,
and each corrected the entry that owed it.** The subagent tab has now been opened in a browser on a
live `agy` turn — `scripts/probe_agy_subagent_tab.py`, ten checks, all passing: the descriptor read
over the browser's own RPC, a delegation announced, a row with **no Stop button** because this
transport has no halt frame, and the tab filling with **three tool cards off `agy`'s own store**
(`view_file`, `view_file`, `send_message`, each marked *gated*). Its negative control is the
containment gate over the wire — another real conversation on this machine refused by id, one line
away from this session's own subagent answering — which had only ever been shown in process. So the
one string this feature rests on, the browser's session id *being* the conversation id `agy` names
its store by, is now demonstrated rather than argued. **And an `agy` orphan is real but sub-second:**
`scripts/probe_agy_orphan.py` SIGKILLs a host and finds `agy` reparented and alive 200 ms later, gone
at **0.60 s, 0.80 s, 0.80 s**, because it exits on stdin EOF — isolated at **0.30 s** with the host
still alive. The 38-second figure this was cited from is the *other* engine's CLI: the direction
transfers, the number does not. The same run put the two-pid table through live → orphan → corpse →
reaped on pids that were really dead, and settled that `systemd-run --scope` execs, so the recorded
`agy_pid` is `agy`'s own. **Three findings came with the sitting and none is fixed here.** Eight
registry entries on this machine name dead hosts, carry no `agy_pid`, read `live` for ever and hold
`owns_anything()` true — the grandfather clause reproducing the defect the two-pid fix was written to
end, now safe to close because the orphan's lifetime is known ([AG-R-14](risks.md#ag-r-14)).
`schedule` and `send_message` are absent from `agy/tools.py`'s `TOOL_CLASSES`, so an ordinary turn
raises a dialog for a planning step that touches nothing. And the usage HUD titles an Antigravity
session *"Claude Code"*, because `_modelLabel` falls back to that literal where this engine reports
neither turn models nor context. The sitting also cost two instrument defects — a Deny button that
only opened the reason row, and an unreaped zombie that inverted the first orphan reading — both the
same lesson as AG-R-11's *assert on the file, not on the hook having fired*. See
[`delivery.md` § The round trip, watched](delivery.md#the-round-trip-watched--and-what-the-browser-and-the-kernel-each-corrected-2026-09-10-later).

**Status (2026-09-10, afternoon):** **the `pid` the registry had always written is finally read — and
reading *one* would have been the wrong fix.** A killed host left an entry no reader could tell from a
live claim, and both costs fell on the *user's* own sessions rather than ours: one unclean exit made
`owns_anything` permanently true, so every unparseable payload from their own `agy` was denied from
then on, and a leftover claim intercepts a conversation they later resume — the interception
[AG-R-12](risks.md#ag-r-12) exists to prevent, arriving by a route no care in `stop()` can close. **But
`agy` is a child of this host and a child outlives a killed parent**, so a dead host with a live `agy`
is an *orphaned agent*, and waving it through is the unreviewed write this transport has no second
check for. So the entry carries the `agy_pid` too and liveness is an **or** — either alive and the
entry stands, both gone and it is a corpse, which reads as not ours and is swept at the next
`AgyGateServer.start`. The scope entries [AG-18](decisions.md#ag-18) added are swept by the same rule
and cost one wrinkle to get it: a scope claim is published *before* `agy` exists, so it has no agent to
name until `AgyGateServer.claim` writes the pid onto it — which is also the entry where reaping on the
host pid alone would have cost the most, because an abandoned unit is exactly where an orphan still
sits. 28 tests, on a pid that is really dead rather than monkeypatched; three limits are stated rather
than solved, and whether a real `agy` outlives a SIGKILLed host is still cited from the other engine
rather than measured here. See [`delivery.md` § The pid that was written and never
read](delivery.md#the-pid-that-was-written-and-never-read-2026-09-10).

**Status (2026-09-10, later):** **a subagent's row is now a row you can open, and the rule for reading
it was wrong until 121 transcripts said so.** Yesterday's `subagent_rows` put a delegation in the live
strip on the `agy` transport; a row you cannot open is a worse offer than no row, so this is the other
half. `subagent_tabs` had bundled *"can this engine show what a subagent did"* with *"can it stop one"*,
and on `agy` those have opposite answers — the transcript is complete on disk, and there is **no halt
frame at all** (⏹ is `refuse_all`, turn-wide and unscoped, so there is nothing to aim at one subagent).
`subagent_transcripts` is therefore **SUPPORTED** here and `subagent_stop` is **UNBUILT** on both
transports; no row carries a `task_id`, because a handle onto a method that would refuse it is worse
than no button. `agy/subagents.py` reads `agy`'s own conversation store, gated twice — the session must
be one this repository mirrors, and the agent must be reachable by announcement from it — because
`agent_id` is a conversation id in a store holding **every** conversation the user has ever had with
this CLI, so an unchecked read is *open any Antigravity conversation on this machine by id*. **Then the
method of this directory earned itself again: rather than write up the one capture the reader was built
from, it was run against all 121 transcripts on the machine, and the central inference broke.** Pairing
each result with the oldest open call is wrong because **a call our permission dialog refuses is
written nowhere** — no result, no error, no status, the index just skips — and 58 calls across those
files have no result record. One hole knocks every later card one call out of step: simulated, the queue
rule misattributes **302 of 720 results in 24 conversations**, twelve of them handing a *write* call
someone else's result, at which point the turn reports a file that was never written. The linkage is
arithmetic — a result's `step_index` is its call's, plus one, plus the call's position in that step —
and under it all 720 attach to their own call. The same run corrected three more shipped guesses (the
type vocabulary is **sixteen** types across two eras, not four; there is **no `ERROR` status**, so the
failure branch was dead; `RUNNING` is a backgrounded tool, not a finished one) and reversed a fourth:
`step_index` is not an ordering, because one file interleaves two concurrent turns and uses five
indices twice. The specimen that broke the rule existed only because AG-R-14's gate probe had already
written the one transcript where a denial is the normal case. Two browser guards, neither naming an
engine ([AG-R-4](risks.md#ag-r-4)): the tab checks `subagent_transcripts` *before* the RPC and renders
an unreadable-transcript notice, and Stop draws only on `live && task_id && supports(subagent_stop)`.
66 new tests; 4,804 Python and 4,484 webapp green. The one string the whole feature rests on — the
session id the browser holds *being* the conversation id `agy` names its own store by — is followed
link by link off disk rather than assumed, and the containment gate is shown refusing another real
conversation on this machine; ~~what is **still owed** is the tab opened in a browser on a live turn~~ —
**owed for one day, and closed the same day by the status at the top of this file.** See
[`delivery.md` § What a subagent did](delivery.md#what-a-subagent-did-read-off-agys-own-disk--and-the-pairing-rule-121-transcripts-overturned-2026-09-10)
and [`sdk-surface.md` § The `agy` transcript store](sdk-surface.md#the-agy-transcript-store-read-whole--measured-2026-09-10).

**Status (2026-09-10):** **the gate stopped asking who claimed a conversation and started asking the
kernel** ([AG-18](decisions.md#ag-18)). Yesterday's fix closed the main case of
[AG-R-14](risks.md#ag-r-14) by claiming a subagent's conversation as its announcement arrived, and left
three residues — two of which were the same premise wearing two faces: *identity is something somebody
writes down in advance*. A child's first call can beat the claim onto disk, and a **grandchild is never
announced at all**, so it has no claim to be late with. `agy` now runs inside a systemd user scope and
the hook reads `/proc/self/cgroup`; cgroup v2 binds every descendant irrevocably, so `env -i`, a
subshell and a `setsid` double-fork all stay inside, and the scope entry is published *before the
process exists* — there is nothing left to be late for. **The criterion was falsification, not a green
log:** `probe_agy_subagent_gate.py` re-run with `AgyGateServer.claim` stubbed to a no-op on both the
parent and the subagent still put all eight tool calls to the dialog and the deny still left the target
byte-identical, so conversation claims were inert and cgroup identity carried the load alone. Matching
is against the units this host registered, never the name's shape, so [AG-R-12](risks.md#ag-r-12)'s
isolation holds on a stronger footing than before. **The third residue closed the same day, and not in
the form this register recommended for it** — it said to treat a dead host's entry as absent, which is a
change to what the *gate answers*, and an `agy` outliving its host sits inside a scope of ours under
`--dangerously-skip-permissions`, so passing its calls through is worse than the denial being
complained about. Liveness is asked of two pids instead and only a corpse is released; the status above
has it. **What is left open is one thing and it is a per-platform
gap:** this is Linux-and-systemd, so on the macOS and Windows artefacts phase 7 publishes everything
degrades to conversation-id routing with the first two residues intact — stated in `scope.py` and in
AG-18, with the choice for those platforms (the capability-reducing deny, or the residue) deliberately
not made here. **The probe's own setup found one more defect, and it is fixed:** `install.status`
compared command strings, so one venv's `python3` and `python` read as two installs and a live gate
reported itself `stale` — which makes `AgySession` refuse to start. Only the interpreter's spelling is
forgiven now, and not by resolving both paths, which would have called two different checkouts the same
install. 4,708 tests green. See
[`delivery.md` § Identity by cgroup](delivery.md#identity-by-cgroup-not-by-claim-2026-09-10) and
[§ The pid that was written and never
read](delivery.md#the-pid-that-was-written-and-never-read-2026-09-10).

**Status (2026-09-09):** **a subagent's tool calls were never reaching the permission gate, and now
they are** ([AG-R-14](risks.md#ag-r-14)). The hook routes by conversation id and passes through
whatever nobody has claimed — the property that keeps a stranger's `agy` session out of our dialog —
and a subagent runs in a conversation of its own, so a delegation was a route around the dialog: the
user approved the *spawn*, and every call made under it ran unreviewed.
`scripts/probe_agy_subagent_gate.py` denied everything but the delegation and watched the subagent's
edit land anyway; after the fix the same run has the gate deciding the subagent's `view_file`,
`replace_file_content` and `send_message`, the deny holding, and the target file byte-identical. This
contradicts [AG-5](decisions.md#ag-5)'s stated reason for gating the spawners — the subagent inherits
the tool set, and did not inherit the gate. **Three residues are open and none is mitigated**: the
spawn-to-announce race, nested delegation announcing a grandchild to nobody, and a stale claim now
orphaning one registry entry per subagent. Found while building `subagent_rows`, which is the other
half of the day: `agy` announces a delegation with a `conversation_id` of its own, so the live strip
is fed on this transport and `subagent_tabs` split into two keys. See
[`delivery.md` § The subagent that was never gated](delivery.md#the-subagent-that-was-never-gated-2026-09-09).

**Status (2026-09-08):** **phase 10 is met, and with it every phase in this directory is closed.**
`scripts/probe_agy_consultant.py` ran two real turns on the account holder's subscription: a second
opinion that was allowed **nothing at all** — not one tool, on an agent running with 57 of them
available — and **an image, which is the first this feature has ever produced.** `generate_image` was
specified in phase 1 and has been unverifiable since, because a free-tier Gemini key reports
`limit: 0` for every image model; the subscription has an allowance, and AG-1's worked example finally
landed as a 1024×1024 JPEG.

**The first run failed, and that is what the probe was for.** The image was generated and then written
to `~/.gemini/antigravity-cli/brain/<conversation_id>/`, outside the repository, because
**`generate_image` takes no output path on either transport** — its schema declares `ImageName`,
*"Short descriptive name for the saved file"*, and the harness chooses the location. AG-16 had left
open *"which name does `agy` give that path"*; the answer is that the question was wrong.
`sdk-surface.md` had it right in its columns all along — `output_path` is listed among that tool's
**outputs** — and our code read it as an argument, which works on the SDK transport only because that
stream merges results back into `args` at `DONE` (phase 3, finding 1). So the consultant now
**collects** the image out of the conversation's own directory and copies it into the repository, the
produced extension wins over the requested one, and the prompt no longer asks the model to place the
file — an instruction that had made it reach for `run_command`, which the policy denied. The closing
run is `PASS` with `denied along the way: []`, which is that change measuring itself. 4,608 tests
green. See [`delivery.md` § Phase 10](delivery.md#phase-10--the-consultant-on-the-paid-transport-and-the-argument-that-does-not-exist-2026-09-08)
and [`sdk-surface.md` § `generate_image` takes a name, not a path](sdk-surface.md#generate_image-takes-a-name-not-a-path--measured-2026-09-08).

**Status (2026-09-07):** **phase 11's criterion is met on a fresh server**, so the only open item left
in this directory is phase 10's — two real turns of the consultant on the paid subscription.
`scripts/probe_engine_policy.py` starts **two** servers on this machine, and the first one is why the
second means anything: this machine has no `agy` binary and no Gemini key, so `mountable ==
["claude"]` was already true before any policy existed and a single-server check would have gone green
proving nothing. With the mount conditions supplied (a key in the child's environment, an executable
named `agy` on its `PATH`) the control run mounts both Antigravity engines and puts
`aic-dc-antigravity` in the Claude session's own MCP server list; the Claude-only run, same machine and
same environment, reports `mountable == ["claude"]`, refuses both `switch_engine` calls with
`engine_disabled` naming `app.json` rather than a missing binary, and the session's server list — read
from the CLI, not from our log — holds `aic-dc` and not `aic-dc-antigravity`. 18 checks green.
**Two findings came with it, both in the config layer and both about AG-17's premise, and both are now
fixed:** `app.json` was a *managed* file, so the first start after any version change silently reverted
`engines.enabled` and a Claude-only install became a two-provider install again — and because that file
is also the one our own Settings tab writes, so did every other value a user had set through it. It is
now **merged key by key** against a pristine copy of the bundle: a value the user set survives, a
default they never touched still upgrades, and a key a release adds still arrives
([`../1-foundation/configuration.md`](../1-foundation/configuration.md#appjson-is-merged-key-by-key-commitmd-is-overwritten)).
The second finding was the read-only enforcement path AG-17 recommends: it did hold the policy, but the
`OSError` aborted the whole upgrade pass, so it repeated on every start, dropped a backup each time and
never upgraded `commit.md`. Each file is now upgraded inside its own error handling and the marker is
written either way. Re-measured after both: the policy survives a version change on a fresh server,
the read-only case leaves no backup at all, 15 new tests including one named for each finding, the
suite at 4,581 green, and the 18-check probe still passing end to end. See
[`delivery.md` § Phase 11](delivery.md#phase-11--the-engine-policy-and-what-a-fresh-server-said-about-it-2026-09-07)
and its § The two findings, fixed.

**Status (2026-09-06, later still):** **the second engine can be switched off**
([AG-17](decisions.md#ag-17), [AG-R-13](risks.md#ag-r-13)). A user asked whether a workplace that is
only permitted to use Claude could disable it, and nothing in this directory could: the `agy` adapter
mounted on `shutil.which("agy")` with no configuration consulted, `engines.master` is a default rather
than a restriction, and the permission gate — the nearest thing to an off switch — is a safety
interlock that one click in Settings puts back. **The question landed one message after AG-16 widened
the exposure**: the consultant used to need a Gemini key, and now mounts on the `agy` binary, so a
Claude-only install with the CLI present acquires `second_opinion` and `generate_image` inside every
Claude turn, with source code as their intended argument. Every call still reaches the dialog (AG-5),
and *that is the point* — a control which resolves to "the human said yes" is not one an organisation
can rely on. `engines.enabled` in `app.json` is the answer, with the consultant following the engine
rather than carrying a second switch, plus a Settings toggle the user asked for and whose limits are
recorded rather than re-argued. **Built the same day** — 20 tests including the tripwire that says every
Antigravity mount point consults the policy, and a webapp card with the grid's third disposition
(app-restart, which this tab had said it did not have). 4,567 Python and 4,454 webapp tests green. **What
is not done is the live check**: a fresh server on a Claude-only `app.json`, which is the one thing that
exercises `main.py`'s mount block rather than the pieces under it.

**Status (2026-09-06, later):** **the consultant now runs over `agy` as well as the SDK**
([AG-16](decisions.md#ag-16)), which removes the one blocker this directory had been carrying as "not
a code problem" since phase 1. `generate_image` had never returned an image and no successful
consultation had been watched streaming, both because a free-tier Gemini key reports `limit: 0` for
every image model and caps agent requests at twenty a day. `agy` reaches the owner's subscription and
advertises `generate_image` among its 57 tools, so the second implementation of the consultant is the
first one that can run. Containment moves from *enabling* tools to a static allowlist on the gate,
because this transport's tool set is the binary's — and the consultation refuses to run at all
without the hook installed, since an unclaimed one would be an unreviewed agent in the repository.
Built and green (4,547 tests); **the exit criterion is `scripts/probe_agy_consultant.py`**, two real
turns on the subscription, and until that runs this is a build rather than a result. See
[`delivery.md` § AG-16](delivery.md#ag-16--the-consultant-learns-the-transport-that-can-pay-for-it-2026-09-06).

**Status (2026-09-06):** every phase is closed and **the 2026-09-05 work has now been watched
running.** A verification sitting drove a browser against a throwaway repository and confirmed four
claims that until then were only green: phase 9's own exit criterion (*always allow* on a live
`run_command`, then the same command allowed by the standing rule in a later turn, with
`broker.can_use_tool` never reached), both halves of the `acceptEdits` boundary, and the posture
selector offering only what the engine accepts. It also found two defects, both invisible to 4,485
passing tests and both visible within minutes — the always-allow tooltip wrong for the *second* time
in two days, on a fix that was correct and unreachable from its call site, and a posture change that
applied on the engine while the selector sat disabled reading the old mode, because this engine
broadcast an event name the browser has no handler for. One small build went in with it: the second
engine now feeds the shared symbol index, which it never had. See
[`delivery.md` § The verification sitting](delivery.md#the-verification-sitting-and-the-two-defects-it-cost-to-buy-2026-09-06).

**Status (2026-09-05):** Phases 0–6, 8 and 9 done or substantially done. **Phase 5 landed on
2026-09-05** — Antigravity conversations are mirrored per transport, the history browser renders
them, and a server restart resumes the previous conversation with the model's context intact,
proven across two processes on the paid subscription. **Phase 7 landed the same day**, making
`google-antigravity` an optional extra — so **every phase in this directory is now closed**. What
remains open is not a phase: phase 4's end-to-end criterion on the *SDK* transport, unmet for the
reason it always was — the free tier's daily ceiling, not the code — and three surfaces the
descriptor still marks `unbuilt`. The consultant
ships and streams into its own tab, the engine router is wired into startup, and Antigravity can be
chosen as master. **Turns have now been driven through it as master (2026-09-03)** — the permission
dialog, the diff and the step stream all work — and doing so found six defects, five of them fixed
the same day. Phase 4's criterion is still unmet: no conversation has yet run end to end *including
an approved write*, because the free tier's 20-requests-per-day ceiling was reached first.
**That ceiling is what [AG-14](decisions.md#ag-14) answers**, reversing AG-2's exclusion of `agy` and
adding phase 8 — a subprocess-driven `agy` as a second transport, and the only one that reaches the
user's paid subscription. This directory is
the plan of record for adding Google's Antigravity SDK as a second agent backend beside the existing
Claude Code engine.

[`../plan/`](../plan/) is the finished conversion that produced the current single-engine build. This
directory is a *different piece of work* and does not extend it: its decisions are `AG-n`, its risks
are `AG-R-n`, and where it needs a fact about the existing engine it cites the code rather than
restating that directory's reasoning.

## Where we are (2026-09-05)

**Every phase is closed.** Phases 0–9, with phase 5 (history and sessions) and phase 7 (packaging)
both landing on 2026-09-05. Two things remain open and neither is a phase: phase 4's criterion on the
SDK transport — a full conversation including an approved write, blocked by the free tier's daily
ceiling rather than by code, and *met* on the `agy` transport in phase 8 — and the three surfaces
`capabilities.py` still marks `unbuilt`: subagent tabs, agent-initiated questions, and the MCP server
inventory.

**Phase 5 landed on 2026-09-05** and cost about what its groundwork entry predicted: one observer
module and seven delegations, with no `SessionStore` implementation and — contrary to what this
directory said for a week — no sibling of `history.py`. A conversation is mirrored under the
engine's own conversation id, each transport into its own store root ([AG-1](decisions.md#ag-1)),
and a restart resumes it through the engine's own mechanism rather than by replaying our transcript
into a prompt. Verified across two processes against the paid subscription, and then in a browser,
which found two defects nothing else could: the router's refusal of a *different* surface rendered
as red text inside the newly-visible history panel, and a Fork button on an engine that refuses
forking. Both are the same shape — a surface newly enabled exposing an unguarded call to another —
and both are now descriptor-guarded. See
[`delivery.md` § Phase 5](delivery.md#phase-5--history-and-sessions-and-the-two-things-a-browser-found-2026-09-05).

The paragraphs below are the 2026-09-03 picture and are kept for the reasoning they record.
Phase 3's engine spike
and phase 6b's streaming consultation have both been **run against the network** and passed, and on
2026-09-03 **so has the permission gate**: a browser answered a real `edit_file` dialog against a
live Antigravity turn, the diff rendered at +5 −0 with the correct hunk, and the write landed. That
run and its six findings are in [`delivery.md` § Phase 4](delivery.md#phase-4--the-live-run-and-the-four-things-it-found-2026-09-03). The engine router is
wired into startup, the master engine is chosen per session, and the webapp hides surfaces the
running engine cannot feed. The surface of both Antigravity products was read first-hand — the
installed `google-antigravity` 0.1.15 wheel (0.1.16 since 2026-09-03), and the `agy` 1.1.22 binary (re-probed at 1.1.25). **Phase 2 was taken out of
order**, ahead of phase 1, because it was the gate everything else was contingent on and it turned
out to be cheap. The results are in [`sdk-surface.md`](sdk-surface.md); the choices they force are in
[`decisions.md`](decisions.md); what each phase actually did is in [`delivery.md`](delivery.md).

**What you can use today.** An ordinary Claude turn can call
`mcp__aic-dc-antigravity__second_opinion` and `mcp__aic-dc-antigravity__generate_image`. Ask Claude
for a second opinion and it reaches Google's model; both calls go through the permission dialog,
because they mount on their own server rather than the ungated index one. Since 6b the consultation
**streams into its own agent tab** as Google produces it, rather than sitting behind one tool card
until the answer lands. When neither transport can run the tools are absent rather than broken.

**Since [AG-16](decisions.md#ag-16) (2026-09-06) there are two ways to have them**, and the default
prefers the second: a Gemini key in `~/.config/aic-dc/gemini-api-key` *plus* the
`google-antigravity` extra, or the `agy` CLI with the permission gate installed from Settings. The
`agy` route needs no key and no wheel, and it is the only one where `generate_image` has an
allowance at all — a free-tier key reports `limit: 0` for every image model. `engines.consultant` in
`app.json` names one explicitly; `auto` takes `agy` when it can run.

Antigravity can now also be selected as **master** for a session, and that path has been driven from
the browser as of 2026-09-03 — but it is still far less exercised than the consultant. The first turn
through it found that `chat_streaming` held the browser's RPC open for the whole turn, that every
read-only call raised a dialog, and that a turn killed by a rate limit rendered nothing at all. Those
are fixed; what has not been demonstrated is one conversation running end to end *including an
approved write*, because the verification turn hit the free tier's request ceiling first.

**The free tier is slower than it looks, and that is now the main practical constraint.** Measured
2026-09-02 and confirmed by Google: a free-tier key's requests are **queued behind paid traffic
rather than refused**, so *per-minute* capacity rationing arrives as latency and never as a `429`.

**Corrected 2026-09-03: that is the per-minute story, and there is a second, harder one.** Alongside
the queueing there is a **daily** ceiling that does refuse — `quotaId:
GenerateRequestsPerDayPerProjectPerModel-FreeTier`, `quotaValue: 20`, arriving as a real `429` with
`RESOURCE_EXHAUSTED` and a `retryDelay`. Twenty agent *requests* per model per day is a handful of
turns, not a day's work: it was reached in an afternoon of phase-4 verification and then blocked the
rest of it. So the free tier fails two different ways — slowly within a minute, and flatly within a
day — and only the second announces itself. A five-token
prompt took 30.9 s then timed out at 70 s on `gemini-3.7-flash` while `gemini-3.5-flash` answered in
3.9 s. The consultant's pinned model was lowered to `gemini-3.5-flash` to keep the feature working;
a paid key should raise it back, because the point of a second opinion is a *capable* independent one.
Google's own summary of an agent on the free tier is *"practically unusable for interactive
work"* — which is the strongest of AG-12's upgrade arguments and the least visible, since
`models.list` reports authorization rather than availability and nothing else reports it at all.

Two things were outstanding here and neither was a code problem. **Image generation is funded as of
2026-09-08** — not by buying the key's tier, but by the transport: `agy` reaches the subscription and
generated one, where every Gemini image model still reports `limit: 0` on a free-tier key
([AG-12](decisions.md#ag-12) stands for the SDK route). And **a *successful*
consultation has not been watched streaming into its tab**: the tab itself was confirmed in the
browser on 2026-09-02 — it appears, labels, settles and mirrors a row into Main — but both live
attempts that day stalled provider-side, so the chunk-by-chunk rendering is verified by
`scripts/probe_consultation_tab.py` and not yet by eye.

**Probes live in `scripts/`, not here.** This directory is the plan of record and holds Markdown
only. The four live-verification spikes — `probe_edit_args.py`, `probe_consultant.py`,
`probe_session.py`, `probe_consultation_tab.py` — sit beside the project's other smoke tests, and
each phase's entry in [`delivery.md`](delivery.md) cites the one that settled it.

**`agy` was re-examined on 2026-09-03 and the exclusion was reversed — see
[AG-14](decisions.md#ag-14), which adds it as a *second transport* beside the SDK engine rather than
in place of it.** The question was reopened because the paid access is a Google AI Pro subscription
reachable only through `agy`'s OAuth, while the SDK's key refuses at 20 requests/day — so this is
"reach the account the user pays for, or do not run" rather than a preference between transports.

Both of [AG-2](decisions.md#ag-2)'s original disqualifications turned out to be about the wrong
channel. `agy` 1.1.25 has lifecycle hooks: a `PreToolUse` hook receives `TargetFile` /
`TargetContent` / `ReplacementContent` **before the write**, answers `deny` with a reason the model
reads, and can `overwrite` the arguments — the whole of AG-5's architecture, in the SDK's own field
names. The gate **fails closed** on timeout, non-zero exit, malformed JSON and missing command; the
single fail-open case is exit 0 with empty stdout, which is ours not to write.

Two further measurements closed the objections that survived those: hooks **do** fire in
bidirectional `stream-json` mode and not only under `-p`, and the hook payload's `conversationId` is
**exactly** the `init` frame's `conversation_id` — so a gate living in the user's global
`hooks.json` can be scoped to the host's own sessions and pass every other one straight through.
That last point was the blocker, because workspace-local `hooks.json` does not load headlessly in
1.1.25 and `workspacePaths` is empty in every captured payload.

**The terms clause is now live rather than moot** — AG-2 made it moot by not driving `agy` at all.
It is recorded in AG-2 and the user chose to proceed knowing it.

**One correction is recorded rather than quietly fixed.** The first pass reported the hook gate as
*failing open* on a timeout and that reached both `decisions.md` and `risks.md` before it was checked.
It was wrong: the probe's `matcher` named a single tool and the model routed around it. Re-run with
`"matcher": "*"` the write was blocked. The lesson is AG-R-11's own — assert on the file, not on the
hook having fired — and it is now recorded twice because it has been learned twice.

Eight findings determine the shape of everything below: five from the assessment and the permission
gate, one from building the router, and two from building the step pump.

**There are two Antigravitys and they are not the same program.** The Python SDK bundles and spawns
its own 119 MB Go binary; the `agy` CLI is a separate 208 MB product that shares no symbols with it.
They have separate state directories and, decisively, **separate authentication**: `agy` is
OAuth-authenticated against the owner's account, while the SDK accepts only a Gemini API key or a
Vertex project and contains no OAuth code at all. The engine cannot borrow the login that already
exists.

**`agy` looked like the better transport and is disqualified.** Its flag surface is a startlingly
close analogue of the `claude` CLI — `--continue`, `--conversation`, `--output-format stream-json`,
`--input-format stream-json`, `mcp`, `plugin`, `agents` — and its NDJSON protocol is real and typed.
Two measurements ruled it out. Headless mode **structurally cannot prompt for permission**: the three
postures are auto-deny, static allowlist, and blanket bypass. And **tool content is not on the wire**:
a `write_to_file` frame names the target path and carries neither the bytes nor a result, so no diff
can be rendered from it. (Re-measured at 1.1.22, this is narrower than first recorded — tool
*results* are present in `tool_info.output`; only file content is missing. The correction is marked
in `sdk-surface.md`. It does not change the decision: the diff is the product, and the diff is what
is absent.)

**The seam is a router, and it mounts under the existing namespace.**
`src/aic_dc/engine_router.py` is registered in place of `ClaudeCodeService` as of 2026-09-01, under
the *same* RPC name, with its 48 delegating methods **generated** from the adapter's rather than
hand-written — jrpc-oo reads a service's method list off the class, so a `__getattr__` forwarder
would have exposed nothing at all, and a hand-written list drifts silently into methods that work in
Python and 404 on the wire. It routes to one engine today and says so through `list_engines`. The
change it nearly shipped with is recorded in [`delivery.md`](delivery.md): jrpc-oo injects the
server-push call proxy onto the *registered* instance, so reading it off the service behind the
router would have dropped every streamed chunk and every permission dialog behind one warning.

The router also answers a question that looked like an open design fork and was not: a method whose
surface the running engine cannot feed is **refused, not missing**. It stays on the wire and raises
`UnsupportedOnThisEngine`, because omitting it would give the browser a transport-level "no such
method" — indistinguishable from a broken build. That is [AG-9](decisions.md#ag-9) one layer down,
and `RPC_SURFACES` derives the refusals from the descriptor rather than from a second list that could
disagree with it. The practical effect: the Antigravity adapter needs **31** of the 48 methods, not
all of them, and `build_router(adapter, engine=ANTIGRAVITY)` prints exactly which.

**The Python SDK's core is a genuinely good fit** — better than expected. Streaming deltas, mid-turn
cancel, resume by `conversation_id`, an async permission hook that receives the full tool call,
post-tool-call hooks, compaction steps, subagents with per-trajectory usage, and — the pleasant
surprise — **plain Python callables as tools**, which makes the symbol-index bridge simpler here than
it is under Claude Code. The gaps are real but bounded, and they are gaps in *reporting*, not in the
loop.

**The permission gate passed, and it raised a harder problem than the one it closed.** The hook
receives the full proposed edit — `edit_file` hands over old text, new text and a line range, so the
dialog can render a diff without even reading the file — and denying it leaves the file untouched.
That was the contingency the whole plan hung on and it is now measured rather than hoped for. But the
same probe showed the agent, refused an `edit_file`, going straight for `run_command` to make the
same change by other means: `sed -i`, then inline `python3`, unprompted, on both runs. **A dialog
that gates only the file tools shows the user a diff, records their refusal, and lets the edit
through anyway.** The permission seam is therefore *all mutating tools*, `run_command` included —
[AG-5](decisions.md#ag-5), [AG-R-11](risks.md#ag-r-11).

**What does not translate is mostly accounting.** There is no USD figure anywhere on either
Antigravity surface, and no context-window read-back at all. The turn footer, the session cost, the
`max_budget_usd` cap and the Context tab's bar have no source data. In the other direction,
Antigravity offers image generation, agent-initiated structured questions, audio and video input,
daemon commands and out-of-band triggers, none of which has a home in the current UI.

**A tool's arguments and its result are the same object, and the stream is not the hook.** Claude
sends a `tool_use` block and later a separate `tool_result`. Antigravity sends the *same* typed
sub-message twice — at `ACTIVE` with the inputs, at `DONE` with the outputs filled in beside them —
so a pump that forwards `ToolCall.args` renders a card whose "input" grows a command's entire stdout
on completion, and emits no result at all. Worse for phase 4: the step stream's `edit_file` carries
`{file_path, diff_block}` while the *hook* carries `TargetContent` + `ReplacementContent` + a line
range, and `view_file` on the stream carries no content at all. **The diff the dialog renders comes
from the hook.** Details and the full field table in
[`sdk-surface.md` § The step stream](sdk-surface.md#the-step-stream--read-in-phase-3-and-it-is-not-shaped-like-claudes).

**The SDK's own `nondestructive()` is not a write boundary.** It excludes only `run_command`,
classifying `create_file`, `edit_file` and `generate_image` as nondestructive — defensible for "will
this hurt the machine", exactly backwards for "will this change the working tree". An adapter
adopting it would enable the two tools AG-5 exists for. `options.MUTATING_TOOLS` is therefore ours,
and it gained `start_subagent` during phase 3: a subagent inherits the tool set, so a gate that stops
at the top-level trajectory is bypassed by asking a child to do the write. Same hole as AG-R-11's
`run_command`, one level down.

Read [`sdk-surface.md`](sdk-surface.md) before touching anything. Read
[`decisions.md`](decisions.md) before reading the specs; they assume it.

## The one-paragraph version

AIC⚡DC gains a second agent backend. Exactly one engine is master per session and the other is
reachable as a consultant — a one-shot call for a second opinion, or for a capability the master
lacks, of which image generation is the worked example. The second engine is
`google.antigravity.Agent` driving its bundled `localharness`, **not** the `agy` CLI. It mounts under
the *same* RPC namespace as the first, so the browser's 43 call sites across 59 files do not fork,
and it reports which surfaces it supports through a capability descriptor so the ones with no
counterpart are **hidden rather than stubbed**. The first thing built is the consultant, because it
delivers the owner's own example in the smallest increment and forces the two questions that gate
everything else — a real API key, and whether the permission hook can render a diff — to be answered
with facts.

## Why a second engine

Three reasons, in order of weight:

1. **Disjoint capability.** Google offers image generation; Anthropic does not. That is not a
   preference between models, it is a thing one engine can do and the other cannot, and the
   consultant pattern makes it reachable without either engine giving up its own strengths.

   **Delivered 2026-09-08, on the subscription rather than on a key.** `generate_image` returned a
   picture for the first time — a 1024×1024 JPEG, collected into the repository and verified there —
   through the `agy` transport ([AG-16](decisions.md#ag-16)). Getting it took one correction the
   probe existed to find: the tool takes a *name*, not a path, so the harness writes into its own
   per-conversation directory and the host has to collect the file rather than ask for it
   ([`sdk-surface.md`](sdk-surface.md#generate_image-takes-a-name-not-a-path--measured-2026-09-08)).

   **On the SDK transport it remains unfunded**, and that is unchanged: every Gemini image model
   reports `limit: 0` on the free-tier key, which is not a throttle — the plan's allowance is zero,
   and no wait changes it. The fix is not a different key: the tier is a property of the key's Cloud
   project, so enabling billing on that project moves the *same key* to a paid tier and nothing in
   `credentials.py`, the resolution order or the key file moves ([AG-12](decisions.md#ag-12)). What
   changed is that this reason no longer waits on that, because there are two transports and only one
   of them is metered.
2. **A second opinion is worth something.** Two independent agents disagreeing about a diff is
   information. One agent asked twice is not.
3. **Not being one vendor deep.** The engine layer's whole design is that AIC⚡DC renders an agent
   session rather than constructing one. That claim had never been tested against a second SDK, and
   an abstraction validated by one implementation is a naming convention.

   **Tested now, and it mostly held — with the exceptions being the valuable part.** The permission
   broker, `ReviewMode` and `commit.py` all took a second engine with no change, because their
   collaborators were already injectable. What did *not* survive contact: the RPC surface needed a
   router with generated delegates rather than a shared base class; the event vocabulary needed a
   capability descriptor to say what a second engine cannot feed; and the transcript, history and
   cost layers turned out to be shaped around the Claude CLI's message types rather than around
   "an agent session". Two of those three are now built. The third is phase 5, and it is the honest
   measure of how far the abstraction actually reached.

## What AIC⚡DC still contributes

Unchanged from the single-engine build, and the reason [AG-5](decisions.md#ag-5) treats the
permission dialog as non-negotiable rather than as a feature to port:

- **Spatial code navigation** — a Monaco diff viewer over every file the agent touches, a git-status
  file tree, an SVG editor, a TeX preview.
- **Repo intelligence as tools** — the tree-sitter symbol and document indexes, reaching Antigravity
  as plain callables ([AG-4](decisions.md#ag-4)) rather than through MCP.
- **Permission UX with a diff in it** — the thing `agy` structurally cannot support, and the reason
  it is not the engine.
- **Multi-client collaboration**, and **documents** — both engine-agnostic already.

## Phases

Each phase is independently shippable and leaves the tree working. Phase 0 is this directory.

| Phase | Scope | Exit criterion |
|---|---|---|
| **0. Assessment** ✅ | This directory. Both surfaces read first-hand; three live `agy` turns. No code changes. | `sdk-surface.md` records the verified surface with file:line citations and raw captures; `decisions.md` records the choices it forces; unknowns are stated as unknowns. |
| **1. Consultant and probe** ◑ **(live)** | Antigravity as a one-shot tool under Claude Code — `generate_image` and `second_opinion`, on their **own** MCP server rather than the ungated `aic-dc` one ([AG-5](decisions.md#ag-5)). Credential resolution reporting its source, from the environment or the stored key file ([AG-11](decisions.md#ag-11)). `src/aic_dc/antigravity/surface.py` and its gate ([AG-8](decisions.md#ag-8)). | The agent generates an image from a Claude Code turn and it lands in the repo where the file tree and viewer find it. The probe's `unclassified` bucket is empty by declaration. A sentinel write lands at its expected absolute path ([AG-R-3](risks.md#ag-r-3)). **Two of three met (2026-08-31); the image is blocked on billing, not on code — every Gemini image model is `limit: 0` on a free-tier key, which is a known and accepted cost of [AG-12](decisions.md#ag-12) rather than an open defect. AG-R-3 settled: `workspaces` is honoured.** |
| **2. Permission gate** ✅ | `scripts/probe_edit_args.py` — a `PreToolCallDecideHook` logging its `ToolCall` and denying. Run out of order, ahead of phase 1, because everything downstream is contingent on it. | **Met — go.** The hook carries full edit content and `allow=False` blocks the write. [AG-R-1](risks.md#ag-r-1) retired; [AG-R-11](risks.md#ag-r-11) raised. `trustedWorkspaces` remains unsettled and moves to phase 1. |
| **3. Engine spike** ✅ | `src/aic_dc/antigravity/{options,steps,session}.py` — session lifecycle, options assembly, and the `Step` → `Event` pump. **Not registered:** there is no engine registry to register with, and inventing one against no second caller is phase 4's problem. | `scripts/probe_session.py` sends a prompt and prints the streamed step taxonomy, failing if no tool call and result arrive. **Met, 2026-09-02.** A real `localharness` session, a `list_directory` call and its result, `PASS` on the first run. The offline half is 94 tests, and the live run found **three bugs none of them could see** — an empty `turnUsage`, a stop reason that was always blank, and (once that was fixed) an `UNSPECIFIED` that would have put a red badge on every clean turn. All three traced to one cause: `FakeConversation` answered to `stop_reason`, a name the real SDK does not have. See [`delivery.md`](delivery.md#phase-3--the-live-run-and-the-three-bugs-it-found-2026-09-02). Three earlier findings in [`sdk-surface.md` § The step stream](sdk-surface.md#the-step-stream--read-in-phase-3-and-it-is-not-shaped-like-claudes); the write seam gained `start_subagent`. |
| **4. Chat on the second engine** ◑ | The chat panel renders the Antigravity stream — text, thinking, tool cards, results. The permission dialog lands against the phase-2 mechanism. | A user holds a full working conversation, including edits, entirely through Antigravity, with every write approved through the dialog. **The gate and the adapter both landed (2026-09-01):** `permissions.py` drives the *shared* `PermissionBroker` — one ask path, one queue, one localhost rule across both engines — and `service.py` implements the 31 methods the router mounts, sharing the symbol index, `ReviewMode` and `commit.py` rather than copying them. **AG-1's per-session choice landed the same day** — `main.py` constructs both adapters, `app.json`'s `engines.master` names the one that starts, and `switch_engine` changes it mid-run; see [`delivery.md` § AG-1](delivery.md#ag-1--one-master-per-session-chosen-per-session-2026-09-01). **A live turn ran 2026-09-03 and the criterion is NOT met** — see [`delivery.md` § Phase 4](delivery.md#phase-4--the-live-run-and-the-four-things-it-found-2026-09-03). The switch, the notice, the step stream and the `edit_file` diff (+5 −0, correct hunk) all work, which settles AG-5 in the browser. Four defects, in the order they must be fixed: (1) **`chat_streaming` awaits the whole turn** where Claude's returns on acceptance, so the browser's 75s JRPC deadline renders `Error: Timed out waiting for response`, discards the rendered transcript, and the agent then edits the file anyway — a permission dialog guarantees the overrun, since the user's thinking time is inside the budget; (2) **every read-only call raises a modal** — `ALWAYS_ASK`/`GATED_BY_DEFAULT` shape the dialog's wording but nothing consults them before `broker.can_use_tool`; (3) the **read tools' `ARG_ALIASES` name fields the SDK does not send** (`AbsolutePath`, `Pattern`/`SearchDirectory`), so the dialog shows `PATH (none named)`; the mutating aliases are correct, which is why nobody noticed; (4) the hook and the step stream use **two vocabularies for one call**. **(1)–(3) fixed the same day** and verified on a second live conversation — zero dialogs for two reads, both tool cards rendered and kept, the turn settled cleanly. Fixing (2) meant connecting `denied_read_files`, which had never had a reader. **Still open:** the end-to-end criterion (a full conversation *including an approved write*) — the verification turn died on a free-tier `429` before reaching the edit — **(5) fixed the same day** — a turn killed by a rate limit rendered nothing, because `onSystemEvent` handled only `conversation_reset` and dropped every `engine_error`, including the one naming the retry delay in seconds; the three user-facing subtypes now land as durable transcript cards. Building it surfaced a **sixth**: a `{role: 'system'}` row renders under an *"Assistant"* heading, since `renderMessage` labels on `system_event` rather than on the role — so `handleUnsupportedSlash` had been putting the engine's refusals in the assistant's voice. Both are shared chat-panel defects that any engine met; only their frequency was Antigravity's. |
| **5. History and sessions** ✅ | Resume by `conversation_id`; a repo-local mirror rebuilt as a step observer rather than as a store implementation, since there is no `SessionStore` protocol to implement. **Its own store root**, so that a record written by one engine cannot be handed to the other ([AG-1](decisions.md#ag-1)). | Restarting the server resumes the previous Antigravity conversation with context intact, and the history browser renders it. **Met, 2026-09-05**, and proven twice: `scripts/probe_agy_resume.py` holds a conversation in one process, restarts into a **second process**, and the model still returns a passphrase only the resumed context holds — the assertion the mirror alone cannot make, since a transcript on disk looks identical for a resume that silently opened a blank conversation. Then the same path was driven from a browser across two fresh servers. The build is one new module (`antigravity/mirror.py`, an observer of the events both translators already emit) plus seven delegations to `claude_code.history`; **there is no `history.py` sibling** — that module takes the store as an argument and was engine-agnostic already, which is the one thing the pre-phase estimate had backwards. `Step` being flat turned out to be a fact about the *pump*, which had absorbed it in phase 3. Three store roots rather than two: `agy` and the SDK reach the same product through different harnesses and neither can resume the other's ids. The groundwork entry's contract needed one correction — `parentUuid` is droppable for a *single* entry and load-bearing for a conversation, since the reader walks back from one terminal, so a mirror written to its letter would have rendered every session as its last message. Running it found four things: **two only a browser could see** — the router's `subagent_tabs` refusal rendered as red text in every preview, and a Fork button on an engine that refuses forking (now the `session_fork` descriptor row) — one wrong number on screen (a closing usage entry counted as a message; the counters are no longer mirrored, because this engine has no per-message usage to place), and one shipped table divergence: `files_written_by` and the pump's own path-field map, merged so a browsed turn attributes the files a live one did. See [`delivery.md` § Phase 5](delivery.md#phase-5--history-and-sessions-and-the-two-things-a-browser-found-2026-09-05). |
| **6. Capability descriptor** ✅ | The descriptor of [AG-3](decisions.md#ag-3) made real, and every surface in § *What does not translate* given an entry. Per-engine hiding across the Context tab, HUD and settings. | No surface renders an empty or synthesised value for a fact its engine cannot report; no webapp branch keys off an engine name string ([AG-R-4](risks.md#ag-r-4)). **Met, 2026-09-02.** `src/aic_dc/capabilities.py` holds 14 surfaces, distinguishing `absent` (no source data, ever) from `unbuilt` (a to-do); the router publishes it, `engine-capabilities.js` answers `supports()` synchronously, and seven surfaces hide on it across the HUD, the Context tab, the settings tab and the chat panel's action bar. Cost hides at the *figure*, not the row ([AG-6](decisions.md#ag-6)). Six surfaces still have no consumer, because they have no UI on either engine yet — see [`delivery.md`](delivery.md#phase-6--the-rest-of-the-consumers-2026-09-02). **Amended 2026-09-03:** hiding twelve surfaces at once reads as a broken build rather than as a different engine, so the chat panel now names the engine that is answering and lists the surfaces it has not had built for it — keyed on `unbuilt`, never on an engine name. See [AG-9 § What hiding cost](decisions.md#ag-9--engine-specific-surfaces-are-hidden-never-stubbed). |
| **6b. The consultation as an agent tab** ◑ | [AG-13](decisions.md#ag-13). The consultant streams `Conversation.receive_steps()` through the existing `StepTranslator`, tagging every event with a minted consultation id, and emits `subagentEvent` so the tab strip picks it up. Stop wired to `Conversation.cancel()`. Cost hidden via the descriptor. | A `second_opinion` call from a Claude turn opens its own tab, fills with thinking and text as Google produces them, can be stopped mid-flight, and shows tokens with no USD figure. **No webapp change** — if one is needed, the id contract has been got wrong. **Met live 2026-09-02**: `scripts/probe_consultation_tab.py` drives a real Gemini consultation and all six contract checks pass — 13 chunks streamed progressively, each carrying the consultation id, terminal event last. No webapp file changed. **Confirmed in the browser 2026-09-02**: the dialog gates it, the tab appears, settles and mirrors a row into Main, with no webapp change. It also found a real bug — a failed consultation settled as a green `completed` — now fixed and re-verified. Outstanding: both live browser attempts timed out provider-side, so a *successful* stream has not been watched rendering; ⏹ Stop is now routed end to end (`stop_task` → `ConsultantBridge.cancel()`), and a stalled consultation reports a heartbeat every 20s and explains itself with the harness's own stderr when it gives up. |
| **8. `agy` as a second transport** ✅ | [AG-14](decisions.md#ag-14). One long-lived `agy --print="" --input-format stream-json` process per session; a `PreToolUse` hook in the user's global `hooks.json` that blocks on AIC⚡DC's dialog and returns the human's answer, scoped by `conversationId`; the step stream for the transcript and `transcript_full.jsonl` for what it omits. Reuses the shared `PermissionBroker`, the dialog, and the payload builders — the hook's argument names are the SDK's own. | A user holds a full conversation on the **paid subscription**, including an approved write, with the gate proven by a tripwire that asserts the *file* is unchanged after a deny — not that the hook fired. Plus: a second `agy` session belonging to the user runs concurrently and is **never** intercepted. **The approved write is met (2026-09-05)** — driven from a browser against a freshly started server on a throwaway repo, `replace_file_content` rendered as a write with a real `+1 −1` diff, was allowed by a click, and the edit landed on disk. The reason-carrying deny was watched steering the agent off an over-broad `find` and onto the right file — [AG-R-11](risks.md#ag-r-11) contained rather than escaping. **The isolation half is met the same day**: a second `agy` session of the user's own ran concurrently with one this host owned — 13.2s of measured overlap — and was **never intercepted**, while the gate decided 9 calls, all ours. Getting there took three failed runs, all defeated by [AG-R-3](risks.md#ag-r-3) rather than by the gate, and that exposed the real finding: `probe_agy_gate.py`'s deny tripwire had the same hole, since under write-diversion "the file is unchanged" is true whether or not the gate works, so its recorded PASS rested on an unchecked assumption. It also put AG-R-3's *stated cause* in doubt — writes diverted from inside a trusted root, and what the diverted files have in common is being newly created rather than edited. Setup is now shared in `scripts/_agy_probe_support.py`, which refuses to run outside a trusted workspace. Running it also found a shipped bug 4,317 green tests could not see: `AgyTranslator` had no `stats`, so every dialog on this transport raised `AttributeError` in the inherited `_note_permission_prompt`, losing the turn's prompt count. See [`delivery.md` § The approved write](delivery.md#phase-8--the-approved-write-and-what-running-it-found-2026-09-05). |
| **9. "Always allow" on Antigravity** ✅ | [AG-15](decisions.md#ag-15). The dialog offers `Allow once` and `Deny` only, because `suggested_rules` is hardcoded empty — correct while the reasoning was "the engine has no `updated_permissions`", and incomplete because AIC⚡DC was always going to own persistence. Derive rules with the existing `derive_suggested_rules` (its no-suggestions fallback is engine-agnostic), persist them in a store of ours, and consult them in `AntigravityPermissionGate.pre_verdict` — the seam that already keeps reads out of the modal on **both** transports. Merge the path-rule tool tables rather than keeping a second copy, or the control silently never appears for file edits. | A repeated `run_command` approved once with "always allow" raises no dialog in a later session *after a server restart*, while a different command still does — asserted by the second call never reaching `broker.can_use_tool`. Plus a widening tripwire: a rule from `rm -rf build/` must not match `rm -rf /`. **No webapp change** — `allow_always` and the rule control already exist; if one is needed, the rule shape is wrong. **Built 2026-09-05**, and that prediction was almost exactly right: one line, a `DESTINATION_FILES` label for the new destination, because the chip renders where the rule went and every existing entry names a `.claude/` file. The shape needed nothing. Matching is exact — `rm -rf build/` does not match `rm -rf /`, `git push:*` does not match `git pushover`, and a path rule is one file for one tool, since matching by *class* would let a grant made by reading a diff also permit a whole-file overwrite. `pre_verdict` consults the store **before** `ALWAYS_ASK`, or the control would have no effect on the writes it was pressed for. **Met at the seam** — 17 new tests, the call never reaches `broker.can_use_tool` — and **met in a browser on 2026-09-06**: *always allow* clicked on a live `run_command`, the rule written, and the same command in a later turn allowed by it, asserted from the log line rather than from the absence of a dialog on screen (an absent dialog is also what a turn that never got that far looks like). The sitting that closed it found the always-allow *tooltip* wrong for the second time in two days — see [§ The verification sitting](delivery.md#the-verification-sitting-and-the-two-defects-it-cost-to-buy-2026-09-06). See [`delivery.md` § Phase 9](delivery.md#phase-9--always-allow-on-antigravity-2026-09-05). **Reviewing and revoking landed the same day** ([§ Phase 9b](delivery.md#phase-9b--the-half-ag-15-shipped-without-seeing-and-revoking-2026-09-05)), because the first cut gave the user a way to grant a standing permission and no way to take it back — one click to give, a text editor to undo. Two `Settings` RPCs and a panel listing the rules with a Forget button; ids derived from what a rule *grants* rather than its position or its label, so a list refreshed between render and click cannot revoke the wrong one. It went on `Settings` and not the engine adapter because the router holds that Claude refuses nothing and Antigravity exposes nothing Claude does not — `get_agy_gate` was the precedent, for the stronger reason that a standing permission outlives the session that granted it. |
| **7. Packaging** ✅ | `google-antigravity` as an optional extra, not a base dependency — a second bundled binary on top of the ~295 MB CLI ([AG-R-10](risks.md#ag-r-10)). | A base install is a one-engine install with no broken UI, and its size has not moved. **Met, 2026-09-05**, measured against two clean venvs: `aic-dc` is **273.1 MiB** and `aic-dc[antigravity]` is 408.3 MiB, so the extra is 135.2 MiB of which `localharness` alone is 123.1 MiB. (The first cut of that table was wrong by ~9 MiB in the base column and the difference moved with it: the venv had been *run*, so `__pycache__` counted. Measure before first run.) **It is a *two*-engine base install, not one** — that is what made the extra affordable rather than a loss: the `agy` transport reaches the same product over a pipe and imports nothing from the SDK, so it mounts with no wheel. The extra buys the API-key route and, at the time, the consultant — which this row said *"has no `agy` equivalent"* and which [AG-16](decisions.md#ag-16) reversed on 2026-09-06: the CLI runs headlessly per prompt, so a base install now has a consultant too, on the account the user pays for. The size claim is unaffected; what changed is that the extra buys the API-key route and a *pinned model*, rather than the feature. **The work was not the `pyproject.toml` edit.** Every `from google.antigravity` in the package is already function-local, so a base install imported cleanly, constructed every adapter and offered the engine in the selector — the absence surfaced only as an `ImportError` on the first turn, which is exactly the "broken UI" this criterion forbids and is invisible to a suite running where the wheel exists. `surface.sdk_installed()` is now the one authority, the engine and the consultant mount on it as they already mounted on a credential, and the diagnostic names which of the two is missing — the first cut told a user with a key to go set one. Verified by running both installs; tripwires in `tests/test_antigravity_packaging.py` and in the release workflow. See [`delivery.md` § Phase 7](delivery.md#phase-7--the-sdk-becomes-an-extra-and-what-that-exposed-2026-09-05). |
| **10. The consultant on the paid transport** ✅ | [AG-16](decisions.md#ag-16). `second_opinion` and `generate_image` over `agy` as well as the SDK, behind the one `ConsultantBridge`, with `engines.consultant` naming a transport and `auto` preferring `agy`. Containment is a `StaticPolicy` on the gate rather than a restricted `enabled_tools`, because this transport's tool set is the binary's — and the consultation is refused outright without the hook installed, since an unclaimed one is an unreviewed agent in the repository. | A real `generate_image` writes a picture **inside the repository** on the subscription, verified by `stat` and containment rather than by the tool's own report (AG-R-3), with the gate's log showing `generate_image` as the only allow; and a real `second_opinion` returns prose having been allowed nothing at all, with no `streamComplete` reaching the tab. **Built 2026-09-06** — one new module, a second gate posture, a reader split out of `stream_turn`, and 32 tests; 4,547 green. **Met 2026-09-08**, on two real turns: a second opinion allowed **nothing** (`allowed []`, on an agent with 57 tools available) and an image verified inside the repository with `generate_image` the only allow — the first picture this feature has ever produced, since a free-tier key reports `limit: 0` for every image model. The one thing the offline tests structurally could not settle — which argument name `agy` gives the output path — was settled by being **falsified**: there is none, on either transport. The tool takes `ImageName`, *"Short descriptive name for the saved file"*, and the harness writes to `brain/<conversation_id>/<ImageName>_<epoch_ms>.jpg`; `output_path` is a **result** field that reads as an argument on the SDK transport only because that stream merges results into `args` at `DONE`. The first run therefore generated a real image outside the repository and the probe refused it, correctly. The consultant now collects it: located from the conversation id and the model's chosen name rather than from prose (AG-R-3), copied in, produced extension winning over the requested one, and the prompt no longer asking the model to place the file — which had made it reach for `run_command`. Closing run `PASS`, `denied along the way: []`; 4,608 tests. See [`delivery.md` § Phase 10](delivery.md#phase-10--the-consultant-on-the-paid-transport-and-the-argument-that-does-not-exist-2026-09-08) and [`delivery.md` § AG-16](delivery.md#ag-16--the-consultant-learns-the-transport-that-can-pay-for-it-2026-09-06). |
| **11. Claude-only deployments** ✅ | [AG-17](decisions.md#ag-17). `engines.enabled` in `app.json`, an allowlist defaulting to every engine, consulted by the two adapters' mount points, the consultant, the selector and `switch_engine`. `claude` cannot be removed — a typo should not leave the application with no engine. The consultant follows the engine rather than getting its own boolean, and AG-16's `engines.consultant` composes by intersection: the allowlist decides *whether*, the transport preference decides *which*. A Settings toggle as well, at the user's decision, with its limit stated in the entry: a control a user can switch off is one they can switch back on, so the file is what an organisation manages. | With `engines.enabled: ["claude"]` on a machine that has **both** the `agy` binary with its gate and a Gemini key with the wheel — the configuration where everything else would have mounted — a fresh server reports `mountable` as `["claude"]`, refuses `switch_engine` for either Antigravity engine *with a reason naming the policy rather than a missing binary*, and builds a Claude session whose MCP servers do not include `aic-dc-antigravity` — asserted against the mounted server list, never the log line. Plus the tripwire that keeps it true: a test asserting the set of Antigravity mount points is exactly the set that consults the allowlist. **Built 2026-09-06** — `ConfigManager.enabled_engines` is the one reader (asserted), both adapters and the consultant consult it, `list_engines` filters `available` and carries `enabled`, `switch_engine` answers `engine_disabled`, and the Settings card writes it with an app-restart disposition. 20 tests. **Met on a fresh server, 2026-09-07** — `scripts/probe_engine_policy.py`, 18 checks across **two** servers, because on a machine with no `agy` binary and no Gemini key `mountable == ["claude"]` is already true and a single-server check proves nothing. The control run supplies the two mount conditions (a key in the child's environment, an executable named `agy` on `PATH` — substitutes for a *mount condition*, never for a working transport, and no turn is taken through either) and mounts everything; the Claude-only run, same machine and same environment, gives all three assertions: `mountable == ["claude"]`, both switches refused with `engine_disabled` naming `app.json`, and the session's MCP server list — read from the CLI by `get_mcp_status`, not from our log — holding `aic-dc` and not `aic-dc-antigravity`. An answer with no `aic-dc` in it counts as uninterpretable rather than as a pass. The static tripwire runs from the same command. **Two instrument defects came first and the first is a finding:** the probe's scratch config dir had no `.bundled_version`, so `_run_upgrade` overwrote its `app.json` from the bundle before anything read it — which is also what a real **upgrade** does, silently reverting the policy and making a Claude-only install two-provider again ([AG-R-13](risks.md#ag-r-13)); read-only `app.json` held it, at the cost of an aborted upgrade pass repeating every start. **Both fixed the same day** — `app.json` is merged key by key against a pristine copy of the bundle, and each file upgrades inside its own error handling — with a regression test named for each finding, and the criterion re-measured through the changed config layer. See [`delivery.md` § Phase 11](delivery.md#phase-11--the-engine-policy-and-what-a-fresh-server-said-about-it-2026-09-07). |

| **12. The stop is a mechanism** ✅ | [AG-19](decisions.md#ag-19). A `PostInvocation` handler on the existing gate socket returning `terminationBehavior: "terminate"` while ⏹ is latched, so a stop ends the loop whatever the agent concludes; `PreToolUse` denial retained as the tree's protection; process kill demoted to an explicit user escalation. Measured before being specified — 4 invocations become 1, the conversation stays usable afterwards, and `SIGINT` is fatal while a respawn costs 3.7s. [AG-R-16](risks.md#ag-r-16)'s `Stop` handler ships with it, on the same registration. | A turn that ignores its refusals still ends, and a turn ended this way renders as **cancelled** rather than as a successful blank answer. The residual gap — prose inside one invocation — is documented rather than closed, and its presentational handling was **built 2026-09-12**: the view freezes at the latch, the usage keeps accumulating, `agy`'s finished prose is refused so it cannot reappear at the footer, and a `stop_acknowledged` card says the screen is final. **Built 2026-09-11** — three handlers under one hook name, the event stamped from argv rather than read off the payload, each command probed before it is written, and 84 tests. **Met the same day**, by `scripts/probe_agy_stop_terminates.py` against an isolated `--gemini_dir`: **the armed run ends in 1 invocation where the control needs 3**, on the same prompt stopped at the same point, with the *only* difference being whether the host answers `terminate` or `{}`. A stopped turn ending proves nothing on its own — a cooperative agent ends one too — so the control is the instrument, and the probe reports **inconclusive** rather than pass when the control also ends immediately. Eight checks held: the armed loop ends by `TERMINAL_CUSTOM_HOOK` and the control by `NO_TOOL_CALL`, both footers carry `cancelled`, and every call after the stop is denied on *both* runs, so the termination is a second layer rather than a replacement. The probe failed its own control first — the recorder discarded a real decision and left `was_terminated` claiming a termination it never sent. One existing claim was falsified on the way: `workspacePaths` is **populated** on all three events, not empty. See [`delivery.md` § Phase 12](delivery.md#phase-12--the-stop-becomes-a-mechanism-and-the-control-is-the-instrument-2026-09-11). |

## Unbuilt on the `agy` transport, as of 2026-09-10

**Everything below is specified and none of it is written** *(as of 2026-09-10; three have since
been built — see the note under this paragraph)*. Recorded as a list because the table
above reads as finished — phases 0–11 are ✅ or ◑ — and because the reasoning for each of these
lives with its decision rather than here, which makes the work itself easy to miss on a re-read.

**Four of the six were built on 2026-09-11** and are struck through below rather than deleted, so
that a reader who remembers the list can see which way it moved. Three went with
[`delivery.md` § Phase 12](delivery.md#phase-12--the-stop-becomes-a-mechanism-and-the-control-is-the-instrument-2026-09-11);
the usage fix went with [§ Two numbers the footer was reading wrong](delivery.md#two-numbers-the-footer-was-reading-wrong-and-one-it-was-not-reading-at-all-2026-09-11),
which also closed three field-name divergences nothing had noticed ([AG-R-17](risks.md#ag-r-17)).

**On 2026-09-12 that risk's remaining two were closed**, and both were worse than the three that
raised it: `toolResult` sent the tool's output under a key the card does not read, so **every `agy`
tool card rendered the literal string "No output."**; and both pumps sent the turn's verdict as
`stop_reason` where the browser reads `terminal_reason`. Neither Antigravity footer carries
`is_error`, so that second one was the only route either transport had to a red LED — **every
failure they could report drew a green one**. See
[§ The verdict that never reached the browser](delivery.md#the-verdict-that-never-reached-the-browser-2026-09-12).

**[AG-19](decisions.md#ag-19)'s presentational half followed on the same day.** Its mechanism shipped
on 2026-09-11 with the residual gap it had named — a prose answer runs to the end of its own
invocation — and the specification's handling for that gap, *stop updating the view*, turned out never
to have been built: the pump was told about the stop only after the frame loop, when there was
nothing left to suppress, so **a stopped prose turn streamed its whole answer and then said it had
been stopped**. The view now freezes at the latch while the meter keeps running and the stream drains
into the warm process, and a `stop_acknowledged` card says the screen is final, because a freeze
nobody announces is indistinguishable from a hang. See
[§ The stop that read like a hang](delivery.md#the-stop-that-read-like-a-hang-2026-09-12).

**Six rows joined the list on 2026-09-11.** Three came from
[§ The consultation that cost a step and a half](delivery.md#the-consultation-that-cost-a-step-and-a-half-and-one-it-moved-into-this-directory-2026-09-11).
The list therefore got longer on a day when four items left it, and that is the honest shape: the two
transport items are the *asymmetry* work rather than more of the gate work, and the third is a defect
the consultation surfaced only because its advice was checked against the tree. The fourth arrived
differently — from **building** migration step 1 rather than from discussing it, which found the same
fault one layer out on the master turn. The fifth arrived a third way again — from **consulting about
the fourth before building it**, which refuted a line already committed to that entry and surfaced a
shipped race nobody had gone looking for. The sixth arrived a fourth way again — from **consulting a
second time about the fourth, and running the probes** — which re-specified the transport row in four
places and found that it and the reconnect gate would have defeated each other. See
[§ Five probes, and the design that came back different](delivery.md#five-probes-and-the-design-that-came-back-different-2026-09-11).

**One of the six is specified and unwritten; the other five all landed on 2026-09-11 — and the build added a seventh, [AG-R-23](risks.md#ag-r-23).** The reconnect
gate was built the same day it was raised, because it is a prerequisite of the transport work rather than
a follow-up to it
([§ The gate that had to have four ways out](delivery.md#the-gate-that-had-to-have-four-ways-out-2026-09-11)),
and the sender and its eviction policy followed it the same day, which completed migration step 1
([§ The queue that had to prove it was a queue](delivery.md#the-queue-that-had-to-prove-it-was-a-queue-2026-09-11)).
Three rows raised and discharged in a day is not the usual shape; it is what happens when the
prerequisite chain is short and each link was measured before it was built. **The containment pair
followed on the same day**, in the order its own constraint required — the brain-tree derivation first,
then the private root — which makes five of the six, and leaves only
[AG-R-22](risks.md#ag-r-22)'s denial rendering from that day's additions
([§ The root that had to be the only thing that knew where anything was](delivery.md#the-root-that-had-to-be-the-only-thing-that-knew-where-anything-was-2026-09-11)).

**Three more left the list on 2026-09-12, and one arrived — the listener itself.** Migration step 4
is built and tested but reaches nothing yet, so the row was **split**: the server is struck through and
its wiring into `AgySession` is a row of its own, because a listener nothing can call closes
[AG-1](decisions.md#ag-1)'s asymmetry only on paper. The quota is ◑ rather than ✅ for a clause the
mechanism cannot express — a bearer token names a session, not which agent inside it is asking. Two of
the day's findings are worth a reader's time before they touch this code: the SDK's MCP session table
is reclaimed in **exactly one place and it is not the one that runs**, so *the tidy path is the leaking
one* ([AG-R-25](risks.md#ag-r-25)); and a cancelled `async` branch that awaits anything does nothing at
all, which is how the first cut of the stop shipped a hole its tests could not see
([AG-26](decisions.md#ag-26)). See
[§ The listener, and the two ways a cancellation can be silently absorbed](delivery.md#the-listener-and-the-two-ways-a-cancellation-can-be-silently-absorbed-2026-09-12).

**Later the same day the wiring landed, and the split row closed with it.** The listener had 26 tests,
four probes and a decision entry arguing over its cancellation semantics, and the application had never
started one — so the asymmetry was closed on paper and nowhere else. It is now closed on the wire:
`agy`, on the user's subscription, reaches Claude through this host, and the canary sentence comes back
byte for byte. The quota's ◑ is ✅ as well, its last clause having been measured buildable rather than
assumed otherwise. Two findings from the wiring are worth a reader's time: the permission dialog would
have granted **every MCP server at once** without a new match kind, because `agy` reaches all of them
through one multiplexed tool ([AG-27](decisions.md#ag-27)); and the delegate refusal it relies on is
**policy against `agy`'s own dispatcher, not a boundary** — anyone holding the bearer can omit the
`_meta` that identifies a subagent, and the three reasons that is accepted rather than fixed are in
[AG-R-26](risks.md#ag-r-26). See
[§ The consultant that was built, tested, measured, and never started](delivery.md#the-consultant-that-was-built-tested-measured-and-never-started-2026-09-12).

The consultation thread that shaped all of this **converged at round fifteen** — *"we are done, ship the
design as it stands"* — and then ran two rounds further on the one claim it would not grant, closing at
seventeen. One reversal, one conceded limit and one held objection, all recorded in
[§ The round that ended it](delivery.md#the-round-that-ended-it-and-the-one-thing-it-would-not-concede-2026-09-12).
The objection was the useful one: the 5.6-second stop latency is confounded, because the latched gate
starves the master's next tool call regardless, so `agy` would have wound up at about that time even with
a consultation still running and still spending the subscription. It is closed now by artefacts rather
than by a returned boolean — the scratch directory and the `claude` CLI child are both gone 5.8 seconds
after the stop, and the same artefacts are now a regression test that needs no `agy` at all
([AG-27](decisions.md#ag-27)). What a stop cannot do is recall a request already on the wire, which is
recorded as [AG-R-27](risks.md#ag-r-27) and bounded to one turn rather than mitigated.

**One row left on 2026-09-14, and it is the only one on this list that was a shipped defect rather than
unbuilt work** — ⏹ Stop on a consultation row reached the consultant with the row's id thrown away, so it
stopped whichever consultation had started most recently. Two of its three faults were found while
building it rather than specified: a shared cancellation flag that made a *finished* consultation report
itself stopped, and a shared connection handle that made a failing one quote a working harness's stderr.
Both are the same mistake as the slot the row named — one piece of state per consultant where the state
belongs to a consultation — which is the argument for looking at the neighbours of anything on this list
before calling it fixed. It closes migration step 3. See
[§ The stop that was aimed and then unaimed](delivery.md#the-stop-that-was-aimed-and-then-unaimed-2026-09-14).

**Two more went later the same day, and the paragraph above needs correcting: the shipped defect was
not the only one.** Rows 691 and 692 read as tidying — move the write guidance onto the vendor's own
channel, read a path off the payload instead of deriving it — and the guidance row's real content was
that the shipped channel was *already failing* in two ways nobody had written down. It arrived **once
per turn** on a transport where a turn is many invocations, so every invocation after the first ran
unguided; and it reached the **master only**, so no subagent had ever been told. The row named a third
fault, the mirror storing words as the user's that the user had not written, and that is the one that
was cosmetic. Delivery of the replacement was measured twice rather than argued: four injections at
`invocationNum [0,1,2,3]`, then a second probe mode after the model's own account of where the message
came from turned out to be wrong. Row 692's own surprise was in the neighbours again — the transcript
reader resolved its directory *twice*, once to check that an id belonged to this session and once to
read it, so two candidate directories could have approved an id against one store and returned a
transcript from the other. What is left open is [AG-R-32](risks.md#ag-r-32): two readers still derive
`roots.PRODUCT_DIR`, and both fail by reporting nothing. See
[§ The guidance that stopped pretending the user had typed it](delivery.md#the-guidance-that-stopped-pretending-the-user-had-typed-it-2026-09-14).

**A third went the same day, and it corrects that correction: the shipped defect was not the only one
either.** Row 709 was not on the list at all — it was found while checking the neighbours of row 691,
in the one place a reader would not look, a docstring that already claimed the feature worked. The
browser has pushed the open file to whichever adapter is master since phase 3, and both Antigravity
adapters **stored it and never read it**, so the file on the user's screen reached the model on one
engine of three. The interesting part is not the missing read. It is that the fix's channel had to be
argued *against* row 691, decided hours earlier: [AG-32](decisions.md#ag-32) took a message off the
prompt for three faults, and [AG-33](decisions.md#ag-33) put a different message back on it, because a
standing instruction and a turn-scoped fact have different lifetimes and the channel follows the
lifetime rather than the precedent. Where the work went was the neighbours again — `set_viewer_state`
had been written twice with **no test on either engine**, so the two copies had drifted apart in three
ways that were all harmless for exactly as long as nothing read them. Left open was
[AG-R-33](risks.md#ag-r-33): the Antigravity model has no `ui_state` to ask with, so on those transports
the turn's framing is the only report there is. See
[§ The file on the user's screen, on every engine](delivery.md#the-file-on-the-users-screen-on-every-engine-2026-09-14).

**And that residue was six times larger than it was written up as.** Measuring it the next day —
row 725's own lesson, one day old — found that `claude_code/mcp_server.py` has exactly one importer, so
**none** of the six `aic-dc` tools reached either Antigravity transport and none ever had.
[AG-34](decisions.md#ag-34) is that build, and what it cost was not the snapshot: it was the gate policy
AG-R-33 correctly predicted, plus two things it did not — the SDK derives a bare callable's schema from
its *signature*, and `deny_all()` would have refused the six custom tools after showing them to the
model. Closed as [AG-R-33](risks.md#ag-r-33); the one clause left wrong is now
[AG-R-34](risks.md#ag-r-34).

| What | Specified in | Size |
|---|---|---|
| ~~`PostInvocation` → `terminate` while ⏹ is latched~~ ✅ | [AG-19](decisions.md#ag-19) | A handler on the socket `AgyGateServer` already runs; `hook.py` gains an event argument, `install.py` a second registration |
| ~~A `Stop` handler that always permits the stop~~ ✅ | [AG-R-16](risks.md#ag-r-16) | Same registration. Also this app's defence against a third-party `Stop` hook reviving a stopped turn |
| ~~Render `terminationReason: "TERMINAL_CUSTOM_HOOK"` as cancelled~~ ✅ | [AG-19](decisions.md#ag-19) § *Two corrections* | `steps.py`. A hook-ended turn reports `status: "SUCCESS"` with empty prose and must not draw as a completed answer |
| ~~Skip usage absorption on a non-`SUCCESS` result~~ ✅ | [`sdk-surface.md` § A failed turn reports the previous turn's usage](sdk-surface.md#a-failed-turn-reports-the-previous-turns-usage--measured-2026-09-10) | One condition in `AgyTranslator._absorb_usage`. A refused turn currently reports the *previous* turn's tokens as its own |
| ~~Standing guidance via `PreInvocation` `ephemeralMessage`, re-injected every invocation~~ ✅ | [AG-32](decisions.md#ag-32), [`sdk-surface.md` § There are five lifecycle events](sdk-surface.md#there-are-five-lifecycle-events-and-this-app-wires-four) | **Built 2026-09-14.** `AgyGateServer.standing_guidance` answers the sentence on every `invocationNum`, `hook.inject_guidance` wraps it, and `chat_streaming` passes the user's text through untouched. The row named one fault and there were **three**, all of them about the channel and none about the words: the mirror stored a paragraph as the user's that the user had not written; the guidance arrived **once per turn**, where the write it guards against can happen at any invocation; and it reached the **master only**, so a subagent — which never sees the parent's prompt — was never told at all. **The frame is built in the hook rather than forwarded from the socket**, because `injectSteps` accepts `{"toolCall": …}` beside the ephemeral message: a host bug that could put its answer straight into `agy`'s step list could put a tool call there, and that call never passes the gate, which is installed for calls the *model* emits. So the socket carries prose and nothing else — a test hands back a correctly-shaped `injectSteps` and it is deliberately rejected. **Delivery was measured twice, not assumed.** A multi-step probe took 4 injections at `invocationNum [0,1,2,3]` with a nonce in the armed reply and none in the control's, which is why `standing_guidance` holds no "already sent" latch. That model then claimed the rule had arrived *appended to tool output* and not before it began — which would have meant the first tool call of every turn was unguided — so `scripts/probe_agy_pre_invocation.py` gained a `--first-invocation` mode: one invocation, no tools, and the armed reply **opened with the nonce** and quoted the rule. There is no gap, and the model's account of its own context provenance was simply wrong — [AG-16](decisions.md#ag-16)'s *a model's introspective report about its own bias is not evidence*, arriving for a different question and costing nothing because the claim was checkable. A blank-but-truthy guidance string was found injecting `{"ephemeralMessage": ""}` by its own parametrised test — a step that says nothing, from a caller who meant *no guidance*. See [§ The guidance that stopped pretending the user had typed it](delivery.md#the-guidance-that-stopped-pretending-the-user-had-typed-it-2026-09-14) |
| ~~Read `transcriptPath` from the hook payload~~ ✅ | [AG-32](decisions.md#ag-32), [AG-R-32](risks.md#ag-r-32), same § *Four details the probe did not have* | **Built 2026-09-14 with the row above**, because both are the same hook events learning to carry something. `AgyGateServer.note_paths` inverts `transcriptPath` and `artifactDirectoryPath` on **every** event rather than on tool calls only, so a turn that writes nothing but prose still answers the question; `roots.brain_dir` is **kept behind** the announced answer rather than replaced by it, since the derivation is what answers for a session this process never ran. A **per-conversation** map of announced paths was rejected: one `agy` process has one `HOME` and therefore one brain dir, and `subagents.rows` computes `path.relative_to(brain_dir)`, which a per-id path outside it would raise on. The fault the row did not contain is what most of the work went into: `get_subagent_transcript` checks containment with `descendants` and then reads with `load`, and resolving the directory *independently* in each would let a machine where both candidates exist approve an id against one store and hand back a transcript from the other. `subagents.choose_brain_dir` picks **one** directory per request and both reads use it; the test stages an impostor child in the announced store and asserts the answer comes from there. Two smaller things measured while building: the inversion must take the **nearest** enclosing match, or a conversation id that also names a parent directory resolves the brain dir too high; and the disagreement warning fires **once**, because after that it is the same fact repeating. See [§ The guidance that stopped pretending the user had typed it](delivery.md#the-guidance-that-stopped-pretending-the-user-had-typed-it-2026-09-14) |
| ~~Frame what the user is looking at on every engine, from one module~~ ✅ | [AG-33](decisions.md#ag-33), [AG-R-33](risks.md#ag-r-33) | **Built 2026-09-14, third of three that day, and the scope was wrong in one direction.** Written up as needing *"a `set_viewer_state` on `AgyService`"*; measured first, and `AgyService` already had one by inheritance, `set_viewer_state` is not in `RPC_SURFACES` so the router mounts it as a core method, and the browser's push had been arriving since phase 3. **No new RPC method and no webapp change.** The missing half was the *read*: `_viewer` was assigned by three paths across the two adapters and consulted by none, so opening a file and asking *"why is this failing?"* worked on one engine of three — [AG-1](decisions.md#ag-1)'s asymmetry, shipped, with the adapter's own docstring promising *"for turn framing"* since the day it was written. The channel is the **prompt**, decided against a naive reading of [AG-32](decisions.md#ag-32) hours earlier: of its three faults only *stored as the user's words* transfers, because a viewer is turn-scoped where guidance is standing, and re-asserting it per invocation would either repeat a stale claim as live or contradict the turn's own opening framing. New `src/aic_dc/framing.py` owns the wrapper, validator, sentences, composition and precedence; `ViewerFraming` is an alias, since it is a published name in `aic_dc.claude_code.__all__`, and `history.py` imports the tags it used to spell itself — they were in **three** places, two of them a renderer and its reader. Where the work actually went: `set_viewer_state` had been written twice with **no test on either engine**, so the copies had silently diverged — `{}` versus `None` for empty, `start_line: None` stored verbatim where Claude omitted it (one push from printing `(cursor on line None)` at the model), and no type validation at all, so `set_viewer_state(42)` stored `{"path": 42}`. And `if viewer:` meant a closed pane could not clear a stale push, so the agent stayed pointed at a file nobody was looking at. Left open: [AG-R-33](risks.md#ag-r-33), no `ui_state` for the Antigravity model to ask with. See [§ The file on the user's screen, on every engine](delivery.md#the-file-on-the-users-screen-on-every-engine-2026-09-14) |
| ~~A private config root via `HOME` — stable for the master, ephemeral per consultation~~ ✅ | [AG-21](decisions.md#ag-21) | **Built 2026-09-11.** One environment variable on the spawn, plus a seeded `hooks.json` per root, an explicit environment allowlist, and a `finally` that removes the ephemeral one. Lets the `\|\| printf '{"decision":"allow"}'` fail-open line be **deleted** rather than replaced — measured at v1.2.1, where a missing runner already fails closed. The ephemeral root is **warm-seeded** — `bin/` and `builtin/` symlinked at a seed cache this app owns: **228 KB instead of 17 MB**, and ~1 s off the cold time. Shipping it orphans 189 existing conversations for vendor-side resume — see [AG-R-21](risks.md#ag-r-21), which is a decision to accept that, not work. Building it moved three things the specification did not contain: `connect()` **installs** the gate rather than demanding it, so the Settings surface is now a status read and a repair affordance; `install.installable()` replaces a status read the consultant can no longer make; and `install.retire_global()` takes the pre-AG-21 entry out of the user's own file unasked, because this decision's benefit is false on an upgraded machine until it does. See [§ The root that had to be the only thing that knew where anything was](delivery.md#the-root-that-had-to-be-the-only-thing-that-knew-where-anything-was-2026-09-11) |
| ~~Derive the brain-tree path from the active config root instead of `Path.home()`~~ ✅ | [AG-R-18](risks.md#ag-r-18) | **Built 2026-09-11, before the row above, which is the order it required.** `locate_generated_image` already takes `brain_dir` as its first parameter, so only its callers and the `subagents.py` transcript scan change — and that is how it went. The tripwire is on the **resolved path for a given root**, and one of the three goes further than the entry asked: given no root, the translator collects nothing *and logs at `warning` naming AG-R-18*, because silence was the whole risk |
| ~~Detect a renamed control tool, instead of denying the consultant its own `finish`~~ ✅ | [AG-R-22](risks.md#ag-r-22) | **Built 2026-09-14, and the row's own question — what to do about it — is answered *report, never permit*.** The detection is not the gate seeing a name it denies, as the row assumed: it is `agy`'s **`init` frame**, which carries the whole tool inventory by name and arrives **before any prompt is sent**, so the check costs no model turn and no subscription spend and can therefore run on every consultation rather than in a probe somebody must remember to re-run. `AgySession` keeps it as `advertised_tools`; `_missing_from_binary(policy, advertised)` is `policy.allowed - advertised`, generalised over the policy so a renamed `generate_image` is diagnosed exactly as a renamed `finish` is; the fact is recorded on the translator as a **fourth list** — `unadvertised_tools`, beside `ungrounded`/`breached`/`unverified` — so the timeout message and the empty-answer message read one source and cannot disagree. **Nothing is permitted on the strength of it**, which is the row's objection honoured rather than worked around, and **no launch is refused on it**, which is measurement rather than caution: AG-R-22's own P24 arm D answered with no tool call at all, so a missing `finish` makes failure likely and not certain, and refusing would trade a diagnosable failure for a guaranteed one. **An empty inventory means *no claim*, never *no tools*** — an `init` frame with no list, from an older binary, must not make every consultation announce that everything it permits has gone missing. Measured while building: `agy` is **1.2.2** here (the specs say 1.2.0), advertises **57** tools with `finish` among them and `unclassified: []`, and has **no** tool-listing subcommand — the `init` frame is the only free oracle there is. 9 tests here and 3 on the session, run against the shipped source first: the timeout said only *"Antigravity did not answer within 2s"*. See [§ The two silences at the gate](delivery.md#the-two-silences-at-the-gate-2026-09-14) |
| Keep an ephemeral consultation root when the consultation **failed** | [AG-R-23](risks.md#ag-r-23) | One condition in `roots.ephemeral`'s `finally`, plus the path at `warning`. [AG-21](decisions.md#ag-21) deletes the root whether the consultation worked or not, so the only case where anyone wants the vendor's tree is the case where it is already gone. Found by checking what AG-21 did to `scripts/`, not by a test — the suite cannot see it, because every test that would care builds its own root and keeps it |
| ~~Render a denied tool call in the consultation tab~~ ✅ | [AG-R-22](risks.md#ag-r-22) | **Built 2026-09-12, and the row was wrong about what it was.** Specified as presentational — "the hook already reports the deny" — on the premise that nothing had been written to show it. In fact `agy` reports failures in `tool_info.error` and never in `tool_info.output`, and `AgyTranslator` read only `output`: the gate's own sentence arrived in the frame and was discarded one line from the browser, so **every denial and every tool error drew the literal "No output."** — measured on both surfaces, a consultation denied `read_url_content` and the **master engine** denied `view_file`, which the row did not cover at all. Four parts: the card renders the error; a refusal is told from a failure by the **conjunction** of "off the consultation's allowlist" and "carries `StaticPolicy.MARK`", so a hallucinated tool name or a gate that failed open and then failed on its own is never reported as containment that held; the ungrounded notice fires at the **first** refusal rather than at the `result` frame a stopped or crashed consultation never sends, scoped to the consultation's tab; and the model that asked is handed a header naming every refused tool, above an answer quoted between markers carrying a **per-call nonce** — reading order alone was forgeable, since the answer passes through verbatim. **Reworked again 2026-09-12 after a third review round**, which found the mark answering the wrong question: keyed on it, the grounding warning fired only when *this app* was what refused the call. P24 arm C measured the hole — `agy` rejected `read_url_content` against the tool's own schema in 203ms without running our hook, so an unmarked failure took a retrieval out of the answer and nothing said so. The notice now keys on the **outcome** (off the allowlist and failed, whoever stopped it) and the mark keeps only the narrower job of settling the card on our authority. The bridge header states the **no-tools posture unconditionally**, because the consultation that never tries — P24 arm D, 45 events and no tool call — is the one that answers from its weights with nothing to warn the caller; and the notice **names no tool**, since a list raised once goes stale the moment the next refused card renders. **And once more after a fourth round**, which found the mark's last job leaking the same bug: a barred call that failed *without* our mark — arm C's shape — carried an error and no terminal state, so its card kept a pending spinner under a finished consultation. The mark is now out of detection entirely; one predicate, `_is_barred`, answers both *is the call over* and *did the answer lose a retrieval* from the allowlist alone, and the mark is only the sentence a person reads on the card. The tab gained the header's unconditional posture as a `consultation_posture` row pushed before any output, toast-free because it is a standing condition rather than an event. **And a third time after a fifth round, which broke the pattern the first four had set**: every earlier hole was the app being *silent*, and these are the app being *wrong*. `failed = state == "ERROR" or stopped` asked the vendor whether a call this app knew could not run had gone well, so a release reporting a denial as `DONE` with the reason in `output` would have drawn a **green success card** and silenced the notice and the header with it; a barred call that settles now fails whatever word `agy` put on it. `_is_barred` required a name, so a tool step whose name the pump could not read was *permitted* — dropped, and a nameless call reaches the asking model as "a tool it did not name". The reviewer's "never let a barred tool succeed" is adopted with a hole cut in it: a barred tool that returns output and no error **ran**, and filing that as a refusal would hide the one event that makes the header false, so it raises `consultation_breach` and the bridge *withdraws* the posture. And a card the consultation never reported is closed by `settle_pending` — called from the bridge's tab teardown as well as the pump's footer, because a consultation never reaches that footer at all. **And a fourth time after a sixth round, which walked both edges of the hole the fifth had cut on purpose.** `breached = barred and not message and bool(output)` filed an escape *with* an error message as a refusal — telling the asking model nothing was read about material in that model's context — and filed a refusal reported in `output` *without* one as an escape, with a green card and a withdrawn assurance for a gate that had held. `StaticPolicy.MARK` is what tells them apart, in the one direction it is sound: present in either field means this app refused it, output without it means something ran, neither means this app cannot say. Its absence never reads as containment, so it can only strengthen a claim — the narrow use the two rounds that threw it out did not rule out. A breach is now `failed` like everything else the allowlist bars, because a green card for an escaped call is indefensible and the alarm above it already carries the difference. `failed` also stopped asking the vendor about a call that reported an error at all — `stopped` was barred-only, so on the master engine it reduced to `state == "ERROR"` and an error under `DONE` drew green with the reason discarded. **And the fourth category**: beside silence, falsehood and a stopped clock, the app being *certain*. A barred call that ends carrying neither the mark nor any output — rejected upstream, or killed between the request and the result — was written into the ungrounded list, so the header certified a clean policy refusal for a `SIGKILL`. There are three lists now and three sentences: refused, breached, and `unverified_tools` — *treat anything that looks retrieved as unverified rather than as absent* — with a `consultation_unverified` row on the tab, a warning rather than an error because what is missing is the certainty and not the containment. Measured live eight times (P21–P27): P25 arm E refuted the fourth round's claim that the bridge singulates (two barred tools, both named, `pending=0`), P26 arm H killed `agy` mid-call and caught the stranded spinner, P26 arm G and P27 arm I re-ran the cascade unchanged (arm I confirming the mark arrives on the live wire), and P27 arm J killed `agy` after prose so the header was composed for real: *"It reached for view_file, and ended without reporting what came back from that."* **And a fifth time after a seventh round, which found the test itself forgeable.** `StaticPolicy.MARK` is a fixed sentence written in this repository's own source, quoted in these specs and asserted in three test files — so *does the output contain the mark* is a **content** test, and the content is public. The failure it admits is the exact one the mechanism exists to catch: the gate fails open, a barred `view_file` reads `gate_server.py`, the output carries the mark because the mark is in that file, and a containment breach is filed as a denial with the alarm silent and the asking model told affirmatively that nothing was read. `StaticPolicy.stamped()` now mints `secrets.token_hex(8)` per consultation into `[ref <nonce>]` after the mark; `_run` stamps before the pump starts, `_is_our_refusal` matches the nonce alone, and an unstamped policy matches nothing and classifies every refusal `UNVERIFIED` — the honest answer, since an unauthenticated refusal *is* that state. A gate-side ledger was rejected first, on the reviewer's argument that a ledger records what the gate **ordered** and not what the engine **did**, so an engine that ignored a deny would reconcile clean. The round's second finding was the paragraph: P27 arm J's live header asserted *"nothing below was read, fetched or looked up"* and withdrew it two sentences later, so `_grounding` keeps the launch fact and drops the conclusion whenever anything is unaccounted for. The fixture had the same defect — it spelled the policy's reason, which a per-consultation nonce makes impossible to do honestly — and the fake `agy` now reads `hooks.json` from the root it was spawned against and runs the real `PreToolUse` command, so an offline refusal travels stamped policy → gate → socket → hook → wire → pump and the suite asserts a `[ref <16 hex>]` tag nothing in the test file wrote; which in turn exposed the allowed-tool test asserting an absence of notices against a consultation that had drawn no card at all. **And a sixth time after an eighth round, which broke the seventh's repair on the observation that a refusal is not a secret**: the reason exists to be *read* by the model, so a per-consultation token is published to the party it authenticates against by the first denial. A later gate failure plus any tool output quoting the conversation carries it home in `output`, and because `_is_our_refusal` runs before the output test, the escape is filed as a denial — the alarm disarmed by the gate's own words, in the one case where it matters. `Refusals` replaces the nonce: a token minted per **denial**, bound to the tool it was issued for, matched once and consumed, with the live set bounded at 64. The residue is stated rather than fixed — a *dropped* denial frame leaves one live token that an escape of the same tool could still reflect. **P28 then measured the three frames the round asked for and changed its other conclusion**: `tool_info.output` is **absent**, never empty, on a gate denial, on a schema rejection and on two tools that really ran and failed — and it is absent on a *completed* call too, so the proposed `output is not None` repair is safe and cannot close the hole it was aimed at. `state == "DONE"` with no `error` is the discriminator that works; the round's own suggestion, parser terminology, is refuted by `invalid_args` appearing verbatim in a genuine execution failure. A schema rejection is distinguishable instead by echoing **no `parameters`** and returning in 8 ms against 48–921 ms, and it reports **`DONE`** — so the invariant that a barred call which settles has failed whatever word `agy` put on it is load-bearing today, not defensive. **And a seventh time after a ninth and a tenth round, which converged and froze the design.** `output` is out of the classifier: `if output` was false for `""`, so a barred call that escaped and printed nothing was filed `UNVERIFIED` where the alarm belongs, and the proposed `output is not None` cannot fix it because `output` is *absent* rather than empty — including on a **completed** call. A barred call reaching `DONE` with **no `error` key** ran, and that is the breach test now; the key rather than the message because `agy` is Go and omits empty fields, so an error with an empty message would otherwise have read as a clean completion and manufactured an alarm out of a serialised default. **The blind spot is accepted and priced rather than closed**: a barred call that escaped and then failed in the host really executed, and is indistinguishable on the wire from one the vendor rejected before the gate — same barred tool, same terminal state, same foreign error, no token — so separating them needs the vendor-shaped heuristics every round has refused. Both stay `UNVERIFIED`, trading detection soundness for alarm precision, which costs the alarm and never the honesty, since `UNVERIFIED` already withdraws the header's conclusion. Two smaller holes went with it: a consultation that produced **no prose** handed the asking model "Antigravity returned an empty answer" while the tab showed `consultation_unverified` — the surface an agent is *blocked on* losing the containment event — and `_no_tools_or_fail` now refuses to launch under a policy permitting anything but `finish`, as a **raise rather than an `assert`**, since `assert` is stripped under `python -O`. |
| ~~One sender per client over a bounded **per-client FIFO**, so a stalled browser cannot pace a master turn~~ ✅ | [AG-R-19](risks.md#ag-r-19) | **Built 2026-09-11, completing migration step 1.** `broadcast.py` holds a `ClientSender` per client and `main`'s event callback enqueues instead of awaiting; events are notifications, so the 120 s per-event timeout task is gone with the reply nothing read. Engine bookkeeping stayed exactly where it was, as the correction required. The tripwire is on **buffer depth**, against a real deaf peer: fire-and-forget fails it at `1547187 <= 6146`. Building it found the seam one level lower than specified, restored a warning that deleting the acknowledgement had deleted, and closed a handshake-window drop nobody had reported. See [§ The queue that had to prove it was a queue](delivery.md#the-queue-that-had-to-prove-it-was-a-queue-2026-09-11) |
| ~~Evict a stalled client with an explicit close code, instead of rehydrating it~~ ✅ | [AG-23](decisions.md#ag-23) | **Built 2026-09-11 with the row above.** Close code 4001, the backlog dropped, and the webapp's existing `_scheduleReconnect` doing the rest — the evicted client comes back and re-baselines behind [AG-R-20](risks.md#ag-r-20)'s gate. The close frame goes out under a two-second `wait_for` and the transport is aborted after it, because a peer that will not read its socket will not answer a close handshake either |
| ~~Gate the socket while the reconnect snapshot is in flight~~ ✅ | [AG-R-20](risks.md#ag-r-20) | **Built 2026-09-11**, the same day it was raised, because it is the prerequisite of the row above rather than a follow-up. `app-shell/event-gate.js` holds server pushes from the snapshot request until it lands, with four ways out — a wedged gate would be a louder fault than the quiet corruption it prevents. Two of its eleven tests passed while asserting nothing until mutation found them |
| ~~An authenticated HTTP MCP listener~~ ✅ | [AG-22](decisions.md#ag-22), [AG-26](decisions.md#ag-26) | **Built 2026-09-12**, migration step 4, in `claude_code/consult_listener.py` — 33 tests, every one of them through a real MCP client against a real socket. A second listener on `127.0.0.1:0`, a `token → {repo_root, session_id}` map, a bearer gate in front of `/mcp`, and one `second_opinion` tool. Five of its properties were **measured rather than chosen** — statefulness is forced by `agy` reusing its session id across a **900-second idle gap** with zero traffic (P1) while never rebuilding a forgotten one; `ctx: Context` is stripped from the generated schema; the pre-bound socket does not leak into the `agy` child (P5); and a `notifications/cancelled` frame cancels the handler body while the original request still completes with a JSON-RPC error (P7b). What is **not** built is the wiring — the row below |
| ~~Wire the listener into `AgySession`, and write the per-spawn `mcp_config.json`~~ ✅ | [AG-22](decisions.md#ag-22), [AG-27](decisions.md#ag-27), [AG-R-25](risks.md#ag-r-25) | **Built 2026-09-12, closing [AG-1](decisions.md#ag-1)'s asymmetry** — see [AG-27](decisions.md#ag-27). `_offer_consultant` runs immediately before `AgySession` is constructed and `_retire_consultant` before it closes, so the credential's life is exactly the child's; it **fails soft**, since a second opinion is a tool and not a precondition. The allow-rule needed a new match **kind** rather than a value, because `call_mcp_tool` is a multiplexer like `run_command`: a rule keyed on the tool name would grant every tool on every server the user ever mounts from one click, so the value is the target and the dialog reads `call_mcp_tool(aic-dc-claude/second_opinion)`. Measured end to end on the real binary (P16): the canary sentence returned **verbatim** in 3.2 s with `permission_prompts=0`, the grant spending `1/2`, and the config gone from disk after shutdown; told to consult three times, `agy` made exactly three calls, reported the budget refusal verbatim and **did not retry**, ending `spent=2 attempts=2`. Building it found a fault the specification had no row for: `AgyService` constructed its `AntigravityPermissionGate` **without `config_dir`**, so standing rules went to `~/.config/aic-dc` while everything else the service owns lived where the host put it — it surfaced as a probe hung `11:31` on a dialog nobody could answer. Originally specified as: Mint at spawn and write the config into [AG-21](decisions.md#ag-21)'s private root; `begin_turn`/`end_turn` at the turn-push site, which is the only place that knows our own turn identity ([AG-R-24](risks.md#ag-r-24)); `cancel_session` from the ⏹ path so a stop reaches an in-flight consultation and not merely the master; `revoke` **and** `sweep_terminated` on subprocess exit and from `__aexit__`, because the SDK reclaims a transport in exactly one place and it is not the one that runs (AG-R-25). Until this exists the listener is reachable by nothing, so **the half of [AG-1](decisions.md#ag-1) that has never existed is still closed only on paper**. Also needs the allow-rule — `mcp(aic-dc-claude/second_opinion)`. **Three hazards found by reading the host, 2026-09-12.** *(1)* The master's root is deliberately **stable** so `--conversation` resume keeps working, so a bearer written to `<root>/.gemini/config/mcp_config.json` outlives the process at a predictable path — it must be written `0600` inside a `0700` directory (any local user can otherwise read a live token and call the tool), written **atomically and before `exec`** rather than blanked on exit, since `SIGKILL` skips exit hooks and every start must assume the file is stale. *(2)* Discovery is a **filesystem read through this app's own gate**: measured in both D1 arms, `agy` runs `list_dir` on `<root>/.gemini/antigravity-cli/mcp/<server>` and `view_file` on `<tool>.json` before it will call anything, so the gate must admit exactly that subtree read-only, by `realpath` prefix — and must **not** widen to `<root>/.gemini/`, which would hand the model `view_file` on its own bearer. Denied, this fails as *“the tool is not available”* rather than as a refused read. *(3)* `begin_turn` must **unconditionally** establish the budget for a new `turn_id`, so a missed `end_turn` can never leave a permanently spent grant; `end_turn` stays, in a `finally`, as the between-turns gate that stops a straggler consulting while `agy` sits idle |
| ~~A Claude consultant, so [AG-1](decisions.md#ag-1)'s asymmetry can close~~ ✅ | [AG-25](decisions.md#ag-25) | **Built 2026-09-12**, migration step 2, in `claude_code/consultant.py`. `claude_agent_sdk.query()` with `tools=[]` — **not** `allowed_tools=[]`, which emits no flag and gates nothing — `setting_sources=[]`, and a sterile working directory outside any repository tree. The two isolation mechanisms are independent on purpose: `setting_sources` is documented to govern settings files and `CLAUDE.md` and says nothing about the git environment block, so its suppression of that block is undocumented behaviour on one SDK version. The tripwire asserts on the **captured outbound request body**, not on the model's prose, because asking a model whether it saw a nonce uses a stochastic oracle as the assertion harness. Mutation-tested: swapping in `allowed_tools=[]` and `setting_sources=None` makes it fail with the `CLAUDE.md` nonce in the payload and 58 tools declared. Reaching it from an `agy` master is the row above; rendering it inline is still step 3 |
| ~~Honour `agy`'s cancellation notification on the MCP listener~~ ✅ | [AG-24](decisions.md#ag-24), [AG-26](decisions.md#ag-26) | **Built 2026-09-12 with the listener.** The handler never swallows `CancelledError`, so the runaway-spend failure cannot recur; the inner consultation is `ensure_future`'d and cancelled explicitly, because cancelling the handler does not touch it; and the quota is **refunded**, since a cancellation must never be answered with a success. Two traps came out of building it. The cancelled branch may **not await** — once a cancel scope has fired the next `await` re-raises before its body runs, so the first cut's cleanup silently never happened. And the obvious test method is a mirage: `read_timeout_seconds` on the client **times out locally and sends nothing on the wire**, so the test drives a raw `notifications/cancelled` frame, which is what `agy` actually sends at its 3m0s deadline | `agy` gives up at **3m0s** (measured exactly) and POSTs a cancellation the server must map onto the invocation's cancellation token. The scratch server ignored it and the tool ran to completion — which is the *same* runaway-spend failure the `run_command` design was rejected for, on the transport that replaced it. Fires on the **explicit notification only, never on a socket drop**: a loopback reset is not an intentional cancellation, and treating it as one rebuilds the sink-detachment defect already fixed here. The original request must still complete with a valid JSON-RPC error |
| ~~A per-turn consultation quota, keyed on **our** dispatched turn~~ ✅ | [AG-R-24](risks.md#ag-r-24), [AG-26](decisions.md#ag-26) | **Built 2026-09-12 in the listener**, as an atomic check-and-set under a lock **per grant** rather than per listener, so two sessions cannot serialise against each other. Keyed on our own `turn_id`, so nothing is inferred from `invocationNum` or `stepIdx` and the `(ServerName, ToolName)` match is unnecessary — the tool is ours and arrives as itself. **Two changes from the specification, both deliberate:** the budget is **two, not one**, because one consultation cannot be discussed and this app's own standing instruction is to converge over rounds; and a *separate* never-refunded attempt counter bounds retries, since a refund on failure otherwise gives an unbounded retry loop. Spending it returns **prose that tells the model to proceed**, since measured (E1) it is the prose and not the `isError` flag that decides whether `agy` retries — one tool call in each arm of a control. The "deny subagents" clause was recorded as **unbuildable** and then measured otherwise: a delegate reaches the same session id over the same bearer with the same headers, but its `params._meta` carries `antigravity.google/parent_conversation_id` and the master's does not, so a subagent is now refused before the budget check and spends neither an answer nor an attempt ([AG-26](decisions.md#ag-26)) | Every turn-boundary signal `agy` offers is misleading — `invocationNum` resets *within* a turn so keying on it fails open, and `stepIdx` never rolls back so a rollback fallback is dead code. The gate is our own in-process server inside the session that dispatched the turn, so the turn identity is ours and needs no inference. Must match on `(args.ServerName, args.ToolName)` because **every** MCP call arrives as `call_mcp_tool`; must be an atomic check-and-set, because a model can emit parallel calls in one step; and must deny subagents rather than let them spend the master's quota |
| ~~Admit `agy`'s MCP schema directory to the gate's reads by policy~~ ✅ | [AG-24](decisions.md#ag-24) § *`agy` does not name MCP tools* | **Built 2026-09-14.** Every MCP call is **two** hook events: a `view_file` of `…/antigravity-cli/mcp/<server>/<tool>.json` at one `stepIdx`, then the call at the next. `tools.py` classifies `view_file` as `read` with no path scoping, so this worked by accident — and the day a policy scopes reads, MCP discovery breaks as *"the model didn't call the tool"* rather than as a denial anyone can see. `roots.mcp_schema_dir` names the directory, `AgyGateServer` takes a `config_root`, and `decide()` admits a `view_file` resolved inside it ahead of both verdict paths. **Scoped to `antigravity-cli/mcp`, never the vendor root**, because `<root>/.gemini/config/mcp_config.json` holds the consultation listener's bearer — the hazard row 702 raised and this is where it is enforced. The path is **resolved before** the containment test, so `…/mcp/../config/mcp_config.json` does not pass, and `strict=False`, because `agy` writes these files during startup and a read can race their creation. **A consultation is given no `config_root` at all**: it is offered no MCP server, and a read granted around the static policy would falsify the header the asking model is handed with every test still green. It changes **no behaviour today**, and the row is honest about that rather than claiming a fix — today's denied-reads are repo-relative shift-clicks that cannot name a path inside the config root, so this is a tripwire for a narrowing that has not happened yet. Staged in the tests by pointing the user's own denied-reads list at the master root, which is the narrowest way to make that future real; against the shipped source the schema read comes back `deny`. Building it moved one thing: `_ensure_session` resolves the config root **before** it builds the gate server rather than after, since the server now takes it. 14 tests across four files. See [§ The two silences at the gate](delivery.md#the-two-silences-at-the-gate-2026-09-14) |
| ~~Nest a consultation's row under the tool call that spawned it~~ ✅ | [AG-28](decisions.md#ag-28), [AG-R-28](risks.md#ag-r-28) | **Built 2026-09-12**, and it is migration step 3's prerequisite rather than part of its surface: a consultation cannot be rendered *inline* until it has somewhere inline to be. An in-process MCP handler is given its own `args` dict and nothing else, so a decision-free `PreToolUse` hook — scoped to the two Antigravity tool names, returning `{}` on every path because a returned decision shadows `can_use_tool` — stages `(turn, tool, identifying-arguments) → tool_use_id` and the handler claims it back by content. `_claim` claims **only when exactly one staged entry matches**, which closes two holes at once: genuinely identical parallel calls, and a denied call whose staged id would otherwise be taken by a same-turn retry and render its live card under the call the user refused. Both fixes the review proposed for those were dead — an occurrence index *is* arrival-order pairing, and `PostToolUse` never fires for a call that never executed. `row.agent_id` stays **minted**: all three of its readers in the webapp are transcript *fetches*, and a consultation has no session on disk |
| ~~Render the consultation inline, with its posture, as the default surface~~ ✅ | [AG-29](decisions.md#ag-29), [AG-R-29](risks.md#ag-r-29) | **Built 2026-09-12.** `subagentBlocksExpanded` returns `true` for `task_type === 'consultation'` and `false` for every other subagent, because the collapse rule it breaks was written against a *delegated* turn — whose nested blocks are tool calls and whose result is a terse summary — and a consultation has no tool calls, so its stream **is** the answer. No double render: `blockExpanded` leaves the `second_opinion` card collapsed, so exactly one copy is on screen. The expansion check moved to `typeof === 'boolean'`, since against `=== true` an explicit collapse read as "unset" and the disclosure reopened itself. **The posture became container framing**, read from a severity-monotonic `agent_id` store (`noteConsultationPosture`) rather than authored from container identity — framing that could not retract would assert containment directly above the row saying it failed |
| ~~Stop creating a consultation's strip tab eagerly~~ ✅ | [AG-31](decisions.md#ag-31), [AG-R-31](risks.md#ag-r-31) | **Built 2026-09-12**, closing migration step 3. Reconciliation creates no consultation tab (`syncSubagentTab` delegates with `allowCreate = !isConsultation(row)`); the card's own name button does, through `openConsultationTab`. **Updating** an existing one is never gated, so it settles by the same `settleSubagentTab` every delegation uses rather than by a second lifecycle. One id space, `consultation:${id}`, because keying a running consultation and a finished one differently made the entity you got depend on the invisible turn boundary — the opener chooses its *source* (live `turnBlocks`, or the message the turn settled into) instead of the caller choosing a *kind*, which subsumes [AG-30](decisions.md#ag-30)'s `_projectSubagentBlocks` and its `historical:` tab. It **survives the send** and is swept only by a session change: its answer already renders inline, so the one reason to open the tab is to read it while writing the reply, and Send was destroying it exactly then. Review's prediction that a live-opened tab would orphan at turn end was refuted by probe — the mirror is the tab's own array and settling is in-memory — and this app's own plan to scope the strip ordinal per turn was refuted in turn, since a survivor would sit beside the next turn's first delegation both labelled `1`; consultations are not numbered at all |
| ~~Put the breach where a skimming reader will see it~~ ✅ | [AG-R-29](risks.md#ag-r-29) | **Built 2026-09-12.** The grounding paragraph is hoisted above the attribution when `escaped` or `unknown` is non-empty, so a surface that previews a result by its opening line leads with the withdrawal rather than with "a different model, reasoning independently — treat it as evidence". No rewording needed: it already opens *"Before the answer, from AIC⚡DC and not from the consultant"*. `reached` alone does **not** hoist, deliberately — a refusal is the gate *working*, and promoting the ordinary case leaves nothing for the one that matters. `is_error` is set on a breach only, which gives the card an `error` status and therefore an expanded body under `blockExpanded`, so a restored turn opens showing the retraction. Accepted cost: the asking model may retry, bounded by [AG-26](decisions.md#ag-26)'s per-turn quota |
| ~~Make the full streaming view a projection, not a disk read~~ ✅ | [AG-30](decisions.md#ag-30) | **Built 2026-09-12.** The row's button now goes to the tab it names instead of reporting *"that subagent is still active in the tab strip"* — which, because a consultation's tab is created eagerly and keyed by the same minted id, was not the edge case but every click. With no tab, the view is projected from the settled turn's blocks filtered to the spawning call's id, mounted in the shape `ensureFeedMessage` already gives a live subagent feed. The decision is a **server-sent fact**, `has_transcript: False`, absent meaning "has one" — not a capability check (a delegated subagent's blocks mirror by the same mechanism, so "has blocks" discriminates nothing) and not a task-type check in the view. One turn is exhaustive here because a consultation is awaited inside its tool call and cannot outlive its turn; a delegated subagent can, which is [AG-R-30](risks.md#ag-r-30). `bumpHistoricalGeneration` split out of `clearHistoricalTabs` so activating cancels an in-flight read without evicting anything |
| Repair a background subagent's head-truncated tab | [AG-R-30](risks.md#ag-r-30) | Found while building [AG-30](decisions.md#ag-30), in the path that change routes around. A background subagent's terminal event arrives in a later turn, creating a fresh tab holding only that turn's blocks; the tab is settled and non-empty, so `loadSubagentFeedIfEmpty`'s `blocks.length > 0` guard aborts the disk read and the user is shown the end of the work as though it were the whole. Head-truncation reads as complete, which is why it is worse than the tail kind. The real fix is the spec's own *Known gap* — routing each message to the translator that owns it — so it belongs to that change, not to this one |
| Give a consultation's tab a way to be closed | [AG-R-31](risks.md#ag-r-31) | Left by [AG-31](decisions.md#ag-31). A consultation's tab now survives every send and is swept only by a session change, which makes it the first tab whose lifetime the user cannot end — `tabs.js:264` records that `onTabClose` was deliberately removed because "both kinds of tab that remain sweep themselves", and that is no longer true of all three kinds. Bounded (one per consultation, and only on a click) but unthinnable. Neither obvious fix is small: restoring `onTabClose` for one kind re-opens a tab-model question, and sweeping at the `clearHistoricalTabs` cadence would close the first second opinion the moment a second is opened |
| Let a consultation asked *by* a subagent open its own tab | [AG-R-31](risks.md#ag-r-31) | Also from [AG-31](decisions.md#ag-31). `findSubagentBlocks` inherited `mirrorSubagentBlocks`'s refusal of a subagent owner, where it is correct — a mirror that read from one would re-mirror its own blocks — but a *read* cannot self-feed. Reachable: `allowed_tools` is deliberately never set and the shipped agent types carry `Tools: *`, so a Task subagent can call `second_opinion` and its card renders in that subagent's tab. Not fixed blind, because whether a delegation's disk-read feed carries the `agent_id` stamp the lookup matches on is unmeasured — if it does not, dropping the guard turns a blank tab into a blank tab |
| ~~Key the consultant's live conversation by consultation id~~ ✅ | [`blank-sheet-architecture.md`](../7-future/blank-sheet-architecture.md) step 3 | **Built 2026-09-14, closing migration step 3's last piece.** A `_Flight` per consultation on both transports, keyed by the `task_id` the bridge minted for the row, threaded through `stop_task` → `bridge.cancel` → the consultant. **The row was right about the shape and understated the damage by two.** `stop_task` already had the row's id in hand and *dropped* it, so ⏹ was aimed and then unaimed one call from its target; and the shared slot was not the only shared state. `AgyConsultant` also kept one `_cancelled` flag, read by every run, so stopping one consultation made a sibling that got its answer report *"stopped before it answered"* — the worse defect, because it destroys a paid answer rather than failing to stop one. The SDK consultant kept one `_last_connection` for the same reason, so a timing-out consultation quoted a *working* harness's stderr in its diagnosis. The id arrives as an **argument** rather than off the observer, because no sink here is load-bearing and a consultation with no browser attached must still be stoppable; a caller with no row gets a minted `local-` key, so two unnamed consultations cannot collide at one entry either. The trap is inside `_tab`, where three ids are in scope: `scope` is [AG-28](decisions.md#ag-28)'s borrowed `toolu_` that every block is stamped with, and `task_id` is the only one ⏹ ever sends. Two in flight is reachable rather than theoretical — the same `Tools: *` on shipped agent types that [AG-R-31](risks.md#ag-r-31)'s open row records from the render side. 17 tests, and the ones that can be stated in the shipped vocabulary were run against it: two harnesses and the wrong stderr quoted, and `cancel()` closing the younger process while the elder held. See [§ The stop that was aimed and then unaimed](delivery.md#the-stop-that-was-aimed-and-then-unaimed-2026-09-14) |
| ~~Take `google-antigravity` 0.1.22 through the surface gate~~ ✅ | [AG-35](decisions.md#ag-35), [AG-R-35](risks.md#ag-r-35) | **Done 2026-10-14**, from 0.1.18. Nine names triaged — `START_SUBAGENT`→`INVOKE_SUBAGENT` moved through `MUTATING_TOOLS`, `TOOL_CLASSES` and `TOOL_RESULT_FIELDS` (the old value would have reached the gate unclassified, asking as `exec`); `RUN_WORKFLOW`, `compaction_config`, `inline_skills`, `tool_output_truncation_config`, `mcp_max_output_bytes` pending; `SCHEDULE`, `AutoPolicy`, `auto` declined. **The change that mattered moved no name**: `read_only()` dropped `list_directory`/`search_directory`/`find_file` as deprecated and gained `schedule`, and this engine borrows `read_only()`. Both corrected in named tables, `DEPRECATED_READ_TOOLS` added and `UNHOSTED_TOOLS` subtracted. See [`sdk-surface.md` § *The second drift*](sdk-surface.md#the-second-drift--0122-2026-10-14) |
| Snapshot the SDK's tool-set classmethods in the surface report | [AG-R-35](risks.md#ag-r-35) | `read_only()`, `nondestructive()`, `deprecated()`, `default()` are judgements this engine borrows, and the gate never calls them, so 0.1.22 changed what a session could do with the suite green. Fail on a changed value set the way the report fails on a new name. Two tests pin today's two facts in the meantime |
| ~~Serve the six `aic-dc` repo tools on both Antigravity transports~~ ✅ | [AG-34](decisions.md#ag-34), [AG-R-33](risks.md#ag-r-33), [AG-R-34](risks.md#ag-r-34) | **Built 2026-09-15, and the row it came from named one tool of six.** [AG-R-33](risks.md#ag-r-33) asked for a `ui_state`; `grep -rl` on the bridge's importers returned exactly one file, so `symbol_map`, `file_symbols`, `find_references`, `doc_outline` and `review_state` were absent by the same mechanism and had been the whole time — and **two records said otherwise**, `README.md`'s engine-agnostic bullet and `surface.PENDING_CONFIG["mcp_servers"]`, which described [AG-4](decisions.md#ag-4)'s channel as though something fed it. Nothing did, for eleven days; `options.py:240` accepted a `tools` argument no caller ever passed, which is worse than an absent field because the absent one fails at the call site. One spec table (`index_tools.SPECS`), three packagings: `@tool` on Claude, `ToolWithSchema` callables on the SDK transport, a second MCP server on the `agy` listener — a subprocess cannot be handed a callable. **The SDK path had to be measured, not assumed**: a bare callable's declaration comes from its *signature*, and all six handlers share `**arguments`, so the obvious build advertises six tools with one empty schema between them; `ToolWithSchema` is the one branch taking a schema verbatim, where `__name__` is the name and **`__doc__` is the description** — there is no description argument anywhere on that path — and `normalize_schema` was measured returning all six of ours byte-unchanged, which is what makes the three transports *identical* rather than equivalent. **The trap that would have shipped**: `policies=[deny_all(), *allows]` names `BuiltinTools` members only, so the six would have been declared to the model and then refused, in the Go harness, with nothing in Python to show it — a wasted turn that reads as the tool being broken. Two narrowings rather than one, because `agy` carries the call as `call_mcp_tool` with a server name (`is_index_read` checks the pair) while the SDK transport has no server, so the gate is told which **bare names this session registered** — deliberately not defaulted to `TOOL_NAMES`, since on `agy` a bare `symbol_map` would be the binary's tool sharing our spelling. First in `pre_verdict`, before the class table and `ALWAYS_ASK`, or it would never fire at all. Where the work actually went: `_offer_consultant` started the listener **only when a Claude CLI existed**, so the obvious build would have given repo intelligence to precisely the installs that already had Claude and left an `agy`-only user — the likeliest subscription shape — with neither. 41 tests written against the shipped source and all 41 failing, the listener's over the socket rather than in-process, because the defect was a tool that existed in Python and did not exist to a model. Left open: [AG-R-34](risks.md#ag-r-34), `ui_state`'s description promising *"files ticked in the picker"* that no snapshot has ever carried — moved verbatim so the extraction stayed provably byte-exact, and **closed the next morning with the entry corrected on the way**: told plainly that you cannot tick files in the picker, the fault is not a snapshot omitting a field but a promise about a control CC-21 removed, so the cost is a model asking the user to tick some rather than reading an empty selection. The reusable half is that pinning prose as a literal could not have caught it — every other check in `test_index_tools.py` asks whether the description is *unchanged*, and it was: unchanged and wrong from the day it was written. See [§ Six tools that existed in Python and did not exist to a model](delivery.md#six-tools-that-existed-in-python-and-did-not-exist-to-a-model-2026-09-15) |
| ~~Measure an Argon consultation, then replace its wall clock with an inactivity watchdog~~ ✅ (watchdog) | [AG-R-15](risks.md#ag-r-15), [AG-R-36](risks.md#ag-r-36) | **Watchdog built 2026-10-26, without waiting for the measurement.** The planned order was to measure first, because a short silence bound would kill a model that thinks silently. Keeping each model's old figure (180 s, or 1200 s for `argon`) as the **silence** bound removes that risk: it is never stricter than the wall clock it replaces, whatever `agy` does while a model thinks. Every frame now restarts it, and `CONSULTATION_CEILING_SECONDS = 3600` bounds the whole against antigravity-cli #594's silent-retry burn, raised to the silence bound when a configured one is longer. The timeout message now says which bound fired: no answer, quiet after N frames, or still working at the ceiling. Every failure carries `_FrameClock`'s summary, not only a timeout, and the tab heartbeat says "last activity Ns ago". The trigger was AG-R-36's consultation, which was still streaming at 19 min, 57 s inside the old wall clock. **Still open, small:** read a real Argon-high run's frame summary. If `agy` sends frames while Argon thinks, the 1200 s silence bound can come down a long way. Also open and small: a Settings control for the timeout key (`app.json`-only today). **Closed, with the reason:** running until the user cancels, because a hung backend nobody is watching would spend the weekly quota while the asking turn stays blocked. **Not ported, deliberately:** the SDK transport (`antigravity/consultant.py`) keeps its 120 s wall clock. It is reachable only with `engines.consultant: "sdk"` or as the fallback when `agy` is unusable, and no consultation has failed there. Port the watchdog if one does. Bigger, and not started: running long consultations in the background |
| ~~Read `agy` frames and hook payloads longer than 64 KiB~~ ✅ | [AG-R-36](risks.md#ag-r-36) | **Done 2026-10-26.** A 19-minute Argon consultation failed with *"Separator is found, but chunk is longer than limit"*, which is asyncio's default 64 KiB line limit. The `result` frame repeats the whole reply in one line, so a long reply overflows on the frame that closes the turn, after the text has streamed. The gate server's socket had the same limit and refused any hook call over 64 KiB, such as a large `write_to_file`, before the dialog. Both are now 64 MiB, each with a test that failed first. The consultation tab's answer card now carries the main card's outcome badge, so a streamed-then-failed reply no longer looks finished. **Also a datum for AG-R-15:** if it was the `result` frame, Argon finished 57 s inside its 1200 s bound |
| ~~Keep a failed text consultation's root~~ ✅ | [AG-R-36](risks.md#ag-r-36) | **Done 2026-10-26.** The text path now passes `keep_on_error=True`, as the image path does, so a failed consultation leaves `agy`'s own record of the reply on disk instead of only the tab, which is lost on reload. An empty answer counts as a failure here: it is checked inside the root's block. The failure message names the kept path and says it lasts until the next start, when `sweep_consultations` removes it. Tests cover a timeout and an empty answer (both kept, and both failed first) and an answer (removed) |
| ~~Make images through `agy` 1.5.29's `image-generator` subagent~~ ✅ | [AG-R-37](risks.md#ag-r-37) | **Done 2026-12-11.** 1.5.29 hands image requests to a built-in subagent, and `IMAGE_POLICY` refused the `invoke_subagent` call, so every image consultation failed with *"generated no image file"*. Behind that was a second fault: the child's `generate_image` call never reaches the parent's stream, so even an allowed delegation would have reported no image. The policy now allows `invoke_subagent` for `TypeName: image-generator` only, in both argument shapes `agy` has written. The consultant reads the call and its result from the child's transcript, and collects the picture from the parent's directory, where three live runs showed it lands. End-to-end tests cover success, failure and a retry, and all three failed with the reader switched off. **Verified live** the same day. The first verification failed, but the cause was [AG-R-38](risks.md#ag-r-38)'s sweep deleting the live root, not the fix. Two later runs collected the picture |
| ~~Stop the consultation sweep deleting live roots~~ ✅ | [AG-R-38](risks.md#ag-r-38) | **Done 2026-12-11.** `sweep_consultations` deleted every consultation root it found, on the belief that a root this process had not opened was litter. Another live app process's root is not litter. The test suite did this to the developer's real directory before every test that built a consultant with no `config_dir`. A starting app did it to every other app's in-flight consultation. Measured: `agy` recreates the directories and carries on with no hooks file, so with no gate. A child's `send_message` went through unseen. Each root now carries an `flock` its owner holds, and the sweep removes only roots whose lock it can take. Roots with no lock file are removed after a day. `tests/conftest.py` keeps the suite out of the real roots directory. Tests include a `SIGKILL`ed holder, and a live run with a second process sweeping mid-consultation collected its picture |
| Stop a consultation whose hooks file disappears | [AG-R-38](risks.md#ag-r-38) | `agy` runs ungated once its root's `hooks.json` is gone. That was measured, and it is the vendor's behaviour. AG-R-38 removed the one known deleter in this app. A user's `rm -rf`, or anything else that deletes a live root, still turns the gate off for the rest of that run. Cheap to close on our side: check the hooks file in the consultation's frame loop and stop the session if it has gone. **Not built**, because nothing is known to trigger it now |
| Collect a delegated image in the engine | [AG-R-37](risks.md#ag-r-37) | `AgyTranslator._collect_image` fires on a `generate_image` step on the engine's own stream. Under 1.5.29 that step is in the `image-generator` child's transcript instead, so an engine turn that makes an image probably copies nothing into the repository. **Inferred from the consultant's measurement, not observed on an engine session**, so the first step is to watch one. If it holds, the consultant's `_delegated_image_call` is the reader to share, with the engine's `min_mtime` guard in place of `allow_newest` |
| Read 1.5.29's subagent records in the subagent tab | [AG-R-37](risks.md#ag-r-37), [AG-R-39](risks.md#ag-r-39) | Two mismatches against 1.5.29 transcripts, found while fixing the image path and **not checked in the UI**. `subagents._spawn_arguments` reads only the `Subagents` list, so it misses the flat `{"Prompt", "Role", "TypeName"}` spawn and will not list that delegation from a transcript. And the module says there is no `ERROR` status, but 1.5.29 writes a failed or refused call as `GENERIC` with `status: "ERROR"` and an `error` string, which `_Turn.absorb_result` renders as a completed card **Partly superseded 2026-12-12:** a *consultation's* subagent has no transcript to read, because its root is deleted with the consultation, so its rows now say `has_transcript: false` ([AG-R-39](risks.md#ag-r-39)). The two mismatches still apply to an engine session's subagents |
| ~~Show a generated image in the app~~ ✅ | [AG-R-39](risks.md#ag-r-39) | **Done 2026-12-12.** One 1.5.29 delegation drew two tabs, both *"no readable transcript"*, and nothing showed the picture. Rows are now keyed by their step slot, and a consultation's rows say they have no transcript. The collected image is pushed back as a card in the subagent's tab, and a tool card draws a thumbnail for each image it wrote. **Seen on screen 10:58**: one tab, the card, the 160 px thumbnail. That check found the file tree missing the new image, so the bridge now pushes `filesModified` after a collected image. **Seen working 11:24**: the tree listed the new file with no refresh, and hovering the collapsed row showed the picture |
| Settle a delegation when its child finishes, not when it is dispatched | [AG-R-39](risks.md#ag-r-39) | On 1.5.29 the `invoke_subagent` step reports DONE 70 ms after ACTIVE, about 30 s before the child's work ends, so the row turns green early. The parent's stream carries no completion for the child. Its transcript does, while the root exists, so a poll of it is one route |
| Thumbnail the main chat's `generate_image` card | [AG-R-39](risks.md#ag-r-39) | The MCP card gets `files_modified` from `files_written_by`, which does not know `mcp__aic-dc-antigravity__generate_image`. The input holds only the requested name, and the produced extension may differ, so the path has to come from the result |
| ~~Open a raster image from its file chip~~ ✅ | [AG-R-39](risks.md#ag-r-39) | **Done 2026-12-13**, asked for by the user from the file tree's side: *"if I click on an image file in the picker then it shows up for viewing."* `viewerForPath` now sends PNG, JPEG, GIF and WebP to a third, read-only viewer (`aic-image-viewer`), so a chip, a chat mention and a file-tree row all open the picture. The picture is fitted to the pane, with a click for actual size and a checkerboard under transparent areas. It reloads on `files-modified`. The read is `Repo.get_file_base64`, which the thumbnails already use, so the backend is unchanged. The shell's lookups went through a name ↔ tag map rather than gaining a third branch each. 30 new tests, and the two shell tests were checked to fail without their fix. Checked in a real browser with a faked RPC. **Not yet driven through the full app with a real backend.** Two picker affordances still treat an image as unreadable binary, the context menu's panel load and the row tooltip, and are queued as [`next.md` § C15](../next.md). See [`image-viewer.md`](../5-webapp/image-viewer.md) |
| Refuse to overwrite on image collection | [AG-R-39](risks.md#ag-r-39) | The consultant's `_collect` copies over an existing file with `shutil.copy2`. The engine's `_collect_image` does not. A second image with the same name silently replaces the first |
| ~~Let `agy` 1.6.4 and later find the saved login in a private root~~ ✅ | [AG-R-40](risks.md#ag-r-40) | **Done 2026-12-31.** `agy` reads the keyring login only when `.gemini/antigravity-unified-session` exists in its `HOME`, so every session and consultation in a private root exited before `init`. `roots.prepare` now creates the file when the user's own `~/.gemini` has it. The error gives the exit code and `agy`'s own reason, and says when sign-in failed. Checked live on 1.6.6: a master turn, a second opinion and an image |
| ~~Choose a new built-in consultation model~~ ✅ | [AG-R-40](risks.md#ag-r-40) | **Done 2026-12-31.** `agy` 1.6.6 refuses `gemini-3.8-flash-high`, the old `consultant.DEFAULT_MODEL`, so consultations failed on installs with no `engines.consultant_model`. The default is now `gemini-4-hydrogen-high`, the user's choice. Checked live on a fresh config folder: a second opinion answered. The 180 s silence bound was measured on the old model and is unchanged |

One thing deliberately **not** on this list, so that a future reader does not re-open it:
**consultation continuity** ([AG-16](decisions.md#ag-16) § *The answer, after asking Antigravity*) —
one-shot is now a decision rather than an inheritance, and `agy`'s silent context compaction is the
measurement that settles it. **A private config root for the gate** used to be the second
([AG-18](decisions.md#ag-18) § *The private config root, re-raised and re-rejected*) and is no longer:
the `--gemini_dir` variant is still wrong for the reason recorded there — a hook that exists only for
processes carrying a flag does not fire for the ones that escape — but that reason is specific to
argv, and [AG-20](decisions.md#ag-20) measures a **mount-namespace** variant that carries nothing on
the command line and contains all four escapes. Re-opened — and then, on 2026-09-11, settled a third
way and put on the list above: [AG-21](decisions.md#ag-21) measures that the vendor reads its whole
config tree from `HOME`, so the root moves with one environment variable and needs neither a flag nor
a namespace. **What that retires is the mechanism, not the goal** — AG-20's `bwrap` reasoning stands
as the record of why a cheaper answer was worth looking for, and its four escapes are still the test
any candidate has to pass.


## Ordering constraints that are not obvious

- **The permission gate before the engine, not after.** Phase 2 is a gate rather than a task, and it
  is placed before phase 3 because it is nearly free to run and because the answer changes whether
  Antigravity can be master at all for write operations. Discovering it while building the dialog in
  phase 4 means an engine adapter written against an assumption.
- **The probe before the engine.** The SDK is 0.1.x and alpha. Writing the adapter first means
  writing it against a snapshot that has already moved, which is the failure the equivalent Claude
  probe exists to close.
- **The consultant before anything.** It is the only phase that delivers user-visible value before
  the second-engine decision is committed to, and it forces the credential question to be answered
  with a real bill. What survives into phase 3 is narrow and known: config construction, credential
  resolution, the probe. [AG-R-9](risks.md#ag-r-9) is the boundary it must not cross.
- **Phase 6b after the descriptor, not before it.** The consultation tab is the descriptor's first
  real consumer: it must hide its cost panel because [AG-6](decisions.md#ag-6) says this engine
  reports no USD, and doing that by an engine-name check in the webapp is precisely what
  [AG-R-4](risks.md#ag-r-4) forbids. Built before the descriptor was readable from the browser, it
  would have grown exactly that branch.

- **Two tracks, and the rule for crossing between them.** This list and
  [`../7-future/blank-sheet-architecture.md` § Migration order](../7-future/blank-sheet-architecture.md#migration-order)
  are ordered independently, and nothing said how they interleave until now. The rule: **a migration step
  that is half-built outranks anything on this list**, because the migration order's whole premise is that
  each step is provable before the next depends on it, and a half-built step is provable of nothing. That
  puts [AG-R-19](risks.md#ag-r-19) — with [AG-R-20](risks.md#ag-r-20) in front of it — ahead of
  [AG-R-18](risks.md#ag-r-18) and [AG-21](decisions.md#ag-21), which are otherwise the next pair.
  **Both were discharged on 2026-09-11, in that order, and migration step 1 is complete.** The rule has
  therefore stopped applying: nothing is half-built, so [AG-R-18](risks.md#ag-r-18) and
  [AG-21](decisions.md#ag-21) became the next pair again — **and were built the same day, also in that
  order.** With both tracks clear, the next thing was
  [R-14](../plan/risks.md#r-14--two-refreshes-race-for-one-single-use-refresh-token)'s lock, which
  [AG-22](decisions.md#ag-22) needs in front of it — **built 2026-09-11**, which leaves
  [AG-22](decisions.md#ag-22) itself with nothing ahead of it.
- **Both prerequisite pairs go together or not at all.** [AG-R-18](risks.md#ag-r-18) before
  [AG-21](decisions.md#ag-21), and [AG-R-20](risks.md#ag-r-20) before [AG-R-19](risks.md#ag-r-19)'s
  overflow policy. In both cases the second item silently breaks something the first item protects, and in
  both cases the prerequisite was found by consulting about a *different* question — which is the argument
  for consulting before building rather than after. **Both pairs are discharged**, each in its stated
  order: the reconnect gate before the sender, and the brain-tree derivation before the private root.
  The second ordering paid for itself immediately — the `config_root` argument that AG-R-18 adds is the
  thing AG-21's spawn then has to pass, so reversing them would have meant writing the spawn twice.

- **The capability descriptor late, but specified early.** It cannot be built until there are two
  engines to describe, but every phase from 3 onward must record which surfaces it could not serve —
  otherwise phase 6 is an archaeology exercise. **Discharged on 2026-09-01**, immediately after
  phases 3 and 4 produced the list: `src/aic_dc/capabilities.py` holds it, and its `unbuilt` bucket
  is the to-do list as data rather than as memory.

## Reading order for this directory

1. [`decisions.md`](decisions.md) — the binding choices, each with its rationale. Read this first.
2. [`sdk-surface.md`](sdk-surface.md) — the verified surface of both Antigravity products, the raw
   protocol captures, what does not translate in either direction, and
   [§ The probe](sdk-surface.md#the-probe): the gate that keeps the inventory honest as an alpha
   package moves.
3. [`risks.md`](risks.md) — the register, with mitigations and the tripwires that say a risk has
   fired.
4. [`delivery.md`](delivery.md) — one entry per phase, written when its exit criterion is met, plus
   an entry for each piece of work that was not phase-shaped. Newest last, so the tail is the
   current picture.
