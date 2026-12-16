---
name: voiceover-with-word-timing
description: Use when a script has to be narrated with a paid text-to-speech API and you need word timestamps, an SRT and a price shown before anything is spent.
---

# voiceover-with-word-timing

Script in; narration, word timestamps and subtitles out. Plan first, pay only after a yes.

## Setup check (first run)

| Tool | Check command | If missing |
|---|---|---|
| Python 3 | `python --version` | Install Python 3 from python.org |
| ffmpeg | `ffmpeg -version` | Install ffmpeg (only WAV output works without it) |
| The scripts work here | `python ~/.claude/skills/voiceover-with-word-timing/scripts/selftest.py` ends with `SELFTEST OK` | Stop and show the failing lines |
| API key present | `python -c "import os; print(bool(os.environ.get('INWORLD_API_KEY')))"` prints `True` | The user creates a key and sets the environment variable themselves |

The key check prints only True or False. Never print the key.

## Steps

1. **Plan (free).**
   ```bash
   python ~/.claude/skills/voiceover-with-word-timing/scripts/tts.py script.txt
   ```
2. **Choose the voice.** Use the voice the user already picked. For a new project, offer two or three voices on the same short opening paragraph; the user chooses by ear.
3. **Approval gate: money.** Tell the user the characters to be sent, the estimated price and the voice. Wait for an explicit yes.
4. **Generate**, with a ceiling just above the price the user approved:
   ```bash
   python ~/.claude/skills/voiceover-with-word-timing/scripts/tts.py script.txt --run --max-usd 0.10
   ```
5. **Approval gate: ears.** The user listens. Make a list of names and unusual terms and ask the user to check how they are said.
6. **Second opinion (optional).** Transcribe the audio and compare the two timing lists.
   ```bash
   python ~/.claude/skills/voiceover-with-word-timing/scripts/whisper_words.py out/script/joined.mp3 --out second --script script.txt
   python ~/.claude/skills/voiceover-with-word-timing/scripts/compare_timings.py out/script/timestamps.json second/whisper_words.json
   ```
7. **Note what was made:** voice, date, characters, price, output folder.

## Never do

- Never run `--run` without the user's yes for that price.
- Never ask the user to paste the key into the chat, and never write it to a file, log or commit.
- Never change the voice or speaking rate the user chose.
- Never cite the prices in this repository as current; tell the user their date and ask them to check.
- Never delete the cache to "start clean" without asking: it is audio already paid for.
