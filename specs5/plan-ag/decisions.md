# Antigravity Decisions

Binding choices for adding Google's Antigravity as a second agent backend. Each has an ID (`AG-n`),
the decision, and why. Specs written for this work assume every decision here.

Decisions marked **(user)** were made by the project owner directly and are not open for
re-litigation during implementation.

Where a decision here rests on a measurement, the measurement is in
[`sdk-surface.md`](sdk-surface.md) and this file points at it rather than restating it.

---

<a id="ag-1"></a>

## AG-1 — Two engines, one master per session **(user)**

AIC⚡DC gains a second agent backend. Exactly **one engine is master at a time**, chosen per session;
the other is reachable as a *consultant* — a one-shot call for a second opinion or for a capability
the master lacks. Both directions must work: Claude-as-master consulting Antigravity, and
Antigravity-as-master consulting Claude.

**Why it matters:** the two engines have genuinely disjoint capabilities. Google offers image
generation, which Anthropic does not; Claude Code offers a mature permission and transcript surface
that Antigravity at 0.1.x does not. The point of hosting both is to use each for what it is good at,
not to average them.

**Consequence:** every surface downstream of the engine — chat rendering, the Context tab, the HUD,
history, settings — must tolerate two shapes. That cost is real and is accepted deliberately; it is
the price of the capability, not an oversight. [AG-9](#ag-9) is what keeps it from being paid twice.

**What this does *not* authorise:** both engines live in one session, editing one working tree
concurrently. See [`risks.md` AG-R-7](risks.md#ag-r-7) — that is a different feature with an
architectural blocker, and nothing here should be built in a way that assumes it is coming.

### What "per session" turned out to mean (2026-09-01)

Built, and the question the wording left open had to be answered: a *session* here is the server's
one conversation, not a browser tab. `new_session`'s own docstring says so — it "discards the context
every client is looking at" — so the master is a property of that conversation, and every window
agrees about it or none do.

**A switch is therefore a session boundary, and that is forced rather than chosen.** The two engines'
transcripts do not translate ([`sdk-surface.md` § What does not
translate](sdk-surface.md#what-does-not-translate): no `SessionStore` counterpart, an opaque
`save_dir`, and a flat `Step` where the CLI has nested content blocks), so no version of a switch
carries the current conversation across. The outgoing engine is stopped and the incoming one starts
blank. Nothing is deleted — each engine keeps its own mirror, and the conversation left behind stays
loadable.

The call that does it is `switch_engine`, one of the three the router owns rather than delegates
([AG-3](#ag-3)) — because which engine is master is a fact about the router, not something an engine
can answer about itself.

**Switching models is a different thing entirely, and stays one.** `set_model` changes the model
mid-session with the transcript intact, because within one engine the CLI rebuilds its own context.
The model is not a history boundary; the engine is. Anything that ends up treating the two the same
way has misread this.

**The consequence for phase 5:** a session record does not say which engine wrote it, and
`resume_session` hands a transcript to whatever engine is master. Unreachable today — both history
surfaces are refused on Antigravity — but live the moment the second mirror exists. The mirror should
therefore get **its own store root**, so a foreign record is unreachable by construction rather than
by a check somebody has to remember to write.

---

<a id="ag-2"></a>

## AG-2 — The Python SDK is the engine; `agy` is not

> **Reversed in part on 2026-09-03 by [AG-14](#ag-14).** The SDK remains *an* engine and the one with
> an enforcing gate. What is no longer true is the exclusion: `agy` ships alongside it as a second
> transport, because it is the only route to the user's paid subscription and every objection below
> has now been answered by measurement. Read this decision for the reasoning that held for four days
> and for the two amendments that dismantled it; read AG-14 for what is being built.


`google.antigravity` driving the bundled `localharness` binary is the Antigravity engine. The `agy`
CLI is **not** an engine candidate, notwithstanding that its flag surface is a much closer analogue of
the `claude` CLI and that it is already authenticated.

**Why it matters:** two measurements disqualify it, both recorded in
[`sdk-surface.md` § Why `agy` is nonetheless not the engine](sdk-surface.md#why-agy-is-nonetheless-not-the-engine).

1. **No permission channel.** Headless mode structurally cannot prompt; the three available postures
   are auto-deny, static allowlist, and blanket bypass. The permission dialog has nowhere to attach,
   and the dialog is the feature. Re-measured on 1.1.22 and now *worse*: a denial is not even
   representable in the stream — the step goes `DONE` with no `error`, the run reports `CANCELED`
   with exit 0, and only stderr says why.
2. **No tool *content* on the wire.** A `write_to_file` frame names `TargetFile` and carries neither
   the bytes nor a result, and `view_file` returns `"2 lines, 18 bytes"` rather than the file. A diff
   cannot be rendered from either.

   **Correction, 2026-08-30.** This reason was originally written as "no tool results *or* content",
   and that was too broad. `tool_info.output` **does** exist — `run_command` returns its full stdout.
   Only file content is missing. The decision is unchanged, because the diff viewer is the product
   and the diff is what is absent; but the overbroad version was falsifiable in thirty seconds and
   would have cast doubt on a sound conclusion. Captures in
   [`sdk-surface.md`](sdk-surface.md#why-agy-is-nonetheless-not-the-engine).

**Reinforced by measurement, 2026-08-30.** The SDK side of this comparison is no longer an
assumption: a `PreToolCallDecideHook` receives `TargetContent` + `ReplacementContent` + a line range
for `edit_file`, and `CodeContent` for `create_file`. The capability `agy` lacks is one the SDK
demonstrably has. See [`sdk-surface.md` § The permission gate](sdk-surface.md#the-permission-gate--measured-and-it-passes).

### Amended 2026-09-03 — both original reasons are obsolete, and the decision is now a cost question

**Reopened deliberately**, because the paid Antigravity access is a Google AI Pro subscription
reachable only through `agy`'s OAuth, while the SDK path is a metered Gemini API key that refuses at
**20 requests per model per day** (§ *The free tier refuses 20 requests a day* in
[`delivery.md`](delivery.md)). That makes "can `agy` be the engine?" worth re-measuring rather than
settled, and the answer moved.

**Both disqualifying measurements above were about channels that are not the hook.** `agy` 1.1.25
supports lifecycle hooks; reason 1 measured the `--permission-mode` postures and reason 2 measured
the `stream-json` output. Measured on 2026-09-03 by installing a `PreToolUse` hook and capturing its
stdin:

- **Reason 1 is obsolete.** `PreToolUse` returns `allow` / `deny` / `ask` / `force_ask`, a `reason`
  *"shown to the user/agent"*, and **`overwrite`** — merged into the tool call's arguments before it
  runs, which is `modified_args` under another name. `ask` auto-denies headlessly and is useless to
  us, but an adapter would never return it: the hook blocks, calls AIC⚡DC, and returns the human's
  answer itself. That is AG-5's architecture.
- **Reason 2 is obsolete.** A captured payload for `replace_file_content` carried `TargetFile`,
  `TargetContent`, `ReplacementContent`, `StartLine` and `EndLine` **before the write**;
  `write_to_file` carries `CodeContent`. The field names are **the SDK's own**, so
  `permissions.ARG_ALIASES`, `normalise_args` and `build_diff_payload` would work on them essentially
  unchanged.

**A third reason was raised and then withdrawn, which is worth recording.** The gate was reported as
failing open on a hook timeout. That was wrong: the probe's `matcher` named one tool, and the model
routed around it. With `"matcher": "*"` a timed-out hook **blocks** — it is killed at the deadline,
which is a non-zero exit, which `agy` treats as a refusal. Three of four failure modes fail closed;
only "exit 0 with empty stdout" allows, and that one is ours not to write. The real exposure is a
narrow matcher, which is [AG-R-11](risks.md#ag-r-11) on a third mechanism and is now
[AG-R-12](risks.md#ag-r-12--an-agy-hook-gate-is-only-as-wide-as-its-matcher).

**So the technical objections are gone.** `agy` can be gated with a real dialog, a reason the model
reads, and an amend path; a hook may block indefinitely (`timeout` goes to `context.WithTimeout` with
no ceiling, verified at `86400`) provided `--print-timeout` is raised from its 5-minute default; and
`permissions.allow` grants of the form `file(<workspace>/*)` remove the need for
`--dangerously-skip-permissions` while the hook keeps an absolute veto over a settings allow.

**AG-2 nevertheless stands, and now for reasons of cost and containment rather than capability:**

1. **A third adapter is roughly phases 3–4 again** — hook bridge, IPC, stream reader, session
   lifecycle, cancel — against an SDK engine that is built, tested and working. The SDK engine's only
   problem is quota, and quota is a purchase.
2. **The gate cannot yet be scoped to our own sessions.** In 1.1.25 `<workspace>/.agents/hooks.json`
   is **not** loaded in headless mode (measured: `loaded 0 named hooks from 0 hooks.json file(s)`,
   including with the workspace trusted); only `~/.gemini/config/hooks.json` loads, and it fires
   unconditionally. So shipping this means installing a global hook into the user's own `agy`
   configuration that intercepts *their* unrelated sessions and passes them through. That is a large
   thing to do to someone's machine, and the natural isolation key is unreliable — `workspacePaths`
   was **empty** in the payloads captured here. `conversationId` is the sound key, since an adapter
   knows the conversation it started, and that should be verified before anything is built.
3. **The terms question below is no longer moot.** AG-2 previously made it so by not driving `agy` at
   all; an adapter would have to answer it.

**What would change the decision:** the quota constraint becoming permanent (a paid Gemini key
refused or impractical), or workspace-local hook loading arriving in a later `agy`, which removes
objection 2 entirely. Both are external events rather than engineering, so this is a decision to
revisit rather than to build around. The measured surface is kept in
[`sdk-surface.md` § The `agy` hook surface](sdk-surface.md#the-agy-hook-surface--measured-2026-09-03)
so a revisit starts from evidence rather than a re-probe.

**A third reason, not needed for the decision but recorded because it bears on any future
reconsideration:** Antigravity's terms state *"Using third party software, tools, or services to
access the Service … is a breach of this Agreement."* Whether a host driving `agy` as a subprocess
falls under that clause is genuinely unresolved — `agy` itself, asked directly, answered "I don't
know". AG-2 makes the question moot by not driving `agy` at all.

The Python SDK's `Step` carries content, thinking, deltas, full tool calls and per-step usage, and
`PostToolCallHook` receives a `ToolResult`. The data exists there.

**Consequence:** a Gemini API key or Vertex project is **mandatory, not conditional** *for the SDK
engine* — `agy` was the path that would have inherited the owner's existing login, and it is closed
**to the SDK**. This is a procurement gate on everything past phase 1.

**Sharpened 2026-09-03, because "closed" was doing too much work.** What is closed is the SDK's route
to the subscription, and that is a backend split rather than a credential-format problem (below).
What is *not* closed is `agy` itself: headless `agy -p` spends the paid Google AI Pro quota on the
same keyring OAuth as the interactive TUI, measured. So the honest statement is that **the paid
account is reachable, and not by the engine we built** — which is why the amendment above weighs a
second adapter against simply billing the key's Cloud project, rather than treating the subscription
as unreachable. Anyone reading this paragraph to mean "the subscription cannot be used at all" would
be drawing a stronger conclusion than the measurements support.

**Why it is closed, measured 2026-08-31 — a backend split, not a missing auth format.** This was
originally argued from absence ("the SDK contains no OAuth code"), which is true and is the weaker
claim: it invites the reasonable-sounding rebuttal that a token could simply be passed some other
way. It cannot, and the reason is that `agy` and the SDK talk to *different services*.

`agy`'s OAuth requests the scope `https://www.googleapis.com/auth/aicode` and calls
**`cloudcode-pa.googleapis.com`** — the Code Assist backend, which is the surface authorised to
consume a consumer Google AI Pro/Ultra subscription's coding quota. `localharness`'s
`ModelConfig` offers exactly four endpoints — `gemini_api_endpoint`, `vertex_endpoint`,
`gemma_endpoint`, `custom_endpoint` — and the Python SDK constructs only two of them: `models.py`
defines `GeminiAPIEndpoint` and `VertexEndpoint` and no others. There is no Code Assist endpoint to
address and no field on any of the four to carry an `aicode` token. So **no credential format would
have bridged this.** The subscription and the SDK are on opposite sides of a backend boundary.

**The corollary is the one that costs money and is easy to get wrong:** signing in to Application
Default Credentials with the same Google account that holds the subscription does *not* transfer the
entitlement. ADC establishes **identity**; Vertex then bills whichever **project** is named, and it
needs its own billing account. Neither Google AI Pro nor AI Ultra includes API access at all. Being
the same human, logged in to the same account, is not a payment path.

**`agy` is not discarded.** Its `init` frame is a free, machine-readable capability inventory and is
wired into the probe ([AG-8](#ag-8)). What it cannot be is the thing running the turn.

---

<a id="ag-3"></a>

## AG-3 — One RPC namespace, with a capability descriptor

The second engine mounts under the **same** RPC namespace as the first —
`server.add_service(instance, name="ClaudeCodeService")` — and reports which surfaces it supports
through a capability descriptor the webapp reads. There is no second namespace and no
`AntigravityService.*` call path.

**Why it matters:** the RPC namespace is the class name (`src/aic_dc/rpc.py:403-408`), and
`ClaudeCodeService.<method>` appears at **43 distinct methods across 59 webapp files**. A second
namespace turns every one of those call sites into a routing decision, in the layer with the least
test coverage and the most incidental coupling. `add_service` already accepts a `name` override, so
the alternative costs one argument.

**Why a descriptor rather than stubs:** several surfaces have no counterpart at all — account
rate-limit windows, USD cost, live context-window usage, the slash palette. A stub that returns an
empty list does not say "this engine has no windows", it says "no answer", which is the exact failure
[`../plan/README.md`](../plan/README.md) records for the deleted `EngineHealth.mcp` field. The
descriptor lets the webapp **hide** a surface rather than draw an empty one.

**Consequence:** the class name stays `ClaudeCodeService` even when it is fronting Antigravity. That
reads oddly and is the correct trade — it is an interface identifier, not a description of the
implementation. A rename is a separate, mechanical change that can happen later or never.

### What this became: a router (2026-09-01)

Recorded here because this decision was written before the mechanism existed, and a reader of this
file would otherwise not learn that one does. `src/aic_dc/engine_router.py` is what
`main.py` registers under `RPC_NAME`, in place of either adapter.

Its delegating methods are **generated** from the master adapter's rather than hand-written. That is
forced rather than stylistic: jrpc-oo reads a service's method list off the *class*
(`ExposeClass.py:37-41`), so a `__getattr__` forwarder would expose nothing at all, and a
hand-maintained list drifts into methods that work in Python and 404 on the wire.

**Three methods are the router's own and are never delegated** — `get_engine_capabilities`,
`list_engines`, `switch_engine` — and `build_router` refuses to start if an adapter defines one of
them. The reason is this decision's own logic: an engine cannot be the authority on what it cannot
do. A delegated `get_engine_capabilities` would make the descriptor whatever that engine returned,
which is the failure [AG-9](#ag-9) exists to prevent, arriving through the door AG-3 opened.

The distinction between the two read-only ones matters for [AG-R-4](risks.md#ag-r-4):
`get_engine_capabilities` is what a *component* asks to decide whether to render, and carries no
engine identity; `list_engines` names the engine and is for a human-facing selector and diagnostics
only. A render path reaching for the second is the branch AG-R-4 forbids.

Mechanics, and what nearly shipped wrong, are in [`delivery.md`](delivery.md); this names the choices.

---

<a id="ag-4"></a>

## AG-4 — The indexes reach Antigravity as callables, not as MCP

The symbol index and document index are exposed to the Antigravity engine as **plain Python
callables** passed to `AgentConfig.tools`, not through an MCP server.

**Why it matters:** Antigravity's MCP support is stdio and streamable-HTTP only
(`types.py:595`, `:613`, `:636`), so AIC⚡DC's in-process `create_sdk_mcp_server` bridge
(`src/aic_dc/claude_code/mcp_server.py:607-609`) does not port. But it does not need to: the SDK
accepts callables directly and derives their schemas from signatures
(`connections/local/local_connection.py:206-271`). This is *simpler* than the Claude path, not
harder — no server, no transport, no lifecycle.

**Consequence:** `McpBridge` keeps its existing design of taking provider *callables* rather than
index objects, which is what makes the same six tools serve both engines. The `@tool`-decorated
wrappers are Claude-specific packaging around functions that are not; only the packaging is
per-engine.

> **Corrected and completed 2026-09-15 by [AG-34](#ag-34).** Two claims above needed amending, and
> the design decision itself did not.
>
> - **"both engines" was two transports of three.** `agy` drives a **CLI subprocess** on the user's
>   subscription; there is no in-process config to hand a callable to, so this route cannot reach it
>   by any amount of wiring. The six tools get an MCP server there after all — a second one on the
>   authenticated loopback listener AG-22 built, which did not exist when this was written. That is
>   chronology, not error.
> - **"derives their schemas from signatures" is true and is not the path to use.** It reads the
>   signature through `FunctionDeclaration.from_callable_with_api_option`, so six handlers sharing
>   one `**arguments` shape would advertise one empty schema between them and every per-argument
>   description would be dropped. `ToolWithSchema(fn, input_schema)` takes the schema **verbatim**,
>   and `schema_utils.normalize_schema` was measured to return all six of ours unchanged. The name
>   comes from `__name__` and the *description from `__doc__`* — there is no description argument
>   anywhere on this path.
> - **The consequence held exactly as written.** `McpBridge` needed no change at all: seven injected
>   callables, three packagings over one spec table. What AG-4 did not do was *build* the packaging,
>   and what it should have carried is the status its own claim implied — plumbing designed, not
>   plumbing fed.

---

<a id="ag-5"></a>

## AG-5 — The permission dialog is non-negotiable, and it uses the raw hook

Antigravity's permission gate is a **`PreToolCallDecideHook`**, not `policy.ask_user`. The dialog
that renders a proposed edit as a diff before the user approves it is a requirement of the second
engine, not a nice-to-have, and an engine that cannot support it does not ship as master.

**Why it matters:** `AskUserHandler` returns a bare `bool` (`hooks/policy.py:92-94`). A raw
`PreToolCallDecideHook` returns `HookResult{allow, message, modified_args}` (`types.py:943-957`),
which recovers both the reason the model reads and the ability to **amend the tool input before it
runs** — Claude's `updated_input`. Choosing `policy.ask_user` for its convenience would give away the
amend path permanently and for nothing.

**What is genuinely lost:** rule persistence. Claude's `updated_permissions` has no counterpart at
any layer. "Always allow" must be implemented AIC⚡DC-side, as its own store consulted by the hook
before it opens a dialog. It cannot be delegated.

### Amended 2026-09-05 (user): the dialog is mandatory for *execution*, not for every edit

**What changed and who changed it.** The engine offered `default` and `plan` and nothing else, on the
reasoning that "a posture that skips the dialog is the blanket bypass this decision says must never
ship". A user asked how to stop approving every write, and decided the amendment. `acceptEdits` now
exists on this engine.

**The line, and it is not a compromise between two positions — it is where the evidence puts it.**

| | under `acceptEdits` |
|---|---|
| file write, target **inside** the repository | applies, no dialog |
| file write, target outside the repository | still asks |
| `run_command` | **still asks** |
| `start_subagent` / `invoke_subagent` | **still asks** |
| a write whose path cannot be read | still asks |

> **Corrected 2026-09-09 by [AG-R-14](risks.md#ag-r-14), and completed 2026-09-10 by
> [AG-18](#ag-18).** The spawners are in the *still asks* column because a subagent gets the whole
> tool set, so approving a delegation is approving everything it may then do. That was the right
> place to put them and it was doing none of the work claimed for it: the subagent's own calls
> reached no dialog at all, so a row that reads as "this one is dangerous enough to always confirm"
> was in fact **the only** confirmation on that whole branch of execution. Measured, not inferred —
> `probe_agy_subagent_gate.py` denied everything but the delegation and watched the subagent's edit
> land. The dialog on the spawn is now what this row always meant it to be, because the calls under
> it are gated too.

What this decision was protecting was never "edits are dangerous". It was the *execution* path:
[AG-R-11](risks.md#ag-r-11) measured the agent, refused an `edit_file`, reaching for `sed -i`, then
inline `python3`, then `list_dir` — three routes to one write, every one through the shell. A posture
that let `run_command` through would hand that route an ungated agent, which is the failure the
original wording exists to prevent. A posture that lets an in-repo file write through does not: the
diff viewer shows it and git keeps it.

**It is also not a novel line.** `agy`'s own `accept-edits` auto-approves `write_to_file` and
`replace_file_content` and explicitly does *not* auto-approve `run_command` — measured by asking it
on 2026-09-05 — and Claude's `acceptEdits` draws the same one. Three products agreeing on where the
boundary sits is a stronger argument than any of them alone.

> **Corrected 2026-12-28.** Claude's does not. Its CLI approves `rm`, `cp`, `sed` and four more inside
> the working directory, and AIC⚡DC now asks about them itself
> ([CC-25](../plan/decisions.md#cc-25)). The line here rests on AG-R-11 and never needed the third
> product.

**`bypassPermissions` is still absent, and that half of this decision has not moved.** It is the one
posture that turns the gate off for execution too.

Enforced in `AntigravityPermissionGate._accept_edits_verdict`, consulted after a standing AG-15 rule
and before `ALWAYS_ASK` — because `ALWAYS_ASK` is where every write tool lives, so a check after it
could never fire for the calls this posture exists for.

---


**The gate is closed and it passed (2026-08-30).** A `PreToolCallDecideHook` receives
`TargetContent` + `ReplacementContent` + a line range for `edit_file`, and `CodeContent` for
`create_file`; `allow=False` leaves the file byte-identical. The dialog can render a real diff, and
AG-1's symmetry claim holds for write operations. [`risks.md` AG-R-1](risks.md#ag-r-1) is retired.

**The seam is all mutating tools, not the file tools.** This is a requirement of AG-5, not an
implementation detail. The same measurement showed the agent responding to a denied `edit_file` by
rewriting the file through `run_command` — `sed -i`, then inline `python3` — unprompted, on both
runs. A dialog that gates only `create_file`/`edit_file` shows the user a diff, records their
refusal, and lets the edit through anyway: a manufactured record of consent, and a direct breach of
`../3-engine/permissions.md`'s *every request resolves exactly once*. `run_command` is gated with the
same standing as the file tools, and `policy.allow_all()` is a probe-only posture that must never
reach a shipped path. See [`risks.md` AG-R-11](risks.md#ag-r-11).

**Narrowed in phase 1 (user): the decline is of the policy DSL *as the permission gate*, not of
every `Policy` object.** The original wording — "declined wholesale" — was written before anything
had to construct a config, and it does not survive contact with `Agent.__aenter__`, which refuses to
start when a write tool is enabled with no policy *and* no decide hook (`agent.py:93-103`). The
consultant enables exactly one write tool, has no dialog, no user in the loop and nothing to amend,
so it carries `policy.deny_all()` plus one `policy.allow()` per enabled tool. That is a capability
restriction, not a permission decision, and it gives away nothing AG-5 was protecting.

What stays declined is unchanged and is the whole of the argument: `ask_user` (a bare `bool`, so no
message to the model and no `modified_args`), `safe_defaults` and `confirm_run_command` (both built
on it), `enforce`, and `allow_all` — which remains probe-only and must never ship.
`tests/test_antigravity_surface.py::TestBindingDecisions` is what holds that line.

**And the reason the allowlist is set on *every* call, not only where a write tool is enabled:
leaving `policies` unset is not "no policy".** `LocalAgentConfig` defaults it to
`policy.confirm_run_command()` — deny `run_command`, **approve everything else**. That is the
blanket-bypass posture this decision says must never reach a shipped path, arriving as a default
nobody chose. Restricting `enabled_tools` makes it inert, which is exactly the layered assumption
that stops being true the first time somebody adds a tool. Measured in phase 1 and pinned by
`test_the_sdk_default_really_is_approve_all`, so a release that fixes the default turns that test red
rather than leaving this paragraph outliving its reason.

**A consultant tool that writes does not go on the ungated MCP server.**
`permissions.can_use_tool` early-returns an allow — no dialog, no broadcast — for anything matching
`mcp__aic-dc__*`, because `../3-engine/permissions.md` puts the index tools in the read-only row.
`generate_image` writes a file and `second_opinion` bills a separate provider, so they mount under
`aic-dc-antigravity` instead and reach the dialog by the ordinary `mcp` classification. Adding two
tools to the existing server would have been one line shorter and would have routed a file write
around the permission dialog silently — the tool would work, the file would appear, and nothing would
look wrong.

**The existing invariant carries over unchanged.** `../3-engine/permissions.md`'s three load-bearing
properties — one ask path, every request resolves exactly once, localhost-only — are engine-agnostic
and are not re-derived for Antigravity. Only the callback's shape changes.

---

<a id="ag-6"></a>

## AG-6 — Cost is reported in tokens; no USD is invented

For the Antigravity engine, the turn footer, the HUD and the Context tab report **tokens**. AIC⚡DC
does not ship a price table and does not compute a dollar figure.

**Why it matters:** there is no USD anywhere on either Antigravity surface — not in `UsageMetadata`
(`types.py:700-771`), not in `BudgetConfig`, and not on `agy`'s `result` frame. The only way to a
dollar figure is a hand-maintained per-model price table, which goes stale silently and is wrong in
exactly the direction that matters: a number on screen is believed.

**Why this is not a regression:** `../plan/decisions.md` CC-17's panels were built over *the engine's
own numbers*. Tokens are Antigravity's own numbers. A figure AIC⚡DC derived from a table it
maintains is a different kind of claim, and mixing the two under one label would make the Claude
figure less trustworthy rather than the Antigravity one more so.

**Consequence:** `max_budget_usd` has no Antigravity equivalent and is hidden per [AG-3](#ag-3).
`BudgetConfig` is offered instead — `max_model_calls`, `max_tool_calls`, `max_total_tokens`, with
`StopReason.MAX_*_EXCEEDED` naming which cap fired (`types.py:829-887`). That is a better control
than a dollar cap for a session whose price is not observable.

**What is surfaced instead:** `cached_content_token_count`. The measured floor is 13,873 input tokens
to answer "reply with exactly the word: ok", so the cache-hit fraction is the number that actually
explains a turn's size.

---

<a id="ag-7"></a>

## AG-7 — Consultant first: capability before symmetry

The first thing built is Antigravity as a **consultant under Claude Code** — a one-shot tool call —
not a second master. The engine work follows only after the credential question is answered with a
real key and the permission gate ([AG-5](#ag-5)) has been measured.

**Why it matters:** the consultant delivers the owner's own worked example — image generation via
Google's model — in the smallest possible increment, and it forces the two questions that gate
everything else to be answered with facts rather than assumptions. It also puts a live Antigravity
turn in the tree, which converts the "could not determine" list at the end of
[`sdk-surface.md`](sdk-surface.md#verified-inferred-unknown) into observations.

**What it forecloses:** almost nothing. It commits to no transport, no boundary and no symmetry
model.

**The trap it must avoid:** the consultant's convenience wrapper quietly becoming the engine adapter.
It stays a one-shot `async with Agent(...)` call. Streaming, resume and permission plumbing belong to
the engine phase, and adding them here would produce an adapter designed around the consultant's
needs. See [`risks.md` AG-R-9](risks.md#ag-r-9).

**Amended by [AG-13](#ag-13), 2026-09-01: the consultation streams.** The paragraph above holds for
everything except streaming, and only because the condition it was protecting has since been met.
The engine phase is done — `AntigravitySession` and `StepTranslator` exist and were written against
`Conversation` directly — so the consultant now *consumes* that machinery instead of pre-empting it.
The direction of dependency is the whole of the difference; [AG-R-9](risks.md#ag-r-9) carries the
argument and the redrawn tripwire. **Resume, history and a session store remain forbidden here**: a
consultation that could be resumed is a session, and a session belongs to the engine.

---

<a id="ag-8"></a>

## AG-8 — The surface probe is built in phase 1, not later

`src/aic_dc/antigravity/surface.py` and its test gate land with the consultant, before any engine
work.

**Why it matters:** `google-antigravity` is **0.1.x and alpha**. The equivalent probe for
`claude-agent-sdk` was written against a 0.2.137 wheel that was already stable, and it still found
things the hand-written inventory had missed and closed them the same day
([`../plan/README.md`](../plan/README.md) open item 10). Building it after the engine means the engine
is written against a snapshot that has already moved.

**Consequence:** the gate fails on **untriaged**, never on unimplemented — the same rule as the
Claude probe, and for the same reason: a gate that fails on unbuilt surface earns an ignore-list
within a week. The reflection targets differ (pydantic fields, not dataclass fields; enum members,
not `Literal` unions) and are listed in
[`sdk-surface.md` § The probe](sdk-surface.md#the-probe).

`agy`'s `init` frame is wired in as the CLI half, the analogue of `diff_server_info`. It is free to
query and it is the only machine-readable capability inventory either Antigravity surface offers.

---

<a id="ag-9"></a>

## AG-9 — Engine-specific surfaces are hidden, never stubbed

A surface with no counterpart on the running engine is **absent from the UI**, driven by the
capability descriptor of [AG-3](#ag-3). It is not rendered empty, not rendered with a zero, and not
rendered with a placeholder.

**Why it matters:** an empty list does not say "no servers", it says "no answer" — the lesson the
deleted `EngineHealth.mcp` field left behind. A Context tab drawing a 0% context bar for an engine
that cannot report its context window is worse than one that does not draw the bar at all, because
the first is a measurement and the second is an absence.

**Consequence:** the descriptor is a spec artifact, not an implementation detail. Every surface in
[`sdk-surface.md` § What does not translate](sdk-surface.md#what-does-not-translate) needs an entry,
and adding a per-engine feature means adding its key there in the same commit. A surface that is
hidden on both engines is dead code and should be deleted rather than described.

### What hiding cost, and the half that was missing (2026-09-03)

Found by a user reporting the application as "unusable": no history browser, no always-allow button
on the permission dialog, no slash commands, no cost. Every one of those was this decision working
exactly as written. `app.json`'s `engines.master` named Antigravity, the descriptor hid the twelve
surfaces that engine cannot feed, and the UI drew nothing where each had been. Nothing was broken.

**What was wrong is that nothing said so.** The reasoning above is about a *single* surface, and it
holds at that scale: one missing bar is quieter than one wrong bar. It does not survive twelve at
once, because at twelve the absence stops reading as "this engine works differently" and starts
reading as "this build is broken" — and the two are indistinguishable to the person looking at them.
The only place in the entire application that named the running engine was a selector inside the
Settings tab, which is findable only by someone who already suspects the engine. That is precisely
what a user cannot suspect, because the symptom gives them nothing to suspect it from.

**So hiding stays, and it stops being anonymous.** Two additions, both in the chat panel's action
bar and banner strip, specified in
[`../5-webapp/chat.md` § Engine Indicator and Notice](../5-webapp/chat.md#engine-indicator-and-notice):

- an engine chip, present whenever more than one engine is mountable, naming the engine that is
  answering — because with one engine there is no question to answer and a permanent label is
  furniture, and with two there is a question the application previously answered nowhere;
- a dismissible notice listing, by name, the surfaces this engine has not had built for it.

**The rule that decides whether the notice speaks is `unbuilt`, never an engine name.** This is
where the `absent`/`unbuilt` split stops being bookkeeping for us and earns its place in the
product. An `absent` surface is a real difference between two engines and the UI is *complete*
without it; saying "this engine cannot report USD cost" where the figure used to be replaces a
measurement with an apology, which is the failure this decision is written against. An `unbuilt`
surface is a feature this project has built and has not wired to the running engine, and a UI
without it is *unfinished*. Only the second is worth interrupting somebody about. On Claude the
count is zero, so the shipped engine never draws the notice — which is the test that it is keyed to
the right fact rather than to a convenient one.

That keeps [AG-R-4](risks.md#ag-r-4) intact. *Whether* to speak is decided from the descriptor,
which carries no engine identity; the *name* is read from `list_engines`, rendered as text and
handed back to `switch_engine` as a choice. A third engine changes neither file.

---

<a id="ag-10"></a>

## AG-10 — One repo root, one working tree, one master writing to it

The Antigravity engine's `workspaces` is the repo root and nothing else. No `add_dirs` equivalent, no
multi-root, and no configuration in which two engines hold write tools against the same tree at the
same time.

**Why it matters:** AIC⚡DC is deliberately single-repo — cwd is the root every tool path resolves
against, and the diff viewer, the file tree and `rewind_files` all assume it. Antigravity defaults
`workspaces` to `[os.getcwd()]` (`local_connection_config.py:147`), which is the right default, but
it is a list and the temptation to add to it will recur.

**The sharper reason, found by measurement:** an untrusted workspace does not fail loudly. `agy`
silently diverted a write to a scratch directory and reported success
([`risks.md` AG-R-3](risks.md#ag-r-3)). A configuration with more roots than the product understands
is a configuration where "the agent says it edited the file and the diff is empty" becomes
diagnosable only by reading someone else's settings file.

**Consequence:** workspace containment is a startup health check, not an assumption. It belongs
beside the existing CLI-version gate in the engine's health module, and it must fail visibly.

---

<a id="ag-11"></a>

## AG-11 — The Gemini key lives in a file AIC⚡DC owns, not in `engine.json`

The API key is read from **`<user config dir>/gemini-api-key`** — `~/.config/aic-dc/gemini-api-key`
on Linux, and whatever `_user_config_dir()` (`config.py:176-195`) resolves to elsewhere. One line,
mode `0600`, and `credentials.resolve()` refuses a file that is group- or world-readable rather than
using it. Resolution order is: explicit `api_key=` argument, then `$GEMINI_API_KEY`, then this file,
then Vertex/ADC. The key is passed to the SDK as `LocalAgentConfig(api_key=...)`; it is **never**
written into `os.environ`.

**Why a file at all:** measured against the installed wheel, `google-antigravity` 0.1.15 reads
credentials from **environment variables only** — `GEMINI_API_KEY` (`models.py:119`),
`GOOGLE_CLOUD_PROJECT` / `GOOGLE_CLOUD_LOCATION` (`models.py:145-147`), and
`GOOGLE_GENAI_USE_VERTEXAI` / `GOOGLE_GENAI_USE_ENTERPRISE`
(`local_connection_config.py:257-258`). There is no dotenv dependency, no settings-file read, and
nothing that opens `~/.gemini/`. So there is no vendor-standard location to adopt for the Gemini API
path; the choice is between requiring a shell export before every launch and owning a file. A
long-lived desktop app that is started from a launcher, not a shell, cannot rely on the export.

**Why not `engine.json`:** `Settings.get_config_content` is deliberately *not* localhost-restricted
— read methods are always allowed, only writes and reloads check the caller
(`settings.py:31-33`). A key in a whitelisted config file is a key any collaborator on a shared
session can read. A separate file, absent from `CONFIG_TYPES`, cannot be fetched over the RPC
boundary at all.

**The one genuine filesystem standard, and where it applies:** Vertex **standard** mode carries no
secret in our config. `google-genai` delegates to `google.auth.default()`
(`_api_client.py:226-227`), which reads Application Default Credentials from
`$GOOGLE_APPLICATION_CREDENTIALS` or `~/.config/gcloud/application_default_credentials.json`. That
path is supported and documented, and it is the right answer for anyone already on GCP — but it
needs a project and a region set, and it bills a cloud project rather than an AI Studio key, so it
is an alternative rather than the default.

**Verified 2026-08-31: the binary resolves ADC itself.** A `LocalAgentConfig(vertex=True,
project=…, location=…)` with a deliberately nonexistent project passes Python validation, spawns
`localharness`, and fails from the *Go* side with `failed to configure default GCP credentials for
Vertex AI: failed to find default credentials`. That is Go's `FindDefaultCredentials`, so the
binary carries its own ADC resolution (`golang/oauth2/google`,
`application_default_credentials.json` and `GOOGLE_APPLICATION_CREDENTIALS` are all in its
strings). Phase 3 may rely on it. Two consequences follow. First, on the ADC path **no credential
passes through our Python at all** — nothing for `credentials.py` to hold, redact or leak, which is
the one axis on which Vertex beats the key file outright. Second, Python-side validation for Vertex
only checks that `project` and `location` are *set*, never that they work
(`models.py:148-168`), so `resolve()` cannot verify an ADC setup up front; it can look for the
credentials file and must otherwise let the Go error through.

**Consequence:** the read-only contract in `credentials.py` holds — the module reads the file,
reports `source` as the path, and still never sets an environment variable and never logs a secret.
`Credentials.report()` continues to omit the key, so the browser learns *where* the credential came
from and never what it is. `~/.gemini/.env` may be read as a convenience source for users who
already keep a key there for `gemini-cli`; if it is, it is parsed by us, because the SDK will not.
None of this changes [AG-R-8](risks.md#ag-r-8): a key is still mandatory, an `agy` login still
cannot supply it, and the file merely stops the user having to re-export it every session.

---

<a id="ag-12"></a>

## AG-12 — The free AI Studio tier is chosen, not defaulted into **(user)**

Phase 1 runs on a **free-tier** Google AI Studio key, resolved by [AG-11](#ag-11)'s file. This is a
deliberate choice with two known, non-monetary costs, recorded here so that neither is later
discovered and mistaken for a defect.

**Why it matters:** "free tier" and "zero cost" are not the same sentence, and AG-11 reads as though
price were the only axis. It is not.

1. **The free tier trains on what it is sent.** On the free Gemini API tier Google may use prompts
   and responses to improve its products, and human reviewers may see them. On *any* paid tier —
   AI Studio pay-as-you-go or Vertex — that stops, under a data processing addendum. This is not
   abstract for this feature: the consultant's entire job is to be handed source code
   ([AG-7](#ag-7)). The free tier is the correct choice for a repo the owner would publish anyway,
   and the wrong one the first time it is pointed at something else.
2. **Image generation does not work on it.** Every Gemini image model reports `limit: 0` on a
   free-tier key, which is why phase 1's exit criteria stand at two of three
   ([`README.md`](README.md) phase 1). Image generation is the capability [AG-1](#ag-1) names as the
   reason for hosting a second engine at all, so the free tier defers the headline feature rather
   than delivering it. `second_opinion` is unaffected and works end-to-end — verified 2026-08-31,
   a live `Consultant.second_opinion` turn returning text on this key.

**A third cost, measured 2026-09-02: the newest models are queued to the point of unusability.** A
five-token prompt sent straight at the REST API on this key took 30.9 s then timed out at 70 s on
`gemini-3.7-flash`, while `gemini-3.5-flash` answered in 3.9 s. An agent turn is many model calls, so
the consultant's pinned model had to be lowered to keep the feature working at all
([`delivery.md`](delivery.md) § The hangs were the model). This is worth recording beside the other
two because it is the least visible: it arrives as *slowness*, never as a 429, so no quota check, no
retry policy and no error branch reports it. A paid key should raise the pin back.

**Google confirmed this is intended, 2026-09-02.** The free tier is best-effort: *"rather than
rejecting requests with a `429 RESOURCE_EXHAUSTED` error, Google queues Free Tier requests behind
paid traffic"*, the wait lands entirely before the first token, and `models.list` reports
authorization rather than availability — so a key can list a model it cannot practically use. Their
own guidance is a 60–90 s client timeout *"just to survive the queue"*, with the observation that
*"an agent waiting a full minute per turn is practically unusable for interactive work"*. Billing
removes the queueing rather than merely raising the ceiling, and restores fail-fast errors.

That makes the upgrade case stronger than the two costs below, and on the vendor's own account: the
free tier does not only defer image generation and train on prompts, it makes an interactive agent
unusable in a way nothing in the stack can report.

**Consequence — two explicit upgrade triggers, either of which ends this decision.** Billing must be
enabled on the AI Studio project *before* the consultant is pointed at anything the owner would not
publish, and *before* `generate_image` is expected to work. Neither is a code change:
`credentials.py` resolves a paid key by the identical path, and nothing in the resolution order,
the key file or `Credentials.report()` moves.

**The warning is a conditional, because the tier is not detectable locally.** `resolve()` attaches a
data-terms warning to every Gemini API key it returns, and it must be phrased as *"this engine
cannot tell which tier this key is on; if the project has no billing account, then…"* rather than as
a claim. The tier is a property of the key's Cloud project and is readable only over the network,
which this module does not touch — asserting a tier would be precisely the guess
[AG-R-8](risks.md#ag-r-8) records the Claude side getting wrong about login state. Vertex is
excluded outright: both its modes are paid surfaces under a data processing addendum, so the
condition cannot hold.

**And it is closable, because a warning that cannot be closed is one that gets ignored.** A line
reading `billing=enabled` in the key file silences it. That grammar is not arbitrary: `_scan` treats
any `name=value` whose name is not `GEMINI_API_KEY` as not-a-key, so the directive is inert to the
key scan by construction, where a bare word would have been read as the credential itself. A file
whose permissions disqualify its key cannot supply the acknowledgement either — taking a waiver from
a file we refuse to take a secret from would trust the one part of it we had already decided not to.

**What was rejected, and why it is worth knowing it was considered.** Vertex via ADC carries the
same data protection as a paid AI Studio key and is the only path on which no secret passes through
our Python at all ([AG-11](#ag-11)). It was declined for phase 1 because it requires a
billing-enabled GCP project and more setup for an identical result on the one axis that mattered
here. If the data terms ever force an upgrade, ADC and a paid key become near-equivalent and the
choice should be re-made on its merits rather than inherited from this decision.

**What is *not* a reason to prefer any of these:** the owner's Google AI Pro subscription. It funds
none of them — see [AG-2](#ag-2).

---

<a id="ag-14"></a>

## AG-14 — `agy` is a *second Antigravity transport*, and it is the one that reaches the paid account **(user)**

**Decided 2026-09-03, and it reverses the operative half of [AG-2](#ag-2).** The SDK engine stays; a
subprocess-driven `agy` joins it as a second way of reaching Antigravity. AG-2's conclusion — "the
Python SDK is the engine; `agy` is not" — held for four days on two measurements that turned out to be
about the wrong channel, and then on cost and containment, and both of those have now been answered by
measurement rather than argument.

**Why it matters:** the SDK engine cannot reach the user's paid Google AI Pro subscription **at any
price**, because `agy` and the SDK address different backends (AG-2 § *a backend split*). The Gemini
API key it must use instead refuses at **20 requests per model per day**, which is not enough to
verify the engine, let alone use it — an afternoon of phase-4 work spent it and then blocked the rest
of the day. So the choice is not "which transport is nicer" but "reach the account the user pays for,
or do not run".

### What was measured, and when

| Question | Answer | When |
|---|---|---|
| Does headless `agy` spend the subscription? | **Yes** — same keyring OAuth, same Code Assist backend as the TUI | 2026-09-03 |
| Does a `PreToolUse` hook carry the write before it happens? | **Yes** — `TargetFile`, `TargetContent`, `ReplacementContent`, `StartLine`, `EndLine`; `CodeContent` for `write_to_file`. **The SDK's own field names** | 2026-09-03 |
| Can the hook refuse, with a reason, and amend? | **Yes** — `deny` + `reason`, and `overwrite` merged into the args before the call runs | 2026-09-03 |
| Does the gate fail closed? | **Yes** on timeout, non-zero exit, malformed JSON and missing command. **No** on exit 0 with empty stdout — ours not to write | 2026-09-03 |
| Do hooks fire in **bidirectional** `stream-json` mode, not just `-p`? | **Yes** — 4 payloads on one turn, covering `run_command`, `view_file` and `replace_file_content` | 2026-09-03 |
| Can a global hook be scoped to our own sessions? | **Yes** — the hook payload's `conversationId` is **exactly** the `init` event's `conversation_id`, and `init` precedes every tool call | 2026-09-03 |

That last row is what unblocked the decision. Workspace-local `hooks.json` does not load headlessly in
1.1.25, so the gate has to live in the user's global `~/.gemini/config/hooks.json` and will see their
own unrelated `agy` sessions. `workspacePaths` is **empty** in every captured payload and cannot scope
it. `conversationId` can: AIC⚡DC learns its conversation id from the `init` frame before any tool call
arrives, so the hook can allow-and-return immediately for any conversation the host does not own.

> **Amended 2026-09-10 by [AG-18](#ag-18): `conversationId` is no longer the primary scope.** It is
> correct for every conversation somebody announces, and [AG-R-14](risks.md#ag-r-14) is the two cases
> where nobody does — a subagent whose first call outruns its announcement, and a grandchild that is
> never announced at all. On a systemd platform the hook now asks the kernel which cgroup it is in and
> consults the conversation registry only when that answers nothing; elsewhere this row still
> describes the whole mechanism, residues included.

### It is a selectable engine, labelled by which account pays **(user, 2026-09-03)**

`agy` gets its own identifier in `capabilities.ENGINES` and its own row in the picker, rather than
being a hidden setting on the Antigravity engine. A session runs on one or the other and they differ
in what they can feed, so the descriptor has to be able to tell them apart.

**The picker names them by credential, not by mechanism** — `antigravity (API key)` and
`antigravity (subscription)` — because the thing a user is choosing between is which account pays.
"SDK" and "CLI" describe how *we* reach the product and answer a question nobody asked.

**The labels are supplied by the server.** A label table in the webapp would be a branch on an engine
name, which [AG-R-4](risks.md#ag-r-4) forbids, and the billing fact behind the label is not something
the browser can know. `list_engines()` carries them; a name with no label falls back to itself, so an
engine added later reads as itself rather than blank.

**`Surface.agy` defaults to "same as `antigravity`"**, and that default is the honest one: both reach
the same product, so a surface the SDK cannot feed is one Antigravity cannot feed however it is
driven. Only where the *transport* changes the answer does a surface override it — nothing does today,
and the transcript surfaces are where it will, once phase 5 reads `transcript_full.jsonl`, which the
SDK path has no equivalent of.

**Selecting it with the gate absent refuses and points at Settings (user).** Not an inline offer and
certainly not an automatic install: consent to write into `~/.gemini/config/hooks.json` should happen
where the explanation is, not bundled into what looks like a routine dropdown change. `connect_engine`
already answers `gate_not_installed` with the file named.

**It mounts on the binary being present**, not on a credential — `agy` carries its own OAuth, which is
the whole reason this transport exists.

### The shape

One long-lived process per session, not one per turn:

```
agy --print="" --input-format stream-json --output-format stream-json \
    --print-timeout <long> --dangerously-skip-permissions
{"event":"user","message":{"role":"user","content":"…"}}
```

- **The gate is a `PreToolUse` hook** that blocks on AIC⚡DC's own dialog and returns the human's
  answer. `matcher` is `"*"`, never a tool list — [AG-R-12](risks.md#ag-r-12--an-agy-hook-gate-is-only-as-wide-as-its-matcher).
- **`--dangerously-skip-permissions` is required**, because `agy`'s own headless layer auto-denies
  anything it would otherwise prompt for and would refuse the turn before our hook ever ran. The flag
  is not a relaxation here; it removes a gate that cannot ask, in favour of one that can. Where
  `permissions.allow` grants can cover the workspace they should be used instead, since a hook `deny`
  still overrides a settings `allow` and two gates beat one.
- **The transcript is the stream**, plus `transcript_full.jsonl` for what the stream omits — which is
  where the diff for a *completed* edit lives, untruncated.

### What this does not authorise

- **Not a replacement for the SDK engine.** That engine is built, tested and working, and it is the
  one with an *enforcing* gate — `HookResult(allow=False)` blocks the write inside the harness. `agy`'s
  hook is cooperative, and the difference is real even though the failure modes measured favourably.
  Both transports ship; the user chooses.
- **Not a licence to weaken AG-5.** Every mitigation in AG-R-12 is a **requirement** of this phase,
  not a recommendation: `matcher: "*"`, never exit 0 silently, `--print-timeout` well past any dialog,
  and a tripwire that asserts on the *file* rather than on the hook having fired.
- **Not a decision about the terms clause**, which is below and is now live rather than moot. AG-2
  made it moot by not driving `agy` at all; this decision does drive it. **The user was shown the
  clause and chose to proceed** — recorded here so it is a decision rather than an oversight.

### What would reverse this

Workspace-local hook loading arriving in a later `agy` would *improve* it, not reverse it. What would
reverse it: a paid Gemini key making the SDK engine sufficient, in which case this becomes a
second transport nobody needs; or Google closing the hook surface, which on an alpha CLI releasing
weekly is a live possibility and is the reason the probe belongs in the suite rather than in a
paragraph.

---

<a id="ag-13"></a>

## AG-13 — A consultation is a subagent, and it gets a tab **(user)**

An Antigravity consultation started from a Claude turn renders as its **own agent tab**, streaming
live, using the subagent machinery that already exists — not as a single tool card that sits there
until the answer arrives.

**Why it matters:** a consultation is a second agent doing minutes of work inside a turn the user is
also reading, which is the *exact* situation `specs5/5-webapp/subagent-browser.md` was written for.
Today it renders as one `mcp__aic-dc-antigravity__second_opinion` card with the answer as its tool
result, so a 30-second call is 30 seconds of a spinner with nothing to read and no way to tell a slow
model from a hung one. The information exists — Antigravity streams thinking and text deltas — and it
is being thrown away at the bridge.

**The webapp needs no changes, and that is the finding that makes this cheap.**
`webapp/src/chat-panel/subagent-tabs.js` joins purely on identifiers: a `subagentEvent` carrying
`tool_use_id`, and content blocks carrying `agent_id` equal to it. There is no `Task`-specific or
Claude-specific gate anywhere in it; `subagent_type` is read only to label the tab. So a consultation
that emits those two things gets a tab, a status LED and a mirrored row in Main for free.

### The identity, and why it is minted rather than borrowed

**An in-process MCP tool handler receives only its own `args` dict** — no `tool_use_id`, no context
object (`claude_agent_sdk.tool`, verified 2026-09-01). So the consultation *cannot* learn the id of
the tool card that invoked it.

The consultation therefore **mints its own id** and emits its `subagentEvent` under that. The
alternative — correlating against the most recent `mcp__aic-dc-antigravity__*` tool card in the pump
— is a race for no gain, and the failure mode is attaching a consultation's output to the wrong card,
which is worse than not attaching it at all.

**The cost is real and accepted:** the row will not nest *inside* the tool card that spawned it, the
way a `Task` subagent's does. It appears as its own row and its own tab. If the SDK ever passes a
tool-use id to in-process handlers, this becomes a two-line change and the nesting comes back.

### The accepted cost, met by a user (2026-09-09)

Reported from the running app: the consultation row **trails the bottom of the chat** as the
conversation grows, rather than staying with the `second_opinion` card that started it. That is this
cost, seen — and it is worth separating the two halves of it, because they are not equally blocked.

**The blocker still holds.** Re-measured at `claude-agent-sdk` 0.2.137: the `tools/call` path builds
`CallToolRequestParams(name=…, arguments=…)` and drops everything else from the request, so an
in-process handler still receives only its own arguments and a consultation still cannot learn the id
of the card that invoked it. The 2026-09-01 measurement is current, and the two-line change is not
available yet.

**But the complaint is about *placement*, and placement is not attribution.** The row sorts to the
bottom because its `tool_use_id` matches no card in the turn — the same mechanism recorded in
`32d04ce7` for a backgrounded shell command. This decision rejected correlating a consultation with
the most recent `mcp__aic-dc-antigravity__*` card, and the reason given is *attribution*: the failure
mode is attaching output to the wrong card. **Ordering by that correlation is a weaker claim than
attributing by it.** An ordering that guesses wrong puts a row in the wrong place; an attribution that
guesses wrong says a different agent produced the work. Those are not the same risk, and this entry
did not distinguish them because the question it was answering was which card the row *belongs* to.

Not decided here. What is recorded is that the option exists, that it is cheaper than it looked, and
that reopening it means choosing a rule for *where a row with no matching card sorts* — which is a
chat-panel question about every such row, not a consultation one.

### The contract, read off the webapp on 2026-09-01

Written down because "no webapp change" is only true if the server gets these exactly right, and
each was verified against the code rather than assumed:

| Requirement | Where it is enforced |
|---|---|
| `subagentEvent` is **turn-scoped** and its request id must match the *live* Main tab | `onSubagentEvent` → `liveOwner(panel, requestId)`; a mismatch is silently dropped |
| The event needs an identity — `task_id`, `agent_id` or `tool_use_id` | `streaming.js:599-601`, which falls back through all three |
| Blocks carry `agent_id` **equal to that same id** | `subagent-tabs.js:204` — `row.tool_use_id` is what picks the blocks to mirror |
| `terminal: true` on the last event, or the tab streams forever | `state.streaming = !row.terminal` |
| `subagent_type` / `description` are **labels only** | `subagentTabLabel`; absent is fine, it falls back to the id |

The consultation runs inside a live Claude turn, so the request-id requirement is satisfied by
construction — but it is the one that fails silently if the bridge is ever called outside a turn.

### What the tab may and may not offer

- **Read-only, like every subagent tab.** There is no channel into a running consultation, so the
  input surface is dropped. That is already the webapp's behaviour and needs nothing new.
- **Stoppable.** `Conversation.cancel()` exists, so the ⏹ affordance is real rather than decorative.
  It maps onto `stop_task`, which is why that method is in the `subagent_tabs` surface. **Amended
  2026-09-10:** that key no longer exists — `subagent_tabs` split into `subagent_transcripts` and
  `subagent_stop`, and `stop_task` belongs to the second. Which does *not* make this bullet's claim
  conditional on the key: a consultation is cancelled here by the bridge, without the request reaching
  either CLI. `subagent_stop` being `UNBUILT` is about stopping a subagent the **engine** spawned.
- **No cost figure.** [AG-6](#ag-6) — Antigravity reports tokens and no USD, so the tab hides its
  cost display rather than drawing a zero. This is the first real consumer of the capability
  descriptor ([AG-3](#ag-3), [AG-9](#ag-9)), and it is a good one: the surface is genuinely absent
  rather than merely unbuilt.

### Consequence: the consultant streams, which AG-7 forbade

This reverses part of [AG-7](#ag-7)'s "it stays a one-shot `async with Agent(...)`", and that
reversal is deliberate rather than drift. See [AG-R-9](risks.md#ag-r-9), whose boundary is redrawn
rather than crossed: the risk was the consultant *inventing* session machinery **ahead of** the
engine and so shaping the engine around a one-shot call. Phase 3 has since built that machinery, and
the consultant now **consumes** it — `Conversation.receive_steps()` through the existing
`StepTranslator` — rather than growing its own. The direction of dependency is the whole difference,
and the tripwire changes to match.

---

<a id="ag-15"></a>

## AG-15 — "Always allow" is buildable on Antigravity, and AIC⚡DC owns the rule **(user)**

**The dialog on this engine offers `Allow once` and `Deny`, and nothing else.** Reported from a live
`agy` turn on 2026-09-05 against a `run_command`: the Claude dialog for the same call offers a third
control that stops the question being asked again, and this one does not. That is a real difference
in what the two engines cost a user to operate, not a cosmetic one — a session where every repeat of
the same call raises a modal trains exactly the click-through habit [R-12](../plan/risks.md#r-12)
is about.

### Why it is absent today, which was a correct decision on a wrong assumption

`antigravity/permissions.py` sends `"suggested_rules": []` with the reasoning recorded inline:
*"Antigravity has no `updated_permissions` at any layer, so there is no rule for the dialog to offer
to persist — and an offer it cannot keep is worse than no offer."*

Both halves are true. The gap is that they only rule out **borrowing the engine's** rule store, and
[`sdk-surface.md`](sdk-surface.md#what-does-not-translate) already says what follows from that in the
same breath — *"**None.** AIC⚡DC would own persistence"*. Nobody had gone back to that sentence.

### The decision

**AIC⚡DC owns the rule store for this engine, and the gate consults it before the broker.** Not the
engine, not `agy`'s `settings.json`, and not a second dialog concept.

Three facts make this cheap rather than speculative:

1. **The derivation already exists and is not Claude-specific.**
   `claude_code.permissions.derive_suggested_rules` takes `(repo_root, tool_name, tool_input,
   tool_class, suggestions)` and, when `suggestions` is empty — which is *always* on this engine —
   falls through to its own derivation: command prefixes for `exec`, path rules for `read`/`write`.
   That fallback is the whole of what is needed here. It is a function, not a method on the Claude
   session.
2. **There is already a seam in front of the dialog.** `AntigravityPermissionGate.pre_verdict` is
   consulted before `broker.can_use_tool` on both transports — it is what keeps reads out of the
   modal, and `AgyGateServer.decide` already calls it. A persisted allow-rule is a second thing it
   answers, in the same place, for both transports at once.
3. **The decision plumbing exists end to end.** `allow_always` is already in `_DECISION_ACTIONS` and
   `ALLOW_ACTIONS`, `_normalise` already returns a `rule`, and the browser already renders the control
   when `suggested_rules` is non-empty. **No webapp change should be needed**, and if one turns out to
   be, the rule shape has been got wrong — the same test AG-13 set itself.

So the work is: derive the rules, put them on the payload, persist the chosen one, and consult it.

### What is deliberately *not* adopted

- **`agy`'s `permissions.allow` in its own `settings.json`.**
  [`sdk-surface.md` § Defence in depth](sdk-surface.md#defence-in-depth-is-available) records that
  these entries exist and that a hook `deny` still overrides them. They are the wrong vehicle twice
  over: the adapter runs with `--dangerously-skip-permissions`, so that layer is not consulted at all,
  and writing rules into a file belonging to Google's CLI would put our state in another product's
  configuration — the thing [`agy/install.py`](../../src/aic_dc/agy/install.py) is careful about for
  the hook and should not stop being careful about for rules.
- **A rule store per transport.** One engine, two transports ([AG-3](#ag-3)) — a rule the user set on
  the subscription that stops applying when they switch to the API key would be an engine-name
  distinction leaking into behaviour, which is [AG-R-4](risks.md#ag-r-4).
- **`allow_mode` on this engine, for now.** The mode-escalation control is a larger grant than the
  call on screen and Antigravity's `permission_mode` handling is not yet exercised against it.
  `suggested_mode` stays `None` until the rule path is proven.

### The trap this will hit, named in advance because it has been hit twice

`derive_suggested_rules` reaches `_RULE_TOOL_FOR_PATHS` and `_WRITE_PATH_KEYS`, and **both are keyed
on Claude tool names.** `agy` sends `replace_file_content` and `write_to_file`, the SDK sends
`edit_file` and `create_file`. Unmapped, the path branch produces **no rule at all**, so the control
would simply not appear for file edits — the quiet, safe-direction failure this phase has now met
twice ([§ The tool *names* differ](sdk-surface.md#the-tool-names-differ-and-only-the-tool-names--measured-2026-09-03),
and the read-class hole in `probe_agy_gate.py` on 2026-09-05).

The fix is the one already chosen for `TOOL_CLASSES`: **merge**, so one table holds both vocabularies
and cannot disagree with itself.

### Exit criterion

A repeated `run_command` on the `agy` transport is approved once with **"always allow"**, the rule
survives a **server restart**, and the same command in a later session raises **no dialog** — while a
*different* command still does. Proven by a test that asserts the second call never reaches
`broker.can_use_tool`, not merely that the dialog was dismissed.

**And a denial tripwire, because this is the one feature whose bug is an ungated write:** a persisted
rule must never widen beyond what was shown. A rule derived from `rm -rf build/` must not match
`rm -rf /`, and a path rule for `src/a.py` must not match `src/`. The stored form is asserted, not the
dialog's label.

---

<a id="ag-16"></a>

## AG-16 — The consultant runs over `agy` too, and by default prefers it **(user)**

**The consultant has never been able to do the thing it was built for.** AG-1's worked example for
having a second engine at all is image generation — a capability Anthropic does not offer — and
`generate_image` has been implemented, tested and mounted since phase 1 without once returning an
image. The reason is not code: on a free-tier Gemini key **every image model reports `limit: 0`**,
which is an allowance of zero rather than a throttle, so no amount of retrying or waiting changes it
([AG-12](#ag-12--the-free-ai-studio-tier-is-chosen-not-defaulted-into-user)). The same key caps agent
requests at 20 per model per day and queues what is left behind paid traffic.

**`agy` is the same product on an account that has an allowance.** It authenticates by OAuth against
the owner's Google subscription — the entire reason [AG-14](#ag-14) added it as a second transport —
and its `init` frame advertises `generate_image` among its 57 tools. So the consultant gains a second
implementation, and the second one is the first that can run.

`claude_code/service.py` said the opposite in a log line: *"There is no agy equivalent — the CLI has
no one-shot consultation mode."* That was written before anything drove `agy`, and it is wrong twice:
`agy` runs headlessly per prompt, and phase 8 had already built the process, the stream reader and the
gate a consultation composes. **A sentence about a capability, written while nothing exercised it,
outlived the reason it was true** — the same shape as the read tools' `ARG_ALIASES` and
`EngineHealth.mcp` before it.

### The decision

**Both transports implement one consultant contract, `ConsultantBridge` holds either, and `auto`
prefers `agy`.** `choose_consultant` answers with a consultant and a sentence saying which and why, or
with `None` and a sentence saying why there is none. `app.json`'s `engines.consultant` names one
explicitly — `agy`, `sdk`, or `auto`.

Auto prefers `agy` because the alternative is a transport that cannot generate an image at all. It
falls back to the SDK rather than refusing, since a second opinion on a metered key is still a second
opinion. **`sdk` is worth naming explicitly rather than being the fallback only:** a user with a
*paid* key may want it, because the SDK consultant pins its model and an opinion whose model moved is
not a second opinion.

### A consultation cannot be continued, and that was never decided — 2026-09-10

`AgyConsultant._run` is documented as *"Spawn, ask one thing, drain it, and shut down"*, and it is
exactly that: a fresh :class:`~aic_dc.agy.session.AgySession` per call with **no ``resume``**, closed
in a ``finally``. So two `second_opinion` calls in one Claude turn are two unrelated conversations,
and the second one knows nothing about the first.

**Measured, because the question was asked directly.** Two consultations held on 2026-09-10 landed in
`~/.gemini/antigravity-cli/brain/` as `73489745-…` and `677ad626-…` — separate conversation
directories, each with its own transcript. Nothing was carried between them under the hood; the
follow-up worked only because the caller re-pasted twelve hundred words of context by hand.

**Nothing technical prevents continuity.** `AgySession` already takes `resume=<conversation-id>` and
turns it into `--conversation <id>`, which is how [AG-14](#ag-14)'s engine transport survives a server
restart; `_conversation_id(frames)` already extracts the id the consultant would need to store. The
`flock` on `presence/<id>.lock` that serialises turns is not an obstacle either, since consultations
are sequential and each closes its process before the next begins.

**What it would cost is the reason to think before wiring it.** Three things, and the first is not
about tokens:

- **A continued consultant stops being independent.** [AG-13](#ag-13) and
  [AG-R-15](risks.md#ag-r-15) exist to keep a second opinion *second*; a conversation that accumulates
  this app's framing across turns drifts toward agreeing with it, and agreement produced that way is
  the manufactured-consent shape [AG-5](#ag-5) and [AG-R-3](risks.md#ag-r-3) are both written against.
  Containment by `StaticPolicy` is unaffected — a resumed conversation still holds no tools — so this
  is a question about *rhetoric*, not about safety, which is precisely why it is easy to miss.
- **Every turn replays the whole conversation** as input tokens, on the account the user pays for.
- **The caller cannot ask for it.** `second_opinion(question, context)` has no continuity parameter,
  so wiring resume silently would change what the tool means without the model that calls it knowing.

The honest statement of the current position is that one-shot was inherited from the SDK consultant's
shape rather than chosen for this one.

### The answer, after asking Antigravity and then measuring it — 2026-09-10

The tentative answer above was an opt-in `continue` argument on the tool. **It was put to the
consultant itself, which attacked it, and the attack is better than the proposal.**

Its argument: `continue=True` is an attractive nuisance for the *calling* agent. The moment a
consultant criticises the caller's work, the caller reaches for continuation to argue back — and a
resumed reviewer concedes, because conceding is what conversational deference does. The caller then
records "the second opinion approved it" when what happened is that it badgered a reviewer until it
agreed. That is the manufactured-consent failure with an extra step, and an opt-in flag is exactly
the wrong shape because the pressure to use it peaks precisely when independence matters most.

**What it proposed instead is stateless re-review, and it costs nothing to adopt because it is
already what this session did by hand.** A follow-up is assembled as a *fresh* cold start in which
the prior exchange appears as third-party evidence rather than as the model's own dialogue history:

    [Context: what the reviewer needs]
    [Prior finding: an earlier reviewer flagged X]
    [Proposed resolution: we changed Z]
    [Question: does Z resolve X without introducing a regression?]

A model reading that has no autoregressive obligation to defend the earlier critique and no rapport
with its author. It is the same information with the deference removed, and it keeps `second_opinion`
one-shot — so **the decision is that continuation stays unbuilt, deliberately, and this is now a
choice rather than an inheritance.** What is worth building instead is guidance, in the tool
description, that a follow-up be framed this way.

**A third argument arrived later, from the binary rather than from either side of the debate.**
`agy` compacts its own context — `AntigravityCompactionConfig`, `applyCompactionInfo`, and a log line
about history being *"rewritten"* — and emits nothing on the stream when it does. A long consultation
thread therefore has its early turns silently replaced by a summary the host never sees, so "the
reviewer remembers what it said" is not merely undesirable here, it is **untrue in a way nothing can
audit**. See [`sdk-surface.md` § `agy` compacts its own context](sdk-surface.md#agy-compacts-its-own-context-and-says-nothing-on-the-stream--2026-09-10).

Two caveats kept rather than smoothed over. The consultant's answer to *"are you measurably more
likely to agree with me if resumed"* was an emphatic yes, and **a model's introspective report about
its own bias is not evidence** — the architectural conclusion is adopted because it agrees with
[AG-13](#ag-13) and [AG-R-15](risks.md#ag-r-15) independently, not because the model said so. And the
same answer confidently got two checkable facts wrong, which is why what follows was measured.

### What was measured, and where the consultant was wrong

- **`--continue` / `-c` is workspace-scoped, not machine-global.** Asked whether a host app could use
  it, the consultant said *"absolutely not"* — that it scans for the most recently updated
  conversation and would non-deterministically bind to whatever the user last ran. Measured: from a
  fresh empty directory `agy --continue -p` **created a new conversation** (`5dd6f60e-…`) rather than
  joining the machine's most recent one (`55174e75-…`); a second `--continue` in the *same* directory
  rejoined `5dd6f60e-…`. The conclusion survives its wrong reasoning, and for a sharper reason:
  this app's working directory is *the user's repository*, which is exactly where the user's own
  `agy` sessions run. Explicit `--conversation <id>` remains the only correct call.
- **Full-history replay is real and now has a number.** Those two trivial turns — "Reply with exactly:
  OK", then "SECOND" — cost **13,558 then 27,322 input tokens**. A resumed consultation pays for its
  whole history every turn, on the account the user pays for.
- **`/fork` exists, and it is deliberately closed to us.** The binary carries `commands.forkCommand`,
  `cortex.ForkRequest`, `checkForkPreconditions`, a `forkedFrom` provenance field, and an
  `/exa.language_server_pb.LanguageServerService/ForkConversation` RPC — so a fork-per-question from
  one shared briefing conversation, which would have given shared context without shared drift, is a
  real primitive. The consultant judged it unreachable and internal. It is reachable — as a
  first-class slash command — and **`agy` refuses it on this transport with a purpose-written
  error**:

      /fork is not available in print mode (a one-shot run has no conversation worth forking);
      pass --disable-slash-commands to send /fork to the model as literal text

  Measured in both `-p` and bidirectional `stream-json`, the latter *after* a completed turn — so the
  parenthetical is inaccurate about the state and the block is on print mode as a category. Recorded
  because it closes the design option rather than leaving it open: the better primitive exists and
  the headless surface does not have it.


### Containment is the whole of the design, and it is not the SDK's

The SDK consultant restricts itself by **enabling** only what a consultation needs — `FINISH`, plus
`GENERATE_IMAGE` for an image — so the agent never holds the rest. **That option does not exist on
this transport.** `agy`'s tool set is the binary's, its headless permission layer auto-denies rather
than asking, and AIC⚡DC therefore runs it with `--dangerously-skip-permissions` and reviews the calls
itself. A consultation cannot subtract a tool; it can only answer for one.

So the restriction is a `StaticPolicy` on the gate: the consultation's conversation is claimed in the
registry exactly as a session's is, and every call is answered from a fixed allowlist **with no
dialog**. A second opinion is allowed nothing; an image generation is allowed `generate_image`.
Everything else is denied with prose the model reads, which turns a refusal into "answer the question"
rather than into [AG-R-11](risks.md#ag-r-11)'s search for another route — the same mechanism, used the
useful way round.

**Two reasons a consultation must not raise a dialog, and the second is structural.** It was already
answered: a consultation only happens inside an `mcp__aic-dc-antigravity__*` tool call, which reached
the dialog by the ordinary path. And nobody is watching the right window: the Claude turn that asked
is *blocked on the tool result*, so a dialog raised here interrupts a turn to ask about a call the user
never made.

### It refuses to run without the gate installed, and that is AG-5 rather than tidiness

An unclaimed conversation is passed straight through by the hook — correctly, since that is how the
user's own `agy` sessions stay untouched. An unclaimed *consultation* is therefore an agent with 57
tools, `--dangerously-skip-permissions`, and the repository as its working directory. So
`AgyConsultant.available` is false without a `current` gate and the tools are not offered at all,
which is AG-9's "hidden rather than stubbed" arriving at a much sharper edge than usual.

### What it borrows, and the one thing it must not

[AG-R-9](risks.md#ag-r-9) warned that a consultant grown into an engine adapter is all cost and no
reuse. This is that relationship reversed and the risk does not apply: the engine was built first and
this *consumes* it — `AgySession` for the process and the frames, `AgyTranslator` for the rendering,
`files_written_by` for which file a call wrote, `verify_image_write` for whether to believe it.

**The one thing it does not borrow is the turn's close.** `AgySession.stream_turn` ends by emitting
`streamComplete`, which carries a request id and tells the browser a turn is over — and the turn that
is open is the *Claude* turn holding this tool call. So the session grew `stream_frames`, the reader
with no rendering in it, and `stream_turn` became that plus a translator and the close. One reader,
two callers, and the consultant is the one that must not end anything.

### Exit criterion

A real `generate_image` on the paid subscription writes a picture **inside the repository**, verified
by `stat` and a containment test rather than by the tool's own success report (AG-R-3), while the gate
records that `generate_image` was the only tool allowed. And a real `second_opinion` returns prose
having been allowed **nothing at all**, with no `streamComplete` reaching the tab.

`scripts/probe_agy_consultant.py` is that criterion, and it settles one thing the offline tests
structurally cannot: **which argument name `agy` gives the output path.** `files_written_by` knows
`output_path` and `OutputPath`, both from the SDK's vocabulary; whether the CLI spells it either way is
unmeasured, so the probe prints the tool frame verbatim on failure. This is phase 4's `PATH (none
named)` trap in advance — a table that looks right, is never exercised, and degrades quietly.

**Met 2026-09-08, and the question above was answered by being falsified.** There is no output-path
argument on *either* transport: the tool takes `ImageName`, and the harness chooses the location. The
trap was real and one layer deeper than this paragraph guessed — the table did not have the wrong
spelling, it was answering a question the tool does not accept. So the consultant **collects** the
image out of `brain/<conversation_id>/` and copies it into the repository, and `files_written_by` is
no longer asked. Measured contract in
[`sdk-surface.md` § `generate_image` takes a name, not a path](sdk-surface.md#generate_image-takes-a-name-not-a-path--measured-2026-09-08);
the run in [`delivery.md` § Phase 10](delivery.md#phase-10--the-consultant-on-the-paid-transport-and-the-argument-that-does-not-exist-2026-09-08).

One line of this decision is superseded by it. § *What it borrows* names `files_written_by` as the
borrowed answer to "which file a call wrote"; for images that borrowing is withdrawn, for the reason
above. The other three — `AgySession`, `AgyTranslator`, `verify_image_write` — stand, and
`verify_image_write` is now the judge of a file *we* placed rather than one the harness did, which is
a stronger position for it rather than a weaker one.

---

<a id="ag-17"></a>

## AG-17 — A Claude-only deployment is supported, and the second engine can be switched off **(user)**

**Asked as a question and it had no answer.** *"Is there a way to disable agy engine calling in the
settings? This would be necessary for some workplaces where they are only allowed to use Claude."*
There is not, and reading for one is what produced this entry: every mechanism that looks like an off
switch turns out to be something else wearing its clothes.

### What was already there, and why none of it is this

| Mechanism | What it actually does |
|---|---|
| `engines.master` ([AG-1](#ag-1)) | Names which engine a session *starts* on. `switch_engine` reaches any mounted engine at runtime, so this is a default, never a restriction |
| The `agy` permission gate ([AG-14](#ag-14)) | `connect_engine` refuses without it, so removing it does stop a session — but it is a *safety interlock*, the engine still appears in `list_engines().mountable`, the refusal arrives only after the user has chosen it, and **one click in Settings puts it back** |
| No Gemini key, or no wheel ([AG-R-8](risks.md#ag-r-8), [AG-R-10](risks.md#ag-r-10)) | Keeps the SDK engine absent, and it is the closest thing to a Claude-only story the app has. It is the *absence of a credential*, not a decision anybody made or can audit |
| `mcp_servers` toggles | Cover user-configured servers. The consultant's is in-process and mounts before there is anything to toggle |

And the `agy` adapter mounts on `shutil.which("agy") is not None` with **no configuration consulted at
all**. A machine that has the CLI installed for any reason has the engine.

### The finding, which is [AG-16](#ag-16)'s and arrived one message after it

Until 2026-09-06 the consultant needed a Gemini API key, so a workplace that had never set one got no
Antigravity surface anywhere. AG-16 mounted the consultant on the `agy` binary plus an installed gate
instead — and `auto` prefers it — so **the same install now offers `second_opinion` and
`generate_image` inside every Claude turn**, with source code as their intended argument
([AG-7](#ag-7), [AG-12](#ag-12)).

Every such call still reaches the permission dialog, because those two tools sit on their own gated
MCP server rather than the ungated index one ([AG-5](#ag-5)) — so nothing is sent without a human
click. **That is not the same as a policy, and the difference is the whole of this entry:** the tools
are advertised to the model on every turn, the model will reach for them, and "the user approved it"
is exactly the outcome a workplace rule exists to make impossible rather than to rely on.

**A capability widened by a change is not automatically wanted by everyone the change reaches.** AG-16
was written from the position of an owner who wants the second engine and cannot pay for it; the same
default, on a machine that is not allowed a second provider, is a defect. Nothing in this directory
had a place to notice that, which is why this is a decision rather than a follow-up.

### The decision

**One key: `engines.enabled` in `app.json`, an allowlist of engine names, defaulting to all of them.**
When it does not name an Antigravity engine, that adapter does not mount, the selector does not offer
it, `switch_engine` refuses it — and **the consultant does not mount either**.

Three properties, each chosen against an alternative that looked simpler:

- **`claude` cannot be removed.** An empty allowlist, or one naming only engines this install does not
  have, would produce an application with no engine at all — a config typo costing the user the whole
  product, which is the failure `engines.master`'s fallback already exists to prevent. Claude is
  always enabled and a list that omits it is corrected with a warning.
- **The consultant follows the engine rather than getting its own switch.** It would have been one
  more boolean, and two switches for one question are two things that can disagree — the convergence
  this suite keeps choosing (§ C3 of the Claude queue, the merged tool tables, one `windowIsOpen`).
  "May this install reach Antigravity at all" is one question. AG-16's `engines.consultant` answers a
  different one — *which transport*, given that it may — so the two compose by intersection: the
  allowlist decides **whether**, the transport preference decides **which**, and naming a transport
  that is not enabled yields no consultant rather than an override.
- **It is `app.json`, not `engine.json`.** Same reasoning as `engines.master`: every key in
  `engine.json` is a Claude session option, and a cross-engine fact does not belong inside one
  engine's option file.

### A Settings toggle as well, and what it is not **(user, 2026-09-06)**

The user asked for the control to exist in Settings, and it does. The reasoning against was put and
the choice was made with it in view, so it is recorded rather than re-argued: **a control the user can
switch off is a control the user can switch back on**, so the toggle is a convenience for one person
on one machine and the file is the thing an organisation manages. A workplace that needs enforcement
ships `app.json` read-only or writes it from configuration management; the toggle then reflects a
state it cannot change, which is the honest rendering of a policy — the same shape as the gate panel
being absent on an engine that has no gate.

**That sentence needed the config layer to be true, and on 2026-09-06 it was not.** `app.json` was a
managed file, so the first start after any version change replaced it from the bundle and the policy
went with it — a Claude-only install became a two-provider install by being upgraded
([AG-R-13](risks.md#ag-r-13)). Read-only did hold, but by aborting the upgrade pass, which then
repeated on every start. Both were found by phase 11's verification and fixed on 2026-09-07: the file
is merged key by key against a pristine copy of the bundle, so a value configuration management writes
survives an upgrade while a default nobody touched still moves
([`../1-foundation/configuration.md`](../1-foundation/configuration.md#appjson-is-merged-key-by-key-commitmd-is-overwritten)).
Read-only is still a legitimate way to pin the file; it is no longer the only thing standing between a
policy and its own expiry date. **The general form is worth naming for whatever policy comes next: the
file a policy lives in is part of the decision, not an implementation detail of it.**

**The two halves take effect at different times, and the card has to say so**, because this is one key
with two consumers. The engine adapters are constructed at **startup**, so disabling is an
app-restart field and joins the restart confirmation's list. The consultant mounts when a **session**
is built, so it goes on the next session. Neither takes effect now, and a toggle that silently did
nothing until a restart is the failure the preference cards were given their disposition sentence for
([`../5-webapp/settings.md`](../5-webapp/settings.md) § *Preference Cards*).

### What this does not do, stated so it is not mistaken for more

It governs **what AIC⚡DC mounts**. It does not uninstall `agy`, stop the user running it in their own
terminal, or prevent an MCP server they configure themselves from reaching anything. It is not a
network control and must not be described as one: a workplace that needs traffic blocked blocks
traffic. What it removes is this application's own ability to reach a second provider — the engine,
the consultant, and the tools offered to the model — which is the part this repository owns.

### Exit criterion

With `engines.enabled: ["claude"]` in `app.json` on a machine that has **both** the `agy` binary with
its gate installed and a Gemini key with the wheel — the configuration where every other mechanism
would have mounted something — a freshly started server:

1. mounts no Antigravity adapter, so `list_engines().mountable` is `["claude"]`;
2. refuses `switch_engine("agy")` and `switch_engine("antigravity")` with a reason naming the policy
   rather than a missing binary, since "you have not installed it" would send an administrator to fix
   something that is not the cause;
3. builds a Claude session whose MCP servers **do not include** `aic-dc-antigravity` — asserted
   against the mounted server list, never against the log line, because a log line saying it was
   skipped is what a build that mounted it anyway would also print.

And the tripwire that keeps it true: a test asserting that **every** Antigravity-reaching mount point
consults the allowlist, so a future surface cannot be added beside them and inherit the old default.
That is the failure this entry was written about — a mount condition that answered `which("agy")` and
nothing else, correct on the day it was written and wrong the day the product met a workplace.

---

<a id="ag-18"></a>

## AG-18 — The gate's identity is a cgroup, not a conversation id

**Decided 2026-09-10, and it amends [AG-14](#ag-14) rather than reversing it.** The `agy` gate keeps
its shape — a global `PreToolUse` hook, a Unix socket per session, the shared `PermissionBroker`
behind it, and a passthrough for everything that is not ours. What changes is the question the hook
asks to decide *ours*: **on a systemd platform it asks the kernel which cgroup it is in, and only
falls back to the conversation registry when that answers nothing.**

### What forced it

AG-14 chose `conversationId` because it was the one field in the hook payload that could scope a
global hook to our own sessions — `workspacePaths` is empty in every captured payload, and
workspace-local `hooks.json` does not load headlessly. That reasoning was correct and remains correct;
it was also **complete only for conversations somebody tells us about**.

[AG-R-14](risks.md#ag-r-14) is the two cases where nobody can. `agy` starts a subagent *before* the
frame announcing it arrives, so the child's first call can beat the claim onto disk. And a subagent's
own frames never reach this host, so a subagent that spawns a further subagent announces the
grandchild to nobody at all. The second has no claim to be late with, which is the tell: this is not a
latency problem with a tighter fix available, it is the premise that **identity is something written
down in advance**.

### Why the kernel, and not a marker of our own

Two userspace schemes were designed and rejected before this one, and the way they die is the argument
for what replaced them. Both are recorded at length in [AG-R-14](risks.md#ag-r-14); in short:

| Candidate | Why not |
|---|---|
| An inherited environment marker | It is mutable data belonging to the process it identifies. [AG-R-11](risks.md#ag-r-11) already measured this agent reaching for `run_command` when a write was refused — and it is worse than the adversarial case, because `env -i`, build runners and `subprocess(env={})` scrub environments as ordinary practice, so it fails open on benign tooling |
| Walking the process ancestry | The same idea one step better, and still defeated by a standard double-fork |
| A private config root, so the hook exists only for our sessions and can fail closed | Self-contradictory: refusing an unknown conversation refuses *exactly the two cases this is about*, converting an unsupervised action into a denial of service against our own delegation. And the override has to travel by environment (the first row) or by argv (which a shell-spawned process does not inherit) |

cgroup v2 has neither weakness, because **membership is enforced by the kernel rather than carried by
the process**: an unprivileged process cannot move itself out, and every descendant is bound. Measured
before anything was built, because it was nearly free to measure — one scope, four descendants, each
printing its own `/proc/self/cgroup`:

| descendant | in the scope? |
|---|---|
| direct child | yes |
| subshell | yes |
| `env -i` (environment fully stripped) | **yes** |
| `setsid` double-fork | **yes** |

The last two are precisely the escapes that kill the marker design and its ancestry variant.

### The private config root, re-raised and re-rejected — 2026-09-10

> **Superseded in part by [AG-20](#ag-20) (2026-09-11).** The rejection below is specific to the
> `--gemini_dir` variant, because its whole weight rests on the override travelling by argv. A
> mount-namespace variant carries nothing on the command line and was measured containing all four
> escapes. Do not act on this section without reading AG-20.

Recorded because it was proposed again the same day, by a consultation that did not know this table
existed, and because the *measurements* that came with it are new even though the conclusion is not.

`agy` has an undocumented `--gemini_dir <path>` flag — absent from `--help`, present in the binary's
strings — and it works: `agy models` authenticated against a **fresh empty** directory, and hooks were
discovered and executed from `<dir>/config/hooks.json`. Two of the objections usually raised against
an app-owned config root do not survive measurement:

- **Authentication does not break.** It authenticated from an empty directory even with
  `DBUS_SESSION_BUS_ADDRESS=""`. Held as measured-on-one-machine, not as universal.
- **Workspace trust is not an unknowable schema.** It is `trustedWorkspaces`, a plain list of absolute
  paths, in `<gemini_dir>/antigravity-cli/settings.json` — a file with exactly three top-level keys
  (`model`, `permissions`, `trustedWorkspaces`). Seeding it is one list entry.

And the alternative that would make the flag unnecessary is confirmed dead at 1.2.0: identical probe
hooks placed at `.agents/hooks.json`, `.gemini/config/hooks.json` and `.gemini/hooks.json` inside a
git repo **never fired** under a headless run, and did not fire when the workspace was added to
`trustedWorkspaces` either. `sdk-surface.md`'s 1.1.25 finding stands unchanged three releases later.

**None of that touches the objection in the table above, which is the one that decides it.** A private
config root means the hook *exists only for processes launched with the flag*, and the flag travels by
argv. The two cases [AG-R-14](risks.md#ag-r-14) exists for — a subagent whose first call beats its own
announcement, and a grandchild announced to nobody — are exactly the processes that may not carry it,
and a shell-spawned `agy` inherits neither argv nor environment. The global hook plus kernel-enforced
cgroup identity fires for *everything* and then decides; a private root does not fire at all for what
escapes it, and cannot know it did not. **Ungated and undetectable is worse than gated and
passed-through**, which is the whole reason identity moved to the kernel rather than to a config path.

### The three properties this turns on

- **The registration precedes the thing it describes.** `AgyGateServer.start` publishes the unit → socket
  entry before `AgySession` spawns anything, so there is no race to lose: a conversation exists before
  we are told its id, and a scope does not exist until we make it. Everything the kernel later places
  inside — a subagent, a grandchild, a shell command's own subprocess — is covered by an entry that was
  already on disk.
- **Recognition is by registration, never by name.** A prefix test on `aic-dc-` would let any process
  in a scope somebody else named that way route into our dialog, which is a worse hole than the one
  being closed. `registry.scope_owner` matches against the entries this host wrote, and against
  `<unit>.scope` rather than the bare unit, so a longer unit sharing our prefix does not match.
  [AG-R-12](risks.md#ag-r-12)'s isolation property therefore holds by a stronger mechanism than it did:
  the user's own session sits in their terminal's spawn scope and is not in the directory.
- **It is consulted second.** The conversation lookup runs first and the cgroup question is the
  fallback, so a platform with no scopes never leaves the path that shipped in AG-14. That ordering is
  what makes this additive to a working gate rather than a rewrite of one, and there is a test named
  for it.

### What it costs on the platforms that cannot

`systemd-run --user --scope` is Linux with a running user manager. Phase 7 publishes macOS and Windows
artefacts, and on those `scope.available()` is `False`, everything degrades to conversation-id routing,
and **AG-R-14's two residues stand**. That is a per-platform gap rather than a design one, and this
entry does not pretend otherwise — it is stated in `scope.py`'s module docstring, where someone
porting will read it.

**What to do about those platforms is deliberately left open**, because both answers cost something a
decision should not spend silently. Denying a spawn that arrives from an already-claimed subagent
conversation closes the nesting case by refusing what cannot be gated — an amendment to
[AG-5](#ag-5), taking a capability away from the agent. Accepting the residue keeps the capability and
ships a gate that is weaker on two of three published targets than on the one it was measured on.
Neither should be chosen by whoever next touches this file without saying so.

### Exit criterion

**Met 2026-09-10, and by falsification rather than by a green log.** `scripts/probe_agy_cgroup_identity.py`
had already shown the mechanism working on two real turns — the hook subprocess inheriting the scope, a
subagent's calls carrying it, and a turn outside the scope reporting the terminal's own cgroup, which is
the control. That is not enough on its own: the registry was still running underneath, so a claim that
landed in time would print the same result.

So the criterion is `probe_agy_subagent_gate.py` **with `AgyGateServer.claim` stubbed to a no-op on both
the parent and the subagent**: all eight tool calls still reached the dialog, the subagent's seven
included, and the deny still left the target file byte-identical. Conversation claims were inert and
cgroup identity carried the load alone. A mechanism that is only ever measured with its predecessor
running is a mechanism whose contribution has not been measured.

---

<a id="ag-19"></a>

## AG-19 — The stop is a mechanism, not a request **(built 2026-09-11)**

**Decided 2026-09-10 after three rounds of consultation with Antigravity and eleven live probes.**
It amends [AG-14](#ag-14)'s cancellation story and reverses none of it.

### What was wrong with the old stop

`AgySession.cancel` starves a turn: from the moment ⏹ is pressed the gate refuses every tool call
with a reason naming the user's stop, and the agent reads those refusals and winds down. That is
honest about its own weakness — the module docstring says so — but the weakness is structural. **The
agent choosing to stop is not the same as the turn stopping**, and a turn producing only prose asks
permission for nothing and cannot be starved at all.

### What replaced it

The shipped `hooks.md` documents `PostInvocation`, which returns `terminationBehavior`. Measured
rather than assumed, in an isolated `--gemini_dir` so nothing of the user's was touched:

| Probe | Result |
|---|---|
| Do invocation hooks fire on a turn with no tools? | **Yes** — `PreInvocation`(0) → `PostInvocation`(0) → `Stop`, `terminationReason: NO_TOOL_CALL`, `fullyIdle: true` |
| Order within one invocation | `PreInvocation` → `PreToolUse` → tool → `PostInvocation`. **The tool call is resolved before `PostInvocation` runs** |
| Does `"terminate"` halt a loop? | **Yes.** Same prompt: 4 invocations without it (`run_command`, `find_by_name`, `view_file`), exactly 1 with it, ending `Stop / TERMINAL_CUSTOM_HOOK` |
| Is the conversation usable afterwards? | **Yes.** A second user event into the *same process* answered normally, `num_turns: 2`, with coherent memory of the aborted turn |
| `SIGINT` during prose | **Fatal** — `result status=ERROR`, EOF, exit 1, session gone |
| Cost of respawning instead | **3,762 ms** cold, 3,697 ms resuming by `--conversation <id>` |

So the stop is layered, and each layer does what only it can:

1. **`PreToolUse` denial** keeps protecting the working tree. Unchanged.
2. **`PostInvocation` returning `terminate`** ends the loop *mechanically*, whatever the agent
   concludes. The gate already holds the latched stop state; this is a second handler on the same
   socket reading the same flag.
3. **Killing the process** is demoted to an explicit, user-initiated escalation — never automatic,
   because it ends the session and costs 3.7 seconds to rebuild.

### The residual gap, kept open deliberately

`PostInvocation` fires *between* invocations, so **nothing stops token generation inside one
invocation**. A single-invocation prose answer runs to its natural end. This is not closed, and
closing it automatically would mean killing the process — 3.7s of dead session to save a few seconds
of text from a turn that holds no locks, runs no commands and touches no files. The turn is read-only
by construction; the honest handling is presentational: stop updating the view, badge it *stopped by
user*, let the stream drain into the warm process, and offer a separate force-reset for a genuinely
runaway generation.

> **All four are built as of 2026-09-12** — see *The presentational half* at the end of this
> decision. The mechanism's gap stays open on purpose; what changed is that a stopped turn now reads
> as stopped from the moment ⏹ lands rather than at the footer.

### Two corrections that came with it

- **`status: "SUCCESS"` with an empty response must not render as a completed answer.** A turn ended
  by the hook reports success — it means only that the loop exited without an unhandled error. The
  host reads `terminationReason: "TERMINAL_CUSTOM_HOOK"` and synthesises a cancelled state.
- **A stopped loop is not a stopped machine.** Termination does not cascade to detached child
  processes or in-flight subagents, so nothing may treat "the loop ended" as "everything ended".

### What this does *not* license

A `PostInvocation` handler is a second way into the gate socket, and [AG-R-12](risks.md#ag-r-12)'s
rule holds for it unchanged: every path prints, and none exits 0 with empty stdout. An invocation
hook that fails silently does not fail closed — it lets the loop continue, which is the *opposite*
direction from the tool gate's failure mode and the reason this is stated rather than assumed.


### Built, and what the build had to decide that this did not

Shipped 2026-09-11 with [AG-R-16](risks.md#ag-r-16)'s `Stop` handler, on the same registration. The
three questions the specification left to the writing, each answered in the direction that makes the
mistake visible rather than silent:

- **The event comes from argv, not from the payload.** The host answers a different shape per event,
  and `{}` — correct for an invocation hook — is the one shape `agy` reads as *allow* on a tool call.
  A payload permitted to name its own event could therefore ask for a tool call to be answered in the
  shape that waves it through. `hook.parse_argv` reads the event from the command `install` wrote,
  overwrites whatever the payload claimed, and treats **anything unrecognised as the gate**, which is
  the fail-closed direction rather than a tidy default.
- **A gate with no stop is `stale`.** An entry written before today has a working `PreToolUse` and no
  invocation handlers: the tree is still reviewed, and ⏹ would starve a turn while the panel called
  the gate current. That is the same shape of untruth as an ungated agent reporting itself gated,
  which is what the state exists to refuse — so `status` requires every handler, names the missing
  ones, and says in `detail` that the gate itself still works. It costs an upgrading user one click
  and it converges; calling it `current` would leave the mechanism unarmed and silent forever.
- **The footer is told, not derived.** A terminated loop reports `status: "SUCCESS"` with empty
  prose, so nothing on the stream distinguishes a stop from a turn with nothing to say.
  `AgySession.stream_turn` asks the gate after the frames and before the footer, and the answer
  reaches the browser as `cancelled` — a word the Claude transport already fills in, so the chat
  panel learns nothing about a third transport (AG-R-4).

**Measured against a control**, because a stopped turn ending proves nothing: a cooperative agent
ends a stopped turn too, which is exactly what the starvation this replaces relied on. Same prompt,
same stop point, same gate — 3 invocations when the host answers `{}`, **1 when it answers
`terminate`**. The full run is in
[`delivery.md` § Phase 12](delivery.md#phase-12--the-stop-becomes-a-mechanism-and-the-control-is-the-instrument-2026-09-11).

**The residual gap named above is unchanged and was not closed.** `PostInvocation` still fires
between invocations, so a single-invocation prose answer still runs to its natural end. What the
build adds is that the turn now *says* it was stopped rather than rendering as a blank success.

### The presentational half, built 2026-09-12

The paragraph above was accurate about the mechanism and incomplete about the experience. The gap it
describes was always going to be handled by *how the stopped turn reads*, and the specification had
already written the handling down — *"stop updating the view, badge it stopped by user, let the
stream drain into the warm process, and offer a separate force-reset for a genuinely runaway
generation"*. The force-reset arrived with [AG-R-16](risks.md#ag-r-16)'s `stop_ignored` card. The
other three had not been built, and the reason they had not is a single line: `stream_turn` called
`translator.note_cancelled()` **after** the frame loop. The pump learned about the stop when there
was nothing left to suppress, so a stopped prose turn streamed its entire answer and *then* said it
had been stopped.

The session now tells the pump the moment the latch is set, at the top of the loop and before the
frame is translated. Three things follow, and the freeze is only honest if all three hold:

- **The view stops.** Steps stop becoming events — prose, tool cards, subagent rows, the counters the
  footer renders. Frames are still read, so the process stays warm and the next turn costs nothing.
- **The meter does not.** Usage is still absorbed from every frame. The turn is still spending, and a
  cost the UI cannot account for is [AG-R-6](risks.md#ag-r-6)'s family — the freeze is of the screen,
  not of the accounting.
- **The prose does not come back at the end.** `agy` assembles the whole answer into
  `result.response` and the browser takes a settled message's content from it, so accepting it would
  freeze the screen for the length of the turn and then paste the complete reply in at the footer —
  a worse reading of the stop than never freezing. After a cancel the result's prose is refused and
  `response_text` falls back to the accumulated deltas, which is exactly what was on screen when ⏹
  was pressed.

A **`stop_acknowledged`** system card carries the badge, because the footer's own badge cannot appear
until the turn ends — which on the case this exists for is the thing taking the time. Without it the
freeze is indistinguishable from a hang: text simply stops arriving, which is also what a model
thinking looks like. It says the stop landed and the screen is final, offers no action, and raises no
toast; the escalation stays with `stop_ignored`, which appears only if the wind-down drags past
`STOP_OVERDUE_SECONDS`.

**What is still not closed is the mechanism**, and deliberately: token generation inside one
invocation cannot be stopped without killing the process, which costs 3.7s of dead session to save a
few seconds of text from a turn that holds no locks, runs no commands and touches no files. That
trade remains the user's to make, through the force restart the `stop_ignored` card offers.

<a id="ag-20"></a>

## AG-20 — The private config root returns as a mount namespace **(measured 2026-09-11, unbuilt)**

> **Superseded as the primary mechanism by [AG-21](#ag-21) (2026-09-11, one day later).** Every
> measurement below stands, and `bwrap` remains the right *hardening* layer. What changed is that a
> private config root needs no namespace at all: `agy` honours `HOME`. Read AG-21 first — the
> availability matrix below is a reason to keep `bwrap` optional, not a problem to solve.

**Raised 2026-09-11 in a three-round architecture consultation, and recorded because it reverses
the disposition of [AG-18](#ag-18) § *The private config root, re-raised and re-rejected*.** That
section is not wrong; it is now known to be about the wrong variant.

### What AG-18 actually killed

AG-18 rejected a private config root on one argument, and only one — **the override travels by
argv**. `--gemini_dir` does not reach an `agy` the model spawns through `run_command`, and does not
reach the two cases [AG-R-14](risks.md#ag-r-14) exists for: a subagent whose first tool call beats
its own announcement onto disk, and a grandchild announced to nobody. *Ungated and undetectable is
worse than gated and passed-through*, so identity went to the kernel instead.

The argument is sound. It is also specific to argv. A **mount namespace** delivers a private config
root with no flag on the command line at all, by the same kernel-enforcement property that justified
cgroup identity in the first place: bind a private directory over `~/.gemini`, and every descendant
resolves our hook because there is no other `~/.gemini` for it to find.

### Measured, on this machine, 2026-09-11

| Probe | Result |
|---|---|
| `unshare -rm` unprivileged | **Refused** — `write failed /proc/self/uid_map`. `kernel.apparmor_restrict_unprivileged_userns = 1`, the Ubuntu 24.04+ default |
| `bwrap` unprivileged | **Works** — it ships its own AppArmor profile. `0.11.1-1ubuntu0.1`, `Priority: optional`, installed **automatically** as a dependency of `libwebkit2gtk-4.1-0`, `xdg-desktop-portal` and `libgnome-desktop-*` |
| Bind a private dir over `~/.gemini` | **Works** — empty inside, host unchanged after. A `touch ~/.gemini/CANARY` inside left no CANARY on the host |
| Does auth survive an empty root? | **Yes** — a real turn authenticated against the subscription and returned its output. Credentials do not live under `~/.gemini` |
| Does the CLI use the mounted root? | **Yes** — it populated `brain/`, `cache/`, `conversations/`, `knowledge/`, `installation_id` inside it |
| Does a hook in `<private>/config/hooks.json` fire? | **Yes**, with a real `PreToolUse` payload for `run_command` |

And the four escapes, re-run against the namespace — the same four that killed the environment
marker and the ancestry walk in AG-18's table:

| descendant | sees the host `~/.gemini`? |
|---|---|
| direct child | no — sees ours |
| subshell | no — sees ours |
| `env -i`, environment fully stripped | no — sees ours |
| `setsid` double-fork | no — sees ours |

**A first run reported "hook never fired" and was wrong**: the probe's `hooks.json` used an invented
schema rather than the vendor's (`{"<name>": {"PreToolUse": [{"matcher": "*", "hooks": [...]}]}}`).
Recorded because the failure looked exactly like the mechanism not working, and a conclusion drawn
there would have been confidently backwards.

### Two things in the record that the payload contradicts

- **`workspacePaths` is not always empty.** [AG-14](#ag-14) chose `conversationId` because
  `workspacePaths` was empty in every captured payload. In this capture it is `["/tmp/nsprobe/work"]`.
  Whether that is 1.2.0 or the presence of `--add-dir` is not established, and the scoping decision
  does not rest on it, but the stated premise no longer holds unconditionally.
- **`transcriptPath` is on the payload**, confirming the README's unbuilt entry from a second capture.

### What the consultation converged on, and the one disagreement

Three rounds, `gemini-3.8-flash-high`. It conceded two of its own round-1 claims under measurement —
that the vendor CLI is inherently fail-open (it blocks on four of five failure modes; the fail-open
line is ours), and that `chat-panel/` had collapsed (34,407 lines is 18,112 tests plus 3,035 of
CSS-in-JS, leaving ~13.3k across 17 modules). Its causal argument survived intact and is the reason
this section exists:

> The hook is global → therefore it cannot fail closed without breaking unmanaged terminal sessions →
> therefore `|| printf '{"decision":"allow"}'` → therefore a runtime crash is a silent pass-through →
> therefore `status()` can only compare command strings, never observe execution.

That chain is the PyInstaller incident in [`risks.md`](risks.md) stated as a structure rather than as
an accident. Confined, each link breaks: nothing unmanaged enters the namespace, so the gate may fail
closed, so a broken interpreter halts the first tool call loudly instead of approving everything.

**The disagreement, left on the record rather than resolved.** It holds that `bwrap` must become a
hard prerequisite for the `agy` engine and the global hook deleted outright — that keeping it as a
fallback preserves the fail-open line, the cgroup classifier and the static attestation blindness,
and buys a bifurcated QA matrix. The position here is weaker: `bwrap` is `Priority: optional` and
arrives via desktop dependencies, so it is near-universal on a developer workstation and absent on a
stripped headless box, which is exactly where CI runs. Failing closed at the health check with an
actionable message is the honest version of its recommendation, and is what this repo's standing
instruction about missing commands already requires.

### If this is built

It retires rather than adds: `scope.py` and the cgroup lookup in `hook.py` become dead code, because
nothing that is not ours can reach a hook that exists only inside our namespace. Session identity can
then travel on the hook's own argv, which the namespace guarantees. Consultations take an ephemeral
root — they are one-shot by [AG-16](#ag-16) and pollute the user's `brain/` today. `agy`-as-master
needs a durable app-owned root, since `--conversation` resume state would live there.

**Not scheduled.** `agy`-as-master is rare in real traffic and the consultant is the load it actually
carries, so this is a correctness improvement to a path that works, not a fix to a path that is
failing.

<a id="ag-21"></a>

## AG-21 — The private config root is an environment variable, not a namespace **(measured and built 2026-09-11)**

**This supersedes [AG-20](#ag-20) as the primary mechanism, one day after AG-20 was written, and the
reason is worth more than the result: AG-20 solved a problem that a single environment variable already
solved.** The question "how do we give `agy` a private `~/.gemini`" was answered with a mount
namespace, and never with `HOME`. Nothing in this plan had asked whether the vendor honours `HOME` — so
`bwrap`, AppArmor, unprivileged user namespaces and a whole availability matrix were reasoned about at
length to obtain a property that `env HOME=…` delivers on every kernel. The pattern is not
"bwrap was wrong"; it is that **the cheapest mechanism was never probed**, and three rounds of
consultation went past it because both sides accepted the framing.

### Measured, `agy` v1.2.0, 2026-09-11

| Probe | Result |
|---|---|
| Does the config tree follow `HOME`? | **Yes, completely.** `HOME=/tmp/fakehome agy mcp add …` created `/tmp/fakehome/.gemini/config/mcp_config.json`; the real `~/.gemini/config` was byte-identical afterwards, verified by `diff` against a snapshot |
| Does a hook in the private root fire? | **Yes, with full arguments.** A canary at `<private>/.gemini/config/hooks.json` received `{"toolCall":{"name":"list_dir","args":{…}},"conversationId":…,"modelName":"gemini-3.8-flash-high","stepIdx":2}` |
| Is a `deny` from it honoured? | **Yes.** The model reported it could not run shell commands and answered in prose. No tool executed |
| Does the brain/transcript tree relocate too? | **Yes** — `artifactDirectoryPath` came back as `<private>/.gemini/antigravity-cli/brain/<conversationId>`, so it is the whole tree and not just the config file |
| Does auth survive an empty private `HOME`? | **Yes** — a real turn authenticated against the paid subscription from a root containing nothing but the canary hook. Credentials are in the login keyring over the session bus (`org.freedesktop.secrets`, `/org/freedesktop/secrets/collection/login`), addressed by `DBUS_SESSION_BUS_ADDRESS`, which is an environment variable and not a `HOME` path |
| Does `XDG_CONFIG_HOME` win over `HOME`? | **No.** With both set, the write landed under `HOME`; the XDG path stayed empty. `HOME` is authoritative for this tree |
| Does a repo-level `.gemini/config/` in CWD override it? | **No** for `mcp_config.json` — a planted `repo-level-canary` was not listed. Not yet proven for `hooks.json` specifically, and that is the one that matters |

### What this buys, and what it does not

`HOME` delivers every property the namespace was chosen for **as far as hook delivery and config
privacy go**, and one the namespace does not: it works where `bwrap` cannot.

- **Private per invocation**, so the user's own interactive `agy` is untouched — which removes the
  conflict of interest that forced the fail-open line in the first place (see `install.py`, and the
  reversal in [AG-20](#ag-20)).
- **No argv on the vendor command line.** It is `env`, not a flag: nothing to typo, nothing for the
  vendor to deprecate. That was the stated advantage of `bwrap` over `--gemini_dir`, and `HOME` has it.
- **No package, no AppArmor profile, no user namespace, no root, no seccomp flag.** Measured: in a
  default Docker container (v29.1.3, builtin seccomp, uid 0) `unshare --user --map-root-user` fails
  with `EPERM`, and only `--security-opt seccomp=unconfined` lifts it — a remediation that weakens the
  container to enable a sandbox, which is self-defeating. `HOME` needs none of it.

**What it is not is containment, and the distinction is the whole of it.** A hook is a callback
*inside the untrusted binary*; a mount namespace is a kernel boundary. With `HOME` alone, policy holds
only while the vendor routes every tool through `PreToolUse` and honours the verdict — and any code
that does execute can reach `/home/<user>/` by absolute path regardless of what `HOME` says. So:

- **`HOME` + fail-closed hook is the always-available primary mechanism.** Nothing fails closed for
  want of `bubblewrap`.
- **`bwrap --ro-bind / /` is optional defence in depth**, a tier reported through the capability
  descriptor, never a prerequisite. AG-20's measurements stand; its status changes from *the* mechanism
  to *the hardening*.

The fail-closed premise is already measured and is not new work: `agy` blocks the tool on timeout,
non-zero exit, malformed JSON and missing command, and allows only on exit-0-with-empty-stdout. Four of
five failure modes are safe, which is why the `|| printf '{"decision":"allow"}'` fallback can simply be
deleted once the root is private rather than replaced with something cleverer.

### Two roots, not one — and the reason is the hooks file

The consultant is not the only caller: `agy` also runs as a **master** engine with history and resume,
and the brain tree lives under `$HOME/.gemini/antigravity-cli/brain/<conversationId>`. A single shared
private root was considered and refused, because the two modes want *opposite* contents in the same
`hooks.json`: the master needs tool calls **allowed** and routed to the permission dialog, the
consultant needs them **denied**. One file cannot hold both, and a concurrent consultation during a
master turn would have them fighting over it.

- **Master:** one **stable** private root under AIC-DC's own state dir, so resume keeps working across
  restarts while still being isolated from the user's `~/.gemini`.
- **Consultant:** an **ephemeral per-invocation** root, seeded with a static fail-closed hook and
  removed in a `finally`. Concurrency becomes free, and a consultation cannot litter the master's
  history or read it.

A consultant hook that denies everything also needs **no socket and no daemon** — it can be an
immutable script emitting a constant `deny`, which removes the socket lifecycle, the readiness race
and the `sys.executable` resolution that caused the original incident.

### Measured at v1.2.1, 2026-09-11 — the round-3 probes

**The version moved under the decision.** Everything above was measured against v1.2.0; the installed
binary is **v1.2.1**, and every probe below was re-run against it. A decision whose evidence names a
version the machine no longer runs is a decision nobody can re-check.

| Probe | Result |
|---|---|
| Universal `PreToolUse` coverage | **Yes** at v1.2.1. `list_dir`, `run_command`, `view_file`, `read_url_content`, `search_web` and `invoke_subagent` all fire the hook and all honour `deny`. This was the gating unknown above — a tool that skips the hook is the failure that matters — and it is closed |
| Do subagents inherit the gate? | **Yes.** With `invoke_subagent` allowed and everything else denied, the hook logged `invoke_subagent, view_file, grep_search, list_dir, manage_task, send_message, view_file, manage_subagents`; every denial held and a planted canary was never read |
| `hooks.json` at repo level | **Not loaded**, across four paths. A hostile workspace planted `.gemini/config/hooks.json`, `.gemini/hooks.json`, `.agy/hooks.json` and `.antigravity/hooks.json`; only the root hook ran |
| Workspace skills | **Not loaded.** A planted `.gemini/skills/probe/SKILL.md` carrying a nonce never reached the model's answer |
| Does `HOME` survive `systemd-run --user --scope`? | **Yes**, and so do `DBUS_SESSION_BUS_ADDRESS` and `XDG_RUNTIME_DIR` — which is what keeps keyring auth working inside [AG-18](#ag-18)'s cgroup scope |
| Cost of an empty root | **~1.7 s and 17 MB** on first use (cold 9.12 s against a 7.42 s warm baseline), because the `bin/` helpers are re-extracted per root. It also creates `~/.cache/ms-playwright-go/1.57.0` |
| Cost of a **warm-seeded** root | **228 KB**, from symlinking `bin/` and `builtin/` alone — 17 MB → 228 KB, and ~1 s off the cold time. Nothing wrote back through the `bin` symlink |
| Is `XDG_CACHE_HOME` honoured? | **No.** With it set elsewhere, `agy` created `$HOME/.cache/ms-playwright-go/1.57.0` anyway and left the XDG directory empty. It is an empty marker directory costing nothing, so the variable is neither load-bearing nor harmful — it is simply not read |
| Teardown | **No race.** After the CLI exits no process holds the private `HOME` (checked through `/proc/*/environ`), and `shutil.rmtree` on the root succeeds immediately. The `finally` is safe as written |
| A hook runner that is simply missing | **Fails closed cleanly** — `exit 127`, tool denied, CLI exits 0, no crash and no hang |

**The warm-seed number is why the ephemeral root is affordable, and it refuted a position held here.**
A stable *shared consultant* root was argued for on cost grounds — 17 MB and 1.7 s per consultation
sounded like too much to pay — and the cost had never been priced against a seeded root. At 228 KB it
is not a trade-off at all, so the per-invocation root in § *Two roots* stands on measurement rather
than on preference.

**It also refuted the first version of this entry, written an hour earlier.** The warm-seed probe
symlinked `bin/` and `builtin/` **and** shared `XDG_CACHE_HOME`, and the saving was attributed to both.
Isolating the two shows the cache variable does nothing at all: `agy` does not read it. A compound
configuration measured once and written up as though each part had been tested is the same mistake this
directory keeps recording one layer out — the difference here is only that it was caught before the code
was written rather than after. **The seed is symlinks, and nothing else.**

**The symlinks point at a copy this app owns, not at the user's tree.** Symlinking straight into
`~/.gemini/antigravity-cli/bin` was measured and did not write back — no file under it was touched by a
seeded run. It is still refused, because "did not write this time" is not "cannot write": a vendor
upgrade re-extracting its helpers would do so *through* the symlink, into the tree the private root
exists to stay out of. The helpers are copied once into a seed cache under this app's own config
directory, and the ephemeral roots link at that.

**The missing-runner number is why the fallback is deleted rather than replaced.** The alternative on
the table was a structured deny — `|| printf '{"decision":"deny","reason":"…"}' $?` — which is a second
code path whose only output is a verdict the vendor already reaches on its own, and which has to survive
JSON-inside-shell-inside-JSON quoting to do it. Worse, it appends to whatever the runner already wrote:
a runner that dies *after* emitting a partial object produces concatenated output that is not valid JSON
at all. Internal faults are caught inside the runner and answered with a clean `deny`; external ones —
missing interpreter, killed process, bad path — are the vendor's to fail closed on, and it does.

**The environment allowlist, now that the load-bearing members are known.** `agy` is spawned with an
explicit environment rather than the parent's, carrying `HOME` (the target root), `PATH`,
`DBUS_SESSION_BUS_ADDRESS` and `XDG_RUNTIME_DIR` (auth), the locale, and the proxy and CA variables a
corporate network needs. Dropping `DBUS_SESSION_BUS_ADDRESS` breaks authentication outright, which makes
the allowlist a correctness constraint and not only a hygiene one against inherited `ANTHROPIC_API_KEY`
or `AWS_*`. `XDG_CACHE_HOME` is **not** in it, because it is not read.

### Built, 2026-09-11

`src/aic_dc/agy/roots.py` is the module, and its rule is that **every path is a function of a root**:
`vendor_dir(root)`, `brain_dir(root)`, `hooks_file(root)`. Exactly one function names the real home —
`user_root()` — and it is the seed *source*, never a destination; a test reads the module's own source
and asserts `Path.home()` appears once, because the fault being defended against is a second one
creeping back.

Two roots as specified: `<config_dir>/agy-roots/master` for the engine, and
`<config_dir>/agy-roots/consultations/c-XXXXXX` per consultation, removed in a `finally` and swept at
startup for the ones a killed process left. Both are warm-seeded by symlink at 228 KB. `agy` is spawned
through `roots.environment(root)` — the allowlist above, plus `HOME`.

Three things the specification did not contain, all of them consequences of the root rather than
additions to it:

- **`connect()` installs the gate instead of demanding it.** Installing into the user's own
  configuration was a permission with effects outside this app, so it had a button and no default.
  Installing into a directory this app made, for a process this app spawns, is not a decision. The
  Settings surface stays as a status read, a repair affordance, and the removal path for the old entry.
- **`install.installable()`**, because the consultant's availability check could no longer read a
  standing file — there is none until a consultation starts. The question moved from *is it installed*
  to *will it install*, same probes, one tense earlier.
- **`install.retire_global()`**, because this decision's stated benefit — the user's own interactive
  `agy` is untouched — is true of a new install and false of every upgraded machine until the
  pre-AG-21 entry comes out. It runs on connect and on the first consultation, unasked, since the entry
  is this app's and this app no longer reads it.

See [§ The root that had to be the only thing that knew where anything was](delivery.md#the-root-that-had-to-be-the-only-thing-that-knew-where-anything-was-2026-09-11),
which also records the two ways the *test suite* reached into the developer's home while passing.

### What is still not measured

- **Headless auth**, unchanged and still the gating unknown for a containerised deployment: an empty
  `HOME` authenticates *on a desktop with a session bus*, and a container typically has neither D-Bus
  nor a Secret Service.
- **The vendor's own tool table.** The subagent probe surfaced four names — `grep_search`,
  `manage_task`, `send_message`, `manage_subagents` — that [AG-5](#ag-5)'s table does not list. The gate
  is unaffected, because coverage is universal and the hook is handed the name whether or not this plan
  knew it; what is unmeasured is how many more there are.
- **What moving the master root does to 189 existing conversations.** Raised as
  [AG-R-21](risks.md#ag-r-21) rather than answered here, because it is a migration question and not a
  containment one.

---

<a id="ag-22"></a>

## AG-22 — Claude reaches `agy` over authenticated HTTP MCP, and the token carries the workspace **(measured 2026-09-11, built 2026-09-12)**

**Built 2026-09-12**, by [AG-26](#ag-26)'s listener and [AG-27](#ag-27)'s wiring: `mcp_config_file`,
`write_mcp_config` and `clear_mcp_config` in `src/aic_dc/agy/roots.py`, written per spawn from
`_offer_consultant` in `src/aic_dc/agy/service.py`. The header said `unbuilt` for a day after it was
not — corrected here, because this file is what a consultation is given as the plan of record, and a
stale `unbuilt` invites rebuilding something that exists.

**[AG-1](#ag-1) requires both directions and only one of them exists: `claude` can be master and has
no consultant path at all.** Closing that is a transport question, and it went through
[`.claude/skills/consult-agy`](../../.claude/skills/consult-agy/SKILL.md)'s convergence protocol framed
deliberately as *what is the cheapest mechanism* rather than *how do we build an MCP server* — because
[AG-21](#ag-21) is the record of what the other framing costs. This time the cheapest mechanism was
probed first, and the answer overturned the maintainer's proposal rather than the reviewer's.

### What was proposed, and why it was refused

The maintainer's position was to avoid MCP entirely: prepend a line to the turn's first message
advertising a shell command (`aic-dc --consult "…"`), let the model reach it through `run_command`, and
implement the flag as a thin JSON-RPC client back to this process with the RPC port passed in `agy`'s
environment. It is cheap in setup lines and wrong on five counts — four from the reviewer, the fifth
from the probe that followed:

- **Quoting.** A consultation carries diffs, stack traces and code. Through `run_command` the calling
  model must escape nested quotes, backticks, `$()` and `$VAR` correctly, in a shell string it composes
  itself. An MCP argument is a JSON string and the escaping is a serialiser's job.
- **`ARG_MAX`.** A 300-line diff in an argv string meets the OS argument buffer.
- **Schema priors.** A native tool schema outranks a prompt preamble under context load: a
  preamble-advertised command gets forgotten, misspelled, `--help`'d, or printed in a fence instead of
  run. Recorded as a plausible prior rather than a measurement — neither side measured it, and it is
  moot now.
- **Three failure modes the design did not name.** The port in `agy`'s environment is inherited by
  every `run_command` child, so any test or build script in the working tree can reach it.
  `run_command` is synchronous, so a 60s consultation blocks the master's own turn and may hit a tool
  timeout. And on cancel `agy` kills the child, the socket drops, and this process keeps spending the
  subscription on an answer nobody will read.
- **It has nowhere to put a credential.** This is the one that settles it, and it is the second row
  below.

### Measured, 2026-09-11

| Probe | Result |
|---|---|
| Does `agy` speak MCP over anything but stdio? | **Yes, and with arbitrary headers.** `agy mcp add --help`, v1.2.0: `--type` takes `'stdio' or 'http'`, `<commandOrUrl>` is *"the URL for an http server"*, `--header`/`-H` is *"HTTP header Key: Value (repeatable)"*, and the shipped example is `agy mcp add --header "Authorization: Bearer TOKEN" api https://example.com/mcp` |
| Does this server's RPC listener authenticate anything? | **No.** `rpc.py` binds `127.0.0.1`, and its own comment says the `host` argument is *"currently recorded but not passed through to jrpc-oo"*. No token, no origin check, no handshake secret. The port is found by scanning and written to no file |
| Where does a private-root `mcp_config.json` land? | Already measured in [AG-21](#ag-21): `HOME=/tmp/fakehome agy mcp add …` writes `/tmp/fakehome/.gemini/config/mcp_config.json` and leaves the real tree byte-identical |

**The second row is why the first one decides it.** An endpoint that can spend the account's Claude
subscription, reachable on an unauthenticated localhost port, is a capability handed to every process
on the machine. `--header` is therefore load-bearing rather than decorative — and the shell variant had
no header, no handshake and no file, so there was nowhere to put a secret at all. Note which way this
cuts: the port is *not* a secret today and cannot become one by being hidden, so the environment-leak
objection is weak on its own terms. What has to exist is the **credential**, and only one of the two
mechanisms has a place for one.

### The mechanism

- **A second listener, not the existing one.** Bound `127.0.0.1:0`, so the OS allocates the port and
  nothing scans for it. `rpc.py` is WebSocket JSON-RPC over `jrpc-oo` and MCP is HTTP; wedging an
  authenticated path into an unauthenticated listener produces a boundary nobody could state.
- **The config is written per spawn**, into the private root [AG-21](#ag-21) already provisions,
  carrying that spawn's port and a freshly minted token. This composes with AG-21 § *Two roots, not
  one* rather than adding a mechanism: the master's stable root gets a config naming the live port, the
  consultant's ephemeral root goes away with the invocation.
- **The token carries the workspace.** The server holds `token → {repo_root, session_id}` in memory and
  resolves the caller's repository from the `Authorization` header. Two repositories consulting
  concurrently are two tokens, and **the model is never asked which workspace it is in** — a question it
  could answer wrongly, and [AG-R-3](risks.md#ag-r-3) is about writes escaping the repository on exactly
  that kind of answer.

### What it deletes

The costed plan for this work assumed a spawned stdio MCP server, and every part of that assumption was
expensive: a new process, a new entry point, and a second holder of the Claude credential. The last is
the one that mattered. This process is the **sole** holder of a single-use refresh token by design, and
[R-14](../plan/risks.md#r-14--two-refreshes-race-for-one-single-use-refresh-token) was open on two
in-process callers racing inside the refresh margin; a separately spawned server would have added a
third that no in-process lock could reach. Serving MCP from the process that already holds the
credential removes that case entirely. R-14's lock was a prerequisite of this work and it stayed a
lock rather than becoming an IPC design — **built 2026-09-11**, a process-wide mutex with the whole of
`ensure_fresh()` behind it. The decision above is what kept it that cheap: had the stdio server survived,
the same hazard would have needed a cross-process lock and a story about what happens when the other
process dies holding it.

### Still unmeasured, and honestly so

- **Whether the vendor reads `mcp_config.json` only at start.** A per-spawn rewrite assumes it does, and
  assumes no *concurrent* `agy` is reading the same root — which AG-21's two-roots split makes unlikely
  rather than impossible.
- **Whether `call_mcp_tool`'s hook payload carries the inner server and tool names**, or only the outer
  proxy name. The gate classifies `call_mcp_tool` as `exec` and so fails closed either way (`agy/tools.py`:
  *"arbitrary tool by proxy … must not assume is read-only"*), so this decides the dialog's **wording**,
  not its safety. It needs one live authenticated turn against a canary hook, and is not a prerequisite.
- **Whether a bearer token at rest in the private root is acceptable.** The alternative is the
  environment, which is what leaks to every shell child; a `0600` file inside a `0700` root is the better
  of the two, and inside a consultation the `StaticPolicy` denies the file tools that could read it. That
  is an argument, not a measurement.

<a id="ag-23"></a>

## AG-23 — A stalled client is evicted, not rehydrated **(measured and built 2026-09-11)**

**The question.** [AG-R-19](risks.md#ag-r-19)'s sender needs an overflow policy: what happens to a client
whose queue fills because it is not draining its socket. The plan of record said *tell it to rehydrate*,
on the reasoning that a dropped event is a permanently missing row nothing reports, whereas a fresh
snapshot is self-correcting. [AG-R-20](risks.md#ag-r-20)'s gate was built the same morning specifically to
make that rehydration safe.

**The answer: neither drop nor rehydrate — close the socket with an explicit code and let the existing
reconnect path do it.** Rehydration over the event channel is not a policy that degrades under load. It
is incoherent, and the measurement is what makes that plain.

**Why it cannot work, stated as a construction rather than as a risk.** Overflow is *defined* as the
client not consuming its socket — that is the only thing that fills the queue, since
`transport.write()` never refuses and the serialised sender only blocks when `drain()` does. So the
channel through which the snapshot would be delivered has, by construction, **zero throughput at the
moment the snapshot is needed**. Sending a 24.7 MB cure down the blockage it is curing is not a loop that
diverges; it is a loop that never starts. This holds at any snapshot size and any link speed, which is
why it is recorded here as a decision rather than as a tuning parameter.

**The two mechanisms would have defeated each other.** The gate holds live events until the snapshot
lands, with a 5 s deadline and a 500-event ceiling so it cannot wedge. Against a rehydrate-on-overflow
policy those escape hatches stop being emergency exits and become the routine path: the deadline expires
while a snapshot crawls down a socket nobody is reading, the gate releases, and 500 buffered events apply
to the *pre-snapshot* baseline — after which the snapshot lands and clobbers them. **Early release is
worse than no gate at all in that case**, because it interleaves two inconsistent views of the world
instead of merely overwriting one with the other. The recorded justification for the escape hatches —
"releasing early is no worse than the behaviour before this gate existed" — was sound for the ordinary
reconnect it was written for and false for the case this policy would have created.

**Measured, so the numbers are not guessed.** `JSON.parse` of a real 24.7 MB transcript takes **43 ms** in
V8, and `JSON.stringify` **71 ms** — so parse cost is *not* the problem, and a reviewer's prediction that a
>100 ms main-thread freeze would starve socket reads is refuted. On healthy loopback the gate's 5 s
deadline holds comfortably. The failure is entirely in the transfer, and only in the one case where
transfer has stopped. Session sizes on this machine: 24.7 MB largest, 382 sessions totalling 345 MB.

**What eviction gets right that the alternatives do not.**

- **It keeps the rule.** No consumer may be load-bearing. A client that has stopped reading has already
  failed the contract; keeping it attached and attempting a repair in-band spends server memory on a peer
  that is not listening.
- **It is loud.** A close with an explicit application code and a client banner is exactly the
  "loud degradation over silent corruption" this register keeps asking for. A client thrashing between
  rehydrations is the other thing — broken, with nothing saying so.
- **It reuses a path that already exists and is already gated.** Reconnect tears down client state,
  opens a fresh socket, requests the baseline behind [AG-R-20](risks.md#ag-r-20)'s gate, and resumes. There
  is no mid-stream interleaving of deltas and snapshots, and therefore no split-brain state space to
  reason about. **This is what the gate is for, and eviction is what makes the gate's escape hatches
  emergency exits again rather than the common case.**

**A consequence for the sender: the queue is a strict FIFO and nothing in it may be clever.** A reviewer
argued the per-client queue justifies coalescing `streamChunk`, prioritising `permissionRequest` ahead of
backlogged traffic, and shedding low-value events under congestion. All three are forbidden here, and the
reviewer withdrew them when the rules were put to it. Prioritising a `permissionRequest` ahead of the
`toolUse` that motivated it shows a dialog asking about something the user has not been shown —
the same causal inversion [AG-R-19](risks.md#ag-r-19) already corrects on the engine side. Coalescing is
only lossless if every reducer is append-only, which is unverified. Dropping is silent loss by
definition. **The sender earns its place on transport grounds alone** — Probe B below — and does not need
queue acrobatics to justify itself.

**Also settled: the acknowledgement goes, rather than being bounded.** Server-to-client events become
JSON-RPC *notifications* — no `id`, no reply, no future, and no 120 s `timeout_handler` task per event.
Nothing reads the result today, delivery confirmation at the application layer confirms only that a
browser's event loop ran, and liveness is already available twice over: the websocket's own ping/pong, and
the write-buffer depth that Probe B shows flags a stalled peer within ~19 frames.

**Built 2026-09-11, in `src/aic_dc/broadcast.py`.** `ClientSender._evict` warns with the client's queue
depth and byte count, closes with `CLOSE_CODE_QUEUE_OVERFLOW` (4001, private-use range — `collab` already
uses 1008 for a denied admission, and this is a different thing) and drops the backlog. The webapp's
`remoteDisconnected` already calls `_scheduleReconnect`, so the reconnect path this decision relies on
needed no change: the evicted client comes back, asks for `get_current_state`, and applies it behind
[AG-R-20](risks.md#ag-r-20)'s gate.

One thing the eviction path had to learn the hard way. `await ws.close()` on a peer that is not reading
its socket hangs for the same reason `ws.send` does — the close *handshake* waits for a reply the peer
will not send. Evicting by awaiting a close would therefore have traded one stuck task for another. The
close frame goes out under a two-second `wait_for`, and the transport is aborted when that expires.

The strict-FIFO consequence is enforced by construction rather than by a test: the queue is a `deque` and
the only operations on it are `append` and `popleft`. There is nowhere for a coalescer or a priority to
live, which is the point.

## AG-24 — The consultation transport, measured end to end **(measured 2026-09-12; the transport it decided was built the same day)**

**The transport these measurements decided was built on 2026-09-12** — see [AG-26](#ag-26) and
[AG-27](#ag-27). This entry stays a measurement record rather than a build record, which is why its
header no longer says `unbuilt`: nothing here is outstanding work.

[AG-22](#ag-22) chose authenticated HTTP MCP from a `--help` text and two probes. Choosing the mechanism
was the easy half. This entry is what five rounds of
[`.claude/skills/consult-agy`](../../.claude/skills/consult-agy/SKILL.md) and a scratch server on
`127.0.0.1` established about how that mechanism actually behaves — including three facts that decide
build details, and two that refute things a reviewer and this maintainer both believed.

### Measured

| Question | Result |
|---|---|
| Which MCP dialect does `agy` speak? | **Streamable HTTP.** SSE is offered by the config but the client drives the HTTP app |
| Does the bearer header survive? | **Yes**, intact, on every request including the initialise handshake |
| Config key | **`serverUrl`**, not `url`, alongside a `headers` object, in `$HOME/.gemini/config/mcp_config.json` |
| Protocol negotiation | Falls back `2026-07-28` → `2025-11-25` on a 400 |
| **MCP client timeout** | **Exactly 3m0s.** 60s succeeded (1m12s wall); 180s failed at 3m11s with `MCP tool call to server "probehttp" timed out after 3m0s: context deadline exceeded` |
| What `agy` does at the deadline | POSTs a cancellation notification, which the server 202s. **The scratch server ignored it and the tool ran to completion** |
| Consultation latency, `claude_agent_sdk.query()` | **2.6–20.3s** across five runs, longest on a 2700-character answer |

**The timeout is the number the design turns on.** A reviewer called an unmeasured client timeout *"your
most dangerous critical path risk"* and predicted 10s or 30s, which would have collapsed the synchronous
`second_opinion` contract into an asynchronous polling architecture MCP supports poorly. At 3m0s against
a 20s consultation the contract holds with roughly five times headroom once `agy`'s own turn overhead
(~11s, measured as the delta between a 60s sleep and its 1m12s wall time) is counted. No polling design
is needed. The reviewer was right to refuse to defer the probe and wrong about what it would find, and
neither of us could have known which without running it.

**The cancellation notification is load-bearing and easy to miss.** `agy` does the correct thing at its
deadline; the scratch server did not, and logged `done after 180.0s` where it should have logged
`CANCELLED`. Left that way, a timed-out consultation keeps a `query()` subprocess running and keeps
spending the subscription on an answer nobody will read — the *same* failure this decision's parent
rejected the `run_command` design for, reappearing on the transport that replaced it. Cancellation must
reach the invocation's cancellation token. Two constraints on how, both from the reviewer and both
accepted: it fires on the **explicit JSON-RPC notification only, never on a socket drop**, because a
loopback reset or a recycled keep-alive is not an intentional cancellation and treating it as one
rebuilds exactly the sink-detachment defect this project already fixed; and the original request must
still complete with a valid JSON-RPC error rather than a dropped connection.

### `agy` does not name MCP tools, and a gate that assumes it does enforces nothing

The sharpest finding, because it is the shape of a defect this project has already shipped once. A live
`PreToolUse` payload for an MCP call:

```json
{"conversationId": "bc8a510a-…", "modelName": "gemini-3.8-flash-high", "stepIdx": 4,
 "toolCall": {"name": "call_mcp_tool",
              "args": {"ServerName": "probehttp", "ToolName": "probe_ping",
                       "Arguments": {"message": "TURN-ONE"}}}}
```

**Every MCP tool arrives as `call_mcp_tool`**, with the server and tool in the *arguments*, under keys
capitalised the way the wire spells them. A quota or a policy written as `tool_name == "second_opinion"`
matches nothing, falls through to the default branch, and enforces nothing — while a unit test that
drives the handler with a synthetic `second_opinion` event passes. That is
[AG-R-13](risks.md#ag-r-13)'s string-comparison failure reproduced on a new seam. The key is
`(args.ServerName, args.ToolName)`, and a `call_mcp_tool` whose arguments do not parse must deny.

**And every MCP call is two hook events, not one.** At `stepIdx: 2`, before the call, `agy` reads the
tool's JSON schema off disk as a first-class `view_file` against
`…/antigravity-cli/mcp/<server>/<tool>.json` — a path *outside the workspace*, under its private config
root, and cached thereafter (turn two showed no schema read). Two consequences. A quota counting hook
events rather than `call_mcp_tool` events would be exhausted by the schema read before the call it meant
to govern ever ran. And `tools.py` classifies `view_file` as `read` with no path scoping, so this works
today by accident: the day a policy scopes reads to the workspace, MCP discovery breaks, and it breaks
as *"the model didn't call the tool"* rather than as a denial anybody can see. The schema directory
belongs on an explicit allowed-read list, admitted by policy rather than by omission.

**Built on 2026-09-14, and it changes no behaviour today.** That is the honest description: a denied-read
entry can only arrive from the user shift-clicking a repository file, so no path a user can currently name
is inside the config root, and the schema read is admitted either way. What exists now is the tripwire, so
the day reads *are* scoped the admission is already stated rather than needing to be rediscovered from a
consultant that quietly stopped calling tools. `roots.mcp_schema_dir(root)` names the directory,
`AgyGateServer` takes a `config_root`, and `decide()` allows a `view_file` whose resolved target sits
**inside** it before the denied-reads check runs.

Three parts of that are choices rather than plumbing. The allowance names
`…/antigravity-cli/mcp` and **not the vendor directory or the root**, because
`<root>/.gemini/config/mcp_config.json` holds the bearer token that buys consultations on the user's Claude
subscription — buying schema reads with a wholesale admission would put that credential inside the same
grant. The path is **resolved before** the containment test, so `…/mcp/../config/mcp_config.json` is
denied rather than admitted by string prefix; `strict=False`, because `agy` writes a schema it has not yet
written and a check that required the file to exist would deny the first call of every session. And the
admission is gated on `self._policy is None`, so **a consultation gets no `config_root` at all**: the
static-policy header tells the consultant it has *"no tools and no repository access"*, and a read granted
around the side of that would make `_no_tools_or_fail`'s promise false in exactly the direction nobody
would check.

### Two beliefs refuted, kept because the refutation is the useful part

- **`tools=[]` does not make Claude refuse.** The reviewer predicted the CLI's baked-in prompt would
  leave the model answering *"I don't have access to tools to read the codebase"*, and required that our
  system prompt **completely overwrite** the base prompt. Measured both ways: with an adversarial system
  prompt, 20.3s, `terminal='completed'`, `turns=1`, 2739 characters of prose; with **no system prompt at
  all** — the exact condition called unsafe — 15.1s, `completed`, `turns=1`, 2238 characters. One turn
  each also retires the `max_turns=1` and `interrupt=True` questions left open in
  [`blank-sheet-architecture.md`](../7-future/blank-sheet-architecture.md).
- **A private `$HOME` does not cost `agy` its Google auth.** Already recorded in `roots.py`, restated
  because a reviewer proposed it again: credentials live in the login keyring reached over the session
  bus, so `DBUS_SESSION_BUS_ADDRESS` and `XDG_RUNTIME_DIR` in `PASSTHROUGH` are the load-bearing part.

### Where the allow-rule lives, for anything that drives `agy` headlessly

Not on the shipping path — this host spawns `agy` with `--dangerously-skip-permissions` precisely so its
own hook is the only gate — but every probe and test harness needs it, and both halves are
counter-intuitive. The grammar is **`mcp(<server>/<tool>)`** with `mcp(*)` as wildcard, extracted from
the binary, whose own examples are `mcp(*)`, `mcp(chrome_devtools/*)` and
`mcp(chrome_devtools/evaluate_script)`; `mcp(<server>)` alone is malformed and fails **silently**, with
the same message as no rule at all. The file is **`$HOME/.gemini/antigravity-cli/settings.json`** —
bisected against five candidates, with `.gemini/settings.json`, `.gemini/config/settings.json`,
`.config/antigravity/settings.json` and `.antigravity/settings.json` all failing. Note the directory: the
hooks file this host installs is at `.gemini/config/hooks.json`. Two vendor config files, two
directories, and the natural assumption that they share one is wrong.

## AG-25 — The Claude consultant's isolation is two independent mechanisms, because one of them is undocumented **(measured and built 2026-09-12)**

**Built 2026-09-12** as `src/aic_dc/claude_code/consultant.py`, whose module docstring carries both
mechanisms and the measurement behind each.

Step 2 of [`blank-sheet-architecture.md`](../7-future/blank-sheet-architecture.md) is a Claude
consultant built on `claude_agent_sdk.query()`. The consultation contract is
[AG-16](#ag-16)'s: one shot, no history, no tools, prose out. On the SDK the tool half is a single
option — and the interesting question turned out not to be tools at all, but what the consultant *reads*.

### `tools=[]`, not `allowed_tools=[]`

`allowed_tools=[]` is a **literal no-op**: `subprocess_cli.py:597` guards the flag with
`if effective_allowed_tools:`, so an empty list emits no flag and the CLI keeps its defaults. `tools`
is the option with the empty-list contract — `if self._options.tools is not None:` at line 582 emits
`--tools ""` — and the SDK's own docstring says so: *"`[]` (empty list) — Disable all built-in tools…
To restrict which tools the model may call without being prompted, use `allowed_tools` instead."* A
consultant written with the wrong one of these is ungated and nothing says so.

### The reading half, and why one flag is not enough

`setting_sources=[]` is the documented control for filesystem settings — the docstring is explicit that
`None` *"loads all sources (matches CLI defaults)"* and that `"project"` is what loads `CLAUDE.md`. So
the default is the dangerous one, and the fix is one field rather than the sterile temp directory a
reviewer prescribed. Measured against a planted repository — a nonce in `CLAUDE.md`, an instruction to
open every reply with a nonsense word, a distinctive branch, a modified file and an untracked file — the
consultant answered exactly `NO GIT CONTEXT`, quoted nothing, and never used the nonsense word.

**We are using the sterile directory anyway, and the reason is the point.** The reviewer's stated reasons
were both refuted: a real repository costs 8 `git` invocations against an empty directory's 3, and on
this repository (1860 commits, 611 tracked files) every one of them — `status --short`, `log --oneline
-n 5`, the 7-day `log` over `.claude/skills` — measures **sub-10ms**, which is noise beside a 20s
consultation. The real reason is that `setting_sources` is documented to govern *settings files and
`CLAUDE.md`* and says **nothing** about the git environment block. That the block is suppressed too is
emergent behaviour measured on one SDK version, undocumented and free to change in a patch release — and
if it changes, the symptom is a consultant that quietly starts receiving this repository's state with
nothing anywhere saying so. That is this directory's recurring defect, and the standing lesson is
*assert on the artefact, not on the mechanism*. So: sterile `cwd` **and** `setting_sources=[]`, neither
load-bearing alone.

The sterile directory only works if it is topologically detached, which is the reviewer's correction and
is accepted: it must not live inside the repository tree, or git walks up and finds `.git` regardless of
`cwd`, and `GIT_DIR`/`GIT_WORK_TREE` must be stripped from the consultant's environment or they override
`cwd` outright.

### The identity that leaks, and the test that must not be believed

The consultant is told the **user's email address** and today's date regardless of `setting_sources`; it
volunteered as much unprompted (*"The only context I've received is your email address and today's
date"*), and `git config --get user.email` is one of the calls made in the `cwd`, so a repository with a
work identity in its local git config discloses that one.

A reviewer held that this was removable — `GIT_CONFIG_GLOBAL=/dev/null` and `GIT_CONFIG_SYSTEM=/dev/null`
*"eliminates git-derived identity disclosure"*. **Measured, and it is not.** A consultation run with a
sterile `cwd`, both of those set, and `GIT_DIR`/`GIT_WORK_TREE` neutralised, asked what email address its
context contained, answered:

```
flatmax@gmail.com
```

So the identity comes from the authenticated account profile, not from git, and no environment hygiene
reaches it. It is recorded here as a property of the consultant rather than mitigated, because the honest
version of this entry is the one that says which exposures remain.

The environment hygiene is still worth doing, and two details of it were measured rather than assumed.
`ClaudeAgentOptions.env` **merges over** the inherited environment — `subprocess_cli.py:809` builds
`inherited_env` and then spreads `options.env` across it — so a variable cannot be deleted, only
overridden; `GIT_DIR=""` is enough, because git reports `fatal: not a git repository: ''` rather than
falling back to a search. And `GIT_CEILING_DIRECTORIES`, which the same reviewer prescribed as the stop
for upward traversal, **does not stop it**: from a subdirectory with the ceiling set to that
subdirectory, `git rev-parse --show-toplevel` still resolved the parent repository. The control that
works is the sterile `cwd` being genuinely outside the tree.

**The regression test must not ask the model.** A test that plants a nonce and asserts the consultant
cannot repeat it uses a stochastic oracle as its assertion harness: if a future SDK reopens the channel
but the model declines to quote the nonce for reasons of its own, the test passes while the channel is
wide open — *the thing was broken and nothing said so*, arrived at by the route that was supposed to
prevent it. The artefact is the **outbound request body**. Capture it and assert the nonce is absent
from the bytes. That assertion is mechanical, has no temperature, and is also what settles whether
`--tools ""` removes the tool declarations from the prompt or merely refuses their execution — a
question a reviewer raised about the `agy` consultant, where the tool set is the binary's and the hook
is genuinely the only layer, and then generalised to this one, where it is measurable rather than
arguable.

---

## AG-26 — The consultation listener, as built **(measured and built 2026-09-12)**

**The question.** [AG-22](#ag-22) chose the mechanism — a second HTTP listener in this process, a bearer
token per `agy` spawn, a per-spawn `mcp_config.json` — because the `run_command` design it replaced had
nowhere to put a credential. [AG-24](#ag-24) measured the transport. This entry is what survived contact
with the implementation, and it is mostly a list of things that turned out to be the opposite of the
obvious choice.

**Built:** `src/aic_dc/claude_code/consult_listener.py`, `tests/test_consult_listener.py` (26 tests, all
driven through a real MCP client against a real socket rather than by calling the handler in-process —
every property worth having here is a property of the wire, and an in-process test would pass just as
happily with the middleware detached).

### The five things that were measured rather than chosen

**Stateful, never stateless.** `stateless_http=True` issues no session id, so a cancellation arriving on
its own POST has no session in which to find the in-flight request: measured, the notification is 202'd
and dropped, the tool runs to completion, and *the original request is never answered at all*. Stateful
routes it, fires the handler's cancel scope immediately, and completes the original request with
`{"code":0,"message":"Request cancelled"}`.

**A dropped socket is not a cancellation**, and that is what makes the above safe rather than fragile: in
stateful mode the transport outlives any single POST, so a dropped connection leaves the consultation
running. Only the explicit notification stops it.

**Uvicorn steals the host's signals.** `Server.serve()` calls `signal.signal()` for SIGINT *and* SIGTERM
whenever it is on the main thread, replacing this application's handlers for the listener's whole
lifetime. A one-method `capture_signals` override suppresses it and the server still serves; the cost is
that nothing but `aclose()` can stop it, which is correct for an embedded listener.

**The port must exist before the config naming it is written.** Handing `port=0` to uvicorn makes the
port unknowable until its startup has run, and the config is written at spawn time — the obvious ordering
is a race whose losing side is a config file pointing at port 0. A pre-bound socket handed to
`serve(sockets=[sock])` gives the port synchronously. Measured (P5): that listening socket does **not**
leak into the `agy` child — `child fds=3, socket-like=0`, listener inode absent.

**`access_log=False`, but not `log_config=None`.** The access handler streams to `ext://sys.stdout`, so at
any level below `error` it puts a line per request on the host's stdout. Switched off explicitly rather
than by relying on the log level, which a later debugging change would silently undo. The companion claim
— that embedding uvicorn clobbers the host's logging — was **refuted**: `disable_existing_loggers=False`,
and the app and root loggers are untouched.

### The stop button did not stop anything, and the hooks cannot see it

Measured hook timeline around a 45-second in-flight MCP call:

```
PreToolUse      view_file        +0.0s
PostInvocation                   +0.0s
PreToolUse      call_mcp_tool    +2.0s
        <-- 45 seconds of complete hook silence -->
PostInvocation                   +47.0s
Stop                             +48.8s
```

AIC-DC's ⏹ is not a process kill: it latches a gate that refuses *subsequent* tool calls and answers
`terminate` at the next `PostInvocation`. Around an in-flight MCP call no hook fires at all. Combined with
the dropped-socket measurement above, and with `agy` sending its own cancellation only at its 3m0s
deadline, the consequence is that **pressing stop during a consultation stopped nothing** — the stop was
queued behind the very thing it was stopping, and the subscription kept being spent on an answer nobody
would read. This is precisely the failure [AG-22](#ag-22) rejected the `run_command` design for, arriving
on the transport that replaced it.

The fix is in-process and does not touch the wire: `cancel_session(session_id)` stops the consultation
directly. It goes through `ClaudeConsultant.cancel()` rather than round it, because `cancel()` flags
itself before cancelling and so converts its own cancellation into a typed `ConsultationError` — and that
distinction is the only way the handler can tell *"the user stopped this"* from *"something cancelled
**me**"*. Those two must never be answered the same way, which is the next entry.

### A cancellation must never be answered with a success

The handler catches `ConsultationError` and answers with text, because a stopped consultation is a result
the caller can read. It catches `asyncio.CancelledError` and **re-raises**, because reaching there means
something cancelled the handler itself — `agy`'s own deadline notification, or ASGI teardown — and
answering that with a cheerful 200 tells the caller its cancellation failed, while putting words in the
consultant's mouth: to a model, a successful tool result reads as Claude's considered advice.

Two things in that branch are non-obvious and both are measured:

- **Nothing in it may `await`.** Once the enclosing cancel scope has fired, the next await point re-raises
  before its body runs, so awaited tidy-up is tidy-up that silently does not happen. The first version
  awaited `consultant.cancel()` there and the consultation was never stopped.
- **The inner task must be cancelled explicitly.** It is scheduled with `ensure_future`, so cancelling the
  handler does not touch it; left alone it runs on unreferenced, spending the subscription with no handle
  anywhere able to stop it.

The test for this drives the raw `notifications/cancelled` frame. `ClientSession(read_timeout_seconds=…)`
was tried first and is a trap: **measured, it times out locally and sends nothing at all**, so a test
built on it passes against a mechanism that never fired.

### The budget is two, and it counts answers while a second counter counts attempts

Two rather than one because one is not a budget but a structural refusal: it breaks the pattern a master
legitimately has — consult on the approach, implement, consult on the diff — and forces the user to send
a message they do not need purely to advance a counter. Both limits stop a looping model at the same
place. It is a loop guard, not a cost cap, and calling it a budget would claim a protection it does not
provide: one consultation carrying a large diff is dearer than three narrow ones.

Keyed on a **host-pushed turn id**, never on the token, because an `agy` spawn is one process across many
turns so every turn presents the same bearer; a budget keyed on the token alone is spent by turn one and
gone for the life of the conversation. `end_turn` takes the turn id and clears only on a match — the host
calls it from a `finally`, so a slow turn one can close after turn two has opened, and closing whatever
happens to be current would leave turn two unable to consult with nothing anywhere saying why.

A failed consultation is **refunded**: it is reached over the network, so a 429 or a dropped connection is
an ordinary event, and charging a turn for a tool that never ran locks a master out for the rest of it.
Refunding without limit would hand back the loop guard, since a model that retries an error *is* the
loop — so attempts are counted separately and never refunded.

The check-and-set holds a lock **per grant**, not per listener. `agy` was measured not to dispatch MCP
tool calls in parallel — told to make two simultaneously, the second POST arrived at the instant the first
returned — so nothing races today; the lock stays because that serialisation is emergent, undocumented,
measured on one version, and its absence fails by silent double-spend.

### Discovery is answered 404, on standards grounds

`agy` probes `/.well-known/oauth-protected-resource` and `.../mcp` twice per spawn, unauthenticated, and
tolerates the refusal. Unauthenticated is correct of it: RFC 9728 discovery happens *before* a client
presents a credential, precisely so a token is not leaked to an endpoint that turns out not to want one.
Answering a bearer challenge there is a category error — the probe is a REST GET, not a JSON-RPC call.
Measured: 404 and 401 behave identically and neither adds delay. 404 is chosen because it says plainly
that this server does not do OAuth discovery and the static configuration is the whole story.

### The session table needs both a timeout and a sweep, and the tidy path is the one that leaks

See [AG-R-25](risks.md#ag-r-25). An idle TTL was prescribed by review, dropped on one measurement, and
then restored by two more — the reversal and its correction are recorded there rather than here, because
what settles it is a leak rather than a decision.

### What four probes overturned, after the listener was already built

Rounds 9 and 10 of review put four rulings from the section above back under measurement. Three of them
were wrong, and the fourth was right for a reason that was not the one given.

**A subagent *is* distinguishable, and "unbuildable" was wrong.** [AG-R-24](risks.md#ag-r-24) required
that a delegate not spend the master's quota, and the first cut recorded that clause as unbuildable: a
bearer names a session, not which agent inside it is asking. Measured on a real `start_subagent`
delegation, that is false. The delegate's `tools/call` reached the *same* MCP session id over the *same*
bearer with the *same* HTTP headers — nothing at the transport distinguished it — but its `params._meta`
carried `antigravity.google/parent_conversation_id` beside its own `conversation_id`, and the master's
call carried no parent at all. `ctx.request_context.meta.model_extra` exposes it. The listener now
refuses a delegate *before* the budget check, so it spends neither an answer nor an attempt, and the
refusal tells it to report upward rather than retry. Absent metadata means *not* a subagent, deliberately:
every other MCP client sends no `_meta`, and failing closed would refuse the master.

**The discovery probe's transport is closed at the gate.** `agy` opens every spawn with a session-less
`server/discover`, and forwarding it makes the SDK build a transport that nothing can ever delete — no
client session exists to send the `DELETE`. Ten spawns left twenty resident transports. The gate now
answers that one method 404 itself: measured, `agy` proceeds straight to `initialize` without complaint
and one spawn leaves **one** transport where it used to leave two. Matched on the `mcp-method` HTTP header
rather than the JSON body, because reading a request body inside `BaseHTTPMiddleware` and then calling
through is a known way to wedge the downstream app. That makes the filter contingent on a header a future
`agy` might stop sending, so the grant's session set doubles as a tripwire: one spawn opens one session,
and a second one under the same bearer logs a warning naming the filter. Degrading silently back to a
leak the idle timer covers in four hours is survivable; degrading silently and *saying nothing* is the
failure this file keeps recording.

**The sweep's blind spot is a latency cost, not a leak.** Review held that `sweep_terminated()` cannot
reach a session whose child crashed, because an abandoned transport is never marked terminated. Measured
across six sessions — three closed with `DELETE`, three simply walked away from, which is what `SIGKILL`
looks like on the wire — the two halves turn out to be *exactly complementary*: the sweep collects
precisely the set the idle timer never will, and the timer collects precisely the set the sweep never
will. Resident count reached zero either way. So nothing leaks permanently, and what the proposed fix buys
is up to four hours of latency rather than correctness. It was built anyway, because `revoke()` runs on
every child exit clean or unclean and therefore covers both sets at once, and because a table that is
flat for a measurable reason is worth more than one that is flat eventually.

### `isError` answers one question, and it is not "will the model retry?"

The first cut returned every refusal as a success, on the theory that a flagged result would provoke a
retry loop. Measured (E1) with two real `agy` runs — same prompt, same refusal text, the flag the only
variable — there were **one tool call in each arm**. Both models reported the refusal plainly and answered
from their own reasoning. The steering prose is what prevents the retry; the flag does nothing to it. (The
measurement's limit: one run per arm, one model. It shows the flag cost nothing here, not that no client
anywhere retries on it — which is why the prose stays on every path.)

That freed the flag to carry its actual meaning, and the intermediate position — policy plain, failures
flagged — could not be stated without contradicting itself: a call arriving with no turn open was flagged
while a call arriving with no budget left was not, though both are the same refusal from the same kind of
precondition. `isError=False` asserts *this string is the second opinion you asked for*. Said of a policy
notice, it puts the notice into the transcript as the consultant's advice, and anything downstream asking
whether a second opinion was obtained would find one. So: **only a consultation that happened comes back
unflagged.** A spent budget, a refused delegate, a missing turn, a forged bearer, a crash and a user stop
are all flagged, and all still carry prose saying what to do instead.

**The trap under that, which no review predicted.** A FastMCP handler annotated `-> str` that returns a
`CallToolResult` has its text **destroyed**. FastMCP derives an `outputSchema` from the return annotation,
the result fails to validate against it, and what reaches the model is `Error executing tool
second_opinion: 1 validation error for second_opinionOutput …` — flagged correctly and saying nothing
anyone can act on. Annotating the handler `-> CallToolResult` emits no `outputSchema` at all, measured,
leaves the input schema untouched, and both paths arrive verbatim. Losing the output schema costs nothing
here: the tool returns prose for a model to read, and there is no structured result to describe. (Review
justified this by claiming `outputSchema` is not part of MCP, which is wrong — it entered the 2025-06-18
revision and `agy` initialises at `2025-11-25`. The conclusion holds on the narrower ground.)

### The 3m0s deadline is a wall, and progress notifications do not move it

The consultant's internal timeout is a guess about another process's clock, so the question was whether it
had to be one. `agy` sends a `progressToken` on every `tools/call`, and a client that treats progress as
liveness would let a consultation run as long as it kept reporting — which would make the internal timeout
a deadman's switch at some large value rather than a number chosen 30 seconds inside somebody else's.

Measured, two arms, the tool sleeping 280s either way. The armed arm reported progress every 10 seconds:
17 notifications went out, and `agy` cancelled at **exactly 180.0s** into the call with
`{"reason":"context deadline exceeded","requestId":4}`. The silent control cancelled at **exactly 180.0s**
with the same frame. Progress is not liveness. The deadline is a per-call wall measured from `tools/call`,
and there is no design that avoids it.

Two consequences settle the number. First, when the deadline fires, what reaches the model is *`agy`'s*
sentence — `MCP tool call to server "probehttp" timed out after 3m0s: context deadline exceeded` — and
never a sentence this host wrote. An internal timeout strictly inside 180s is the only way the model is
told what to do instead of being told a tool broke. Second, the failure is handled either way: `agy`
reported it accurately, finished the turn `SUCCESS`, and did **not** retry, while on this side the
cancellation notification reaches the handler, refunds the answer, and cancels the consultant. So the
margin is not protecting against a runaway; it is buying the right to say something.

Two further arguments against shaving it, both from review and both worth recording because the first one
is not about prose at all. A response still being flushed at 179.9s meets `agy`'s context cancellation
mid-write — a half-closed socket and an unfinished chunked frame, rather than a clean JSON-RPC 200 — so
the margin is also what guarantees the refusal arrives *well-formed*. And the two clocks are not
comparable: `agy`'s deadline is a Go runtime timer on an OS thread, ours is an `asyncio` timer in a
process that also serialises frames and does file I/O, so a host under load can fire a 175s timer at 181s
and lose the race it was written to win. Against that, what the slack costs is close to nothing: a healthy
consultation returns in tens of seconds, and one still running at 150s is stalled rather than thorough.
**150s stands** — against a wall measured at 180.0s twice, in both arms, with no variance. Review put the
floor at 165s; there is no reason to go looking for it.

The first run of this probe measured nothing, and is recorded because of how it failed: the harness gave
up 45 seconds after the last stdout frame and killed `agy`, whose teardown cancelled the in-flight call
with `{"reason":"context canceled"}`. Both arms reported a cancellation at 45.0s, identically, and read as
a result. A cancellation frame is not evidence of a deadline until its `reason` has been looked at.

## AG-27 — The offer of a consultant belongs to the spawn, and an MCP call is a multiplexer **(measured and built 2026-09-12)**

**The question.** [AG-26](#ag-26) built the listener and [AG-24](#ag-24) measured the transport under it,
but nothing in the running application had ever started one: the listener was constructed by probes and by
tests, `agy` was spawned by `AgyService`, and the two had never met. This entry is the wiring, and it is
the last piece of [AG-1](#ag-1)'s asymmetry — until today `agy` could be master *and* consultant while
`claude` could only be master, not because anyone decided that but because the second half was never
built.

**Built:** `mcp_config_file`, `write_mcp_config` and `clear_mcp_config` in `src/aic_dc/agy/roots.py`;
`_offer_consultant` and `_retire_consultant` in `src/aic_dc/agy/service.py`, called from `_ensure_session`
and `_close_session`, with `begin_turn`/`end_turn` on the turn's `finally` and `cancel_session` on ⏹;
`MCP_TOOL` and `mcp_target` in `src/aic_dc/agy/tools.py`; a `mcp_tool` match kind in
`src/aic_dc/antigravity/rules.py` and its dialog rendering in `src/aic_dc/antigravity/permissions.py`.
23 new tests across five files; 5,153 green.

### The rule kind is `(ServerName, ToolName)`, because `call_mcp_tool` is a multiplexer

A standing rule keyed on the tool *name* would read **Always allow `call_mcp_tool`** and grant every tool
on every MCP server the user ever configures, present and future, from one click on a dialog that named
one of them. That is the same shape as `run_command`, which this codebase already refuses to key on its
own name, and the resolution is the same: the rule store gets a kind whose value is the *target* —
`aic-dc-claude/second_opinion` — so the dialog reads **Always allow `call_mcp_tool(aic-dc-claude/second_opinion)`**
and grants exactly that.

The unease about this was that a schema change is a large answer to one tool. It is not one tool.
`call_mcp_tool` is how `agy` reaches *every* MCP server, so the new kind is what makes standing rules
work at all for anything the user mounts later; without it the only two available answers are "ask every
time forever" and "grant everything". `derive_rules` returns the target rule and stops, before the `exec`
branch it would otherwise fall into, and a call whose `ServerName` or `ToolName` is missing or not a
string derives **no rule at all** rather than a rule matching the empty string — an unparseable call is
one the user should be asked about, every time.

### The config file is written per spawn and blanked on retire

`mcp_config.json` carries a bearer token in cleartext, which settles three things that would otherwise be
preference. It is written **atomically**, because `agy` reads it during its own startup and a partially
written file is a spawn that silently has no consultant. It is `0600` inside a `0700` directory, set
explicitly rather than left to the process umask, because the common `0022` would make the credential
world-readable. And it is written **unconditionally**, overwriting whatever is there — blanking on exit is
a promise a crash does not keep, so the invariant has to be *the file on disk names the listener that is
running now*, restored on the way in rather than only on the way out.

`_offer_consultant` fails soft: no Claude credentials, or a listener that will not start, clears the
config and logs, and the `agy` session starts with no consultant rather than not starting. A second
opinion is a tool, not a precondition.

### The gate was reading a different configuration directory than everything else

`AgyService` constructed its `AntigravityPermissionGate` without `config_dir`, so its `RuleStore` fell
through to `~/.config/aic-dc` while every other piece of state this service owns — the mirror, the gate
socket, the master root, the registry — lived in the directory it was handed. The SDK transport passes it
and says why in a comment; this one was simply missing it.

It surfaced as the end-to-end probe hanging. `ps` showed `python -m aic_dc.agy.hook` blocked for
**11 minutes 31 seconds**: a permission dialog raised with nobody present to answer it, because the rule
the probe had seeded was in the probe's directory and the gate was looking in the developer's. The
user-facing shape of the same fault is worse than the inconsistency: a standing grant made on the `agy`
transport by a user whose host was given a configuration directory went somewhere that host does not
manage, does not back up, and does not clear.

### Scratch is swept on ownership, not on age and not behind a latch

`ClaudeConsultant` sweeps stale consultation scratch directories on construction, unfiltered by age,
because ownership rather than age is the question. One instance is constructed per consultation, so the
sweep needed a predicate that could not delete a *live* consultation's `cwd`.

A once-per-process latch was written first and is wrong, as review said: `config_dir` is shared between
every AIC⚡DC process on the machine, and process A's first construction would sweep process B's live
scratch while B's own latch sat harmlessly set. The predicate is now ownership — the directory carries
its creator's pid in its name, and `os.kill(pid, 0)` answers whether that process is still running. The
regression test spawns a **real** `subprocess.Popen`, creates scratch in its name, and asserts it
survives; a stub pid would prove nothing about `os.kill`.

**The TTL was declined and then adopted, on an argument that caught a contradiction.** The refusal ran:
a recycled pid leaves litter, litter is the safe direction to fail in, and an age cut-off is the heuristic
that deletes a long consultation's `cwd` out from under it — with, in the same breath, the observation
that `agy`'s 180.0s wall bounds how long a consultation can live. Both halves of that cannot be true. If
no consultation can reach three minutes, then no age threshold measured in hours can reach live work, and
the reason for refusing age evaporates. What survives is the case liveness alone gets wrong and gets wrong
*permanently*: a host killed mid-consultation whose pid is recycled onto a daemon leaves a directory
`os.kill(pid, 0)` reports as live for as long as the machine is up. So the predicate is now *dead owner*
**or** *older than an hour* — a disjunct, never age alone, at twenty-four times the longest life a scratch
directory can have. `st_mtime` rather than a creation time, because the only thing that refreshes it is a
write inside the directory, so a directory in use looks younger, which is the direction to be wrong in.

The other half of the prescription — moving the sweep out of `__init__` into `_offer_consultant`, so it
runs once per spawn rather than once per consultation — was **not** adopted, and the disagreement is
recorded rather than resolved. Review argued constructor side effects and filesystem I/O on the hot path
of a call under a 180-second wall. Against that: the sweep already runs at spawn time, because
`_offer_consultant` constructs a `ClaudeConsultant` to ask `available()`; its per-consultation repeat is
one `iterdir` of a directory that is empty in the healthy case; and the consultant owning its own scratch
is a smaller interface than the caller owning it on its behalf. The cost of being wrong about the location
is milliseconds. The cost of being wrong about the predicate was a deleted working directory.

### What the end-to-end run measured

P16 drives a real `AgyService` with a real listener over a real `ClaudeConsultant` and a real `agy`, with
the rule store seeded through `derive_rules` rather than through a dialog — so the probe fails if the
grant ever stops being derivable. One run, one consultation:

```
t+ 0.0s  RULE     {"kind": "mcp_tool", "value": "aic-dc-claude/second_opinion"}
t+ 4.6s  CONFIG   exists=True mode=0o600  serverUrl=http://127.0.0.1:36241/mcp  (Bearer …)
t+14.5s  toolUse  view_file  …/master/.gemini/antigravity-cli/mcp/aic-dc-claude/second_opinion.json
t+14.5s  toolUse  call_mcp_tool  ServerName=aic-dc-claude ToolName=second_opinion
t+14.5s  result   "THE-CONSULTANT-WAS-REACHED-1."  duration_ms=3198  full_bytes=29
t+14.5s  complete tool_calls=2  permission_prompts=0
t+14.5s  GRANT    turn=None spent=1 attempts=1
t+17.0s  CONFIG after shutdown exists=False
```

Six claims land in those eight lines, and each of them was a separate assumption before the run.
`agy` reads the config it was handed and mounts the server; it locates the schema by `view_file` under
`<root>/.gemini/antigravity-cli/mcp/<server>/`, as [AG-24](#ag-24) measured; the gate matches the standing
rule and raises **no dialog**; the bearer authenticates; Claude's answer comes back **verbatim** — the
sentence is an exact-match canary precisely so a summary cannot pass for a consultation; the budget
records one answer and one attempt and the turn id is cleared on the way out; and the credential is gone
from disk after shutdown.

The same probe told to consult three times measures the budget against a live model rather than against a
stub. `agy` made exactly **three** `call_mcp_tool` calls and **no retry**: the first two returned their
canaries in 2,739 ms and 2,889 ms, the third came back flagged —

```
Encountered error in tool execution: Consultation budget for this turn is spent (2/2). This is a
per-turn limit, not a failure: proceed with your own reasoning and answer the user. Do not retry
this tool.
```

— and the model reported that refusal **verbatim to the user** beside the two answers, then ended the turn
`permission_prompts=0`, `cancelled=false`. Three things are settled by that. The flagged path reaches the
model as prose it can read rather than as a broken tool, which is what [AG-26](#ag-26) § *`isError` answers
one question* predicted and had measured only on a hand-rolled server. The refusal does not spend an
attempt — the grant ends `spent=2 attempts=2`, not `attempts=3` — so a model that keeps asking cannot
exhaust the refund path by being refused. And the steering sentence works on this model: *Do not retry
this tool* was obeyed on the first reading, with no flag-provoked loop of the kind the first cut of the
listener was designed around.

### The canary an echo could have produced, and the control the probe did not have

Two holes in the run above were named by review and both were real.

**The canary was satisfiable by an echo.** `THE-CONSULTANT-WAS-REACHED-1.` is *supplied in the request*,
so anything on the path that reflects its input — a stub left behind, an error handler that quotes the
payload, a proxy that swallows the call — returns it. The run did not prove Claude was reached; it proved
a round trip happened. Replaced (P17) by a canary the request does not contain: `agy` is asked to consult
with *"reply with only the reverse of this string"* and a 16-character nonce. The tool result came back
`8VED925FMF4BHN1D` for a nonce of `D1NHB4FMF529DEV8` — 16 bytes, 3,395 ms — containing the reversed
string and **not** containing the supplied one. Nothing on the path produces that without having computed
it. One half of the original probe was already sound and is kept: the assertion is on the `toolResult`
event carrying the MCP payload, never on `agy`'s final prose, so the model's own report cannot stand in
for the tool's.

**`permission_prompts == 0` is a count of zero, and a zero cannot tell a match from an absence.** It is
equally consistent with the rule matching and with the gate never being consulted at all — a hook that
failed to execute, an exception before the dialog, a tool class that bypasses hooks. P17 therefore runs a
second arm as a **negative control**: identical code, no rule seeded, the dialog answered `deny`. The arms
diverge exactly where they must:

```
arm A (rule seeded)   dialogs=0  result status=success  16 bytes  grant spent=1 attempts=1
arm B (no rule)       dialogs=1  result status=error     0 bytes  grant spent=0 attempts=0
                      agy reported: "tool call denied by pre-tool hook: P17 control"
```

The gate is on the path, the standing rule is what admits the call, and a consultation that was not
allowed never reaches the listener — arm B's grant is untouched, which is the artefact distinguishing
*refused* from *ran and was then discarded*.

### Two design questions closed by measurement rather than by argument

Review named four blind spots where a bad answer would force a *structural* change rather than a tuning
change. Two were checkable here and both came back the way the built design needs.

**A large answer arrives whole (P18).** A second opinion on a diff is prose and prose can be large, so if
`agy`'s MCP client truncated results the consultant could not return raw answers at all — it would have
to paginate, or write the answer to a file and hand back a path. The hypothesis was concrete: Go clients
commonly scan lines with a 64 KB ceiling. Measured with a self-verifying payload that declares its own
length and ends in a size-specific tail token, one call per size:

```
8 KB       LEN=8000       TAIL=dEfGh0ENDMARK8000ENDMARK      ✓
64 KB      LEN=64000      TAIL=EfGh0ENDMARK64000ENDMARK      ✓
256 KB     LEN=256000     TAIL=789AENDMARK256000ENDMARK      ✓
1 MB       LEN=1000000    TAIL=CdEENDMARK1000000ENDMARK      ✓
```

Every size intact, every turn `SUCCESS`, no socket reset and no ceiling at 64 KB. The tail token is what
carries the claim: truncation removes the end, so a correct tail is evidence the end arrived. It is not
evidence that nothing was elided from the *middle*, which no probe of this shape can give — but a
transport that drops the middle and keeps the tail is not a failure mode anything exhibits.

**The stop reaches an in-flight consultation, and does so in seconds (P19).** [AG-26](#ag-26) built
`cancel_session` on the measurement that the gate is *blind* for the whole length of an MCP call, and
tested it in-process. What was never run is the whole path — ⏹ → `cancel_streaming` → `cancel_session` →
`ClaudeConsultant.cancel()` → the handler answering → `agy` ending its turn. Left unreached, `agy` would
sit on its 180.0s wall and the stop would have bought nothing, which is precisely the failure the
`run_command` design was rejected for.

Measured end to end, with the stop deliberately timed to land **inside** the call — the probe waits for
the `call_mcp_tool` announcement and then sleeps, because a fixed delay lands in the wrong arm and
measures the gate's ordinary starvation instead:

```
t+11.4s  call_mcp_tool announced      (the gate goes blind here)
t+14.4s  ⏹  -> cancel_streaming        3.0s into the consultation
         host log: "The stop ended a consultation that was in flight"
t+20.0s  streamComplete cancelled=true, preceded by stop_acknowledged
         stop -> turn end = 5.6s      against a 180.0s wall
```

Two things had to be added to get that reading, and both are the same lesson. `cancel_session` returns
whether it found anything to stop and the caller **discarded the boolean** — so the one piece of evidence
that the stop reached the consultation rather than merely the master existed nowhere, and a run where it
silently reached nothing would look identical. It is now logged. And the first run of the probe measured
the wrong arm without saying so: a fixed 8-second delay landed *before* the consultation began, the call
was starved at the gate in the ordinary way, and the 2.5s it reported would have read as a pass for a
mechanism that never fired.

**What 5.6s does not prove, and the artefact that does.** Review's closing round granted the trace and
then refused to grant the conclusion, on a confound worth recording because it is the same shape as
every other trap in this file. The gate stays latched after a stop, so *every* subsequent tool call is
starved — the trace above ends with a `view_file` denied right after the in-flight `call_mcp_tool`. That
means `agy` would have wound up in about 5.6s **even if `cancel_session` returned `True` while failing to
abort the underlying `query()`**, leaving a consultation running unreferenced and spending the account
holder's subscription with nobody waiting for the answer. The latency measures the master's exit, not the
consultant's death; a returned boolean says a task was cancelled, not that the CLI it owned is gone.

So the probe was extended to assert on two artefacts nobody has to be trusted about. `sterile_cwd` removes
its scratch directory in a `finally`, which runs only when the consultation task actually unwinds; and the
`claude` CLI is a descendant process, which is either in `/proc` or it is not. Both are sampled
immediately before the stop and then polled after it:

```
t+14.6s  scratch before stop: ['c-827107-ihvu3g2g']   CLI children: [827202]
t+20.3s  scratch empty, no CLI child                  5.8s after the stop
```

The directory that existed is gone and the process that existed is gone, which is what "the `query()` was
torn down" means operationally. Had `cancel()` returned `True` over a still-running consultation, the
scratch directory would have remained for as long as the answer took and pid 827202 would still have been
in the tree — and the 60s poll would have said so rather than passing quietly.

A probe measures once; the same artefacts are now a **regression test** that needs no `agy` at all
(`TestTheStopActuallyTearsDown`). It points the CLI at a capture server that reads the request and then
never answers, so the stop lands on a consultation genuinely in flight, then asserts the scratch
directory is gone and every `claude` descendant of the test process is dead or reaped. Both of its
assertions were earned. The first cut waited on the scratch directory's existence and passed **in 1.07
seconds**, before a subprocess existed to tear down — so it now waits for the capture server to report a
request *arrived*. The second cut waited on that with `threading.Event.wait`, which blocks the loop the
consultation runs on, and failed claiming the CLI never called. Mutated — `cancel()` reduced to a bare
`return True`, precisely the bug review hypothesised — the test fails in 37s saying *"cancel() returned
True and the consultation kept running"*; unmutated it passes in 7s.

Review then found a third hole and, in fixing it, produced a fourth. Its finding was sound: the pid of
the CLI was sampled *before* the stop and asserted dead after, so an SDK that read the kill as an
abnormal exit and **respawned** would satisfy the assertion with a process the test never looks at. Its
fix was to scan `/proc` dynamically after the stop for any descendant whose command line says `claude` —
and that fix silently defeats its own other recommendation, which was to stop treating a zombie as torn
down. A zombie has released its `mm`, so `/proc/<pid>/cmdline` reads **empty**: no command-line filter
can see one. Composed naively the two suggestions give a test that passes with leaked zombies, which is
the state the second suggestion exists to catch. The assertion is therefore the *union* — a respawn found
by its command line, the original found by its pid — sampled after the stop. With the zombie carve-out
removed entirely the test still passes in 6.9s, so the SDK does reap and the stricter assertion is free.
A suggested "exactly one API request arrived" counter was declined, because this file's own measurement
puts a single CLI run at three requests and the invariant would be imaginary.

One residual is left standing rather than built against: a stop cannot recall a request already on the
wire, and a turn in prefill may be billed after the socket is gone. It is bounded to a single turn by
`max_turns=1` and recorded as [AG-R-27](risks.md#ag-r-27).

## AG-28 — The consultation row borrows the id of the call that spawned it **(measured and built 2026-09-12)**

**The question.** A consultation rendered as a free-floating row at the *end* of the turn rather than
nested under the tool call that asked for it, so the card a reader was looking at and the call it answered
were separated by everything else the turn did. The renderer already knows how to nest one — it has done
it for `Task` subagents since the strip existed — and the join it performs is narrow:
`groupBlocksByScope` places a row immediately after the main-transcript tool block whose `block_id`
equals the row's `tool_use_id`, and fills it from `nested.get(row.tool_use_id)`, where `nested` is bucketed
by each streamed block's `agent_id`. A tool block's `block_id` **is** its `tool_use_id`
(`blocks.js` `applyToolUse`). So the whole of the problem is that the bridge does not know the real
`toolu_…` of the call it is serving.

It cannot know it. An in-process MCP handler registered with `claude_agent_sdk.tool` receives only its own
`args` dict — no `tool_use_id`, no context object (measured against the installed SDK, 2026-09-01).
`PreToolUse` is the only place that id is visible.

**Built:** `CONSULT_TOOL_MATCHER` and `build_consultation_anchor_hook` in
`src/aic_dc/claude_code/hooks.py`, registered from `_build_bridge_wiring` in
`src/aic_dc/claude_code/service.py`; `STAGE_LIMIT`, `ANCHOR_ARGS`, `_normalise`, `_anchor_key`,
`note_tool_use` and `_claim` in `src/aic_dc/antigravity/bridge.py`; a fourth match field in
`findSubagentTab` in `webapp/src/chat-panel/subagent-tabs.js`. `registered_hook_events` in
`src/aic_dc/claude_code/sdk_surface.py` learned to read subscript assignments, because
`build_hook_matchers` stopped being a single dict literal and full hook coverage silently read as none.
26 new tests; 5,261 green.

### The hook stages, the handler claims, and the join is on content

The hook is scoped to exactly the two Antigravity tool names and returns `{}` on every path. Both of those
are load-bearing. This module's docstring used to say the hooks were observational and mean it as a
description; since this entry it is an invariant, because in this SDK a `PreToolUse` hook that returns a
*decision* shadows `can_use_tool` and the permission dialog silently stops appearing. The matcher is
narrow precisely so that the pair it could ungate is the pair a silent ungating would cost the most:
`generate_image` writes to the repository and `second_opinion` bills a separate provider. One test asserts
the empty dict on every path; another asserts the matcher names only those two tools.

What is staged is `(turn, tool, key) -> tool_use_id`, where the key is every *identifying* argument of the
call — `(question, context)` for a consultation, `(prompt, output_name, aspect_ratio)` for an image. Not
the question alone: a model comparing two files writes the **same** question over two different contexts in
parallel, so a question-only key degenerates into pairing by arrival order, which is the one mechanism this
design exists to avoid — `asyncio` gives no guarantee that handlers start in the order their hooks fired.
Not the whole `tool_input` either: the hook reads it off the CLI's wire protocol while the handler reads it
from the in-process MCP call, and any divergence in defaulting between those two paths would stop every
consultation nesting at once. The identifying arguments are model-authored strings both sides carry
verbatim. `_normalise` is shared by both sides so they agree by construction rather than by two
transformations being written the same way twice.

### An ambiguous claim takes nothing, because a lost coin toss is worse than no nesting

`_claim` matches within the current turn and claims **only when exactly one staged entry matches**. Two
matches claim nothing and delete nothing.

This one rule closes two separate holes that arrived as separate review blockers with separate proposed
fixes, neither of which works. The first is genuinely identical parallel calls — two `second_opinion`s
issued for independent readings, or two `generate_image`s with the same prompt and ratio and no
`output_name`. The proposed fix was an occurrence index, but the handler cannot learn its own occurrence
index: it knows only its arguments, and an index assigned at claim time *is* arrival-order pairing under
another name. The second is a denial. The hook fires before the permission dialog, so a refusal leaves a
staged id no handler will ever take back; the turn filter cannot help, because a retry in the *same* turn
finds an entry with the same turn id and would claim the **denied** call — rendering a live card under the
call the user refused, beside that call's own refusal, and leaving the queue phase-shifted for the rest of
the turn. The proposed fix there was a `PostToolUse` eviction, but a denied call never executes, so the
event meant to clean up after a denial is the one event a denial does not produce.

Declining covers both, and loses nothing that was winnable: ambiguity only arises when both hooks fired
before either handler claimed, and in the ordinary interleaving the first handler sees exactly one entry
and claims correctly. The failure it degrades to — an unanchored, free-floating row — is precisely what
shipped before this entry existed.

A precise eviction *is* buildable and was declined: `can_use_tool` does receive `context.tool_use_id`, so
the permission broker could tell the bridge to discard exactly the denied id and a same-turn retry would
anchor correctly. That buys back one nesting in a rare case at the price of coupling the permission package
to the consultation bridge, and the fix for a correlation problem should not be a second correlation
mechanism that has to be kept in agreement with the first.

### `agent_id` stays minted, and only `tool_use_id` carries the real id

The row keeps a minted `task_id` (⏹ routes on its `consultation-` prefix, and a real `toolu_` there would
be offered to a CLI that has never heard of it) and a minted `agent_id` equal to it. The real `toolu_…`
goes on `tool_use_id`, and is stamped as the `agent_id` of every block, notice and heartbeat the
consultation produces — because that is the key `nested` is bucketed by.

That makes a row's `agent_id` differ from its own children's, which reads like a broken invariant and was
argued as one. It is not the invariant this renderer has. A grep for every reader of a row's `agent_id`
found exactly three, and all three are **transcript fetches**: `block-render.js:1204` gates the "Read this
subagent's transcript" button on it, `tabs.js:765` passes it to `_loadSubagentTranscript`, and
`rendering.js:1880` collects it for the "View subagents (n)" affordance. Nothing joins blocks to a row by
`row.agent_id`; the join at `block-render.js:620` is `nested.get(row.tool_use_id)`. So the contract the
renderer actually requires is **`block.agent_id == row.tool_use_id`**, which holds in the anchored case and
in the fallback, and a real `toolu_` in `row.agent_id` would buy nothing while arming three affordances to
fetch a session transcript for a consultation that never was an SDK subagent and has no log on disk.

The split has one cost, paid in the webapp: `streaming.js` routes a scoped system notice through
`findSubagentTab`, which matched `rowKey`, `agent_id` and `task_id`. With notices now stamped with the
pointer, a consultation's "no tools, no repository access" warning fell back to Main — the one place it is
not about. `findSubagentTab` gained `tool_use_id` as a fourth match, with a regression test. One line
against three broken fetch affordances is the right side of that trade.

### What the review moved

Three rounds with Antigravity, converged. Round one killed question-only keying with a case this side had
wrongly dismissed, killed a `self._staged.clear()` that turned one lost nesting into a lost nesting for
every consultation in flight, and caught that `_anchor_key` ignored the tool name — so a `generate_image`
payload carrying a `question` field would be identified by it. It also argued the id split correctly in
substance while suggesting a repair (`nested.get(row.agent_id)`) that would have broken `Task` subagents,
whose blocks carry the parent call's id and not the SDK agent id. Round two found the denial phase shift,
which was the most serious thing in the whole review. Two of its claims were refuted by measurement: React
key collisions do not apply to a Lit webapp that renders blocks through `${entries.map(...)}` with no key
function and has no readers of `data-block-id` or `data-agent-id`; and the orphan-block leakage it
identified across an interrupted turn is real in shape but unchanged by this entry, since `observe()` reads
the turn live per step and behaves identically with a minted scope — recorded as risk, not blocker. Round
three converged on all three points.

One residual is left standing: two calls byte-identical in every anchor argument, in parallel, in one
turn, render unanchored. Nothing local can do better, and it is recorded as [AG-R-28](risks.md#ag-r-28).

## AG-29 — The consultation's posture frames its container instead of arriving as an event **(measured and built 2026-09-12)**

Migration step 3 asks for the inline card to be the default consultation surface. The
rendering half is a two-line change; what took four rounds of review to settle is where the
*posture* goes — the sentence saying a second opinion runs with no tools and no repository
access — because the tab it currently lives in stops being the place anyone looks.

### A consultation is the one subagent whose stream is worth expanding

`subagentBlocksExpanded` collapsed every subagent's nested blocks, for a reason recorded in
its own docstring: a delegated turn drew its transcript inline *and* in a tab, and read as
though it had happened twice. That argument does not survive contact with a consultation.
A `Task` subagent's nested blocks are its tool calls and its result is a terse summary, so
the two are different artefacts and drawing both is a genuine repeat. A consultation has no
tool calls — the gate permits none — so its nested stream **is** the answer, and the only
thing collapsing it saves the reader is the thing they asked for.

The review predicted this would double-render the prose, since the `second_opinion` tool
card also holds the answer. Measured, it does not: `blockExpanded` returns `true` only for
`error`/`denied` status or an edit-shaped block, so a `second_opinion` card is collapsed and
its body sits behind `renderToolBody`, which is gated on that. Expanding the *row* leaves
exactly one copy on screen. The expansion check moved from `=== true` to
`typeof === 'boolean'` at the same time, because against `=== true` a user who collapsed a
consultation stored `false`, which read as "unset", which returned the default — a
disclosure that reopened itself.

### The posture is a standing condition, so it is framing and not a row

`streaming.js` already had half of this worked out. Its handler calls the posture "the
standing condition, raised once at the head of every consultation", and declines to toast it
because "this is true of every consultation, and a toast on each one is a notification the
reader learns to dismiss". Having concluded it is a standing condition, it still modelled it
as an arrival: a `systemEvent` routed by `agent_id` into a tab.

Under inline-as-default that leaves the posture with **no channel at all** — no tab the
reader opens, and deliberately no toast. So it becomes framing on the container, rendered
above the answer and outside it, which is the same structural argument `_grounding` makes
for the model's copy of the claim in `src/aic_dc/antigravity/bridge.py`: whatever appears
below is subordinate to the framing above it.

### Framing that cannot retract is worse than no framing

This is the part the review earned. A banner authored from container identity alone would
proclaim that containment is in effect directly above a `consultation_breach` row saying it
failed — rebuilding, in the browser, the exact contradiction `_grounding` was rewritten to
eliminate on the wire. Its comment on that rewrite: *"the paragraph the asking model
received asserted that nothing had been read and then, one sentence later, said it could not
establish that … A reader resolves a contradiction by picking a side, and the side with the
flatter grammar wins."*

So the banner reads a store, `noteConsultationPosture` in `blocks.js`, keyed on `agent_id`
and **monotonic in severity** across the four notices — `posture` < `ungrounded` <
`unverified` < `breach`. Monotonic rather than last-write-wins because the posture arrives
*first*, at the head of every consultation, and nothing orders a replayed posture against an
earlier breach across a reconnect; ranking means a retraction cannot be overwritten by the
assurance it retracted. The store holds each notice's own sentence rather than deriving one
from the subtype, because `consultation_unverified` retracts differently from
`consultation_breach` — the app does not *know* what happened, and flattening that into
"containment failed" manufactures the certainty that branch exists to refuse.

The notices still go where they went. The store records them *as well as*, not instead of:
the tab is still the full view, and a banner on the inline card is not a reason to stop
saying it there.

### What the review moved, and what measurement moved back

Adopted: the posture as declarative container framing rather than as an event or a stream
block, which dissolved a choice between two bad options — a duplicated notice row, or a
`block.type === 'host_notice'` invented to carry engine-authored supervision inside a stream
that means *what the model produced*. Also adopted: that the framing must retract.

Refuted on the specification's own text: that "detachment non-destructive" implied an
unbuilt tear-off gesture and that eagerly creating the tab was avoiding it. The clause is a
named Invariant about the *observer* lifecycle — closing a surface unsubscribes an observer
and never aborts the Invocation — and is satisfied by any number of surfaces.

Refuted on measurement: its suggestion that `renderToolBody` special-case `second_opinion`
and render metadata in place of the answer. `_SUBAGENT_TOOLS` is `{"Task", "Agent"}`, so a
consultation read back off disk restores **no row, no nested blocks and no notices** — the
card and its result are the entire historical rendering. Suppressing the result by tool
identity would make a reloaded consultation unreadable. The duplication is not a wart; it is
the fallback path, and the collapse defaults are the right place to resolve it.

Refuted on measurement again, and this was the review's "central collision": that cold
reload launders a breach into a clean successful consultation, since the notice rows do not
survive. The retraction is not in the rows. `_grounding` is called *inside* the returned
tool result (`bridge.py:1197`), and on a breach it replaces the posture outright rather than
appending to it. The durable channel and the ephemeral one address two audiences — the model
reads the result, the human reads the row — and the argument assumed only the second existed.
What survives from it is [AG-R-29](risks.md#ag-r-29): the retraction is durable but is not
the result's *first* paragraph, and a breach does not set `isError`.

Declined as out of scope rather than wrong: the review's general "invocation state" tier, a
store-driven condition banner for every persistent agent property. There is one retractable
claim in this system, it has an authoritative composer on the Python side, and the banner is
a projection of that verdict rather than a second implementation of it that can drift.

## AG-30 — A consultation's full view is projected from the turn, and the row's button goes to the tab it names **(measured and built 2026-09-12)**

Migration step 3's remaining half. The inline card is now the default consultation surface
([AG-29](#ag-29)); this is what happens when the reader asks for the whole thing.

Three affordances reach a consultation's `agent_id`, and every one of them is a *transcript
fetch*. That id is minted on purpose — `_announce` in `src/aic_dc/antigravity/bridge.py` says
so in a comment, that "a consultation has no transcript on disk (its blocks live in memory
only), so this id names something that cannot be fetched". So all three were armed to read a
record that was never written, and the visible result was worse than the invisible one: because
the consultation's tab is created eagerly and keyed by that same minted id, the row's own
button hit the already-open branch and emitted **"That subagent is still active in the tab
strip"** — telling the reader the thing was somewhere else while declining to take them there.
That was not the edge case. It was every click.

### The fact crosses the wire instead of being inferred

The browser now decides by `has_transcript`, a field the announcing bridge sets to `False` and
nobody else sets at all. **Absence means "has one"**, so every existing producer keeps the disk
path it has always had and only the one producer that knows otherwise speaks.

This was the review's sharpest contribution and it went through two forms before it was right.
Its first proposal was to dispatch on **capability** — "do I have retained blocks?" — on the
grounds that a type check in the view layer is an abstraction leak. Measurement refuted it: a
delegated subagent's blocks are mirrored by the same mechanism and carry the same stamp, so
`has_blocks` is true for both kinds and has no discriminating power at all. It answers *can I
project*, never *should I*. Its second form is the one built: the question that decides is
"does a transcript exist on disk for this id", that is a property of the storage subsystem,
and the storage subsystem is on the server. The comment beside `agent_id` was already the
answer; it just was not readable from a tab strip.

### The projection is one turn's blocks, and that is exhaustive here

`_projectSubagentBlocks` filters the settled turn's retained blocks to those stamped with the
spawning call's id, and mounts them as a single assistant message — the same shape
`ensureFeedMessage` gives a live subagent tab, so the projection draws through the renderer the
user already read the work in rather than through a second representation of records the
renderer knows how to draw.

**Why one turn is the whole record for a consultation, and would not be for a subagent.** A
consultation is awaited *inside* its tool call; `_announce` refuses to emit at all without a
live request id, with a comment that the property "is satisfied by construction here — a
consultation only runs inside a Claude turn". It cannot outlive its turn and cannot scatter
blocks across later ones. A delegated subagent can, by design, and when it does the rest of its
output is translated against whichever turn is current when it lands. A projection from one
turn would show part of that work as though it were all of it — which is exactly the shape of
[AG-R-30](risks.md#ag-r-30), found in the adjacent code while measuring this.

This reasoning replaced a wrong one. The first argument put to review was that the on-disk
transcript is *strictly richer* than the retained blocks, offered with the existence of the
disk-fallback function as proof. The specification says the opposite in as many words —
"nothing is lost — it lands mis-attributed rather than dropped, and the transcript on disk is
complete either way". The sources differ in **attribution**, not in content, and the fallback
exists to handle the first. The conclusion survived; the premise did not, and the replacement
is about a mechanism the spec states directly rather than about a guess at content.

### Activating is not loading

The already-open branch now sets `_activeTabId` instead of emitting the toast. Declining to
*replace* a live tab with a disk snapshot was always right — it is the better view of the same
work — but declining to replace it and declining to *go* there are different decisions, and
only the first was ever argued for.

It also bumps the historical generation, through `bumpHistoricalGeneration`, newly split out
of `clearHistoricalTabs`. The two were one function and are two operations: epoch invalidation
and a retention policy. Activating a tab must cancel a transcript read still in flight — that
read ends by activating itself, and would otherwise land on top of the tab the user just asked
for — but it must **not** evict anything, because the user asked to go to a tab, not to clear
the strip. Fusing them would also mean that making eviction conditional one day silently
removes race protection from a caller that never wanted the eviction.

### What it refuses to do

`loadSubagentFeedIfEmpty` now declines a row that says it has no transcript. That read would
not come back empty; it would come back *"this subagent has no readable transcript"* — an error
about a record nothing ever wrote, reported against a subagent that did exactly what it was
asked.

A projection that finds nothing says so as well, rather than mounting a blank tab. That is the
restored-session case: `_SUBAGENT_TOOLS` excludes `second_opinion`, so a turn restored from
disk keeps a consultation's tool card and nothing else. The review was right to insist this be
checked rather than assumed closed by construction — "do not rely on server-side exclusion
across the network boundary" — even though the row that would trigger it is itself not
restored.

### What AG-31 took back

`_projectSubagentBlocks` and the `historical:`-prefixed tab it mounted into are deleted. The
reasoning above survives whole — one turn is the record, the projection is the shape
`ensureFeedMessage` gives, and `has_transcript` is the fact that decides — but it now runs
inside `openConsultationTab` as one of two sources for a single `consultation:` tab
([AG-31](#ag-31)). What did not survive is the *second entity*: projecting into a
`historical:` tab gave the same consultation two ids and two lifetimes depending on whether its
turn had ended when the user clicked. The button going to the tab it names, which is the other
half of this decision, is unchanged and is what makes the on-demand opener reachable at all.

## AG-31 — A consultation's tab is opened by hand, is one entity whenever it is opened, and outlives the send **(measured and built 2026-09-12)**

Migration step 3's last half. [AG-29](#ag-29) made the inline card the default surface and
[AG-30](#ag-30) made the full view a projection instead of a disk read; what was left was the
reason the strip needed either — that every consultation minted a tab the moment its first
event landed, so a turn that asked four questions grew four feeds competing for attention with
the stream the reader was already in.

Three things changed together, because separately each one produces a worse artefact than the
one it replaces.

### Nothing creates the tab; the click does

`syncSubagentTab` is reconciliation — it turns engine state into tabs — and reconciliation is
exactly the wrong place to express *a user wants to look at this*. It now delegates to a shared
`_syncSubagentTab` with `allowCreate = !isConsultation(row)`, so a consultation row updates a
tab that exists and creates none that does not. Creation moved to `openConsultationTab`, which
the card's own name button calls.

**Updating is never gated**, and that asymmetry is load-bearing rather than incidental. Once a
tab has been asked for it tracks every later event by exactly the path a delegated subagent's
does — including `settleSubagentTab` at the terminal event and `settleLiveSubagentTabs` at
`streamComplete`. A gate on updates would have meant building a second lifecycle for the one
kind of tab that has no disk record to fall back on.

The first build of this put the wanting in a `_consultationTabsWanted` set that reconciliation
consulted. It is deleted. A set of intents has to be kept in step with a set of tabs, and the
two answer the same question; the tab *is* the record of the asking, which is also why a
reconnect needs to remember nothing — the tab was never destroyed, so nothing has to re-create
it.

### One id space, so the entity does not depend on when you click

`subagentTabId` returns `consultation:${id}` for a consultation and the bare `agent_id` for
everything else. One id for the whole life of the consultation, chosen from a stable property
of the row.

The build that preceded this one chose the *kind* of tab outside the opener, from whether the
turn still held the blocks. Review named the defect precisely: that merely relocated a timing
cliff from a visible marker (`row.terminal`) to an invisible one (the turn boundary), so
clicking the same visibly-finished card two seconds apart produced two different entities —
and the two carried **different lifetimes**, since a live-kind tab is swept at the next send
and a `historical:` tab is not. Verified in the code, and adopted. `turnHoldsSubagent` is
deleted along with the intent set.

What remains inside the opener is not a choice of representation but a choice of *source*, and
it is a question about the turn rather than about the consultation:

```js
mirrorSubagentBlocks(panel, ownerTab);
if (synced.tab.turnBlocks.blocks.length === 0) {
  const mine = findSubagentBlocks(ownerTab, row.tool_use_id);
  ...
}
```

A turn holds its blocks on `turnBlocks` while it runs and in a settled message when it ends.
`findSubagentBlocks` searches both, newest-first, and both arms converge on the same shape —
`turnBlocks` plus the feed message `ensureFeedMessage` gives every settled subagent tab. This
subsumes [AG-30](#ag-30)'s `_projectSubagentBlocks` and its `historical:`-prefixed tab, both
now deleted: the projection was right and the tab it mounted into was a second entity for the
same consultation.

Review's next round predicted this left an **orphaned live tab** — open it mid-answer, and when
the owner's `turnBlocks` empties at the turn's end nothing settles the consultation's, because
delegations settle by reading disk and a consultation has none. Measurement refuted it, and the
probe is now a test. Two properties do the work: the mirror is the consultation tab's *own*
array (`mirrorSubagentBlocks` pushes block references into `target.tab.turnBlocks`), so emptying
the owner's cannot blank it; and settling is an in-memory buffer conversion shared with every
delegation, not a disk operation. The predicted follow-on — a re-click returning to the broken
tab — was downstream of it and fell with it.

One detail found while measuring and recorded here because it is luck rather than design: the
already-open lookup in `onViewSubagentsRequested` tests `panel._tabs.has(id)` against the *raw*
agent id, which a `consultation:`-prefixed key never matches. It resolves through the fallback
`findSubagentTab(panel, id)`, which matches on `sub.agent_id` inside the tab state rather than
on the key, and so is blind to the prefix by construction.

### It survives the send, and the send alone

`clearSubagentTabs(panel, { keepConsultations: true })` at `input.js:236`; the session-change
caller at `events.js:499` still takes everything.

The argument for sweeping at the send does not reach this kind of tab. Its premise is that the
subagents of the previous turn are finished and their transcripts are on disk, so the strip can
be cleared without losing anything reachable. A consultation tab is not a feed of the last
turn — it is a document the user opened by hand, and given the answer already renders inline on
its card, the *only* reason to open it is to keep the second opinion beside the composer while
writing the reply to it. That reply is the keystroke that destroyed it.

This reverses the position first argued here, which was that the send-sweep should stay because
the project deliberately deleted its per-tab close affordance (`tabs.js:264`: "both kinds of tab
that remain sweep themselves") and re-adding a `×` for one kind would make consultations the
only tab with a manual lifetime. Review refuted the premise from the codebase: `historical:`
tabs do **not** sweep at the send — `clearHistoricalTabs` runs on session change and on opening
another subagent view — and they have no `×` either. Surviving a send and having zero manual
lifetime were never the same claim, and the dichotomy was invented.

So a consultation tab is closed by a session change and by nothing else. Its blocks belong to a
transcript a session change has just replaced, which is why that sweep is not optional; and the
strip can hold as many as the user has opened, which is bounded by deliberate clicks rather
than by traffic. The unbounded version is the one this decision removes. What it does not
provide is a way to close one by hand, which is [AG-R-31](risks.md#ag-r-31).

### The ordinal counts delegations

Strip labels read `1 headings`, `2 parser`, assigned at creation by counting the open subagent
tabs and never recomputed. Because every tab was swept at every send, that counter has always
been per-turn *by accident*. A consultation tab that survives the send would have made the next
turn's first delegation `2` with no `1` beside it.

The fix chosen was not the obvious one. Scoping the count to the current `requestId` restates
what the counter silently meant and was the position put to review; review refuted it with the
resulting artefact — a survivor numbered `1` from the previous turn sitting in the strip beside
the new turn's first delegation, also numbered `1` — and inverted orders for the same reason.
So consultations are left out of the numbering on both sides: they are advisory documents
rather than workers in a fan-out, `subagentTabLabel` already renders a keyword alone when the
ordinal is absent, and delegations stay `1..n` whatever survives beside them.

### What this is worth

The strip now grows only when the user asks it to, a consultation is one tab whenever it is
opened, and that tab is still there when the answer is being acted on. 4,572 webapp tests pass,
16 of them covering this directly — including the live-open-then-settle probe review asked for,
which refuted review's own claim.

---

<a id="ag-32"></a>

## AG-32 — Standing guidance travels on `PreInvocation`, and the hook payload says where the conversations are **(measured and built 2026-09-14)**

Two of `hooks.md`'s five lifecycle events had a job here and neither was wired. `PreInvocation`
returns `injectSteps`, which is the vendor's own channel for putting a sentence in front of the
model; every payload of every event carries `transcriptPath` and `artifactDirectoryPath`, which is
the vendor's own answer to a question this app was deriving. Both were built together because both
are the same three handlers learning to carry something, and because the second one is only
reachable once the first has given the invocation events a reason to exist.

### The guidance was in the user's own prompt, and that was wrong three ways

`agy_tools.WRITE_GUIDANCE` exists for a measured reason that has not changed. `agy` declares
`write_to_file` with `ArtifactMetadata` documented as *"Required when creating an artifact file"* —
optional by its own schema for anything else — but the **presence** of that field is what makes it
enforce `artifacts must be in <appDataDir>/brain/<conversation-id>`. A model that fills it in for an
ordinary source file gets the write refused *inside* `agy`, while declaring permissions, before any
hook runs; the gate never sees the call and cannot amend it. The model then routes around the broken
tool with a `run_command` heredoc, and a write that arrives as a shell command has no diff to render,
no attributable file, and no rule "always allow" that could ever match twice.

Until 2026-09-14 the sentence was **prepended to the user's prompt**, inside the framing block
`history.strip_framing` removes at read time. [README row 691](README.md) named one fault. There were
three, and none of them was the words:

- **The mirror stored a paragraph as the user's that the user had not written.** Every reader of the
  transcript depended on a strip step to tell the truth about who said what — and one that fails
  silently, since a missed strip produces plausible prose rather than an error.
- **It arrived once per turn.** The write it guards against can happen at any invocation, and a turn
  is many invocations.
- **It reached the master only.** A subagent never sees the parent's prompt, so the transport's
  subagents were never told at all.

`AgyGateServer.standing_guidance` now answers the sentence on **every** `invocationNum` and
`chat_streaming` passes the user's text through untouched. There is no "already sent" latch, and that
is a measurement rather than caution — see below.

### The hook builds the frame; the socket carries prose

`injectSteps` accepts `{"toolCall": …}` and `{"userMessage": …}` beside `{"ephemeralMessage": …}`. A
host answer forwarded verbatim into `agy`'s step list could therefore put a **tool call** there — and
that call would pass no gate, because the gate is the `PreToolUse` hook this app installs for calls
the *model* emits. Nothing in this app would do that today; the point is that no bug in it could.

So the socket protocol carries a bare string and `hook.inject_guidance` wraps it locally: a non-empty
string becomes `{"injectSteps": [{"ephemeralMessage": text}]}` and anything else becomes `PROCEED`.
The test that matters hands back a *correctly shaped* `{"injectSteps": [{"ephemeralMessage": …}]}`
and asserts it is rejected, because the shape being right is exactly what would make a forwarding
implementation look correct.

This is the same construction [AG-19](#ag-19) already used for `PostInvocation`'s
`terminationBehavior`, and the reason it generalises is the reason the whole invocation channel is
built this way: **an invocation hook fails open**, `{}` is the correct "no opinion" for it, and `{}`
on a *tool* call is allow. The event is therefore stamped from the hook's own **argv** and never read
off the payload, and `parse_argv` treats anything it does not recognise as the gate — the
conservative reading, and also what an older hook process sends.

### Delivery was measured twice, and the model's account of it was wrong

`scripts/probe_agy_pre_invocation.py`, against the real binary under an isolated `--gemini_dir`.

**Multi-step run**: 4 injections at `invocationNum [0, 1, 2, 3]` on one turn, the armed reply
carrying the nonce and the control's not. That is why `standing_guidance` holds no latch — an
`ephemeralMessage` is documented as *transient*, spent by the invocation that received it, so a
handler answering only the first would guide the first invocation of a turn and nothing after it.

**Then the model said something checkable and wrong.** Asked where the rule came from, the armed
model answered *"before starting, I was not given any formatting rule about a token. However, each
subsequent tool call output returned an appended instruction…"* — which, if true, would mean the
first tool call of every turn was unguided, and that is precisely the call this decision exists to
guide. `--first-invocation` settled it: a prompt with no tool calls, so the whole turn is one
invocation and a nonce in the reply can only have come from the injection that preceded it. The
armed reply **opened with the token on its own line** and quoted the rule; the control's said it had
been given none.

There is no first-invocation gap. The model's report about its own context provenance was simply
wrong, which is [AG-16](#ag-16)'s *a model's introspective report about its own bias is not
evidence* arriving for a different question — and it cost nothing, because the claim was checkable
and was checked.

### The path is announced, and the derivation is kept behind it

`hooks.md` names the per-product directory that differs — `antigravity-cli/` for the CLI,
`antigravity/` for Antigravity 2.0, `antigravity-ide/` for the IDE — and `roots.PRODUCT_DIR` is one
of them, hard-coded. `AgyGateServer.note_paths` now inverts the payload's `transcriptPath`
(`<brain_dir>/<conversation_id>/.system_generated/logs/transcript_full.jsonl`) or its
`artifactDirectoryPath` (`<brain_dir>/<conversation_id>`) and keeps the result.

Four things about how, each of which was a wrong first answer:

- **On every event, not on tool calls.** Both fields are common to every payload, so the first hook
  call of any kind answers the question. A reader that waited for a `PreToolUse` would learn nothing
  from a turn that wrote only prose — and this app now installs three events that fire on such a
  turn.
- **Preferred, not substituted.** `roots.brain_dir(roots.master_root(config_dir))` stays, behind the
  announced answer, because it is what answers for a conversation this process never ran — a mirror
  read after a restart has no live hook to have learned anything from.
- **Nearest enclosing match wins.** A conversation id that also names one of its own ancestors —
  `/data/<cid>/brain/<cid>/.system_generated/…` — resolves the brain dir too high under a
  first-match scan, and the resulting directory is a real one, so the error is silent.
- **The disagreement is warned about once.** After the first, it is the same fact repeating and the
  log is the one place it is legible.

A **per-conversation map** of announced paths was rejected. One `agy` process has one `HOME` and
therefore one brain dir, so the map's extra key buys nothing; and `subagents.rows` computes
`path.relative_to(brain_dir)`, which a per-id path outside the tree would raise on rather than
degrade.

### One directory per request, because two readers can disagree

The fault neither row contained, and where most of the work went. `get_subagent_transcript` checks
that an id belongs to this session with `subagents.descendants` and *then* reads it with
`subagents.load`. Both take a `brain_dir`. Resolving it independently in each — the obvious shape,
since each call site knows how to ask — means that on a machine where both candidates exist, the
containment check can approve an id against one store while the read hands back a transcript from
the other.

`subagents.choose_brain_dir` takes the ordered candidates and returns the first that actually holds
the conversation, falling back to the first candidate when none does; `AgyService._brain_dir_for`
calls it **once per request** on the executor, and both reads use the answer. The test stages an
impostor child transcript in the announced store and asserts the containment check, the read, and
the returned bytes all come from there.

### What this is worth

Four of five lifecycle events are wired, the guidance reaches every invocation of every conversation
including a subagent's, the transcript mirror follows the directory `agy` says it is using, and the
user's prompt in the mirror is the user's prompt. `roots.PRODUCT_DIR` is still hard-coded for two
readers that had no payload to learn from — [AG-R-32](risks.md#ag-r-32).

---

<a id="ag-33"></a>

## AG-33 — What the user is looking at travels on the prompt, and one module owns the sentences **(found and built 2026-09-14)**

The browser has told the server which file is open in the viewer pane since phase 3, on every engine.
`webapp/src/app-shell/viewer-framing.js` calls `ClaudeCodeService.set_viewer_state`, and
`engine_router` mounts whichever adapter is master under that legacy name — so the push has been
arriving at the Antigravity adapters all along. It was **stored and never read**.
`AntigravityService._viewer` was assigned by two paths, `AgyService._viewer` by one more, and no line
in either file consulted either. The symptom, stated as a user would hit it: open a file, ask *"why
is this failing?"*, and whether the model knows what you mean depends on which engine you chose in
Settings for unrelated reasons. That is exactly [AG-1](#ag-1)'s asymmetry, shipped and user-visible.

The docstring said so, which is the part worth recording. `set_viewer_state` on the Antigravity
adapter has read **"What the user is looking at, for turn framing"** since the day it was written. A
promise in a docstring that no code keeps is worse than a missing feature, because it stops anyone
looking.

### The channel: the prompt, decided rather than inherited

[AG-32](#ag-32) had moved the `agy` write guidance *off* the prompt onto `PreInvocation` hours
earlier, for three faults. The naive reading is that framing should follow it. Only one of the three
transfers.

- **Once per turn** was a fault for standing guidance, because the write it guards against can happen
  at any invocation. It is **correct** for framing. "What the user was looking at when they pressed
  send" is a fact about the turn. Re-asserting it every invocation would either repeat a stale claim
  as though it were live, or — if refreshed — contradict the turn's own opening framing the moment the
  user scrolled mid-turn. The lifetimes of the two facts differ, so their channels differ.
- **Master only** was a fault for guidance a subagent needs, because a subagent writes files too. A
  subagent is given its own task rather than the user's screen, and the Claude engine frames the
  master's turn only, so matching that is parity rather than a gap.
- **Stored as the user's words** is a real cost, and it is the one that transfers. It is paid the way
  Claude pays it: a named wrapper the model can tell from the user's own text, and
  `history.strip_framing` removing the block at read time. `AntigravityMirror.note_prompt` stores the
  prompt **verbatim**, framing and all, deliberately — a transcript that quietly disagreed with what
  the model was actually sent would be worse than one carrying a block the reader strips.

The SDK transport had no alternative to weigh in any case. `AntigravitySession.stream_turn` takes a
plain prompt string; `system_instructions` (`antigravity/surface.py:145`) is per-agent and static, so
the prompt is the only per-turn channel that exists there. The `agy` transport *does* have
`PreInvocation`, and the argument above is why it is not used for this.

### One module, because a sentence is a feature too

The renderer lived in `claude_code/session.py`, where the other two adapters could not reach it. The
fix is not three renderers. A model asked the same question about the same file has to be told the
same fact **in the same words** on every engine, or an answer differs for a reason the user cannot
see — and [AG-9](#ag-9) is the standing rule against paying for one feature twice.

`src/aic_dc/framing.py` now owns the wrapper constants, the validator, the sentences, the
composition, and the two-arrival-path precedence. `claude_code.session.ViewerFraming` is an alias of
`framing.Viewer` rather than a second class, because that is the name the RPC inventory, the webapp
and the existing tests know it by, and renaming it would have turned an internal move into a surface
change. `build_framing` and `compose_prompt` stay as functions: they are the documented names in
`specs5/3-engine/session.md` § Turn framing, and the engine-agnostic module cannot depend on
`session.Turn`.

The tag was spelled in **three** places before this — a literal in `build_framing`, and
`_FRAMING_OPEN` / `_FRAMING_CLOSE` in `history.py`. Two of those are a renderer and its reader, which
have to agree exactly; a wrapper edited on one side only leaves the block in every browsed prompt
with nothing reporting it. `history.py` imports the constants now and keeps its aliases.

### The scope was wrong in one direction and short in another

The task was written up as needing *"a `set_viewer_state` on `AgyService`"*. Measured before building:
`AgyService` already had one by inheritance — MRO `['AgyService', 'AntigravityService', 'object']` —
`set_viewer_state` is not in `RPC_SURFACES`, so the router treats it as a core method and mounts it,
and the browser's push already reached it. **No new RPC method and no webapp change was needed.** The
missing half was always the read.

What the scope did *not* contain is where the rest of the work went. `set_viewer_state` had been
written twice and had **no test on either engine**, which is how the two copies came to differ
without anyone noticing:

- The Antigravity copy cleared to `{}` where Claude cleared to `None`. Two spellings of empty, both
  falsy, harmless for exactly as long as nothing read them.
- It stored `{"path": path, "start_line": None, "end_line": None}` verbatim, where Claude omitted
  absent keys. A stored `None` reaching the renderer prints **`(cursor on line None)`** into the
  model's prompt — the kind of sentence a model believes.
- It validated neither the path's type nor the lines'. `set_viewer_state(42)` stored `{"path": 42}`.

So the normaliser moved too: `framing.viewer_payload` is the one rule for what a push stores, and all
three adapters call it. `Viewer.from_dict` remains the one rule for what a turn is framed *from*. The
two are deliberately not the same strictness — the push is a typed RPC argument the browser controls,
the turn's dict is a shape off the wire that it does not, which is why `"3"` is coerced by one and
rejected by the other.

### The `if viewer:` guard could not be told that nothing is open

Both `chat_streaming` overrides read `if viewer: self._viewer = dict(viewer)`. A falsy payload was
therefore *silence* rather than an answer, so a closed pane could not clear a stale push and the model
stayed pointed at a file nobody was looking at for the rest of the session.
`framing.resolve` distinguishes the two: `None` on the turn means *not stated*, so the push stands in;
anything else is an **answer**, including an empty mapping. Claude's own resolution moved onto the same
function, so the three engines now answer this identically rather than nearly.

### What this is worth, and what it does not buy

The user's open file reaches the model on all three engines, in identical words, and closing the pane
is now sayable. What the Antigravity transports still lack is the *refresh*: Claude's model can call
the `ui_state` MCP tool whenever it wants the live answer, and the only MCP server `agy` is given is
the consultation listener, so its model cannot ask. The framing remains a true statement about the
turn, and the missing tool is recorded as [AG-R-33](risks.md#ag-r-33) rather than papered over by
re-asserting a turn-scoped fact at every invocation and hoping it is still current.

The selection range is still not sent by anything — `set_viewer_state` accepts `start_line` /
`end_line` and the renderer has always drawn them, but no selection plumbing exists in either viewer.
That is unchanged by this and the reasoning is still `specs5/next.md` § C7: a range that lags the
cursor points the agent at lines the user is not looking at, which is worse than no range.

---

<a id="ag-34"></a>

## AG-34 — The repo-intelligence tools reach one engine of three, and [AG-4](#ag-4) is why nobody looked **(found 2026-09-15)**

`README.md` § Features has advertised this since the SDK conversion:

> **Six read-only MCP tools** on the `aic-dc` server — `symbol_map`, `file_symbols`,
> `find_references`, `doc_outline`, `review_state`, `ui_state`. The agent can ask what the repo's shape
> is and what the user is currently looking at.

`claude_code/mcp_server.py` is imported by exactly one module, `claude_code/service.py:73`. Nothing
under `antigravity/` or `agy/` mounts it, registers it, or names one of its tools. So on both
Antigravity transports the model has **none of the six** — not a missing `ui_state`, the whole server.
Stated as a user hits it: switch master to Antigravity for the reason the engine exists, and the agent
loses the symbol map, the reference graph, the document outline, the review facts and any way to ask
what is on screen, with nothing in the UI saying so and the README saying the opposite.

### The decision that was recorded as though it had been carried out

[AG-4](#ag-4) settled the design and it settled it correctly:

> The symbol index and document index are exposed to the Antigravity engine as **plain Python
> callables** passed to `AgentConfig.tools`, not through an MCP server. […] **Consequence:**
> `McpBridge` keeps its existing design of taking provider *callables* rather than index objects,
> which is what makes the same six tools serve both engines.

Both halves of that consequence are true. `McpBridge.__init__` takes seven callables and no index
objects, its handlers are plain `async` methods returning `{"content": [{"type": "text", …}]}` dicts,
and `build_tools()` isolates every Claude-specific `@tool` decoration into one method. The bridge is
genuinely transport-neutral, exactly as designed, and has been since it was written.

It was never called by anything but Claude. The plumbing is there and it is fed nothing:

- `antigravity/options.py:240-244` — `if tools: kwargs["tools"] = list(tools)`, under the comment
  *"AG-4: the symbol and document indexes as plain callables"*.
- `antigravity/session.py:132, 140, 205` — `tools` is accepted, stored as `self._tools`, and passed
  through to `build_config_kwargs`.
- `antigravity/service.py:351` — the **only** construction of `AntigravitySession` in the tree, and it
  passes no `tools=` argument. So `self._tools` is `None`, the `if tools:` is false, and
  `AgentConfig.tools` is never set on any config this app builds.

A channel wired end to end with no producer is a particular kind of defect: every test that exercises
the channel passes, because the channel works.

### Why it stayed hidden for eleven days

`antigravity/surface.py:110` is the drift register — config fields nobody has wired, each with what it
would buy, so that triage after an SDK bump starts from an argument rather than a name. Its entry for
the field that *would* have carried this reads:

> `"mcp_servers"`: stdio and streamable-HTTP MCP servers. AG-4 routes AIC-DC's own indexes through
> `tools` as plain callables instead, **so nothing needs this today**; user-configured servers have no
> Antigravity path yet and want a settings surface before a config field.

The register is the one place a reader goes to ask *"what have we not wired?"*, and for this feature it
answered *"nothing, it is handled elsewhere"* — pointing at a route that carries no traffic. This is
[AG-33](#ag-33)'s finding a second time and one layer up: there, a docstring promised turn framing that
no code performed; here, a register of unbuilt work certifies a build that never happened. Both stop
the reader who would otherwise have found it, which is why both are recorded as the interesting part
rather than as an aside.

### AG-4's route covers one transport, and it predates the vehicle for the other

The reasoning in AG-4 is sound for the SDK transport and cannot apply to `agy`. `agy` is a **CLI
subprocess**: there is no Python object graph to hand a callable into, so "no server, no transport, no
lifecycle" is not available on the transport that a base install actually gets.

That is not a fault in AG-4 — it is chronology. AG-4 was written when the SDK transport was the only
Antigravity path, and at that time `agy` had no route for a tool of ours at all.
[AG-22](#ag-22) then built one for a different purpose: an authenticated HTTP MCP listener, in this
process, reachable from a spawn through a per-spawn `mcp_config.json`
(`claude_code/consult_listener.py`, `agy/service.py:473-544`). The vehicle AG-4 correctly said did not
exist now exists, was built for the opposite direction, and is the only route `agy` has. So the two
transports take **different channels for the same six tools**, and that asymmetry is a property of the
transports rather than a choice:

| | how the six arrive | why not the other way |
|---|---|---|
| Antigravity (API key) | `AgentConfig.tools`, as callables — AG-4's route, finally fed | an HTTP listener would be a second transport for tools already in this process |
| Antigravity (subscription) | the AG-22 listener, as MCP over authenticated loopback HTTP | a subprocess cannot be handed a Python callable |

### Four measurements the build has to respect

Taken against the installed SDK (`google-antigravity==0.1.16`) and this tree, because each one turns a
plausible implementation into a broken one.

- **`deny_all()` is a wildcard, so feeding `tools=` alone ships six denied tools.**
  `hooks/policy.py:399` is `deny(_WILDCARD, name="deny_all")`, and `options.py:308` builds
  `policies=[policy.deny_all(), *(policy.allow(t.value) for t in enabled)]` where `enabled` comes from
  `_resolve_tools` and therefore names **builtins only**. A custom callable matches the wildcard deny
  and nothing else. The AG-4 plumbing is not merely unfed, it is incomplete: a reader who "finished"
  it by passing the tools in would ship a config whose policy denies every one of them.
- **The hand-written schemas port verbatim, so the descriptions need not be re-authored.**
  `tools/tool_runner.py:143` is `ToolWithSchema(fn, input_schema)`, taking an **explicit** JSON Schema
  rather than deriving one from the signature, with the name from `fn.__name__` and the description
  from `fn.__doc__` (`connections/local/local_connection.py:224-231`). Async callables are supported
  (`tool_runner.py:156-163`). AG-4 said the SDK "derives their schemas from signatures", which is the
  *other* branch of the same function; the explicit branch is what lets one description serve all
  three transports instead of a signature-derived paraphrase on one of them.
- **On `agy`, a read would raise a permission dialog.** `agy/tools.py:114` classifies
  `call_mcp_tool` as `exec` **unconditionally**, correctly, because what an MCP call dispatches is
  unknown to this host — the target is in `args.ServerName` / `args.ToolName`, not in the tool name.
  `exec` is not auto-allowed, so `pre_verdict` returns `None` and the call reaches the broker and the
  user. The Claude engine has the counterpart ungating and does it by server name:
  `claude_code/permissions.py:173` classifies an `aic-dc` MCP call as `read`, and `:1321` allows it
  with no dialog. Without the same narrowing on this transport, `symbol_map` becomes a modal — which
  is the defect fixed on the SDK path on 2026-09-03 arriving on the third transport, the exact
  reintroduction `pre_verdict`'s docstring says it exists to prevent.
- **The `agy` config document is written whole, and cleared when there is no Claude CLI.**
  `roots.write_mcp_config` writes one `{"mcpServers": …}` file atomically, and `_offer_consultant`
  calls `roots.clear_mcp_config` and returns early when `ClaudeConsultant.available()` is false —
  correctly, since an install with no Claude CLI is a supported install and `agy` is the transport that
  survives one. The index tools have **nothing to do with the Claude CLI**. So they cannot be a second
  tool on the consultation server or a second key written by that path, or a base install without
  Claude would lose its own repo intelligence to an unrelated absence.

### One dependency is genuinely missing, and one is already there

`AntigravityService` holds the *shared* `symbol_index` and `reindexer` — injected from `main.py` for
the reason stated at `antigravity/service.py:1506-1519`, where a re-index queue of its own was
rejected because two queues over one index are each right about their own engine's writes and wrong
about the other's. It also holds `self.review` and, since [AG-33](#ag-33), `self._viewer`. So five of
the six tools have everything they need, and `ui_state` in particular is the three fields
`claude_code/service.py:995-999` returns: viewer, review state, permission mode.

`doc_index` is the exception: nothing hands the Antigravity services one, so `doc_outline` needs the
same injection `symbol_index` already gets. One shared builder, for the same reason.

### One spec, three packagings

The six tools' names, descriptions and schemas are currently literals inside
`claude_code/mcp_server.py`'s `@tool(...)` calls — Claude-SDK packaging with the product text embedded
in it. Three transports rendering that text from three sources is [AG-9](#ag-9)'s prohibition against
paying for one feature twice, and it fails the way AG-33 describes: a model asked the same question
gets a differently-worded tool on a different engine, so its answer varies for a reason the user cannot
see. The descriptions are also load-bearing prose — `symbol_map`'s says *"far cheaper than a directory
walk plus dozens of Reads"*, which is the sentence that makes the tool get used instead of Glob.

So the spec is extracted to one list, and each transport packages it: `@tool` for Claude,
`ToolWithSchema` for the SDK transport, a FastMCP registration for `agy`. Guarded the way
`framing.py` was — the descriptions and schemas pinned as **literals** in a test rather than compared
against the function under test, so a reword is noticed once rather than three times or not at all.

### What can be verified here, and what cannot

Said in the decision rather than discovered later, because AG-4's error was precisely a claim made
without a measurement.

- **The `agy` transport can be verified live on this machine.** `agy` is logged in on the consumer
  subscription, so a real turn can be asked for a symbol map and watched arriving — including whether
  it reached the model without a dialog, which is the half no unit test can assert.
- **The SDK transport cannot.** A live turn needs a valid Gemini API key and this machine has none
  (AG-R-10's neighbour: the extra installs, the credential is unproven). Registration is checkable —
  the protos are built in-process at connect time — but *whether the Go policy evaluator applies a
  wildcard deny to a custom Python tool* is a question about the Go side that only a live turn answers.
  The allow entries are therefore written from the policy source and marked as reasoned rather than
  measured, which is exactly the status AG-4's own claim should have carried.

---

## AG-35 — `read_only()` is borrowed, and 0.1.22 changed what it lends **(decided 2026-10-14)**

[`options.READ_ONLY_SENTINEL`](../../src/aic_dc/antigravity/options.py) expands to the SDK's own
`BuiltinTools.read_only()` rather than to a copy, on an argument written at phase 3: *a new read-only
tool in a later release should become available without an edit here, while a new write tool must not.*
`MUTATING_TOOLS` is a denylist we own and the read set is an allowlist we borrow — each the safe
direction for its side.

The lock moved `google-antigravity` from 0.1.18 to 0.1.22 on 2026-10-14, and the borrowed set moved
**both ways at once**, neither of them in the direction the argument anticipated:

| | 0.1.18 `read_only()` | 0.1.22 `read_only()` |
|---|---|---|
| `view_file`, `read_url_content`, `finish` | ✓ | ✓ |
| `list_directory`, `search_directory`, `find_file` | ✓ | — now `deprecated()`, *"disabled by default"*, enabled only when named |
| `schedule` | — did not exist | ✓ *"Schedule a one-shot timer or recurring cron job"* |

**What it lost.** Borrowed unchanged, a session with no hook can open a file and has no tool to find
one; a gated session reaches for `ls` and `grep` through `run_command`, which is `exec` and asks — one
dialog per look at the tree. Reading the repository is not what the dialog is for ([AG-5](#ag-5)).
**Decision: name the three in `options.DEPRECATED_READ_TOOLS`** and add them to the expansion. They are
still reads, the SDK still serves them when asked, and the posture stays the one this engine shipped
with. A release that deletes one is skipped with a warning rather than refused at connect —
`surface.BUILTIN_TOOLS` reports the row as stale, so the removal is still a red test.
`test_a_read_only_session_can_still_look_around` pins it, and pins `deprecated()` equal to the table
so a change to the SDK's list is re-read rather than inherited.

**What it gained.** `schedule` writes nothing, which is the SDK's criterion; it **starts turns later**,
on a timer or a cron, that the user did not send, and enabling it brings `manage_task` with it. This
host has no surface for a pending timer, no way to cancel one, and a turn model that assumes the user
started each turn. The gate would have asked — an unclassified tool falls to `exec` — but approving it
would still schedule work nothing shows. **Decision: `options.UNHOSTED_TOOLS` subtracts it from the
expansion** (explicitly naming it still resolves, so it is a default and not a second allowlist), and
`surface.BUILTIN_TOOLS["SCHEDULE"]` is declined on the same ground as the `triggers` config field.
`test_the_borrowed_set_does_not_bring_schedule` asserts the subtraction, mutation-checked, and fails
the day the SDK stops filing `schedule` as read-only so the table is re-read rather than kept by habit.

**The borrowing stays.** Both changes are corrections *to* the borrowed set rather than a copy of it,
so the next read tool still arrives with no edit. What changes is the claim: the SDK's *"read-only"*
means *"does not touch the tree"*, which is narrower than *"safe to run unattended in this host"*, and
the gap between them is now written down in two named tables rather than assumed away.
[AG-R-35](risks.md#ag-r-35) records why the drift gate could not have found either.

### The rest of the 0.1.22 drift, triaged

The gate went red on nine names. Recorded in full in
[`sdk-surface.md` § *The second drift*](sdk-surface.md#the-second-drift--0122-2026-10-14); in brief:

- **`START_SUBAGENT` → `INVOKE_SUBAGENT`.** A rename with a deprecated alias of the same member, so
  nothing broke at connect — but `MUTATING_TOOLS`, `permissions.TOOL_CLASSES` and
  `steps.TOOL_RESULT_FIELDS` were keyed on the old *value*, and the hook reports the new one. The gate
  would have treated an `invoke_subagent` call as unclassified `exec`, which asks, so it failed safe;
  the dialog would have described a delegation as a shell command. All three moved.
  `test_a_subagent_still_asks` keeps the old spelling asking too.
- **`RUN_WORKFLOW`**: pending, not enabled — outside `read_only()` and outside the write seam. It
  goes into `MUTATING_TOOLS` before it is enabled, after `INVOKE_SUBAGENT` is rendered.
- **`AutoPolicy` / `auto`**: declined. A model standing in for the user's verdict, and alongside the
  hook a second gate that can disagree with the first.
- **`compaction_config`, `inline_skills`, `tool_output_truncation_config`, `mcp_max_output_bytes`**:
  pending, each with what it would buy in `surface.py`. `inline_skills` is the notable one: it is the
  bridge `skills_paths` lacked, since a `.claude/skills/*/SKILL.md` translates into its fields.

## AG-36 — A second opinion may look things up on the web **(user, 2026-10-25)**

A consultation asked about the AD9144, HMC7044 and AD4080 reached for `search_web` three times and
was refused each time, so it answered datasheet questions — lane rates, SYNC retiming, conversion
latency — from its weights. The user's call: **second opinions should be able to look things up.**

**What is allowed.** `search_web` and `read_url_content`, beside `finish`, on both transports:
`agy.consultant.WEB_TOOLS` in `SECOND_OPINION_POLICY`, and `SEARCH_WEB` / `READ_URL_CONTENT` in the
SDK consultant's `builtin_tools`. Nothing else moves: no repository read, no command, no write.

**The line is this machine, not "tools".** A web search runs on Google's side, but a page read runs
in the local harness, and its URL is the one argument that can point it back here — `file://`,
`localhost`, the loopback, private and link-local ranges, and dotless intranet names. So the page read
is allowed only when [`antigravity.web.public_url`](../../src/aic_dc/antigravity/web.py) holds for its
URL: on `agy` through a new `StaticPolicy.conditions` field checked by `StaticPolicy.admits`, on the
SDK through `policy.allow(..., when=public_url_call)`. The URL key is matched case-insensitively,
because the SDK spells it `url` and `agy` spells it `Url` (measured in P24 arm C's schema error).

**The invariant guard moved with it.** `_no_tools_or_fail` became `_web_only_or_fail`: it still
refuses to launch a policy permitting anything beyond `CONTROL_TOOLS`, now plus `WEB_TOOLS`, and also
refuses a policy that permits `read_url_content` with no URL condition. `_missing_from_binary`
ignores the web tools, which are a capability rather than a need — a binary without them still ends
its turn.

**What the asking model is told changed from "nothing was looked up" to "nothing came from the
repository".** `_grounding`'s posture now says the consultant may search the web and read public pages
but cannot read a file on this machine or run a command, and asks the reader to check anything it
attributes to a web source against that source. A lookup is not a verification. The tab's posture
notice and the two `agy` pump notices say the same.

**Accepted costs, stated rather than discovered later:**

- **Outbound data.** Whatever the asking agent put in `context` can now leave in a search query or a
  URL. Before this, it reached Google only as the prompt itself.
- **DNS rebinding is not caught.** The URL test is syntactic: resolving the host in the gate would
  block on DNS and would not bind the fetch, which resolves again. A public name pointing at a private
  address gets through.
- **A conditionally refused page read is not counted as ungrounded.** The pump's barred-tool
  accounting is by name, and `read_url_content` is now permitted by name, so a refused `file://` read
  shows as an errored card carrying the gate's reason rather than raising
  `consultation_ungrounded`.
- The `agy` pump tests keep their captured `read_url_content` refusals by running under a no-tools
  policy of their own (`BARRING_POLICY` in `tests/test_agy_steps.py`); what they defend is how a
  barred call is read, which does not depend on which names are barred.
