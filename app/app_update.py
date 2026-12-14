"""Is there a newer release of this app on GitHub? (Android build.)

Android doesn't let an app replace itself silently, so a newer version is
offered as a download: the browser fetches the APK and Android asks to
install it over the old one. The data stays.
"""

import re
import threading
import time

from version import APP_VERSION

REPO = "bayorumor/media-downloader"
LATEST_API = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES_URL = f"https://github.com/{REPO}/releases"
TTL = 6 * 3600      # GitHub allows 60 anonymous requests an hour per address

_lock = threading.Lock()
_cache = {"at": 0.0, "release": None, "error": None}


def _key(version):
    numbers = re.match(r"v?(\d+(?:\.\d+)*)", version or "")
    return tuple(int(n) for n in numbers[1].split(".")) if numbers else (0,)


def _fetch():
    import requests
    response = requests.get(
        LATEST_API, timeout=15,
        headers={"Accept": "application/vnd.github+json"})
    if response.status_code == 404:     # nothing released yet
        return None
    response.raise_for_status()
    release = response.json()
    apk = next((asset["browser_download_url"]
                for asset in release.get("assets") or ()
                if asset["name"].endswith(".apk")), None)
    return {
        "version": re.sub(r"^v", "", release.get("tag_name") or ""),
        "notes": (release.get("body") or "").strip(),
        "url": apk or release.get("html_url") or RELEASES_URL,
    }


def check(refresh=False):
    with _lock:
        if refresh or time.time() - _cache["at"] > TTL:
            try:
                _cache.update(release=_fetch(), error=None)
            except Exception as exc:
                _cache["error"] = str(exc) or exc.__class__.__name__
            _cache["at"] = time.time()
        release = _cache["release"]
        newer = bool(release) and _key(release["version"]) > _key(APP_VERSION)
        return {"current": APP_VERSION, "latest": release, "update": newer,
                "error": _cache["error"], "releases": RELEASES_URL}
