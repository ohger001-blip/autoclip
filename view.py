"""The copy of the source video that the screen shows.

Most phones now record video that a web page cannot play: HEVC, often HDR with 10 bits a colour. Handed such a
file, the page library converts ALL of it before it shows anything - a minute for a 76 s clip, with the progress
bar already at 100 %, and again every time the work is opened.

So a work whose video the page cannot play gets a small copy for watching (view.mp4: H.264, at most 1280 on the
long side, 30 pictures a second, a key picture every second so that jumping around the timeline is quick). It is
made once - on the graphics card when there is one, 2 s for that clip - while the video is being transcribed.
Cutting, product pictures and rendering always work from the original; the copy runs on the same clock.
"""
import json
import os
import shutil
import subprocess
import threading
import time

from config import APP_DIR

FILE = "view.mp4"
TMP = os.path.join(APP_DIR, "cache", "_view")  # copies of videos whose work does not exist yet
SIDE, FPS = 1280, 30
_VF = (f"fps={FPS},scale='if(gt(iw,ih),min({SIDE},iw),-2)':'if(gt(iw,ih),-2,min({SIDE},ih))':flags=fast_bilinear,"
       "format=yuv420p")
_SOUND = ["-c:a", "aac", "-b:a", "128k", "-ac", "2"]
_CARD = ["-c:v", "h264_nvenc", "-preset", "p3", "-rc", "vbr", "-b:v", "2M", "-maxrate", "3M", "-bufsize", "4M",
         "-g", str(FPS)]
_CPU = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "26", "-maxrate", "3M", "-bufsize", "4M", "-g", str(FPS)]
# (options before the input, encoder): read and written by the graphics card, written by it only, neither
WAYS = ((["-hwaccel", "cuda"], _CARD), ([], _CARD), ([], _CPU))
_LOCK = threading.Lock()  # one copy at a time


def probe(src):
    """{"video": codec, "pix": pixel format, "audio": codec or ""} of a video file; None when it cannot be read."""
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                            "stream=codec_type,codec_name,pix_fmt:stream_disposition=attached_pic", "-of", "json", src],
                           capture_output=True, timeout=30)
        streams = json.loads(r.stdout or b"{}").get("streams") or []
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    video = next((s for s in streams if s.get("codec_type") == "video"
                  and not (s.get("disposition") or {}).get("attached_pic")), None)
    if video is None:
        return None
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None) or {}
    return {"video": video.get("codec_name") or "", "pix": video.get("pix_fmt") or "",
            "audio": audio.get("codec_name") or ""}


def plays_as_is(src):
    """True when a web page plays this file itself (H.264 with 8 bits a colour, AAC or MP3 sound) - and when the
    file cannot be examined, so that nothing is converted on a guess."""
    info = probe(src)
    return info is None or (info["video"] == "h264" and info["pix"] in ("yuv420p", "yuvj420p")
                            and info["audio"] in ("", "aac", "mp3"))


def make(src, out):
    """Write the small copy of `src` to `out` (….mp4). True when it is there."""
    part = out[:-4] + ".part.mp4"
    try:
        for before, encoder in WAYS:
            cmd = ["ffmpeg", "-y", "-v", "error", *before, "-i", src, "-vf", _VF, *encoder, *_SOUND, "-sn", "-dn",
                   "-movflags", "+faststart", part]
            try:
                done = subprocess.run(cmd, capture_output=True).returncode == 0 and os.path.getsize(part) > 1000
            except OSError:
                done = False
            if done:
                os.replace(part, out)
                return True
    finally:
        try:
            if os.path.exists(part):
                os.remove(part)
        except OSError:
            pass
    return False


def path(proj):
    return os.path.join(proj["dir"], FILE)


def shown(proj):
    """The file the screen plays for this work: its small copy when it has one, else the video itself."""
    if os.path.isfile(path(proj)):
        return path(proj)
    src = proj.get("src") or ""
    return src if os.path.isfile(src) else None


def needed(proj):
    """True when the work's video cannot be played by the page and the copy for watching is not made yet."""
    src = proj.get("src") or ""
    return os.path.isfile(src) and not os.path.isfile(path(proj)) and not plays_as_is(src)


def ensure(proj):
    """Make the copy when the work needs one. Returns the file to show (the video itself when that failed)."""
    try:
        if needed(proj):
            with _LOCK:
                if not os.path.isfile(path(proj)):
                    make(proj["src"], path(proj))
    except Exception as e:
        print(f"[AutoClip] ทำสำเนาวิดีโอสำหรับดูไม่ได้: {str(e)[:200]}")
    return shown(proj)


class Early:
    """The copy, started while the video is still being analysed - the work and its folder come later."""

    def __init__(self, src, tmp_dir=None):
        self.src, self.made, self._dropped = src, False, False
        self.tmp = os.path.join(tmp_dir or TMP, f"{os.getpid()}-{time.time_ns()}.mp4")
        self._thread = threading.Thread(target=self._work, name="view-copy", daemon=True)
        self._thread.start()

    def _work(self):
        try:
            if not plays_as_is(self.src):
                os.makedirs(os.path.dirname(self.tmp), exist_ok=True)
                with _LOCK:
                    self.made = not self._dropped and make(self.src, self.tmp)
        except Exception as e:
            print(f"[AutoClip] ทำสำเนาวิดีโอสำหรับดูไม่ได้: {str(e)[:200]}")
        if self._dropped:
            self._remove()

    def _remove(self):
        try:
            if os.path.exists(self.tmp):
                os.remove(self.tmp)
        except OSError:
            pass

    def running(self):
        return self._thread.is_alive()

    def give(self, proj):
        """Wait for the copy and put it into the work. Returns the file to show."""
        self._thread.join()
        if self.made:
            try:
                shutil.move(self.tmp, path(proj))
            except OSError:
                self._remove()
            self.made = False
        return shown(proj)

    def drop(self):
        """No work came of it: the copy is not kept."""
        self._dropped = True
        if not self._thread.is_alive():
            self._remove()


def sweep(tmp_dir=None, max_age_h=6):
    """Copies that were left behind (the program was closed in the middle of an analysis)."""
    tmp_dir = tmp_dir or TMP
    try:
        for name in os.listdir(tmp_dir):
            p = os.path.join(tmp_dir, name)
            if os.path.isfile(p) and time.time() - os.path.getmtime(p) > max_age_h * 3600:
                os.remove(p)
    except OSError:
        pass
