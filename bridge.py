"""Pluto's side of the Pluto Bridge Chrome extension: control a tab in YOUR Chrome (your logins).

Pluto runs a WebSocket server on 127.0.0.1 only. The extension connects with a secret token (stored in the
extension's config.js, git-ignored), and must come from a chrome-extension:// origin, so websites cannot use it.
ExtPage has the same methods as cdp.Page, so the browser agent works unchanged.
"""
import itertools
import json
import os
import re
import secrets
import site
import sys
import threading
import time
import urllib.parse

try:
    from websockets.sync.server import serve
except ImportError:  # Pluto's voice environment: borrow 'websockets' from the main Python install
    for p in (os.path.join(sys.base_prefix, "Lib", "site-packages"), site.getusersitepackages()):
        if os.path.isdir(os.path.join(p, "websockets")) and p not in sys.path:
            sys.path.append(p)
    from websockets.sync.server import serve

import cdp
import paths

HERE = paths.DATA
EXT = os.path.join(HERE, "pluto-bridge-extension")
PORT = 47820
SEEN = os.path.join(HERE, "cache", "bridge_seen")  # the extension has connected at least once on this computer


def seen():
    """Has the Pluto Bridge extension ever connected here? (No: Chrome isn't linked, so Pluto works in it on the screen.)"""
    return os.path.exists(SEEN)


def token():
    """The shared secret, created once and written into the extension's config.js."""
    paths.ensure_data()
    cfg = os.path.join(EXT, "config.js")
    if os.path.exists(cfg):
        txt = open(cfg, encoding="utf-8").read()
        if '"token": "' in txt:
            return txt.split('"token": "')[1].split('"')[0]
    tok = secrets.token_urlsafe(32)
    os.makedirs(EXT, exist_ok=True)
    with open(cfg, "w", encoding="utf-8") as f:
        f.write("// Created by Pluto. Secret: keep private (git-ignored). Change it by deleting this file and restarting Pluto,\n"
                "// then reload the extension in chrome://extensions.\n"
                f'const PLUTO = {{"port": {PORT}, "token": "{tok}"}};\n')
    return tok


# What the extension says about a tab it no longer has. It forgets one in two cases only: you closed the tab, or pressed
# Cancel on Chrome's "started debugging this browser" bar (or it was restarted itself: then 'link' has changed).
GONE = re.compile(r"may only control tabs it opened|you closed Pluto's tab|you stopped Pluto controlling|No tab with (?:given )?id", re.I)


class Bridge:
    link = 0  # which connection to Chrome this is (a restarted extension or browser makes a new one)

    def __init__(self, log=lambda *a: None):
        self.log, self.tok = log, token()
        self.conn, self.waiting, self.ids, self.lock = None, {}, itertools.count(1), threading.Lock()

    def start(self):
        threading.Thread(target=self._serve, daemon=True).start()
        threading.Thread(target=self._keepalive, daemon=True).start()
        return self

    def _serve(self):
        try:
            with serve(self._handler, "127.0.0.1", PORT, max_size=32 * 1024 * 1024) as server:
                server.serve_forever()
        except OSError as e:
            self.log("bridge: cannot listen", repr(e)[:100])

    def _handler(self, ws):
        path, origin = ws.request.path or "", ws.request.headers.get("Origin", "")
        given = urllib.parse.parse_qs(urllib.parse.urlparse(path).query).get("token", [""])[0]
        # the token exactly (not just somewhere in the address), compared in constant time
        if not secrets.compare_digest(given.encode(), self.tok.encode()) or not origin.startswith("chrome-extension://"):
            self.log("bridge: refused a connection", origin[:60])
            ws.close(1008, "not allowed")
            return
        self.conn, self.link = ws, self.link + 1
        self.log("bridge: your Chrome is connected")
        if not seen():
            try:  # remembered: with Chrome closed later, Pluto opens it and waits for the extension (never otherwise)
                os.makedirs(os.path.dirname(SEEN), exist_ok=True)
                open(SEEN, "w").close()
            except OSError:
                pass
        try:
            for raw in ws:
                m = json.loads(raw)
                w = self.waiting.get(m.get("id"))
                if w:
                    w["reply"] = m
                    w["event"].set()
        except Exception:
            pass
        finally:
            if self.conn is ws:
                self.conn = None
                self.log("bridge: Chrome disconnected")

    def _keepalive(self):  # also keeps the extension's background worker awake
        while True:
            time.sleep(20)
            if self.conn:
                try:
                    self.request({"op": "ping"}, timeout=10)
                except Exception:
                    pass

    def connected(self):
        return self.conn is not None

    def request(self, payload, timeout=60):
        conn = self.conn
        if not conn:
            raise RuntimeError("the Pluto Bridge extension is not connected")
        i = next(self.ids)
        w = {"event": threading.Event()}
        self.waiting[i] = w
        try:
            with self.lock:
                conn.send(json.dumps({"id": i, **payload}))
            if not w["event"].wait(timeout):
                raise RuntimeError("Chrome did not answer in time")
        finally:
            self.waiting.pop(i, None)
        r = w["reply"]
        if "error" in r:
            raise RuntimeError(r["error"])
        return r.get("result")

    def open_tab(self, url="about:blank"):
        return ExtPage(self, self.request({"op": "open", "url": url})["tabId"])


class ExtPage(cdp.Page):
    """A tab in the user's own Chrome, driven through the extension (same API as cdp.Page)."""

    def __init__(self, bridge, tab_id):  # no websocket of its own
        self.bridge, self.tab_id = bridge, tab_id
        self.link = getattr(bridge, "link", 0)

    def call(self, method, **params):
        try:
            return self.bridge.request({"op": "cdp", "tabId": self.tab_id, "method": method, "params": params}) or {}
        except RuntimeError as e:
            if GONE.search(str(e)) and self.link == getattr(self.bridge, "link", 0):
                raise cdp.TabGone(str(e)) from e  # (after a new connection the extension has only forgotten: not you)
            raise

    def release(self):
        try:
            self.bridge.request({"op": "release", "tabId": self.tab_id}, timeout=10)
        except Exception:
            pass

    def close(self):
        self.release()
