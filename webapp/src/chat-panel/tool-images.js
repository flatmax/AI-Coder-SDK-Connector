// Tool-card thumbnails: the pictures a tool call wrote.
//
// A tool card already names every file it wrote, as chips in its footer
// (`files_modified`). For an image that name was the only thing on screen.
// Opening the chip does not help either: every non-SVG file goes to the
// diff viewer, which refuses binary content. A generated image reached the
// repository and could not be seen anywhere in the app.
//
// So a card draws a thumbnail for each image file it wrote, in the same
// tile a pasted image gets, with the same lightbox and re-attach button.
// The bytes come from `Repo.get_file_base64`, the read the SVG viewer and
// the markdown preview already use for repository images. They are fetched
// once per path, when the card is first drawn, and cached on the panel.
//
// A subagent row shows the same pictures as a hover preview: the row is
// collapsed by default, so the card holding the thumbnail is out of sight
// (`renderImagePeek` below). Same read, same cache.
//
// So does an absolute image path written in a message, by the user or the
// agent (`onImagePathOver` below). `markImagePaths` in file-mentions.js
// marks the path when the message is rendered; this module shows it.
//
// And so does a card whose *result* was a picture: a `Read` of an image, a
// browser screenshot. Those bytes are in the transcript, not necessarily in
// the repository (`/tmp/…` is common), so they arrive as pointers resolved
// through `history_image`, the read a pasted image uses, rather than
// through `Repo.get_file_base64` (`toolResultImageRefs` below).
//
// Governing spec: specs5/5-webapp/chat.md § Tool Cards, § Tool Result
// Images, § Subagent Activity and § Image Paths; the producers are
// `AgyTranslator.image_collected` (src/aic_dc/agy/steps.py) and
// `history.tool_result_image_refs` (src/aic_dc/claude_code/history.py).

import { html, nothing } from 'lit';

import { fetchImageRef, IMAGE_TIMEOUT_MS, imageRefKey } from '../image-refs.js';
import { getRepoRoot, toRepoPath } from '../repo-path.js';
import { withRpcTimeout } from '../rpc.js';
import { isRasterImagePath } from '../viewer-routing.js';
import { openLightbox, reattachImage } from './input.js';

/** The image files among a card's written files, in order. */
export function toolImagePaths(files) {
  if (!Array.isArray(files)) return [];
  return files.filter(isRasterImagePath);
}

/**
 * Every image the tool cards among `blocks` wrote, once each, in order.
 *
 * A superseded card is skipped, the same rule the row's own call count uses:
 * its result was replaced, so what it once said it wrote is not evidence.
 */
export function blockImagePaths(blocks) {
  const paths = [];
  for (const block of Array.isArray(blocks) ? blocks : []) {
    if (!block || block.kind !== 'tool' || block.superseded) continue;
    for (const path of toolImagePaths(block.result?.files_modified)) {
      if (!paths.includes(path)) paths.push(path);
    }
  }
  return paths;
}

/**
 * Fetch one written image into the panel's cache, once.
 *
 * The entry is set to pending *before* the await, so the render that calls
 * this on every repaint starts one read per path, not one per frame. A
 * failure is cached too. A file that could not be read is drawn as a
 * missing tile with the reason, and is not retried on every repaint.
 *
 * A path outside the repository is not read. `Repo.get_file_base64` takes
 * repository-relative paths only, and the chip beside the tile already shows
 * the absolute path. An absolute path read before the repository root is
 * published is neither read nor judged: it is left uncached, so the next
 * repaint after the root arrives tries again.
 */
export async function loadToolImage(panel, path) {
  if (!panel) return;
  if (!panel._toolImageData) panel._toolImageData = new Map();
  const cache = panel._toolImageData;
  if (cache.has(path)) return;
  const relative = toRepoPath(path);
  if (typeof relative !== 'string' || !relative) return;
  if (relative.startsWith('/')) {
    if (getRepoRoot()) {
      cache.set(path, { error: 'Outside the repository, so not previewed' });
    }
    return;
  }
  if (!panel.rpcConnected || typeof panel.rpcExtract !== 'function') return;
  cache.set(path, { pending: true });
  let entry;
  try {
    const result = await withRpcTimeout(
      panel.rpcExtract('Repo.get_file_base64', relative),
      IMAGE_TIMEOUT_MS,
      'get_file_base64',
    );
    entry = result && result.data_uri
      ? { dataUri: String(result.data_uri) }
      : {
        error: (result && result.error && String(result.error))
          || 'That image could not be read',
      };
  } catch (err) {
    console.error('[chat-panel] get_file_base64 failed', err);
    entry = { error: err?.message || 'That image could not be read' };
  }
  cache.set(path, entry);
  panel.requestUpdate?.();
}

// ---------------------------------------------------------------
// Pictures a tool answered with
// ---------------------------------------------------------------

function isRef(ref) {
  return Boolean(ref && typeof ref === 'object' && imageRefKey(ref));
}

/**
 * Remember the pointers a `tool-result-images` event carried, by card.
 *
 * Kept on the panel by `tool_use_id` rather than written into a turn's
 * blocks. The event and the card's `tool-result` race: the pointers need
 * the reply entry, which the CLI writes after the SDK has already handed
 * the result over, but nothing guarantees which lands first. A map read at
 * render time does not care, and it reaches the same card wherever it is
 * drawn, a subagent's tab included. The ids are the SDK's and unique, so
 * the map is not cleared on a session switch.
 *
 * Returns whether anything new was added. A pointer already known is not
 * added twice: a retried mirror batch must not draw a picture twice.
 */
export function noteToolResultImages(panel, refs) {
  if (!panel || !Array.isArray(refs)) return false;
  if (!panel._toolResultImageRefs) panel._toolResultImageRefs = new Map();
  const map = panel._toolResultImageRefs;
  let added = false;
  for (const ref of refs) {
    if (!isRef(ref) || typeof ref.tool_use_id !== 'string' || !ref.tool_use_id) continue;
    const known = map.get(ref.tool_use_id) || [];
    const key = imageRefKey(ref);
    if (known.some((other) => imageRefKey(other) === key)) continue;
    map.set(ref.tool_use_id, [...known, ref]);
    added = true;
  }
  return added;
}

/**
 * The pointers to the pictures a card's tool answered with, always an array.
 *
 * A card rendered from the transcript carries them on its result. A live
 * card is matched by its id in the map `noteToolResultImages` fills.
 */
export function toolResultImageRefs(panel, block) {
  const own = block?.result?.image_refs;
  if (Array.isArray(own) && own.length) return own.filter(isRef);
  const id = block?.result?.tool_use_id || block?.block_id;
  const live = id ? panel?._toolResultImageRefs?.get(id) : null;
  return Array.isArray(live) ? live : [];
}

/**
 * Fetch one pointer's picture into the panel's pointer cache, once.
 *
 * The cache pasted images use (`_imageRefData`); a tool result's key has a
 * fourth part, so the two never collide. Pending is set before the await
 * for the same reason `loadToolImage` sets it, and a failure is cached so
 * it is not retried on every repaint.
 */
export async function loadToolRefImage(panel, ref) {
  const key = imageRefKey(ref);
  if (!panel || !key) return;
  if (!panel._imageRefData) panel._imageRefData = new Map();
  const cache = panel._imageRefData;
  if (cache.has(key)) return;
  if (!panel.rpcConnected || typeof panel.rpcExtract !== 'function') return;
  cache.set(key, { pending: true });
  cache.set(key, await fetchImageRef(panel, ref, 'chat-panel'));
  panel.requestUpdate?.();
}

/**
 * One peek or tile item per pointer, labelled for a caption.
 *
 * `label` is what the card was about: the path a `Read` was given, or the
 * tool's name. Numbered when the tool answered with more than one.
 */
export function refImageItems(refs, label) {
  const list = Array.isArray(refs) ? refs.filter(isRef) : [];
  return list.map((ref, index) => ({
    ref,
    label: list.length > 1 ? `${label} (${index + 1} of ${list.length})` : label,
  }));
}

/**
 * The thumbnails for the pictures a card's tool answered with, or `nothing`.
 *
 * Drawn in the card's open body only, unlike a written image's, which is
 * always on show. A written picture is the work; a picture read is what the
 * agent looked at, and the header's hover preview already shows it without
 * opening the card. Started here rather than when the card is drawn closed,
 * so a session full of screenshots costs nothing until one is looked at.
 */
export function renderToolResultImages(panel, items) {
  if (!Array.isArray(items) || items.length === 0) return nothing;
  for (const item of items) {
    if (!panel?._imageRefData?.has(imageRefKey(item.ref))) loadToolRefImage(panel, item.ref);
  }
  return html`
    <div class="tool-images tool-result-images" role="list">
      ${items.map((item) => renderImageTile(panel, imageSource(panel, item)))}
    </div>
  `;
}

/**
 * What the cache holds for a peek or tile item, and what to call it.
 *
 * An item is a path a tool wrote or named (a string), or a pointer with a
 * label (`refImageItems`).
 */
function imageSource(panel, item) {
  if (typeof item === 'string') {
    return { entry: panel?._toolImageData?.get(item), label: toRepoPath(item) };
  }
  return { entry: panel?._imageRefData?.get(imageRefKey(item?.ref)), label: item?.label || '' };
}

/** Start the read for an item not yet cached. */
function loadItem(panel, item) {
  if (typeof item === 'string') {
    if (!panel._toolImageData?.has(item)) loadToolImage(panel, item);
  } else if (!panel._imageRefData?.has(imageRefKey(item?.ref))) {
    loadToolRefImage(panel, item?.ref);
  }
}

/**
 * The thumbnails for a card's written images, or `nothing`.
 *
 * Starts the read for any path not yet cached. The tile holds its final size
 * while it waits, so the card does not jump when the picture lands.
 */
export function renderToolImages(panel, files) {
  const paths = toolImagePaths(files);
  if (paths.length === 0) return nothing;
  for (const path of paths) {
    if (!panel?._toolImageData?.has(path)) loadToolImage(panel, path);
  }
  return html`
    <div class="tool-images" role="list">
      ${paths.map((path) => renderImageTile(panel, imageSource(panel, path)))}
    </div>
  `;
}

// ---------------------------------------------------------------
// Hover preview
// ---------------------------------------------------------------

/** Space between the row and the preview, and from the area's edge. */
const PEEK_GAP = 6;
/** The largest and smallest side a previewed picture is drawn at. */
const PEEK_MAX = 256;
const PEEK_MIN = 64;
/** What the preview needs besides the picture: padding and the caption. */
const PEEK_CHROME = 48;

/**
 * Show the pictures `items` names beside `anchor`: a subagent row, an image
 * path in a message, or a tool card's summary.
 *
 * An item is a path (a string) or a pointer with a label
 * (`refImageItems`).
 *
 * Placed inside `.messages-wrapper`, not fixed to the viewport. The chat can
 * sit in a floating dialog with a `backdrop-filter`, and that makes the
 * dialog the box a fixed element is placed in, so viewport coordinates land
 * in the wrong place. Measured on the live page, 2026-12-12. The row itself
 * cannot hold it either: `.subagent-row` clips its overflow and `.messages`
 * scrolls.
 *
 * Opens on whichever side of the row has more room, and draws the picture
 * no larger than that room allows.
 *
 * Starts the read for any picture not yet cached, so a row nobody hovers
 * costs nothing.
 */
export function showImagePeek(panel, items, anchor) {
  if (!panel || !Array.isArray(items) || items.length === 0) return;
  const frame = anchor?.closest?.('.messages-wrapper');
  if (!frame) return;
  for (const item of items) loadItem(panel, item);
  const row = anchor.getBoundingClientRect();
  const box = frame.getBoundingClientRect();
  const roomAbove = row.top - box.top;
  const roomBelow = box.bottom - row.bottom;
  const above = roomAbove > roomBelow;
  const room = Math.max(above ? roomAbove : roomBelow, 0);
  panel._imagePeek = {
    items,
    anchor,
    tabId: panel._activeTabId,
    above,
    left: Math.max(PEEK_GAP, row.left - box.left),
    // From the wrapper's edge on the side the preview grows away from.
    edge: above
      ? box.bottom - row.top + PEEK_GAP
      : row.bottom - box.top + PEEK_GAP,
    size: Math.max(PEEK_MIN, Math.min(PEEK_MAX, room - PEEK_CHROME)),
  };
  panel.requestUpdate?.();
}

/** Take the hover preview down, if one is up. */
export function hideImagePeek(panel) {
  if (!panel?._imagePeek) return;
  panel._imagePeek = null;
  panel.requestUpdate?.();
}

/** The marked image path `target` is in, or null. */
function imagePathAt(target) {
  return target?.closest?.('.image-path') ?? null;
}

/**
 * Preview the picture an image path in a message names, while it is
 * hovered. Delegated from `.messages`: the path is a span inside
 * `unsafeHTML`, where Lit binds no listeners (rendering.js).
 *
 * `mouseover` fires again for every element the pointer crosses, so a
 * path already previewed is not measured and drawn a second time.
 */
export function onImagePathOver(panel, event) {
  const anchor = imagePathAt(event?.target);
  if (!anchor || panel?._imagePeek?.anchor === anchor) return;
  const path = anchor.getAttribute('data-image-path');
  if (path) showImagePeek(panel, [path], anchor);
}

/**
 * Take an image path's preview down when the pointer leaves the path.
 *
 * Only that path's preview: `mouseout` also fires between the path and
 * anything inside it, and on elements that opened no preview at all.
 */
export function onImagePathOut(panel, event) {
  const anchor = imagePathAt(event?.target);
  if (!anchor || anchor.contains(event.relatedTarget)) return;
  if (panel?._imagePeek?.anchor === anchor) hideImagePeek(panel);
}

/**
 * The hover preview, or `nothing`.
 *
 * Only on the tab it was opened on. Clicking a row's name opens the
 * subagent's tab and removes the row, so no `mouseleave` arrives. Without
 * this check the preview would be left floating over the tab just opened.
 *
 * Never takes the pointer (`pointer-events: none` in styles.js). A preview
 * that could be hovered would sit between the pointer and the row, and the
 * row would get a `mouseleave` that takes the preview down again.
 */
export function renderImagePeek(panel) {
  const peek = panel?._imagePeek;
  if (!peek || peek.tabId !== panel._activeTabId) return nothing;
  const style = [
    `left:${peek.left}px`,
    `${peek.above ? 'bottom' : 'top'}:${peek.edge}px`,
    `max-width:calc(100% - ${peek.left + PEEK_GAP}px)`,
    `--peek-size:${peek.size}px`,
  ].join(';');
  return html`
    <div class="image-peek ${peek.above ? 'above' : 'below'}" style=${style} aria-hidden="true">
      ${peek.items.map((item) => renderPeekTile(imageSource(panel, item)))}
    </div>
  `;
}

function renderPeekTile({ entry, label }) {
  // A preview cannot be hovered, so a failure says why in its caption, not
  // in a tooltip nobody can reach.
  const caption = entry?.error ? `${label}: ${entry.error}` : label;
  return html`
    <figure class="image-peek-tile">
      ${entry?.dataUri
        ? html`<img class="image-peek-img" src=${entry.dataUri} alt="" />`
        : html`<div class="image-peek-img image-peek-placeholder">
            ${entry?.error ? '🚫' : '🖼'}
          </div>`}
      <figcaption>${caption}</figcaption>
    </figure>
  `;
}

function renderImageTile(panel, { entry, label }) {
  if (entry?.dataUri) {
    return html`
      <div class="message-image-wrapper tool-image" role="listitem">
        <img
          class="message-image"
          src=${entry.dataUri}
          alt=${label}
          title="${label}: click to view"
          @click=${(event) => {
            event.stopPropagation();
            openLightbox(panel, entry.dataUri);
          }}
        />
        <button
          class="message-image-reattach"
          @click=${(event) => {
            event.stopPropagation();
            reattachImage(panel, entry.dataUri);
          }}
          aria-label="Attach this image to your message"
          title="Attach to composition"
        >
          📎
        </button>
      </div>
    `;
  }
  if (entry?.error) {
    return html`
      <div
        class="message-image-wrapper tool-image message-image-missing"
        role="listitem"
        title="${label}: ${entry.error}"
      >
        🚫
      </div>
    `;
  }
  return html`
    <div
      class="message-image-wrapper tool-image message-image-pending"
      role="listitem"
      title=${label}
    >
      🖼
    </div>
  `;
}
