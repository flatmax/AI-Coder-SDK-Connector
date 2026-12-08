// Tests for webapp/src/speech-language.js — the one answer to which
// language dictation and read-aloud use.

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  SPEECH_LANGUAGE_KEY,
  browserSpeechLanguage,
  setSpeechLanguageOverride,
  speechLanguage,
  speechLanguageChoices,
  speechLanguageName,
  speechLanguageOverride,
} from './speech-language.js';

/** Pin what the browser reports, for the length of one test. */
function stubBrowserLanguage(tag) {
  vi.spyOn(navigator, 'language', 'get').mockReturnValue(tag);
}

beforeEach(() => {
  localStorage.clear();
});

afterEach(() => {
  vi.restoreAllMocks();
  localStorage.clear();
});

describe('speechLanguage', () => {
  it('follows the browser when nothing is chosen', () => {
    stubBrowserLanguage('en-GB');
    expect(speechLanguageOverride()).toBe('');
    expect(speechLanguage()).toBe('en-GB');
  });

  it('prefers the stored choice over the browser', () => {
    stubBrowserLanguage('en-GB');
    localStorage.setItem(SPEECH_LANGUAGE_KEY, 'en-AU');
    expect(speechLanguage()).toBe('en-AU');
  });

  it('ignores a malformed stored tag rather than handing it to the recogniser', () => {
    stubBrowserLanguage('en-GB');
    localStorage.setItem(SPEECH_LANGUAGE_KEY, 'not a tag!');
    expect(speechLanguageOverride()).toBe('');
    expect(speechLanguage()).toBe('en-GB');
  });

  it('canonicalises case', () => {
    localStorage.setItem(SPEECH_LANGUAGE_KEY, 'en-au');
    expect(speechLanguageOverride()).toBe('en-AU');
  });

  it('falls back to the browser when localStorage throws', () => {
    stubBrowserLanguage('en-GB');
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('blocked');
    });
    expect(speechLanguage()).toBe('en-GB');
  });

  it('is empty when the browser reports nothing', () => {
    stubBrowserLanguage('');
    expect(browserSpeechLanguage()).toBe('');
    expect(speechLanguage()).toBe('');
  });
});

describe('setSpeechLanguageOverride', () => {
  it('stores a choice and returns it', () => {
    expect(setSpeechLanguageOverride('en-AU')).toBe('en-AU');
    expect(localStorage.getItem(SPEECH_LANGUAGE_KEY)).toBe('en-AU');
  });

  it('clears the choice for an empty value', () => {
    setSpeechLanguageOverride('en-AU');
    expect(setSpeechLanguageOverride('')).toBe('');
    expect(localStorage.getItem(SPEECH_LANGUAGE_KEY)).toBeNull();
  });

  it('reports what is stored, not what was asked, when storage is blocked', () => {
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('blocked');
    });
    expect(setSpeechLanguageOverride('en-AU')).toBe('');
  });
});

describe('speechLanguageChoices', () => {
  it('offers Australian English', () => {
    const values = speechLanguageChoices().map((o) => o.value);
    expect(values).toContain('en-AU');
  });

  it('includes the browser language even when the list does not', () => {
    stubBrowserLanguage('mi-NZ');
    expect(speechLanguageChoices().map((o) => o.value)).toContain('mi-NZ');
  });

  it('includes a stored choice the list does not offer', () => {
    localStorage.setItem(SPEECH_LANGUAGE_KEY, 'cy-GB');
    expect(speechLanguageChoices().map((o) => o.value)).toContain('cy-GB');
  });

  it('lists each tag once', () => {
    stubBrowserLanguage('en-AU');
    localStorage.setItem(SPEECH_LANGUAGE_KEY, 'en-AU');
    const values = speechLanguageChoices().map((o) => o.value);
    expect(values.filter((v) => v === 'en-AU')).toHaveLength(1);
  });

  it('labels with the name and the tag', () => {
    const au = speechLanguageChoices().find((o) => o.value === 'en-AU');
    expect(au.label).toContain('(en-AU)');
    expect(au.label).toBe(`${speechLanguageName('en-AU')} (en-AU)`);
  });
});

describe('speechLanguageName', () => {
  it('names a tag', () => {
    // The exact wording is the runtime's; it is a name, not the tag.
    expect(speechLanguageName('en-AU')).toMatch(/English/);
  });

  it('is empty for no tag', () => {
    expect(speechLanguageName('')).toBe('');
  });
});
