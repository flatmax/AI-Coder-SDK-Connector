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

if (typeof window !== 'undefined') {
  SharedRpc.addEventListener('rpc-ready', () => { refreshWhisperStatus(); });
  SharedRpc.addEventListener('rpc-disconnected', () => _setWhisper({ known: false }));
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
