"""Thai speech-to-text with word timestamps (faster-whisper), cached per file."""
import difflib
import glob
import hashlib
import json
import os
import re
import site
import subprocess
import threading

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
    # "|p": results from before v1.18 have no word probabilities ("p"), so they are not reused
    raw = f"{os.path.basename(path)}|{st.st_size}|{int(st.st_mtime)}|{model_size}|{prompt}|p"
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


_MODELS = {}  # the loaded model stays in memory for as long as the program runs
_LOAD_LOCK = threading.Lock()


def model_on_disk(model_size):
    """True when the Whisper model is on this computer already, so nothing has to be downloaded."""
    if os.path.isdir(str(model_size)):
        return True
    try:
        from faster_whisper.utils import download_model

        download_model(model_size, local_files_only=True)
        return True
    except Exception:
        return False


def _model(model_size, device, compute, log=print, progress=None):
    """The model, loaded into memory once per program run. A second caller waits for a load that is going on
    (the one started when the program opens, see preload) instead of loading the model again."""
    key = (model_size, device, compute)
    if key not in _MODELS:
        if progress:
            where = "การ์ดจอ" if device == "cuda" else "CPU"
            progress(0.02, f"เตรียมโมเดลถอดเสียง ({where}) — ไฟล์อยู่ในเครื่องแล้ว ไม่ได้ดาวน์โหลดใหม่ รอสักครู่"
                     if model_on_disk(model_size) else
                     "ดาวน์โหลดโมเดลถอดเสียง Whisper ~3 GB — ครั้งแรกครั้งเดียว อาจนานหลายนาที")
        with _LOAD_LOCK:
            if key not in _MODELS:
                from faster_whisper import WhisperModel

                log(f"โหลดโมเดล Whisper {model_size} ({device})…")
                _MODELS[key] = WhisperModel(model_size, device=device, compute_type=compute)
    return _MODELS[key]


def preload(model_size, log=print):
    """Load the model in the background while the program starts, so the first analysis does not wait for it.
    Only when the model is on disk already: the first download stays where the user sees it, in the analysis."""
    def work():
        try:
            if not model_on_disk(model_size):
                return
            _add_cuda_dlls()
            _model(model_size, "cuda", "float16", log)
            log("โมเดลถอดเสียงพร้อมใช้แล้ว")
        except Exception as e:  # e.g. no usable GPU: the analysis sorts that out itself (it falls back to the CPU)
            log(f"โหลดโมเดลถอดเสียงรอไว้ไม่ได้ ({str(e)[:120]}) จะโหลดตอนวิเคราะห์แทน")

    t = threading.Thread(target=work, name="whisper-preload", daemon=True)
    t.start()
    return t


def _run(audio, model_size, device, compute, prompt, log, progress):
    model = _model(model_size, device, compute, log, progress)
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
            words.append({"s": round(w.start, 3), "e": round(w.end, 3), "t": w.word, "seg": seg.id,
                          "p": round(float(w.probability), 3)})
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
# A price or a long number is often said slowly, with a pause to think in the middle ("12," ... "500 บาท"). The parts
# stay in one phrase, so the pause is kept as spoken and nothing can be selected or cut halfway through the number.
_NUM_PAUSE = 2.5    # seconds: a longer silence inside a number is cut like any other
_NUM = "ศูนย์|หนึ่ง|เอ็ด|สอง|ยี่|สาม|สี่|ห้า|หก|เจ็ด|แปด|เก้า|สิบ|ร้อย|พัน|หมื่น|แสน|ล้าน"
_NUM_WORD = re.compile(f"(?:{_NUM})+")
_NUM_UNIT = ("บาท", "เปอร์เซ็นต์", "%")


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


def _same_number(left, right):
    """Whether the text on the right goes on with the number the text on the left ends in (or is its unit)."""
    a, b = left.rstrip(), right.lstrip()
    if not a or not b:
        return False
    digits = a[-1].isdigit() or (a[-1] in ",." and a[-2:-1].isdigit())
    if digits and b[0].isdigit():  # "12," + "500", "12" + "500" - but "500" + " 2 ชิ้น" are two numbers
        return a[-1] in ",." or (a == left and b == right)
    if not digits and not _NUM_WORD.fullmatch(_tokens(a[-24:])[-1]):
        return False
    return b[0].isdigit() or b.startswith(_NUM_UNIT) or bool(_NUM_WORD.fullmatch(_tokens(b[:24])[0]))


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
    stretches, ws = [], _retime(words, gap)
    for i, w in enumerate(ws):
        prev = stretches[-1][-1] if stretches else None
        if prev and (not _pause(prev, w, gap) or not _may_cut(prev["t"], w["t"])
                     or (w["s"] - prev["e"] <= _NUM_PAUSE
                         and _same_number(_text(stretches[-1][-12:]), _text(ws[i:i + 12])))):
            stretches[-1].append(w)
        else:
            stretches.append([w])
    phrases = []
    for stretch in stretches:
        cur, units = [], _units(stretch)
        for k, unit in enumerate(units):
            if cur and (unit[-1]["e"] - cur[0]["s"] > max_len or unit[0]["seg"] != cur[-1]["seg"]):
                ahead = [w for u in units[k:k + 3] for w in u]
                if unit[-1]["e"] - cur[0]["s"] > 2 * max_len or not _same_number(_text(cur[-12:]), _text(ahead)):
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


# ---------------------------------------------------------------- words Whisper was not sure about
def unsure_spans(words, below=0.6):
    """[(start, end)] in the text the words spell: the words Whisper gave a low probability ("p", new in v1.18)."""
    text, probs = _text(words), []
    for i, w in enumerate(words):
        if w.get("p") is None:
            return []
        # the first piece after a silence scores low whatever was said: it tells nothing
        first = i == 0 or words[i - 1]["seg"] != w["seg"]
        probs += [None if first else w["p"]] * len(w["t"])
    toks, pos = [], 0
    for tok in _tokens(text):
        got = [p for p in probs[pos:pos + len(tok)] if p is not None]
        toks.append([pos, pos + len(tok), tok, bool(tok.strip()) and bool(got) and min(got) < below])
        pos += len(tok)
    spans = []
    for k, (a, b, tok, low) in enumerate(toks):
        if not low:
            continue
        # a name the dictionary does not have comes out of the tokenizer in pieces: mark all of it
        while k > 0 and toks[k - 1][2].strip() and not toks[k - 1][2].isascii() and not _known(toks[k - 1][2]):
            k -= 1
            a = toks[k][0]
        j = next(i for i, t in enumerate(toks) if t[1] == b)
        while j + 1 < len(toks) and toks[j + 1][2].strip() and not toks[j + 1][2].isascii() and not _known(toks[j + 1][2]):
            j += 1
            b = toks[j][1]
        if spans and a <= spans[-1][1]:
            spans[-1] = (spans[-1][0], max(b, spans[-1][1]))
        else:
            spans.append((a, b))
    return spans


def unsure_in(words, text, below=0.6):
    """The unsure words that still stand in the subtitle text as they were heard: [(start, end)] in `text`."""
    spans = unsure_spans(words, below)
    if not spans:
        return []
    blocks = difflib.SequenceMatcher(None, _text(words), text, autojunk=False).get_matching_blocks()
    out = []
    for a, b in spans:
        for m in blocks:
            if m.a <= a and b <= m.a + m.size:
                out.append((a - m.a + m.b, b - m.a + m.b))
                break
    return out
