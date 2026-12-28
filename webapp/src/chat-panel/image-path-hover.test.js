// An absolute image path written in the chat previews its picture on hover,
// and opens it on click.
//
// image-paths.test.js covers which text is marked; this covers the panel:
// that the marked path is drawn in the messages the user reads, and that
// hovering it shows the picture through the same preview, read and cache a
// subagent row uses (tool-images.js).
//
// The properties worth failing over:
//
//   1. **Both sides of the conversation are marked**: a path the user typed
//      and a path the agent wrote in a finished text block.
//   2. **Hovering shows the picture, read once**, by its repository name.
//   3. **The preview goes when the hover does**: leaving the path, pressing,
//      or scrolling. Moving within the path does not take it down.
//   4. **A picture outside the repository shows too**, by its absolute path.
//   5. **A path that cannot be shown says why** instead of doing nothing.
//   6. **Clicking the path opens the picture**, in the repository or out of
//      it, but not when the click ends a drag that selected the path.

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { resetRepoRoot, setRepoRoot } from '../repo-path.js';
import { mountPanel, publishFakeRpc, settle } from './test-helpers.js';

const ROOT = '/home/me/repo';
const PIC = `${ROOT}/image-test/red-circle.jpg`;
const DATA_URI = 'data:image/jpeg;base64,AAAA';

let read;
let readOutside;

beforeEach(() => {
  setRepoRoot(ROOT);
  read = vi.fn(async () => ({ data_uri: DATA_URI }));
  readOutside = vi.fn(async () => ({ data_uri: DATA_URI }));
  publishFakeRpc({
    'Repo.get_file_base64': read,
    'Repo.get_outside_image': readOutside,
  });
});

afterEach(() => resetRepoRoot());

async function panelWith(messages) {
  const panel = mountPanel();
  panel.messages = messages;
  await settle(panel);
  return panel;
}

const root = (panel) => panel.shadowRoot;
const paths = (panel) => [...root(panel).querySelectorAll('.image-path')];
const peek = (panel) => root(panel).querySelector('.image-peek');

function pointer(target, type, init = {}) {
  target.dispatchEvent(new MouseEvent(type, { bubbles: true, composed: true, ...init }));
}

describe('an image path in the chat', () => {
  it('is marked in a prompt and in a finished reply, and nowhere else', async () => {
    const panel = await panelWith([
      { role: 'user', content: `What is in ${PIC}?` },
      {
        role: 'assistant',
        blocks: [
          { block_id: 'b0', kind: 'text', content: `A red circle: \`${PIC}\`.`, done: true },
        ],
      },
    ]);
    const marked = paths(panel);
    expect(marked).toHaveLength(2);
    for (const el of marked) {
      expect(el.getAttribute('data-image-path')).toBe(PIC);
      expect(el.textContent).toBe(PIC);
    }
    // Drawing the path reads nothing: the picture is fetched on hover.
    expect(read).not.toHaveBeenCalled();
  });

  it('shows the picture while hovered, read once, and drops it on leaving', async () => {
    const panel = await panelWith([{ role: 'user', content: `Look at ${PIC}` }]);
    const [path] = paths(panel);

    pointer(path, 'mouseover');
    await settle(panel);
    expect(read).toHaveBeenCalledTimes(1);
    expect(read).toHaveBeenCalledWith('image-test/red-circle.jpg');
    expect(peek(panel).querySelector('img').getAttribute('src')).toBe(DATA_URI);
    expect(peek(panel).querySelector('figcaption').textContent).toBe('image-test/red-circle.jpg');

    // Crossing into something inside the path is not leaving it.
    const inner = document.createElement('b');
    path.appendChild(inner);
    pointer(path, 'mouseout', { relatedTarget: inner });
    expect(panel._imagePeek).toBeTruthy();

    pointer(path, 'mouseout', { relatedTarget: null });
    await settle(panel);
    expect(peek(panel)).toBeNull();

    // A second hover draws from the cache.
    pointer(path, 'mouseover');
    await settle(panel);
    expect(peek(panel)).not.toBeNull();
    expect(read).toHaveBeenCalledTimes(1);
  });

  it('is taken down by a press or a scroll', async () => {
    const panel = await panelWith([{ role: 'user', content: `Look at ${PIC}` }]);
    const [path] = paths(panel);
    pointer(path, 'mouseover');
    expect(panel._imagePeek).toBeTruthy();
    pointer(path, 'mousedown');
    expect(panel._imagePeek).toBeNull();

    pointer(path, 'mouseover');
    expect(panel._imagePeek).toBeTruthy();
    pointer(path, 'wheel');
    expect(panel._imagePeek).toBeNull();
  });

  it('shows a picture outside the repository', async () => {
    const outside = '/tmp/elsewhere/blue-square.png';
    const panel = await panelWith([{ role: 'user', content: `And ${outside}?` }]);
    pointer(paths(panel)[0], 'mouseover');
    await settle(panel);
    expect(readOutside).toHaveBeenCalledWith(outside);
    expect(read).not.toHaveBeenCalled();
    expect(peek(panel).querySelector('img').getAttribute('src')).toBe(DATA_URI);
    expect(peek(panel).querySelector('figcaption').textContent).toBe(outside);
  });

  it('says why a picture cannot be shown', async () => {
    const outside = '/tmp/elsewhere/blue-square.png';
    const reason = 'Outside the repository, so only the host can view it';
    readOutside.mockResolvedValue({ error: 'restricted', reason });
    const panel = await panelWith([{ role: 'user', content: `And ${outside}?` }]);
    pointer(paths(panel)[0], 'mouseover');
    await settle(panel);
    expect(peek(panel).querySelector('img')).toBeNull();
    expect(peek(panel).querySelector('figcaption').textContent)
      .toBe(`${outside}: ${reason}`);
  });

  describe('clicked', () => {
    let navigate;

    beforeEach(() => {
      navigate = vi.fn();
      window.addEventListener('navigate-file', navigate);
    });

    afterEach(() => window.removeEventListener('navigate-file', navigate));

    it.each([
      ['outside the repository', '/var/tmp/deckh/pictures/front.png'],
      ['inside it', PIC],
    ])('opens a picture %s', async (_where, path) => {
      const panel = await panelWith([
        {
          role: 'assistant',
          blocks: [
            { block_id: 'b0', kind: 'text', content: `The print is \`${path}\`.`, done: true },
          ],
        },
      ]);
      paths(panel)[0].click();
      expect(navigate).toHaveBeenCalledOnce();
      expect(navigate.mock.calls[0][0].detail).toEqual({ path });
    });

    it('opens nothing when the click ends a selection of the path', async () => {
      const panel = await panelWith([{ role: 'user', content: `Look at ${PIC}` }]);
      const [path] = paths(panel);
      root(panel).getSelection = () => ({
        toString: () => PIC,
        anchorNode: path.firstChild,
        focusNode: path.firstChild,
      });
      path.click();
      expect(navigate).not.toHaveBeenCalled();
    });
  });

  it('leaves other hovers alone', async () => {
    const panel = await panelWith([{ role: 'user', content: 'No pictures here' }]);
    const body = root(panel).querySelector('.md-content');
    pointer(body, 'mouseover');
    pointer(body, 'mouseout');
    expect(panel._imagePeek).toBeFalsy();
  });
});
