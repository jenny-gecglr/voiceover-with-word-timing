#!/usr/bin/env python3
"""Compare two word timing lists of the same audio.

Typical use: the timestamps a voice service returned against a speech-to-text
run over the same file. Words are aligned by text, then start times are compared.

Each file is a list, or {"words": [...]}, of {"word","start","end"} (seconds; "end" may be left out).

Exit codes: 0 within limits, 1 over a limit, 2 bad input.
"""
import argparse
import difflib
import json
import re
import statistics
import sys


def norm(word):
    return re.sub(r"[^\w']", "", word.lower().replace("’", "'"))   # keeps letters of any language


def load(path):
    with open(path, encoding="utf-8-sig") as f:
        data = json.load(f)
    if isinstance(data, dict):
        data = data["words"]
    out = []
    for i, x in enumerate(data, 1):
        if not isinstance(x, dict) or "word" not in x or "start" not in x:
            raise ValueError('word %d needs the keys "word" and "start" (and "end"), in seconds: %r' % (i, x))
        word = x["word"]
        start = float(x["start"])
        end = float(x.get("end", start))
        if norm(str(word)):
            out.append({"word": str(word), "start": start, "end": end})
    return out


def compare(a, b, limit=0.30, min_match=0.97):
    na, nb = [norm(w["word"]) for w in a], [norm(w["word"]) for w in b]
    matcher = difflib.SequenceMatcher(a=na, b=nb, autojunk=False)
    diffs, only_a, only_b = [], [], []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            diffs += [(b[j1 + k]["start"] - a[i1 + k]["start"], a[i1 + k]) for k in range(i2 - i1)]
        else:
            only_a += a[i1:i2]
            only_b += b[j1:j2]
    ratio = len(diffs) / max(len(a), 1)
    over = [(d, w) for d, w in diffs if abs(d) > limit]
    return {"a": len(a), "b": len(b), "matched": len(diffs), "ratio": ratio, "diffs": diffs,
            "over": over, "only_a": only_a, "only_b": only_b,
            "ok": bool(diffs) and not over and ratio >= min_match}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Compare two word timing lists.")
    ap.add_argument("first")
    ap.add_argument("second")
    ap.add_argument("--max-shift", type=float, default=0.30, help="allowed start time difference in seconds (default 0.30)")
    ap.add_argument("--min-match", type=float, default=0.97, help="share of words of the first list that must match (default 0.97)")
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = ap.parse_args(argv)
    try:
        a, b = load(args.first), load(args.second)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        print("ERROR: cannot read the timing files: %s" % e, file=sys.stderr)
        return 2
    r = compare(a, b, args.max_shift, args.min_match)
    print("words: first %d, second %d, matched %d (%.1f%% of first)" % (r["a"], r["b"], r["matched"], 100 * r["ratio"]))
    if r["diffs"]:
        shifts = sorted(abs(d) for d, _ in r["diffs"])
        print("start difference (second minus first): median %+.3f s, 95th percentile %.3f s, largest %.3f s"
              % (statistics.median(d for d, _ in r["diffs"]), shifts[int(0.95 * (len(shifts) - 1))], shifts[-1]))
    print("over %.2f s: %d word(s)" % (args.max_shift, len(r["over"])))
    for d, w in r["over"][:5]:
        print("  %r at %.2f s is off by %+.2f s" % (w["word"], w["start"], d))
    for name, rest in (("first", r["only_a"]), ("second", r["only_b"])):
        if rest:
            print("only in %s: %s" % (name, " ".join(w["word"] for w in rest[:8])))
    print("RESULT: %s" % ("OK" if r["ok"] else "CHECK BY EAR"))
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
