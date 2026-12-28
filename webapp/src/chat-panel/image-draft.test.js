// The unsent images survive a refresh, as the unsent text does.
//
// jsdom has no IndexedDB, so the store is replaced here and what
// is under test is the panel: when it writes, and what it does
// with what it reads back. The last block runs the real module to
// pin the one thing jsdom can show — that a browser without
// IndexedDB is not an error.

import { beforeEach, describe, expect, it, vi } from 'vitest';

const store = vi.hoisted(() => ({ images: [], gate: null }));

vi.mock('./image-draft.js', () => ({
  loadDraftImages: vi.fn(async () => {
    const { images } = store;
    if (store.gate) await store.gate;
    return images;
  }),
  saveDraftImages: vi.fn(async (images) => { store.images = images; }),
}));

import { mountPanel, publishFakeRpc, settle } from './test-helpers.js';
import {
  addPendingImage,
  onHistorySelect,
  removePendingImage,
} from './input.js';

const A = 'data:image/png;base64,AAAA';
const B = 'data:image/png;base64,BBBB';

/** Hold the next read open until the returned function is called. */
function holdRead() {
  let release;
  store.gate = new Promise((r) => { release = r; });
  return release;
}

beforeEach(() => {
  store.images = [];
  store.gate = null;
});

describe('unsent images across a refresh', () => {
  it('come back in the strip of a fresh panel', async () => {
    publishFakeRpc({});
    const before = mountPanel();
    await settle(before);
    addPendingImage(before, A);
    addPendingImage(before, B);
    before.remove();

    const after = mountPanel();
    await settle(after);
    expect(after._pendingImages).toEqual([A, B]);
    expect(after.shadowRoot.querySelectorAll('.pending-image')).toHaveLength(2);
  });

  it('a removed image stays removed', async () => {
    publishFakeRpc({});
    const p = mountPanel();
    await settle(p);
    addPendingImage(p, A);
    addPendingImage(p, B);
    removePendingImage(p, 0);
    expect(store.images).toEqual([B]);
  });

  it('sent images are forgotten', async () => {
    publishFakeRpc({
      'ClaudeCodeService.chat_streaming': async () => ({ status: 'started' }),
    });
    const p = mountPanel();
    await settle(p);
    addPendingImage(p, A);
    await p._send();
    expect(store.images).toEqual([]);
  });

  it('a recalled message is remembered with its own text', async () => {
    publishFakeRpc({});
    store.images = [A];
    const before = mountPanel();
    await settle(before);
    onHistorySelect(before, { detail: { text: 'recalled', images: [B] } });
    before.remove();

    const after = mountPanel();
    await settle(after);
    expect(after._input).toBe('recalled');
    expect(after._pendingImages).toEqual([B]);
  });
});

describe('a slow read', () => {
  it('does not overwrite an image pasted meanwhile', async () => {
    publishFakeRpc({});
    store.images = [A];
    const release = holdRead();
    const p = mountPanel();
    addPendingImage(p, B);
    release();
    await settle(p);
    expect(p._pendingImages).toEqual([B]);
  });

  it('does not bring back an image already sent', async () => {
    publishFakeRpc({
      'ClaudeCodeService.chat_streaming': async () => ({ status: 'started' }),
    });
    store.images = [A];
    const release = holdRead();
    const p = mountPanel();
    await p.updateComplete;
    p._input = 'hi';
    await p._send();
    release();
    await settle(p);
    expect(p._pendingImages).toEqual([]);
  });
});

describe('a browser with no IndexedDB', () => {
  it('remembers nothing and raises nothing', async () => {
    const real = await vi.importActual('./image-draft.js');
    expect(typeof indexedDB).toBe('undefined');
    await expect(real.saveDraftImages([A])).resolves.toBeUndefined();
    await expect(real.loadDraftImages()).resolves.toEqual([]);
  });
});
