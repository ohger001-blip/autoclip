"""Sound effects. Put your own whoosh/pop/ding (.wav/.mp3) in sfx/ to replace the generated defaults."""
import glob
import os
import subprocess

GENERATORS = {
    # fast filtered-noise swoosh
    "whoosh": ["-f", "lavfi", "-i", "anoisesrc=d=0.5:c=pink:a=0.7",
               "-af", "highpass=f=300,lowpass=f=4000,afade=t=in:d=0.3:curve=exp,afade=t=out:st=0.3:d=0.2"],
    # pitch-drop pop
    "pop": ["-f", "lavfi", "-i", "aevalsrc='0.8*sin(2*PI*(500+2500*exp(-40*t))*t)*exp(-28*t)':d=0.18:s=48000"],
    # two-tone bell
    "ding": ["-f", "lavfi", "-i", "aevalsrc='0.5*sin(2*PI*1568*t)*exp(-5*t)+0.3*sin(2*PI*2093*t)*exp(-6*t)':d=0.9:s=48000"],
}


def ensure_sfx(sfx_dir, log=print):
    os.makedirs(sfx_dir, exist_ok=True)
    found = {}
    for name, args in GENERATORS.items():
        existing = sorted(glob.glob(os.path.join(sfx_dir, name + ".*")))
        if existing:
            found[name] = existing[0]
            continue
        out = os.path.join(sfx_dir, name + ".wav")
        cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *args, "-ac", "2", "-ar", "48000", out]
        try:
            subprocess.run(cmd, check=True)
            found[name] = out
        except Exception as e:
            log(f"สร้างเสียง {name} ไม่สำเร็จ: {e}")
    return found
