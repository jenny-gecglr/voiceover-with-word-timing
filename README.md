# voiceover-with-word-timing

<img src="assets/banner.jpg" alt="voiceover-with-word-timing" width="770">

**Turn a script into narration with word timestamps, and see the price before you pay it.**

*Python CLI and Claude Code skill*

Without `--run` the tool only prints a plan and a price. With `--run` it sends the script in chunks to the Inworld text to speech API, keeps every paid answer in a cache, and writes `joined.mp3`, `timestamps.json` and `subtitles.srt`.

```
$ python scripts/tts.py examples/script.txt
Voice: Dennis | model: inworld-tts-2 | format: MP3 | steering: off
Chunks: 1 (limit 1600 characters)
  001   341 ch new    Nobody warned you about this. The quiet part is wh...
Characters: 341 in total, 341 would be sent
Model                   on demand $       plan $   (prices as of 2026-11-13)
inworld-tts-2                0.0085       0.0068   <- selected
inworld-tts-2-flash          0.0051       0.0034
Estimated audio: about 0.3 minutes (1000 characters is about 1 minute)
Plan only. Nothing was sent. Add --run to generate.
```

**Needs:** Python 3 and ffmpeg (every format except WAV). Real narration needs an Inworld account and API key and costs money beyond the free allowance. faster-whisper only for `whisper_words.py`.

![License: MIT](https://img.shields.io/badge/License-MIT-green) ![Claude Code skill](https://img.shields.io/badge/Claude_Code-skill-582377) ![Python](https://img.shields.io/badge/language-Python-1F3026)

## Try it, no account needed

The plan above, made without a key and without sending anything:

```bash
git clone https://github.com/jenny-gecglr/voiceover-with-word-timing
cd voiceover-with-word-timing
python scripts/tts.py examples/script.txt
```

### The whole pipeline, free

In one terminal start the stand-in server (it beeps once per word instead of speaking):

```bash
python examples/stand_in_server.py --port 8765
```

In a second terminal:

```bash
python scripts/tts.py examples/script.txt --run --endpoint http://127.0.0.1:8765/tts --max-chars 160
```

```
STAND-IN endpoint http://127.0.0.1:8765/tts: no real speech, no cost.
Voice: Dennis | model: inworld-tts-2 | format: MP3 | steering: off
Chunks: 3 (limit 160 characters)
  001   112 ch new    Nobody warned you about this. The quiet part is wh...
  002   128 ch new    A habit does not announce itself. It arrives polit...
  003    97 ch new    So tonight we look at one small habit, slowly, and...
Characters: 337 in total, 337 would be sent
Model                   on demand $       plan $   (prices as of 2026-11-13)
inworld-tts-2                0.0084       0.0067   <- selected
inworld-tts-2-flash          0.0051       0.0034
Estimated audio: about 0.3 minutes (1000 characters is about 1 minute)
  chunk 001/003 (API)
  chunk 002/003 (API)
  chunk 003/003 (API)
Done: joined.mp3 | 63 words | 24.2 s -> out\script
```

`timestamps.json` looks like this, and `words` can feed a caption tool directly:

```json
{"words": [{"word": "Nobody", "start": 0.1, "end": 0.48, "chunk": 1}]}
```

### Real narration (needs an account, costs money)

Set the `INWORLD_API_KEY` environment variable to the key from your Inworld account, then:

```bash
python scripts/tts.py your_script.txt --run --max-usd 1.00
```

### Why the timing check matters

Here the word positions reported by the built-in Windows voice are compared with a speech-to-text run over the same audio:

```
$ python scripts/compare_timings.py examples/voice_reported.json examples/speech_to_text.json
words: first 63, second 63, matched 63 (100.0% of first)
start difference (second minus first): median -5.007 s, 95th percentile 8.794 s, largest 9.128 s
over 0.30 s: 61 word(s)
  'you' at 1.15 s is off by -0.41 s
  'about' at 1.30 s is off by -0.36 s
  ...
RESULT: CHECK BY EAR
```

The reported positions ran further ahead the longer the audio went, by 9 seconds at the end. The pauses in the waveform agree with the speech-to-text list. Captions built on the first list would have looked right only for the first word or two.

## Use it as a Claude Code skill

```bash
git clone https://github.com/jenny-gecglr/voiceover-with-word-timing ~/.claude/skills/voiceover-with-word-timing
```

Then ask: *"narrate this script"*. The skill shows the price and waits for your yes. See [SKILL.md](SKILL.md).

## Why this exists

Narration for a long video costs money with every request. Three things go wrong: you find out the price afterwards, one failed chunk makes you pay for all of them again, and the captions drift because nobody checked the timestamps. This tool plans first, caches every paid answer, joins the chunks into one timeline and lets you verify it.

## How it works

```mermaid
%%{init: {"theme":"base","themeVariables":{"fontFamily":"Georgia, serif","primaryColor":"#1F3026","primaryTextColor":"#C7B3A3","primaryBorderColor":"#8F8E66","lineColor":"#8F8E66","edgeLabelBackground":"#1F3026","tertiaryTextColor":"#C7B3A3"}}}%%
flowchart TD
    A["script.txt"]:::cBase --> B["tts.py: chunk at sentence ends"]:::cTool
    B --> C["Plan and price"]:::cOut
    C --> D{"Spend it?"}:::cGate
    D -->|"yes: --run"| E["One request per chunk<br/>answers cached"]:::cTool
    E --> F["joined.mp3<br/>timestamps.json<br/>subtitles.srt"]:::cOut
    F --> G{"Sounds right?"}:::cGate
    classDef cBase fill:#1F3026,stroke:#8F8E66,color:#C7B3A3,stroke-width:1.5px
    classDef cGate fill:#582377,stroke:#A3787B,color:#E6D9CC,stroke-width:1.5px
    classDef cTool fill:#C7B3A3,stroke:#8F8E66,color:#1D0C15,stroke-width:1.5px
    classDef cOut fill:#77732C,stroke:#C7B3A3,color:#F2E8DD,stroke-width:1.5px
```

The optional second opinion:

```mermaid
%%{init: {"theme":"base","themeVariables":{"fontFamily":"Georgia, serif","primaryColor":"#1F3026","primaryTextColor":"#C7B3A3","primaryBorderColor":"#8F8E66","lineColor":"#8F8E66","edgeLabelBackground":"#1F3026","tertiaryTextColor":"#C7B3A3"}}}%%
flowchart LR
    A["joined.mp3"]:::cBase --> B["whisper_words.py"]:::cTool
    T["timestamps.json"]:::cBase --> C["compare_timings.py"]:::cTool
    B --> C
    C --> D["OK, or CHECK BY EAR"]:::cOut
    classDef cBase fill:#1F3026,stroke:#8F8E66,color:#C7B3A3,stroke-width:1.5px
    classDef cTool fill:#C7B3A3,stroke:#8F8E66,color:#1D0C15,stroke-width:1.5px
    classDef cOut fill:#77732C,stroke:#C7B3A3,color:#F2E8DD,stroke-width:1.5px
```

- Chunks end on sentences and prefer to keep paragraphs together (1600 characters by default, 2000 at most, counted as the API counts them).
- Delivery tags such as `[say calmly]` last until changed, so the active tag is repeated at the start of each chunk.
- Each chunk's word times are shifted by the measured length of the audio before it.
- A rate limit or server error is retried up to three times; other errors stop at once.

## Alternative voice: Google AI Studio

Use this when the user prefers a Google voice or has no Inworld key. It is done by hand in the browser, so no key is ever passed to a script.

1. **Split.** Run the plan (`tts.py script.txt`, free) and use its chunk list as the list of parts to narrate, one part per request.
2. **Generate in Google AI Studio.** The user opens Google AI Studio, picks its speech generation tool and a voice, pastes one part, listens and downloads the audio. Check the page for its current limits and price and tell the user; never quote a price from memory.
3. **Collect.** Save the parts as `part-001.wav`, `part-002.wav` and so on in one folder, all in the same format. Join them: write a `list.txt` with one `file 'part-001.wav'` line per part, then `ffmpeg -f concat -safe 0 -i list.txt -c copy joined.wav`.
4. **Word timings.** Google's page gives no word times, so transcribe the joined file against the script:
   ```bash
   python scripts/whisper_words.py joined.wav --output timings --script script.txt
   ```
   This writes `whisper_words.json` and `whisper.srt`. Read the similarity figure in the report; if it is low, say so and stop.
5. **Approval gate: ears**, as in the steps above (names and unusual terms).

## Options

`scripts/tts.py`:

| Option | Default | What it does |
|---|---|---|
| `--run` | off | call the API; without it you get the plan only |
| `--max-usd` | none | refuse if the on-demand estimate is higher |
| `--output` | `out/<script name>` | output folder; a filled folder is never overwritten |
| `--cache` | `.tts-cache` | paid answers are kept here and reused |
| `--config`, `--preset` | none | named settings, see [examples/config.json](examples/config.json) |
| `--voice-id`, `--model`, `--language` | Dennis, inworld-tts-2, en-US | voice settings |
| `--speaking-rate` | service default | slower or faster |
| `--format` | MP3 | MP3, WAV, LINEAR16, FLAC, OGG_OPUS |
| `--steering` / `--no-steering` | off | keep delivery tags (inworld-tts-2 only) |
| `--max-chars` | 1600 | chunk size |
| `--pause` | 0.5 | seconds between requests |
| `--endpoint` | official | only a local stand-in is accepted instead |

`scripts/compare_timings.py first second`: `--max-shift` (0.30 s), `--min-match` (0.97).

`scripts/whisper_words.py audio --output DIR`: `--script`, `--model` (small.en), `--language`, `--beam`, `--no-vad`, `--min-similarity`.

## What makes it different

- **Nothing is paid without your yes.** A plan is the default, `--max-usd` sets a hard ceiling, and only chunks that are not in the cache are priced.
- **Paid audio is kept.** A rerun after a crash or a small edit sends only the chunks that changed.
- **The key stays put.** It is read from the environment, never sent to a stand-in server or another host, and redirects are not followed.
- **Timestamps are checked, not trusted.**
- **Testable without an account**, through the stand-in server.

## How it compares

| | The provider's website | The provider's SDK or a short script | voiceover-with-word-timing |
|---|---|---|---|
| Trying voices by ear | best | fair | basic |
| Price before sending | varies | you write it | yes, with a ceiling |
| Long scripts, one timeline | varies | you write it | yes |
| Several providers | no | some libraries do | Inworld in the script; Google AI Studio by hand |
| Streaming playback | yes or no by product | often | no |

If you need several providers or live streaming, use a library built for that.

## Requirements

| Tool | Needed for | How to get it |
|---|---|---|
| Python 3 (developed and run with 3.12) | everything | python.org |
| ffmpeg | every format except WAV; `whisper_words.py` | ffmpeg.org |
| Inworld account and API key | real narration (paid beyond the free allowance) | inworld.ai |
| faster-whisper | `whisper_words.py` only | `pip install faster-whisper` |

## Test it yourself

```bash
python scripts/selftest.py
```

```
SELFTEST OK 21/21
```

It starts its own server on 127.0.0.1, needs no key and spends nothing.

## FAQ

**Are the prices current?** No promise. They were read on inworld.ai/pricing on 2026-11-13. Check them, and override them in your config under `prices`.

**Will the bill match the estimate?** The estimate counts the characters sent. The service's own billing is what counts.

**I changed one sentence. What is sent again?** The chunk that holds it, plus any later chunk whose boundaries moved.

**Can I use another provider?** Google AI Studio works by hand, see "Alternative voice: Google AI Studio". Another API needs edits to `build_request`, `call_api` and `clean_words`.

## Limitations

- This is a rewrite of a tool used for real narrations.
- Run on Windows 11 with Python 3.12 and ffmpeg 9.1.
- Only the non-streaming endpoint; Inworld through the script, Google AI Studio by hand.
- Which languages return word timestamps is the service's matter; the tool warns when a chunk comes back without them.
- Joined audio has no added pause between chunks.
- The SRT splitter is made for languages that put spaces between words.
- `whisper_words.py` can be wrong too: it is a second opinion, and names are often misheard.

## Related repositories

This skill is also part of the [video-production-kit](https://github.com/jenny-gecglr/video-production-kit) kit. It works on its own; the kit is not needed.

## License

MIT. See [LICENSE](LICENSE).
