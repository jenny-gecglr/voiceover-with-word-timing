#!/usr/bin/env python3
"""Self test. No key, no paid call: a recording stand-in server runs on 127.0.0.1.

Each rule is checked on a good case and on a deliberately broken one that the
code must refuse or catch.
"""
import argparse
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import threading
from http.server import ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "examples"))
import compare_timings  # noqa: E402
import stand_in_server  # noqa: E402
import tts  # noqa: E402

RESULTS = []
SAMPLE = ("[say in a calm voice] The first part has depth. It goes on for a while. Most people never meet it.\n\n"
          "A second paragraph stays together. It protects us, but it also hides us! Why do we cling to it?\n\n"
          "[reset] Now a plain paragraph with no instruction. It ends here.")


def rule(name, good, broken_caught):
    ok = bool(good) and bool(broken_caught)
    RESULTS.append(ok)
    print("  [%s] %s%s" % ("OK" if ok else "FAIL", name,
                           "" if ok else "  <- good: %s, broken caught: %s" % (bool(good), bool(broken_caught))))


class Recorder(stand_in_server.Handler):
    requests, auth, script = [], [], []        # script: statuses to return before succeeding

    def log_message(self, *args):
        pass

    def do_POST(self):
        Recorder.auth.append(self.headers.get("Authorization"))
        if Recorder.script:
            status = Recorder.script.pop(0)
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(status)
            self.send_header("Retry-After", "0.01")
            if status == 302:
                self.send_header("Location", "http://127.0.0.1:9/elsewhere")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        Recorder.requests.append(self.headers["Content-Length"])
        super().do_POST()


def main_quiet(args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = tts.main(args)
        except SystemExit as e:
            code = e.code
    return code, out.getvalue() + err.getvalue()


def raises(fn):
    try:
        fn()
    except tts.TtsError:
        return True
    return False


def paragraphs(text, steering):
    return tts.parse_paragraphs(text, steering)


def main():
    argparse.ArgumentParser(description="Self test for voiceover-with-word-timing").parse_args()
    tmp = tempfile.mkdtemp(prefix="tts_selftest_")
    server = ThreadingHTTPServer(("127.0.0.1", 0), Recorder)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = "http://127.0.0.1:%d/tts" % server.server_address[1]
    old_key = os.environ.pop(tts.ENV_KEY, None)
    try:
        chunks = tts.build_chunks(paragraphs(SAMPLE, False), 120)[0]
        rule("chunks stay under the limit and end on a sentence",
             len(chunks) > 2 and all(c["chars"] <= 120 and c["text"].rstrip()[-1] in ".!?" for c in chunks),
             raises(lambda: tts.build_chunks(paragraphs(SAMPLE, False), 2500)))

        emoji = "\U0001F600" * 1100 + "."
        cut = tts.build_chunks(paragraphs(emoji, False), 1600)[0]
        rule("length is counted in UTF-16 units, long sentences are cut",
             len(cut) > 1 and all(tts.len16(c["text"]) <= 1600 for c in cut),
             len(emoji) <= 1600 < tts.len16(emoji))   # counting characters would have let it through

        tag = "[say in a calm voice]"
        steered = tts.build_chunks(paragraphs(SAMPLE, True), 120, True)[0]
        plain_part = [c for c in steered if "plain paragraph" in c["text"]]
        rule("the active steering tag is repeated on each chunk until [reset]",
             steered[1]["text"].startswith(tag), bool(plain_part) and all(tag not in c["text"] for c in plain_part))

        stripped = tts.strip_steering("[whisper] Hello. [laugh] Fine. [reset] Done.")
        rule("without steering, instructions are removed and sounds are kept",
             "[laugh]" in stripped, "[whisper]" not in stripped and "[reset]" not in stripped)

        meta = {"timestampInfo": {"wordAlignment": {
            "words": ["[calm]", "“", "Hi", " ", "there", ".", "”"],
            "wordStartTimeSeconds": [0, .1, .2, .4, .5, .9, .95], "wordEndTimeSeconds": [.1, .2, .4, .5, .9, .95, 1]}}}
        words = tts.attach_punctuation(tts.clean_words(meta))
        rule("tags and lone punctuation never become words",
             [w["word"] for w in words] == ["“Hi", "there.”"],
             len(tts.clean_words(meta)) != len(words))

        two = [[{"word": "A", "start": 0.0, "end": 0.5}], [{"word": "C", "start": 0.0, "end": 0.4}]]
        rule("each chunk is shifted by the audio before it",
             tts.merge_alignments(two, [1.2, 0.5])[1]["start"] == 1.2,
             tts.merge_alignments(two, [0.0, 0.0])[1]["start"] != 1.2)

        long_words, t = [], 0.0
        for tok in ("This is a fairly long sentence about one habit, which keeps going on and on and on "
                    "until it has to be split into more than one cue. Short one.").split():
            long_words.append({"word": tok, "start": t, "end": t + 0.3})
            t += 0.35
        blocks = [b.split("\n") for b in tts.build_srt(long_words).strip().split("\n\n")]
        def cues_ok(cues):
            return all(len(b[2:]) <= 2 and all(len(x) <= 42 for x in b[2:]) for b in cues)

        one_long_line = [["1", "00:00:00,000 --> 00:00:09,000", " ".join(w["word"] for w in long_words)]]
        rule("SRT cues have at most two lines of 42 characters",
             len(blocks) > 2 and cues_ok(blocks), not cues_ok(one_long_line))

        script = os.path.join(tmp, "s.txt")
        with open(script, "w", encoding="utf-8") as f:
            f.write(SAMPLE)
        cache, out = os.path.join(tmp, "cache"), os.path.join(tmp, "out")
        base = [script, "--endpoint", url, "--cache", cache, "--output", out, "--format", "WAV",
                "--max-chars", "120", "--pause", "0"]
        code, text = main_quiet(base)
        rule("without --run nothing is sent and nothing is written",
             code == 0 and "Plan only" in text, not Recorder.requests and not os.path.exists(out))

        code, text = main_quiet(base + ["--run", "--max-usd", "0.000001"])
        rule("--max-usd stops an expensive run before the first request",
             code == 1 and "above --max-usd" in text, not Recorder.requests)

        os.environ[tts.ENV_KEY] = "SECRET-must-not-leak"
        code, text = main_quiet(base + ["--run"])
        os.environ.pop(tts.ENV_KEY)
        first_run = len(Recorder.requests)
        good = code == 0 and first_run > 2 and os.path.exists(os.path.join(out, "joined.wav"))
        rule("the real key is never sent to a stand-in server",
             good and all(a == "Basic stand-in" for a in Recorder.auth), "SECRET" not in text)

        with open(os.path.join(out, "timestamps.json"), encoding="utf-8") as f:
            result = json.load(f)
        total = tts.duration_of(os.path.join(out, "joined.wav"))
        def timeline_ok(words):
            starts = [w["start"] for w in words]
            return starts == sorted(starts) and words[-1]["end"] <= total

        offsets = [sum(c["duration"] for c in result["chunks"][:i]) for i in range(len(result["chunks"]))]
        unshifted = [dict(w, start=w["start"] - offsets[w["chunk"] - 1], end=w["end"] - offsets[w["chunk"] - 1])
                     for w in result["words"]]
        rule("one rising timeline that matches the joined audio",
             timeline_ok(result["words"]) and abs(total - result["total_duration"]) < 0.01,
             not timeline_ok(unshifted))

        code, text = main_quiet(base + ["--run"])
        rule("a second run uses the cache and never overwrites the first output",
             code == 0 and os.path.exists(os.path.join(out + "-2", "joined.wav")),
             len(Recorder.requests) == first_run)

        Recorder.script = [429, 503]
        waits = []
        cfg = dict(tts.DEFAULTS, audioEncoding="WAV")
        with contextlib.redirect_stdout(io.StringIO()):
            got = tts.call_api(tts.build_request("Hello.", cfg), "stand-in", url, sleep=waits.append)
        Recorder.script = [400, 200]
        refused = raises(lambda: tts.call_api(tts.build_request("Hi.", cfg), "stand-in", url, sleep=waits.append))
        rule("429 and 503 are retried, other errors are not",
             "audioContent" in got and waits == [0.01, 0.01], refused and Recorder.script == [200])

        Recorder.script = [302]
        redirected = raises(lambda: tts.call_api(tts.build_request("Hi.", cfg), "stand-in", url))
        rule("redirects are not followed", not Recorder.script, redirected)

        code, text = main_quiet(base[:1] + ["--endpoint", "https://example.com/tts", "--run"])
        rule("a remote endpoint other than the official one is refused",
             tts.check_endpoint(tts.ENDPOINT) == tts.ENDPOINT and tts.is_local(url),
             code == 2 and "only be a local" in text)

        # This case uses the official address, so block the network call itself as a second guard.
        real_call, attempted = tts.call_api, []
        tts.call_api = lambda *args, **kwargs: attempted.append(1)
        try:
            code, text = main_quiet([script, "--endpoint", tts.ENDPOINT, "--cache", cache,
                                     "--output", os.path.join(tmp, "k"), "--format", "WAV", "--run"])
        finally:
            tts.call_api = real_call
        rule("a missing key is a clear message before any request",
             code == 2 and tts.ENV_KEY in text, not attempted and not os.path.exists(os.path.join(tmp, "k")))

        rule("stand-in audio is never reused for a real run",
             tts.cache_key({"text": "a"}) == tts.cache_key({"text": "a"}, tts.ENDPOINT),
             tts.cache_key({"text": "a"}, url) != tts.cache_key({"text": "a"}))

        a = [{"word": w, "start": i * 0.5, "end": i * 0.5 + 0.4} for i, w in
             enumerate("um, dois, três, ação e mais uma coisa aqui".split())]
        late = [dict(w, start=w["start"] + (0.8 if i == 3 else 0.02)) for i, w in enumerate(a)]
        dropped = a[:2] + a[3:]
        rule("compare_timings catches a shifted word",
             compare_timings.compare(a, a)["ok"], not compare_timings.compare(a, late)["ok"])
        rule("compare_timings catches a missing word, accented text included",
             compare_timings.norm("Ação!") == "ação", not compare_timings.compare(a, dropped)["ok"])

        old_file = os.path.join(tmp, "old_keys.json")
        with open(old_file, "w", encoding="utf-8") as f:
            json.dump([{"w": "a", "s": 0.0, "e": 0.4}], f)
        try:
            compare_timings.load(old_file)
            old_msg = ""
        except ValueError as exc:
            old_msg = str(exc)
        rule("compare_timings refuses w/s/e keys and names word/start/end",
             bool(old_msg),
             all(k in old_msg for k in ("word", "start", "end")))

        if not shutil.which("ffmpeg"):
            print("  [SKIP] MP3 join: ffmpeg not found")
        else:
            mp3_out = os.path.join(tmp, "mp3")
            code, text = main_quiet([script, "--endpoint", url, "--cache", cache, "--output", mp3_out,
                                     "--max-chars", "120", "--pause", "0", "--run"])
            ok = code == 0
            if ok:
                with open(os.path.join(mp3_out, "timestamps.json"), encoding="utf-8") as f:
                    total = json.load(f)["total_duration"]
                drift = abs(tts.duration_of(os.path.join(mp3_out, "joined.mp3")) - total)
                print("        (measured MP3 drift: %.1f ms)" % (drift * 1000))
            bad = os.path.join(tmp, "bad.mp3")
            with open(bad, "w") as f:
                f.write("not audio")
            rule("MP3 parts join without timing drift (under 30 ms)", ok and drift < 0.03,
                 raises(lambda: tts.duration_of(bad)))
    finally:
        server.shutdown()
        server.server_close()
        if old_key is not None:
            os.environ[tts.ENV_KEY] = old_key
        shutil.rmtree(tmp, ignore_errors=True)

    passed, total = sum(RESULTS), len(RESULTS)
    print("SELFTEST %s %d/%d" % ("OK" if passed == total else "FAILED", passed, total))
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
