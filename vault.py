"""Secrets kept on this computer: your Gemini key and your Telegram bot's token.

On Windows they're locked with your own Windows sign-in (DPAPI): the file alone is useless to another user of the PC, on
another PC, or in a copy of the folder. On a Mac the file can be read by you only. Files from older versions of Pluto (plain
text) keep working, and on Windows they're locked the first time they're read.

    gemini_key.txt   "win:<base64 of the locked key>" (Windows), or the key itself (a Mac, older versions)
"""
import base64
import ctypes
import os
import sys
import threading

WIN = sys.platform == "win32"
MARK = "win:"  # (a Gemini key or a bot token never has a ':' this early, so it can't be mistaken for one)
_seen, _seen_lock = {}, threading.Lock()  # path -> (time changed, size, secret): unlocked once, not on every request


class _Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.POINTER(ctypes.c_char))]


def dpapi(data, lock):
    """Lock or unlock bytes with your Windows sign-in. OSError if Windows can't (another user's or another PC's)."""
    crypt, kernel = ctypes.WinDLL("crypt32"), ctypes.WinDLL("kernel32")
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    buf = ctypes.create_string_buffer(data, len(data))
    src, out = _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), _Blob()
    do = crypt.CryptProtectData if lock else crypt.CryptUnprotectData
    if not do(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(out)):  # 1: never show a window
        raise OSError("Windows couldn't lock it" if lock else "it belongs to another Windows user or PC")
    try:
        return ctypes.string_at(out.data, out.size)
    finally:
        kernel.LocalFree(ctypes.cast(out.data, ctypes.c_void_p))


def lock(secret):
    """The secret as it's kept on disk: locked on Windows, as it is on a Mac. If Windows can't lock it (very rare), it's
    kept as it is rather than lost."""
    if not secret or not WIN:
        return secret
    try:
        return MARK + base64.b64encode(dpapi(secret.encode("utf-8"), True)).decode("ascii")
    except OSError:
        return secret


def unlock(kept):
    """The secret from what's on disk: plain text (older versions, a Mac) comes back as it is; '' if it was locked by
    another Windows user or on another PC."""
    kept = (kept or "").strip()
    if not kept.startswith(MARK):
        return kept
    if not WIN:
        return ""
    try:
        return dpapi(base64.b64decode(kept[len(MARK):], validate=True), False).decode("utf-8").strip()
    except (OSError, ValueError, UnicodeDecodeError):
        return ""


def write(path, secret):
    """Keep a secret in this file: locked (Windows), readable by you only (a Mac), and written whole or not at all."""
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(lock(secret.strip()))
    os.replace(tmp, path)
    if not WIN:
        os.chmod(path, 0o600)  # (os.replace keeps the new file's 0600, but an old file may have been made wider)
    with _seen_lock:
        _seen.pop(path, None)


def read(path):
    """The secret in this file ('' if there's none). A plain one from an older version is locked in place on Windows."""
    try:
        st = os.stat(path)
    except OSError:
        return ""
    with _seen_lock:
        got = _seen.get(path)
    if got and got[:2] == (st.st_mtime_ns, st.st_size):
        return got[2]
    try:
        with open(path, encoding="utf-8") as f:
            kept = f.read().strip()
    except OSError:
        return ""
    secret = unlock(kept)
    if secret and WIN and not kept.startswith(MARK):
        try:
            write(path, secret)
            st = os.stat(path)
        except OSError:
            pass  # (still works as it was)
    with _seen_lock:
        _seen[path] = (st.st_mtime_ns, st.st_size, secret)
    return secret
