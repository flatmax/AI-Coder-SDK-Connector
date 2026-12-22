// Tests for image-refs.js: the key a pointer is cached under, and the fetch.
//
// The property worth failing over is that a tool result's pointer and a
// prompt's pointer never share a key or an RPC shape by accident. A tool
// result's carries `item`, its image's place in the result's own content
// list. Dropping it from the key would draw one screenshot for every image
// in a result; sending it for a prompt's would address the wrong bytes.

import { describe, expect, it, vi } from 'vitest';

import { fetchImageRef, imageRefKey } from './image-refs.js';

describe('imageRefKey', () => {
  it("keys a prompt's pointer on its three fields", () => {
    expect(imageRefKey({ session_id: 's', entry_uuid: 'u', block: 2 })).toBe('s|u|2');
  });

  it("adds a tool result's item, zero included", () => {
    expect(imageRefKey({ session_id: 's', entry_uuid: 'u', block: 0, item: 0 })).toBe('s|u|0|0');
    expect(imageRefKey({ session_id: 's', entry_uuid: 'u', block: 0, item: 3 })).toBe('s|u|0|3');
  });

  it('ignores an item that is not an index', () => {
    expect(imageRefKey({ session_id: 's', entry_uuid: 'u', block: 1, item: null })).toBe('s|u|1');
    expect(imageRefKey({ session_id: 's', entry_uuid: 'u', block: 1, item: '2' })).toBe('s|u|1');
  });

  it('is empty for a pointer that names nothing fetchable', () => {
    expect(imageRefKey(null)).toBe('');
    expect(imageRefKey({ entry_uuid: 'u', block: 0 })).toBe('');
    expect(imageRefKey({ session_id: 's', block: 0 })).toBe('');
  });
});

describe('fetchImageRef', () => {
  const host = (impl) => ({ rpcExtract: vi.fn(impl) });

  it("sends a prompt's pointer as three arguments", async () => {
    const h = host(async () => ({ data_uri: 'data:image/png;base64,AA' }));
    const entry = await fetchImageRef(h, { session_id: 's', entry_uuid: 'u', block: 1 }, 't');
    expect(h.rpcExtract).toHaveBeenCalledWith('ClaudeCodeService.history_image', 's', 'u', 1);
    expect(entry).toEqual({ dataUri: 'data:image/png;base64,AA' });
  });

  it("sends a tool result's item as the fourth", async () => {
    const h = host(async () => ({ data_uri: 'data:image/png;base64,AA' }));
    await fetchImageRef(h, { session_id: 's', entry_uuid: 'u', block: 0, item: 2 }, 't');
    expect(h.rpcExtract).toHaveBeenCalledWith('ClaudeCodeService.history_image', 's', 'u', 0, 2);
  });

  it("passes the server's reason on", async () => {
    const h = host(async () => ({ error: 'That block is not an image' }));
    expect(await fetchImageRef(h, { session_id: 's', entry_uuid: 'u', block: 0 }, 't'))
      .toEqual({ error: 'That block is not an image' });
  });

  it('answers a rejected call instead of throwing', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    const h = host(async () => { throw new Error('socket closed'); });
    expect(await fetchImageRef(h, { session_id: 's', entry_uuid: 'u', block: 0 }, 't'))
      .toEqual({ error: 'socket closed' });
  });
});
