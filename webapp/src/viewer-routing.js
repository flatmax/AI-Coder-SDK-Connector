// Viewer routing — decide which viewer handles a given
// file path.
//
// Pure function, testable in isolation. Keeping the
// routing rule out of app-shell.js makes it easy to
// evolve later (e.g. a text viewer for huge files that
// Monaco can't handle) and lets us pin the contract with
// tests without mounting the shell.
//
// Current rule — SVG files go to the SVG viewer, raster
// images to the image viewer, everything else to the diff
// viewer. Matches specs5/5-webapp/shell.md § Viewer
// Background.

/**
 * Raster image extensions: the files the image viewer opens, the tool cards
 * draw as thumbnails, and the chat previews on hover. SVG is not among them;
 * it has its own viewer, which can edit it.
 */
const RASTER_IMAGE = /\.(?:png|jpe?g|gif|webp)$/i;

/** True when `path` names a raster image by its extension. */
export function isRasterImagePath(path) {
  return typeof path === 'string' && RASTER_IMAGE.test(path);
}

/** The element each viewer name is drawn by. */
const VIEWER_TAGS = {
  diff: 'aic-diff-viewer',
  svg: 'aic-svg-viewer',
  image: 'aic-image-viewer',
};

/** The tag of the element for viewer `name`, or null. */
export function viewerTag(name) {
  return VIEWER_TAGS[name] ?? null;
}

/** The viewer name for an element tag (any case), or null. */
export function viewerForTag(tag) {
  if (typeof tag !== 'string') return null;
  const lower = tag.toLowerCase();
  for (const [name, viewerTagName] of Object.entries(VIEWER_TAGS)) {
    if (viewerTagName === lower) return name;
  }
  return null;
}

/**
 * Return the viewer name for a given file path. Returns
 * null for paths that shouldn't be opened in any viewer
 * (empty string, malformed input).
 *
 * @param {string} path
 * @returns {'svg' | 'image' | 'diff' | null}
 */
export function viewerForPath(path) {
  if (typeof path !== 'string' || !path) return null;
  // Case-insensitive extension match. Windows convention
  // is usually uppercase (.SVG) but repos with .SVG files
  // are rare; still, insensitive matching costs nothing.
  const lower = path.toLowerCase();
  if (lower.endsWith('.svg')) return 'svg';
  if (isRasterImagePath(path)) return 'image';
  return 'diff';
}
