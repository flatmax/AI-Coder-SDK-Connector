// Absolute image paths in rendered chat HTML, marked so the chat panel can
// preview the picture while the path is hovered.
//
// A file mention (file-mentions.js) is matched against the repository's file
// list and navigates on click. An image path needs neither: the path names
// itself, and whether the file can be read is the reader's question
// (`loadToolImage` in chat-panel/tool-images.js). A path outside the
// repository is still marked, so the hover can say why it shows nothing
// rather than the path silently doing nothing.
//
// **Matched on the text as drawn, not segment by segment.** An agent most
// often names the files it wrote in backticks or in a code block, and inside
// a fenced block highlight.js may cut a path into tokens: a lone path in an
// unlabelled (or `text`) fence is auto-detected as CSS, and
// `/repo/image-test/red-circle.jpg` arrives as `/repo/<span>image</span>-test/
// red-<span>circle</span><span>.jpg</span>`. So `<span>` tags are read as
// transparent and the path is found in the visible text. Every other tag ends
// a run, so a path never joins text from two paragraphs, list items or cells.
// A marked path loses its highlighting colours, and a path is not code.
//
// Paths in code are marked, unlike mentions. A mention is kept out of code
// because clicking it navigates; this is a hover that changes nothing, and
// copying is unaffected because the span adds no text.
//
// Governing spec: specs5/5-webapp/chat.md § Image Paths.

/**
 * Extensions an image path must end in. The same set the tool cards draw as
 * thumbnails (chat-panel/tool-images.js); SVG has its own viewer.
 */
const IMAGE_EXT = /\.(?:png|jpe?g|gif|webp)$/i;

/** Cheap pre-filter: most messages name no image at all. */
const MAYBE_IMAGE = /\.(?:png|jpe?g|gif|webp)/i;

/**
 * A run that could be an absolute path: a slash, then anything up to
 * whitespace, markup, a quote, a bracket or an ampersand. A path with any of
 * those in it is not previewed.
 */
const PATH_RUN = /\/[^\s<>"'`&()[\]{}|\\]+/g;

/** Sentence punctuation after a path, which is not part of it. */
const TRAILING_PUNCTUATION = /[.,;:!?]+$/;

/**
 * The characters the escaped entities in rendered text stand for. Anything
 * else decodes to `&`, which ends a run: a path is never guessed across an
 * entity this does not know.
 */
const ENTITIES = {
  '&amp;': '&',
  '&lt;': '<',
  '&gt;': '>',
  '&quot;': '"',
  '&#39;': "'",
  '&#039;': "'",
  '&nbsp;': ' ',
};

/** Stands for a tag that is not a `<span>`: whitespace, so it ends a run. */
const BREAK = '\n';

/**
 * What may stand before the leading slash of an absolute path. A path
 * character there makes it the tail of a relative path (`src/a.png`,
 * `./a.png`); `~` makes it home-relative, which the browser cannot resolve;
 * `:` makes it a URL (`https://host/a.png`, `file:///a.png`).
 */
export function startsAbsolute(before) {
  return before === '' || !/[A-Za-z0-9_\-./~:]/.test(before);
}

/**
 * The text an HTML string draws, with where each character came from.
 *
 * `starts[i]` and `ends[i]` bound the HTML that drew visible character `i`:
 * one character, or a whole entity. A `<span>` tag draws nothing and gets no
 * entry. Any other tag draws one `BREAK`, bounded by the tag.
 */
function flatten(html) {
  let text = '';
  const starts = [];
  const ends = [];
  const push = (ch, start, end) => {
    text += ch;
    starts.push(start);
    ends.push(end);
  };
  let i = 0;
  while (i < html.length) {
    const ch = html[i];
    if (ch === '<') {
      const close = html.indexOf('>', i);
      if (close === -1) break;
      if (!/^<\/?span[\s>]/.test(html.slice(i, close + 1))) push(BREAK, i, close + 1);
      i = close + 1;
      continue;
    }
    if (ch === '&') {
      const semi = html.indexOf(';', i);
      if (semi !== -1 && semi - i < 8) {
        push(ENTITIES[html.slice(i, semi + 1)] ?? '&', i, semi + 1);
        i = semi + 1;
        continue;
      }
    }
    push(ch, i, i + 1);
    i += 1;
  }
  return { text, starts, ends };
}

/** The tag that starts at `at`, or ''. */
function tagAt(html, at) {
  if (html[at] !== '<') return '';
  const close = html.indexOf('>', at);
  return close === -1 ? '' : html.slice(at, close + 1);
}

/** The tag that ends just before `at`, or ''. */
function tagBefore(html, at) {
  if (html[at - 1] !== '>') return '';
  const open = html.lastIndexOf('<', at - 1);
  return open === -1 ? '' : html.slice(open, at);
}

/**
 * Widen `[start, end)` until it holds whole `<span>` elements, or return
 * null if it cannot.
 *
 * A path can begin inside a span that closes within it, or end inside one
 * that opened within it. The marked span replaces the whole range, so every
 * span the range cuts must be taken in whole, and that is only possible when
 * the opening tag sits right before the range or the closing tag right after
 * it. A path that ends partway into a span's text is left alone: the rest of
 * that text would be swallowed with it.
 */
function balance(html, start, end) {
  let unopened = 0;
  let unclosed = 0;
  for (const [tag] of html.slice(start, end).matchAll(/<[^>]*>/g)) {
    if (tag.startsWith('</')) {
      if (unclosed > 0) unclosed -= 1;
      else unopened += 1;
    } else {
      unclosed += 1;
    }
  }
  while (unopened > 0) {
    const tag = tagBefore(html, start);
    if (!/^<span[\s>]/.test(tag)) return null;
    start -= tag.length;
    unopened -= 1;
  }
  while (unclosed > 0) {
    const tag = tagAt(html, end);
    if (!/^<\/span\s*>$/.test(tag)) return null;
    end += tag.length;
    unclosed -= 1;
  }
  return { start, end };
}

/** Escape a path for use as both an attribute value and element text. */
function escapeHtml(text) {
  return String(text)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#039;');
}

/**
 * Wrap every absolute path to a raster image in `html` in
 * `<span class="image-path" data-image-path="…">`.
 *
 * Only text is matched, never a tag's attributes. Returns the input
 * unchanged when it names no image, so the panel can call it on every
 * message.
 *
 * @param {string} html — rendered-markdown HTML
 * @returns {string}
 */
export function markImagePaths(html) {
  if (typeof html !== 'string' || html === '') return html || '';
  if (!MAYBE_IMAGE.test(html)) return html;
  const { text, starts, ends } = flatten(html);
  const ranges = [];
  for (const match of text.matchAll(PATH_RUN)) {
    const first = match.index;
    if (!startsAbsolute(first > 0 ? text[first - 1] : '')) continue;
    const path = match[0].replace(TRAILING_PUNCTUATION, '');
    if (!IMAGE_EXT.test(path)) continue;
    const range = balance(html, starts[first], ends[first + path.length - 1]);
    if (range) ranges.push({ ...range, path });
  }
  // Right to left, so each replacement leaves the offsets before it valid.
  let out = html;
  for (const { start, end, path } of ranges.reverse()) {
    const safe = escapeHtml(path);
    out = `${out.slice(0, start)}<span class="image-path" data-image-path="${safe}">${safe}</span>${out.slice(end)}`;
  }
  return out;
}
