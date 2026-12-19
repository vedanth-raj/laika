#!/bin/bash
# Double-click to install Pluto on a Mac. If your Mac says it can't be opened: right-click it and choose Open.
# If it says you don't have permission: open Terminal, type "bash " (with a space), drag this file in, and press Return.
cd "$(dirname "$0")" || exit 1
bash ./setup_mac.sh "$@"
echo
read -r -p "Press Return to close this window. " _
