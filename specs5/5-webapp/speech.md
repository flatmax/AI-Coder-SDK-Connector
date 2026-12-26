# Speech

Two independent speech features:

- **Dictation (speech → text)** — continuous voice transcription into the chat textarea, by local Whisper on the AIC-DC host (the default) or the browser's Web Speech recogniser (§ Dictation Engine).
- **Read Aloud (text → speech)** — reading any message's text back to the user through the browser's speech synthesis, with a floating transport for play/pause, speed, and position.

The two are unrelated at runtime (one captures audio, the other synthesises it) but share a support philosophy: detect capability, hide the affordance when unsupported, never block text-only operation.

---

# Dictation (Speech to Text)

Continuous voice dictation. A single toggle button starts and stops auto-transcribing mode. Transcribed text is inserted at the current cursor position in the chat textarea with automatic space separators, preserving any existing input.

## Dictation Engine

**Built 2026-12-22.** Two recognisers behind the one mic button, chosen per browser in the Settings tab
([`settings.md` § Dictation Engine](settings.md#dictation-engine)):

| Engine | Where the audio goes | Needs |
|---|---|---|
| **Whisper** (default) | The machine serving AIC⚡DC, and nowhere else | The `[whisper]` extra on the host; a page allowed `getUserMedia` (localhost or https) |
| **Browser** | The browser vendor's cloud recogniser — Microsoft's for Edge, Google's for Chrome | A browser with `SpeechRecognition` (Chromium-based) |

Why it exists: the user did not want their dictation streamed to Microsoft's online service, which is what
the Web Speech API does in Edge. Whisper keeps the audio on their own machine and is also the more
accurate of the two on technical vocabulary.

- **The choice is a preference; the engine in use is resolved.** `dictationEngine()` answers with the
  chosen engine when it can run here, else the other, else none (mic hidden). Settings states both the
  choice and what is in use, and why they differ when they do
- **Per browser, in localStorage** (`aic-dc-speech-engine`), for the same reason as the speech
  language: it is about the person at the microphone. A collaborator on plain http over the LAN cannot
  record (`getUserMedia` needs a secure context) and gets the browser engine whatever they choose
- **Whisper's availability is asked of the host** (`Transcriber.is_available`) on every RPC connect. Until
  it answers, Whisper does not count as available — so the mic may appear a moment after the page
- **A change applies at once**, including to a dictation already running: it moves onto the new engine
  keeping anything already spoken
- **Both engines are driven by the same component and lifecycle.** `WhisperRecognition` is shaped like
  `SpeechRecognition`, so focus, standby, errors and cleanup below hold for either, with the differences
  listed in § Whisper

## Whisper

**Built 2026-12-22.** `webapp/src/whisper-recognition.js` in the browser; `src/aic_dc/transcriber.py`
(the `Transcriber` RPC service), `src/aic_dc/whisper_worker.py` and `src/aic_dc/whisper_cpp.py` on the
host.

### In the browser

- **The page records and segments.** Whisper transcribes finished clips; it does not stream. The page
  opens the microphone (`getUserMedia`, with echo cancellation, noise suppression and auto gain), taps it
  with an AudioWorklet (ScriptProcessor where there is none), and finds utterances by loudness
- **Utterance detection** (`UtteranceDetector`): a 20 ms frame is speech when its RMS is over three times
  the noise floor and over an absolute minimum. **The noise floor is the quietest frame of the last 3 s**:
  speech has gaps between words that reach it, a fan or hum has none, so steady noise becomes the floor
  rather than an utterance that never ends. 120 ms of speech starts an utterance, with 350 ms of pre-roll
  kept so the first syllable survives; 800 ms of quiet ends it; under 300 ms of speech is dropped
  (Whisper turns near-silence into "Thank you."); at 28 s it is cut and continued, since Whisper's window
  is 30 s. Nothing counts as speech in the first 400 ms, while the floor is set
- **Continuous.** One instance runs until stopped, firing a result per utterance; it never ends a cycle
  itself, so the component's restart loop is idle. Restarting per utterance would reopen the microphone
  each time and lose what is said meanwhile
- **Sent as 16 kHz mono int16 PCM**, base64, one `Transcriber.transcribe(audio, language)` call per
  utterance — box-filter resampled once per utterance, not per frame
- **In speaking order.** Utterances are transcribed one at a time, so text lands in the order it was said
- **The language** is the speech language read per utterance, region dropped (`en-AU` → `en`): Whisper
  has no accent models. An unknown language is left to Whisper's detection
- **Results arrive after the speech** — about 1–3 s for a sentence. While any are pending the LED pulses
  blue (§ LED States), because a silent gap reads as lost words
- **Switching off keeps the last sentence.** The browser engine drops the utterance in progress when the
  toggle goes off; Whisper's results are by nature late, so the component keeps `onresult` attached
  (`deliversAfterStop`) and the sentence just finished still lands
- **Standby releases the microphone** — the browser's recording indicator goes out — and sends the
  utterance in progress. Resuming reopens it
- **A model still loading** answers `loading`, and the page asks again every 1.5 s with the same audio,
  for up to 15 minutes. What is said during a first download is late, not lost. The load itself is shown
  on the 🎤 button (§ Model load progress)

### On the host

- **An optional extra**: `pip install "aic-dc[whisper]"` (faster-whisper, which pulls CTranslate2 and
  PyAV, not torch). Without it `is_available` says so and the browser engine is used. The probe is
  `find_spec`, so the server never imports it
- **The model loads on first use**, never at startup — `Transcriber.prepare` is called when dictation
  is switched on, so the load overlaps the user starting to speak. `large-v3-turbo` (the default) is
  ~1.6 GB downloaded once to the Hugging Face cache, then ~3 s to load
- **In a worker process**, `python -m aic_dc.whisper_worker`, one JSON object per line over its
  stdin/stdout. Why: `main.py` pins the BLAS and OpenMP thread counts to 1 before anything loads (the
  KeyBERT/OpenBLAS segfault fix), and **`MKL_NUM_THREADS=1` is the one that hurts**: CTranslate2 does its
  matrix maths in Intel MKL, which obeys that variable and ignores `cpu_threads`. `OMP_NUM_THREADS=1` alone
  does no harm, because CTranslate2 sets its own OpenMP count from `cpu_threads`. Measured 2026-12-24,
  Intel Core Ultra X7 358H (16 cores, no hyperthreading), quiet machine, `large-v3-turbo` int8, an 11 s
  clip, 8 threads, after the model had loaded: 3.4–4.98 s with no limits; 4.56–4.89 s with only
  `OMP_NUM_THREADS=1`; 13.2–15.3 s with only `MKL_NUM_THREADS=1`; 13.2–14.9 s with all five, as the server
  sets them. Through the service, with Whisper's VAD trimming the clip, about 3.0 s (2026-12-22). The
  2026-12-22 version of this section blamed `OMP_NUM_THREADS`; that run had inherited the MKL limit too.
  The worker is started without any of the limits and with `OMP_NUM_THREADS` set to half the cores (8
  beat 16 on that part, 2026-12-22). The
  same boundary keeps the model's memory out of the server and a native crash out of the editor; a dead
  worker is restarted by the next request
- **Never waits past the browser's patience.** The browser abandons an RPC call at 75 s. A
  `transcribe` call waits up to 45 s for a loading model and then answers `{loading: true}`; one
  transcription over 60 s presumes the worker wedged, kills it, and reports an error
- **Each utterance stands alone** (`condition_on_previous_text=False`, which is what stops Whisper
  repeating a phrase forever), and a clip that is only noise is dropped before either engine sees it
  (§ The noise gate). faster-whisper also trims silence out of the clip (`vad_filter=True`); whisper.cpp
  is sent it whole
- **Utterances over 60 s are refused**, checked on the encoded length before anything is decoded
- **Not localhost-gated.** Transcribing changes nothing in the repo, and a participant's dictation costs
  the host no more than their chat messages do
- **Exits with the server**: on stdin closing, however the server died, and killed outright by the
  shutdown handler, which leaves through `os._exit`
- **Configured in `app.json`'s `speech` section**, per install because it describes the host's hardware:
  `whisper_model` (`large-v3-turbo`), `whisper_device` (`auto`), `whisper_compute_type` (`int8`),
  `whisper_cpu_threads` (`0` = half the CPUs), `whisper_beam_size` (`5`). Read when the worker starts, so
  a change needs a restart of AIC⚡DC

### Which engine runs it

**Built 2026-12-24.** faster-whisper's PyPI wheel uses NVIDIA GPUs and no others, so an AMD or Intel GPU
sat idle while eight CPU threads worked. With `whisper_device: auto` the worker takes the first of these
that is there, before downloading anything, because the two engines take different model files:

1. **faster-whisper on CUDA**, when CTranslate2 counts an NVIDIA GPU. That machine also needs cuBLAS 12 and
   cuDNN 9
2. **whisper.cpp on Vulkan**, when `whisper-server` is on `PATH` and lists a GPU. Linux only. On Ubuntu
   26.04: `apt install whisper.cpp libggml0-backend-vulkan`
3. **faster-whisper on the CPU**, also when whisper.cpp does not publish the model (the `distil-*` ones) or
   will not start

`cpu`, `cuda` and `vulkan` ask for one of them by name; `vulkan` is an error, not a fallback, when it
cannot be had. `whisper_compute_type` is faster-whisper's only. The log line at the end of a load, and
`is_available`'s `running_on`, say what was chosen.

Measured 2026-12-24, Ryzen AI 7 350 with a Radeon 860M, `large-v3-turbo`, beam 5, model loaded:

| Engine | 11 s clip | 3.5 s clip | CPU time, 11 s clip |
|---|---|---|---|
| faster-whisper, CPU int8, 8 threads | 4.5 s | 4.3 s | 33 s |
| whisper.cpp 1.8.3, Vulkan | 1.5 s | 1.3 s | 0.6 s |

Same text from both. A q8_0 model was no faster. Not naming a language costs another second.

- **`whisper-server`, not Python bindings**, whose published wheels have no Vulkan. It listens on loopback,
  on a free port, under a random path, so a web page cannot reach its `/load`
- **It cannot outlive the worker.** The worker is killed outright at shutdown, so the kernel is asked to
  kill the server with it (`PR_SET_PDEATHSIG`, the reason for Linux only). A server that dies by itself is
  restarted once by the next clip

**Not tried:** an NVIDIA or Intel GPU on either path.

### The noise gate

**Rebuilt 2026-12-26**, after the user reported words typed from background noise. Whisper answers noise with
words, and the browser's detector only measures loudness, so a knock or a kettle reaches the host as an
utterance.

- **The rule** (`transcriber.has_speech`, for both engines): Silero, already inside faster-whisper, must be at
  least 0.5 sure of speech for at least 0.12 s of the clip, in one stretch or several
- **A gate, never an edit.** The clip then goes on whole or not at all, so it cannot cut a word's start
- **An answer with no letter or digit in it is dropped**: "." was Whisper's commonest answer to noise
- **Both are logged** ("no speech heard in a … clip"), so a dictation that goes missing can be traced

**What it replaced.** whisper.cpp's gate opened for a single 32 ms frame at 0.2, chosen 2026-12-24 because 0.5
rejected 12–26% of 0.3–0.8 s pieces of speech. The rule above does not do that on clips cut by the page's
own detector, which carry 350 ms before the word and 800 ms after it. faster-whisper's own filter was one frame
at 0.5.

Measured 2026-12-26 on clips cut by `UtteranceDetector`: household noise from ESC-50, sentences from
LibriSpeech, single words from Speech Commands. Share of clips let through:

| Clips | One frame at 0.2 | One frame at 0.5 | 0.12 s at 0.5 |
|---|---|---|---|
| Room noise (engines, rain, knocks, typing…), 185 | 26.5% | 6.5% | 1.6% |
| Body noise (coughs, sneezes, snores, breath, sips), 62 | 67.7% | 32.3% | 22.6% |
| Sentences and phrases, clean, soft and noisy, 388 | 100% | 100% | 100% |
| Single words, 216 | 99.1% | 99.1% | 98.6% |
| Single words, very quiet, 55 | 96.4% | 96.4% | 92.7% |

With whisper.cpp, 91 of the 247 noises typed something before and 17 do now, 15 of them body noises.

- **Whisper's own confidence is no use here.** With `large-v3-turbo` the median average log probability was
  −0.18 for words typed from noise and −0.25 for real short phrases, so it was slightly surer of the noise.
  `no_speech_prob` was near zero for every noise
- **No list of phrases to drop.** "Thank you." is also something people say
- **Noise after speech is harmless**: 5 s of loud noise joined to 12 sentences added no words
- **What still gets through**: a voiced cough or sneeze is a voice to Silero, and may be typed ("Cough.")
- **Not measured**: a real microphone, whose noise suppression and auto gain the browser applies first

### Model load progress

**Built 2026-12-22.** A first load downloads ~1.6 GB and then loads it. The only sign of either was a
toast that cleared after 3 s, and the user waited about a minute and a half without knowing why (that
day, `model.bin` took ~90 s to arrive).

- **The worker downloads, then loads**, as separate steps. It fetches the model through faster-whisper's
  own `download_model` (same repository, files and cache) and hands `WhisperModel` the directory, so each
  half of the wait has a name. It sends `{"event": "progress", "phase": "downloading", "done", "total"}` in
  bytes, at most twice a second, then `{"event": "progress", "phase": "loading"}`
- **The bytes come from huggingface_hub's progress bars.** The worker swaps faster-whisper's
  `disabled_tqdm` global for a tqdm subclass that reports instead of drawing. The hub (1.x, with hf_xet)
  keeps two byte bars:
  - bytes written to disk, which move only as each file finishes but carry the exact total;
  - bytes off the network, which move steadily.

  The count is the larger of the two, measured against the disk total, and both bars are read live. While
  the count equals the total nothing is sent. That happens at the start, before the large file has added
  its size, and at the end, when `loading` follows. A faster-whisper or hub that does not work this way
  downloads as before, without the bytes
- **`is_available` carries the phase** while a load runs: `phase` (`starting` | `downloading` |
  `loading`) and `elapsed` seconds, plus `downloaded` and `download_total` while downloading
- **The page follows it once a second, for the whole page** (`speech-engine.js`,
  `WHISPER_LOAD_CHANGED`), until the host stops saying `loading`. It starts from:
  - the first `loading` answer, to `prepare` or `transcribe`;
  - the status check on connect, when a load is already running (the page was reloaded mid-download, or
    another browser started the load)
- **The 🎤 button shows it** whenever Whisper is the engine in use, with dictation on or off:
  - a label beside the mic: the percentage while downloading, otherwise `starting…` or `loading…`;
  - a thin blue bar along the bottom of the button, sized to the download, or sliding while the size is
    unknown;
  - the same in words in the tooltip and accessible name ("Downloading the Whisper model
    (large-v3-turbo), first use only: 640 MB of 1.6 GB (40%).").
- **Toasts are for a download only, and only for someone dictating.** One appears when the download
  starts, pointing at the button, and "Whisper is ready." appears when the load finishes. A model already
  on disk loads in seconds, so the label is enough
- **A load that fails while dictating stops dictation** and reports the host's reason ("Whisper could not
  start: …"). Before, the button kept listening and the error appeared only after the next sentence

### What it does not do

- **Two windows with emulated focus both transcribe.** Microphones are shared, so nothing like the Web
  Speech `aborted` hand-over happens (§ Yielding the microphone); two visible windows that both believe
  they have focus (chrome-devtools-mcp) both hear the user. Visibility still separates tabs of one window
- **No interim text.** Words appear per utterance, after it ends
- **Loudness, not a voice model, finds utterances.** Loud non-speech (music, a TV) starts utterances;
  the host's noise gate discards those without a voice in them. A TV's voice is a voice
- **Not measured with a real microphone in this build** — the pipeline was verified end to end with a
  recorded clip through the real server and the page's RPC connection, and the capture path against fakes

## Component Role

A dedicated component rendered inside the chat input area. Hosted by the chat panel, which owns the interaction lifecycle and wires transcript events into the textarea.

## Auto-Transcribe Mode

### On

1. Start a speech recognition session
2. On utterance end — auto-restart after a short delay so dictation feels continuous
3. Each utterance dispatches a transcript custom event with the recognized text
4. Continues until the user clicks the button again; pauses in standby while the window does not have focus, is hidden, or has yielded the microphone to another window (§ Focus)

### Off

- Recognition session is stopped cleanly

### Configuration

- Continuous flag set to false (the auto-restart loop provides the continuous feel)
- Interim results disabled — only final transcripts are emitted
- Language is the speech language (§ Speech Language below), read afresh for every recognition cycle — so a change made while dictation runs lands on the next utterance (for Whisper, read per utterance)

Why not use the API's native continuous mode — it produces inconsistent silence handling across browsers; the explicit auto-restart loop gives more predictable behavior and lets the component detect speech boundaries reliably.

## LED States

A small indicator on the toggle button reflects recognition state:

| State | Class | Appearance |
|---|---|---|
| Inactive | (none) | Default muted |
| Listening | Listening | Pulsing accent color (waiting for speech) |
| Speaking | Speaking | Solid accent color (speech detected) |
| Standby | Standby | Hollow amber ring, and the button's red glow gives way to a dashed amber border (on, but not listening — whatever the reason, § Focus) |
| Transcribing | Transcribing | Fast blue pulse — Whisper only: an utterance is with the host and its text has not come back. Shown over listening and inactive, not over speaking or standby |

The listening and speaking transitions are driven by the recognition API's audio-start, speech-start, and speech-end events; standby is § Focus.

While Whisper's model loads, the button also shows a progress label and bar beside the LED (§ Model load progress).

## Focus

**Built 2026-12-10.** **Dictation captures only while the window has focus.** Speech meant for another
application, a call, or someone in the room never lands in the message box.

- **Losing focus stops capture at once** and puts the toggle in standby: still on, not listening, and it
  looks it (§ LED States). Any pending restart is cancelled
- **Words already spoken still arrive.** Capture ends with `stop()`, not `abort()`: the browser stops
  listening but still returns a result for the audio it has, so a sentence finished just before switching
  windows is not lost. Nothing else from that cycle reaches the component — no LED change, no restart
- **Regaining focus resumes** with a fresh cycle
- **A hidden tab is treated as unfocused.** `visibilitychange` to hidden pauses like a blur and becoming
  visible again resumes, so switching tabs within one browser window hands the microphone over even when
  focus is emulated (§ Yielding the microphone)
- **Focus and visibility are checked at every start**, not only on the window events: turning dictation
  on without focus (possible only through a programmatic `toggle()`, since a click focuses the window
  first) waits in standby, and a cycle that ends without focus, or hidden, does not restart. That second
  check catches a blur that arrives after the cycle already ended
- **Focus moving into the HTML preview counts as leaving.** The preview is an iframe, a separate document;
  once focus is inside it, the app gets no event when focus then leaves the browser window, so staying on
  would mean listening on with nothing to say when to stop. Clicking back into the app resumes

Clicking the mic button in standby turns dictation off: the click first focuses the window (or, with
focus emulated, its pointer-down counts as input), which resumes, and then toggles. The tooltip says so.

**Several app instances.** With real focus only one window has it, so with dictation on in several
instances only the focused one listens, and switching windows hands the microphone over. No messages pass
between them — each instance serves on its own port, so each is its own origin, and `BroadcastChannel`,
Web Locks and `localStorage` events would not cross. The same holds across different browsers, which
share no microphone session at all.

**What it replaced.** The 2026-12-08 rule was "focus claims the microphone; losing focus does not release
it", so that dictation kept running while the user read a terminal or a PDF. It was replaced 2026-12-10 at
the user's request: an unfocused window must not capture. The rule before that — treating `aborted` as
an ordinary cycle boundary — had two windows abort each other every cycle (67 aborts each in about 20
seconds, measured in Chrome 158 with two windows on different ports). The 2026-12-10 rule relied on "a
window without focus never restarts" to stop that recurring; focus emulation brought it back, and since
2026-12-18 an aborted window does not restart at all (§ Yielding the microphone).

What it does not do:

- Dictating while reading another application no longer works — come back to the window to be heard
- A word still being spoken at the moment of the switch may be cut off; `stop()` keeps what was captured,
  not what comes after
- Not measured in a real browser: whether Chrome's microphone permission prompt blurs the page. If it
  does, the first activation lands in standby and resumes on the first click back into the app

### Yielding the microphone

**Built 2026-12-18.** **A window whose recognition is aborted gives the microphone up**: it goes to
standby and does not restart. Chrome runs one recognition at a time and aborts the running one when
another page starts, so `aborted` means another window took the microphone. The yielded window resumes
only when it is used again — a real focus event, becoming visible, or a `pointerdown` or `keydown` in it
(captured on `window`, so input inside any shadow root counts). The abort raises no error.

Why focus alone was not enough: **focus can be emulated**, and on this user's machine it routinely is.
`chrome-devtools-mcp` is configured at user scope with `--autoConnect`, so every Claude session of every
app instance attaches to the user's real Chrome, and from 1.16.0 (and still in 1.17.0) any page tool —
`evaluate_script`, `select_page`, a snapshot — calls `page.emulateFocusedPage(true)` on the tab it
touches ("Background pages need emulated focus for multi-agent workflows"). From then on, for as long as
that session stays attached, the tab reports `document.hasFocus() === true` and never receives a blur.
Two such tabs with dictation on each restarted after every utterance, each start aborting the other —
the battle the user reported on 2026-12-18 between two windows and between two tabs of one window.
Measured that day: four app tabs on ports 18999, 19000, 19001 and 19002 all reported `hasFocus()` true
and `visible` at once, with four `chrome-devtools-mcp` servers running. Caveat on that measurement: the
probe was itself an `evaluate_script`, which turns emulation on before it runs, so it proves the
mechanism rather than the state of those tabs before the probe.

Visibility is not emulated, so a background tab still knows it is one — which is why § Focus also checks
it.

The wrong belief it replaced: "`aborted` means another session took the microphone; the restart decides
by focus" — sound with real focus, where only the focused window restarts, and a loop when every window
believes it is focused.

What it does not do:

- **With focus emulated, looking at a window does not move the microphone.** Nothing tells an emulated
  window that the user has arrived until they click or type in it; until then the window they left keeps
  listening and keeps the transcript. Pointer movement is deliberately not a signal — a cursor passing
  over a window on its way elsewhere would take the microphone
- **A hand-over can land the wrong way round.** If window A starts during the 150 ms gap between window
  B's cycles, B has no recognition to abort, restarts (its emulated focus says yes) and aborts A. A
  click or keypress in A takes it back
- **Clicking the mic button in a yielded window turns dictation off**, as for any standby (§ Focus):
  pointer-down resumes, then the click toggles. Click the message box instead to take the microphone back
- Chrome aborting a recognition for a reason other than another page starting would also land in
  standby. None is known; if one exists it shows as standby, not as silent loss of dictation

## Event Flow

```
Speech component → transcript event { text }
    → Chat panel receives event
    → Insert at cursor position in textarea
    → Add space separators if needed (before/after)
    → Reposition cursor after inserted text
    → Auto-resize the textarea
    → Run URL detection on the updated text
```

### Cursor Insertion Rules

- Insert at the current caret position, not appended to the end
- If the character before insertion is non-whitespace, prepend a space
- If the character after insertion is non-whitespace, append a space
- After insertion, move the caret to the end of the inserted text so subsequent dictation continues naturally

### Preserving User Input

- Existing input in the textarea is never overwritten
- The user can type or paste in between utterances without losing content
- Multiple utterances accumulate in the textarea until the user sends

## Error Handling

- Recognition error — stop the session, dispatch an error event, revert LED to inactive. Whisper's errors carry the host's reason (`detail.message`), which the toast appends
- Component disconnect — stop the recognition session cleanly to release the microphone
- Persistent errors (network, permission denied) do not auto-retry; user must toggle again

## Browser Compatibility

- Web Speech recognition is available only in Chromium-based browsers; Whisper works in any browser that can record (Firefox included) when the host has it
- If neither engine can run (§ Dictation Engine), hide the toggle button
- No fallback beyond the two engines — text entry works as normal without dictation

## Interaction with Chat Input

- Toggle button placed in the chat input area (typically near other input controls)
- Clicking the button while recognition is active immediately stops it — no delay
- Clicking while inactive starts it
- No keyboard shortcut — microphone control should be an explicit user action

## Privacy and Microphone Access

- First activation prompts the browser's microphone permission dialog (browser handles this, not the component)
- Permission state is browser-managed; component reacts to permission-denied as a recognition error
- With the browser engine, the application records nothing — the recognition API captures the audio and sends it to the browser vendor's service
- With Whisper, the page records each utterance and sends it to the AIC-DC host only; nothing is written to disk and nothing leaves that machine (apart from the one-time model download from Hugging Face)

---

# Read Aloud (Text to Speech)

Reads a message's text back to the user via the browser's speech synthesis API. Every message card carries a speaker button; activating it starts playback and surfaces a small floating transport that offers play/pause, a speed control, and per-sentence position. Closing the transport or clicking the active speaker stops playback.

## Why Sentence-by-Sentence Playback

The browser's synthesis API speaks one block of text and offers no transport beyond pause/resume — **no seek**, and the speaking rate is **frozen** the moment an utterance begins. It also truncates very long utterances in some engines.

To deliver position control, live speed changes, and reliable long-message playback, a message is **split into sentences** and spoken one segment at a time. This makes a sentence the natural unit for all three capabilities:

- **Position** — prev / next / jump-to map onto "re-speak from sentence N". Free scrubbing within a sentence is out of scope; the sentence is the seek granularity.
- **Live speed** — changing the rate re-speaks the *current* sentence at the new rate; the remaining queue inherits it. The slider feels live despite the frozen-rate limitation.
- **Reliable length** — short per-sentence utterances stay well under engine truncation limits.

### Sentence Segmentation

- Whitespace is collapsed first so the source's hard-wrapped newlines don't create false boundaries
- Segments break on sentence terminators (`.`, `!`, `?`, `…`), keeping any trailing closing quote or bracket with its sentence
- A trailing run with no terminator is still a segment
- A segment longer than a length ceiling is sub-split — first at clause boundaries (comma, semicolon, colon, dash), then by packing whole words — so no single utterance risks truncation and no word is ever split mid-token
- Text with no terminators at all is a single segment

The concrete terminator set, length ceiling, and sub-split rules are in the reference twin.

## The Speaker Button

- One per message card, in the same hover-revealed toolbar as copy and insert (see [chat.md § Message Action Buttons](chat.md#message-action-buttons))
- Shown only when synthesis is supported; hidden entirely otherwise
- Idle shows a "read" glyph; the message whose playback is active shows a "stop" glyph
- Clicking an idle speaker starts reading that message; clicking the active speaker stops playback
- Because synthesis is a single global queue, starting a read on any message interrupts whatever was playing
- Reflects shared playback state (see § State Model) rather than tracking playback itself, so the correct button lights regardless of where playback was started or stopped

### Text Resolution (What Gets Read)

When a read starts, the text is resolved in priority order:

1. **Selection within the card** — if the user has a non-empty text selection inside this message, only the selection is read
2. **Rendered prose** — otherwise the rendered, markdown-stripped text the user actually sees (excludes raw markdown syntax, edit-block code, and agent-card chrome)
3. **Raw content** — a fallback when no rendered DOM is available

Selection-scoped reading depends on shadow-DOM selection APIs that only some browsers expose; where unavailable, it degrades gracefully to reading the whole message. The button always works; selection-only reading is an enhancement.

## The Player (Sequencing Engine)

A single shared transport owns playback. It is module-scoped, not per-component, mirroring the single global synthesis queue — only one thing reads at a time across the whole app. It holds the segment list, the current index, the play/pause status, and the speaking rate, and exposes imperative controls: play, toggle (play/pause), pause, resume, next, prev, seek(index), setRate, stop.

### Transport Semantics

- **play(text)** — splits the text, starts from the first sentence, replacing any current playback
- **next / prev** — move one sentence; while playing, re-speak immediately at the new position; `next` past the last sentence stops playback; `prev` clamps at the first
- **seek(index)** — jump to an absolute sentence, clamped into range
- **setRate** — clamp into the allowed range; while playing, re-speak the current sentence at the new rate; while paused, apply on resume
- **pause / resume** — pause suspends the current utterance in place; resume continues it from the exact word *unless* the position or rate changed while paused, in which case the current sentence is re-spoken fresh
- **stop** — cancel synthesis and return to idle

### Natural Advancement and Stale Callbacks

When a sentence finishes naturally, the player advances to the next and speaks it; finishing the last sentence stops playback. Each utterance carries a monotonic token; a late end/error callback from an utterance that was interrupted (e.g. by next/seek/rate-change) is ignored when its token no longer matches the active one, so an interrupted sentence can never advance the queue. A synthesis error on the active sentence stops playback cleanly.

## State Model

The player emits a state-change event on every transition. The published state carries: whether playback is active, the status (idle / playing / paused), the current sentence index, the total sentence count, the current rate, a human-readable label, and an opaque **owner key** identifying who initiated playback.

Two consumers listen, neither holding a direct player reference:

- **The floating transport** reflects the state into its controls and visibility.
- **The chat panel** mirrors the owner key onto its per-message speaker toggle: when playback is active and the owner key matches a message index, that card's speaker shows the stop state; otherwise every speaker shows idle. The chat panel does not set this state directly when a read starts — it derives it from the event, which is what keeps the toggle correct when playback is stopped from the floating transport or ends on its own.

The owner key is the message index, supplied by the chat panel when it starts a read.

## Floating Transport (Controls Overlay)

A small floating panel, rendered at viewport scope as a sibling overlay (alongside the other progress overlays — see [shell.md](shell.md)), not inside the chat panel — so it floats above the whole app and survives tab switches. It holds no playback state of its own; it reflects the player's state event and drives the player through its controls.

### Visibility

- Renders nothing while playback is idle
- Appears when playback becomes active, disappears when it returns to idle (queue finished, stopped, or errored)

### Contents

- A header with a drag grip, a label describing the source (role and position, e.g. "Assistant · #4"), and a close button that stops playback
- Transport row: previous-sentence, play/pause (shows pause while playing, play while paused), next-sentence, and a current/total sentence counter
- A speed slider spanning the allowed rate range with a live multiplier readout; changing it sets the player's rate
- A clickable sentence-position bar: the fill tracks progress through the sentences, and clicking anywhere seeks to the corresponding sentence

Previous is disabled at the first sentence; next is disabled at the last.

### Dragging and Position Persistence

- The panel is dragged by its header using pointer events
- On first appearance with no remembered position it defaults to the lower-right, clear of the other overlays
- Drag end clamps the panel fully within the viewport so it can never be lost off-screen
- The position is persisted (localStorage) and restored across sessions
- Drags that begin on the close button are ignored so closing never starts a drag

## Browser Compatibility

- Requires both the synthesis queue and the utterance constructor; when either is absent, the speaker button is hidden and read requests are no-ops (a one-time warning toast may inform the user)
- Synthesis language is the speech language (§ Speech Language), read per utterance — which under the player is per sentence — so the default voice fits the user's language
- No fallback when unsupported — messages remain fully readable on screen

## Lifecycle and Cleanup

- Stopping playback (close button, active-speaker click, or queue end) returns the player to idle, which hides the transport and clears every speaker toggle
- When the chat panel disconnects (tab close, navigation, teardown) it stops the player so synthesis doesn't continue reading into a torn-down UI, mirroring the dictation side's microphone release

---

# Speech Language

**Built 2026-12-08.** One language for both features, owned by `webapp/src/speech-language.js` and
chosen in the Settings tab ([`settings.md` § Speech Language](settings.md#speech-language)).

- **The stored choice, else `navigator.language`.** The choice is a BCP-47 tag in `localStorage`
  (`aic-dc-speech-language`); absent means "follow the browser", which is what both features did before
  the choice existed
- **The region is the accent.** For recognition `en-AU`, `en-GB` and `en-US` are different
  recognisers, not one English with a spelling preference — the region tag is the only accent control
  the Web Speech API has. They also spell differently in what they return
- **Per browser, not per install.** It is about the voice at the microphone. A collaborator on another
  machine has their own accent and their own browser, so the choice is never written to `app.json`.
  **In practice it is per port**, which is narrower than intended and still open:
  [`known-issues.md`](../known-issues.md), the speech language entry
- **Read at the point of use, never cached.** Each recognition cycle and each spoken sentence asks for
  it, so a change needs no notification to reach a dictation or a read already running
- **A malformed stored tag is ignored**, falling back to the browser's. localStorage is editable from
  the console, and a bad tag handed to the recogniser fails as `language-not-supported` mid-dictation
  rather than where it was set

Why it exists: `navigator.language` is the browser's answer, and the browser-side routes to changing it
are platform-dependent — Chrome can take it from its interface language, which follows the system
locale. A user who wanted Australian English dictation found Chrome reporting `en-GB`, with nothing on
screen saying so and nothing in the app able to change it. Whether reordering Chrome's preferred
languages would also have moved it was not measured; the choice here makes that question moot rather
than answering it.

---

## Invariants

### Dictation

- Recognition session is always stopped cleanly on component disconnect — no zombie microphone access
- LED state always reflects the actual recognition lifecycle (inactive / listening / speaking / standby)
- A window in standby never looks like one that is listening
- A window without focus never captures audio — dictation pauses in standby on blur and resumes on focus
- A hidden tab never captures audio, whatever focus reports
- A window whose recognition another window's start aborted never restarts on its own — only focus, becoming visible, or input in it resumes it
- Transcripts are always inserted at the cursor position, never appended unconditionally
- Space separators are added only when the adjacent text is non-whitespace — no duplicate spaces
- Existing textarea content is never overwritten by a transcript insertion
- The toggle button is hidden in browsers that do not support speech recognition
- Recognition errors always revert the LED to inactive state
- Auto-restart loop only continues while the user has the toggle on — stops immediately when toggled off, and pauses in standby
- Every recognition cycle uses the speech language as it is when the cycle starts — never a value captured when the toggle was pressed
- The engine in use is always one that can run here; a choice that cannot is shown as not in use, with the reason
- Whisper results are inserted in speaking order
- With Whisper, standby and off release the microphone; no window holds it while not listening
- A Whisper utterance spoken while the model loads is transcribed when it is ready, never silently dropped

### Read Aloud

- Only one message reads at a time — starting any read interrupts any read in progress (single global synthesis queue)
- The per-message speaker toggle is always derived from the shared player state, never set independently — so it stays correct whether playback starts from a speaker button, stops from the floating transport, or ends naturally
- The floating transport is visible if and only if playback is active; it returns to hidden whenever the player returns to idle
- The transport holds no playback state of its own — it is a pure reflection of, and remote control for, the shared player
- A sentence is never split mid-word; over-long sentences are sub-split but always at word boundaries or coarser
- A stale end/error callback from an interrupted utterance never advances or alters the queue
- The speaker button and read requests are inert in browsers without synthesis support
- The floating panel can never be dragged fully off-screen — its position is clamped into the viewport
- The player is stopped when the hosting chat panel disconnects — no synthesis reading into a torn-down UI
