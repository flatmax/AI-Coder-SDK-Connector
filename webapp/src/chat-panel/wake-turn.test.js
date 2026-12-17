// Main answering a wake-up with nobody's turn waiting on it.
//
// A `Monitor` event, or a backgrounded command finishing, wakes main after the
// turn that armed it has settled. The server gives that reply a request id of
// its own and announces it with `wakeTurnStarted` (`session.py` §
// `_open_wake_turn`); before, every event of the reply went to a request this
// panel had already torn down, and only a reload showed it
// (specs5/known-issues.md).

import { describe, expect, it } from 'vitest';

import {
  mountPanel,
  publishFakeRpc,
  pushEvent,
  settle,
} from './test-helpers.js';

const WAKE = 'wake-0123456789ab';
const BASH = 'Background command "sleep 8" completed (exit code 0)';

async function idlePanel() {
  publishFakeRpc({});
  const panel = mountPanel({ rpcConnected: true });
  await settle(panel);
  return panel;
}

function wake(summary = null, requestId = WAKE) {
  pushEvent('wake-turn-started', { requestId, data: { summary, task_id: null } });
}

function chunk(requestId, content, blockId = 'b1') {
  pushEvent('stream-chunk', {
    requestId,
    chunk: { block_id: blockId, seq: 1, content, done: true },
  });
}

describe('a wake-up after every turn has settled', () => {
  it('streams main’s reply and settles it', async () => {
    const panel = await idlePanel();
    wake();
    chunk(WAKE, 'got it');
    await settle(panel);
    expect(panel._streaming).toBe(true);
    expect(panel._currentRequestId).toBe(WAKE);
    expect(panel.shadowRoot.querySelector('.message-card.streaming')).not.toBeNull();

    pushEvent('stream-complete', {
      requestId: WAKE,
      result: { response: 'got it', wake: true },
    });
    await settle(panel);
    expect(panel.messages.map((m) => m.role)).toEqual(['user', 'assistant']);
    expect(panel.messages[1].content).toBe('got it');
    expect(panel._streaming).toBe(false);
  });

  it('notes what woke main, the way a reload shows it', async () => {
    const panel = await idlePanel();
    wake(BASH);
    await settle(panel);
    expect(panel.messages).toEqual([
      expect.objectContaining({
        role: 'user',
        content: `🤖 ${BASH}`,
        system_event: true,
      }),
    ]);
  });

  it('still says main was woken when the server cannot say by what', async () => {
    // A Monitor event: the stream carries nothing naming it.
    const panel = await idlePanel();
    wake(null);
    await settle(panel);
    expect(panel.messages).toHaveLength(1);
    expect(panel.messages[0].system_event).toBe(true);
    expect(panel.messages[0].content).toMatch(/^🤖 \S/);
  });

  it('is announced once however often the announcement arrives', async () => {
    const panel = await idlePanel();
    wake();
    chunk(WAKE, 'half');
    wake();
    await settle(panel);
    expect(panel.messages).toHaveLength(1);
    expect(panel._currentRequestId).toBe(WAKE);
  });
});

describe('a wake-up while something else holds the panel', () => {
  it('does not take over a turn this panel is running', async () => {
    const panel = await idlePanel();
    panel._currentRequestId = 'mine';
    panel._streaming = true;
    wake(BASH);
    chunk(WAKE, 'not here');
    await settle(panel);
    expect(panel._currentRequestId).toBe('mine');
    expect(panel._streaming).toBe(true);
  });

  it('keeps what it drew when a peer’s turn takes main from it', async () => {
    // The CLI folds the peer's prompt into the reply main was writing, so the
    // server closes the wake turn just after broadcasting the prompt.
    const panel = await idlePanel();
    wake();
    chunk(WAKE, 'partial');
    await settle(panel);

    pushEvent('user-message', {
      content: '[aic-dc peer message from repo1 (/home/u/repo1)]\n\nHi?',
      request_id: 'peer-1',
    });
    pushEvent('stream-complete', {
      requestId: WAKE,
      result: { response: 'partial', wake: true, folded_into: 'peer-1' },
    });
    await settle(panel);

    const replies = panel.messages.filter((m) => m.role === 'assistant');
    expect(replies.map((m) => m.content)).toEqual(['partial']);
    expect(panel._currentRequestId).toBe('peer-1');
    expect(panel._streaming).toBe(true);

    chunk('peer-1', 'the rest', 'b2');
    pushEvent('stream-complete', { requestId: 'peer-1', result: { response: 'the rest' } });
    await settle(panel);
    expect(panel.messages.filter((m) => m.role === 'assistant').map((m) => m.content))
      .toEqual(['partial', 'the rest']);
  });
});
