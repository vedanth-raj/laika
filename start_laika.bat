@echo off
cd /d "%~dp0"
echo Starting Laika AI Deal & Meeting Memory...
start "" http://127.0.0.1:8765
python laika_server.py
