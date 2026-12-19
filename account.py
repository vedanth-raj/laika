"""Your Pluto account: sign up, sign in, forgot password, sign out, delete it; and feedback to Pluto's maker.

The account is a mail address and a password, kept by Amazon Cognito (AWS, Mumbai). Nothing else about you is in it: no
name, no chats, no settings, nothing Pluto hears or sees. Pluto works without one; it's only needed to send feedback.

- Your password goes from Pluto's window straight to Amazon over a secure connection. It's never saved or logged.
- What stays on this PC is your mail address and a sign-in key (cache/account.json). On Windows the key is locked with
  your Windows sign-in (DPAPI), so another user or another PC can't use it; on a Mac only you can read the file.
- Feedback goes out only when you press Send: your words, your mail address (so you can be answered), Pluto's version
  and the kind of computer. Nothing is added from your chats or logs.
"""
import base64
import ctypes
import json
import os
import platform
import re
import sys
import threading
import time
import urllib.error
import urllib.request

import paths

HERE = paths.DATA
FILE = os.path.join(HERE, "cache", "account.json")
REGION = "ap-south-1"
CLIENT = "eh2v026vp0pbcfhpii6dfbu3p"  # the app's public number at Amazon Cognito (not a secret: every copy of Pluto has it)
COGNITO = f"https://cognito-idp.{REGION}.amazonaws.com/"
FEEDBACK = "https://si4ccvf2wg.execute-api.ap-south-1.amazonaws.com/feedback"
KINDS = ("idea", "problem", "love", "other")
MAIL = re.compile(r"[^@\s]{1,64}@[^@\s.]+(?:\.[^@\s.]+)+")
MAC = sys.platform == "darwin"
_lock = threading.RLock()
_fresh = {"id": "", "until": 0.0}  # the short-lived pass for sending feedback (memory only)


class Problem(Exception):
    """What went wrong, in plain words. kind: 'confirm' (the code from the mail is still needed), 'signin', 'offline' or ''."""
    def __init__(self, text, kind=""):
        super().__init__(text)
        self.kind = kind


OFFLINE = "I can't reach the sign-in service. Is the internet on?"
WORDS = {  # Cognito's error names -> what you read
    "UsernameExistsException": "There's already an account with that address. Sign in instead.",
    "NotAuthorizedException": "That address and password don't match.",
    "UserNotFoundException": "That address and password don't match.",
    "UserNotConfirmedException": "One more step: type the code from the mail.",
    "CodeMismatchException": "That code isn't right. Check the newest mail.",
    "ExpiredCodeException": "That code is too old. Ask for a new one.",
    "InvalidPasswordException": "The password needs 8 or more characters, with a small letter and a number.",
    "LimitExceededException": "Too many tries. Please wait a little and try again.",
    "TooManyRequestsException": "Too many tries. Please wait a little and try again.",
    "TooManyFailedAttemptsException": "Too many tries. Please wait a little and try again.",
    "CodeDeliveryFailureException": "The mail with the code couldn't be sent. Check the address.",
    "AliasExistsException": "There's already an account with that address. Sign in instead.",
}


# ---- the key, locked to you ----
class _Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.POINTER(ctypes.c_char))]


def _dpapi(data, lock):
    """Lock or unlock bytes with your Windows sign-in."""
    crypt, kernel = ctypes.WinDLL("crypt32"), ctypes.WinDLL("kernel32")
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    buf = ctypes.create_string_buffer(data, len(data))
    src, out = _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), _Blob()
    do = crypt.CryptProtectData if lock else crypt.CryptUnprotectData
    if not do(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(out)):  # 1: never show a window
        raise OSError("Windows couldn't lock the sign-in key" if lock else "the sign-in key belongs to another user or PC")
    try:
        return ctypes.string_at(out.data, out.size)
    finally:
        kernel.LocalFree(ctypes.cast(out.data, ctypes.c_void_p))


def _lock_up(text):
    return "mac:" + text if MAC else "win:" + base64.b64encode(_dpapi(text.encode(), True)).decode()


def _unlock(text):
    kind, _, rest = (text or "").partition(":")
    if kind == "mac":
        return rest
    return _dpapi(base64.b64decode(rest), False).decode() if kind == "win" else ""


def _load():
    try:
        with open(FILE, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(d):
    os.makedirs(os.path.dirname(FILE), exist_ok=True)
    tmp = FILE + ".new"
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        json.dump(d, f)
    os.replace(tmp, FILE)


# ---- talking to Amazon ----
def _post(url, body, headers, timeout=15):
    """(status, answer) of one secure request."""
    if not url.startswith("https://") and not url.startswith("http://127.0.0.1:"):  # (127.0.0.1: the tests' stand-in)
        raise Problem("That address isn't a secure one.")
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"User-Agent": "Pluto", **headers})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read(200_000) or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read(200_000) or b"{}")
        except ValueError:
            return e.code, {}
    except (OSError, ValueError):
        raise Problem(OFFLINE, "offline") from None


def _cognito(action, **body):
    code, got = _post(COGNITO, body, {"Content-Type": "application/x-amz-json-1.1",
                                      "X-Amz-Target": f"AWSCognitoIdentityProviderService.{action}"})
    if code == 200:
        return got
    name = str(got.get("__type") or "").split("#")[-1]
    said = str(got.get("message") or got.get("Message") or "")
    if name == "NotAuthorizedException" and "attempts" in said.lower():
        raise Problem(WORDS["TooManyRequestsException"])
    if name == "InvalidParameterException" and "password" in said.lower():
        raise Problem(WORDS["InvalidPasswordException"])
    if name in ("InvalidParameterException", "NotAuthorizedException") and "confirmed" in said.lower():
        raise Problem("That account is already confirmed. Sign in instead.", "signin")
    raise Problem(WORDS.get(name, "That didn't work. Please try again in a minute."),
                  "confirm" if name == "UserNotConfirmedException" else "signin" if name in ("UsernameExistsException", "AliasExistsException") else "")


def _address(mail):
    mail = str(mail or "").strip()
    if len(mail) > 200 or not MAIL.fullmatch(mail):
        raise Problem("That doesn't look like a mail address.")
    return mail


def _code(code):
    code = re.sub(r"\s", "", str(code or ""))
    if not re.fullmatch(r"\d{6}", code):
        raise Problem("The code is the 6 numbers in the mail.")
    return code


def _password(password):
    password = str(password or "")
    if len(password) < 8 or len(password) > 200 or not re.search(r"[a-z]", password) or not re.search(r"\d", password):
        raise Problem(WORDS["InvalidPasswordException"])
    return password


def sign_up(mail, password):
    """A new account. Amazon mails a code; confirm() with it."""
    mail = _address(mail)
    _cognito("SignUp", ClientId=CLIENT, Username=mail, Password=_password(password), UserAttributes=[{"Name": "email", "Value": mail}])


def confirm(mail, code, password=""):
    """The code from the mail. With the password too, you're signed in right away."""
    _cognito("ConfirmSignUp", ClientId=CLIENT, Username=_address(mail), ConfirmationCode=_code(code))
    if password:
        sign_in(mail, password)


def resend(mail):
    _cognito("ResendConfirmationCode", ClientId=CLIENT, Username=_address(mail))


def sign_in(mail, password):
    mail = _address(mail)
    if not password:
        raise Problem("Type your password.")
    got = _cognito("InitiateAuth", ClientId=CLIENT, AuthFlow="USER_PASSWORD_AUTH",
                   AuthParameters={"USERNAME": mail, "PASSWORD": str(password)}).get("AuthenticationResult") or {}
    if not got.get("RefreshToken"):
        raise Problem("That didn't work. Please try again in a minute.")
    with _lock:
        _keep(got)
        _save({"mail": mail, "key": _lock_up(got["RefreshToken"])})


def forgot(mail):
    _cognito("ForgotPassword", ClientId=CLIENT, Username=_address(mail))


def reset(mail, code, password):
    _cognito("ConfirmForgotPassword", ClientId=CLIENT, Username=_address(mail), ConfirmationCode=_code(code), Password=_password(password))
    sign_in(mail, password)


def _keep(got):
    _fresh.update(id=got.get("IdToken", ""), access=got.get("AccessToken", ""), until=time.time() + int(got.get("ExpiresIn") or 3600) - 120)


def _pass(which="id"):
    """A pass that's good now (made again from the sign-in key when the last one is old)."""
    with _lock:
        if _fresh.get(which) and time.time() < _fresh["until"]:
            return _fresh[which]
        d = _load()
        try:
            key = _unlock(d.get("key", ""))
        except (OSError, ValueError):
            key = ""
        if not key:
            raise Problem("Please sign in first.", "signin")
        try:
            _keep(_cognito("InitiateAuth", ClientId=CLIENT, AuthFlow="REFRESH_TOKEN_AUTH",
                           AuthParameters={"REFRESH_TOKEN": key}).get("AuthenticationResult") or {})
        except Problem as e:
            if str(e) != WORDS["NotAuthorizedException"]:  # the internet, or a bad minute at Amazon: you stay signed in
                raise
            _forget()  # signed out elsewhere, deleted, or a year old
            raise Problem("Please sign in again.", "signin") from None
        return _fresh[which]


def _forget():
    _fresh.clear()
    _fresh.update(id="", until=0.0)
    d = _load()
    _save({"later": d.get("later", False)})


def sign_out():
    """Signed out on this PC, and the sign-in key stops working (if Amazon can be reached)."""
    with _lock:
        try:
            _cognito("RevokeToken", ClientId=CLIENT, Token=_unlock(_load().get("key", "")))
        except (Problem, OSError, ValueError):
            pass
        _forget()


def delete():
    """Your account is gone for good, at Amazon and on this PC."""
    with _lock:
        _cognito("DeleteUser", AccessToken=_pass("access"))
        _forget()


def later():
    """You chose Later: setup doesn't ask again (Pluto Control > Settings > Account is there when you want it)."""
    with _lock:
        _save({**_load(), "later": True})


def status():
    d = _load()
    return {"signed_in": bool(d.get("key")), "mail": d.get("mail", "") if d.get("key") else "", "later": bool(d.get("later"))}


# ---- feedback ----
def _system():
    return f"macOS {platform.mac_ver()[0]} ({platform.machine()})" if MAC else f"{platform.system()} {platform.release()} ({platform.version()})"


def feedback(text, kind="other", stars=None, version=""):
    """Your words to Pluto's maker, by mail. Only when you press Send."""
    text = str(text or "").strip()
    if len(text) < 3:
        raise Problem("Please write a few words.")
    if len(text) > 4000:
        raise Problem("That's a little long: please keep it under 4,000 letters.")
    body = {"text": text, "kind": kind if kind in KINDS else "other", "version": version, "system": _system()}
    if stars in (1, 2, 3, 4, 5):
        body["stars"] = stars
    code, got = _post(FEEDBACK, body, {"Content-Type": "application/json", "Authorization": "Bearer " + _pass()})
    if code == 200 and got.get("ok"):
        return
    if code == 401:
        _fresh["until"] = 0.0
        raise Problem("Please sign in again.", "signin")
    raise Problem(got.get("error") or "It couldn't be sent just now. Please try again in a minute.")
