#!/usr/bin/env python3
"""Second opinion: word timestamps and SRT from any audio file with faster-whisper.

Needs `pip install faster-whisper` and ffmpeg. Runs on the CPU. The model is
downloaded by faster-whisper the first time it is used.

With --script the transcript is compared with your text, which catches words the
voice skipped or invented (and words the speech-to-text got wrong).

Exit codes: 0 done, 1 no words or too unlike the script, 2 bad input or missing tool.
"""
import argparse
import difflib
import json
import os
import re
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from tts import build_srt  # noqa: E402  (same cue rules as the voice output)


def words_of(text):
    return re.findall(r"[\w']+", text.lower().replace("’", "'"))


def main(argv=None):
    ap = argparse.ArgumentParser(description="Word timestamps from audio with faster-whisper.")
    ap.add_argument("audio")
    ap.add_argument("--output", required=True, help="folder for whisper_words.json and whisper.srt")
    ap.add_argument("--model", default="small.en", help="for other languages use a multilingual model such as small")
    ap.add_argument("--language", default="en")
    ap.add_argument("--beam", type=int, default=5, help="5 standard, 1 faster")
    ap.add_argument("--no-vad", action="store_true", help="switch off silence filtering (not advised)")
    ap.add_argument("--script", help="text to compare the transcript with")
    ap.add_argument("--min-similarity", type=float, default=0.97)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    a = ap.parse_args(argv)

    def fail(message):
        print("ERROR: %s" % message, file=sys.stderr)
        return 2

    if a.language != "en" and a.model.endswith(".en"):
        return fail("model %s is English only; for %s use a multilingual model" % (a.model, a.language))
    if not shutil.which("ffmpeg"):
        return fail("ffmpeg was not found")
    if not os.path.isfile(a.audio):
        return fail("audio file not found: %s" % a.audio)
    if a.script and not os.path.isfile(a.script):
        return fail("script file not found: %s" % a.script)
    targets = [os.path.join(a.output, n) for n in ("whisper_words.json", "whisper.srt")]
    if any(os.path.exists(t) for t in targets):
        return fail("%s already holds a transcript; choose another --output" % a.output)
    try:
        import numpy as np
        from faster_whisper import WhisperModel
    except ImportError:
        return fail("faster-whisper is not installed: pip install faster-whisper")
    # Decode with ffmpeg ourselves: some PyAV versions break faster-whisper's own decoder.
    r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", a.audio, "-f", "f32le", "-ac", "1",
                        "-ar", "16000", "-"], capture_output=True)
    if r.returncode or not r.stdout:
        return fail("ffmpeg cannot decode the audio: " + r.stderr.decode("utf-8", "replace")[:200])
    audio = np.frombuffer(r.stdout, dtype=np.float32)
    length = len(audio) / 16000.0
    model = WhisperModel(a.model, device="cpu", compute_type="int8", cpu_threads=os.cpu_count() or 4)
    segments, _ = model.transcribe(audio, word_timestamps=True, language=a.language, beam_size=a.beam,
                                   vad_filter=not a.no_vad)
    words = [{"word": w.word.strip(), "start": round(float(w.start), 3), "end": round(float(w.end), 3)}
             for s in segments for w in s.words]
    if not words:
        print("WARNING: no words found (silent audio?)")
        return 1
    os.makedirs(a.output, exist_ok=True)
    with open(targets[0], "w", encoding="utf-8") as f:
        json.dump(words, f, ensure_ascii=False, indent=1)
    srt_words = [dict(w) for w in words]
    srt_words[-1]["end"] = max(srt_words[-1]["end"], round(length, 3))   # last cue reaches the end of the audio
    with open(targets[1], "w", encoding="utf-8") as f:
        f.write(build_srt(srt_words, max_seconds=5.0))
    print("audio %.2f s | %d words -> %s" % (length, len(words), a.output))
    if a.script:
        with open(a.script, encoding="utf-8-sig") as f:
            ref = words_of(f.read())
        hyp = words_of(" ".join(w["word"] for w in words))
        ratio = difflib.SequenceMatcher(a=ref, b=hyp, autojunk=False).ratio()
        print("similarity to script: %.3f (script %d words, transcript %d)" % (ratio, len(ref), len(hyp)))
        if ratio < a.min_similarity:
            print("WARNING: below %.2f: listen before you use these timings" % a.min_similarity)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
