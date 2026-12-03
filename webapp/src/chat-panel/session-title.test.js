// Tests for chat-panel/session-title.js — the session's title as the
// Main tab's label, and renaming it from there.
//
// Driven against a stand-in panel and the real tab strip, because the
// module's contract is the state it keeps on the panel and what the Main
// tab draws from that state; the full chat panel adds nothing to either.

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { render } from 'lit';

import {
  attachSessionTitle,
  detachSessionTitle,
  syncSessionLabel,
} from './session-title.js';
import { renderTabStrip } from './tabs.js';

function fakePanel(rpc = {}) {
  const host = document.createElement('div');
  document.body.appendChild(host);
  const panel = {
    rpcConnected: true,
    _sessionLabel: null,
    _sessionTitleEditing: false,
    _sessionTitlePending: false,
    _tabs: new Map([['main', {}], ['agent-1', {}]]),
    _tabLabels: new Map([['main', 'Main'], ['agent-1', '1 · lint']]),
    _activeTabId: 'main',
    _tabStripOverflowOpen: false,
    updateComplete: Promise.resolve(),
    shadowRoot: host,
    rpcExtract: vi.fn(async (method, ...args) => {
      const impl = rpc[method];
      if (!impl) throw new Error(`unexpected ${method}`);
      return impl(...args);
    }),
    draw() {
      render(renderTabStrip(panel), host);
      return host;
    },
    mainTab() {
      return panel.draw().querySelector('[data-tab-id="main"]');
    },
  };
  return panel;
}

const flush = () => new Promise((r) => setTimeout(r, 0));

function fire(name, detail) {
  window.dispatchEvent(new CustomEvent(name, { detail }));
}

function labelled(title, tag = '') {
  return {
    'ClaudeCodeService.history_label': async (sid) => ({
      session_id: sid, title, tag,
    }),
  };
}

let panel;

afterEach(() => {
  if (panel) {
    detachSessionTitle(panel);
    panel.shadowRoot.remove();
    panel = null;
  }
});

describe('the Main tab label', () => {
  it('says Main before the session has an ID, with nothing to rename', async () => {
    panel = fakePanel();
    const tab = panel.mainTab();
    expect(tab.querySelector('.tab-label').textContent).toBe('Main');
    expect(tab.title).toBe('Main');
    tab.dispatchEvent(new MouseEvent('dblclick', { bubbles: true }));
    await flush();
    expect(panel.draw().querySelector('.session-title-input')).toBeNull();
  });

  it('shows the title, with the whole of it and the tag in the tooltip', async () => {
    panel = fakePanel(labelled('Parser rewrite', 'wip'));
    await syncSessionLabel(panel, 's1');
    const tab = panel.mainTab();
    expect(tab.querySelector('.tab-label').textContent).toBe('Parser rewrite');
    expect(tab.classList.contains('main-tab')).toBe(true);
    expect(tab.title).toBe('Parser rewrite · wip — double-click or F2 to rename');
  });

  it('stays Main while untitled, and says so in the tooltip', async () => {
    panel = fakePanel(labelled(''));
    await syncSessionLabel(panel, 's1');
    const tab = panel.mainTab();
    expect(tab.querySelector('.tab-label').textContent).toBe('Main');
    expect(tab.title).toBe('Untitled session — double-click or F2 to rename');
  });

  it('agent tabs keep their own labels', async () => {
    panel = fakePanel(labelled('Parser rewrite'));
    await syncSessionLabel(panel, 's1');
    const agent = panel.draw().querySelector('[data-tab-id="agent-1"]');
    expect(agent.textContent).toContain('1 · lint');
    expect(agent.classList.contains('main-tab')).toBe(false);
  });

  it('a failed read leaves the tab saying Main', async () => {
    panel = fakePanel({
      'ClaudeCodeService.history_label': async () => {
        throw new Error('down');
      },
    });
    await syncSessionLabel(panel, 's1');
    expect(panel.mainTab().querySelector('.tab-label').textContent).toBe('Main');
  });

  it('a late answer for a session no longer on screen is dropped', async () => {
    let answer;
    panel = fakePanel({
      'ClaudeCodeService.history_label': (sid) =>
        sid === 's1'
          ? new Promise((r) => { answer = r; })
          : { session_id: sid, title: 'Two', tag: '' },
    });
    const first = syncSessionLabel(panel, 's1');
    await syncSessionLabel(panel, 's2');
    answer({ session_id: 's1', title: 'One', tag: '' });
    await first;
    expect(panel._sessionLabel).toEqual({ session_id: 's2', title: 'Two', tag: '' });
  });
});

describe('renaming from the Main tab', () => {
  beforeEach(async () => {
    panel = fakePanel({
      ...labelled('Old'),
      'ClaudeCodeService.history_rename': vi.fn(async (sid, title) => ({
        session_id: sid, title, tag: '',
      })),
    });
    await syncSessionLabel(panel, 's1');
  });

  function openEditor() {
    panel.mainTab().dispatchEvent(new MouseEvent('dblclick', { bubbles: true }));
  }

  async function edit(value, key = 'Enter') {
    openEditor();
    await flush();
    const input = panel.draw().querySelector('.session-title-input');
    input.value = value;
    input.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true }));
    await flush();
  }

  it('a double-click puts an input holding the title in the tab\'s place', async () => {
    openEditor();
    const root = panel.draw();
    expect(root.querySelector('.session-title-input').value).toBe('Old');
    expect(root.querySelector('[data-tab-id="main"]')).toBeNull();
  });

  it('F2 on the tab opens it too', async () => {
    panel.mainTab().dispatchEvent(
      new KeyboardEvent('keydown', { key: 'F2', bubbles: true }),
    );
    expect(panel.draw().querySelector('.session-title-input')).not.toBeNull();
  });

  it('a single click does not', async () => {
    panel.mainTab().querySelector('.tab-label').click();
    expect(panel._sessionTitleEditing).toBe(false);
  });

  it('Enter renames the session on screen', async () => {
    await edit('  New name ');
    expect(panel.rpcExtract).toHaveBeenCalledWith(
      'ClaudeCodeService.history_rename', 's1', 'New name',
    );
    expect(panel._sessionTitleEditing).toBe(false);
  });

  it('Escape, an empty title and an unchanged one do not call', async () => {
    await edit('x', 'Escape');
    await edit('   ');
    await edit('Old');
    expect(panel.rpcExtract).not.toHaveBeenCalledWith(
      'ClaudeCodeService.history_rename', expect.anything(), expect.anything(),
    );
  });

  it('a refusal toasts and keeps the input', async () => {
    panel.rpcExtract.mockImplementationOnce(async () => ({ error: 'no' }));
    const toasts = [];
    const onToast = (e) => toasts.push(e.detail.message);
    window.addEventListener('aic-toast', onToast);
    await edit('Mine');
    window.removeEventListener('aic-toast', onToast);
    expect(toasts).toEqual(['no']);
    expect(panel._sessionTitleEditing).toBe(true);
  });

  it('offline, there is no rename to start', async () => {
    panel.rpcConnected = false;
    openEditor();
    expect(panel._sessionTitleEditing).toBe(false);
  });
});

describe('following the session on screen', () => {
  beforeEach(() => {
    panel = fakePanel({
      'ClaudeCodeService.history_label': vi.fn(async (sid) => ({
        session_id: sid, title: sid === 'untitled' ? '' : `T-${sid}`, tag: '',
      })),
    });
    attachSessionTitle(panel);
  });

  it('picks up the session from the connect snapshot', async () => {
    fire('state-loaded', { session_id: 'a' });
    await flush();
    expect(panel._sessionLabel.title).toBe('T-a');
  });

  it('follows the engine init and a resume', async () => {
    fire('session-started', { requestId: 'r', data: { session_id: 'a' } });
    await flush();
    fire('session-changed', { session_id: 'b', action: 'resumed' });
    await flush();
    expect(panel._sessionLabel.title).toBe('T-b');
  });

  it('a new session has no label until it has an ID', async () => {
    fire('state-loaded', { session_id: 'a' });
    await flush();
    fire('session-changed', { session_id: null, action: 'new' });
    await flush();
    expect(panel._sessionLabel).toBeNull();
  });

  it('a broadcast label for this session replaces the title', async () => {
    fire('state-loaded', { session_id: 'a' });
    await flush();
    fire('session-labelled', { session_id: 'a', title: 'Renamed', tag: 't' });
    fire('session-labelled', { session_id: 'other', title: 'No', tag: '' });
    expect(panel._sessionLabel).toEqual({ session_id: 'a', title: 'Renamed', tag: 't' });
  });

  it('re-reads after a turn only while untitled', async () => {
    const read = panel.rpcExtract;
    fire('state-loaded', { session_id: 'untitled' });
    await flush();
    fire('stream-complete', {});
    await flush();
    expect(read).toHaveBeenCalledTimes(2);
    fire('state-loaded', { session_id: 'a' });
    await flush();
    fire('stream-complete', {});
    await flush();
    expect(read).toHaveBeenCalledTimes(3);
  });

  it('detaching stops following', async () => {
    detachSessionTitle(panel);
    fire('state-loaded', { session_id: 'a' });
    await flush();
    expect(panel._sessionLabel).toBeNull();
  });
});
