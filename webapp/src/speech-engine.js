// Speech engine — which recogniser dictation uses, and whether it can.
//
// `specs5/5-webapp/speech.md` § Dictation Engine. Two engines:
//
//   - 'whisper' — local Whisper on the AIC-DC host (`Transcriber` RPC,
//     src/aic_dc/transcriber.py). The audio never leaves that machine.
//     The default.
//   - 'browser' — the browser's Web Speech API, which streams the audio
//     to the browser vendor's cloud (Microsoft's for Edge, Google's for
//     Chrome). What dictation always used before Whisper.
//
// The choice is per browser, in localStorage, for the same reason the
// speech language is: it is about the person at the microphone, and a
// collaborator on another machine makes their own.
//
// The choice is a preference, not a promise. `dictationEngine()` answers
// with the engine that will actually run: Whisper needs the host to have
// the `[whisper]` extra and the page to be allowed the microphone
// (`getUserMedia` exists only in a secure context — localhost or https),
// so a collaborator on plain http over the LAN gets the browser's engine
// whatever they chose. Settings shows both, the choice and what is in use.

import { SharedRpc, rpcExtract } from './rpc.js';

export const SPEECH_ENGINE_KEY = 'aic-dc-speech-engine';
export const ENGINE_WHISPER = 'whisper';
export const ENGINE_BROWSER = 'browser';
const _ENGINES = [ENGINE_WHISPER, ENGINE_BROWSER];

/** Fired on `speechEngineEvents` when availability or the choice changes. */
export const SPEECH_ENGINE_CHANGED = 'speech-engine-changed';
export const speechEngineEvents = new EventTarget();

/** The stored choice, else Whisper. */
export function speechEngineChoice() {
  try {
    const stored = localStorage.getItem(SPEECH_ENGINE_KEY);
    if (_ENGINES.includes(stored)) return stored;
  } catch {
    // Blocked storage — the default.
  }
  return ENGINE_WHISPER;
}

/** Store a choice; returns what is stored afterwards (see speech-language.js). */
export function setSpeechEngineChoice(engine) {
  try {
    if (_ENGINES.includes(engine)) localStorage.setItem(SPEECH_ENGINE_KEY, engine);
  } catch {
    // Blocked storage — the read below reports what holds.
  }
  _notify();
  return speechEngineChoice();
}

/** The browser's SpeechRecognition constructor, or null. */
export function browserRecognitionCtor() {
  if (typeof window === 'undefined') return null;
  return window.SpeechRecognition || window.webkitSpeechRecognition || null;
}

/** Whether this page can record the microphone itself (Whisper's half). */
export function microphoneCaptureSupported() {
  if (typeof window === 'undefined' || typeof navigator === 'undefined') return false;
  const md = navigator.mediaDevices;
  const Ctx = window.AudioContext || window.webkitAudioContext;
  return !!(md && typeof md.getUserMedia === 'function' && Ctx);
}

// ---------------------------------------------------------------------------
// Whisper availability on the host
// ---------------------------------------------------------------------------

/**
 * What the host last said about Whisper. `known` is false until it has
 * answered — before the RPC connects, after it drops, or on a backend old
 * enough to have no `Transcriber` service (which then stays unknown and
 * counts as unavailable).
 */
let _whisper = { known: false, available: false, model: '', reason: '' };

export function whisperStatus() {
  return { ..._whisper };
}

function _setWhisper(next) {
  const prev = _whisper;
  _whisper = { known: false, available: false, model: '', reason: '', ...next };
  if (prev.known !== _whisper.known
      || prev.available !== _whisper.available
      || prev.model !== _whisper.model
      || prev.reason !== _whisper.reason) {
    _notify();
  }
}

function _notify() {
  speechEngineEvents.dispatchEvent(new CustomEvent(SPEECH_ENGINE_CHANGED));
}

/** Ask the host again. Resolves to the new status; never rejects. */
export async function refreshWhisperStatus() {
  const call = SharedRpc.call;
  const fn = call && call['Transcriber.is_available'];
  if (typeof fn !== 'function') {
    _setWhisper({ known: false });
    return whisperStatus();
  }
  try {
    const state = rpcExtract(await fn()) || {};
    _setWhisper({
      known: true,
      available: !!state.available,
      model: typeof state.model === 'string' ? state.model : '',
      reason: typeof state.reason === 'string' ? state.reason : '',
    });
    // A load already running: this page was reloaded during one, or
    // another browser started it.
    if (state.loading) watchWhisperLoad(state);
  } catch (err) {
    console.warn('[speech] Transcriber.is_available failed', err);
    _setWhisper({ known: false });
  }
  return whisperStatus();
}

/** Test hook: set what the host said, without RPC. */
export function _setWhisperStatusForTest(status) {
  _setWhisper(status);
}

// ---------------------------------------------------------------------------
// Whisper model load progress
// ---------------------------------------------------------------------------
//
// The first load downloads ~1.6 GB and then loads it, which is minutes on
// some connections. The host reports what the load is doing in
// `Transcriber.is_available` (src/aic_dc/transcriber.py § What the browser
// is told while it loads); this follows it once a second while it runs,
// for the whole page, so each dictation button reads one shared state.

/**
 * Fired on `speechEngineEvents` as a Whisper load progresses and when it
 * ends. `detail.load` is the host's latest state while it runs; when it
 * ends, `load` is null and `ready` or `error` say how (neither: unknown,
 * as when the connection dropped).
 */
export const WHISPER_LOAD_CHANGED = 'whisper-load-changed';

const _LOAD_POLL_MS = 1000;

let _load = null;
let _loadTimer = null;
// Bumped whenever watching stops, so a poll already in flight is ignored.
let _loadGen = 0;

/** The running load's latest state from the host, or null. */
export function whisperLoad() {
  return _load ? { ..._load } : null;
}

/**
 * Follow a load the host says is running (`state.loading`): fire
 * WHISPER_LOAD_CHANGED now and after each poll until it ends. Called
 * with every `loading` answer; while already watching it only updates.
 */
export function watchWhisperLoad(state) {
  if (!state || !state.loading) return;
  const starting = _load === null;
  _load = { ...state };
  _fireLoad({ load: whisperLoad() });
  if (starting) {
    const gen = ++_loadGen;
    _loadTimer = setTimeout(() => _pollLoad(gen), _LOAD_POLL_MS);
  }
}

async function _pollLoad(gen) {
  _loadTimer = null;
  const fn = SharedRpc.call && SharedRpc.call['Transcriber.is_available'];
  let state = null;
  if (typeof fn === 'function') {
    try {
      state = rpcExtract(await fn()) || {};
    } catch (err) {
      console.warn('[speech] Transcriber.is_available failed', err);
    }
  }
  if (gen !== _loadGen) return;
  if (state && state.loading) {
    _load = { ...state };
    _fireLoad({ load: whisperLoad() });
    _loadTimer = setTimeout(() => _pollLoad(gen), _LOAD_POLL_MS);
    return;
  }
  _endLoad(state ? {
    ready: !!state.loaded,
    error: typeof state.error === 'string' ? state.error : '',
  } : {});
}

function _endLoad({ ready = false, error = '' } = {}) {
  _loadGen += 1;
  if (_loadTimer !== null) clearTimeout(_loadTimer);
  _loadTimer = null;
  if (_load === null) return;
  _load = null;
  _fireLoad({ load: null, ready, error });
}

function _fireLoad(detail) {
  speechEngineEvents.dispatchEvent(new CustomEvent(WHISPER_LOAD_CHANGED, { detail }));
}

/** Test hook: forget any load being watched, firing nothing. */
export function _resetWhisperLoadForTest() {
  _loadGen += 1;
  if (_loadTimer !== null) clearTimeout(_loadTimer);
  _loadTimer = null;
  _load = null;
}

/** Bytes as the hub sizes them, in decimal units: 640 MB, 1.6 GB. */
export function formatBytes(n) {
  const bytes = Number(n) || 0;
  if (bytes >= 1e9) return `${(bytes / 1e9).toFixed(1)} GB`;
  if (bytes >= 1e6) return `${Math.round(bytes / 1e6)} MB`;
  if (bytes >= 1e3) return `${Math.round(bytes / 1e3)} KB`;
  return `${Math.max(0, Math.round(bytes))} B`;
}

/**
 * How much of the model has downloaded, 0–99, or null when the load is
 * not downloading or its size is unknown. Never 100: the host stops
 * reporting bytes once they are all there, and says `loading` instead.
 */
export function whisperLoadPercent(load) {
  if (!load || load.phase !== 'downloading') return null;
  const total = Number(load.download_total) || 0;
  if (total <= 0) return null;
  const done = Math.max(0, Number(load.downloaded) || 0);
  return Math.min(99, Math.floor((100 * done) / total));
}

/** One sentence on what a load is doing, for a tooltip. */
export function describeWhisperLoad(load) {
  if (!load) return '';
  const model = load.model ? ` (${load.model})` : '';
  const elapsed = Number(load.elapsed);
  const sofar = Number.isFinite(elapsed) ? ` — ${Math.round(elapsed)} s so far` : '';
  if (load.phase === 'downloading') {
    const pct = whisperLoadPercent(load);
    const amount = pct === null
      ? sofar
      : `: ${formatBytes(load.downloaded)} of ${formatBytes(load.download_total)} (${pct}%)`;
    return `Downloading the Whisper model${model}, first use only${amount}.`;
  }
  if (load.phase === 'loading') {
    return `Loading the Whisper model${model} into memory${sofar}.`;
  }
  return `Starting Whisper${model}${sofar}.`;
}

if (typeof window !== 'undefined') {
  SharedRpc.addEventListener('rpc-ready', () => { refreshWhisperStatus(); });
  SharedRpc.addEventListener('rpc-disconnected', () => {
    _setWhisper({ known: false });
    _endLoad();
  });
  if (SharedRpc.isReady) refreshWhisperStatus();
}

// ---------------------------------------------------------------------------
// Resolution
// ---------------------------------------------------------------------------

/** Whether Whisper can run for this page now. */
export function whisperUsable() {
  return _whisper.available && microphoneCaptureSupported();
}

/**
 * The engine dictation will use now: the choice when it can run, else the
 * other one when that can, else null (no dictation — the mic is hidden).
 */
export function dictationEngine() {
  const whisper = whisperUsable();
  const browser = browserRecognitionCtor() !== null;
  const choice = speechEngineChoice();
  if (choice === ENGINE_WHISPER) {
    if (whisper) return ENGINE_WHISPER;
    if (browser) return ENGINE_BROWSER;
  } else {
    if (browser) return ENGINE_BROWSER;
    if (whisper) return ENGINE_WHISPER;
  }
  return null;
}

/** Why the chosen engine is not the one in use, or '' when it is. */
export function speechEngineFallbackReason() {
  const choice = speechEngineChoice();
  const engine = dictationEngine();
  if (engine === choice || engine === null) return '';
  if (choice === ENGINE_WHISPER) {
    if (!microphoneCaptureSupported()) {
      return 'this page cannot record the microphone (it needs localhost or https)';
    }
    if (!_whisper.known) return 'the host has not said whether Whisper is installed';
    return _whisper.reason || 'Whisper is not available on the host';
  }
  return 'this browser has no speech recognition';
}
