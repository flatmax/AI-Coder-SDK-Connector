// The "running in the background" chip at the end of the LED row.
//
// A `Monitor`, a `run_in_background` command or a background subagent
// outlives the turn that started it, and wakes main when it fires. Until this
// chip nothing on screen said any of them was running: the turn that started
// one had settled, and the next thing the user saw was main replying to
// something they had not asked (specs5/known-issues.md § Nothing shows that
// background work is running).
//
// The server pushes the CLI's whole set every time it changes, as
// `backgroundTasks {tasks}` (session.md § the message table), and serves the
// last one in `get_current_state.background_tasks`. Whole sets, so there is
// no start to pair with a stop: the chip draws the latest and nothing else.
//
// Two things end the work without a set saying so, and both are handled by
// their own events rather than here: a lost engine (`onEngineHealth`) and a
// session swap (`onSessionChanged`). Each replaces the CLI process, and the
// background commands were its children.
//
// Clicking it answers "what is that doing": a command opens the card it was
// started from, whose header is the command, and an agent opens its own tab.
// Several running expand the chip into one button each, in the strip itself,
// rather than a popover that an ancestor's overflow could clip.

import { html, nothing } from 'lit';

import { centerInMessages } from './search.js';
import { findSubagentTab } from './subagent-tabs.js';

/**
 * The entries of a pushed or snapshotted set the chip can name.
 *
 * Anything that is not a list is read as nothing running — the caller decides
 * whether that is the truth (a snapshot) or an unreadable push to ignore.
 *
 * @param {unknown} value
 * @returns {Array<{task_id: string, task_type?: string|null,
 *   description?: string|null, subagent_type?: string|null}>}
 */
export function normalizeBackgroundTasks(value) {
  if (!Array.isArray(value)) return [];
  return value.filter(
    (task) => task && typeof task === 'object'
      && typeof task.task_id === 'string' && task.task_id,
  );
}

/**
 * Handle a `background-tasks` window event.
 *
 * A push with no list is ignored rather than read as `[]`: it is not evidence
 * that the work stopped, and taking the chip down for a monitor that is still
 * running is the failure the chip exists to end. The server draws the same
 * line (`messages.py` § `_background_tasks`).
 */
export function onBackgroundTasks(panel, event) {
  const tasks = event.detail?.tasks;
  if (!Array.isArray(tasks)) return;
  setBackgroundTasks(panel, tasks);
}

/**
 * Replace the set — every write goes through here.
 *
 * The expanded list is for choosing among several; with one or none left
 * there is nothing to choose, so it closes, rather than reopening by itself
 * the next time a second task starts.
 */
export function setBackgroundTasks(panel, value) {
  panel._backgroundTasks = normalizeBackgroundTasks(value);
  if (panel._backgroundTasks.length < 2) panel._backgroundTasksOpen = false;
}

/**
 * One line naming a task and what kind of work it is.
 *
 * A `Monitor` and a backgrounded command are both `local_bash` to the CLI and
 * nothing in the entry tells them apart, so both are a "command" — the one
 * word true of each. The description is the model's own, given when it
 * started the work.
 */
export function describeBackgroundTask(task) {
  const what = task.description || task.task_id;
  if (task.task_type === 'local_bash') return `${what} — command`;
  if (task.task_type === 'local_agent') {
    return task.subagent_type
      ? `${what} — ${task.subagent_type} agent`
      : `${what} — agent`;
  }
  return what;
}

/**
 * Where a task is written down, or null when there is nowhere to go.
 *
 * - An agent has a tab of its own.
 * - A command has the card of the call that started it (`tool_use_id`,
 *   which the server joins in from `task_started` and which can briefly be
 *   null). That card is in Main unless a subagent ran the command
 *   (`parent_task_id`), when it is in that subagent's tab.
 */
export function backgroundTaskTarget(panel, task) {
  if (task?.task_type === 'local_agent') {
    const found = findSubagentTab(panel, task.task_id);
    return found ? { tabId: found.tabId, blockId: null } : null;
  }
  if (typeof task?.tool_use_id !== 'string' || !task.tool_use_id) return null;
  const owner = task.parent_task_id
    ? findSubagentTab(panel, task.parent_task_id)
    : null;
  return { tabId: owner ? owner.tabId : 'main', blockId: task.tool_use_id };
}

/**
 * Take the user to where a background task is written down.
 *
 * Switches tab, waits for it to draw, then centres and briefly rings the
 * card. Resolves true when it found something to show.
 */
export async function revealBackgroundTask(panel, task) {
  const target = backgroundTaskTarget(panel, task);
  if (!target) return false;
  panel._backgroundTasksOpen = false;
  panel._activeTabId = target.tabId;
  if (!target.blockId) return true;
  await panel.updateComplete;
  const card = [
    ...(panel.shadowRoot?.querySelectorAll('.tool-card[data-block-id]') || []),
  ].find((el) => el.dataset.blockId === target.blockId);
  if (!card) return false;
  centerInMessages(panel, card);
  // Web Animations rather than a class: the card's `class` attribute is the
  // template's, and a re-render mid-flash would strip an added one.
  if (typeof card.animate === 'function') {
    card.animate(
      [
        { boxShadow: '0 0 0 2px rgba(79, 195, 247, 0.9)' },
        { boxShadow: '0 0 0 2px rgba(79, 195, 247, 0)' },
      ],
      { duration: 1800, easing: 'ease-out' },
    );
  }
  return true;
}

function onChipClick(panel) {
  const tasks = panel._backgroundTasks || [];
  if (tasks.length === 1) {
    revealBackgroundTask(panel, tasks[0]);
    return;
  }
  panel._backgroundTasksOpen = !panel._backgroundTasksOpen;
}

/** The chip's hover text: every task, and why the user should care. */
export function backgroundTasksTooltip(tasks) {
  return [
    'Running in the background:',
    ...tasks.map((task) => `• ${describeBackgroundTask(task)}`),
    'Main wakes up and replies when one of these reports or finishes.',
  ].join('\n');
}

/**
 * The chip, or nothing while nothing runs.
 *
 * One task is named on the chip itself, because "what is running" is the
 * question the chip answers, and clicking opens it. Several are counted, the
 * tooltip names them all, and clicking lists them as buttons of their own.
 */
export function renderBackgroundTasks(panel) {
  const tasks = panel._backgroundTasks || [];
  if (tasks.length === 0) return '';
  const tooltip = backgroundTasksTooltip(tasks);
  const only = tasks.length === 1 ? tasks[0] : null;
  const open = !only && !!panel._backgroundTasksOpen;
  const reachable = only ? !!backgroundTaskTarget(panel, only) : true;
  return html`
    <button
      class="bg-tasks ${reachable ? '' : 'unreachable'}"
      title=${tooltip}
      aria-label=${tooltip}
      aria-expanded=${only ? nothing : String(open)}
      @click=${() => onChipClick(panel)}
    >
      <span class="bg-tasks-dot" aria-hidden="true"></span>
      <span class="bg-tasks-label">${tasks.length} running in background${
        only ? html`: ${only.description || only.task_id}` : ''
      }</span>
    </button>
    ${open ? renderBackgroundTaskList(panel, tasks) : nothing}
  `;
}

/** One button per task, on its own line of the strip. */
function renderBackgroundTaskList(panel, tasks) {
  return html`
    <div class="bg-tasks-list">
      ${tasks.map((task) => {
        const reachable = !!backgroundTaskTarget(panel, task);
        const line = describeBackgroundTask(task);
        return html`
          <button
            class="bg-tasks-item ${reachable ? '' : 'unreachable'}"
            data-task-id=${task.task_id}
            title=${reachable ? line : `${line}\nNot started from a card on screen.`}
            @click=${() => revealBackgroundTask(panel, task)}
          >${line}</button>
        `;
      })}
    </div>
  `;
}
