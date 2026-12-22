// WhisperRecognition — dictation through local Whisper on the AIC-DC host.
//
// `specs5/5-webapp/speech.md` § Whisper. Shaped like the browser's
// SpeechRecognition (start/stop, onaudiostart, onspeechstart, onspeechend,
// onresult, onerror, onend) so `<aic-speech-to-text>` drives either engine
// with the same lifecycle — focus, standby, errors, cleanup — and only the
// constructor differs.
//
// What differs underneath:
//
//   - The page records the microphone itself (getUserMedia + Web Audio)
//     and finds utterance boundaries itself, by loudness
//     (`UtteranceDetector`). Whisper transcribes finished clips; it does
//     not stream.
//   - It is continuous. One instance runs until stopped, firing onresult
//     per utterance; it never ends a cycle on its own, so the component's
//     restart loop is idle. Restarting per utterance would reopen the
//     microphone each time and drop what is said while it reopens.
//   - Results arrive after the speech, by however long the host takes
//     (about 1–3 s for a sentence on large-v3-turbo on a 16-thread CPU), and
//     still arrive after stop(): `deliversAfterStop` tells the component to
//     keep onresult attached when the user switches dictation off, so the
//     sentence they just finished is not thrown away.
//   - Utterances are transcribed one at a time, in order, so text lands in
//     the order it was spoken.
//   - stop() releases the microphone at once — the browser's recording
//     indicator goes out in standby — and sends the utterance in progress,
//     if any.
//
// Audio goes to the host as 16 kHz mono int16 PCM, base64 in the JSON-RPC
// call. Resampling happens once per utterance, not per frame.

import { SharedRpc, rpcExtract } from './rpc.js';
import { speechLanguage } from './speech-language.js';

/** What the host takes. */
export const TARGET_RATE = 16000;

/**
 * Detector tuning, in seconds unless named otherwise. Exported for tests.
 *
 *   preRoll     — audio kept from before speech was detected, so the first
 *                 syllable (quieter than the vowel that triggers) survives
 *   startAfter  — loud audio needed before it counts as speech; a click or
 *                 a cough shorter than this is not an utterance
 *   endAfter    — quiet needed to end an utterance. Long enough for a
 *                 breath mid-sentence, short enough not to feel slow
 *   minSpeech   — utterances shorter than this are dropped: Whisper turns
 *                 near-silence into "Thank you." more often than not
 *   maxSpeech   — cut here and carry on in a new utterance. Whisper's window
 *                 is 30 s; past it the host would truncate
 *   minLevel    — RMS below which nothing is speech, however quiet the room
 *   ratio       — speech is this many times the noise floor
 *   floorWindow — the noise floor is the quietest frame in this much recent
 *                 audio. Speech has gaps between words that reach the floor;
 *                 a fan or a hum has none, so a steady noise becomes the
 *                 floor instead of an utterance that never ends
 *   calibrate   — nothing counts as speech until this much audio has set a
 *                 floor
 */
export const DETECTOR = {
  preRoll: 0.35,
  startAfter: 0.12,
  endAfter: 0.8,
  minSpeech: 0.3,
  maxSpeech: 28,
  minLevel: 0.008,
  ratio: 3,
  floorWindow: 3,
  calibrate: 0.4,
};

/** How often to ask again while the host's model is still loading. */
const _LOADING_RETRY_MS = 1500;
/** Give up on one utterance after the model has loaded for this long. */
const _LOADING_GIVE_UP_MS = 15 * 60 * 1000;

function _rms(frame) {
  let sum = 0;
  for (let i = 0; i < frame.length; i += 1) sum += frame[i] * frame[i];
  return frame.length ? Math.sqrt(sum / frame.length) : 0;
}

/**
 * Finds utterances in a stream of audio frames by loudness against an
 * adaptive noise floor. Pure — no Web Audio — so it is testable with
 * synthetic frames.
 *
 * `push(frame)` returns the events it caused, in order:
 *   {type: 'speechstart'}
 *   {type: 'speechend'}
 *   {type: 'utterance', samples: Float32Array}  (at the input rate)
 */
export class UtteranceDetector {
  constructor(sampleRate, options = {}) {
    this.rate = sampleRate;
    this.opts = { ...DETECTOR, ...options };
    this.floor = 0;
    this._levels = [];
    this._levelSeconds = 0;
    this._heard = 0;
    this._pre = [];
    this._preLen = 0;
    this._frames = [];
    this._len = 0;
    this._speaking = false;
    this._loudRun = 0;
    this._quietRun = 0;
    this._voiced = 0;
  }

  get speaking() {
    return this._speaking;
  }

  _threshold() {
    return Math.max(this.opts.minLevel, this.floor * this.opts.ratio);
  }

  push(frame) {
    const events = [];
    const seconds = frame.length / this.rate;
    const level = _rms(frame);
    this._levels.push([level, seconds]);
    this._levelSeconds += seconds;
    while (this._levels.length > 1
        && this._levelSeconds - this._levels[0][1] >= this.opts.floorWindow) {
      this._levelSeconds -= this._levels.shift()[1];
    }
    let floor = Infinity;
    for (const [l] of this._levels) if (l < floor) floor = l;
    this.floor = floor;
    this._heard += seconds;
    const loud = this._heard > this.opts.calibrate && level > this._threshold();

    if (!this._speaking) {
      this._pre.push(frame);
      this._preLen += frame.length;
      const keep = this.opts.preRoll * this.rate;
      while (this._pre.length > 1 && this._preLen - this._pre[0].length >= keep) {
        this._preLen -= this._pre.shift().length;
      }
      this._loudRun = loud ? this._loudRun + seconds : 0;
      if (this._loudRun >= this.opts.startAfter) {
        this._speaking = true;
        this._frames = this._pre;
        this._len = this._preLen;
        this._pre = [];
        this._preLen = 0;
        this._quietRun = 0;
        this._voiced = this._loudRun;
        events.push({ type: 'speechstart' });
      }
      return events;
    }

    this._frames.push(frame);
    this._len += frame.length;
    if (loud) {
      this._quietRun = 0;
      this._voiced += seconds;
    } else {
      this._quietRun += seconds;
    }
    if (this._quietRun >= this.opts.endAfter) {
      events.push({ type: 'speechend' });
      const utterance = this._take();
      if (utterance) events.push(utterance);
    } else if (this._len / this.rate >= this.opts.maxSpeech) {
      // Still talking at the window's edge: send what there is and keep
      // listening as a fresh utterance, without a speechend in between.
      const utterance = this._take();
      if (utterance) events.push(utterance);
      this._speaking = true;
      this._voiced = 0;
    }
    return events;
  }

  /** End now: whatever is being spoken becomes an utterance. */
  flush() {
    if (!this._speaking) return [];
    return [{ type: 'speechend' }, ...[this._take()].filter(Boolean)];
  }

  _take() {
    const voiced = this._voiced;
    const samples = new Float32Array(this._len);
    let offset = 0;
    for (const f of this._frames) {
      samples.set(f, offset);
      offset += f.length;
    }
    this._frames = [];
    this._len = 0;
    this._speaking = false;
    this._loudRun = 0;
    this._quietRun = 0;
    this._voiced = 0;
    if (voiced < this.opts.minSpeech) return null;
    return { type: 'utterance', samples };
  }
}

/**
 * Resample to 16 kHz and encode as base64 little-endian int16.
 *
 * Box-filter decimation: each output sample averages the input samples it
 * covers, which is the low-pass that keeps a 48 kHz capture from aliasing
 * into the speech band. Speech recognition does not need better.
 */
export function encodeForWhisper(samples, sampleRate) {
  const ratio = sampleRate / TARGET_RATE;
  const outLen = Math.floor(samples.length / ratio);
  const pcm = new Int16Array(outLen);
  for (let i = 0; i < outLen; i += 1) {
    const from = i * ratio;
    const to = Math.min(samples.length, from + Math.max(1, ratio));
    let sum = 0;
    let n = 0;
    for (let j = Math.floor(from); j < to; j += 1) {
      sum += samples[j];
      n += 1;
    }
    const v = Math.max(-1, Math.min(1, n ? sum / n : 0));
    pcm[i] = v < 0 ? v * 0x8000 : v * 0x7fff;
  }
  const bytes = new Uint8Array(pcm.buffer);
  let binary = '';
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    binary += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
  }
  return btoa(binary);
}

/** The worklet: posts the microphone's samples in ~20 ms batches. */
const _WORKLET_SOURCE = `
class AicDictationTap extends AudioWorkletProcessor {
  constructor() { super(); this._buf = new Float32Array(1024); this._n = 0; }
  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (ch) {
      for (let i = 0; i < ch.length; i += 1) {
        this._buf[this._n++] = ch[i];
        if (this._n === this._buf.length) {
          this.port.postMessage(this._buf);
          this._buf = new Float32Array(1024);
          this._n = 0;
        }
      }
    }
    return true;
  }
}
registerProcessor('aic-dictation-tap', AicDictationTap);
`;

function _callTranscriber(method, ...args) {
  const call = SharedRpc.call;
  const fn = call && call[`Transcriber.${method}`];
  if (typeof fn !== 'function') {
    return Promise.reject(new Error('not connected to the AIC-DC server'));
  }
  return fn(...args).then(rpcExtract);
}

function _mediaErrorCode(err) {
  const name = err && err.name;
  if (name === 'NotAllowedError' || name === 'SecurityError') return 'not-allowed';
  return 'audio-capture';
}

export class WhisperRecognition {
  constructor() {
    // SpeechRecognition's settings. Accepted and ignored: this engine is
    // always continuous and final-only, and reads the speech language per
    // utterance (so a change lands on the next sentence).
    this.continuous = false;
    this.interimResults = false;
    this.lang = '';
    this.onaudiostart = null;
    this.onspeechstart = null;
    this.onspeechend = null;
    this.onresult = null;
    this.onerror = null;
    this.onend = null;
    /** Called with +1 when an utterance is sent, -1 when it is answered. */
    this.ontranscribing = null;
    /** Called with {model} while the host's model is loading. */
    this.onloading = null;

    this._capturing = false;
    this._stopped = false;
    this._ended = false;
    this._stream = null;
    this._ctx = null;
    this._nodes = [];
    this._detector = null;
    this._queue = Promise.resolve();
    this._inFlight = 0;
  }

  /** The component keeps onresult attached on stop() for this engine. */
  get deliversAfterStop() {
    return true;
  }

  start() {
    if (this._capturing || this._stopped) {
      throw new Error('WhisperRecognition already started');
    }
    this._capturing = true;
    // Overlaps the model load with the user starting to speak.
    _callTranscriber('prepare').then((state) => {
      if (state && state.loading && !this._stopped) this._loading(state);
    }, () => {});
    this._open().catch((err) => {
      if (this._stopped) return;
      this._fail(_mediaErrorCode(err), err && err.message);
    });
  }

  stop() {
    if (this._stopped) return;
    this._stopped = true;
    if (this._detector) {
      for (const ev of this._detector.flush()) this._handle(ev);
    }
    this._close();
    this._maybeEnd();
  }

  abort() {
    this.onresult = null;
    this.stop();
  }

  // -------------------------------------------------------------------
  // Capture
  // -------------------------------------------------------------------

  async _open() {
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        channelCount: 1,
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true,
      },
    });
    if (this._stopped) {
      for (const t of stream.getTracks()) t.stop();
      return;
    }
    this._stream = stream;
    for (const track of stream.getAudioTracks()) {
      // Unplugged, or revoked in the browser's site settings.
      track.onended = () => {
        if (!this._stopped) this._fail('audio-capture', 'the microphone went away');
      };
    }
    const Ctx = window.AudioContext || window.webkitAudioContext;
    const ctx = new Ctx();
    this._ctx = ctx;
    if (ctx.state === 'suspended' && ctx.resume) {
      try { await ctx.resume(); } catch { /* started by a click; fine */ }
    }
    this._detector = new UtteranceDetector(ctx.sampleRate);
    const source = ctx.createMediaStreamSource(stream);
    const onFrame = (frame) => {
      if (this._stopped || !this._detector) return;
      for (const ev of this._detector.push(frame)) this._handle(ev);
    };
    let tap = null;
    if (ctx.audioWorklet && typeof AudioWorkletNode !== 'undefined') {
      try {
        const url = URL.createObjectURL(
          new Blob([_WORKLET_SOURCE], { type: 'application/javascript' }),
        );
        await ctx.audioWorklet.addModule(url);
        URL.revokeObjectURL(url);
        tap = new AudioWorkletNode(ctx, 'aic-dictation-tap');
        tap.port.onmessage = (e) => onFrame(e.data);
      } catch (err) {
        console.warn('[speech] AudioWorklet unavailable, using ScriptProcessor', err);
        tap = null;
      }
    }
    if (!tap) {
      tap = ctx.createScriptProcessor(4096, 1, 1);
      tap.onaudioprocess = (e) => onFrame(new Float32Array(e.inputBuffer.getChannelData(0)));
    }
    if (this._stopped) {
      this._close();
      return;
    }
    source.connect(tap);
    // A ScriptProcessor only runs when connected to the output. It writes
    // silence there; a worklet's output is silent too.
    tap.connect(ctx.destination);
    this._nodes = [source, tap];
    if (this.onaudiostart) this.onaudiostart({});
  }

  _close() {
    for (const node of this._nodes) {
      try { node.disconnect(); } catch { /* already */ }
      if (node.port) node.port.onmessage = null;
      if ('onaudioprocess' in node) node.onaudioprocess = null;
    }
    this._nodes = [];
    if (this._stream) {
      for (const t of this._stream.getTracks()) {
        t.onended = null;
        t.stop();
      }
      this._stream = null;
    }
    if (this._ctx) {
      try { this._ctx.close(); } catch { /* closed */ }
      this._ctx = null;
    }
    this._detector = null;
  }

  _handle(ev) {
    if (ev.type === 'speechstart') {
      if (this.onspeechstart) this.onspeechstart({});
    } else if (ev.type === 'speechend') {
      if (this.onspeechend) this.onspeechend({});
    } else if (ev.type === 'utterance') {
      this._send(encodeForWhisper(ev.samples, this._detector.rate));
    }
  }

  // -------------------------------------------------------------------
  // Transcription
  // -------------------------------------------------------------------

  _send(audio) {
    this._inFlight += 1;
    if (this.ontranscribing) this.ontranscribing(1);
    // Chained so answers come back — and are inserted — in speaking order.
    this._queue = this._queue
      .then(() => this._transcribe(audio))
      .catch((err) => {
        this._fail('transcription', err && err.message);
      })
      .finally(() => {
        this._inFlight -= 1;
        if (this.ontranscribing) this.ontranscribing(-1);
        this._maybeEnd();
      });
  }

  async _transcribe(audio) {
    const deadline = Date.now() + _LOADING_GIVE_UP_MS;
    for (;;) {
      // Detached: the component cleared onresult (switched off without
      // keeping results, or removed). Nobody would read the text.
      if (!this.onresult) return;
      const reply = await _callTranscriber('transcribe', audio, speechLanguage() || null);
      if (reply && reply.loading) {
        this._loading(reply);
        if (Date.now() > deadline) throw new Error('Whisper did not finish loading');
        await new Promise((r) => setTimeout(r, _LOADING_RETRY_MS));
        continue;
      }
      if (!reply || reply.error) {
        throw new Error((reply && reply.error) || 'no answer from Whisper');
      }
      const text = typeof reply.text === 'string' ? reply.text.trim() : '';
      if (text && this.onresult) {
        const alternative = { transcript: text, confidence: 1 };
        const result = Object.assign([alternative], { isFinal: true });
        this.onresult({ resultIndex: 0, results: [result] });
      }
      return;
    }
  }

  _loading(state) {
    if (this._announcedLoading) return;
    this._announcedLoading = true;
    if (this.onloading) this.onloading({ model: state.model || '' });
  }

  _fail(code, message) {
    const onerror = this.onerror;
    if (!this._stopped) {
      this._stopped = true;
      this._close();
    }
    if (onerror) {
      this.onerror = null;
      onerror({ error: code, message: message || '' });
    }
    this._maybeEnd();
  }

  _maybeEnd() {
    if (this._ended || !this._stopped || this._inFlight > 0) return;
    this._ended = true;
    if (this.onend) this.onend({});
  }
}
