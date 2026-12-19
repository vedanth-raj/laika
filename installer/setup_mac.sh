#!/bin/bash
# Installs Pluto on a Mac (macOS 12 or newer). Run it again any time to repair or update; your settings are kept.
#
#   1. Downloads a small Python just for Pluto, into Pluto's own folder.
#   2. Copies Pluto into ~/Library/Application Support/Pluto with its own Python environment.
#   3. Downloads the speech models (Whisper) and the voice (Kokoro). The offline brain comes later, from Pluto itself, if you want it.
#   4. Adds "Pluto" and "Pluto Control" to your Applications folder, "Pluto Control" to your desktop, and can start Pluto at log-in.
#
# Nothing is installed without asking. Usage: bash setup_mac.sh [--yes] [--no-launch]
# "Install Pluto.app" runs it out of sight with PLUTO_UI set: how far it is then goes to the page in that folder (progress.js),
# and the few questions come as the Mac's own dialogs. Your name and "start at log-in" come in PLUTO_NAME and PLUTO_LOGIN.

HERE="$(cd "$(dirname "$0")" && pwd)"
APP_SRC="$HERE/app"
INSTALL="$HOME/Library/Application Support/Pluto"
APP="$INSTALL/app"
VENV="$INSTALL/venv"
KOKORO="$INSTALL/models/kokoro"
KOKORO_URL="https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"
YES=0
LAUNCH=1
for a in "$@"; do
  case "$a" in
    --yes) YES=1 ;;
    --no-launch) LAUNCH=0 ;;
  esac
done

UI="${PLUTO_UI:-}"
WATCHER=""
ui() {  # ui '{"phase":"install","step":"voice"}': for the window, if there is one
  [ -n "$UI" ] || return 0
  printf 'plutoProgress(%s);' "$1" > "$UI/progress.new" && mv -f "$UI/progress.new" "$UI/progress.js"
}
step() { ui "{\"phase\":\"install\",\"step\":\"$1\"}"; }
watch_file() {  # watch_file step file bytes: how much of a download is here, until unwatch
  [ -n "$UI" ] || return 0
  ( while sleep 1; do n="$(stat -f%z "$2" 2>/dev/null || echo 0)"; p=$(( n * 100 / $3 )); [ "$p" -gt 100 ] && p=100
      ui "{\"phase\":\"install\",\"step\":\"$1\",\"pct\":$p}"; done ) &
  WATCHER=$!
}
unwatch() { [ -n "$WATCHER" ] && kill "$WATCHER" 2>/dev/null && wait "$WATCHER" 2>/dev/null; WATCHER=""; return 0; }
say() { printf "\n== %s\n" "$1"; }
fail() {
  unwatch
  printf "\nSetup stopped: %s\n" "$1"
  if [ -n "$UI" ]; then
    printf "%s" "$1" > "$UI/why"
    ui "{\"error\":\"$(printf "%s" "$1" | sed 's/\\/\\\\/g; s/"/\\"/g' | tr -d '\n')\"}"
  fi
  exit 1
}
ask() {  # ask "Question" -> 0 for yes (Enter means yes)
  if [ -n "$UI" ]; then
    osascript - "$1" >/dev/null 2>&1 <<'EOF'
on run argv
  display dialog (item 1 of argv) with title "Pluto" buttons {"No", "Yes"} default button "Yes" cancel button "No"
end run
EOF
    return $?
  fi
  [ "$YES" = 1 ] && return 0
  printf "%s (Y/n) " "$1"
  read -r answer
  case "$answer" in [nN]*) return 1 ;; *) return 0 ;; esac
}

[ "$(uname)" = "Darwin" ] || fail "this setup is for a Mac. On Windows, run 'Setup Pluto.cmd'."
[ -f "$APP_SRC/assistant.py" ] || [ -f "$APP_SRC/run.py" ] || fail "Pluto's files aren't next to this script. Unzip the whole download first."

# ---- 1. Python ----
say "Checking Python"
step check
PY=""
if [ -z "$PY" ]; then  # Pluto gets its own copy, in its own folder: no password, and nothing else on this Mac changes
  PBS="20261215"; PV="3.12.16"
  if [ "$(uname -m)" = arm64 ]; then ARCH=aarch64; SUM=8f49cf65aeaf5f9e412ba809c8fd298bdd062e51995dcbe68fc566d70495ead4
  else ARCH=x86_64; SUM=b97d29d167d50b9e266b853edfcf8a2ff7923fb063cdf72c7e8f62e4ea9fc2f6; fi
  PY="$INSTALL/python/bin/python3.12"
  if ! "$PY" --version >/dev/null 2>&1; then
    [ -n "$UI" ] || ask "Pluto needs Python 3.12. Download a copy just for Pluto (23 MB)?" || fail "Pluto can't run without it."
    step tools
    mkdir -p "$INSTALL" || fail "couldn't make $INSTALL"
    T="$INSTALL/python.tar.gz"
    curl -L --fail --retry 3 -sS -o "$T" "https://github.com/astral-sh/python-build-standalone/releases/download/$PBS/cpython-$PV%2B$PBS-$ARCH-apple-darwin-install_only.tar.gz" \
      || fail "couldn't download Python (is the internet on?)"
    [ "$(shasum -a 256 "$T" | cut -d' ' -f1)" = "$SUM" ] || { rm -f "$T"; fail "the downloaded Python isn't the expected file, so it wasn't used. Please try again."; }
    tar -xzf "$T" -C "$INSTALL" && rm -f "$T"
    "$PY" --version >/dev/null 2>&1 || fail "Pluto's copy of Python doesn't run on this Mac."
  fi
fi
echo "Using $("$PY" --version) at $PY"

# ---- 2. Pluto's files and its own Python environment ----
say "Copying Pluto"
step files
if pgrep -f "Pluto/app/(assistant|run)\.py" >/dev/null 2>&1; then
  ask "Pluto is running. Close it so it can be updated?" || fail "close Pluto first (Pluto Control > Settings > Turn Pluto off)."
  pkill -f "Pluto/app/(assistant|run)\.py"
  sleep 2
fi
mkdir -p "$APP" "$KOKORO" || fail "couldn't make $INSTALL"
# Your own files stay: your facts (me.md), your key, settings, history and everything Pluto keeps in cache/
rsync -a --exclude "me.md" --exclude "gemini_key.txt" --exclude "cache/" --exclude "logs/" "$APP_SRC/" "$APP/" || fail "couldn't copy Pluto's files"
for so in "$APP"/*.so; do [ -e "$so" ] && rm -f "$APP/$(basename "$so" | cut -d. -f1).py"; done
[ -f "$APP/me.md" ] || cp "$APP_SRC/me.template.md" "$APP/me.md" 2>/dev/null

say "Setting up Pluto's Python environment (a few minutes the first time)"
step packages
# (one from an older Pluto, made with another Python, is made again: Pluto's own parts are built for 3.12)
"$VENV/bin/python" -c 'import pip, sys; sys.exit(0 if sys.version_info[:2] == (3, 12) else 1)' 2>/dev/null || "$PY" -m venv --clear "$VENV" || fail "couldn't make the Python environment"
VPY="$VENV/bin/python"
"$VPY" -m pip install --quiet --disable-pip-version-check -r "$APP/requirements.txt" || fail "couldn't install Pluto's Python packages (is the internet on?)"

# ---- 3. The voice, the speech models and the offline brain ----
say "Downloading Pluto's voice and speech models (about 1 GB)"
step voice
for f in kokoro-v1.0.onnx voices-v1.0.bin; do
  if [ -f "$KOKORO/$f" ] && [ "$(stat -f%z "$KOKORO/$f")" -gt 1000000 ]; then echo "$f already here"; continue; fi
  [ "$f" = kokoro-v1.0.onnx ] && watch_file voice "$KOKORO/$f.part" 325532387
  curl -L --fail --retry 3 -o "$KOKORO/$f.part" "$KOKORO_URL/$f" && mv "$KOKORO/$f.part" "$KOKORO/$f" || fail "couldn't download $f"
  unwatch
done
step ears
"$VPY" -c "from faster_whisper import WhisperModel as W; [W(m, device='cpu', compute_type='int8') for m in ('base.en', 'small.en')]; print('speech models ready')" \
  || fail "couldn't download the speech models"

# ---- 4. Your name, your free Gemini key, and the Chrome extension ----
say "A few details"
step finish
mkdir -p "$APP/cache"
SETTINGS="$APP/cache/pluto_settings.json"
NAME="${PLUTO_NAME:-}"
if [ "$YES" != 1 ]; then
  printf "What should Pluto call you? "
  read -r NAME
fi
if [ ! -s "$APP/gemini_key.txt" ] && [ "$YES" != 1 ]; then
  echo "Pluto's online brain uses a free Google Gemini key: get one at https://aistudio.google.com/apikey"
  printf "Paste it here (or press Enter to add it later in Pluto Control): "
  read -rs KEY; echo
  [ -n "$KEY" ] && printf "%s" "$KEY" > "$APP/gemini_key.txt" && chmod 600 "$APP/gemini_key.txt" && echo "Gemini key saved (only on this Mac)."
fi
PLUTO_NAME="$NAME" PLUTO_SETTINGS="$SETTINGS" "$VPY" - <<'PYEOF'
import json, os
p = os.environ["PLUTO_SETTINGS"]
try:
    s = json.load(open(p, encoding="utf-8"))
except (OSError, ValueError):
    s = {"mode": "auto"}
if os.environ.get("PLUTO_NAME"):
    s["user_name"] = os.environ["PLUTO_NAME"]
s.setdefault("eyes", False)  # closed until you say yes in the first steps
json.dump(s, open(p, "w", encoding="utf-8"))
PYEOF
(cd "$APP" && "$VPY" -c "import bridge; bridge.token()") >/dev/null 2>&1

# ---- 5. Pluto and Pluto Control in your Applications folder, and starting at log-in ----
say "Adding Pluto to your Applications folder"
# The Mac's own Applications folder, where everyone looks (no password: your account may write there); if it may not, the one in
# your home folder, where Pluto was until 1.3.0.
APPS="/Applications"
[ -n "${PLUTO_APPS:-}" ] && APPS="$PLUTO_APPS"  # (for tests)
[ -w "$APPS" ] || { APPS="$HOME/Applications"; mkdir -p "$APPS"; }
hash_of() { codesign -dvvv "$1" 2>&1 | sed -n 's/^CDHash=//p' | head -1; }
make_launcher() {  # make_launcher "Name" "python file" "its argument" "more lines for its Info.plist"
  local c="$APPS/$1.app/Contents" id="com.pluto.$(echo "$1" | tr -d ' ' | tr 'A-Z' 'a-z')" was=""
  [ -d "$APPS/$1.app" ] && was="$(hash_of "$APPS/$1.app")"
  if [ "$APPS" != "$HOME/Applications" ] && grep -qsxF "$APP" "$HOME/Applications/$1.app/Contents/Resources/run"; then
    was="moved"; rm -rf "$HOME/Applications/$1.app"  # (the copy an older Pluto put there: never two of them)
  fi
  mkdir -p "$c/MacOS" "$c/Resources"
  printf '%s\n%s\n%s\n%s\n' "$APP" "$VPY" "$APP/$2" "$3" > "$c/Resources/run"
  rm -f "$c/MacOS/$1"
  if [ -f "$APP/launcher" ]; then cp "$APP/launcher" "$c/MacOS/$1"  # a real program: macOS then asks its questions in Pluto's name
  else printf '#!/bin/bash\ncd "%s"\nexec "%s" "%s" %s\n' "$APP" "$VPY" "$APP/$2" "$3" > "$c/MacOS/$1"; fi
  chmod +x "$c/MacOS/$1"
  cp "$APP/pluto.icns" "$c/Resources/pluto.icns" 2>/dev/null
  printf '<?xml version="1.0" encoding="UTF-8"?>\n<plist version="1.0"><dict><key>CFBundleIconFile</key><string>pluto</string><key>CFBundleExecutable</key><string>%s</string><key>CFBundleName</key><string>%s</string><key>CFBundleIdentifier</key><string>com.pluto.%s</string><key>CFBundlePackageType</key><string>APPL</string><key>LSArchitecturePriority</key><array><string>arm64</string><string>x86_64</string></array><key>CFBundleShortVersionString</key><string>%s</string><key>LSMinimumSystemVersion</key><string>12.0</string>%s<key>NSMicrophoneUsageDescription</key><string>Pluto listens for "Hey Pluto" and your requests.</string><key>NSCameraUsageDescription</key><string>Pluto looks through the camera only while you talk with it, and only if you turned its eyes on.</string><key>NSLocalNetworkUsageDescription</key><string>Pluto talks to its own parts on this Mac. It looks for nothing else on your network.</string><key>NSAppleEventsUsageDescription</key><string>Pluto works your windows, music and settings when you ask it to.</string></dict></plist>\n' \
    "$1" "$1" "$(echo "$1" | tr -d ' ' | tr 'A-Z' 'a-z')" "1" "$4" > "$c/Info.plist"
  # Signed for this Mac only: so macOS remembers what you allow Pluto (the mic, Accessibility, the screen). It remembers it for exactly
  # this app, so the app stays the same in every update (no version number in it). If it did change, macOS would show Pluto switched
  # on and still refuse it: then Pluto's own old answers are cleared, and it asks you afresh.
  codesign --force --sign - "$APPS/$1.app" >/dev/null 2>&1 || true
  if [ -n "$was" ] && [ "$was" != "$(hash_of "$APPS/$1.app")" ]; then
    for what in Accessibility ScreenCapture Microphone Camera; do tccutil reset "$what" "$id" >/dev/null 2>&1 || true; done
    AGAIN=1
  fi
}
ENTRY_A="assistant.py"; [ -f "$APP/$ENTRY_A" ] || ENTRY_A="run.py"
ENTRY_C="control.py"; [ -f "$APP/$ENTRY_C" ] || ENTRY_C="run_control.py"
make_launcher "Pluto" "$ENTRY_A" --supervise "<key>LSUIElement</key><true/>"
make_launcher "Pluto Control" "$ENTRY_C" --open
if [ "${AGAIN:-}" = 1 ] && [ -f "$APP/cache/pluto_settings.json" ]; then  # its questions come once more
  "$VPY" - "$APP/cache/pluto_settings.json" <<'PYEOF' 2>/dev/null || true
import json, sys
p = sys.argv[1]
s = json.load(open(p, encoding="utf-8"))
s.pop("mac_asked", None)
json.dump(s, open(p, "w", encoding="utf-8"))
PYEOF
fi
# On your desktop too: double-click it to talk to Pluto, change its settings, or see what it still needs. (Your Mac may ask once
# whether Install Pluto may use your Desktop folder. "Don't Allow" is fine: it's in Applications as well.)
DESK="$HOME/Desktop/Pluto Control"
if [ -d "$HOME/Desktop" ] && { [ ! -e "$DESK" ] || [ -L "$DESK" ]; }; then ln -sfn "$APPS/Pluto Control.app" "$DESK" 2>/dev/null || true; fi
touch "$APPS/Pluto.app" "$APPS/Pluto Control.app" 2>/dev/null || true  # (so Finder and Spotlight notice them at once)
/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister -f "$APPS/Pluto.app" "$APPS/Pluto Control.app" >/dev/null 2>&1 || true
echo "Added Pluto and Pluto Control to $APPS, and Pluto Control to your desktop."
if [ -n "$UI" ]; then login="${PLUTO_LOGIN:-}"; elif ask "Start Pluto when you log in?"; then login=1; else login=""; fi
if [ "$login" = 1 ]; then
  (cd "$APP" && "$VPY" -c "import control; control.set_startup(True)") && echo "Pluto will start when you log in."
fi

say "Pluto is installed"
cat <<'EOF'
The first time, your Mac will ask a few things. Please say yes:
  - Microphone: so Pluto can hear "Hey Pluto".
  - System Settings > Privacy & Security > Accessibility: switch Pluto on, so it can click and type for you.
  - System Settings > Privacy & Security > Screen & System Audio Recording: switch Pluto on, so "what's on my screen?" works.
For tasks in websites, add the Pluto Bridge extension to Chrome: open chrome://extensions, turn on Developer mode,
click "Load unpacked" and choose:  ~/Library/Application Support/Pluto/app/pluto-bridge-extension

Pluto Control, on your desktop and in Applications, shows what's still missing and takes you to the right page.

Then say "Hey Pluto", or press Control+Option+R and talk.
EOF
if [ "$LAUNCH" = 1 ] && [ -n "$UI" ]; then  # Pluto wakes up, and the window goes on to its first steps
  ui '{"phase":"wake"}'
  (cd "$APP" && "$VPY" "$ENTRY_C" --handoff "$UI/progress.js") || fail "Pluto is installed, but it didn't start. Open Pluto in your Applications folder."
elif [ "$LAUNCH" = 1 ]; then
  open "$APPS/Pluto.app"
  sleep 3
  open "$APPS/Pluto Control.app"
fi
