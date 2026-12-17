#!/usr/bin/env python3
"""Script text to speech with word timestamps, with the cost shown before any money is spent.

Without --run nothing is sent anywhere: you get the chunk plan and the estimated
price. With --run the script calls Inworld TTS chunk by chunk, caches every
answer, and writes:

  <out>/parts/part-001.mp3 ...   one file per chunk
  <out>/joined.mp3               the whole narration
  <out>/timestamps.json          {"words": [{"word","start","end","chunk"}, ...], ...}
  <out>/subtitles.srt

Standard library only. ffmpeg is needed for every audio format except WAV.
The API key is read only from the INWORLD_API_KEY environment variable.

Exit codes: 0 done, 1 the run failed or was refused, 2 bad input or config.
"""
import argparse
import array
import base64
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import wave

ENDPOINT = "https://api.inworld.ai/tts/v1/voice"
ENV_KEY = "INWORLD_API_KEY"
SYNC_LIMIT = 2000            # UTF-16 code units the non-streaming endpoint accepts
DEFAULT_MAX_CHARS = 1600     # chunk size used by Inworld's own long-text example
STEERING_MODEL = "inworld-tts-2"
FLASH_MODEL = "inworld-tts-2-flash"
MODELS = (STEERING_MODEL, FLASH_MODEL)
# USD per 1M characters (on demand, Creator plan), read on inworld.ai/pricing on 2026-11-13.
PRICES = {STEERING_MODEL: (25.0, 20.0), FLASH_MODEL: (15.0, 10.0)}
PRICES_DATE = "2026-11-13"
CHARS_PER_MINUTE = 1000
NONVERBAL = {"laugh", "breathe", "clear throat", "sigh", "cough", "yawn"}
EXT = {"MP3": "mp3", "WAV": "wav", "LINEAR16": "wav", "OGG_OPUS": "ogg", "FLAC": "flac"}
TAG_RE = re.compile(r"\[[^\[\]]*\]")
SENT_RE = re.compile(r"\S.*?(?:[.!?…]+[\"'”’)]*(?=\s|$)|$)", re.S)
OPENERS = "\"'(“‘«¿¡"
DEFAULTS = {
    "model": STEERING_MODEL, "steering": False, "voiceId": "Dennis",
    "audioEncoding": "MP3", "sampleRateHertz": 48000, "maxChunkChars": DEFAULT_MAX_CHARS,
    "language": "en-US", "deliveryMode": None, "speakingRate": None, "nonVerbalTags": [],
}


class TtsError(Exception):
    """The run failed or was refused."""


class InputError(TtsError):
    """Bad input or configuration."""


def len16(s):
    return len(s.encode("utf-16-le")) // 2


# ------------------------------------------------------------ steering tags
def classify_tag(tag, extra=()):
    inner = tag[1:-1].strip().lower()
    if inner == "reset":
        return "reset"
    if inner in NONVERBAL or inner in {x.lower() for x in extra}:
        return "nonverbal"
    return "instruction"


def strip_steering(text, extra=()):
    """Remove instruction tags and [reset]; keep sounds such as [laugh]."""
    out = TAG_RE.sub(lambda m: m.group(0) if classify_tag(m.group(0), extra) == "nonverbal" else "", text)
    out = re.sub(r"[ \t]{2,}", " ", out)
    return re.sub(r"[ \t]*\n[ \t]*", "\n", out)


def _state_after(state, text, extra=()):
    for m in TAG_RE.finditer(text):
        kind = classify_tag(m.group(0), extra)
        if kind == "reset":
            state = None
        elif kind == "instruction":
            state = m.group(0)
    return state


# ------------------------------------------------------------ chunking
def split_sentences(paragraph):
    tags = []

    def protect(m):
        tags.append(m.group(0))
        return "\x00%d\x01" % (len(tags) - 1)

    out = []
    for m in SENT_RE.finditer(TAG_RE.sub(protect, paragraph)):
        s = re.sub(r"\x00(\d+)\x01", lambda k: tags[int(k.group(1))], m.group(0)).strip()
        if s:
            out.append(s)
    return out


def parse_paragraphs(text, steering, extra=()):
    """Paragraphs as lists of {"text", "state"}; state is the steering tag active before the sentence."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if not steering:
        text = strip_steering(text, extra)
    state, pending, paragraphs = None, "", []
    for par in re.split(r"\n\s*\n", text):
        par = " ".join(par.split())
        if not par:
            continue
        sentences = []
        for s in split_sentences(par):
            if re.fullmatch(r"(?:\[[^\[\]]*\]\s*)+", s):       # a tag on its own goes with the next sentence
                pending = (pending + " " + s).strip()
                continue
            if pending:
                s, pending = pending + " " + s, ""
            sentences.append({"text": s, "state": state})
            state = _state_after(state, s, extra)
        if sentences:
            paragraphs.append(sentences)
    return paragraphs


def split_long(sentence, room):
    """One sentence longer than a chunk: cut at a comma or semicolon, else at a space."""
    pieces, rest, state = [], sentence["text"], sentence["state"]
    while len16(rest) > room:
        n, used = 0, 0
        for ch in rest:
            used += 2 if ord(ch) > 0xFFFF else 1
            if used > room:
                break
            n += 1
        window = rest[:n]
        cut = max(window.rfind(", "), window.rfind("; "), window.rfind(": "))
        if cut < n // 3:
            cut = window.rfind(" ")
        if cut <= 0:
            cut = n - 1
        piece, rest = rest[:cut + 1].strip(), rest[cut + 1:].strip()
        pieces.append({"text": piece, "state": state})
        state = _state_after(state, piece)
    if rest:
        pieces.append({"text": rest, "state": state})
    return pieces


def _chunk_text(items, steering):
    body = ""
    for i, (pi, s) in enumerate(items):
        if i:
            body += "\n\n" if pi != items[i - 1][0] else " "
        body += s["text"]
    prefix = ""
    first = items[0][1]
    if steering and first["state"] and not first["text"].lstrip().startswith("["):
        prefix = first["state"] + " "          # every request is independent: repeat the active tag
    return prefix + body, prefix


def build_chunks(paragraphs, limit=DEFAULT_MAX_CHARS, steering=False):
    if limit > SYNC_LIMIT:
        raise InputError("chunk limit %d is too high: the endpoint takes at most %d characters" % (limit, SYNC_LIMIT))
    longest_tag = max([len16(s["state"]) + 1 for p in paragraphs for s in p if steering and s["state"]] or [0])
    room = limit - longest_tag
    if room < 60:
        raise InputError("the chunk limit leaves less than 60 characters for text")
    chunks, cur, warnings = [], [], []

    def flush():
        if cur:
            text, prefix = _chunk_text(cur, steering)
            chunks.append({"index": len(chunks) + 1, "text": text, "prefix": prefix, "chars": len16(text)})
            del cur[:]

    for pi, par in enumerate(paragraphs):
        if cur and len16(_chunk_text(cur, steering)[0]) + 2 + sum(len16(s["text"]) + 1 for s in par) > limit:
            flush()                            # prefer to keep a paragraph in one chunk
        for s in par:
            pieces = [s]
            if len16(s["text"]) > room:
                pieces = split_long(s, room)
                warnings.append("a %d character sentence was cut: %s..." % (len16(s["text"]), s["text"][:40]))
            for p in pieces:
                if cur and len16(_chunk_text(cur + [(pi, p)], steering)[0]) > limit:
                    flush()
                cur.append((pi, p))
    flush()
    for c in chunks:
        if c["chars"] > limit:
            raise InputError("chunk %d is %d characters, over the limit %d" % (c["index"], c["chars"], limit))
    return chunks, warnings


# ------------------------------------------------------------ cost
def estimate(chars, model, prices=None):
    on_demand, plan = (prices or PRICES)[model]
    return {"chars": chars, "minutes": chars / CHARS_PER_MINUTE,
            "on_demand_usd": chars / 1e6 * on_demand, "plan_usd": chars / 1e6 * plan}


# ------------------------------------------------------------ API
def is_local(url):
    u = urllib.parse.urlparse(url)
    return u.scheme == "http" and u.hostname in ("127.0.0.1", "localhost", "::1")


def check_endpoint(url):
    if url != ENDPOINT and not is_local(url):
        raise InputError("--endpoint may only be a local stand-in (http://127.0.0.1...), so that "
                         "your key is never sent to another host")
    return url


def get_key(url):
    if is_local(url):
        return "stand-in"                      # the real key is never sent to a stand-in
    key = os.environ.get(ENV_KEY, "").strip()
    if not key:
        raise InputError("the %s environment variable is not set. Set it in your shell (never paste "
                         "the key into a chat or a file), then run again." % ENV_KEY)
    return key


def build_request(text, cfg):
    audio = {"audioEncoding": cfg["audioEncoding"], "sampleRateHertz": cfg["sampleRateHertz"]}
    if cfg.get("speakingRate"):
        audio["speakingRate"] = cfg["speakingRate"]
    body = {"text": text, "voiceId": cfg["voiceId"], "modelId": cfg["model"],
            "audioConfig": audio, "timestampType": "WORD"}
    if cfg.get("language"):
        body["language"] = cfg["language"]
    if cfg.get("deliveryMode") and cfg["model"] == STEERING_MODEL:
        body["deliveryMode"] = cfg["deliveryMode"]
    return body


def cache_key(body, url=ENDPOINT):
    seed = json.dumps(body, sort_keys=True, ensure_ascii=False)
    if url != ENDPOINT:
        seed += url                            # stand-in audio must never be reused in a real run
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()[:32]


def cache_paths(cache_dir, body, cfg, url):
    base = os.path.join(cache_dir, cache_key(body, url))
    return base + "." + EXT[cfg["audioEncoding"]], base + ".json"


def is_cached(cache_dir, chunk, cfg, url):
    return all(os.path.exists(p) for p in cache_paths(cache_dir, build_request(chunk["text"], cfg), cfg, url))


def parse_retry_after(value, now=None):
    """Retry-After is seconds or an HTTP date. Returns seconds, 0 if unknown, at most 120."""
    if not value:
        return 0.0
    try:
        return min(max(float(value.strip()), 0.0), 120.0)
    except ValueError:
        pass
    try:
        from email.utils import parsedate_to_datetime
        ref = now or datetime.datetime.now(datetime.timezone.utc)
        return min(max((parsedate_to_datetime(value.strip()) - ref).total_seconds(), 0.0), 120.0)
    except (TypeError, ValueError):
        return 0.0


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None                            # a redirect would carry the Authorization header along


def call_api(body, key, url, retries=3, sleep=time.sleep):
    handlers = [_NoRedirect()]
    if is_local(url):
        handlers.append(urllib.request.ProxyHandler({}))
    opener = urllib.request.build_opener(*handlers)
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST",
                                 headers={"Authorization": "Basic " + key, "Content-Type": "application/json"})
    last = ""
    for attempt in range(retries + 1):
        wait = 2 ** (attempt + 1)
        try:
            with opener.open(req, timeout=180) as r:
                data = json.loads(r.read().decode("utf-8"))
            return data.get("result", data)
        except urllib.error.HTTPError as e:
            last = "HTTP %d: %s" % (e.code, e.read().decode("utf-8", "replace")[:300])
            if e.code not in (429, 500, 502, 503, 504):
                raise TtsError("the API refused the request (not retried): " + last)
            wait = parse_retry_after(e.headers.get("Retry-After")) or wait
        except (urllib.error.URLError, TimeoutError, ConnectionError, ValueError) as e:
            last = str(e)
        if attempt < retries:
            print("  retry %d/%d in %.0f s: %s" % (attempt + 1, retries, wait, last[:100]))
            sleep(wait)
    raise TtsError("the API call failed after %d attempts: %s" % (retries + 1, last))


def synth_chunk(chunk, cfg, key, url, cache_dir, pause):
    body = build_request(chunk["text"], cfg)
    audio_path, meta_path = cache_paths(cache_dir, body, cfg, url)
    if os.path.exists(audio_path) and os.path.exists(meta_path):
        with open(meta_path, encoding="utf-8") as f:
            return audio_path, json.load(f), True
    answer = call_api(body, key, url)
    if not isinstance(answer, dict) or "audioContent" not in answer:
        raise TtsError("no audioContent in the answer for chunk %d" % chunk["index"])
    os.makedirs(cache_dir, exist_ok=True)
    with open(audio_path, "wb") as f:
        f.write(base64.b64decode(answer["audioContent"]))
    meta = {"usage": answer.get("usage", {}), "timestampInfo": answer.get("timestampInfo", {})}
    with open(meta_path, "w", encoding="utf-8") as f:   # written last: marks the entry complete
        json.dump(meta, f, ensure_ascii=False)
    time.sleep(pause)
    return audio_path, meta, False


# ------------------------------------------------------------ timestamps and SRT
def clean_words(meta):
    """Word list from one answer, without the steering tags."""
    wa = (meta.get("timestampInfo") or {}).get("wordAlignment") or {}
    out, in_tag = [], False
    for w, s, e in zip(wa.get("words", []), wa.get("wordStartTimeSeconds", []), wa.get("wordEndTimeSeconds", [])):
        t = w.strip()
        if in_tag or t.startswith("["):
            in_tag = "]" not in t
            continue
        if t:
            out.append({"word": t, "start": float(s), "end": float(e)})
    return out


def attach_punctuation(words):
    """Glue lone punctuation tokens to their word, so no caption starts with a full stop."""
    out, opening = [], None
    for w in words:
        if not re.search(r"\w", w["word"]):
            if w["word"][0] in OPENERS and (w["word"][0] not in "\"'" or not out):
                opening = w
            elif out:
                out[-1] = dict(out[-1], word=out[-1]["word"] + w["word"], end=w["end"])
            else:
                opening = w
            continue
        if opening:
            w = dict(w, word=opening["word"] + w["word"], start=opening["start"])
            opening = None
        out.append(dict(w))
    return out


def merge_alignments(per_chunk_words, durations):
    """One timeline: each chunk is shifted by the length of the audio before it."""
    merged, offset = [], 0.0
    for i, (words, duration) in enumerate(zip(per_chunk_words, durations)):
        for w in words:
            merged.append({"word": w["word"], "start": round(w["start"] + offset, 3),
                           "end": round(w["end"] + offset, 3), "chunk": i + 1})
        offset += duration
    return merged


def _wrap(text, width):
    lines, cur = [], ""
    for w in text.split():
        if cur and len(cur) + 1 + len(w) > width:
            lines.append(cur)
            cur = w
        else:
            cur = (cur + " " + w).strip()
    if cur:
        lines.append(cur)
    return lines


def srt_time(t):
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return "%02d:%02d:%02d,%03d" % (h, m, s, ms)


def build_srt(words, width=42, max_lines=2, max_seconds=6.0):
    cues, cur = [], []
    for w in words:
        trial = " ".join(x["word"] for x in cur + [w])
        if cur and (len(_wrap(trial, width)) > max_lines or w["end"] - cur[0]["start"] > max_seconds):
            cues.append(cur)
            cur = []
        cur.append(w)
        if re.search(r"[.!?…][\"'”’)]*$", w["word"]) and len(" ".join(x["word"] for x in cur)) >= 25:
            cues.append(cur)
            cur = []
    if cur:
        cues.append(cur)
    out = []
    for i, c in enumerate(cues):
        start, end = c[0]["start"], c[-1]["end"]
        if i + 1 < len(cues):                  # at least 0.8 s on screen, never into the next cue
            end = min(max(end, start + 0.8), max(cues[i + 1][0]["start"], end))
        out.append("%d\n%s --> %s\n%s\n" % (i + 1, srt_time(start), srt_time(end),
                                            "\n".join(_wrap(" ".join(x["word"] for x in c), width))))
    return "\n".join(out)


# ------------------------------------------------------------ audio
def duration_of(path):
    """Length of the decoded audio, which is exactly what the joined file will contain."""
    if path.lower().endswith(".wav"):
        with wave.open(path) as w:
            return w.getnframes() / float(w.getframerate())
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-f", "s16le", "-ac", "1", "-ar", "48000", "-"],
                       capture_output=True)
    if r.returncode:
        raise TtsError("ffmpeg cannot decode %s: %s" % (path, r.stderr.decode("utf-8", "replace")[:200]))
    return len(array.array("h", r.stdout)) / 48000.0


def join_audio(parts, out_path):
    if out_path.lower().endswith(".wav"):
        with wave.open(parts[0]) as first:
            params = first.getparams()
        with wave.open(out_path, "wb") as out:
            out.setparams(params)
            for p in parts:
                with wave.open(p) as w:
                    if w.getparams()[:3] != params[:3]:
                        raise TtsError("the parts do not share one audio format")
                    out.writeframes(w.readframes(w.getnframes()))
        return
    inputs = [x for p in parts for x in ("-i", p)]
    graph = "".join("[%d:a]" % i for i in range(len(parts))) + "concat=n=%d:v=0:a=1[a]" % len(parts)
    codec = ["-c:a", "libmp3lame", "-b:a", "128k"] if out_path.endswith(".mp3") else []
    r = subprocess.run(["ffmpeg", "-y", "-v", "error"] + inputs + ["-filter_complex", graph, "-map", "[a]"]
                       + codec + [out_path], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode:
        raise TtsError("ffmpeg could not join the parts: " + r.stderr[-300:])


# ------------------------------------------------------------ config
def load_config(path, preset, overrides):
    cfg, prices = dict(DEFAULTS), dict(PRICES)
    if preset and not path:
        raise InputError("--preset needs --config")
    if path:
        try:
            with open(path, encoding="utf-8-sig") as f:
                data = json.load(f)
        except (OSError, ValueError) as e:
            raise InputError("cannot read the config %s: %s" % (path, e))
        presets = data.get("presets", {})
        if preset:
            if preset not in presets:
                raise InputError("no preset %r; the config has: %s" % (preset, ", ".join(presets) or "none"))
            unknown = [k for k in presets[preset] if k not in DEFAULTS]
            if unknown:
                raise InputError("unknown setting(s) in preset %r: %s" % (preset, ", ".join(unknown)))
            cfg.update(presets[preset])
        for model, pair in data.get("prices", {}).items():
            prices[model] = (float(pair[0]), float(pair[1]))
    cfg.update({k: v for k, v in overrides.items() if v is not None})
    if cfg["model"] not in MODELS:
        raise InputError("unknown model %s (known: %s)" % (cfg["model"], ", ".join(MODELS)))
    if cfg["steering"] and cfg["model"] != STEERING_MODEL:
        raise InputError("steering tags work only with %s" % STEERING_MODEL)
    if cfg["audioEncoding"] not in EXT:
        raise InputError("unsupported audio encoding: %s" % cfg["audioEncoding"])
    return cfg, prices


def fresh_dir(base):
    """Never write into a folder that already has files."""
    if not os.path.exists(base) or (os.path.isdir(base) and not os.listdir(base)):
        return base
    n = 2
    while os.path.exists("%s-%d" % (base, n)):
        n += 1
    return "%s-%d" % (base, n)


def print_plan(chunks, warnings, cfg, prices, cached):
    total = sum(c["chars"] for c in chunks)
    new = sum(c["chars"] for c in chunks if c["index"] not in cached)
    print("Voice: %s | model: %s | format: %s | steering: %s"
          % (cfg["voiceId"], cfg["model"], cfg["audioEncoding"], "on" if cfg["steering"] else "off"))
    print("Chunks: %d (limit %d characters)" % (len(chunks), cfg["maxChunkChars"]))
    for c in chunks:
        print("  %03d %5d ch %s %s%s" % (c["index"], c["chars"], "cached" if c["index"] in cached else "new   ",
                                         c["text"][:50].replace("\n", " "), "..." if c["chars"] > 50 else ""))
    for w in warnings:
        print("WARNING:", w)
    print("Characters: %d in total, %d would be sent" % (total, new))
    print("%-22s %12s %12s   (prices as of %s)" % ("Model", "on demand $", "plan $", PRICES_DATE))
    for model in MODELS:
        e = estimate(new, model, prices)
        print("%-22s %12.4f %12.4f%s" % (model, e["on_demand_usd"], e["plan_usd"],
                                         "   <- selected" if model == cfg["model"] else ""))
    print("Estimated audio: about %.1f minutes (1000 characters is about 1 minute)" % (total / CHARS_PER_MINUTE))


def main(argv=None):
    ap = argparse.ArgumentParser(description="Text to speech with word timestamps. Plans first; spends only with --run.")
    ap.add_argument("script", help="UTF-8 text file")
    ap.add_argument("--run", action="store_true", help="call the API (without it: plan and price only)")
    ap.add_argument("--max-usd", type=float, help="refuse to run if the on-demand estimate is higher")
    ap.add_argument("--output", help="output folder (default: out/<script name>); -2, -3... if it is not empty")
    ap.add_argument("--cache", default=".tts-cache", help="answer cache folder (default: .tts-cache)")
    ap.add_argument("--config", help="JSON file with presets and optional prices")
    ap.add_argument("--preset", help="preset name from the config")
    ap.add_argument("--voice-id", help="voice id")
    ap.add_argument("--model", choices=MODELS)
    ap.add_argument("--language")
    ap.add_argument("--format", choices=sorted(EXT), help="audio encoding (default MP3)")
    ap.add_argument("--speaking-rate", type=float)
    ap.add_argument("--steering", action=argparse.BooleanOptionalAction, default=None,
                    help="keep [bracketed] delivery instructions")
    ap.add_argument("--max-chars", type=int, help="chunk size (default 1600, at most 2000)")
    ap.add_argument("--pause", type=float, default=0.5, help="seconds between requests")
    ap.add_argument("--endpoint", default=os.environ.get("TTS_ENDPOINT") or ENDPOINT,
                    help="local stand-in server for tests; other hosts are refused")
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    a = ap.parse_args(argv)
    try:
        cfg, prices = load_config(a.config, a.preset, {
            "voiceId": a.voice_id, "model": a.model, "language": a.language, "audioEncoding": a.format,
            "speakingRate": a.speaking_rate, "steering": a.steering, "maxChunkChars": a.max_chars})
        url = check_endpoint(a.endpoint)
        try:
            with open(a.script, encoding="utf-8-sig") as f:
                text = f.read()
        except (OSError, UnicodeDecodeError) as e:
            raise InputError("cannot read %s: %s" % (a.script, e))
        chunks, warnings = build_chunks(parse_paragraphs(text, cfg["steering"], cfg["nonVerbalTags"]),
                                        cfg["maxChunkChars"], cfg["steering"])
        if not chunks:
            raise InputError("the script is empty")
        cached = {c["index"] for c in chunks if is_cached(a.cache, c, cfg, url)}
        if url != ENDPOINT:
            print("STAND-IN endpoint %s: no real speech, no cost." % url)
        print_plan(chunks, warnings, cfg, prices, cached)
        if not a.run:
            print("Plan only. Nothing was sent. Add --run to generate.")
            return 0
        price = estimate(sum(c["chars"] for c in chunks if c["index"] not in cached), cfg["model"], prices)
        if a.max_usd is not None and price["on_demand_usd"] > a.max_usd:
            raise TtsError("estimate %.4f USD is above --max-usd %.4f; nothing was sent"
                           % (price["on_demand_usd"], a.max_usd))
        if cfg["audioEncoding"] not in ("WAV", "LINEAR16") and not shutil.which("ffmpeg"):
            raise InputError("ffmpeg is needed for %s and was not found; nothing was sent" % cfg["audioEncoding"])
        key = get_key(url)
        out = fresh_dir(a.output or os.path.join("out", os.path.splitext(os.path.basename(a.script))[0]))
        os.makedirs(os.path.join(out, "parts"), exist_ok=True)
        ext = EXT[cfg["audioEncoding"]]
        parts, words_per_chunk, durations = [], [], []
        for c in chunks:
            audio_path, meta, hit = synth_chunk(c, cfg, key, url, a.cache, a.pause)
            words = attach_punctuation(clean_words(meta))
            if not words:
                print("WARNING: chunk %03d came back without word timestamps" % c["index"])
            part = os.path.join(out, "parts", "part-%03d.%s" % (c["index"], ext))
            shutil.copyfile(audio_path, part)
            parts.append(part)
            words_per_chunk.append(words)
            durations.append(duration_of(part))
            print("  chunk %03d/%03d %s" % (c["index"], len(chunks), "(cache)" if hit else "(API)"))
        merged = merge_alignments(words_per_chunk, durations)
        with open(os.path.join(out, "timestamps.json"), "w", encoding="utf-8") as f:
            json.dump({"voiceId": cfg["voiceId"], "model": cfg["model"],
                       "chunks": [{"index": c["index"], "chars": c["chars"], "duration": round(d, 3)}
                                  for c, d in zip(chunks, durations)],
                       "total_duration": round(sum(durations), 3), "words": merged}, f, ensure_ascii=False, indent=1)
        with open(os.path.join(out, "subtitles.srt"), "w", encoding="utf-8") as f:
            f.write(build_srt(merged))
        joined = os.path.join(out, "joined." + ext)
        join_audio(parts, joined)
        print("Done: %s | %d words | %.1f s -> %s" % (os.path.basename(joined), len(merged), sum(durations), out))
        return 0
    except InputError as e:
        print("ERROR: %s" % e, file=sys.stderr)
        return 2
    except TtsError as e:
        print("ERROR: %s" % e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
