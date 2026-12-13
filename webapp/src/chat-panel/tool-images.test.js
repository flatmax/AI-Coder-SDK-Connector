// Tests for tool-images.js: the picture a tool call wrote, on its card.
//
// The properties worth failing over:
//
//   1. **An image a card wrote is drawn, not just named.** A generated image
//      that reaches the repository and cannot be seen anywhere in the app is
//      the defect this module exists to close.
//   2. **One read per path.** The renderer runs on every repaint. A read
//      started per frame would flood the RPC channel with base64.
//   3. **A failure is shown and kept.** A missing tile with the reason, not
//      a spinner forever and not a retry per repaint.
//   4. **Nothing is read before it can be judged.** An absolute path met
//      before the repository root is published is left for a later repaint,
//      not marked "outside the repository" for good.
//   5. **A collapsed subagent row previews its pictures on hover**, read
//      only when hovered, placed where the message area has room, and gone
//      when the pointer leaves or the tab changes.

import { html, render } from 'lit';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { resetRepoRoot, setRepoRoot } from '../repo-path.js';
import { renderSubagentRow, renderToolCard } from './block-render.js';
import {
  blockImagePaths,
  hideImagePeek,
  loadToolImage,
  renderImagePeek,
  renderToolImages,
  showImagePeek,
  toolImagePaths,
} from './tool-images.js';

const ROOT = '/work/repo';
const DATA_URI = 'data:image/jpeg;base64,AAAA';

const hosts = [];

function draw(template) {
  const host = document.createElement('div');
  document.body.appendChild(host);
  hosts.push(host);
  render(template, host);
  return host;
}

afterEach(() => {
  while (hosts.length) hosts.pop().remove();
  resetRepoRoot();
});

function stubPanel(props = {}) {
  return {
    _blockExpansion: new Map(),
    repoFiles: [],
    requestUpdate: vi.fn(),
    _stopSubagent: vi.fn(),
    rpcConnected: true,
    rpcExtract: vi.fn(async () => ({ data_uri: DATA_URI })),
    _pendingImages: [],
    _emitToast: vi.fn(),
    ...props,
  };
}

function imageCard(files) {
  return {
    kind: 'tool',
    block_id: 'agy-image-1',
    tool: { name: 'generate_image', input: { ImageName: 'red_circle' } },
    result: { status: 'ok', preview: 'Image collected', files_modified: files },
  };
}

/** Let the read's promise chain settle. */
const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

describe('toolImagePaths', () => {
  it('keeps raster images and nothing else, in order', () => {
    expect(toolImagePaths([
      'a.png', 'b.JPG', 'src/c.js', 'd.jpeg', 'e.svg', 'f.gif', 'g.webp', 7, null,
    ])).toEqual(['a.png', 'b.JPG', 'd.jpeg', 'f.gif', 'g.webp']);
  });

  it('is empty for anything that is not a list', () => {
    expect(toolImagePaths(undefined)).toEqual([]);
    expect(toolImagePaths('a.png')).toEqual([]);
  });
});

describe('a tool card that wrote an image', () => {
  it('draws it, read once by its repository-relative name', async () => {
    setRepoRoot(ROOT);
    const panel = stubPanel();
    const block = imageCard([`${ROOT}/image-test/red-circle.jpg`]);

    const host = draw(renderToolCard(panel, block));
    expect(host.querySelector('.tool-images .message-image-pending')).not.toBeNull();
    // A repaint while the read is in flight must not start a second one.
    render(renderToolCard(panel, block), host);

    await settle();
    expect(panel.rpcExtract).toHaveBeenCalledTimes(1);
    expect(panel.rpcExtract).toHaveBeenCalledWith(
      'Repo.get_file_base64', 'image-test/red-circle.jpg',
    );
    expect(panel.requestUpdate).toHaveBeenCalled();

    render(renderToolCard(panel, block), host);
    const img = host.querySelector('.tool-images img.message-image');
    expect(img.getAttribute('src')).toBe(DATA_URI);
    expect(img.getAttribute('alt')).toBe('image-test/red-circle.jpg');
    // The file chip stays: the thumbnail is beside the name, not instead of it.
    expect(host.querySelector('.tool-footer .tool-file-chip')).not.toBeNull();
  });

  it('opens the lightbox on a click, and attaches on the clip', async () => {
    const panel = stubPanel();
    const block = imageCard(['out/pic.png']);
    const host = draw(renderToolCard(panel, block));
    await settle();
    render(renderToolCard(panel, block), host);

    host.querySelector('.tool-images img').click();
    expect(panel._lightboxImage).toBe(DATA_URI);

    host.querySelector('.tool-images .message-image-reattach').click();
    expect(panel._pendingImages).toContain(DATA_URI);
  });

  it('draws nothing extra when it wrote no image', () => {
    const panel = stubPanel();
    const host = draw(renderToolCard(panel, imageCard(['src/a.js', 'docs/b.svg'])));
    expect(host.querySelector('.tool-images')).toBeNull();
    expect(panel.rpcExtract).not.toHaveBeenCalled();
  });
});

describe('a picture that cannot be shown', () => {
  it('shows the reason, and does not ask again', async () => {
    const panel = stubPanel({
      rpcExtract: vi.fn(async () => ({ error: 'File not found: out/pic.png' })),
    });
    const block = imageCard(['out/pic.png']);
    const host = draw(renderToolCard(panel, block));
    await settle();
    render(renderToolCard(panel, block), host);
    render(renderToolCard(panel, block), host);

    const tile = host.querySelector('.tool-images .message-image-missing');
    expect(tile.getAttribute('title')).toContain('File not found');
    expect(panel.rpcExtract).toHaveBeenCalledTimes(1);
  });

  it('shows a rejected read as missing, not pending', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    const panel = stubPanel({ rpcExtract: vi.fn(async () => { throw new Error('boom'); }) });
    await loadToolImage(panel, 'out/pic.png');
    expect(panel._toolImageData.get('out/pic.png')).toEqual({ error: 'boom' });
  });

  it('marks a path outside the repository without reading it', () => {
    setRepoRoot(ROOT);
    const panel = stubPanel();
    const host = draw(renderToolImages(panel, ['/elsewhere/pic.png']));
    render(renderToolImages(panel, ['/elsewhere/pic.png']), host);
    expect(panel.rpcExtract).not.toHaveBeenCalled();
    expect(host.querySelector('.message-image-missing').getAttribute('title'))
      .toContain('Outside the repository');
  });

  it('waits for the repository root before judging an absolute path', async () => {
    const panel = stubPanel();
    const path = `${ROOT}/out/pic.png`;
    draw(renderToolImages(panel, [path]));
    expect(panel.rpcExtract).not.toHaveBeenCalled();
    expect(panel._toolImageData.has(path)).toBe(false);

    setRepoRoot(ROOT);
    draw(renderToolImages(panel, [path]));
    await settle();
    expect(panel.rpcExtract).toHaveBeenCalledWith('Repo.get_file_base64', 'out/pic.png');
  });

  it('waits for a connection instead of caching a failure', async () => {
    const panel = stubPanel({ rpcConnected: false });
    draw(renderToolImages(panel, ['out/pic.png']));
    expect(panel._toolImageData.has('out/pic.png')).toBe(false);

    panel.rpcConnected = true;
    draw(renderToolImages(panel, ['out/pic.png']));
    await settle();
    expect(panel._toolImageData.get('out/pic.png')).toEqual({ dataUri: DATA_URI });
  });
});

describe('blockImagePaths', () => {
  it('collects each written image once, from live tool cards only', () => {
    const blocks = [
      { kind: 'text', text: 'made a picture' },
      imageCard(['a.png', 'src/b.js']),
      { ...imageCard(['old.png']), superseded: true },
      imageCard(['a.png', 'c.jpg']),
      null,
    ];
    expect(blockImagePaths(blocks)).toEqual(['a.png', 'c.jpg']);
    expect(blockImagePaths(undefined)).toEqual([]);
  });
});

describe('a subagent row that wrote an image', () => {
  const PICTURE = `${ROOT}/image-test/green-triangle.jpg`;
  const subagent = {
    key: 'agy-subagent-toolu_1-2-0',
    task_id: 'agy-subagent-toolu_1-2-0',
    agent_id: 'child-conversation',
    description: 'Image Generator',
    subagent_type: 'image-generator',
    status: 'completed',
    terminal: true,
  };

  /** Rectangles as the live page measured them, settable per test. */
  function rect({ top, bottom, left = 0, right = 600 }) {
    return { top, bottom, left, right, width: right - left, height: bottom - top };
  }

  function drawRow(panel, blocks, { frame, row }) {
    const host = draw(html`
      <div class="messages-wrapper">
        ${renderSubagentRow(panel, subagent, blocks, [], true)}
      </div>
    `);
    host.querySelector('.messages-wrapper').getBoundingClientRect = () => rect(frame);
    host.querySelector('.subagent-row').getBoundingClientRect = () => rect(row);
    return host;
  }

  const hover = (host, type) =>
    host.querySelector('.subagent-row').dispatchEvent(new MouseEvent(type));

  it('shows the picture while hovered, read once, and drops it on leaving', async () => {
    setRepoRoot(ROOT);
    const panel = stubPanel({ _activeTabId: 'main' });
    const host = drawRow(panel, [imageCard([PICTURE])], {
      frame: { top: 0, bottom: 800 },
      row: { top: 600, bottom: 700, left: 20 },
    });
    // Nothing is read for a row nobody has pointed at.
    expect(panel.rpcExtract).not.toHaveBeenCalled();

    hover(host, 'mouseenter');
    await settle();
    expect(panel.rpcExtract).toHaveBeenCalledTimes(1);
    expect(panel.rpcExtract).toHaveBeenCalledWith(
      'Repo.get_file_base64', 'image-test/green-triangle.jpg',
    );

    const peek = draw(renderImagePeek(panel)).querySelector('.image-peek');
    expect(peek.querySelector('img').getAttribute('src')).toBe(DATA_URI);
    expect(peek.querySelector('figcaption').textContent).toBe('image-test/green-triangle.jpg');
    // More room above the row than below it, so it opens upwards from the
    // row's top edge, inset from the wrapper's left by the row's own inset.
    expect(peek.classList.contains('above')).toBe(true);
    expect(peek.getAttribute('style')).toContain('bottom:206px');
    expect(peek.getAttribute('style')).toContain('left:20px');
    expect(peek.getAttribute('style')).toContain('--peek-size:256px');

    hover(host, 'mouseleave');
    expect(panel._imagePeek).toBeNull();
    expect(draw(renderImagePeek(panel)).querySelector('.image-peek')).toBeNull();

    // A second hover draws from the cache.
    hover(host, 'mouseenter');
    await settle();
    expect(panel.rpcExtract).toHaveBeenCalledTimes(1);
  });

  it('opens downwards, and smaller, when the room is below the row', () => {
    const panel = stubPanel();
    const host = drawRow(panel, [imageCard(['out/pic.png'])], {
      frame: { top: 100, bottom: 500 },
      row: { top: 120, bottom: 300 },
    });
    hover(host, 'mouseenter');
    const style = draw(renderImagePeek(panel))
      .querySelector('.image-peek').getAttribute('style');
    // 300 - 100 + 6 from the wrapper's top; 200px of room less the chrome.
    expect(style).toContain('top:206px');
    expect(style).toContain('--peek-size:152px');
  });

  it('says why a picture cannot be shown, in words a preview can carry', async () => {
    const panel = stubPanel({
      rpcExtract: vi.fn(async () => ({ error: 'File not found: out/pic.png' })),
    });
    const host = drawRow(panel, [imageCard(['out/pic.png'])], {
      frame: { top: 0, bottom: 800 }, row: { top: 600, bottom: 700 },
    });
    hover(host, 'mouseenter');
    await settle();
    const peek = draw(renderImagePeek(panel)).querySelector('.image-peek');
    expect(peek.querySelector('img')).toBeNull();
    expect(peek.querySelector('figcaption').textContent)
      .toBe('out/pic.png: File not found: out/pic.png');
  });

  it('previews nothing for a row that wrote no image', () => {
    const panel = stubPanel();
    const host = drawRow(panel, [imageCard(['src/a.js'])], {
      frame: { top: 0, bottom: 800 }, row: { top: 600, bottom: 700 },
    });
    hover(host, 'mouseenter');
    expect(panel._imagePeek).toBeUndefined();
    expect(panel.rpcExtract).not.toHaveBeenCalled();
  });

  it('previews nothing while its cards are open, which draw the picture already', () => {
    const panel = stubPanel();
    panel._blockExpansion.set(`subagent-blocks:${subagent.key}`, true);
    const host = drawRow(panel, [imageCard(['out/pic.png'])], {
      frame: { top: 0, bottom: 800 }, row: { top: 600, bottom: 700 },
    });
    expect(host.querySelector('.subagent-blocks .tool-images')).not.toBeNull();
    hover(host, 'mouseenter');
    expect(panel._imagePeek).toBeUndefined();
  });

  it('is taken down by a press, which may open a tab and remove the row', () => {
    const panel = stubPanel();
    const host = drawRow(panel, [imageCard(['out/pic.png'])], {
      frame: { top: 0, bottom: 800 }, row: { top: 600, bottom: 700 },
    });
    hover(host, 'mouseenter');
    expect(panel._imagePeek).toBeTruthy();
    hover(host, 'mousedown');
    expect(panel._imagePeek).toBeNull();
  });

  it('is drawn only on the tab it was opened on', () => {
    const panel = stubPanel({ _activeTabId: 'main' });
    const host = drawRow(panel, [imageCard(['out/pic.png'])], {
      frame: { top: 0, bottom: 800 }, row: { top: 600, bottom: 700 },
    });
    hover(host, 'mouseenter');
    panel._activeTabId = subagent.key;
    expect(draw(renderImagePeek(panel)).querySelector('.image-peek')).toBeNull();
  });

  it('needs the message area to place itself in', () => {
    const panel = stubPanel();
    const loose = document.createElement('div');
    showImagePeek(panel, ['out/pic.png'], loose);
    expect(panel._imagePeek).toBeUndefined();
    hideImagePeek(panel);
    expect(panel.requestUpdate).not.toHaveBeenCalled();
  });
});
