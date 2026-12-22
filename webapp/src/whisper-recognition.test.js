// Tests for whisper-recognition.js and speech-engine.js — local Whisper
// dictation. jsdom has no microphone, Web Audio or server, so each is
// faked: getUserMedia hands back a fake stream, the AudioContext a fake
// ScriptProcessor the test pushes frames through, and SharedRpc a fake
// `Transcriber` whose answers the test controls.

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { SharedRpc } from './rpc.js';
import {
  ENGINE_BROWSER,
  ENGINE_WHISPER,
  SPEECH_ENGINE_KEY,
  WHISPER_LOAD_CHANGED,
  _resetWhisperLoadForTest,
  _setWhisperStatusForTest,
  describeWhisperLoad,
  dictationEngine,
  formatBytes,
  refreshWhisperStatus,
  setSpeechEngineChoice,
  speechEngineChoice,
  speechEngineEvents,
  speechEngineFallbackReason,
  watchWhisperLoad,
  whisperLoad,
  whisperLoadPercent,
  whisperStatus,
} from './speech-engine.js';
import {
  DETECTOR,
  TARGET_RATE,
  UtteranceDetector,
  WhisperRecognition,
  encodeForWhisper,
} from './whisper-recognition.js';
import './speech-to-text.js';

const RATE = 48000;
const FRAME = 960; // 20 ms at 48 kHz

function tone(level, n = FRAME) {
  const f = new Float32Array(n);
  for (let i = 0; i < n; i += 1) f[i] = (i % 2 ? 1 : -1) * level;
  return f;
}

function frames(detector, level, seconds) {
  const out = [];
  const count = Math.round((seconds * RATE) / FRAME);
  for (let i = 0; i < count; i += 1) out.push(...detector.push(tone(level)));
  return out;
}

/**
 * Speech-like audio: syllables with short dips between them, which is
 * what lets the floor tell a voice from a fan.
 */
function speech(detector, seconds) {
  const out = [];
  let t = 0;
  while (t < seconds - 1e-9) {
    out.push(...frames(detector, 0.1, 0.24));
    out.push(...frames(detector, 0.002, 0.06));
    t += 0.3;
  }
  return out;
}

function decodeB64(b64) {
  const bin = atob(b64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i += 1) bytes[i] = bin.charCodeAt(i);
  return new Int16Array(bytes.buffer);
}

// ---------------------------------------------------------------------------
// UtteranceDetector
// ---------------------------------------------------------------------------

describe('UtteranceDetector', () => {
  it('finds one utterance between silences', () => {
    const d = new UtteranceDetector(RATE);
    const quiet = frames(d, 0.001, 0.5);
    expect(quiet).toEqual([]);
    const spoken = speech(d, 1.2);
    expect(spoken.map((e) => e.type)).toEqual(['speechstart']);
    const tail = frames(d, 0.001, 1.0);
    expect(tail.map((e) => e.type)).toEqual(['speechend', 'utterance']);
    const { samples } = tail[1];
    // 1 s of speech, the pre-roll before it and the quiet that ended it.
    const seconds = samples.length / RATE;
    expect(seconds).toBeGreaterThan(1.0 + DETECTOR.endAfter);
    expect(seconds).toBeLessThan(1.2 + DETECTOR.endAfter + DETECTOR.preRoll + 0.1);
  });

  it('keeps the audio from just before speech was detected', () => {
    const d = new UtteranceDetector(RATE);
    frames(d, 0.001, 1.0);
    const evs = [...speech(d, 1.2), ...frames(d, 0.001, 1.0)];
    const { samples } = evs.find((e) => e.type === 'utterance');
    // The first sample is from the quiet pre-roll, not the speech.
    expect(Math.abs(samples[0])).toBeLessThan(0.01);
  });

  it('ignores a click shorter than the start threshold', () => {
    const d = new UtteranceDetector(RATE);
    frames(d, 0.001, 0.3);
    expect(frames(d, 0.2, 0.06)).toEqual([]);
    expect(frames(d, 0.001, 1.5)).toEqual([]);
  });

  it('a breath shorter than endAfter does not end the utterance', () => {
    const d = new UtteranceDetector(RATE);
    frames(d, 0.001, 0.5);
    speech(d, 0.6);
    expect(frames(d, 0.001, DETECTOR.endAfter / 2)).toEqual([]);
    expect(speech(d, 0.6)).toEqual([]);
    expect(frames(d, 0.001, 1.0).map((e) => e.type))
      .toEqual(['speechend', 'utterance']);
  });

  it('a steady background noise is the floor, not an utterance', () => {
    const d = new UtteranceDetector(RATE);
    // A fan at 0.02 RMS: well above minLevel, but constant.
    expect(frames(d, 0.02, 6)).toEqual([]);
    expect(d.speaking).toBe(false);
    // And speech over it is still heard.
    const evs = [];
    for (let i = 0; i < 4; i += 1) {
      evs.push(...frames(d, 0.15, 0.24), ...frames(d, 0.02, 0.06));
    }
    evs.push(...frames(d, 0.02, 1));
    expect(evs.map((e) => e.type)).toEqual(['speechstart', 'speechend', 'utterance']);
  });

  it('a noise that starts mid-utterance ends it within the floor window', () => {
    const d = new UtteranceDetector(RATE);
    frames(d, 0.001, 0.5);
    speech(d, 0.6);
    const evs = frames(d, 0.05, DETECTOR.floorWindow + 1);
    expect(evs.map((e) => e.type)).toEqual(['speechend', 'utterance']);
  });

  it('nothing is speech before the floor is calibrated', () => {
    const d = new UtteranceDetector(RATE);
    expect(frames(d, 0.1, DETECTOR.calibrate - 0.05)).toEqual([]);
  });

  it('cuts at maxSpeech and carries on', () => {
    const d = new UtteranceDetector(RATE, { maxSpeech: 2 });
    frames(d, 0.001, 0.5);
    const evs = speech(d, 5.1);
    const utterances = evs.filter((e) => e.type === 'utterance');
    expect(utterances.length).toBe(2);
    expect(evs.filter((e) => e.type === 'speechend')).toEqual([]);
    expect(d.speaking).toBe(true);
  });

  it('flush() ends speech in progress', () => {
    const d = new UtteranceDetector(RATE);
    frames(d, 0.001, 0.5);
    speech(d, 1.2);
    expect(d.flush().map((e) => e.type)).toEqual(['speechend', 'utterance']);
    expect(d.flush()).toEqual([]);
  });

  it('drops an utterance with too little speech in it', () => {
    const d = new UtteranceDetector(RATE, { minSpeech: 0.5 });
    frames(d, 0.001, 0.5);
    frames(d, 0.1, 0.2);
    expect(frames(d, 0.001, 1).map((e) => e.type)).toEqual(['speechend']);
  });
});

// ---------------------------------------------------------------------------
// encodeForWhisper
// ---------------------------------------------------------------------------

describe('encodeForWhisper', () => {
  it('resamples to 16 kHz int16', () => {
    const samples = new Float32Array(RATE).fill(0.5);
    const pcm = decodeB64(encodeForWhisper(samples, RATE));
    expect(pcm.length).toBe(TARGET_RATE);
    expect(Math.abs(pcm[100] - 16383)).toBeLessThanOrEqual(1);
  });

  it('clips and keeps sign', () => {
    const pcm = decodeB64(encodeForWhisper(new Float32Array([-2, 2]), TARGET_RATE));
    expect(Array.from(pcm)).toEqual([-32768, 32767]);
  });

  it('averages, so a tone above 8 kHz does not alias through', () => {
    // 24 kHz alternation at 48 kHz averages to silence.
    const pcm = decodeB64(encodeForWhisper(tone(0.5, 4800), RATE));
    // 3 input samples per output: +,-,+ averages to a third, then flips.
    expect(Math.max(...Array.from(pcm).map(Math.abs))).toBeLessThan(0.34 * 0x7fff);
  });

  it('handles a long utterance without a stack overflow', () => {
    const b64 = encodeForWhisper(new Float32Array(RATE * 28), RATE);
    expect(decodeB64(b64).length).toBe(TARGET_RATE * 28);
  });
});

// ---------------------------------------------------------------------------
// Fakes for the browser and the host
// ---------------------------------------------------------------------------

class FakeTrack {
  constructor() { this.stopped = false; this.onended = null; }
  stop() { this.stopped = true; }
}

class FakeStream {
  constructor() { this.tracks = [new FakeTrack()]; }
  getTracks() { return this.tracks; }
  getAudioTracks() { return this.tracks; }
}

let lastContext = null;

class FakeNode {
  constructor() { this.connected = []; }
  connect(n) { this.connected.push(n); }
  disconnect() { this.connected = []; }
}

class FakeContext {
  constructor() {
    this.sampleRate = RATE;
    this.state = 'running';
    this.closed = false;
    this.destination = new FakeNode();
    lastContext = this;
  }
  createMediaStreamSource(stream) {
    const n = new FakeNode();
    n.stream = stream;
    return n;
  }
  createScriptProcessor() {
    const n = new FakeNode();
    n.onaudioprocess = null;
    this.processor = n;
    return n;
  }
  close() { this.closed = true; }
  /** Syllables with dips, as `speech()` does for the detector. */
  speak(seconds) {
    for (let t = 0; t < seconds - 1e-9; t += 0.3) {
      this.feed(0.1, 0.24);
      this.feed(0.002, 0.06);
    }
  }

  /** Push `seconds` of audio at `level` through the processor. */
  feed(level, seconds) {
    const count = Math.round((seconds * RATE) / FRAME);
    for (let i = 0; i < count; i += 1) {
      const data = tone(level);
      this.processor.onaudioprocess?.({ inputBuffer: { getChannelData: () => data } });
    }
  }
}

let transcriber;
let streams;

function installBrowser({ deny = false } = {}) {
  streams = [];
  window.AudioContext = FakeContext;
  Object.defineProperty(navigator, 'mediaDevices', {
    configurable: true,
    value: {
      getUserMedia: vi.fn(async () => {
        if (deny) {
          const err = new Error('Permission denied');
          err.name = 'NotAllowedError';
          throw err;
        }
        const s = new FakeStream();
        streams.push(s);
        return s;
      }),
    },
  });
}

function installHost() {
  transcriber = {
    available: { available: true, model: 'large-v3-turbo', loaded: false, loading: false },
    replies: [],
    calls: [],
    prepare: vi.fn(async () => ({ prepare: { loading: true, model: 'large-v3-turbo' } })),
  };
  SharedRpc.set({
    'Transcriber.is_available': async () => ({ x: transcriber.available }),
    'Transcriber.prepare': transcriber.prepare,
    'Transcriber.transcribe': async (audio, lang) => {
      transcriber.calls.push({ audio, lang });
      const next = transcriber.replies.length
        ? transcriber.replies.shift()
        : { text: `utterance ${transcriber.calls.length}` };
      if (next instanceof Promise) return { x: await next };
      return { x: next };
    },
  });
}

async function flush() {
  for (let i = 0; i < 10; i += 1) await Promise.resolve();
  await new Promise((r) => setTimeout(r, 0));
}

function hooks(rec) {
  const log = [];
  rec.onaudiostart = () => log.push('audiostart');
  rec.onspeechstart = () => log.push('speechstart');
  rec.onspeechend = () => log.push('speechend');
  rec.onresult = (e) => log.push(`result:${e.results[0][0].transcript}`);
  rec.onerror = (e) => log.push(`error:${e.error}:${e.message}`);
  rec.onend = () => log.push('end');
  return log;
}

beforeEach(() => {
  lastContext = null;
  installBrowser();
  installHost();
});

afterEach(() => {
  SharedRpc.set(null);
  delete window.AudioContext;
  delete navigator.mediaDevices;
  try { localStorage.removeItem(SPEECH_ENGINE_KEY); } catch { /* none */ }
  try { localStorage.removeItem('aic-dc-speech-language'); } catch { /* none */ }
  _setWhisperStatusForTest({ known: false });
  _resetWhisperLoadForTest();
  vi.restoreAllMocks();
  vi.useRealTimers();
});

/** Every WHISPER_LOAD_CHANGED detail from now until `stop()`. */
function recordLoads() {
  const details = [];
  const on = (e) => details.push(e.detail);
  speechEngineEvents.addEventListener(WHISPER_LOAD_CHANGED, on);
  details.stop = () => speechEngineEvents.removeEventListener(WHISPER_LOAD_CHANGED, on);
  return details;
}

const MODEL = 'large-v3-turbo';
const DOWNLOADING = {
  available: true, model: MODEL, loaded: false, loading: true,
  phase: 'downloading', downloaded: 400e6, download_total: 1600e6, elapsed: 12,
};

// ---------------------------------------------------------------------------
// WhisperRecognition
// ---------------------------------------------------------------------------

describe('WhisperRecognition', () => {
  it('opens the microphone, prepares the model and reports audio start', async () => {
    const rec = new WhisperRecognition();
    const log = hooks(rec);
    rec.start();
    await flush();
    expect(navigator.mediaDevices.getUserMedia).toHaveBeenCalledOnce();
    expect(transcriber.prepare).toHaveBeenCalledOnce();
    expect(log).toEqual(['audiostart']);
    rec.stop();
  });

  it('sends each utterance and fires a final result', async () => {
    localStorage.setItem('aic-dc-speech-language', 'en-AU');
    const rec = new WhisperRecognition();
    const log = hooks(rec);
    rec.start();
    await flush();
    lastContext.speak(1.2);
    lastContext.feed(0.001, 1);
    await flush();
    expect(log).toEqual(['audiostart', 'speechstart', 'speechend', 'result:utterance 1']);
    expect(transcriber.calls[0].lang).toBe('en-AU');
    expect(decodeB64(transcriber.calls[0].audio).length).toBeGreaterThan(TARGET_RATE);
    rec.stop();
  });

  it('results are shaped like SpeechRecognition results', async () => {
    const rec = new WhisperRecognition();
    let event;
    rec.onresult = (e) => { event = e; };
    rec.start();
    await flush();
    lastContext.speak(1.2);
    lastContext.feed(0.001, 1);
    await flush();
    expect(event.results.length).toBe(1);
    expect(event.results[0].isFinal).toBe(true);
    expect(event.results[0][0].transcript).toBe('utterance 1');
    rec.stop();
  });

  it('keeps speaking order when the host answers out of order', async () => {
    let releaseFirst;
    transcriber.replies.push(new Promise((r) => { releaseFirst = () => r({ text: 'first' }); }));
    transcriber.replies.push({ text: 'second' });
    const rec = new WhisperRecognition();
    const log = hooks(rec);
    rec.start();
    await flush();
    for (let i = 0; i < 2; i += 1) {
      lastContext.speak(1.2);
      lastContext.feed(0.001, 1);
    }
    await flush();
    // The second is not even sent until the first is answered.
    expect(transcriber.calls.length).toBe(1);
    releaseFirst();
    await flush();
    await flush();
    expect(log.filter((l) => l.startsWith('result'))).toEqual(['result:first', 'result:second']);
    rec.stop();
  });

  it('stop() releases the microphone and sends the sentence in progress', async () => {
    const rec = new WhisperRecognition();
    const log = hooks(rec);
    rec.start();
    await flush();
    lastContext.speak(1.2);
    const ctx = lastContext;
    rec.stop();
    expect(streams[0].tracks[0].stopped).toBe(true);
    expect(ctx.closed).toBe(true);
    // onend waits for the answer, so the component sees the result first.
    expect(log).not.toContain('end');
    await flush();
    expect(log.slice(-2)).toEqual(['result:utterance 1', 'end']);
  });

  it('stop() with nothing in flight ends at once', async () => {
    const rec = new WhisperRecognition();
    const log = hooks(rec);
    rec.start();
    await flush();
    rec.stop();
    expect(log).toEqual(['audiostart', 'end']);
  });

  it('a stop before the microphone opens releases it when it does', async () => {
    const rec = new WhisperRecognition();
    hooks(rec);
    rec.start();
    rec.stop();
    await flush();
    expect(streams[0].tracks[0].stopped).toBe(true);
    expect(lastContext).toBe(null);
  });

  it('a detached onresult drops queued work instead of sending it', async () => {
    const rec = new WhisperRecognition();
    hooks(rec);
    rec.start();
    await flush();
    lastContext.speak(1.2);
    rec.onresult = null;
    rec.stop();
    await flush();
    expect(transcriber.calls).toEqual([]);
  });

  it('denied microphone is not-allowed', async () => {
    installBrowser({ deny: true });
    const rec = new WhisperRecognition();
    const log = hooks(rec);
    rec.start();
    await flush();
    expect(log).toEqual(['error:not-allowed:Permission denied', 'end']);
  });

  it('a microphone that goes away is audio-capture', async () => {
    const rec = new WhisperRecognition();
    const log = hooks(rec);
    rec.start();
    await flush();
    streams[0].tracks[0].onended();
    expect(log).toContain('error:audio-capture:the microphone went away');
    expect(log.at(-1)).toBe('end');
  });

  it('a host error is a transcription error carrying the reason', async () => {
    transcriber.replies.push({ error: 'model not found' });
    const rec = new WhisperRecognition();
    const log = hooks(rec);
    rec.start();
    await flush();
    lastContext.speak(1.2);
    lastContext.feed(0.001, 1);
    await flush();
    expect(log).toContain('error:transcription:model not found');
    expect(log.at(-1)).toBe('end');
    expect(streams[0].tracks[0].stopped).toBe(true);
  });

  it('retries while the model loads, and has the load followed', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout'] });
    transcriber.replies.push({ loading: true, model: 'large-v3-turbo' });
    transcriber.replies.push({ loading: true, model: 'large-v3-turbo' });
    transcriber.replies.push({ text: 'late but here' });
    const rec = new WhisperRecognition();
    const log = hooks(rec);
    const loads = recordLoads();
    const pending = [];
    rec.ontranscribing = (d) => pending.push(d);
    rec.start();
    for (let i = 0; i < 10; i += 1) await Promise.resolve();
    await vi.advanceTimersByTimeAsync(0);
    lastContext.speak(1.2);
    lastContext.feed(0.001, 1);
    await vi.advanceTimersByTimeAsync(5000);
    expect(log).toContain('result:late but here');
    expect(transcriber.calls.length).toBe(3);
    // prepare's answer started the watch; the host's is_available, which
    // here never says loading, ended it.
    expect(loads[0].load.model).toBe('large-v3-turbo');
    expect(loads.at(-1).load).toBe(null);
    expect(whisperLoad()).toBe(null);
    expect(pending).toEqual([1, -1]);
    loads.stop();
    rec.stop();
  });
});

// ---------------------------------------------------------------------------
// Whisper load progress (speech-engine.js)
// ---------------------------------------------------------------------------

describe('Whisper load progress', () => {
  it('follows a load once a second until the host says it is ready', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout'] });
    const loads = recordLoads();
    transcriber.available = DOWNLOADING;
    watchWhisperLoad({ loading: true, phase: 'starting', model: MODEL });
    expect(loads.map((d) => d.load.phase)).toEqual(['starting']);
    watchWhisperLoad({ loading: true, phase: 'starting', model: MODEL });
    await vi.advanceTimersByTimeAsync(1000);
    expect(loads.map((d) => d.load.phase)).toEqual(['starting', 'starting', 'downloading']);
    expect(whisperLoad().downloaded).toBe(400e6);
    transcriber.available = { available: true, model: MODEL, loaded: true, loading: false };
    await vi.advanceTimersByTimeAsync(1000);
    expect(loads.at(-1)).toEqual({ load: null, ready: true, error: '' });
    expect(whisperLoad()).toBe(null);
    await vi.advanceTimersByTimeAsync(5000);
    expect(loads.length).toBe(4); // one poll at a time, and none after the end
    loads.stop();
  });

  it('a failed load ends with the host\'s reason', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout'] });
    const loads = recordLoads();
    transcriber.available = {
      available: true, model: MODEL, loaded: false, loading: false,
      error: 'RuntimeError: model not found',
    };
    watchWhisperLoad(DOWNLOADING);
    await vi.advanceTimersByTimeAsync(1000);
    expect(loads.at(-1)).toEqual({
      load: null, ready: false, error: 'RuntimeError: model not found',
    });
    loads.stop();
  });

  it('a dropped connection ends it without an outcome', () => {
    const loads = recordLoads();
    watchWhisperLoad(DOWNLOADING);
    SharedRpc.set(null);
    expect(loads.at(-1)).toEqual({ load: null, ready: false, error: '' });
    expect(whisperLoad()).toBe(null);
    loads.stop();
  });

  it('a page loaded during a load picks it up', async () => {
    transcriber.available = DOWNLOADING;
    await refreshWhisperStatus();
    expect(whisperLoad()).toMatchObject({ phase: 'downloading', model: MODEL });
  });

  it('ignores an answer that is not loading', () => {
    watchWhisperLoad({ loading: false, loaded: true });
    watchWhisperLoad(null);
    expect(whisperLoad()).toBe(null);
  });

  it('formats sizes in decimal units', () => {
    expect(formatBytes(0)).toBe('0 B');
    expect(formatBytes(512)).toBe('512 B');
    expect(formatBytes(462110)).toBe('462 KB');
    expect(formatBytes(78203619)).toBe('78 MB');
    expect(formatBytes(1617884929)).toBe('1.6 GB');
  });

  it('a percentage only while downloading a known size, and never 100', () => {
    expect(whisperLoadPercent(DOWNLOADING)).toBe(25);
    expect(whisperLoadPercent({ ...DOWNLOADING, downloaded: 1600e6 })).toBe(99);
    expect(whisperLoadPercent({ ...DOWNLOADING, download_total: 0 })).toBe(null);
    expect(whisperLoadPercent({ ...DOWNLOADING, phase: 'loading' })).toBe(null);
    expect(whisperLoadPercent(null)).toBe(null);
  });

  it('describes each phase', () => {
    expect(describeWhisperLoad(DOWNLOADING)).toBe(
      'Downloading the Whisper model (large-v3-turbo), first use only: '
      + '400 MB of 1.6 GB (25%).',
    );
    expect(describeWhisperLoad({ ...DOWNLOADING, download_total: 0 })).toBe(
      'Downloading the Whisper model (large-v3-turbo), first use only — 12 s so far.',
    );
    expect(describeWhisperLoad({ model: MODEL, phase: 'loading', elapsed: 81.4 })).toBe(
      'Loading the Whisper model (large-v3-turbo) into memory — 81 s so far.',
    );
    expect(describeWhisperLoad({ model: MODEL, loading: true })).toBe(
      'Starting Whisper (large-v3-turbo).',
    );
    expect(describeWhisperLoad(null)).toBe('');
  });
});

// ---------------------------------------------------------------------------
// speech-engine.js
// ---------------------------------------------------------------------------

describe('dictation engine', () => {
  it('defaults to Whisper and stores a choice', () => {
    expect(speechEngineChoice()).toBe(ENGINE_WHISPER);
    expect(setSpeechEngineChoice(ENGINE_BROWSER)).toBe(ENGINE_BROWSER);
    expect(speechEngineChoice()).toBe(ENGINE_BROWSER);
    localStorage.setItem(SPEECH_ENGINE_KEY, 'nonsense');
    expect(speechEngineChoice()).toBe(ENGINE_WHISPER);
  });

  it('asks the host whether Whisper is available', async () => {
    await refreshWhisperStatus();
    expect(whisperStatus()).toMatchObject({ known: true, available: true, model: 'large-v3-turbo' });
    transcriber.available = { available: false, reason: 'faster-whisper is not installed' };
    await refreshWhisperStatus();
    expect(whisperStatus()).toMatchObject({ known: true, available: false });
  });

  it('an old host without the service is unknown, not an error', async () => {
    SharedRpc.set({});
    await refreshWhisperStatus();
    expect(whisperStatus().known).toBe(false);
  });

  it('uses Whisper when chosen and usable', () => {
    _setWhisperStatusForTest({ known: true, available: true });
    expect(dictationEngine()).toBe(ENGINE_WHISPER);
    expect(speechEngineFallbackReason()).toBe('');
  });

  it('falls back to the browser when the host has no Whisper', () => {
    window.SpeechRecognition = class {};
    try {
      _setWhisperStatusForTest({ known: true, available: false, reason: 'not installed' });
      expect(dictationEngine()).toBe(ENGINE_BROWSER);
      expect(speechEngineFallbackReason()).toBe('not installed');
    } finally {
      delete window.SpeechRecognition;
    }
  });

  it('falls back to the browser when the page cannot record', () => {
    window.SpeechRecognition = class {};
    try {
      delete navigator.mediaDevices;
      _setWhisperStatusForTest({ known: true, available: true });
      expect(dictationEngine()).toBe(ENGINE_BROWSER);
      expect(speechEngineFallbackReason()).toMatch(/localhost or https/);
    } finally {
      delete window.SpeechRecognition;
    }
  });

  it('uses Whisper when the browser is chosen but has no recogniser', () => {
    setSpeechEngineChoice(ENGINE_BROWSER);
    _setWhisperStatusForTest({ known: true, available: true });
    expect(dictationEngine()).toBe(ENGINE_WHISPER);
  });

  it('is null when neither can run', () => {
    _setWhisperStatusForTest({ known: true, available: false });
    expect(dictationEngine()).toBe(null);
  });
});

// ---------------------------------------------------------------------------
// <aic-speech-to-text> on Whisper
// ---------------------------------------------------------------------------

describe('SpeechToText on Whisper', () => {
  let el;

  beforeEach(() => {
    vi.spyOn(document, 'hasFocus').mockImplementation(() => true);
  });

  afterEach(() => {
    if (el && el.isConnected) el.remove();
    el = null;
  });

  async function mount() {
    // installHost's rpc-ready already asked; let that answer land first
    // so a test's own status is the last word.
    await flush();
    el = document.createElement('aic-speech-to-text');
    document.body.appendChild(el);
    await el.updateComplete;
    return el;
  }

  it('is hidden until the host says Whisper is available', async () => {
    await mount();
    _setWhisperStatusForTest({ known: false });
    expect(el.hidden).toBe(true);
    _setWhisperStatusForTest({ known: true, available: false });
    expect(el.hidden).toBe(true);
    _setWhisperStatusForTest({ known: true, available: true });
    expect(el.hidden).toBe(false);
    await el.updateComplete;
    expect(el.shadowRoot.querySelector('button').title).toMatch(/Whisper/);
  });

  it('dictates through Whisper and inserts the text', async () => {
    _setWhisperStatusForTest({ known: true, available: true });
    await mount();
    const texts = [];
    el.addEventListener('transcript', (e) => texts.push(e.detail.text));
    el.toggle();
    await flush();
    expect(el._recognition).toBeInstanceOf(WhisperRecognition);
    lastContext.speak(1.2);
    lastContext.feed(0.001, 1);
    await flush();
    expect(texts).toEqual(['utterance 1']);
    el.toggle();
  });

  it('switching off right after speaking still delivers the sentence', async () => {
    _setWhisperStatusForTest({ known: true, available: true });
    await mount();
    const texts = [];
    el.addEventListener('transcript', (e) => texts.push(e.detail.text));
    el.toggle();
    await flush();
    lastContext.speak(1.2);
    el.toggle();
    expect(el.active).toBe(false);
    expect(streams[0].tracks[0].stopped).toBe(true);
    await flush();
    expect(texts).toEqual(['utterance 1']);
  });

  it('losing focus releases the microphone and keeps the sentence', async () => {
    _setWhisperStatusForTest({ known: true, available: true });
    await mount();
    const texts = [];
    el.addEventListener('transcript', (e) => texts.push(e.detail.text));
    el.toggle();
    await flush();
    lastContext.speak(1.2);
    window.dispatchEvent(new Event('blur'));
    expect(el._state).toBe('standby');
    expect(streams[0].tracks[0].stopped).toBe(true);
    await flush();
    expect(texts).toEqual(['utterance 1']);
    window.dispatchEvent(new Event('focus'));
    await flush();
    expect(streams.length).toBe(2);
    el.toggle();
  });

  it('shows transcribing on the LED while an answer is pending', async () => {
    let release;
    transcriber.replies.push(new Promise((r) => { release = () => r({ text: 'x' }); }));
    _setWhisperStatusForTest({ known: true, available: true });
    await mount();
    el.toggle();
    await flush();
    lastContext.speak(1.2);
    lastContext.feed(0.001, 1);
    await flush();
    await el.updateComplete;
    expect(el.shadowRoot.querySelector('.led').classList.contains('transcribing')).toBe(true);
    release();
    await flush();
    await el.updateComplete;
    expect(el.shadowRoot.querySelector('.led').classList.contains('transcribing')).toBe(false);
    el.toggle();
  });

  it('shows a download on the button, says so once, then that it is ready', async () => {
    _setWhisperStatusForTest({ known: true, available: true });
    await mount();
    vi.useFakeTimers({ toFake: ['setTimeout'] });
    transcriber.prepare.mockResolvedValue({ x: DOWNLOADING });
    transcriber.available = DOWNLOADING;
    const notices = [];
    el.addEventListener('dictation-notice', (e) => notices.push(e.detail.message));
    const button = el.shadowRoot.querySelector('button');
    const label = () => button.querySelector('.load-label')?.textContent ?? null;
    const step = async (ms) => {
      await vi.advanceTimersByTimeAsync(ms);
      await el.updateComplete;
    };

    el.toggle();
    await step(0);
    expect(label()).toBe('25%');
    expect(button.querySelector('.load-bar').style.width).toBe('25%');
    expect(button.title).toMatch(/400 MB of 1\.6 GB \(25%\)\. What you say meanwhile/);
    expect(button.getAttribute('aria-label')).toMatch(/400 MB of 1\.6 GB/);

    transcriber.available = { ...DOWNLOADING, downloaded: 800e6 };
    await step(1000);
    expect(label()).toBe('50%');
    expect(notices.length).toBe(1);
    expect(notices[0]).toMatch(/Downloading the Whisper model \(large-v3-turbo\)/);

    transcriber.available = {
      available: true, model: MODEL, loaded: false, loading: true,
      phase: 'loading', elapsed: 80,
    };
    await step(1000);
    expect(label()).toBe('loading…');
    expect(button.querySelector('.load-bar').classList.contains('indeterminate')).toBe(true);
    expect(button.title).toMatch(/into memory — 80 s so far/);

    transcriber.available = { available: true, model: MODEL, loaded: true, loading: false };
    await step(1000);
    expect(label()).toBe(null);
    expect(button.querySelector('.load-bar')).toBe(null);
    expect(button.title).not.toMatch(/memory/);
    expect(notices).toEqual([notices[0], 'Whisper is ready.']);
    expect(el.active).toBe(true);
    el.toggle();
  });

  it('a model already on disk loads without a notice', async () => {
    _setWhisperStatusForTest({ known: true, available: true });
    await mount();
    vi.useFakeTimers({ toFake: ['setTimeout'] });
    transcriber.prepare.mockResolvedValue({
      x: { available: true, model: MODEL, loading: true, phase: 'loading', elapsed: 1 },
    });
    transcriber.available = { available: true, model: MODEL, loaded: true, loading: false };
    const notices = [];
    el.addEventListener('dictation-notice', (e) => notices.push(e.detail.message));
    el.toggle();
    await vi.advanceTimersByTimeAsync(0);
    await el.updateComplete;
    expect(el.shadowRoot.querySelector('.load-label').textContent).toBe('loading…');
    await vi.advanceTimersByTimeAsync(1000);
    await el.updateComplete;
    expect(el.shadowRoot.querySelector('.load-label')).toBe(null);
    expect(notices).toEqual([]);
    el.toggle();
  });

  it('shows a load while switched off, without telling anyone', async () => {
    _setWhisperStatusForTest({ known: true, available: true });
    await mount();
    const notices = [];
    el.addEventListener('dictation-notice', (e) => notices.push(e.detail.message));
    watchWhisperLoad(DOWNLOADING);
    await el.updateComplete;
    const button = el.shadowRoot.querySelector('button');
    expect(button.querySelector('.load-label').textContent).toBe('25%');
    expect(button.title).not.toMatch(/What you say meanwhile/);
    expect(notices).toEqual([]);
  });

  it('a model that fails to load stops dictation and says why', async () => {
    _setWhisperStatusForTest({ known: true, available: true });
    await mount();
    vi.useFakeTimers({ toFake: ['setTimeout'] });
    transcriber.prepare.mockResolvedValue({ x: DOWNLOADING });
    transcriber.available = {
      available: true, model: MODEL, loaded: false, loading: false,
      error: 'RuntimeError: model not found',
    };
    const errors = [];
    el.addEventListener('recognition-error', (e) => errors.push(e.detail));
    el.toggle();
    await vi.advanceTimersByTimeAsync(0);
    expect(el.active).toBe(true);
    await vi.advanceTimersByTimeAsync(1000);
    expect(errors).toEqual([
      { error: 'whisper-load', message: 'RuntimeError: model not found' },
    ]);
    expect(el.active).toBe(false);
    expect(el._state).toBe('inactive');
    expect(streams[0].tracks[0].stopped).toBe(true);
  });

  it('a host error stops dictation and reports the reason', async () => {
    transcriber.replies.push({ error: 'model not found' });
    _setWhisperStatusForTest({ known: true, available: true });
    await mount();
    const errors = [];
    el.addEventListener('recognition-error', (e) => errors.push(e.detail));
    el.toggle();
    await flush();
    lastContext.speak(1.2);
    lastContext.feed(0.001, 1);
    await flush();
    expect(errors).toEqual([{ error: 'transcription', message: 'model not found' }]);
    expect(el.active).toBe(false);
  });

  it('changing the engine moves a running dictation onto it', async () => {
    class FakeBrowserRec {
      start() {}
      stop() {}
    }
    window.SpeechRecognition = FakeBrowserRec;
    try {
      _setWhisperStatusForTest({ known: true, available: true });
      await mount();
      el.toggle();
      await flush();
      expect(el._recognition).toBeInstanceOf(WhisperRecognition);
      setSpeechEngineChoice(ENGINE_BROWSER);
      expect(el._recognition).toBeInstanceOf(FakeBrowserRec);
      expect(streams[0].tracks[0].stopped).toBe(true);
      el.toggle();
    } finally {
      delete window.SpeechRecognition;
    }
  });
});
