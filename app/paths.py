"""Where the app's files live, for the dev checkout and the packaged build.

Packaged (PyInstaller, one folder): everything the app writes goes into
data/ next to MediaDownloader.exe, so the whole install stays portable.
From source: the project folder, as before.
"""

import os
import sys
from pathlib import Path

FROZEN = getattr(sys, "frozen", False)
# Set by the Android app before anything else is imported.
ANDROID = bool(os.environ.get("MDL_ANDROID"))

if ANDROID:
    BASE = DATA = Path(os.environ["MDL_DATA"])      # private app storage
    STATIC = Path(os.environ["MDL_STATIC"])
    DEFAULT_DEST = Path(os.environ["MDL_DEST"])     # Download/MediaDownloader
elif FROZEN:
    BASE = Path(sys.executable).resolve().parent
    DATA = BASE / "data"
    STATIC = Path(sys._MEIPASS) / "static"
    DEFAULT_DEST = Path.home() / "Downloads" / "Media Downloader"
else:
    BASE = Path(__file__).resolve().parent.parent
    DATA = BASE
    STATIC = Path(__file__).resolve().parent / "static"
    DEFAULT_DEST = BASE / "downloads"

SETTINGS_FILE = DATA / "settings.json"
COOKIE_DIR = DATA / "cookies"
CACHE = DATA / ".cache"
PACKAGES = DATA / "packages"        # gallery-dl / yt-dlp updates
LOGS = DATA / "logs"
BROWSER_PROFILE = DATA / "window"   # profile for the app window
FFMPEG = BASE / "ffmpeg" / "ffmpeg.exe"


def launcher_command():
    """Command that starts this app again (used for helper processes)."""
    if FROZEN:
        return [sys.executable]
    return [sys.executable, str(Path(__file__).resolve().parent / "launcher.py")]
