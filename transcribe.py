"""Thai speech-to-text with word timestamps (faster-whisper), cached per file."""
import glob
import hashlib
import json
import os
import site
import subprocess

import numpy as np


_DLL_DIRS = set()  # added once: this runs before every transcription, and PATH has a length limit


def _add_cuda_dlls():
    """On Windows, make pip-installed CUDA libs (nvidia-cublas/cudnn) loadable."""
    if os.name != "nt":
        return
    dirs = site.getsitepackages() + [site.getusersitepackages()]
    for sp in dirs:
        for d in glob.glob(os.path.join(sp, "nvidia", "*", "bin")):
            if d in _DLL_DIRS:
                continue
            _DLL_DIRS.add(d)
            try:
                os.add_dll_directory(d)
            except OSError:
                pass
            os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")


def _cache_key(path, model_size, prompt):
    st = os.stat(path)
    raw = f"{os.path.basename(path)}|{st.st_size}|{int(st.st_mtime)}|{model_size}|{prompt}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def load_audio(path, sr=16000):
    """Decode audio with ffmpeg into 16 kHz mono float32 (avoids PyAV version issues)."""
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", path, "-vn", "-ac", "1", "-ar", str(sr),
           "-f", "s16le", "-"]
    r = subprocess.run(cmd, capture_output=True)
    if r.returncode != 0:
        err = r.stderr.decode("utf-8", "replace")
        if "does not contain any stream" in err:  # ffmpeg's way of saying there is no audio track
            raise RuntimeError("วิดีโอนี้ไม่มีเสียง จึงถอดคำพูดไม่ได้")
        raise RuntimeError("อ่านเสียงจากไฟล์ไม่ได้: " + err[-300:])
    return np.frombuffer(r.stdout, np.int16).astype(np.float32) / 32768.0


_MODELS = {}  # keep the loaded model in memory between runs


def _run(audio, model_size, device, compute, prompt, log, progress):
    from faster_whisper import WhisperModel

    key = (model_size, device, compute)
    if key not in _MODELS:
        progress(0.02, f"โหลดโมเดล Whisper ({device}) — ครั้งแรกต้องดาวน์โหลด ~3 GB อาจนานหลายนาที")
        log(f"โหลดโมเดล Whisper {model_size} ({device})…")
        _MODELS[key] = WhisperModel(model_size, device=device, compute_type=compute)
    model = _MODELS[key]
    progress(0.04, "เริ่มถอดเสียง…")
    segments, info = model.transcribe(
        audio,
        language="th",
        word_timestamps=True,
        vad_filter=True,
        vad_parameters={"min_silence_duration_ms": 300},
        initial_prompt=prompt or None,
        condition_on_previous_text=False,
    )
    total = max(info.duration, 1.0)
    words = []
    last_report = 0
    for seg in segments:
        for w in seg.words or []:
            words.append({"s": round(w.start, 3), "e": round(w.end, 3), "t": w.word, "seg": seg.id})
        progress(min(seg.end / total, 1.0), f"ถอดเสียง {seg.end / 60:.1f} / {total / 60:.1f} นาที")
        if seg.end - last_report > 60:
            last_report = seg.end
            log(f"  ถอดเสียงถึงนาทีที่ {seg.end / 60:.1f} / {total / 60:.1f}")
    return words


def transcribe(path, cache_dir, model_size="large-v3", prompt="", log=print, progress=None):
    progress = progress or (lambda frac, desc="": None)
    os.makedirs(cache_dir, exist_ok=True)
    cache = os.path.join(cache_dir, _cache_key(path, model_size, prompt) + ".json")
    if os.path.exists(cache):
        log("ใช้ผลถอดเสียงเดิมจากแคช")
        with open(cache, encoding="utf-8") as f:
            return json.load(f)

    progress(0.0, "แยกเสียงจากวิดีโอ…")
    audio = load_audio(path)
    _add_cuda_dlls()
    try:
        words = _run(audio, model_size, "cuda", "float16", prompt, log, progress)
    except Exception as e:  # missing CUDA/cuDNN → fall back to CPU
        log(f"ใช้ GPU ไม่ได้ ({str(e)[:160]}) → เปลี่ยนไปใช้ CPU (ช้ากว่า 5–10 เท่า)")
        words = _run(audio, model_size, "cpu", "int8", prompt, log, progress)

    with open(cache, "w", encoding="utf-8") as f:
        json.dump(words, f, ensure_ascii=False)
    return words


# ---------------------------------------------------------------- phrases
# For Thai, Whisper's "words" are fragments of a few letters ("น" + "้" + "ำ" + "หน" + ...), so where one ends says
# nothing about where a word ends. A pause in the speech is trusted as a place to cut, unless what stands beside it
# cannot be a whole word; where nobody pauses, the Thai dictionary tells where the words end.
_DEPENDENT = set("ะัาำิีึืฺุูๅๆ็่้๊๋์ํ๎ฯ")  # never the first character of a word
_LEADING = set("เแโใไ")                        # never the last one
_STRAY = 3          # letters: a longer piece before a pause is not a slip of Whisper's timing
_STRAY_TIME = 0.15  # seconds given to a piece that is moved next to the rest of its word
_MAX_WORD = 3.0     # seconds: a longer "word" is a transcription glitch and may be cut inside


def _text(ws):
    return "".join(w["t"] for w in ws)


def _tokens(text):
    from pythainlp.tokenize import word_tokenize

    # (the safe variant looks at a window at a time: needed for long stretches, a little less exact)
    return word_tokenize(text, engine="newmm" if len(text) <= 400 else "newmm-safe", keep_whitespace=True)


def _lone(token):
    """A single Thai consonant: what is left of a word that has been cut ("ณ" is a word)."""
    return len(token) == 1 and "ก" <= token <= "ฮ" and token != "ณ"


def _known(token):
    from pythainlp.corpus import thai_words

    return not _lone(token) and token in thai_words()


def _may_cut(left, right):
    """Whether the letters allow a cut between two texts (Thai vowels and tone marks, digits, Latin words)."""
    if not left or not right:
        return True
    a, b = left[-1], right[0]
    if a.isascii() and b.isascii() and a.isalnum() and b.isalnum():
        return False
    return b not in _DEPENDENT and a not in _LEADING


def _pause(a, b, gap):
    return b["s"] - a["e"] > gap


def _stray(ws, i, gap):
    """The pause before ws[i]: how many pieces on its left belong to the word on its right, and the other way round.

    Whisper often times the first letter of a word at the end of the previous speech, before the silence."""
    lo = i - 1
    while lo > 0 and i - lo < 40 and not _pause(ws[lo - 1], ws[lo], gap):
        lo -= 1
    hi = i + 1
    while hi < len(ws) and hi - i < 40 and not _pause(ws[hi - 1], ws[hi], gap):
        hi += 1
    left, right = _text(ws[lo:i]), _text(ws[i:hi])
    if not left.strip() or not right.strip() or right[0].isspace():
        return 0, 0
    if left[-1].isascii() or right[0].isascii():
        return 0, 0  # "99" + "0" can really be said apart: kept together (see _may_cut), times untouched

    k = i  # the beginning of a Whisper segment, cut off from the rest of it
    while k > lo and ws[k - 1]["seg"] == ws[i]["seg"]:
        k -= 1
    head = _text(ws[k:i]).strip()
    if 0 < len(head) <= _STRAY and (k == 0 or ws[k - 1]["seg"] != ws[i]["seg"]) and not _known(head):
        return i - k, 0

    if not _may_cut(left, right):  # inside a syllable: the smaller part of that word moves
        end, a, b = 0, 1, 0
        for tok in _tokens(left + right):
            start, end = end, end + len(tok)
            if start < len(left) < end:
                a, b = len(left) - start, end - len(left)
                break
        n, count, step = min(a, b) if b else a, 0, 0
        back = not b or a <= b
        while n > 0 and (lo < i - count if back else i + count < hi):
            step = len((ws[i - count - 1] if back else ws[i + count])["t"])
            n, count = n - step, count + 1
        return (count, 0) if back else (0, count)

    toks = _tokens(left)
    if _lone(toks[-1]) and ws[i - 1]["t"].strip() == toks[-1] and ws[i - 1]["seg"] == ws[i]["seg"]:
        rest = [t for t in toks[:-1] if not t.isspace()]
        join, alone = _tokens(toks[-1] + right)[0], _tokens(right)[0]
        # it completes a word on the right, and there is nothing on the left it could be the end of
        if (not rest or _known(rest[-1])) and _known(join) and len(join) > len(alone):
            return 1, 0

    k = i  # a last consonant, cut off from the word before it
    while k < hi and ws[k]["seg"] == ws[i]["seg"]:
        k += 1
    if _lone(_text(ws[i:k]).strip()) and (k == len(ws) or ws[k]["seg"] != ws[i]["seg"]):
        return 0, k - i
    return 0, 0


def _retime(words, gap):
    """A copy of the words in which pieces timed on the wrong side of a pause stand next to the rest of their word."""
    ws = [dict(w) for w in words]
    for i in range(1, len(ws)):
        if not _pause(ws[i - 1], ws[i], gap):
            continue
        before, after = _stray(ws, i, gap)
        if before:
            part, at, step = ws[i - before:i], ws[i]["s"] - _STRAY_TIME, _STRAY_TIME / before
        elif after:
            part, at, step = ws[i:i + after], ws[i - 1]["e"], _STRAY_TIME / after
        else:
            continue
        for k, w in enumerate(part):
            w["s"], w["e"] = round(at + k * step, 3), round(at + (k + 1) * step, 3)
    return ws


def _units(ws):
    """The pieces of one stretch of speech put together into words: [[piece, ...], ...]"""
    ends, pos, prev = set(), 0, ""
    for tok in _tokens(_text(ws)):
        if not _may_cut(prev, tok) or (_lone(tok) and prev and not prev.isspace()):
            ends.discard(pos)  # the rest of a word the dictionary does not have
        pos += len(tok)
        ends.add(pos)
        prev = tok
    units, cur, pos = [], [], 0
    for w in ws:
        cur.append(w)
        pos += len(w["t"])
        if pos in ends:
            units.append(cur)
            cur = []
    if cur:
        units.append(cur)
    out = []
    for unit in units:
        part = [unit[0]]
        for w in unit[1:]:
            if unit[-1]["e"] - unit[0]["s"] > _MAX_WORD and _may_cut(part[-1]["t"], w["t"]):
                out.append(part)
                part = []
            part.append(w)
        out.append(part)
    return out


def build_phrases(words, gap=0.35, max_len=7.0):
    """Group words into short phrases split at pauses, never inside a word — the unit Claude selects."""
    stretches = []
    for w in _retime(words, gap):
        prev = stretches[-1][-1] if stretches else None
        if prev and (not _pause(prev, w, gap) or not _may_cut(prev["t"], w["t"])):
            stretches[-1].append(w)
        else:
            stretches.append([w])
    phrases = []
    for stretch in stretches:
        cur = []
        for unit in _units(stretch):
            if cur and (unit[-1]["e"] - cur[0]["s"] > max_len or unit[0]["seg"] != cur[-1]["seg"]):
                phrases.append(cur)
                cur = []
            cur = cur + unit
        phrases.append(cur)
    out = []
    for i, ws in enumerate(phrases):
        text = "".join(w["t"] for w in ws).strip()
        if text:
            out.append({"id": i, "s": ws[0]["s"], "e": ws[-1]["e"], "text": text, "words": ws})
    for i, p in enumerate(out):  # re-number densely
        p["id"] = i
    return out
