// Tests for webapp/src/speech-to-text.js — SpeechToText
// component.
//
// jsdom has no built-in SpeechRecognition. We install a
// fake constructor on `window` before each test so the
// component's connectedCallback sees it. The fake
// records all method calls and exposes event-trigger
// hooks so tests can drive the recognition lifecycle
// deterministically.

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import './speech-to-text.js';
import { _RESTART_DELAY_MS } from './speech-to-text.js';

// ---------------------------------------------------------------------------
// Fake SpeechRecognition
// ---------------------------------------------------------------------------

/**
 * Fake SpeechRecognition. Records construction, start,
 * and stop calls; exposes event-trigger methods so tests
 * can drive the lifecycle (onaudiostart, onresult,
 * onerror, onend, etc.).
 *
 * Instances are accumulated in `instances` (cleared by
 * installFakeRecognition) so tests can assert on the
 * newest instance without guessing which one is current.
 */
class FakeRecognition {
  constructor() {
    FakeRecognition.instances.push(this);
    this.continuous = null;
    this.interimResults = null;
    this.lang = null;
    this.onaudiostart = null;
    this.onspeechstart = null;
    this.onspeechend = null;
    this.onresult = null;
    this.onerror = null;
    this.onend = null;
    this.started = false;
    this.stopped = false;
    this.throwOnStart = false;
  }
  start() {
    if (this.throwOnStart) {
      throw new Error('permission denied');
    }
    this.started = true;
  }
  stop() {
    this.stopped = true;
  }
}
FakeRecognition.instances = [];

function installFakeRecognition() {
  FakeRecognition.instances = [];
  window.SpeechRecognition = FakeRecognition;
  // Clear webkit variant so we test the unprefixed
  // path; specific tests override for the webkit case.
  delete window.webkitSpeechRecognition;
}

function uninstallFakeRecognition() {
  delete window.SpeechRecognition;
  delete window.webkitSpeechRecognition;
}

function latestInstance() {
  if (FakeRecognition.instances.length === 0) return null;
  return FakeRecognition.instances[FakeRecognition.instances.length - 1];
}

// ---------------------------------------------------------------------------
// Mount helper
// ---------------------------------------------------------------------------

const _mounted = [];

// Whether the window has focus. jsdom's own hasFocus()
// is false until an element is focused, and dictation
// only listens with focus, so every test starts focused.
let focused = true;
// The document's visibilityState, for the same reason.
let visibility = 'visible';

beforeEach(() => {
  focused = true;
  visibility = 'visible';
  vi.spyOn(document, 'hasFocus').mockImplementation(() => focused);
  vi.spyOn(document, 'visibilityState', 'get').mockImplementation(
    () => visibility,
  );
});

function mountSpeech() {
  const el = document.createElement('aic-speech-to-text');
  document.body.appendChild(el);
  _mounted.push(el);
  return el;
}

async function settle(el) {
  await el.updateComplete;
  await new Promise((r) => setTimeout(r, 0));
  await el.updateComplete;
}

afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
  while (_mounted.length) {
    const el = _mounted.pop();
    if (el.isConnected) el.remove();
  }
  uninstallFakeRecognition();
});

// ---------------------------------------------------------------------------
// Browser support detection
// ---------------------------------------------------------------------------

describe('SpeechToText browser support', () => {
  it('hides when no SpeechRecognition is available', async () => {
    uninstallFakeRecognition();
    const el = mountSpeech();
    await settle(el);
    expect(el.hidden).toBe(true);
  });

  it('visible when SpeechRecognition is available', async () => {
    installFakeRecognition();
    const el = mountSpeech();
    await settle(el);
    expect(el.hidden).toBe(false);
  });

  it('visible when only webkitSpeechRecognition is available', async () => {
    // Safari path.
    window.webkitSpeechRecognition = FakeRecognition;
    delete window.SpeechRecognition;
    const el = mountSpeech();
    await settle(el);
    expect(el.hidden).toBe(false);
  });

  it('SpeechToText.isSupported reflects availability', async () => {
    uninstallFakeRecognition();
    const { SpeechToText } = await import('./speech-to-text.js');
    expect(SpeechToText.isSupported).toBe(false);
    installFakeRecognition();
    expect(SpeechToText.isSupported).toBe(true);
  });
});

// ---------------------------------------------------------------------------
// Toggle and recognition lifecycle
// ---------------------------------------------------------------------------

describe('SpeechToText toggle', () => {
  beforeEach(() => {
    installFakeRecognition();
  });

  it('starts inactive', async () => {
    const el = mountSpeech();
    await settle(el);
    expect(el.active).toBe(false);
    expect(el._state).toBe('inactive');
    expect(FakeRecognition.instances).toHaveLength(0);
  });

  it('clicking the button starts a recognition session', async () => {
    const el = mountSpeech();
    await settle(el);
    el.shadowRoot.querySelector('.toggle').click();
    await settle(el);
    expect(el.active).toBe(true);
    expect(FakeRecognition.instances).toHaveLength(1);
    const rec = latestInstance();
    expect(rec.started).toBe(true);
  });

  it('sets continuous=false and interimResults=false', async () => {
    const el = mountSpeech();
    await settle(el);
    el.toggle();
    await settle(el);
    const rec = latestInstance();
    expect(rec.continuous).toBe(false);
    expect(rec.interimResults).toBe(false);
  });

  it('sets lang from navigator.language', async () => {
    const el = mountSpeech();
    await settle(el);
    el.toggle();
    await settle(el);
    const rec = latestInstance();
    // jsdom's navigator.language is usually 'en-US'; we
    // just verify it's set to the same value.
    expect(rec.lang).toBe(navigator.language);
  });

  it('uses the Settings speech language over the browser', async () => {
    localStorage.setItem('aic-dc-speech-language', 'en-AU');
    try {
      const el = mountSpeech();
      await settle(el);
      el.toggle();
      await settle(el);
      expect(latestInstance().lang).toBe('en-AU');
    } finally {
      localStorage.removeItem('aic-dc-speech-language');
    }
  });

  it('picks up a language change on the next cycle of a running dictation', async () => {
    vi.useFakeTimers();
    try {
      const el = mountSpeech();
      await el.updateComplete;
      el.toggle();
      const first = latestInstance();
      expect(first.lang).toBe(navigator.language);
      localStorage.setItem('aic-dc-speech-language', 'en-AU');
      first.onend();
      vi.advanceTimersByTime(_RESTART_DELAY_MS + 1);
      const second = latestInstance();
      expect(second).not.toBe(first);
      expect(second.lang).toBe('en-AU');
    } finally {
      localStorage.removeItem('aic-dc-speech-language');
      vi.useRealTimers();
    }
  });

  it('second click stops the session', async () => {
    const el = mountSpeech();
    await settle(el);
    const btn = el.shadowRoot.querySelector('.toggle');
    btn.click();
    await settle(el);
    expect(el.active).toBe(true);
    const rec = latestInstance();
    btn.click();
    await settle(el);
    expect(el.active).toBe(false);
    expect(rec.stopped).toBe(true);
  });

  it('programmatic toggle() works the same as click', async () => {
    const el = mountSpeech();
    await settle(el);
    el.toggle();
    await settle(el);
    expect(el.active).toBe(true);
    el.toggle();
    await settle(el);
    expect(el.active).toBe(false);
  });

  it('button shows active class while dictating', async () => {
    const el = mountSpeech();
    await settle(el);
    const btn = el.shadowRoot.querySelector('.toggle');
    expect(btn.classList.contains('active')).toBe(false);
    btn.click();
    await settle(el);
    const btnAfter = el.shadowRoot.querySelector('.toggle');
    expect(btnAfter.classList.contains('active')).toBe(true);
  });

  it('aria-pressed reflects active state', async () => {
    const el = mountSpeech();
    await settle(el);
    const btn = el.shadowRoot.querySelector('.toggle');
    expect(btn.getAttribute('aria-pressed')).toBe('false');
    btn.click();
    await settle(el);
    expect(
      el.shadowRoot.querySelector('.toggle').getAttribute('aria-pressed'),
    ).toBe('true');
  });
});

// ---------------------------------------------------------------------------
// LED state transitions
// ---------------------------------------------------------------------------

describe('SpeechToText LED state', () => {
  beforeEach(() => {
    installFakeRecognition();
  });

  it('LED inactive before starting', async () => {
    const el = mountSpeech();
    await settle(el);
    const led = el.shadowRoot.querySelector('.led');
    expect(led.classList.contains('listening')).toBe(false);
    expect(led.classList.contains('speaking')).toBe(false);
  });

  it('LED transitions to listening on audio start', async () => {
    const el = mountSpeech();
    await settle(el);
    el.toggle();
    await settle(el);
    const rec = latestInstance();
    rec.onaudiostart();
    await settle(el);
    const led = el.shadowRoot.querySelector('.led');
    expect(led.classList.contains('listening')).toBe(true);
  });

  it('LED transitions to speaking on speech start', async () => {
    const el = mountSpeech();
    await settle(el);
    el.toggle();
    await settle(el);
    const rec = latestInstance();
    rec.onaudiostart();
    rec.onspeechstart();
    await settle(el);
    const led = el.shadowRoot.querySelector('.led');
    expect(led.classList.contains('speaking')).toBe(true);
    expect(led.classList.contains('listening')).toBe(false);
  });

  it('LED returns to listening when speech ends', async () => {
    const el = mountSpeech();
    await settle(el);
    el.toggle();
    await settle(el);
    const rec = latestInstance();
    rec.onspeechstart();
    await settle(el);
    rec.onspeechend();
    await settle(el);
    const led = el.shadowRoot.querySelector('.led');
    expect(led.classList.contains('listening')).toBe(true);
    expect(led.classList.contains('speaking')).toBe(false);
  });

  it('LED returns to inactive after stop', async () => {
    const el = mountSpeech();
    await settle(el);
    el.toggle();
    await settle(el);
    const rec = latestInstance();
    rec.onaudiostart();
    await settle(el);
    el.toggle(); // stop
    await settle(el);
    const led = el.shadowRoot.querySelector('.led');
    expect(led.classList.contains('listening')).toBe(false);
    expect(led.classList.contains('speaking')).toBe(false);
  });
});

// ---------------------------------------------------------------------------
// Transcript event dispatch
// ---------------------------------------------------------------------------

describe('SpeechToText transcript events', () => {
  beforeEach(() => {
    installFakeRecognition();
  });

  function fireResult(rec, transcript, isFinal = true) {
    rec.onresult({
      results: [
        {
          isFinal,
          0: { transcript },
        },
      ],
    });
  }

  it('fires transcript event on final result', async () => {
    const el = mountSpeech();
    await settle(el);
    const listener = vi.fn();
    el.addEventListener('transcript', listener);
    el.toggle();
    await settle(el);
    fireResult(latestInstance(), 'hello world');
    expect(listener).toHaveBeenCalledOnce();
    expect(listener.mock.calls[0][0].detail).toEqual({
      text: 'hello world',
    });
  });

  it('transcript event bubbles and crosses shadow DOM', async () => {
    const el = mountSpeech();
    await settle(el);
    const docListener = vi.fn();
    document.body.addEventListener('transcript', docListener);
    try {
      el.toggle();
      await settle(el);
      fireResult(latestInstance(), 'ping');
      expect(docListener).toHaveBeenCalledOnce();
    } finally {
      document.body.removeEventListener('transcript', docListener);
    }
  });

  it('does not fire on non-final results', async () => {
    // Belt-and-braces — we set interimResults=false, but
    // some browsers ignore that or fire legacy events.
    // Skip them defensively.
    const el = mountSpeech();
    await settle(el);
    const listener = vi.fn();
    el.addEventListener('transcript', listener);
    el.toggle();
    await settle(el);
    fireResult(latestInstance(), 'partial', false);
    expect(listener).not.toHaveBeenCalled();
  });

  it('skips empty transcripts', async () => {
    const el = mountSpeech();
    await settle(el);
    const listener = vi.fn();
    el.addEventListener('transcript', listener);
    el.toggle();
    await settle(el);
    fireResult(latestInstance(), '');
    expect(listener).not.toHaveBeenCalled();
  });

  it('handles malformed result events defensively', async () => {
    const el = mountSpeech();
    await settle(el);
    const listener = vi.fn();
    el.addEventListener('transcript', listener);
    el.toggle();
    await settle(el);
    const rec = latestInstance();
    // Missing results array.
    expect(() => rec.onresult({})).not.toThrow();
    // Null result entries.
    expect(() =>
      rec.onresult({ results: [null, undefined] }),
    ).not.toThrow();
    // Malformed alternatives.
    expect(() =>
      rec.onresult({
        results: [{ isFinal: true, 0: null }],
      }),
    ).not.toThrow();
    expect(listener).not.toHaveBeenCalled();
  });

  it('fires multiple events for multiple final results', async () => {
    const el = mountSpeech();
    await settle(el);
    const listener = vi.fn();
    el.addEventListener('transcript', listener);
    el.toggle();
    await settle(el);
    const rec = latestInstance();
    rec.onresult({
      results: [
        { isFinal: true, 0: { transcript: 'first' } },
        { isFinal: true, 0: { transcript: 'second' } },
      ],
    });
    expect(listener).toHaveBeenCalledTimes(2);
    expect(listener.mock.calls[0][0].detail.text).toBe('first');
    expect(listener.mock.calls[1][0].detail.text).toBe('second');
  });
});

// ---------------------------------------------------------------------------
// Auto-restart loop
// ---------------------------------------------------------------------------

describe('SpeechToText auto-restart', () => {
  beforeEach(() => {
    installFakeRecognition();
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('restarts recognition after onend while active', async () => {
    const el = mountSpeech();
    await el.updateComplete;
    el.toggle();
    await el.updateComplete;
    expect(FakeRecognition.instances).toHaveLength(1);
    const first = latestInstance();
    // Simulate recognition cycle ending.
    first.onend();
    // Advance past the restart delay.
    await vi.advanceTimersByTimeAsync(_RESTART_DELAY_MS + 10);
    expect(FakeRecognition.instances).toHaveLength(2);
    expect(latestInstance().started).toBe(true);
  });

  it('no-speech error does not stop the loop', async () => {
    const el = mountSpeech();
    await el.updateComplete;
    el.toggle();
    await el.updateComplete;
    const first = latestInstance();
    // Browser fires no-speech error when continuous=false
    // and user pauses too long. It's a cycle boundary,
    // not a real error.
    first.onerror({ error: 'no-speech' });
    first.onend();
    await vi.advanceTimersByTimeAsync(_RESTART_DELAY_MS + 10);
    expect(FakeRecognition.instances).toHaveLength(2);
    expect(el.active).toBe(true);
  });

  it('stopping cancels a pending restart', async () => {
    const el = mountSpeech();
    await el.updateComplete;
    el.toggle();
    await el.updateComplete;
    const first = latestInstance();
    first.onend(); // schedule restart
    // Toggle off before the restart delay elapses.
    el.toggle();
    await el.updateComplete;
    // Advance past when the restart would have fired.
    await vi.advanceTimersByTimeAsync(_RESTART_DELAY_MS + 100);
    // Only the first instance exists — restart never
    // fired.
    expect(FakeRecognition.instances).toHaveLength(1);
  });
});

// ---------------------------------------------------------------------------
// Window focus — dictation listens only while focused
// ---------------------------------------------------------------------------

describe('SpeechToText and window focus', () => {
  beforeEach(() => {
    installFakeRecognition();
    vi.useFakeTimers();
  });

  function blurWindow() {
    focused = false;
    window.dispatchEvent(new Event('blur'));
  }

  function focusWindow() {
    focused = true;
    window.dispatchEvent(new Event('focus'));
  }

  async function pastRestart(el) {
    await vi.advanceTimersByTimeAsync(_RESTART_DELAY_MS + 10);
    await el.updateComplete;
  }

  async function mountInStandby() {
    const el = mountSpeech();
    await el.updateComplete;
    el.toggle();
    blurWindow();
    await el.updateComplete;
    return el;
  }

  it('stops capturing when the window loses focus', async () => {
    const el = mountSpeech();
    await el.updateComplete;
    el.toggle();
    const rec = latestInstance();
    blurWindow();
    await el.updateComplete;
    expect(rec.stopped).toBe(true);
    expect(el._state).toBe('standby');
    expect(el.active).toBe(true);
    // And stays stopped: nothing restarts while unfocused.
    await vi.advanceTimersByTimeAsync(_RESTART_DELAY_MS * 20);
    expect(FakeRecognition.instances).toHaveLength(1);
  });

  it('still delivers words spoken before focus was lost', async () => {
    const el = mountSpeech();
    await el.updateComplete;
    const listener = vi.fn();
    el.addEventListener('transcript', listener);
    el.toggle();
    const rec = latestInstance();
    blurWindow();
    // The browser finishes recognising the captured audio
    // after stop().
    rec.onresult({
      results: [{ isFinal: true, 0: { transcript: 'said before switching' } }],
    });
    expect(listener).toHaveBeenCalledOnce();
    expect(listener.mock.calls[0][0].detail.text).toBe('said before switching');
    // Nothing else from that cycle reaches the component:
    // the LED stays in standby and the cycle's end does
    // not restart it.
    expect(rec.onaudiostart).toBeNull();
    expect(rec.onspeechstart).toBeNull();
    expect(rec.onend).toBeNull();
    expect(el._state).toBe('standby');
  });

  it('losing focus cancels a pending restart', async () => {
    const el = mountSpeech();
    await el.updateComplete;
    el.toggle();
    latestInstance().onend(); // schedule restart
    blurWindow();
    await pastRestart(el);
    expect(FakeRecognition.instances).toHaveLength(1);
    expect(el._state).toBe('standby');
  });

  it('resumes on focus, once', async () => {
    const el = await mountInStandby();
    focusWindow();
    focusWindow();
    expect(el._state).toBe('listening');
    expect(FakeRecognition.instances).toHaveLength(2);
    expect(latestInstance().started).toBe(true);
  });

  it('focus and blur do nothing while dictation is off', async () => {
    const el = mountSpeech();
    await el.updateComplete;
    blurWindow();
    focusWindow();
    expect(el._state).toBe('inactive');
    expect(FakeRecognition.instances).toHaveLength(0);
  });

  it('focus starts nothing when already listening', async () => {
    const el = mountSpeech();
    await el.updateComplete;
    el.toggle();
    focusWindow();
    expect(FakeRecognition.instances).toHaveLength(1);
  });

  it('turning it on without focus waits in standby', async () => {
    // Only a programmatic toggle() can do this — a click
    // focuses the window first.
    const el = mountSpeech();
    await el.updateComplete;
    focused = false;
    el.toggle();
    expect(el.active).toBe(true);
    expect(el._state).toBe('standby');
    expect(FakeRecognition.instances).toHaveLength(0);
    focusWindow();
    expect(FakeRecognition.instances).toHaveLength(1);
  });

  it('a cycle ending without focus does not restart', async () => {
    // The blur can arrive after the cycle ends.
    const el = mountSpeech();
    await el.updateComplete;
    el.toggle();
    focused = false;
    latestInstance().onend();
    await pastRestart(el);
    expect(el._state).toBe('standby');
    expect(FakeRecognition.instances).toHaveLength(1);
  });

  it('a cycle ending while hidden does not restart', async () => {
    const el = mountSpeech();
    await el.updateComplete;
    el.toggle();
    visibility = 'hidden';
    latestInstance().onend();
    await pastRestart(el);
    expect(el._state).toBe('standby');
    expect(FakeRecognition.instances).toHaveLength(1);
  });

  it('turning it on in a hidden tab waits in standby', async () => {
    const el = mountSpeech();
    await el.updateComplete;
    visibility = 'hidden';
    el.toggle();
    expect(el._state).toBe('standby');
    expect(FakeRecognition.instances).toHaveLength(0);
  });

  it('clicking the button in standby turns dictation off', async () => {
    // The click focuses the window, which resumes, and
    // then toggles.
    const el = await mountInStandby();
    focusWindow();
    const resumed = latestInstance();
    el.shadowRoot.querySelector('.toggle').click();
    await el.updateComplete;
    expect(el.active).toBe(false);
    expect(el._state).toBe('inactive');
    expect(resumed.stopped).toBe(true);
  });

  it('turning it off in standby stays off on focus', async () => {
    const el = await mountInStandby();
    el.toggle();
    expect(el.active).toBe(false);
    expect(el._state).toBe('inactive');
    focusWindow();
    expect(FakeRecognition.instances).toHaveLength(1);
  });

  it('removal in standby stops listening for focus', async () => {
    const el = await mountInStandby();
    el.remove();
    focusWindow();
    expect(FakeRecognition.instances).toHaveLength(1);
  });

  it('standby does not look like listening', async () => {
    const el = await mountInStandby();
    const button = el.shadowRoot.querySelector('.toggle');
    const led = el.shadowRoot.querySelector('.led');
    expect(button.classList.contains('standby')).toBe(true);
    expect(button.classList.contains('active')).toBe(false);
    expect(button.getAttribute('aria-pressed')).toBe('true');
    expect(button.title).toContain('does not have focus');
    expect(button.title).toContain('another window has the microphone');
    expect(led.classList.contains('standby')).toBe(true);
    expect(led.classList.contains('listening')).toBe(false);
  });
});

// ---------------------------------------------------------------------------
// Several windows — focus may be emulated, so it cannot arbitrate
// ---------------------------------------------------------------------------
//
// chrome-devtools-mcp turns on CDP focus emulation for every tab it
// touches: hasFocus() is then true in all of them and no blur arrives.
// These tests run with focus true throughout, as such a tab sees it.

describe('SpeechToText and other windows', () => {
  beforeEach(() => {
    installFakeRecognition();
    vi.useFakeTimers();
  });

  async function pastRestart(el) {
    await vi.advanceTimersByTimeAsync(_RESTART_DELAY_MS + 10);
    await el.updateComplete;
  }

  async function listening() {
    const el = mountSpeech();
    await el.updateComplete;
    el.toggle();
    await el.updateComplete;
    return el;
  }

  /** Another window's start aborts this one's recognition. */
  async function abortedByAnotherWindow(el) {
    const rec = latestInstance();
    rec.onerror?.({ error: 'aborted' });
    rec.onend?.();
    await pastRestart(el);
    return rec;
  }

  it('an abort yields the microphone instead of restarting', async () => {
    // Restarting would abort the other window in turn; two
    // windows that both believe they have focus would then
    // take the microphone from each other every cycle.
    const el = await listening();
    const rec = await abortedByAnotherWindow(el);
    expect(el.active).toBe(true);
    expect(el._state).toBe('standby');
    expect(rec.onend).toBeNull();
    await vi.advanceTimersByTimeAsync(_RESTART_DELAY_MS * 20);
    expect(FakeRecognition.instances).toHaveLength(1);
  });

  it('an abort raises no error', async () => {
    const el = await listening();
    const listener = vi.fn();
    el.addEventListener('recognition-error', listener);
    await abortedByAnotherWindow(el);
    expect(listener).not.toHaveBeenCalled();
  });

  for (const type of ['pointerdown', 'keydown']) {
    it(`a ${type} here takes the microphone back`, async () => {
      const el = await listening();
      await abortedByAnotherWindow(el);
      window.dispatchEvent(new Event(type));
      window.dispatchEvent(new Event(type));
      expect(el._state).toBe('listening');
      expect(FakeRecognition.instances).toHaveLength(2);
      expect(latestInstance().started).toBe(true);
    });
  }

  it('input inside the shadow DOM counts', async () => {
    // Captured on window, so a component that stops the
    // event's propagation cannot hide it.
    const el = await listening();
    await abortedByAnotherWindow(el);
    el.shadowRoot.querySelector('.toggle').dispatchEvent(
      new Event('pointerdown', { bubbles: false, composed: true }),
    );
    expect(el._state).toBe('listening');
  });

  it('input does nothing in a window without focus', async () => {
    const el = await listening();
    await abortedByAnotherWindow(el);
    focused = false;
    window.dispatchEvent(new Event('keydown'));
    expect(el._state).toBe('standby');
    expect(FakeRecognition.instances).toHaveLength(1);
  });

  it('input starts nothing while listening or off', async () => {
    const el = await listening();
    window.dispatchEvent(new Event('keydown'));
    expect(FakeRecognition.instances).toHaveLength(1);
    el.toggle();
    window.dispatchEvent(new Event('pointerdown'));
    expect(el._state).toBe('inactive');
    expect(FakeRecognition.instances).toHaveLength(1);
  });

  it('hiding the tab stops capture though focus says otherwise', async () => {
    const el = await listening();
    const rec = latestInstance();
    visibility = 'hidden';
    document.dispatchEvent(new Event('visibilitychange'));
    expect(rec.stopped).toBe(true);
    expect(el._state).toBe('standby');
    await vi.advanceTimersByTimeAsync(_RESTART_DELAY_MS * 20);
    expect(FakeRecognition.instances).toHaveLength(1);
  });

  it('showing the tab again resumes, once', async () => {
    const el = await listening();
    visibility = 'hidden';
    document.dispatchEvent(new Event('visibilitychange'));
    visibility = 'visible';
    document.dispatchEvent(new Event('visibilitychange'));
    // The focus event that comes with it when focus is real.
    window.dispatchEvent(new Event('focus'));
    expect(el._state).toBe('listening');
    expect(FakeRecognition.instances).toHaveLength(2);
  });

  it('removal stops listening for input and visibility', async () => {
    const el = await listening();
    await abortedByAnotherWindow(el);
    el.remove();
    window.dispatchEvent(new Event('pointerdown'));
    document.dispatchEvent(new Event('visibilitychange'));
    expect(FakeRecognition.instances).toHaveLength(1);
  });
});

// ---------------------------------------------------------------------------
// Error handling
// ---------------------------------------------------------------------------

describe('SpeechToText errors', () => {
  beforeEach(() => {
    installFakeRecognition();
  });

  it('real error stops session and fires recognition-error', async () => {
    const el = mountSpeech();
    await settle(el);
    const errorListener = vi.fn();
    el.addEventListener('recognition-error', errorListener);
    el.toggle();
    await settle(el);
    const rec = latestInstance();
    rec.onerror({ error: 'not-allowed' });
    await settle(el);
    expect(el.active).toBe(false);
    expect(el._state).toBe('inactive');
    expect(errorListener).toHaveBeenCalledOnce();
    expect(errorListener.mock.calls[0][0].detail).toEqual({
      error: 'not-allowed',
    });
  });

  it('error event bubbles and crosses shadow DOM', async () => {
    const el = mountSpeech();
    await settle(el);
    const docListener = vi.fn();
    document.body.addEventListener(
      'recognition-error',
      docListener,
    );
    try {
      el.toggle();
      await settle(el);
      latestInstance().onerror({ error: 'network' });
      await settle(el);
      expect(docListener).toHaveBeenCalledOnce();
    } finally {
      document.body.removeEventListener(
        'recognition-error',
        docListener,
      );
    }
  });

  it('synchronous start() failure is handled cleanly', async () => {
    // Some browsers throw from start() when permission
    // is denied synchronously. The component should
    // revert to inactive and dispatch an error event.
    const el = mountSpeech();
    await settle(el);
    const errorListener = vi.fn();
    el.addEventListener('recognition-error', errorListener);
    // Make the next constructed instance throw on
    // start.
    const origConstructor = window.SpeechRecognition;
    window.SpeechRecognition = class extends origConstructor {
      constructor() {
        super();
        this.throwOnStart = true;
      }
    };
    try {
      el.toggle();
      await settle(el);
      expect(el.active).toBe(false);
      expect(errorListener).toHaveBeenCalledOnce();
      expect(errorListener.mock.calls[0][0].detail.error).toContain(
        'permission',
      );
    } finally {
      window.SpeechRecognition = origConstructor;
    }
  });

  it('error missing the error field degrades to "unknown"', async () => {
    const el = mountSpeech();
    await settle(el);
    const errorListener = vi.fn();
    el.addEventListener('recognition-error', errorListener);
    el.toggle();
    await settle(el);
    latestInstance().onerror({});
    await settle(el);
    expect(errorListener.mock.calls[0][0].detail.error).toBe('unknown');
  });
});

// ---------------------------------------------------------------------------
// Disconnect / cleanup
// ---------------------------------------------------------------------------

describe('SpeechToText cleanup', () => {
  beforeEach(() => {
    installFakeRecognition();
  });

  it('disconnect stops active session', async () => {
    const el = mountSpeech();
    await settle(el);
    el.toggle();
    await settle(el);
    const rec = latestInstance();
    expect(rec.started).toBe(true);
    expect(rec.stopped).toBe(false);
    el.remove();
    expect(rec.stopped).toBe(true);
  });

  it('disconnect with no active session is a no-op', async () => {
    const el = mountSpeech();
    await settle(el);
    // Don't start — just disconnect.
    expect(() => el.remove()).not.toThrow();
  });

  it('disconnect clears restart timer', async () => {
    vi.useFakeTimers();
    try {
      const el = mountSpeech();
      await el.updateComplete;
      el.toggle();
      await el.updateComplete;
      const first = latestInstance();
      first.onend(); // schedule restart
      el.remove();
      // Advance past restart delay — no new instance.
      await vi.advanceTimersByTimeAsync(_RESTART_DELAY_MS + 100);
      expect(FakeRecognition.instances).toHaveLength(1);
    } finally {
      vi.useRealTimers();
    }
  });

  it('handlers cleared before stop so onend does not restart', async () => {
    const el = mountSpeech();
    await settle(el);
    el.toggle();
    await settle(el);
    const rec = latestInstance();
    el.remove();
    // Handlers should be null now.
    expect(rec.onend).toBeNull();
    expect(rec.onresult).toBeNull();
    expect(rec.onerror).toBeNull();
  });
});