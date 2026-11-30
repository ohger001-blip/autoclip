"""Thai speech-to-text with word timestamps (faster-whisper), cached per file."""
import glob
import hashlib
import json
import os
import site


def _add_cuda_dlls():
    """On Windows, make pip-installed CUDA libs (nvidia-cublas/cudnn) loadable."""
    if os.name != "nt":
        return
    dirs = site.getsitepackages() + [site.getusersitepackages()]
    for sp in dirs:
        for d in glob.glob(os.path.join(sp, "nvidia", "*", "bin")):
            try:
                os.add_dll_directory(d)
            except OSError:
                pass
            os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")


def _cache_key(path, model_size, prompt):
    st = os.stat(path)
    raw = f"{os.path.basename(path)}|{st.st_size}|{int(st.st_mtime)}|{model_size}|{prompt}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _run(path, model_size, device, compute, prompt, log):
    from faster_whisper import WhisperModel

    log(f"โหลดโมเดล Whisper {model_size} ({device})…")
    model = WhisperModel(model_size, device=device, compute_type=compute)
    segments, info = model.transcribe(
        path,
        language="th",
        word_timestamps=True,
        vad_filter=True,
        vad_parameters={"min_silence_duration_ms": 300},
        initial_prompt=prompt or None,
        condition_on_previous_text=False,
    )
    words = []
    last_report = 0
    for seg in segments:
        for w in seg.words or []:
            words.append({"s": round(w.start, 3), "e": round(w.end, 3), "t": w.word, "seg": seg.id})
        if seg.end - last_report > 60:
            last_report = seg.end
            log(f"  ถอดเสียงถึงนาทีที่ {seg.end / 60:.1f} / {info.duration / 60:.1f}")
    return words


def transcribe(path, cache_dir, model_size="large-v3", prompt="", log=print):
    os.makedirs(cache_dir, exist_ok=True)
    cache = os.path.join(cache_dir, _cache_key(path, model_size, prompt) + ".json")
    if os.path.exists(cache):
        log("ใช้ผลถอดเสียงเดิมจากแคช")
        with open(cache, encoding="utf-8") as f:
            return json.load(f)

    _add_cuda_dlls()
    try:
        words = _run(path, model_size, "cuda", "float16", prompt, log)
    except Exception as e:  # missing CUDA/cuDNN → fall back to CPU
        log(f"ใช้ GPU ไม่ได้ ({str(e)[:120]}) → เปลี่ยนไปใช้ CPU (ช้ากว่า)")
        words = _run(path, model_size, "cpu", "int8", prompt, log)

    with open(cache, "w", encoding="utf-8") as f:
        json.dump(words, f, ensure_ascii=False)
    return words


def build_phrases(words, gap=0.35, max_len=7.0):
    """Group words into short phrases split at pauses — the unit Claude selects."""
    phrases, cur = [], []
    for w in words:
        if cur and (w["s"] - cur[-1]["e"] > gap or w["e"] - cur[0]["s"] > max_len or w["seg"] != cur[-1]["seg"]):
            phrases.append(cur)
            cur = []
        cur.append(w)
    if cur:
        phrases.append(cur)
    out = []
    for i, ws in enumerate(phrases):
        text = "".join(w["t"] for w in ws).strip()
        if text:
            out.append({"id": i, "s": ws[0]["s"], "e": ws[-1]["e"], "text": text, "words": ws})
    for i, p in enumerate(out):  # re-number densely
        p["id"] = i
    return out
