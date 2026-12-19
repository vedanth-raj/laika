"""Pluto on a Mac. Imported first by assistant.py: on a Mac it puts the Mac's own versions of Pluto's Windows-only parts
in their place, before anything else loads them (so "import desktop" anywhere gets mac_desktop.py). On Windows it does
nothing at all.

  desktop                          -> mac_desktop.py (windows, keys, typing, clicks, screenshots, quick switches)
  micguard, overlay, uia, ocr      -> mac_system.py
"""
import sys

MAC = sys.platform == "darwin"

if MAC:
    import mac_system
    for _name in ("micguard", "overlay", "uia", "ocr"):
        sys.modules.setdefault(_name, mac_system)
    import mac_desktop
    sys.modules.setdefault("desktop", mac_desktop)
