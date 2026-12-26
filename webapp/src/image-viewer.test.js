// Tests for image-viewer.js: one raster image, read-only.
//
// The properties worth failing over:
//
//   1. **It shows the file it was asked for, and says so.** The read is the
//      repo-relative path; `active-file-changed` carries it, which is what
//      foregrounds the viewer and moves the picker's highlight.
//   2. **A failed open changes nothing on screen.** A toast says why and the
//      previous picture stays, as the diff viewer does. A slow read never
//      lands over a later one.
//   3. **The picture follows the file on disk.** `files-modified` naming it
//      re-reads it; naming something else does not.

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import './image-viewer.js';
import { resetRepoRoot, setRepoRoot } from './repo-path.js';

const RED = 'data:image/png;base64,UkVE';
const BLUE = 'data:image/png;base64,QkxVRQ==';

let mounted = [];
let toasts = [];
const onToast = (event) => toasts.push(event.detail);

function mount() {
  const el = document.createElement('aic-image-viewer');
  document.body.appendChild(el);
  mounted.push(el);
  return el;
}

function fakeRead(impl) {
  const read = vi.fn(impl);
  globalThis.__sharedRpcOverride = { 'Repo.get_file_base64': read };
  return read;
}

async function settle(el) {
  for (let i = 0; i < 3; i += 1) {
    await new Promise((r) => setTimeout(r, 0));
    await el.updateComplete;
  }
}

const img = (el) => el.shadowRoot.querySelector('img');
const problem = (el) => el.shadowRoot.querySelector('.problem')?.textContent.trim();

function activeFileEvents(el) {
  const seen = [];
  el.addEventListener('active-file-changed', (e) => seen.push(e.detail.path));
  return seen;
}

beforeEach(() => {
  toasts = [];
  window.addEventListener('aic-toast', onToast);
  setRepoRoot('/home/me/repo');
});

afterEach(() => {
  window.removeEventListener('aic-toast', onToast);
  for (const el of mounted) el.remove();
  mounted = [];
  delete globalThis.__sharedRpcOverride;
  resetRepoRoot();
});

describe('opening an image', () => {
  it('starts empty', async () => {
    const el = mount();
    await settle(el);
    expect(el.hasOpenFiles).toBe(false);
    expect(el.shadowRoot.querySelector('.empty-state')).toBeTruthy();
  });

  it('reads the file, draws it and reports it open', async () => {
    const read = fakeRead(async () => ({ data_uri: RED }));
    const el = mount();
    const seen = activeFileEvents(el);
    await el.openFile({ path: 'image-test/red-circle.jpg' });
    await settle(el);
    expect(read).toHaveBeenCalledWith('image-test/red-circle.jpg');
    expect(img(el).getAttribute('src')).toBe(RED);
    expect(el.shadowRoot.querySelector('.label').textContent)
      .toContain('image-test/red-circle.jpg');
    expect(seen).toEqual(['image-test/red-circle.jpg']);
    expect(el.hasOpenFiles).toBe(true);
  });

  it('reads a file outside the repository by its absolute path', async () => {
    const inside = fakeRead(async () => ({ data_uri: RED }));
    const outside = vi.fn(async () => ({ data_uri: BLUE }));
    globalThis.__sharedRpcOverride['Repo.get_outside_image'] = outside;
    const el = mount();
    await el.openFile({ path: '/tmp/fe2/w/top.png' });
    await settle(el);
    expect(outside).toHaveBeenCalledWith('/tmp/fe2/w/top.png');
    expect(inside).not.toHaveBeenCalled();
    expect(img(el).getAttribute('src')).toBe(BLUE);
    expect(el.shadowRoot.querySelector('.label').textContent).toContain('/tmp/fe2/w/top.png');
  });

  it('unwraps the envelope the live RPC returns', async () => {
    fakeRead(async () => ({ 'some-uuid': { data_uri: RED } }));
    const el = mount();
    await el.openFile({ path: 'a.png' });
    await settle(el);
    expect(img(el).getAttribute('src')).toBe(RED);
  });

  it('ignores the scroll hints the shell sends every viewer', async () => {
    fakeRead(async () => ({ data_uri: RED }));
    const el = mount();
    await el.openFile({ path: 'a.png', line: 12, searchText: 'x' });
    await settle(el);
    expect(img(el).getAttribute('src')).toBe(RED);
  });

  it('shows the size once the browser has decoded the picture', async () => {
    fakeRead(async () => ({ data_uri: RED }));
    const el = mount();
    await el.openFile({ path: 'a.png' });
    await settle(el);
    const picture = img(el);
    Object.defineProperty(picture, 'naturalWidth', { value: 1024 });
    Object.defineProperty(picture, 'naturalHeight', { value: 768 });
    picture.dispatchEvent(new Event('load'));
    await settle(el);
    expect(el.shadowRoot.querySelector('.label .size').textContent).toBe('1024 × 768');
  });

  it('says so in place of a picture the browser cannot draw', async () => {
    fakeRead(async () => ({ data_uri: RED }));
    const el = mount();
    await el.openFile({ path: 'broken.png' });
    await settle(el);
    img(el).dispatchEvent(new Event('error'));
    await settle(el);
    expect(img(el)).toBeNull();
    expect(problem(el)).toBe('broken.png could not be drawn as an image.');
  });

  it('opens without a picture while no RPC is published', async () => {
    const el = mount();
    const seen = activeFileEvents(el);
    await el.openFile({ path: 'a.png' });
    await settle(el);
    expect(problem(el)).toMatch(/Not connected/);
    expect(seen).toEqual(['a.png']);
  });

  it('ignores a call with no path', async () => {
    const read = fakeRead(async () => ({ data_uri: RED }));
    const el = mount();
    await el.openFile({});
    await el.openFile(null);
    expect(read).not.toHaveBeenCalled();
    expect(el.hasOpenFiles).toBe(false);
  });
});

describe('a failed open', () => {
  it('toasts the reason and keeps the previous picture', async () => {
    const read = fakeRead(async () => ({ data_uri: RED }));
    const el = mount();
    await el.openFile({ path: 'red.png' });
    await settle(el);
    const seen = activeFileEvents(el);
    read.mockRejectedValueOnce(new Error('File not found: gone.png'));
    await el.openFile({ path: 'gone.png' });
    await settle(el);
    expect(toasts).toEqual([
      { message: 'Could not open gone.png: File not found: gone.png', type: 'error' },
    ]);
    expect(img(el).getAttribute('src')).toBe(RED);
    expect(el.shadowRoot.querySelector('.label').textContent).toContain('red.png');
    expect(seen).toEqual([]);
  });

  it('toasts the sentence of a refusal, enveloped as the live RPC sends it', async () => {
    fakeRead(async () => ({ 'some-uuid': { error: 'restricted', reason: 'Only the host' } }));
    const el = mount();
    await el.openFile({ path: 'a.png' });
    expect(toasts[0].message).toBe('Could not open a.png: Only the host');
    expect(el.hasOpenFiles).toBe(false);
  });

  it('treats an empty read as a failure', async () => {
    fakeRead(async () => ({}));
    const el = mount();
    await el.openFile({ path: 'a.png' });
    await settle(el);
    expect(toasts[0].message).toBe('Could not open a.png: the read returned no data');
    expect(el.hasOpenFiles).toBe(false);
  });

  it('names an absolute path by its repo-relative name', async () => {
    fakeRead(async () => {
      throw new Error('nope');
    });
    const el = mount();
    await el.openFile({ path: '/home/me/repo/image-test/a.png' });
    expect(toasts[0].message).toBe('Could not open image-test/a.png: nope');
  });

  it('never lets a slow read land over a later one', async () => {
    let releaseSlow;
    const read = fakeRead((path) => (path === 'slow.png'
      ? new Promise((r) => { releaseSlow = () => r({ data_uri: RED }); })
      : Promise.resolve({ data_uri: BLUE })));
    const el = mount();
    const slow = el.openFile({ path: 'slow.png' });
    await el.openFile({ path: 'fast.png' });
    releaseSlow();
    await slow;
    await settle(el);
    expect(read).toHaveBeenCalledTimes(2);
    expect(img(el).getAttribute('src')).toBe(BLUE);
    expect(el.shadowRoot.querySelector('.label').textContent).toContain('fast.png');
  });
});

describe('following the file on disk', () => {
  it('re-reads when files-modified names the open image', async () => {
    const read = fakeRead(async () => ({ data_uri: RED }));
    const el = mount();
    await el.openFile({ path: 'image-test/a.png' });
    await settle(el);
    read.mockResolvedValueOnce({ data_uri: BLUE });
    // The backend reports absolute paths as often as relative ones.
    window.dispatchEvent(new CustomEvent('files-modified', {
      detail: { paths: ['/home/me/repo/image-test/a.png'] },
    }));
    await settle(el);
    expect(read).toHaveBeenCalledTimes(2);
    expect(img(el).getAttribute('src')).toBe(BLUE);
  });

  it('re-reads on an unspecified change, and not for another file', async () => {
    const read = fakeRead(async () => ({ data_uri: RED }));
    const el = mount();
    await el.openFile({ path: 'a.png' });
    window.dispatchEvent(new CustomEvent('files-modified', {
      detail: { paths: ['b.png'] },
    }));
    await settle(el);
    expect(read).toHaveBeenCalledTimes(1);
    window.dispatchEvent(new CustomEvent('files-modified', { detail: { paths: [] } }));
    await settle(el);
    expect(read).toHaveBeenCalledTimes(2);
  });

  it('says in place when the open file can no longer be read', async () => {
    const read = fakeRead(async () => ({ data_uri: RED }));
    const el = mount();
    await el.openFile({ path: 'a.png' });
    read.mockRejectedValueOnce(new Error('File not found: a.png'));
    await el.refreshOpenFiles();
    await settle(el);
    expect(img(el)).toBeNull();
    expect(problem(el)).toBe('Could not read a.png: File not found: a.png');
    expect(toasts).toEqual([]);
  });

  it('stops listening once removed', async () => {
    const read = fakeRead(async () => ({ data_uri: RED }));
    const el = mount();
    await el.openFile({ path: 'a.png' });
    el.remove();
    window.dispatchEvent(new CustomEvent('files-modified', { detail: { paths: [] } }));
    await settle(el);
    expect(read).toHaveBeenCalledTimes(1);
  });
});

describe('fit and actual size', () => {
  it('opens fitted; a click or the button switches, and back', async () => {
    fakeRead(async () => ({ data_uri: RED }));
    const el = mount();
    await el.openFile({ path: 'a.png' });
    await settle(el);
    const frame = () => el.shadowRoot.querySelector('.frame');
    const button = () => el.shadowRoot.querySelector('.float-btn');
    expect(frame().classList.contains('fit')).toBe(true);
    expect(button().textContent).toBe('1:1');
    img(el).click();
    await settle(el);
    expect(frame().classList.contains('actual')).toBe(true);
    expect(button().textContent).toBe('Fit');
    button().click();
    await settle(el);
    expect(frame().classList.contains('fit')).toBe(true);
  });

  it('opens a different image fitted again, and keeps the choice on a reload', async () => {
    const read = fakeRead(async () => ({ data_uri: RED }));
    const el = mount();
    await el.openFile({ path: 'a.png' });
    await settle(el);
    img(el).click();
    await el.openFile({ path: 'a.png' });
    await settle(el);
    expect(el.shadowRoot.querySelector('.frame.actual')).toBeTruthy();
    read.mockResolvedValueOnce({ data_uri: BLUE });
    await el.openFile({ path: 'b.png' });
    await settle(el);
    expect(el.shadowRoot.querySelector('.frame.fit')).toBeTruthy();
  });
});

describe('closing', () => {
  it('returns to empty and reports nothing open', async () => {
    fakeRead(async () => ({ data_uri: RED }));
    const el = mount();
    await el.openFile({ path: 'a.png' });
    const seen = activeFileEvents(el);
    el.closeFile('other.png');
    expect(el.hasOpenFiles).toBe(true);
    el.closeFile('a.png');
    await settle(el);
    expect(el.hasOpenFiles).toBe(false);
    expect(el.shadowRoot.querySelector('.empty-state')).toBeTruthy();
    expect(seen).toEqual([null]);
  });
});
