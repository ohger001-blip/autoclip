"""Subtitle timing from Whisper word timestamps.

The subtitle text has usually been corrected (by Claude or by hand), so it no longer equals the spoken words
one to one. We align the two character by character, read off when each character is spoken, and time every
subtitle line and word from that. Anything that cannot be aligned falls back to even, syllable-based timing.
"""
import difflib

LEAD = 0.06      # show a line slightly before its first word is spoken
MIN_LINE = 0.30  # shortest time a subtitle line may stay on screen


def _keep(ch):
    return not ch.isspace() and ch != "|"


def char_times(words, text, t0, t1):
    """When (source seconds) each visible character of `text` is spoken.

    words: Whisper words [{"s", "e", "t"}]; only those overlapping [t0, t1] are used.
    Returns (times, ratio): one time per non-space character of `text`, and the share of characters that
    could be matched to the spoken words (0..1).
    """
    orig, otime = [], []
    for w in words:
        if w["e"] <= t0 or w["s"] >= t1:
            continue
        chars = [c for c in w["t"] if _keep(c)]
        if not chars:
            continue
        ws, we = max(w["s"], t0), min(w["e"], t1)
        for k, c in enumerate(chars):
            orig.append(c.lower())
            otime.append(ws + (we - ws) * k / len(chars))
    edit = [c.lower() for c in text if _keep(c)]
    n = len(edit)
    if not n:
        return [], 0.0
    times = [None] * n
    matched = 0
    if orig:
        sm = difflib.SequenceMatcher(None, orig, edit, autojunk=False)
        for a, b, size in sm.get_matching_blocks():
            for k in range(size):
                times[b + k] = otime[a + k]
                matched += 1
    # fill the gaps: interpolate between matched neighbours, towards t0 / t1 at the ends
    i = 0
    while i < n:
        if times[i] is not None:
            i += 1
            continue
        j = i
        while j < n and times[j] is None:
            j += 1
        left = times[i - 1] if i > 0 else t0
        right = times[j] if j < n else t1
        span = j - i + 1
        for k in range(i, j):
            times[k] = left + (right - left) * (k - i + (1 if i > 0 else 0)) / span
        i = j
    for i in range(1, n):  # never go backwards
        if times[i] < times[i - 1]:
            times[i] = times[i - 1]
    return times, matched / n


def src_to_out(t, segs, out_end):
    """Map a source time to the clip timeline. segs = [(src_start, src_end, out_start)] of one phrase."""
    for s, e, o in segs:
        if t < s:
            return o  # inside a cut (filler word) or before the phrase: snap to the next kept piece
        if t <= e:
            return o + (t - s)
    return out_end


def schedule(parts, tokens, span, min_ratio=0.55):
    """Start times on the clip timeline for each subtitle line and each word in it.

    parts: the lines of one phrase; tokens[i]: word tokens of line i with char offsets "a" (see render._tokens);
    span: {"out_s", "out_e", "segs", "words", "src"} from render.plan_clip.
    Returns (line_starts, token_starts) or None when the text cannot be aligned well enough.
    """
    words, segs = span.get("words") or [], span.get("segs") or []
    if not words or not segs or not parts:
        return None
    out_s, out_e = span["out_s"], span["out_e"]
    n = len(parts)
    if out_e - out_s < n * MIN_LINE:
        return None
    t0, t1 = span.get("src") or (segs[0][0], segs[-1][1])
    times, ratio = char_times(words, " ".join(parts), t0, t1)
    if not times or ratio < min_ratio:
        return None

    def at(char_index):
        t = times[min(char_index, len(times) - 1)] - LEAD
        return min(max(src_to_out(t, segs, out_e), out_s), out_e)

    # index of each line's / token's first visible character within the joined text
    line_starts, token_starts, base = [], [], 0
    for part, toks in zip(parts, tokens):
        line_starts.append(at(base))
        row = []
        for tk in toks:
            if tk["space"]:
                row.append(None)
                continue
            row.append(at(base + sum(1 for c in part[:tk["a"]] if _keep(c))))
        token_starts.append(row)
        base += sum(1 for c in part if _keep(c))

    line_starts[0] = out_s
    for i in range(1, n):  # keep every line on screen for at least MIN_LINE
        line_starts[i] = max(line_starts[i], line_starts[i - 1] + MIN_LINE)
    for i in range(n - 1, 0, -1):
        line_starts[i] = min(line_starts[i], out_e - (n - i) * MIN_LINE)
    for i, row in enumerate(token_starts):  # words stay inside their line and in order
        lo, hi = line_starts[i], (line_starts[i + 1] if i + 1 < n else out_e)
        prev = lo
        first = True
        for k, t in enumerate(row):
            if t is None:
                continue
            t = lo if first else min(max(t, prev), hi)
            first = False
            row[k] = prev = t
    return line_starts, token_starts
