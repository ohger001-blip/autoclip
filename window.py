"""The program's own window.

AutoClip is a web page served by this computer. Shown as a tab of the everyday browser it gets closed by accident
together with that browser. So it is shown in a window of its own: Microsoft Edge in "app" mode - no tabs, no
address bar, its own button on the taskbar - with a profile of its own, apart from the user's browsing.
Without Edge the page opens in the default browser as before.

Closing the window does not stop the program (that is the black console window). Starting the program again while
it runs just brings the window back (see is_running, used at the top of app.py).
"""
import os
import shutil
import subprocess
import threading
import time
import urllib.request
import webbrowser


def find_edge():
    """Path of msedge.exe, or None."""
    found = [shutil.which("msedge")]
    try:
        import winreg

        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                with winreg.OpenKey(hive, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe") as key:
                    found.append(winreg.QueryValue(key, None))
            except OSError:
                pass
    except ImportError:  # not on Windows
        pass
    for root in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LocalAppData")):
        if root:
            found.append(os.path.join(root, "Microsoft", "Edge", "Application", "msedge.exe"))
    return next((p for p in found if p and os.path.isfile(p)), None)


def command(edge, url, profile_dir):
    """How Edge is started for the window: the page as an app, in a profile that belongs to AutoClip.
    (After the computer was switched off with the window open, Edge would offer to "restore pages": not here.)"""
    return [edge, f"--app={url}", f"--user-data-dir={profile_dir}", "--no-first-run", "--no-default-browser-check",
            "--hide-crash-restore-bubble", "--window-size=1500,960"]


def open_window(url, profile_dir, own=True):
    """Show the page: in a window of its own when Edge is there (returns "window"), else - or with own=False - in
    the default browser ("browser")."""
    edge = find_edge() if own else None
    if edge:
        try:
            os.makedirs(profile_dir, exist_ok=True)
            flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            subprocess.Popen(command(edge, url, profile_dir), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, creationflags=flags)
            return "window"
        except OSError:
            pass
    webbrowser.open(url)
    return "browser"


def is_running(url, timeout=1.5):
    """True when AutoClip already answers at `url`."""
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # this computer: never via a proxy
        with opener.open(url, timeout=timeout) as r:
            return r.status == 200 and b"AutoClip" in r.read(200000)
    except Exception:
        return False


def open_when_ready(url, profile_dir, own=True, wait=120):
    """In the background: as soon as the page answers, show it (the server needs a few seconds to start)."""
    def work():
        end = time.time() + wait
        while time.time() < end:
            if is_running(url, 1.0):
                open_window(url, profile_dir, own)
                return
            time.sleep(0.5)

    t = threading.Thread(target=work, name="open-window", daemon=True)
    t.start()
    return t
