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
//      not sent to the outside-the-repository read.
//   5. **A collapsed subagent row previews its pictures on hover**, read
//      only when hovered, placed where the message area has room, and gone
//      when the pointer leaves or the tab changes.
//   6. **A card whose tool answered with a picture shows it** — a `Read` of
//      an image, a screenshot — on hovering its summary and in its open
//      body. Read by transcript pointer through `history_image`, so a
//      picture outside the repository (`/tmp/…`) shows too, and only once
//      somebody looks.

import { html, render } from 'lit';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { resetRepoRoot, setRepoRoot } from '../repo-path.js';
import { renderSubagentRow, renderToolCard } from './block-render.js';
import { applyReplayBlocks, makeTurnBlocks } from './blocks.js';
import {
  blockImagePaths,
  hideImagePeek,
  loadToolImage,
  loadToolRefImage,
  noteToolResultImages,
  refImageItems,
  renderImagePeek,
  renderToolImages,
  showImagePeek,
  toolImagePaths,
  toolResultImageRefs,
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

  it('gives the sentence of a refusal, not its code', async () => {
    setRepoRoot(ROOT);
    const panel = stubPanel({
      rpcExtract: vi.fn(async () => ({ error: 'restricted', reason: 'Only the host' })),
    });
    await loadToolImage(panel, '/elsewhere/pic.png');
    expect(panel._toolImageData.get('/elsewhere/pic.png')).toEqual({ error: 'Only the host' });
  });

  it('reads a path outside the repository by its absolute path, once', async () => {
    setRepoRoot(ROOT);
    const panel = stubPanel();
    const host = draw(renderToolImages(panel, ['/elsewhere/pic.png']));
    await settle();
    render(renderToolImages(panel, ['/elsewhere/pic.png']), host);
    expect(panel.rpcExtract).toHaveBeenCalledTimes(1);
    expect(panel.rpcExtract)
      .toHaveBeenCalledWith('Repo.get_outside_image', '/elsewhere/pic.png');
    expect(host.querySelector('img.message-image').getAttribute('src')).toBe(DATA_URI);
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

describe('a card whose tool answered with a picture', () => {
  const REF = {
    session_id: 'sess-1',
    entry_uuid: 'u-reply',
    block: 0,
    item: 0,
    media_type: 'image/png',
    tool_use_id: 'toolu_read',
  };

  function readCard({ refs = [REF], path = '/tmp/silk/top_small.png' } = {}) {
    return {
      kind: 'tool',
      block_id: 'toolu_read',
      tool: { name: 'Read', input: { file_path: path } },
      result: {
        tool_use_id: 'toolu_read',
        status: 'ok',
        preview: '[image]',
        files_modified: [],
        ...(refs ? { image_refs: refs } : {}),
      },
    };
  }

  function rect({ top, bottom, left = 0, right = 600 }) {
    return { top, bottom, left, right, width: right - left, height: bottom - top };
  }

  function drawCard(panel, block) {
    const host = draw(html`
      <div class="messages-wrapper">${renderToolCard(panel, block)}</div>
    `);
    host.querySelector('.messages-wrapper').getBoundingClientRect = () =>
      rect({ top: 0, bottom: 800 });
    host.querySelector('.tool-summary').getBoundingClientRect = () =>
      rect({ top: 600, bottom: 620, left: 120 });
    return host;
  }

  const hover = (host, type) =>
    host.querySelector('.tool-summary').dispatchEvent(new MouseEvent(type));

  it('still shows it on a card replayed after a mid-turn reload', () => {
    // A reloaded page starts with an empty pointer map: `toolResultImages`
    // went to the page before it. The replayed card carries the pointer.
    const { tool, result } = readCard();
    const turn = makeTurnBlocks();
    applyReplayBlocks(turn, [
      { block_id: 'toolu_read', kind: 'tool', seq: 0, tool: { ...tool, status: 'ok', result } },
    ]);
    const panel = stubPanel({ _activeTabId: 'main', _imageRefData: new Map() });
    expect(toolResultImageRefs(panel, turn.blocks[0])).toEqual([REF]);
    const summary = drawCard(panel, turn.blocks[0]).querySelector('.tool-summary');
    expect(summary.classList.contains('has-image-peek')).toBe(true);
  });

  it('previews it on hovering the summary, read by pointer once', async () => {
    const panel = stubPanel({ _activeTabId: 'main', _imageRefData: new Map() });
    const host = drawCard(panel, readCard());
    const summary = host.querySelector('.tool-summary');
    expect(summary.classList.contains('has-image-peek')).toBe(true);
    // Nothing is read for a card nobody has pointed at.
    expect(panel.rpcExtract).not.toHaveBeenCalled();

    hover(host, 'mouseenter');
    await settle();
    // Through the transcript, with the fourth index, not through the repo:
    // `/tmp/silk/…` is outside it and `Repo.get_file_base64` would refuse.
    expect(panel.rpcExtract).toHaveBeenCalledTimes(1);
    expect(panel.rpcExtract).toHaveBeenCalledWith(
      'ClaudeCodeService.history_image', 'sess-1', 'u-reply', 0, 0,
    );
    const peek = draw(renderImagePeek(panel)).querySelector('.image-peek');
    expect(peek.querySelector('img').getAttribute('src')).toBe(DATA_URI);
    expect(peek.querySelector('figcaption').textContent).toBe('/tmp/silk/top_small.png');

    hover(host, 'mouseleave');
    expect(panel._imagePeek).toBeNull();
    hover(host, 'mouseenter');
    await settle();
    expect(panel.rpcExtract).toHaveBeenCalledTimes(1);
  });

  it('names a picture inside the repository by its relative path', () => {
    setRepoRoot(ROOT);
    const panel = stubPanel({ _imageRefData: new Map() });
    const host = drawCard(panel, readCard({ path: `${ROOT}/image-test/red.png` }));
    hover(host, 'mouseenter');
    expect(panel._imagePeek.items[0].label).toBe('image-test/red.png');
  });

  it('says why a picture cannot be shown', async () => {
    const panel = stubPanel({
      _imageRefData: new Map(),
      rpcExtract: vi.fn(async () => ({ error: 'That message is no longer in the transcript' })),
    });
    const host = drawCard(panel, readCard());
    hover(host, 'mouseenter');
    await settle();
    const peek = draw(renderImagePeek(panel)).querySelector('.image-peek');
    expect(peek.querySelector('img')).toBeNull();
    expect(peek.querySelector('figcaption').textContent)
      .toBe('/tmp/silk/top_small.png: That message is no longer in the transcript');
  });

  it('draws thumbnails in the open body, with the lightbox', async () => {
    const panel = stubPanel({ _imageRefData: new Map() });
    const block = readCard();
    panel._blockExpansion.set(block.block_id, true);
    let host = drawCard(panel, block);
    expect(host.querySelector('.tool-result-images .message-image-pending')).not.toBeNull();
    await settle();
    host = drawCard(panel, block);
    const img = host.querySelector('.tool-result-images img.message-image');
    expect(img.getAttribute('src')).toBe(DATA_URI);
    expect(img.getAttribute('alt')).toBe('/tmp/silk/top_small.png');
  });

  it('draws no thumbnail on a closed card, and reads nothing', () => {
    const panel = stubPanel({ _imageRefData: new Map() });
    const host = drawCard(panel, readCard());
    expect(host.querySelector('.tool-result-images')).toBeNull();
    expect(panel.rpcExtract).not.toHaveBeenCalled();
  });

  it('is an ordinary summary when the tool answered in words', () => {
    const panel = stubPanel();
    const host = drawCard(panel, readCard({ refs: null }));
    expect(host.querySelector('.tool-summary').className).toBe('tool-summary');
    hover(host, 'mouseenter');
    expect(panel._imagePeek).toBeUndefined();
  });

  it("finds a live card's pointers by its id, whenever they arrived", () => {
    const panel = stubPanel({ _imageRefData: new Map() });
    // The pointers can beat the result: the card exists, its result does not.
    expect(noteToolResultImages(panel, [REF])).toBe(true);
    const pending = { kind: 'tool', block_id: 'toolu_read', tool: { name: 'Read', input: {} } };
    expect(toolResultImageRefs(panel, pending)).toEqual([REF]);
    const host = drawCard(panel, readCard({ refs: null }));
    expect(host.querySelector('.tool-summary').classList.contains('has-image-peek')).toBe(true);
  });

  it('labels a screenshot by its tool, numbered when there are several', () => {
    const panel = stubPanel({ _imageRefData: new Map() });
    const block = {
      kind: 'tool',
      block_id: 'toolu_shot',
      tool: { name: 'mcp__chrome-devtools__take_screenshot', input: {} },
      result: {
        tool_use_id: 'toolu_shot',
        status: 'ok',
        image_refs: [
          { ...REF, tool_use_id: 'toolu_shot', item: 1 },
          { ...REF, tool_use_id: 'toolu_shot', item: 3 },
        ],
      },
    };
    const host = drawCard(panel, block);
    hover(host, 'mouseenter');
    expect(panel._imagePeek.items.map((item) => item.label)).toEqual([
      'take_screenshot (1 of 2)',
      'take_screenshot (2 of 2)',
    ]);
  });
});

describe('noteToolResultImages', () => {
  const ref = (item, id = 't1') => ({
    session_id: 's', entry_uuid: 'u', block: 0, item, tool_use_id: id,
  });

  it('keeps pointers by card, each once', () => {
    const panel = stubPanel();
    expect(noteToolResultImages(panel, [ref(0), ref(1, 't2')])).toBe(true);
    // A retried mirror batch announces the same pointer again.
    expect(noteToolResultImages(panel, [ref(0)])).toBe(false);
    expect(panel._toolResultImageRefs.get('t1')).toEqual([ref(0)]);
    expect(panel._toolResultImageRefs.get('t2')).toEqual([ref(1, 't2')]);
  });

  it('ignores what names no card or no picture', () => {
    const panel = stubPanel();
    expect(noteToolResultImages(panel, [
      null,
      { session_id: 's', entry_uuid: 'u', block: 0 },
      { tool_use_id: 't1' },
    ])).toBe(false);
    expect(noteToolResultImages(panel, 'nope')).toBe(false);
  });
});

describe('loadToolRefImage', () => {
  const REF = { session_id: 's', entry_uuid: 'u', block: 2, item: 1 };

  it('reads once, into the pointer cache, under a key with the item', async () => {
    const panel = stubPanel({ _imageRefData: new Map() });
    const first = loadToolRefImage(panel, REF);
    // Pending before the await, so a repaint does not start a second read.
    expect(panel._imageRefData.get('s|u|2|1')).toEqual({ pending: true });
    loadToolRefImage(panel, REF);
    await first;
    expect(panel.rpcExtract).toHaveBeenCalledTimes(1);
    expect(panel._imageRefData.get('s|u|2|1')).toEqual({ dataUri: DATA_URI });
    expect(panel.requestUpdate).toHaveBeenCalled();
  });

  it('keeps a rejected read as a failure', async () => {
    const panel = stubPanel({
      _imageRefData: new Map(),
      rpcExtract: vi.fn(async () => { throw new Error('socket closed'); }),
    });
    vi.spyOn(console, 'error').mockImplementation(() => {});
    await loadToolRefImage(panel, REF);
    expect(panel._imageRefData.get('s|u|2|1')).toEqual({ error: 'socket closed' });
  });

  it('waits for a connection instead of caching a failure', async () => {
    const panel = stubPanel({ _imageRefData: new Map(), rpcConnected: false });
    await loadToolRefImage(panel, REF);
    expect(panel._imageRefData.size).toBe(0);
  });
});

describe('refImageItems', () => {
  it('drops what is not a pointer', () => {
    expect(refImageItems([null, { block: 0 }], 'x')).toEqual([]);
    expect(refImageItems(undefined, 'x')).toEqual([]);
  });
});
