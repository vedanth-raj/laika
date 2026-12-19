"""What this computer doesn't let Pluto do yet, for the card in Pluto Control (16 Dec 2026, asked for: "until all the
permissions are allowed it should show pending permission access in Pluto Control").

  a Mac     the microphone, Accessibility (click and type), Screen & System Audio Recording (see), and the camera if its eyes use it
  Windows   the microphone, and the camera if its eyes use it. Windows lets a program click, type and see the screen without asking.

pending() says what's missing, in plain words; ask() opens the right page of the computer's own settings. Only you can switch
anything on there: nothing here changes a setting.
"""
import os
import subprocess
import sys
import threading
import time

import paths

MAC = sys.platform == "darwin"
HERE = paths.APP
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
log = print  # (Pluto puts its own here)

MAC_PAGE = "x-apple.systempreferences:com.apple.preference.security?Privacy_"
OFF_ON = " Already on there? Switch it off and on again."
WORDS = {
    "mic": ("Microphone", "so Pluto can hear \"Hey Pluto\""),
    "click": ("Accessibility", "so Pluto can click and type for you"),
    "see": ("Screen & System Audio Recording", "so Pluto can see the screen when you ask about it"),
    "camera": ("Camera", "so Pluto's eyes can see what you show it, only while you talk"),
}
HOW = {
    "mic": "Switch Pluto on under Microphone.", "click": "Switch Pluto on under Accessibility." + OFF_ON,
    "see": "Switch Pluto on under Screen & System Audio Recording." + OFF_ON, "camera": "Switch Pluto on under Camera.",
} if MAC else {
    "mic": "Switch on \"Microphone access\" and \"Let desktop apps access your microphone\".",
    "camera": "Switch on \"Camera access\" and \"Let desktop apps access your camera\".",
}


# ---- Windows: the switches in Settings > Privacy & security ----
STORE = r"SOFTWARE\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore"


def _reg(root, path, name="Value"):
    import winreg
    try:
        with winreg.OpenKey(getattr(winreg, root), path) as k:
            return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return None  # not set: Windows then allows it


def _windows_allows(what):
    """Do Windows' own switches let a desktop program use this? what: 'microphone' or 'webcam'."""
    if _reg("HKEY_LOCAL_MACHINE", r"SOFTWARE\Policies\Microsoft\Windows\AppPrivacy",
            "LetAppsAccessMicrophone" if what == "microphone" else "LetAppsAccessCamera") == 2:
        return False  # switched off by whoever manages this PC
    leaf = paths.PACKAGED or "NonPackaged"
    spots = (("HKEY_LOCAL_MACHINE", f"{STORE}\\{what}"), ("HKEY_CURRENT_USER", f"{STORE}\\{what}"), ("HKEY_CURRENT_USER", f"{STORE}\\{what}\\{leaf}"))
    return all(str(_reg(root, path) or "Allow").lower() != "deny" for root, path in spots)


# ---- a Mac: System Settings > Privacy & Security ----
_capture = None


def _media(kind):
    """macOS's answer for the microphone ('soun') or the camera ('vide'): 0 not asked yet, 1 or 2 no, 3 yes; None if it can't be asked."""
    global _capture
    try:
        if _capture is None:
            import objc
            objc.loadBundle("AVFoundation", {}, bundle_path="/System/Library/Frameworks/AVFoundation.framework")
            objc.registerMetaDataForSelector(b"AVCaptureDevice", b"requestAccessForMediaType:completionHandler:", {"arguments": {3: {
                "callable": {"retval": {"type": b"v"}, "arguments": {0: {"type": b"^v"}, 1: {"type": b"Z"}}}}}})
            _capture = objc.lookUpClass("AVCaptureDevice")
        return int(_capture.authorizationStatusForMediaType_(kind))
    except Exception as e:  # noqa: BLE001  (an older Mac, or no PyObjC: then it isn't counted as missing)
        log("permissions: the Mac can't say", kind, repr(e)[:100])
        return None


_fresh = {"t": 0.0, "click": False, "see": False, "busy": False}


def _anew(what):
    """May a newly started Pluto do this ('click' or 'see')? macOS may tell a running program only what was allowed when it
    started (on the test Mac, 16 Dec, that was clicking), so a small program of Pluto's own asks again, every few seconds
    while something is missing."""
    def look():
        try:
            out = subprocess.run([sys.executable, "-c", "import mac_parts; print(int(mac_parts.trusted()), int(mac_parts.may_see()))"],
                                 cwd=HERE, capture_output=True, text=True, timeout=20).stdout.split()
            if len(out) == 2:
                _fresh["click"], _fresh["see"] = out[0] == "1", out[1] == "1"
        except (OSError, subprocess.SubprocessError):
            pass
        finally:
            _fresh.update(t=time.time(), busy=False)
    if not _fresh["busy"] and time.time() - _fresh["t"] > 4:
        _fresh["busy"] = True
        threading.Thread(target=look, daemon=True).start()
    return bool(_fresh[what])


def states(eyes_camera=False):
    """{id: 'ok' | 'ask' (never asked yet) | 'off' | 'restart' (allowed, once Pluto has started again)}, in the order shown."""
    out = {}
    if MAC:
        import mac_parts
        for what, kind in (("mic", "soun"), ("camera", "vide")):
            if what == "mic" or eyes_camera:
                got = _media(kind)
                out[what] = "ok" if got in (3, None) else "ask" if got == 0 else "off"
        if mac_parts._frameworks() is not None:
            for what, allowed in (("click", mac_parts.trusted()), ("see", mac_parts.may_see())):
                out[what] = "ok" if allowed else "restart" if _anew(what) else "off"
        return {k: out[k] for k in ("mic", "click", "see", "camera") if k in out}
    out["mic"] = "ok" if _windows_allows("microphone") else "off"
    if eyes_camera:
        out["camera"] = "ok" if _windows_allows("webcam") else "off"
    return out


_last = {"t": 0.0, "eyes": None, "got": {"all": 0, "pending": []}}


def pending(eyes_camera=False, now=False):
    """For Pluto Control: {'all': how many there are, 'pending': [{id, name, why, how, state}]}. Looked up at most every two
    seconds (the page asks more often than that)."""
    if not now and _last["eyes"] == eyes_camera and time.time() - _last["t"] < 2:
        return _last["got"]
    try:
        st = states(eyes_camera)
    except Exception as e:  # noqa: BLE001  (a fault here mustn't take the panel down, or claim something is missing)
        log("permissions: couldn't check", repr(e)[:120])
        st = {}
    got = {"all": len(st), "pending": [{"id": k, "name": WORDS[k][0], "why": WORDS[k][1], "how": HOW.get(k, ""), "state": v} for k, v in st.items() if v != "ok"]}
    _last.update(t=time.time(), eyes=eyes_camera, got=got)
    return got


def ask(what):
    """You pressed Allow: the computer's own question if it hasn't been asked yet, else the right page of its settings.
    False if it couldn't be opened."""
    if what not in WORDS:
        return False
    _last["t"] = 0.0
    try:
        if MAC:
            import mac_parts
            if what in ("mic", "camera"):
                kind = "soun" if what == "mic" else "vide"
                if _media(kind) == 0:  # macOS asks, in Pluto's name
                    _capture.requestAccessForMediaType_completionHandler_(kind, lambda yes: None)
                    return True
                page = "Microphone" if what == "mic" else "Camera"
            elif what == "click":
                mac_parts.trusted(ask=True)  # (puts Pluto in that page's list)
                page = "Accessibility"
            else:
                mac_parts.may_see(ask=True)
                page = "ScreenCapture"
            return subprocess.run(["open", MAC_PAGE + page], capture_output=True, timeout=15).returncode == 0
        os.startfile("ms-settings:privacy-" + ("microphone" if what == "mic" else "webcam"))
        return True
    except Exception as e:  # noqa: BLE001
        log("permissions: couldn't open the settings page", what, repr(e)[:120])
        return False
