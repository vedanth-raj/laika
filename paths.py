"""Where Pluto's code lives (APP) vs where its own data lives (DATA).

Usually they are the same folder. Inside a Microsoft Store package (WindowsApps) the code folder is read-only, so
Pluto keeps your settings, key, notes, logs, history, models and Chrome extension in your own local app data instead.
"""
import ctypes
import os
import shutil
import sys
import tempfile

APP = os.path.dirname(os.path.abspath(__file__))
MAC = sys.platform == "darwin"


def _package_family():
    """Microsoft Store Package Family Name when running inside an MSIX package, else ''."""
    if MAC or os.name != "nt":
        return ""
    try:
        fn = ctypes.WinDLL("kernel32").GetCurrentPackageFamilyName
        n = ctypes.c_uint32(0)
        if fn(ctypes.byref(n), None) != 122 or not n.value:  # 122 = ERROR_INSUFFICIENT_BUFFER
            return ""
        buf = ctypes.create_unicode_buffer(n.value)
        return buf.value if fn(ctypes.byref(n), buf) == 0 else ""
    except (OSError, AttributeError):
        return ""


def _writable(folder):
    try:
        fd, p = tempfile.mkstemp(prefix=".pluto-", dir=folder)
        os.close(fd)
        os.remove(p)
        return True
    except OSError:
        return False


PACKAGED = _package_family()


def _data_dir():
    env = os.environ.get("PLUTO_DATA", "").strip()
    if env:
        return os.path.abspath(env)
    if PACKAGED:
        # Use the real LocalCache path directly so Chrome (Load unpacked) and Explorer see the exact path on disk.
        local = os.environ.get("LOCALAPPDATA", os.path.expanduser("~"))
        return os.path.join(local, "Packages", PACKAGED, "LocalCache", "Local", "Pluto", "app")
    if _writable(APP):
        return APP
    if MAC:
        return os.path.join(os.path.expanduser("~"), "Library", "Application Support", "Pluto", "app")
    return os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Pluto", "app")


DATA = _data_dir()
MODELS = os.path.join(os.path.dirname(DATA), "models", "kokoro")
_ENTRY = {"assistant.py": "run.py", "control.py": "run_control.py"}


def entry(name):
    """The runnable script for assistant.py or control.py (the compiled build uses run.py / run_control.py)."""
    p = os.path.join(APP, name)
    return p if os.path.exists(p) or name not in _ENTRY else os.path.join(APP, _ENTRY[name])


def ensure_data():
    """Make sure writable folders, me.md and the Chrome extension files exist in DATA when APP is read-only."""
    if DATA != APP:
        for sub in ("", "cache", "logs", "history"):
            os.makedirs(os.path.join(DATA, sub), exist_ok=True)
        me = os.path.join(DATA, "me.md")
        tpl = os.path.join(APP, "me.template.md")
        if not os.path.exists(me) and os.path.exists(tpl):
            try:
                shutil.copy2(tpl, me)
            except OSError:
                pass
        src_ext, dst_ext = os.path.join(APP, "pluto-bridge-extension"), os.path.join(DATA, "pluto-bridge-extension")
        if os.path.isdir(src_ext):
            os.makedirs(dst_ext, exist_ok=True)
            for name in ("manifest.json", "bg.js"):
                s, d = os.path.join(src_ext, name), os.path.join(dst_ext, name)
                if os.path.isfile(s):
                    try:
                        if not os.path.exists(d) or open(s, "rb").read() != open(d, "rb").read():
                            shutil.copy2(s, d)
                    except OSError:
                        pass
    return DATA


def store_desktop_shortcut():
    """A Microsoft Store install can't put anything on the desktop (its own way, desktop7:Shortcut, is often ignored), so the
    first time Pluto runs from the Store it puts "Pluto Control" there itself. The shortcut opens the Store app, so it keeps
    working after every update. Once only: deleted, it stays deleted. True when it was made now."""
    if not PACKAGED:
        return False
    mark = os.path.join(DATA, "cache", "desktop_shortcut")
    if os.path.exists(mark):
        return False
    icon = os.path.join(DATA, "pluto.ico")  # a copy outside the package: the package's own folder changes with each update
    try:
        os.makedirs(DATA, exist_ok=True)
        shutil.copy2(os.path.join(APP, "pluto.ico"), icon)
    except OSError:
        icon = ""
    import subprocess
    # the names go in environment variables, never into the command itself
    env = dict(os.environ, PLUTO_APP=f"shell:AppsFolder\\{PACKAGED}!PlutoControl", PLUTO_ICON=icon + ",0" if icon else "")
    ps = ("$d=[Environment]::GetFolderPath('Desktop');if(-not $d){exit 1};$p=Join-Path $d 'Pluto Control.lnk';"
          "if(-not(Test-Path -LiteralPath $p)){$s=(New-Object -ComObject WScript.Shell).CreateShortcut($p);"
          "$s.TargetPath=(Join-Path $env:WINDIR 'explorer.exe');$s.Arguments=$env:PLUTO_APP;"
          "if($env:PLUTO_ICON){$s.IconLocation=$env:PLUTO_ICON};"
          "$s.Description='Type to Pluto, watch what it is doing, and change its settings.';$s.Save()}")
    try:
        made = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], env=env, capture_output=True,
                              timeout=30, creationflags=0x08000000).returncode == 0  # CREATE_NO_WINDOW
    except (OSError, subprocess.SubprocessError):
        return False
    if made:
        try:
            os.makedirs(os.path.dirname(mark), exist_ok=True)
            open(mark, "w").close()
        except OSError:
            pass
    return made
