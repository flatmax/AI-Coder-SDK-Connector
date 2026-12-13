// Tests for image-paths.js: absolute image paths in rendered chat HTML,
// marked for a hover preview.
//
// The properties worth failing over:
//
//   1. **A full path to an image is marked wherever it is drawn**: prose,
//      inline code, and fenced blocks, including the ones highlight.js
//      cuts into tokens. That last is the common case for a lone path.
//   2. **Nothing else is.** Relative paths, home-relative paths and URLs
//      cannot be read by the panel; other extensions are not pictures.
//   3. **The markup stays well formed.** A span the path cuts is taken in
//      whole or the path is left alone; attributes are never touched.

import { describe, expect, it } from 'vitest';

import { markImagePaths, startsAbsolute } from './image-paths.js';
import { findFileMentions } from './file-mentions.js';
import { renderMarkdown } from './markdown.js';

const PIC = '/home/me/repo/image-test/red-circle.jpg';
const OTHER = '/tmp/blue-square.png';
const span = (path) =>
  `<span class="image-path" data-image-path="${path}">${path}</span>`;

describe('markImagePaths in prose', () => {
  it('marks an absolute image path', () => {
    expect(markImagePaths(`<p>Saved to ${PIC} just now</p>`))
      .toBe(`<p>Saved to ${span(PIC)} just now</p>`);
  });

  it('marks every raster extension, in any case', () => {
    for (const ext of ['png', 'jpg', 'jpeg', 'gif', 'webp', 'PNG', 'JPG']) {
      const path = `/tmp/pic.${ext}`;
      expect(markImagePaths(`<p>${path}</p>`)).toBe(`<p>${span(path)}</p>`);
    }
  });

  it('leaves other files alone, SVG included', () => {
    for (const path of ['/tmp/a.svg', '/tmp/a.py', '/tmp/a.png.bak', '/tmp/a.pngx']) {
      expect(markImagePaths(`<p>${path}</p>`)).toBe(`<p>${path}</p>`);
    }
  });

  it('leaves sentence punctuation and brackets outside the path', () => {
    expect(markImagePaths(`<p>See ${PIC}.</p>`)).toBe(`<p>See ${span(PIC)}.</p>`);
    expect(markImagePaths(`<p>${PIC}, then</p>`)).toBe(`<p>${span(PIC)}, then</p>`);
    expect(markImagePaths(`<p>(${PIC})</p>`)).toBe(`<p>(${span(PIC)})</p>`);
  });

  it('marks a path in quotes, which arrive escaped', () => {
    expect(markImagePaths(`<p>&quot;${PIC}&quot;</p>`))
      .toBe(`<p>&quot;${span(PIC)}&quot;</p>`);
    expect(markImagePaths(`<p>&#39;${PIC}&#39;</p>`))
      .toBe(`<p>&#39;${span(PIC)}&#39;</p>`);
  });

  it('does not mark relative, home-relative or URL paths', () => {
    for (const text of [
      'image-test/red-circle.jpg',
      './red-circle.jpg',
      '~/Pictures/red-circle.jpg',
      'https://example.com/red-circle.jpg',
      'file:///home/me/red-circle.jpg',
    ]) {
      expect(markImagePaths(`<p>${text}</p>`)).toBe(`<p>${text}</p>`);
    }
  });

  it('never touches attributes', () => {
    const html = `<a href="${PIC}" title="${OTHER}">link</a>`;
    expect(markImagePaths(html)).toBe(html);
  });

  it('marks several paths, each once', () => {
    expect(markImagePaths(`<li>${PIC} and ${OTHER}</li>`))
      .toBe(`<li>${span(PIC)} and ${span(OTHER)}</li>`);
  });

  it('never joins text across a tag that is not a span', () => {
    // `foo` and the path are in different paragraphs; read as one run, the
    // `o` before the slash would make the path look relative.
    expect(markImagePaths(`<p>foo</p><p>${PIC}</p>`))
      .toBe(`<p>foo</p><p>${span(PIC)}</p>`);
    // And a path cannot run on into the next item.
    expect(markImagePaths(`<li>/tmp/a</li><li>b.png</li>`))
      .toBe(`<li>/tmp/a</li><li>b.png</li>`);
  });

  it('marks the full path even when its tail is a file mention', () => {
    const mentioned = findFileMentions(`<p>${PIC}</p>`, ['image-test/red-circle.jpg']);
    expect(markImagePaths(mentioned)).toBe(`<p>${span(PIC)}</p>`);
  });

  it('returns non-strings and image-free HTML unchanged', () => {
    expect(markImagePaths('')).toBe('');
    expect(markImagePaths(null)).toBe('');
    expect(markImagePaths('<p>/usr/bin/env python</p>')).toBe('<p>/usr/bin/env python</p>');
  });
});

describe('markImagePaths in code', () => {
  it('marks a path in inline code', () => {
    expect(markImagePaths(renderMarkdown(`Wrote \`${PIC}\``)))
      .toContain(`<code>${span(PIC)}</code>`);
  });

  it('marks a path in a fenced block, however it was highlighted', () => {
    for (const fence of [
      `\n${PIC}`, // auto-detected as CSS, path cut into tokens
      `text\n${PIC}`, // the same: an unknown language is auto-detected
      `\n${PIC}\n${OTHER}`, // auto-detected as bash, path left whole
      `python\nopen("${PIC}")`, // inside a string token
    ]) {
      const fenced = markImagePaths(renderMarkdown(`\`\`\`${fence}\n\`\`\``));
      expect(fenced).toContain(span(PIC));
    }
  });

  it('takes the tokens a path was cut into, and nothing after it', () => {
    const fenced = renderMarkdown(`\`\`\`\n${PIC}\n\`\`\``);
    expect(fenced).toContain('hljs-selector-class');
    const marked = markImagePaths(fenced);
    expect(marked).toContain(`<code class="hljs language-css">${span(PIC)}`);
    expect(marked).not.toContain('hljs-selector');
    // Still one closing tag for every opening one.
    const opens = (marked.match(/<span[\s>]/g) || []).length;
    const closes = (marked.match(/<\/span>/g) || []).length;
    expect(opens).toBe(closes);
  });

  it('takes a span that opens right before the path', () => {
    expect(markImagePaths('<code><span class="t">/a</span>/b.png</code>'))
      .toBe(`<code>${span('/a/b.png')}</code>`);
  });

  it('leaves a path alone rather than cut a span it cannot take whole', () => {
    // Ends partway into a span's text: taking the span would take " more".
    const tail = '<code>/a/<span class="t">b.png more</span></code>';
    expect(markImagePaths(tail)).toBe(tail);
    // Begins partway into a span's text: taking it would take "x ".
    const head = '<code><span class="t">x /a</span>/b.png</code>';
    expect(markImagePaths(head)).toBe(head);
  });
});

describe('startsAbsolute', () => {
  it('accepts a slash after anything but a path character, a tilde or a colon', () => {
    for (const ch of ['', ' ', '\n', '>', ';', '(', '"']) {
      expect(startsAbsolute(ch)).toBe(true);
    }
    for (const ch of ['a', '0', '_', '-', '.', '/', '~', ':']) {
      expect(startsAbsolute(ch)).toBe(false);
    }
  });
});
