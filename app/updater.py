"""Updates for gallery-dl and yt-dlp without rebuilding the app.

Both are pure-Python wheels on PyPI. An update is unpacked into
data/packages/<name>/<version>/, and an import hook loads the active version
ahead of the copy bundled with the app. A version only becomes active after
a self-test in a separate process passes (the app relies on some gallery-dl
internals), and the one before it is kept so Revert can go back.
"""

import hashlib
import importlib.abc
import importlib.machinery
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import zipfile

import paths

log = logging.getLogger("app.updater")

PACKAGES = {
    "gallery-dl": "gallery_dl",
    "yt-dlp": "yt_dlp",
}
STATE_FILE = paths.PACKAGES / "state.json"
LATEST_TTL = 3600

_finder = None
_loaded = {}            # name -> update version in use (None = bundled copy)
_latest = {}            # name -> (checked at, info or error)
_lock = threading.Lock()


# --------------------------------------------------------------------------
# loading the active versions

class _Override(importlib.abc.MetaPathFinder):
    """Serves gallery_dl / yt_dlp from an update folder. It sits in front of
    PyInstaller's importer, which would otherwise always win."""

    def __init__(self, roots):
        self.roots = roots          # module name -> folder

    def find_spec(self, fullname, path, target=None):
        root = self.roots.get(fullname.partition(".")[0])
        if root is None:
            return None
        search = [root] if "." not in fullname else path
        return importlib.machinery.PathFinder.find_spec(fullname, search)


def bootstrap(candidate=None):
    """Make the active updates (or a (name, version) under test) importable.
    Must run before anything imports gallery_dl or yt_dlp."""
    global _finder
    state = _load()
    roots = {}
    for name, module in PACKAGES.items():
        version = (state.get(name) or {}).get("active")
        # After the app itself was upgraded, an update older than (or equal
        # to) the newly bundled copy is no longer worth loading.
        bundled = bundled_version(name)
        if version and bundled and _key(version) <= _key(bundled):
            state[name] = {"active": None, "previous": None}
            _save(state)
            _cleanup(name, state[name])
            version = None
        if candidate and candidate[0] == name:
            version = candidate[1]
        if version and _folder(name, version).is_dir():
            roots[module] = str(_folder(name, version))
            _loaded[name] = version
        else:
            _loaded[name] = None
    _finder = _Override(roots)
    sys.meta_path.insert(0, _finder)


def verify_active():
    """Fall back to the bundled copy if an active update fails its checks
    (e.g. a file went missing), instead of breaking the app."""
    state = _load()
    for name, module in PACKAGES.items():
        if _finder is None or module not in _finder.roots:
            continue
        try:
            check(name)
        except Exception as exc:
            log.error("%s %s failed its checks (%s); using the bundled copy",
                      name, state[name].get("active"), exc)
            del _finder.roots[module]
            for loaded in [m for m in sys.modules
                           if m == module or m.startswith(module + ".")]:
                del sys.modules[loaded]
            state[name] = {"active": None, "previous": None}
            _loaded[name] = None
            _save(state)


def check(name):
    """Raise if the package lacks what this app uses from it."""
    missing = []
    if name == "gallery-dl":
        from gallery_dl import cookies, exception, extractor, util
        from gallery_dl.extractor import instagram, tiktok, twitter
        from gallery_dl.extractor.message import Message
        required = [
            (tiktok.TiktokExtractor, "rehydration_data_cache"),
            (tiktok.TiktokExtractor, "_extract_rehydration_data"),
            (tiktok.TiktokExtractor, "_extract_rehydration_data_user"),
            (tiktok.TiktokExtractor, "_extract_video_urls"),
            (tiktok.TiktokPostsExtractor, "posts"),
            (instagram.InstagramAPI, "user_by_id"),
            (twitter.TwitterAPI, "user_by_rest_id"),
            (cookies, "load_cookies"),
            (cookies, "_firefox_browser_directory"),
            (cookies, "_chromium_browser_settings"),
            (util, "cookiestxt_load"),
            (util, "cookiestxt_store"),
            (exception, "AuthorizationError"),
            (exception, "AuthenticationError"),
            (exception, "NotFoundError"),
            (Message, "Url"),
            (Message, "Directory"),
            (Message, "Queue"),
        ]
        missing += [f"{getattr(owner, '__name__', owner)}.{attr}"
                    for owner, attr in required if not hasattr(owner, attr)]
        # Real-looking links in the forms the app builds or accepts: sites
        # validate ID lengths, so made-up short IDs fail on newer versions.
        for url, category in (
                ("https://www.tiktok.com/@tiktok/posts", "tiktok"),
                ("https://www.tiktok.com/@tiktok/video/7698768388490906886",
                 "tiktok"),
                ("https://x.com/nasa/media", "twitter"),
                ("https://x.com/nasa/status/2114605672654651449", "twitter"),
                ("https://www.instagram.com/nasa/posts/", "instagram"),
                ("https://www.instagram.com/nasa/highlights/", "instagram"),
                ("https://www.instagram.com/stories/highlights/"
                 "18201653992314974/", "instagram"),
                ("https://imgur.com/gallery/JSJdtbp", "imgur"),
                ("https://imgur.com/user/imgur", "imgur")):
            found = extractor.find(url)
            if found is None or found.category != category:
                missing.append(f"links like {url}")
    elif name == "yt-dlp":
        import yt_dlp
        with yt_dlp.YoutubeDL({"quiet": True}) as ydl:
            generic = ydl.get_info_extractor("Generic")
        # What downloader._manifest_info calls.
        missing += [attr for attr in (
            "_generic_id",
            "_parse_mpd_formats_and_subtitles",
            "_extract_mpd_formats_and_subtitles",
            "_parse_m3u8_formats_and_subtitles",
            "_extract_m3u8_formats_and_subtitles")
            if not hasattr(generic, attr)]
    if missing:
        raise RuntimeError("missing " + ", ".join(missing))


def self_test(name, version, result_file):
    """Entry point of the test process: --self-test NAME VERSION FILE."""
    try:
        bootstrap((name, version))
        check(name)
        module = sys.modules[PACKAGES[name]]
        if not os.path.abspath(module.__file__).startswith(
                os.path.abspath(str(_folder(name, version)))):
            raise RuntimeError("the update wasn't the copy that got loaded")
        result = "ok"
    except Exception as exc:
        result = f"{exc.__class__.__name__}: {exc}"
    with open(result_file, "w", encoding="utf-8") as fp:
        fp.write(result)


# --------------------------------------------------------------------------
# checking and installing

def bundled_version(name):
    """Version shipped with the app, from its package metadata."""
    from importlib import metadata
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


def running_version(name):
    module = PACKAGES[name]
    try:
        version = __import__(module + ".version", fromlist=["x"])
        return version.__version__
    except Exception:
        return None


def overview(refresh=False):
    state = _load()
    items = []
    for name in PACKAGES:
        running = running_version(name)
        entry = state.get(name) or {}
        latest, error = _latest_version(name, refresh)
        items.append({
            "name": name,
            "running": running,
            "active": entry.get("active"),
            "previous": entry.get("previous"),
            "latest": latest,
            "error": error,
            "update": bool(latest and running and
                           _key(latest) > _key(running) and
                           latest != entry.get("active")),
            # Installed or reverted, but the old version is still loaded.
            "restart": entry.get("active") != _loaded.get(name),
            "can_revert": bool(entry.get("active")),
        })
    return {"packages": items,
            "restart": any(item["restart"] for item in items)}


def install(name):
    info, error = _pypi(name)
    if error:
        raise ValueError(f"Couldn't check PyPI for {name}: {error}")
    version = info["version"]
    target = _folder(name, version)
    with _lock:
        if not target.is_dir():
            _download(info, target)
        # Android can't start a second Python to try the update in; there
        # it's checked at the next start, falling back if it fails.
        problem = None if paths.ANDROID else _run_self_test(name, version)
        if problem:
            shutil.rmtree(target, ignore_errors=True)
            raise ValueError(
                f"{name} {version} doesn't work with this app ({problem}), "
                "so it wasn't installed. The current version stays.")
        state = _load()
        current = (state.get(name) or {}).get("active")
        state[name] = {"active": version,
                       "previous": current if current != version else None}
        _save(state)
        _cleanup(name, state[name])
    return version


def revert(name):
    """Go back to the version before the last update (or the bundled one)."""
    with _lock:
        state = _load()
        entry = state.get(name) or {}
        state[name] = {"active": entry.get("previous"), "previous": None}
        _save(state)
        _cleanup(name, state[name])


def _run_self_test(name, version):
    with tempfile.TemporaryDirectory() as temp:
        result_file = os.path.join(temp, "result.txt")
        subprocess.run(
            [*paths.launcher_command(), "--self-test", name, version,
             result_file],
            timeout=180, creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            with open(result_file, encoding="utf-8") as fp:
                result = fp.read().strip()
        except OSError:
            return "the test process didn't report back"
    return None if result == "ok" else result


def _download(info, target):
    import requests
    response = requests.get(info["url"], timeout=60)
    response.raise_for_status()
    if hashlib.sha256(response.content).hexdigest() != info["sha256"]:
        raise ValueError("The download didn't match PyPI's checksum.")
    staging = target.with_name(target.name + ".partial")
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    with tempfile.TemporaryFile() as fp:
        fp.write(response.content)
        with zipfile.ZipFile(fp) as wheel:
            wheel.extractall(staging)
    os.replace(staging, target)


def _cleanup(name, entry):
    keep = {entry.get("active"), entry.get("previous")}
    folder = paths.PACKAGES / name
    if folder.is_dir():
        for version in folder.iterdir():
            if version.name not in keep:
                shutil.rmtree(version, ignore_errors=True)
        if not any(folder.iterdir()):
            folder.rmdir()


def _latest_version(name, refresh):
    checked, info, error = _latest.get(name, (0, None, None))
    if refresh or time.time() - checked > LATEST_TTL:
        info, error = _pypi(name)
        _latest[name] = (time.time(), info, error)
    return (info or {}).get("version"), error


def _pypi(name):
    import requests
    try:
        response = requests.get(f"https://pypi.org/pypi/{name}/json",
                                timeout=15)
        response.raise_for_status()
        data = response.json()
        version = data["info"]["version"]
        wheel = next(f for f in data["releases"][version]
                     if f["filename"].endswith("-py3-none-any.whl"))
        return {"version": version, "url": wheel["url"],
                "sha256": wheel["digests"]["sha256"]}, None
    except StopIteration:
        return None, "no pure-Python wheel for the latest release"
    except Exception as exc:
        return None, str(exc) or exc.__class__.__name__


def _key(version):
    return tuple(int(part) if part.isdigit() else 0
                 for part in version.split("."))


def _folder(name, version):
    return paths.PACKAGES / name / version


def _load():
    try:
        return json.loads(STATE_FILE.read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def _save(state):
    paths.PACKAGES.mkdir(parents=True, exist_ok=True)
    temp = STATE_FILE.with_suffix(".tmp")
    temp.write_text(json.dumps(state, indent=2), "utf-8")
    os.replace(temp, STATE_FILE)
