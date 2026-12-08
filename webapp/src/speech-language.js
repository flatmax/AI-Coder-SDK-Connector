// Speech language — which language dictation and read-aloud use, and
// where that answer came from.
//
// `specs5/5-webapp/speech.md` § Speech Language. Both features used to
// read `navigator.language` directly, which is the right default and the
// wrong *only* answer. It is a property of the browser, not of the person
// speaking, and the browser-side ways of changing it differ by platform —
// in Chrome it can follow the interface language, which follows the
// system locale. A user who wanted `en-AU` dictation found the browser
// reporting `en-GB` (2026-12-08), with nothing in the app saying so and
// nothing in the app able to change it.
//
// So the language is a per-browser choice stored in localStorage, falling
// back to `navigator.language` when none is made. Per-browser rather than
// in `app.json` because it is about the voice at the microphone: a
// collaborator on another machine has their own accent and their own
// browser, and a host's choice should not dictate theirs.
//
// Read at the point of use — each recognition cycle, each spoken
// sentence — rather than cached, so a change lands on the next utterance
// without anything having to be told.

/** localStorage key for the chosen language; absent means "the browser's". */
export const SPEECH_LANGUAGE_KEY = 'aic-dc-speech-language';

/**
 * Languages offered by the picker. Region tags rather than bare
 * languages, because for recognition the region *is* the accent model:
 * `en-AU` and `en-US` are different recognisers, and they spell
 * differently too ("colour" / "color").
 *
 * Not exhaustive — the recogniser accepts many more. The browser's own
 * language and the stored choice are always added to whatever this list
 * holds (`speechLanguageChoices`), so a tag missing here is still shown
 * when it is in force.
 */
export const SPEECH_LANGUAGES = [
  'en-AU', 'en-CA', 'en-GB', 'en-IE', 'en-IN', 'en-NZ', 'en-US', 'en-ZA',
  'de-DE', 'es-ES', 'es-MX', 'fr-CA', 'fr-FR', 'hi-IN', 'it-IT', 'ja-JP',
  'ko-KR', 'nl-NL', 'pl-PL', 'pt-BR', 'pt-PT', 'sv-SE', 'zh-CN', 'zh-TW',
];

/**
 * A tag in canonical form, or '' when it is not a well-formed BCP-47
 * tag. Guards the stored value: localStorage is editable from the
 * console, and a malformed tag handed to the recogniser fails as a
 * `language-not-supported` error mid-dictation rather than here.
 */
function _canonical(tag) {
  if (typeof tag !== 'string' || !tag.trim()) return '';
  try {
    return Intl.getCanonicalLocales(tag.trim())[0] || '';
  } catch {
    return '';
  }
}

/** The language the browser reports, or '' outside a browser. */
export function browserSpeechLanguage() {
  if (typeof navigator === 'undefined') return '';
  return _canonical(navigator.language);
}

/**
 * The language chosen in Settings, or '' when none is.
 *
 * '' for an unreadable store too: a browser that blocks localStorage
 * gets the browser's language, which is what it had before this
 * existed.
 */
export function speechLanguageOverride() {
  try {
    return _canonical(localStorage.getItem(SPEECH_LANGUAGE_KEY));
  } catch {
    return '';
  }
}

/**
 * Store a choice, or clear it with ''/null. Returns what is stored
 * afterwards, so a caller shows what is in force rather than what was
 * asked for — the two differ when storage is blocked or the tag is
 * malformed.
 */
export function setSpeechLanguageOverride(tag) {
  const value = _canonical(tag);
  try {
    if (value) localStorage.setItem(SPEECH_LANGUAGE_KEY, value);
    else localStorage.removeItem(SPEECH_LANGUAGE_KEY);
  } catch {
    // Blocked storage — the read below reports what actually holds.
  }
  return speechLanguageOverride();
}

/** The language speech should use now: the choice, else the browser's. */
export function speechLanguage() {
  return speechLanguageOverride() || browserSpeechLanguage();
}

/**
 * A tag's name for a reader, e.g. `Australian English`, or the tag
 * itself when the runtime cannot name it.
 */
export function speechLanguageName(tag) {
  if (!tag) return '';
  try {
    const names = new Intl.DisplayNames(undefined, { type: 'language' });
    return names.of(tag) || tag;
  } catch {
    return tag;
  }
}

/**
 * The picker's options, sorted by name: the offered list plus the
 * browser's language and the stored choice, so neither is ever in force
 * without being on the list.
 *
 * @returns {{value: string, label: string}[]}
 */
export function speechLanguageChoices() {
  const tags = new Set(SPEECH_LANGUAGES);
  const browser = browserSpeechLanguage();
  const chosen = speechLanguageOverride();
  if (browser) tags.add(browser);
  if (chosen) tags.add(chosen);
  return [...tags]
    .map((tag) => ({ value: tag, label: `${speechLanguageName(tag)} (${tag})` }))
    .sort((a, b) => a.label.localeCompare(b.label));
}
