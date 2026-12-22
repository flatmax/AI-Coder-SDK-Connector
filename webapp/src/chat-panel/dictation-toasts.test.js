// The chat panel's dictation toasts: errors with the host's reason, and
// the notice that Whisper's model is still loading.

import { describe, expect, it, vi } from 'vitest';

import { onDictationNotice, onRecognitionError } from './input.js';

function panel() {
  return { _emitToast: vi.fn() };
}

describe('dictation toasts', () => {
  it('maps a known code', () => {
    const p = panel();
    onRecognitionError(p, { detail: { error: 'not-allowed' } });
    expect(p._emitToast).toHaveBeenCalledWith('Microphone access denied', 'warning');
  });

  it("appends Whisper's reason", () => {
    const p = panel();
    onRecognitionError(p, {
      detail: { error: 'transcription', message: 'model not found' },
    });
    expect(p._emitToast).toHaveBeenCalledWith(
      'Whisper could not transcribe: model not found', 'warning',
    );
  });

  it('a notice is an info toast', () => {
    const p = panel();
    onDictationNotice(p, { detail: { message: 'Loading the Whisper model' } });
    expect(p._emitToast).toHaveBeenCalledWith('Loading the Whisper model', 'info');
    onDictationNotice(p, { detail: {} });
    expect(p._emitToast).toHaveBeenCalledOnce();
  });
});
