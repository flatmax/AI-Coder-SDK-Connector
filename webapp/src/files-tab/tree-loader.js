// File-tree loader and downstream prop wiring.
//
// Extracted from index.js. The tree-load lifecycle is
// the longest single flow in the orchestrator — fetch
// tree + branch info, build status data, derive flat
// repo-files, expand what the user was working on, push
// to children. This module owns it.
//
// Cross-module dependencies:
//
//   - exclusion.js's `applyExclusion` for the
//     state-loaded restore path
//
// Reactive state read here lives on the host:
// `_latestTree`, `_latestStatusData`,
// `_latestBranchInfo`, `_repoFiles`, `_treeLoaded`,
// `_initialAutoExpand`, `_childPropsPushed`,
// `_reviewState`, `_activePath`. Mutations to these
// fields go through plain assignment — every push to
// children happens via `pushChildProps` which calls
// `requestUpdate` on each.

import { applyExclusion } from './exclusion.js';
import { EMPTY_TREE } from './constants.js';
import { flattenTreePaths } from './helpers.js';

/**
 * Walk a file tree and collect every file node's path
 * for which `is_binary === true`. The picker dims and
 * italicises them: a binary is a file the user can open
 * in the viewer only as bytes, and one whose path is
 * rarely what they mean to hand the agent.
 *
 * It is a display hint and nothing more. Deny-read math
 * deliberately counts binaries (see the picker's
 * `_collectDescendantFiles`) — the agent can attempt a
 * read on a PDF as readily as on a source file.
 */
function collectBinaryPaths(node) {
  const out = new Set();
  function walk(n) {
    if (!n || typeof n !== 'object') return;
    if (n.type === 'file') {
      if (n.is_binary === true && typeof n.path === 'string') {
        out.add(n.path);
      }
      return;
    }
    for (const child of n.children || []) walk(child);
  }
  walk(node);
  return out;
}

/**
 * Fetch the file tree + branch info and update every
 * downstream consumer. Two RPCs in parallel; tree
 * failure is fatal for this load (nothing useful to
 * display), branch failure degrades to no-pill state.
 *
 * Builds:
 *   - `_latestTree` — root node for the picker
 *   - `_latestStatusData` — Sets / Map for O(1)
 *     per-row lookup during render
 *   - `_latestBranchInfo` — picker root-row pill
 *   - `_repoFiles` — flat list for chat-panel
 *     mention detection
 *
 * Then runs the first-load auto-expand pass (one-shot,
 * gated by `_initialAutoExpand`) and pushes to
 * children.
 */
export async function loadFileTree(host) {
  let tree;
  let branchResult;
  try {
    const [treeValue, branchValue] = await Promise.allSettled([
      host.rpcExtract('Repo.get_file_tree'),
      host.rpcExtract('Repo.get_current_branch'),
    ]);
    if (treeValue.status === 'rejected') throw treeValue.reason;
    tree = treeValue.value;
    branchResult =
      branchValue.status === 'fulfilled' ? branchValue.value : null;
    if (branchValue.status === 'rejected') {
      // Log but don't toast — a missing branch pill is
      // a minor regression compared to a broken tree.
      console.warn(
        '[files-tab] get_current_branch failed',
        branchValue.reason,
      );
    }
  } catch (err) {
    console.error('[files-tab] get_file_tree failed', err);
    host._showToast(
      `Failed to load file tree: ${err?.message || err}`,
      'error',
    );
    return;
  }
  // The repo returns the full shape documented in
  // src/aic_dc/repo.py — `tree` is the nested node plus
  // sibling arrays (modified, staged, etc.).
  //
  // Direct-update pattern (see class docstring) — we
  // write `picker.tree` directly inside pushChildProps
  // and flip `_treeLoaded` AFTER, so our own re-render
  // can't clobber the assignment. The template binds
  // `.tree` via a getter that reads from `_latestTree`,
  // which we update here.
  host._latestTree = tree?.tree || EMPTY_TREE;
  // Build status data from the RPC's sibling arrays.
  // Repo.get_file_tree returns `modified`, `staged`,
  // `untracked`, `deleted` as path-string arrays and
  // `diff_stats` as `{path: {added, removed}}`. Convert
  // to Sets / Map here so the picker's per-row render
  // stays O(1) per lookup rather than O(N) scans.
  // Defensive — any missing / malformed field falls
  // back to an empty collection so a partial response
  // doesn't crash the picker.
  host._latestStatusData = {
    modified: new Set(
      Array.isArray(tree?.modified) ? tree.modified : [],
    ),
    staged: new Set(
      Array.isArray(tree?.staged) ? tree.staged : [],
    ),
    untracked: new Set(
      Array.isArray(tree?.untracked) ? tree.untracked : [],
    ),
    deleted: new Set(
      Array.isArray(tree?.deleted) ? tree.deleted : [],
    ),
    diffStats: new Map(
      tree?.diff_stats && typeof tree.diff_stats === 'object'
        ? Object.entries(tree.diff_stats)
        : [],
    ),
  };
  // Build branch info from the second RPC. Defensive —
  // a null `branchResult` (RPC rejected or returned
  // nothing) degrades to the "no branch pill" state.
  // The tree's root node carries the repo name as
  // `name`, so we thread that through for the root
  // row's tooltip even when branch info isn't
  // available.
  const repoName =
    typeof host._latestTree?.name === 'string'
      ? host._latestTree.name
      : '';
  host._latestBranchInfo = {
    branch:
      typeof branchResult?.branch === 'string'
        ? branchResult.branch
        : null,
    detached: branchResult?.detached === true,
    sha:
      typeof branchResult?.sha === 'string'
        ? branchResult.sha
        : null,
    repoName,
  };
  // Derive the flat file list and push to the chat
  // panel so file mentions in assistant output get
  // wrapped. The chat panel's `repoFiles` prop short-
  // circuits on empty input, so before the first load
  // the cost is zero.
  host._repoFiles = flattenTreePaths(host._latestTree);
  // Collect binary paths so the picker can dim them.
  host._binaryFiles = collectBinaryPaths(host._latestTree);
  // First-load auto-expand — opens the directories
  // holding every file with pending changes, so the work
  // in progress is on screen without the user walking
  // the tree to it. Runs exactly once per component
  // lifetime; subsequent reloads do nothing here. The
  // flag flip happens synchronously so a re-entrant
  // reload during the RPC that got us here can't expand
  // twice.
  if (host._initialAutoExpand) {
    host._initialAutoExpand = false;
    applyInitialAutoExpand(host);
  }
  host._denyTreeLoaded = true;
  collapseFullyDeniedDirs(host);
  // Reset the push flag — a fresh tree load means the
  // children need fresh props, even if a previous load
  // already pushed once. `updated()` will retry if the
  // call below is too early in the lifecycle.
  host._childPropsPushed = false;
  pushChildProps(host);
  host._treeLoaded = true;
}

/**
 * Apply the first-load auto-expand rule: open the
 * ancestor directories of every changed file (modified
 * ∪ staged ∪ untracked ∪ deleted) so the work in
 * progress is visible without walking the tree.
 *
 * This used to also *select* those files, seeding the
 * turn-framing hint. It no longer does. Git knowing a
 * file changed is not the user saying they mean it, and
 * the framing block said "the user has selected" about a
 * set the user never touched (``specs5/plan/decisions.md``
 * CC-21). Showing them is the honest half of that rule:
 * an expanded directory makes a claim about where to
 * look, not about what the user wants read.
 *
 * Called exactly once per component lifetime, by
 * `loadFileTree` after status data is built. The
 * subsequent `pushChildProps` call picks up the
 * mutations and pushes them to the picker in a single
 * render cycle.
 */
export function applyInitialAutoExpand(host) {
  const changed = new Set();
  const sd = host._latestStatusData;
  if (sd) {
    if (sd.modified instanceof Set) {
      for (const p of sd.modified) changed.add(p);
    }
    if (sd.staged instanceof Set) {
      for (const p of sd.staged) changed.add(p);
    }
    if (sd.untracked instanceof Set) {
      for (const p of sd.untracked) changed.add(p);
    }
    if (sd.deleted instanceof Set) {
      for (const p of sd.deleted) changed.add(p);
    }
  }
  if (changed.size === 0) {
    // Clean working tree — nothing to reveal.
    return;
  }
  expandAncestorsOf(host, changed);
}

/**
 * Mark every ancestor directory of every path in
 * `paths` as expanded in the picker. Mutates the
 * picker's `_expanded` Set directly. Called from
 * `applyInitialAutoExpand`; safe to call before the
 * first `pushChildProps` because it updates an
 * internal-state Set that the picker consults on its
 * next render.
 */
export function expandAncestorsOf(host, paths) {
  const picker = host._picker();
  if (!picker) {
    // Picker not mounted yet — defer. The first
    // `pushChildProps` retry through `updated()` will
    // bring the picker into view, but the expansion
    // state won't be re-derived there. Fall through
    // to directly mutating the set we track pre-mount.
    // The picker's default `_expanded` starts empty;
    // we can't reach into it until it mounts, so in
    // the rare mount-order case (picker not yet
    // visible when auto-expand runs) we just skip
    // the expansion — the user can still walk the
    // tree to the changed files manually.
    return;
  }
  const next = new Set(picker._expanded);
  for (const path of paths) {
    if (typeof path !== 'string' || !path) continue;
    const parts = path.split('/');
    let acc = '';
    // Stop before the last part — that's the file
    // itself, not a directory to expand.
    for (let i = 0; i < parts.length - 1; i += 1) {
      acc = acc ? `${acc}/${parts[i]}` : parts[i];
      next.add(acc);
    }
  }
  picker._expanded = next;
}

/**
 * First-load fold of fully-denied directories: collapse every
 * directory whose descendant files are all denied Read (the rows
 * the picker strikes through). Their contents are, by the user's
 * own rule, off limits to the agent, so opening them on load is
 * noise — even when the changed-files auto-expand above would.
 *
 * Runs once per component lifetime, i.e. once per browser
 * refresh, and only after BOTH inputs exist: the tree (from
 * `loadFileTree`) and the deny list (from `onStateLoaded`). They
 * arrive in either order, so each calls this and the second one
 * does the work. Later deny changes don't fold anything — a
 * directory the user denies while looking at it stays open.
 */
export function collapseFullyDeniedDirs(host) {
  if (!host._initialDenyCollapse) return;
  // Explicit flags rather than `_latestTree`, which starts as the
  // EMPTY_TREE placeholder and so is truthy before any load.
  if (!host._denyStateLoaded || !host._denyTreeLoaded) return;
  const picker = host._picker();
  if (!picker) return;
  host._initialDenyCollapse = false;
  const denied = host._excludedFiles;
  if (!(denied instanceof Set) || denied.size === 0) return;
  const fold = new Set();
  // Post-order walk: returns whether every file under `node` is
  // denied, and records each such directory on the way back up.
  const walk = (node) => {
    if (!node) return false;
    if (node.type === 'file') return denied.has(node.path);
    const children = node.children || [];
    let all = children.length > 0;
    for (const child of children) {
      if (!walk(child)) all = false;
    }
    // A directory with no files under it isn't struck through
    // (the picker's rule), so it isn't folded either.
    if (all && node.path) fold.add(node.path);
    return all;
  };
  walk(host._latestTree);
  if (fold.size === 0) return;
  const next = new Set(
    [...picker._expanded].filter((p) => !fold.has(p)),
  );
  if (next.size === picker._expanded.size) return;
  picker._expanded = next;
  picker.requestUpdate?.();
}

/**
 * Push tree-derived state to picker and chat-panel
 * children.
 *
 * Called both from `loadFileTree` (first-time
 * populate) and from `updated` after the initial
 * render (retry path for the race where RPC-ready
 * fires before the template has committed and
 * `host._chat()` returns null). The retry is guarded
 * by `_childPropsPushed` so a successful push isn't
 * redone on every subsequent update.
 *
 * Returns true when both children were reachable and
 * received their props — the caller uses this to mark
 * the push complete.
 */
export function pushChildProps(host) {
  const picker = host._picker();
  const chat = host._chat();
  if (!picker || !chat) {
    // One or both children not mounted yet.
    // `updated()` will retry after the first render
    // commits.
    return false;
  }
  picker.tree = host._latestTree;
  picker.statusData = host._latestStatusData;
  picker.branchInfo = host._latestBranchInfo;
  picker.excludedFiles = new Set(host._excludedFiles);
  picker.binaryFiles = host._binaryFiles
    ? new Set(host._binaryFiles)
    : new Set();
  picker.activePath = host._activePath;
  picker.reviewState = host._reviewState;
  picker.docConvertAvailable = !!host._docConvertAvailable;
  picker.requestUpdate();
  chat.repoFiles = host._repoFiles;
  chat.requestUpdate();
  host._childPropsPushed = true;
  return true;
}

/**
 * `files-modified` window event — fires after commit /
 * reset / any server-side file-tree mutation. Phase 2d
 * extends per-file invalidation; for now a full reload
 * is fine.
 */
export function onFilesModified(host) {
  loadFileTree(host);
}

/**
 * `state-loaded` window event from AppShell — fires
 * after every successful `get_current_state()` fetch
 * (initial connect and reconnects). Restore the
 * server's authoritative deny-read set so a browser
 * refresh preserves the permission rules the user
 * wrote.
 *
 * No selection is restored, because none is kept: a
 * file the user wants read is named in the prompt, and
 * a sent prompt needs nothing carried across a refresh
 * (``specs5/plan/decisions.md`` CC-21). Deny rules are
 * the opposite — they outlive the turn they were
 * written in, which is exactly why they survive here.
 *
 * Also restores review state so the picker's amber
 * banner reappears after a browser refresh during an
 * active review. Without this, the post-refresh UI
 * looks identical to non-review mode even though git
 * HEAD is detached at the merge-base — confusing,
 * because the user has no affordance to exit review
 * and recover their original branch.
 */
export function onStateLoaded(host, event) {
  const state = event?.detail;
  if (!state || typeof state !== 'object') return;
  // `denied_read_files`, not the pre-CC-14
  // `excluded_index_files` this used to read. The rename
  // landed on the backend and not here, so the restore
  // silently did nothing: every refresh dropped the
  // user's deny rules out of the picker while the CLI
  // went on honouring them, which reads as the rules
  // having been forgotten.
  const excluded = state.denied_read_files;
  if (Array.isArray(excluded)) {
    applyExclusion(
      host, new Set(excluded), /* notifyServer */ false,
    );
  }
  host._denyStateLoaded = true;
  collapseFullyDeniedDirs(host);
  const review =
    state.review_state && typeof state.review_state === 'object'
      ? state.review_state
      : null;
  if (review && review.active) {
    host._reviewState = review;
    const picker = host._picker();
    if (picker) {
      picker.reviewState = review;
      picker.requestUpdate();
    }
  }
  // Doc Convert availability — flagged in the state snapshot
  // when markitdown is importable on the server. The picker's
  // toolbar gates a doc-convert button on this flag (replaces
  // the legacy floating FAB owned by the shell). Push through
  // pushChildProps so a missing picker mount is retried via
  // the orchestrator's existing updated() retry path.
  if (typeof state.doc_convert_available === 'boolean') {
    host._docConvertAvailable = state.doc_convert_available;
    pushChildProps(host);
  }
}