#!/bin/bash
# Pluto for a Mac, with one line in Terminal:
#   curl -fsSL https://main.dawsg4yjdurrr.amplifyapp.com/install.sh | bash
#
# It does what you'd do by hand: downloads Pluto-Mac.zip from Pluto's GitHub page, checks that it's exactly the file that was
# published (its SHA-256 fingerprint, read from Pluto's website), unzips it and opens "Install Pluto". Nothing is installed
# before you press Install in that window. No password, no sudo.
# (Why there's no "could not verify" question this way: a Mac asks that about files a web browser downloaded.)

main() {
  set -u
  local site="${PLUTO_SITE:-https://main.dawsg4yjdurrr.amplifyapp.com}" list version want from dir got
  stop() { printf '\nPluto: %s\n' "$1" >&2; exit 1; }

  [ "$(uname -s)" = Darwin ] || stop "this line is for a Mac. For Windows, see $site"
  [ "$(sw_vers -productVersion | cut -d. -f1)" -ge 12 ] || stop "it needs macOS 12 or newer."
  [ "$(id -u)" != 0 ] || stop "please run it without sudo."

  printf 'Getting Pluto...\n'
  list="$(curl -fsSL --max-time 30 "$site/latest.txt")" || stop "couldn't reach Pluto's website. Are you online?"
  version="$(printf '%s\n' "$list" | awk '$1 == "version" { print $2 }')"
  want="$(printf '%s\n' "$list" | awk '$1 == "Pluto-Mac.zip" { print $2 }')"
  [[ "$version" =~ ^[0-9]+(\.[0-9]+)+$ && "$want" =~ ^[0-9a-f]{64}$ ]] || stop "the website didn't say which version is the newest. Please try again later."

  from="${PLUTO_FROM:-https://github.com/vedanth-raj/Pluto/releases/download/v$version}"
  dir="$(mktemp -d "${TMPDIR:-/tmp}/pluto.XXXXXX")" || stop "couldn't make a temporary folder."
  curl -fL --progress-bar --max-time 600 -o "$dir/Pluto-Mac.zip" "$from/Pluto-Mac.zip" || stop "the download didn't work. Please try again."
  got="$(shasum -a 256 "$dir/Pluto-Mac.zip" | cut -d' ' -f1)"
  [ "$got" = "$want" ] || stop "the download isn't the file that was published, so it wasn't opened. Please try again."

  ditto -x -k "$dir/Pluto-Mac.zip" "$dir" || stop "couldn't unzip it."
  [ -d "$dir/Install Pluto.app" ] || stop "the download doesn't have Install Pluto in it."
  printf 'Pluto %s is here, and checked. Opening Install Pluto...\n' "$version"
  open "$dir/Install Pluto.app" || stop "couldn't open Install Pluto."
  printf 'Go on in its window. You can close Terminal.\n'
}
main "$@"  # (last line: a download that stops half way does nothing)
