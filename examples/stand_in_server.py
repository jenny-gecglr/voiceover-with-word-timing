#!/usr/bin/env python3
"""A local stand-in for the speech API, so the whole pipeline can be tried for free.

It answers in the same JSON shape, but the "speech" is one short beep per word.
It listens on 127.0.0.1 only and ignores the Authorization header.

  python examples/stand_in_server.py --port 8765
  python scripts/tts.py examples/script.txt --run --endpoint http://127.0.0.1:8765/tts
"""
import argparse
import array
import base64
import io
import json
import math
import re
import shutil
import subprocess
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def speak(text, rate):
    """Return (wav bytes, words, starts, ends)."""
    samples, words, starts, ends = array.array("h"), [], [], []

    def silence(seconds):
        samples.extend([0] * int(seconds * rate))

    silence(0.1)
    for token in re.sub(r"\[[^\[\]]*\]", " ", text).split():
        length = 0.08 + 0.05 * len(token.strip(".,;:!?"))
        n = int(length * rate)
        words.append(token)
        starts.append(round(len(samples) / rate, 3))
        samples.extend(int(6000 * math.sin(2 * math.pi * 220 * i / rate) * min(1.0, i / 200, (n - i) / 200))
                       for i in range(n))
        ends.append(round(len(samples) / rate, 3))
        silence(0.35 if token[-1] in ".!?" else 0.06)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(samples.tobytes())
    return buf.getvalue(), words, starts, ends


def answer(body):
    rate = int(body["audioConfig"]["sampleRateHertz"])
    encoding = body["audioConfig"]["audioEncoding"]
    audio, words, starts, ends = speak(body["text"], rate)
    if encoding not in ("WAV", "LINEAR16"):
        if not shutil.which("ffmpeg"):
            raise RuntimeError("ffmpeg is needed for %s" % encoding)
        fmt = {"MP3": "mp3", "FLAC": "flac", "OGG_OPUS": "ogg"}[encoding]
        audio = subprocess.run(["ffmpeg", "-v", "error", "-f", "wav", "-i", "-", "-f", fmt, "-"],
                               input=audio, capture_output=True, check=True).stdout
    return {"audioContent": base64.b64encode(audio).decode("ascii"),
            "usage": {"processedCharactersCount": len(body["text"])},
            "timestampInfo": {"wordAlignment": {"words": words, "wordStartTimeSeconds": starts,
                                                "wordEndTimeSeconds": ends}}}


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        try:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            status, payload = 200, answer(body)
        except Exception as e:  # report every problem to the client
            status, payload = 400, {"error": str(e)}
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Local stand-in speech server (beeps, not speech).")
    ap.add_argument("--port", type=int, default=8765)
    args = ap.parse_args()
    print("stand-in speech server on http://127.0.0.1:%d/tts (Ctrl+C to stop)" % args.port, flush=True)
    try:
        ThreadingHTTPServer(("127.0.0.1", args.port), Handler).serve_forever()
    except KeyboardInterrupt:
        pass
