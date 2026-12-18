// The "running in the background" chip at the end of the LED row.
//
// A `Monitor`, a `run_in_background` command or a background subagent
// outlives the turn that started it and wakes main when it fires, and nothing
// on screen said any of them was running (specs5/known-issues.md). The server
// pushes the CLI's whole set on every change as `backgroundTasks`, and keeps
// the last one for `get_current_state` (session.py § `background_tasks`).

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  backgroundTaskTarget,
  backgroundTasksTooltip,
  describeBackgroundTask,
} from './background-tasks.js';
import { loadEngineState } from './events.js';
import {
  mountPanel,
  publishFakeRpc,
  pushEvent,
  seedTab,
  settle,
} from './test-helpers.js';

const COMMAND = {
  task_id: 'bhn05zopd',
  task_type: 'local_bash',
  description: 'Run delayed echo in background',
  subagent_type: null,
};
const AGENT = {
  task_id: 'a9f1085e1adebc349',
  task_type: 'local_agent',
  description: 'probe agent',
  subagent_type: 'general-purpose',
};

async function idlePanel(state = {}) {
  publishFakeRpc({
    'ClaudeCodeService.get_current_state': async () => ({
      permission_mode: 'default',
      ...state,
    }),
  });
  const panel = mountPanel({ rpcConnected: true });
  await settle(panel);
  await settle(panel);
  return panel;
}

function chip(panel) {
  return panel.shadowRoot.querySelector('.led-strip .bg-tasks');
}

function running(tasks) {
  pushEvent('background-tasks', { tasks });
}

describe('the background chip', () => {
  it('is absent while nothing runs', async () => {
    const panel = await idlePanel();
    expect(chip(panel)).toBeNull();
  });

  it('names the one thing running', async () => {
    const panel = await idlePanel();
    running([COMMAND]);
    await settle(panel);
    const el = chip(panel);
    expect(el).not.toBeNull();
    expect(el.textContent).toContain('1 running in background');
    expect(el.textContent).toContain(COMMAND.description);
    expect(el.getAttribute('title')).toContain(COMMAND.description);
  });

  it('counts several, and lists each in its tooltip', async () => {
    const panel = await idlePanel();
    running([COMMAND, AGENT]);
    await settle(panel);
    const el = chip(panel);
    expect(el.textContent).toContain('2 running in background');
    expect(el.textContent).not.toContain(COMMAND.description);
    const title = el.getAttribute('title');
    expect(title).toContain(COMMAND.description);
    expect(title).toContain('probe agent');
    expect(title).toContain('general-purpose agent');
  });

  it('goes when the set empties', async () => {
    const panel = await idlePanel();
    running([COMMAND]);
    await settle(panel);
    running([]);
    await settle(panel);
    expect(chip(panel)).toBeNull();
  });

  it('keeps what it has when a push carries no list', async () => {
    // Not evidence the work stopped — the server makes the same call.
    const panel = await idlePanel();
    running([COMMAND]);
    await settle(panel);
    pushEvent('background-tasks', {});
    await settle(panel);
    expect(chip(panel)).not.toBeNull();
  });

  it('is restored by the snapshot a reload asks for', async () => {
    // The set is pushed only when it changes, and a monitor on a quiet log
    // can go hours without changing it.
    const panel = await idlePanel({ background_tasks: [COMMAND] });
    expect(chip(panel)).not.toBeNull();
  });

  it('is cleared by a snapshot that says nothing runs', async () => {
    // A snapshot is the whole truth as of its moment, and one without the
    // key — Antigravity's and agy's report no such set — runs nothing.
    const panel = await idlePanel();
    running([COMMAND]);
    await settle(panel);
    publishFakeRpc({
      'ClaudeCodeService.get_current_state': async () => ({
        permission_mode: 'default',
      }),
    });
    await loadEngineState(panel);
    await settle(panel);
    expect(chip(panel)).toBeNull();
  });
});

describe('what ends the background work without saying so', () => {
  it('a lost engine runs nothing', async () => {
    // Its commands were the process's children, and the server sends no
    // set of its own: the health report is the news.
    const panel = await idlePanel();
    running([COMMAND]);
    await settle(panel);
    pushEvent('engine-health', { connected: false, last_error: 'broken pipe' });
    await settle(panel);
    expect(chip(panel)).toBeNull();
  });

  it('a healthy report leaves it alone', async () => {
    const panel = await idlePanel();
    running([COMMAND]);
    await settle(panel);
    pushEvent('engine-health', { connected: true });
    await settle(panel);
    expect(chip(panel)).not.toBeNull();
  });

  it('a session swap replaces the process', async () => {
    const panel = await idlePanel();
    running([COMMAND]);
    await settle(panel);
    pushEvent('session-changed', { session_id: null, messages: [], action: 'new' });
    await settle(panel);
    expect(chip(panel)).toBeNull();
  });
});

describe('describing a task', () => {
  it('says what kind of work an agent is', () => {
    expect(describeBackgroundTask(AGENT)).toBe('probe agent — general-purpose agent');
    expect(describeBackgroundTask({ ...AGENT, subagent_type: null }))
      .toBe('probe agent — agent');
  });

  it('calls a monitor and a backgrounded command the same thing', () => {
    // The CLI types both `local_bash` and nothing in the entry tells them
    // apart, so neither name would be honest for both.
    expect(describeBackgroundTask(COMMAND))
      .toBe('Run delayed echo in background — command');
  });

  it('falls back to the id when the CLI gives no description', () => {
    expect(describeBackgroundTask({ task_id: 'b1', task_type: 'local_bash' }))
      .toBe('b1 — command');
    expect(describeBackgroundTask({ task_id: 'x1', task_type: 'something_new' }))
      .toBe('x1');
  });

  it('says why it matters in the tooltip', () => {
    expect(backgroundTasksTooltip([COMMAND])).toMatch(/wake/i);
  });
});

describe('opening what a task is doing', () => {
  // The chip said something was running and nothing said what; the card a
  // command was started from has the command in its header, and an agent has
  // its own tab. The server joins the starting call's id into each entry
  // (session.py § `_with_launches`).
  const LAUNCHED = { ...COMMAND, tool_use_id: 'toolu_bg', parent_task_id: null };

  let scrolled;
  let original;
  beforeEach(() => {
    original = Element.prototype.scrollIntoView;
    scrolled = vi.fn();
    Element.prototype.scrollIntoView = scrolled;
  });
  afterEach(() => {
    Element.prototype.scrollIntoView = original;
  });

  /** A panel whose Main transcript holds the Bash card `toolu_bg`. */
  async function panelWithCard() {
    const started = vi.fn().mockResolvedValue({ status: 'started' });
    publishFakeRpc({
      'ClaudeCodeService.get_current_state': async () => ({ permission_mode: 'default' }),
      'ClaudeCodeService.chat_streaming': started,
    });
    const panel = mountPanel({ rpcConnected: true });
    await settle(panel);
    await settle(panel);
    panel._input = 'watch the log';
    await panel._send();
    pushEvent('tool-use', {
      requestId: started.mock.calls[0][0],
      data: {
        tool_use_id: 'toolu_bg',
        name: 'Bash',
        input: { command: 'tail -f build.log', run_in_background: true },
      },
    });
    await settle(panel);
    return panel;
  }

  function subagentTab(panel, tabId, sub) {
    seedTab(panel, tabId);
    panel._tabs.get(tabId).subagent = sub;
    panel.requestUpdate();
  }

  const card = (panel) => panel.shadowRoot.querySelector(
    '.tool-card[data-block-id="toolu_bg"]',
  );
  const list = (panel) => panel.shadowRoot.querySelector('.led-strip .bg-tasks-list');

  it('a command opens the card that started it', async () => {
    const panel = await panelWithCard();
    expect(card(panel)).not.toBeNull();
    running([LAUNCHED]);
    await settle(panel);
    chip(panel).click();
    await settle(panel);
    expect(panel._activeTabId).toBe('main');
    expect(scrolled.mock.contexts).toContain(card(panel));
  });

  it('goes back to Main from another tab to do it', async () => {
    const panel = await panelWithCard();
    subagentTab(panel, 'a1', { task_id: 'a1', description: 'elsewhere' });
    panel._activeTabId = 'a1';
    running([LAUNCHED]);
    await settle(panel);
    chip(panel).click();
    await settle(panel);
    expect(panel._activeTabId).toBe('main');
  });

  it('a command a subagent ran opens that subagent', async () => {
    const panel = await idlePanel();
    subagentTab(panel, AGENT.task_id, { task_id: AGENT.task_id, description: 'probe agent' });
    expect(backgroundTaskTarget(panel, { ...LAUNCHED, parent_task_id: AGENT.task_id }))
      .toEqual({ tabId: AGENT.task_id, blockId: 'toolu_bg' });
  });

  it('a command whose subagent has no tab opens Main', async () => {
    const panel = await idlePanel();
    expect(backgroundTaskTarget(panel, { ...LAUNCHED, parent_task_id: 'agone' }))
      .toEqual({ tabId: 'main', blockId: 'toolu_bg' });
  });

  it('an agent opens its own tab', async () => {
    const panel = await idlePanel();
    subagentTab(panel, AGENT.task_id, { task_id: AGENT.task_id, description: 'probe agent' });
    running([AGENT]);
    await settle(panel);
    chip(panel).click();
    await settle(panel);
    expect(panel._activeTabId).toBe(AGENT.task_id);
  });

  it('a command not yet joined to its call goes nowhere', async () => {
    // The set arrives before the start that names the call, so an entry can
    // briefly have no tool_use_id. Clicking it must not jump to Main.
    const panel = await idlePanel();
    subagentTab(panel, 'a1', { task_id: 'a1', description: 'elsewhere' });
    panel._activeTabId = 'a1';
    running([{ ...COMMAND, tool_use_id: null }]);
    await settle(panel);
    expect(chip(panel).classList.contains('unreachable')).toBe(true);
    chip(panel).click();
    await settle(panel);
    expect(panel._activeTabId).toBe('a1');
    expect(scrolled).not.toHaveBeenCalled();
  });

  it('an agent with no tab goes nowhere', async () => {
    const panel = await idlePanel();
    expect(backgroundTaskTarget(panel, AGENT)).toBeNull();
  });

  it('several open into one button each, and each opens its own', async () => {
    const panel = await panelWithCard();
    subagentTab(panel, AGENT.task_id, { task_id: AGENT.task_id, description: 'probe agent' });
    running([LAUNCHED, AGENT]);
    await settle(panel);
    expect(list(panel)).toBeNull();
    expect(chip(panel).getAttribute('aria-expanded')).toBe('false');

    chip(panel).click();
    await settle(panel);
    expect(chip(panel).getAttribute('aria-expanded')).toBe('true');
    const items = [...list(panel).querySelectorAll('.bg-tasks-item')];
    expect(items.map((el) => el.dataset.taskId)).toEqual([COMMAND.task_id, AGENT.task_id]);
    expect(items[0].textContent).toContain(COMMAND.description);

    items[1].click();
    await settle(panel);
    expect(panel._activeTabId).toBe(AGENT.task_id);
    expect(list(panel)).toBeNull();

    chip(panel).click();
    await settle(panel);
    list(panel).querySelector(`[data-task-id="${COMMAND.task_id}"]`).click();
    await settle(panel);
    expect(panel._activeTabId).toBe('main');
    expect(scrolled.mock.contexts).toContain(card(panel));
  });

  it('a second click closes the list', async () => {
    const panel = await idlePanel();
    running([COMMAND, AGENT]);
    await settle(panel);
    chip(panel).click();
    await settle(panel);
    chip(panel).click();
    await settle(panel);
    expect(list(panel)).toBeNull();
  });

  it('the list closes when one is left, and does not reopen by itself', async () => {
    const panel = await idlePanel();
    running([COMMAND, AGENT]);
    await settle(panel);
    chip(panel).click();
    await settle(panel);
    running([COMMAND]);
    await settle(panel);
    expect(list(panel)).toBeNull();
    running([COMMAND, AGENT]);
    await settle(panel);
    expect(list(panel)).toBeNull();
  });

  it('a lost engine closes it too', async () => {
    const panel = await idlePanel();
    running([COMMAND, AGENT]);
    await settle(panel);
    chip(panel).click();
    await settle(panel);
    pushEvent('engine-health', { connected: false, last_error: 'broken pipe' });
    await settle(panel);
    running([COMMAND, AGENT]);
    await settle(panel);
    expect(list(panel)).toBeNull();
  });
});
