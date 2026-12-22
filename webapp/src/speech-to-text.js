// SpeechToText — continuous voice dictation toggle.
//
// Layer 5 Phase 2e — speech input.
//
// Drives one of two recognisers (specs5/5-webapp/speech.md § Dictation
// Engine): local Whisper on the AIC-DC host (`whisper-recognition.js`,
// the default) or the browser's Web Speech API, which sends the audio to
// the browser vendor's cloud. Both are SpeechRecognition-shaped, so the
// lifecycle below is the same for each; where Whisper differs (it is
// continuous, and its results arrive after the speech) is noted inline.
// Toggling the button starts a recognition session; each
// final utterance fires a `transcript` CustomEvent that
// the host (chat panel) catches and inserts at the
// textarea's cursor position.
//
// Scope and behaviour per specs4/5-webapp/speech.md:
//
//   - Continuous flag on the recognition API is false.
//     The specs note this is intentional — native
//     continuous mode has inconsistent silence handling
//     across browsers. We use an auto-restart loop
//     instead: each utterance ends, we restart after a
//     short delay. Feels continuous from the user's side
//     but gives predictable utterance boundaries.
//   - Interim results disabled — we only fire events on
//     final transcripts. Reduces flicker in the textarea.
//   - LED reflects recognition state (inactive /
//     listening / speaking / standby).
//   - Listens only while the window has focus and is
//     not hidden. Losing either stops capture at once and
//     puts the toggle in standby; regaining them resumes.
//   - Yields the microphone when another window takes it.
//     Chrome aborts a running recognition when another
//     page starts one; the aborted window waits in standby
//     until it is used again (focus, becoming visible, a
//     click or a keypress) rather than restarting. Focus
//     alone cannot arbitrate, because it can be emulated:
//     chrome-devtools-mcp turns on CDP focus emulation for
//     every tab it touches, and from then on each of them
//     reports focus and never sees a blur. No messages
//     pass between instances.
//   - Errors stop the session and revert to inactive.
//   - Unsupported browsers hide the button entirely.
//   - Disconnect stops the session cleanly to release
//     the microphone (no zombie mic access).
//
// Host integration — the chat panel imports this module
// (side-effect registers the custom element), renders
// `<aic-speech-to-text>` in the action bar, and listens
// for `transcript` events. The transcript handler
// inserts the text at the cursor position with
// auto-space separators. Error events surface via toast.

import { LitElement, css, html } from 'lit';

import {
  ENGINE_WHISPER,
  SPEECH_ENGINE_CHANGED,
  WHISPER_LOAD_CHANGED,
  browserRecognitionCtor,
  describeWhisperLoad,
  dictationEngine,
  speechEngineEvents,
  whisperLoad,
  whisperLoadPercent,
} from './speech-engine.js';
import { speechLanguage } from './speech-language.js';
import { WhisperRecognition } from './whisper-recognition.js';

/**
 * Auto-restart delay after an utterance ends. Small
 * enough to feel continuous, large enough to avoid
 * tight-loop churn on utterance boundaries.
 */
const _RESTART_DELAY_MS = 150;

/**
 * Input that resumes a window in standby: the user is
 * using this window, whatever focus says. Deliberate
 * input only — a pointer merely passing over a window is
 * not a choice of window.
 */
const _INPUT_EVENTS = ['pointerdown', 'keydown'];
const _INPUT_OPTIONS = { capture: true, passive: true };

/**
 * The recogniser constructor for the engine in use now
 * (`dictationEngine()`): WhisperRecognition, the browser's
 * SpeechRecognition (WebKit-prefixed on Safari), or null when
 * neither can run (no Whisper on the host and a browser without
 * Web Speech — Firefox; or jsdom).
 */
function _getRecognitionCtor() {
  const engine = dictationEngine();
  if (engine === null) return null;
  if (engine === ENGINE_WHISPER) return WhisperRecognition;
  return browserRecognitionCtor();
}

export class SpeechToText extends LitElement {
  static properties = {
    /**
     * Current recognition state:
     *   - 'inactive' — not listening, button shows mic
     *   - 'listening' — audio-start fired, waiting for
     *     speech, pulsing accent
     *   - 'speaking' — speech-start fired, solid accent
     *   - 'standby' — toggle on, but nothing is captured:
     *     the window lacks focus, is hidden, or another
     *     window took the microphone. Resumes on focus, on
     *     becoming visible, or on a click or keypress here
     */
    _state: { type: String, state: true },
    /**
     * Utterances sent to Whisper and not yet answered. Shown on
     * the LED, because with Whisper the text arrives a second or
     * two after the speech and a silent gap reads as lost words.
     */
    _pending: { type: Number, state: true },
    /**
     * The host's Whisper load while one runs (speech-engine.js
     * `whisperLoad()`), else null. Shown on the button as a label
     * and a bar, because the first load downloads ~1.6 GB.
     */
    _load: { attribute: false, state: true },
  };

  static styles = css`
    :host {
      display: inline-flex;
    }
    :host([hidden]) {
      display: none;
    }
    .toggle {
      position: relative;
      overflow: hidden;
      background: transparent;
      border: 1px solid transparent;
      color: var(--text-secondary, #8b949e);
      padding: 0.25rem 0.5rem;
      font-size: 0.875rem;
      border-radius: 4px;
      cursor: pointer;
      display: inline-flex;
      align-items: center;
      gap: 0.3rem;
      line-height: 1;
    }
    .toggle:hover {
      background: rgba(240, 246, 252, 0.06);
      color: var(--text-primary, #c9d1d9);
      border-color: rgba(240, 246, 252, 0.1);
    }
    .toggle.active {
      background: rgba(248, 81, 73, 0.1);
      border-color: rgba(248, 81, 73, 0.3);
      color: #f85149;
      box-shadow:
        0 0 0 1px rgba(248, 81, 73, 0.5),
        0 0 8px rgba(248, 81, 73, 0.4);
    }
    .toggle.standby {
      border: 1px dashed rgba(210, 153, 34, 0.6);
      color: #d29922;
    }
    .led {
      width: 8px;
      height: 8px;
      border-radius: 50%;
      background: rgba(240, 246, 252, 0.25);
      flex-shrink: 0;
      transition: background 120ms ease;
    }
    .led.listening {
      background: #d29922;
      animation: pulse 1.1s ease-in-out infinite;
    }
    .led.speaking {
      background: #7ee787;
    }
    .led.transcribing {
      background: #58a6ff;
      animation: pulse 0.6s ease-in-out infinite;
    }
    .led.standby {
      background: transparent;
      box-shadow: inset 0 0 0 1px #d29922;
    }
    @keyframes pulse {
      0%, 100% { opacity: 1; }
      50% { opacity: 0.35; }
    }
    .label {
      font-size: 0.75rem;
    }
    .load-label {
      font-size: 0.7rem;
      font-variant-numeric: tabular-nums;
      color: #58a6ff;
    }
    .load-bar {
      position: absolute;
      left: 0;
      bottom: 0;
      height: 2px;
      background: #58a6ff;
      transition: width 400ms ease;
    }
    .load-bar.indeterminate {
      width: 30%;
      animation: slide 1.4s ease-in-out infinite;
    }
    @keyframes slide {
      from { transform: translateX(-100%); }
      to { transform: translateX(340%); }
    }
  `;

  constructor() {
    super();
    this._state = 'inactive';
    this._pending = 0;
    this._load = null;
    // Whether this button has said the model is downloading, during
    // the load in progress; so it also says when it is ready.
    this._announcedDownload = false;
    // The SpeechRecognition instance. Held across
    // restarts in continuous mode so session state
    // persists. Null when inactive.
    this._recognition = null;
    // Whether the user's toggle is ON. Separate from
    // `_state` — the recognition session can be in any
    // state while the toggle is ON (listening between
    // utterances, speaking during an utterance), but the
    // auto-restart loop only runs while the toggle is ON.
    this._active = false;
    // Handle for the restart timeout. Cleared on stop
    // so a pending restart doesn't fire after the user
    // toggles off.
    this._restartTimer = null;
    this._onWindowFocus = this._onWindowFocus.bind(this);
    this._onWindowBlur = this._onWindowBlur.bind(this);
    this._onVisibilityChange = this._onVisibilityChange.bind(this);
    this._onUserInput = this._onUserInput.bind(this);
    this._onEngineChanged = this._onEngineChanged.bind(this);
    this._onWhisperLoad = this._onWhisperLoad.bind(this);
  }

  // ---------------------------------------------------------------
  // Lifecycle
  // ---------------------------------------------------------------

  connectedCallback() {
    super.connectedCallback();
    // Hide the host entirely when the browser doesn't
    // support speech recognition. Saves the chat panel
    // from rendering an action-bar button that can
    // never work.
    this.hidden = _getRecognitionCtor() === null;
    // Whisper's availability is known only once the host answers,
    // which is after this element connects; and the Settings tab
    // can change the engine while dictation runs.
    speechEngineEvents.addEventListener(SPEECH_ENGINE_CHANGED, this._onEngineChanged);
    speechEngineEvents.addEventListener(WHISPER_LOAD_CHANGED, this._onWhisperLoad);
    this._load = whisperLoad();
    window.addEventListener('focus', this._onWindowFocus);
    window.addEventListener('blur', this._onWindowBlur);
    document.addEventListener('visibilitychange', this._onVisibilityChange);
    for (const type of _INPUT_EVENTS) {
      window.addEventListener(type, this._onUserInput, _INPUT_OPTIONS);
    }
  }

  disconnectedCallback() {
    // Ensure the mic is released even when the component
    // is removed mid-session (tab close, navigation,
    // test teardown).
    speechEngineEvents.removeEventListener(SPEECH_ENGINE_CHANGED, this._onEngineChanged);
    speechEngineEvents.removeEventListener(WHISPER_LOAD_CHANGED, this._onWhisperLoad);
    window.removeEventListener('focus', this._onWindowFocus);
    window.removeEventListener('blur', this._onWindowBlur);
    document.removeEventListener('visibilitychange', this._onVisibilityChange);
    for (const type of _INPUT_EVENTS) {
      window.removeEventListener(type, this._onUserInput, _INPUT_OPTIONS);
    }
    this._stopRecognition();
    super.disconnectedCallback();
  }

  // ---------------------------------------------------------------
  // Public API
  // ---------------------------------------------------------------

  /**
   * Whether dictation can run here now, on either engine.
   * Whisper's half depends on the host, so this can change
   * after load — see SPEECH_ENGINE_CHANGED.
   */
  static get isSupported() {
    return _getRecognitionCtor() !== null;
  }

  /**
   * Whether the dictation toggle is currently on — which
   * includes standby, where it is on but not listening.
   * Read-only from outside — use `toggle()` or the
   * button click to change state.
   */
  get active() {
    return this._active;
  }

  /**
   * Toggle dictation on or off. Exposed publicly so a
   * host can drive it programmatically (e.g. from a
   * keyboard shortcut) without simulating a click.
   */
  toggle() {
    if (this._active) {
      this._stopDictation();
    } else {
      this._startDictation();
    }
  }

  // ---------------------------------------------------------------
  // Recognition lifecycle
  // ---------------------------------------------------------------

  _startDictation() {
    const Ctor = _getRecognitionCtor();
    if (!Ctor) return;
    if (this._active) return;
    this._active = true;
    // A click focuses the window first, so this only
    // matters for a programmatic toggle() from elsewhere.
    if (!this._canListen()) {
      this._state = 'standby';
      return;
    }
    this._state = 'listening';
    this._startRecognition();
  }

  _stopDictation() {
    this._active = false;
    this._state = 'inactive';
    if (this._restartTimer != null) {
      clearTimeout(this._restartTimer);
      this._restartTimer = null;
    }
    // Whisper answers after the speech, so switching off right after
    // a sentence would otherwise discard it. The browser engine keeps
    // its old behaviour: switching off drops the utterance in progress.
    const keepResult = !!this._recognition?.deliversAfterStop;
    this._stopRecognition({ keepResult });
  }

  /**
   * Whisper's availability arrived or changed, or the Settings tab
   * changed the engine. Shows or hides the button, and moves a
   * running dictation onto the engine now in use: Whisper never ends
   * a cycle by itself, so without this a change would wait for the
   * next standby.
   */
  _onEngineChanged() {
    const Ctor = _getRecognitionCtor();
    this.hidden = Ctor === null;
    // The tooltip names the engine, and nothing reactive changed.
    this.requestUpdate();
    if (!this._active) return;
    if (Ctor === null) {
      this._stopDictation();
      return;
    }
    const rec = this._recognition;
    if (!rec || rec instanceof Ctor) return;
    this._stopRecognition({ keepResult: true });
    this._state = 'listening';
    this._startRecognition();
  }

  /**
   * The host's Whisper load moved on or ended (speech-engine.js
   * WHISPER_LOAD_CHANGED). The button shows it whatever the toggle;
   * a dictating user is also told, once, that the model is
   * downloading — the one wait long enough to need explaining — and
   * then that it is ready. A load that fails while dictating stops
   * dictation: otherwise the button would sit there listening, and
   * the user would learn only on their next sentence.
   */
  _onWhisperLoad(event) {
    const { load = null, ready = false, error = '' } = event.detail || {};
    this._load = load;
    const dictating = this._active && dictationEngine() === ENGINE_WHISPER;
    if (load) {
      if (load.phase === 'downloading' && dictating && !this._announcedDownload) {
        this._announcedDownload = true;
        const model = load.model ? ` (${load.model})` : '';
        this._notice(
          `Downloading the Whisper model${model} to this machine — first use `
          + 'only, and it can take a few minutes. The 🎤 button shows how far '
          + 'it has got. What you say meanwhile is transcribed once it is ready.',
        );
      }
      return;
    }
    const announced = this._announcedDownload;
    this._announcedDownload = false;
    if (error) {
      if (!dictating) return;
      this._active = false;
      this._state = 'inactive';
      this._stopRecognition();
      this.dispatchEvent(
        new CustomEvent('recognition-error', {
          detail: { error: 'whisper-load', message: error },
          bubbles: true,
          composed: true,
        }),
      );
      return;
    }
    if (ready && announced) this._notice('Whisper is ready.');
  }

  _notice(message) {
    this.dispatchEvent(
      new CustomEvent('dictation-notice', {
        detail: { message },
        bubbles: true,
        composed: true,
      }),
    );
  }

  /**
   * Whether this window may capture now: it has focus and
   * is not hidden. Visibility is checked as well as focus
   * because focus can be emulated (module docstring) and
   * visibility is not, so a background tab still knows it
   * is one.
   */
  _canListen() {
    return document.hasFocus() && document.visibilityState !== 'hidden';
  }

  /** Leave standby with a fresh cycle, if allowed to listen. */
  _resume() {
    if (!this._active || this._state !== 'standby') return;
    if (!this._canListen()) return;
    this._state = 'listening';
    this._startRecognition();
  }

  /**
   * Stop capturing and wait in standby.
   *
   * Words already spoken are kept: `stop()` ends capture
   * at once but still returns a result for the audio it
   * has, so a sentence finished just before switching
   * windows still arrives.
   */
  _pause() {
    if (!this._active || this._state === 'standby') return;
    this._state = 'standby';
    this._stopRecognition({ keepResult: true });
  }

  _onWindowFocus() {
    this._resume();
  }

  /**
   * The window lost focus — to another application,
   * another browser window or tab, or the HTML preview's
   * iframe. The preview counts as leaving because once
   * focus is inside it, this window gets no event when
   * focus then leaves the browser.
   */
  _onWindowBlur() {
    this._pause();
  }

  /**
   * Hidden means another tab of this browser window is in
   * front. A blur says the same when focus is real; this
   * says it when focus is emulated.
   */
  _onVisibilityChange() {
    if (document.visibilityState === 'hidden') {
      this._pause();
    } else {
      this._resume();
    }
  }

  /**
   * A click or keypress in this window takes the
   * microphone back from the window it yielded to. With
   * real focus the focus event has already resumed it, so
   * this matters only when focus is emulated.
   */
  _onUserInput() {
    this._resume();
  }

  _startRecognition() {
    const Ctor = _getRecognitionCtor();
    if (!Ctor) return;
    // A new instance each cycle. Some browsers behave
    // oddly when a stopped recognition is restarted; a
    // fresh instance is simpler and the overhead is
    // negligible (these objects are light wrappers over
    // the native API).
    const rec = new Ctor();
    // continuous=false — see module docstring. The
    // auto-restart loop below gives us continuous feel
    // with predictable utterance boundaries.
    rec.continuous = false;
    rec.interimResults = false;
    // The Settings tab's speech language, else the
    // browser's. Read per cycle rather than once per
    // toggle, so a change lands on the next utterance
    // of a dictation already running.
    const lang = speechLanguage();
    if (lang) rec.lang = lang;
    // Whisper only: progress the browser engine has no use for. The
    // model's load is followed page-wide instead (_onWhisperLoad).
    if ('ontranscribing' in rec) {
      rec.ontranscribing = (delta) => {
        this._pending = Math.max(0, this._pending + delta);
      };
    }
    rec.onaudiostart = () => {
      // Audio capture started but no speech detected yet.
      if (this._active) this._state = 'listening';
    };
    rec.onspeechstart = () => {
      if (this._active) this._state = 'speaking';
    };
    rec.onspeechend = () => {
      // Speech segment ended; recognition will fire
      // onresult and then onend.
      if (this._active) this._state = 'listening';
    };
    rec.onresult = (event) => {
      // Walk results array; only fire events for final
      // transcripts (interimResults=false means most
      // entries are final, but we check defensively).
      if (!event.results) return;
      for (let i = 0; i < event.results.length; i += 1) {
        const result = event.results[i];
        if (!result || !result.isFinal) continue;
        const transcript =
          result[0] && typeof result[0].transcript === 'string'
            ? result[0].transcript
            : '';
        if (!transcript) continue;
        this.dispatchEvent(
          new CustomEvent('transcript', {
            detail: { text: transcript },
            bubbles: true,
            composed: true,
          }),
        );
      }
    };
    rec.onerror = (event) => {
      // `no-speech` errors fire when continuous=false and
      // the user pauses too long — not actually an error,
      // just a cycle boundary. Let the auto-restart handle
      // it without notifying the user.
      const code = event && event.error ? event.error : '';
      if (code === 'no-speech') return;
      // `aborted`: another window started a recognition,
      // and Chrome runs one at a time. Yield to it rather
      // than restart — a restart would abort that window
      // in turn, and if both believe they have focus they
      // take the microphone from each other every cycle.
      if (code === 'aborted') {
        this._pause();
        return;
      }
      // Real error — stop and notify.
      this._active = false;
      this._state = 'inactive';
      const message = event && typeof event.message === 'string' ? event.message : '';
      this.dispatchEvent(
        new CustomEvent('recognition-error', {
          detail: { error: code || 'unknown', ...(message ? { message } : {}) },
          bubbles: true,
          composed: true,
        }),
      );
    };
    rec.onend = () => {
      // Recognition cycle ended. If the user's toggle is
      // still on, schedule a restart. If toggled off, or
      // if an error killed the session, stop cleanly.
      this._recognition = null;
      if (!this._active) {
        this._state = 'inactive';
        return;
      }
      this._restartTimer = setTimeout(() => {
        this._restartTimer = null;
        if (!this._active) return;
        // Blur normally stops the cycle before it gets here.
        // This catches a blur that arrived out of order, so
        // an unfocused or hidden window never restarts.
        if (!this._canListen()) {
          this._state = 'standby';
          return;
        }
        this._startRecognition();
      }, _RESTART_DELAY_MS);
    };
    this._recognition = rec;
    try {
      rec.start();
    } catch (err) {
      // start() throws if called on an already-started
      // instance (shouldn't happen given our lifecycle)
      // or in some browsers when the mic permission is
      // denied synchronously.
      this._active = false;
      this._state = 'inactive';
      this._recognition = null;
      this.dispatchEvent(
        new CustomEvent('recognition-error', {
          detail: { error: err?.message || 'start failed' },
          bubbles: true,
          composed: true,
        }),
      );
    }
  }

  /**
   * End the current cycle and any pending restart.
   * `keepResult` leaves `onresult` attached so the audio
   * already captured still yields its transcript.
   */
  _stopRecognition({ keepResult = false } = {}) {
    if (this._restartTimer != null) {
      clearTimeout(this._restartTimer);
      this._restartTimer = null;
    }
    const rec = this._recognition;
    this._recognition = null;
    if (!rec) return;
    try {
      // Clear handlers before stop() so onend doesn't
      // trigger a restart after the user toggled off.
      rec.onaudiostart = null;
      rec.onspeechstart = null;
      rec.onspeechend = null;
      if (!keepResult) {
        rec.onresult = null;
        if ('ontranscribing' in rec) rec.ontranscribing = null;
        this._pending = 0;
      }
      rec.onerror = null;
      rec.onend = null;
      rec.stop();
    } catch (_) {
      // stop() can throw if the session already ended;
      // harmless.
    }
  }

  // ---------------------------------------------------------------
  // Rendering
  // ---------------------------------------------------------------

  /**
   * The LED's state class. Transcribing shows over listening and
   * inactive — the words are still coming — but not over speaking,
   * which is the user's own voice and more urgent to see.
   */
  _ledClass() {
    if (this._pending > 0 && this._state !== 'speaking'
        && this._state !== 'standby') {
      return 'transcribing';
    }
    return this._state === 'inactive' ? '' : this._state;
  }

  /**
   * The load indicator: a label beside the mic (the percentage while
   * downloading, else the phase) and a bar along the button's foot,
   * sized to the download or sliding while the length is unknown.
   */
  _renderLoad(load) {
    if (!load) return '';
    const pct = whisperLoadPercent(load);
    const label = pct !== null
      ? `${pct}%`
      : load.phase === 'loading' ? 'loading…' : 'starting…';
    return html`
      <span class="load-label">${label}</span>
      <span
        class="load-bar ${pct === null ? 'indeterminate' : ''}"
        style=${pct === null ? '' : `width: ${pct}%`}
        aria-hidden="true"
      ></span>
    `;
  }

  render() {
    const standby = this._state === 'standby';
    // A click on this button resumes (by focusing the
    // window, or as input in it) and then toggles, so it
    // turns dictation off.
    const title = standby
      ? 'Dictation paused: this window does not have focus, '
        + 'or another window has the microphone. It resumes '
        + 'when you click or type in this window; this '
        + 'button turns it off.'
      : this._active
        ? 'Stop dictation'
        : 'Start voice dictation';
    const whisper = dictationEngine() === ENGINE_WHISPER;
    const engine = whisper
      ? ' (Whisper, on this machine)'
      : ' (browser speech service)';
    // Another engine in use: a load the host runs is not this button's.
    const load = whisper ? this._load : null;
    const loadText = load
      ? ` ${describeWhisperLoad(load)}${this._active
        ? ' What you say meanwhile is transcribed once it is ready.'
        : ''}`
      : '';
    return html`
      <button
        class="toggle ${standby
          ? 'standby'
          : this._active
            ? 'active'
            : ''}"
        @click=${this.toggle}
        aria-pressed=${this._active}
        aria-label=${title + loadText}
        title=${title + engine + loadText}
      >
        <span
          class="led ${this._ledClass()}"
          aria-hidden="true"
        ></span>
        🎤${this._renderLoad(load)}
      </button>
    `;
  }
}

customElements.define('aic-speech-to-text', SpeechToText);

// Exported for tests.
export { _INPUT_EVENTS, _RESTART_DELAY_MS, _getRecognitionCtor };