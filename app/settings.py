"""Per-platform logins, taken from the cookies of a browser you're signed in to.

"Read from browser" copies the platform's cookies into cookies/<platform>.txt,
which gallery-dl then uses for every scan, so the browser doesn't have to be
closed while downloading. Only cookie names, counts, expiry dates and the
account's user name ever leave this module; cookie values never do.
"""

import json
import logging
import os
import sqlite3
import subprocess
import threading
import time
from http.cookiejar import Cookie
from pathlib import Path
from urllib.parse import unquote

from gallery_dl import config, cookies as browser_cookies, extractor, util

import paths

try:
    import winreg
except ImportError:             # Android
    winreg = None

log = logging.getLogger("app.settings")

SETTINGS_FILE = paths.SETTINGS_FILE
COOKIE_DIR = paths.COOKIE_DIR

PLATFORMS = {
    "tiktok": {
        "name": "TikTok", "domains": ["tiktok.com"], "auth": "sessionid",
        "login": "https://www.tiktok.com/login",
    },
    "twitter": {
        "name": "X / Twitter", "domains": ["x.com", "twitter.com"],
        "auth": "auth_token", "login": "https://x.com/login",
    },
    "instagram": {
        "name": "Instagram", "domains": ["instagram.com"], "auth": "sessionid",
        "login": "https://www.instagram.com/accounts/login/",
    },
    "imgur": {
        "name": "Imgur", "domains": ["imgur.com"], "auth": None,
        "login": "https://imgur.com/signin",
    },
}

# browser id -> (display name, executable registered under App Paths)
BROWSERS = {
    "firefox": ("Firefox", "firefox.exe"),
    "chrome": ("Chrome", "chrome.exe"),
    "edge": ("Edge", "msedge.exe"),
    "brave": ("Brave", "brave.exe"),
    "vivaldi": ("Vivaldi", "vivaldi.exe"),
    "opera": ("Opera", "opera.exe"),
}
CHROMIUM = {"chrome", "edge", "brave", "vivaldi", "opera"}

_lock = threading.Lock()


def load():
    try:
        return json.loads(SETTINGS_FILE.read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def save(data):
    SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    temp = SETTINGS_FILE.with_suffix(".tmp")
    temp.write_text(json.dumps(data, indent=2), "utf-8")
    os.replace(temp, SETTINGS_FILE)


def cookie_file(platform):
    return COOKIE_DIR / f"{platform}.txt"


def apply():
    """Point gallery-dl's per-platform "cookies" option at the saved files."""
    for platform in PLATFORMS:
        path = cookie_file(platform)
        config.set(("extractor", platform), "cookies",
                   str(path) if path.exists() else None)
        # gallery-dl would otherwise rewrite the file after each run.
        config.set(("extractor", platform), "cookies-update", False)


def installed_browsers():
    found = []
    for browser in BROWSERS:
        try:
            if browser == "firefox":
                paths = browser_cookies._firefox_browser_directory(browser)
            else:
                paths = browser_cookies._chromium_browser_settings(
                    browser)["directory"]
        except Exception:
            continue
        if isinstance(paths, str):
            paths = (paths,)
        if any(os.path.isdir(p) for p in paths):
            found.append(browser)
    return found


def overview():
    data = load().get("cookies", {})
    return {
        # A phone has no readable browsers: you log in inside the app.
        "browsers": [] if paths.ANDROID else [
            {"id": b, "name": BROWSERS[b][0]} for b in installed_browsers()],
        "platforms": [
            {"id": platform, "name": info["name"], "login": info["login"],
             **status(platform, data.get(platform) or {})}
            for platform, info in PLATFORMS.items()
        ],
    }


def status(platform, entry=None):
    if entry is None:
        entry = load().get("cookies", {}).get(platform) or {}
    if not entry:
        return {"source": None}
    if not cookie_file(platform).exists():
        # Saved by an older version that re-read the browser on every scan.
        return {"source": None, "browser": entry.get("browser"),
                "reread": True}
    expires = entry.get("expires")
    return {
        "source": "browser",
        "browser": entry.get("browser"),
        "browser_name": BROWSERS.get(entry.get("browser"), ("",))[0],
        "in_app": entry.get("browser") == "app",
        "username": entry.get("username"),
        "rejected": bool(entry.get("rejected")),
        "lookup_failed": bool(entry.get("lookup_failed")),
        "checked": entry.get("checked"),
        "expires": expires,
        "expired": bool(expires and expires < time.time()),
    }


# --------------------------------------------------------------------------
# changes

def read_browser(platform, browser):
    """Copy the platform's cookies out of a browser and check the login."""
    if browser not in BROWSERS:
        raise ValueError("Unsupported browser.")
    info = PLATFORMS[platform]
    name = BROWSERS[browser][0]
    try:
        jar = list(browser_cookies.load_cookies(
            (browser, None, None, None, "." + info["domains"][0])))
    except Exception as exc:
        log.warning("reading %s cookies failed: %r", browser, exc)
        raise ValueError(_browser_error(browser, exc)) from None

    jar = [c for c in jar if _matches(c.domain, info["domains"])]
    auth = next((c for c in jar if c.name == info["auth"]), None)
    if not jar or (info["auth"] and auth is None):
        raise ValueError(
            f"You're not logged in to {info['name']} in {name}. Click "
            f"\"Open login page\", sign in there, then read again.")
    expires = _seconds(auth.expires) if auth else None
    if expires and expires < time.time():
        raise ValueError(
            f"The {info['name']} login in {name} has expired. Sign in again "
            "there, then read again.")

    username, rejected = _store(platform, jar, browser, expires)
    if rejected:
        raise ValueError(
            f"{info['name']} rejected this login, so the session in {name} "
            "is no longer valid. Sign in again there, then read again.")


def save_app_login(platform, cookie_headers):
    """Save the login made in the app's own login page (Android).

    cookie_headers: {domain: "name=value; name2=value2"} as the WebView
    reports them.
    """
    info = PLATFORMS[platform]
    jar = []
    for domain, header in cookie_headers.items():
        for part in (header or "").split(";"):
            name, sep, value = part.strip().partition("=")
            if sep and name:
                jar.append(_session_cookie("." + domain, name, value))
    if not any(c.name == info["auth"] or info["auth"] is None for c in jar):
        raise ValueError(
            f"Not logged in to {info['name']} yet. Sign in on the page, "
            "then tap Save login.")
    _, rejected = _store(platform, jar, "app", None)
    if rejected:
        raise ValueError(
            f"{info['name']} rejected this login. Sign in again.")


def _session_cookie(domain, name, value):
    return Cookie(0, name, value, None, False, domain, True, True, "/", True,
                  True, None, False, None, None, {})


def _store(platform, jar, browser, expires):
    COOKIE_DIR.mkdir(parents=True, exist_ok=True)
    with open(cookie_file(platform), "w", encoding="utf-8") as fp:
        util.cookiestxt_store(fp, jar)
    _set(platform, {"browser": browser, "expires": expires,
                    "checked": int(time.time())})
    username, rejected = whoami(platform)
    _update(platform, username=username, rejected=rejected,
            lookup_failed=not username)
    return username, rejected


def fill_usernames():
    """Look up the account name for logins saved without one."""
    data = load().get("cookies", {})
    for platform, entry in data.items():
        if platform in ("imgur",) or entry.get("username") or \
                entry.get("lookup_failed") or not cookie_file(platform).exists():
            continue
        username, rejected = whoami(platform)
        _update(platform, username=username, rejected=rejected,
                lookup_failed=not username)


def clear(platform):
    cookie_file(platform).unlink(missing_ok=True)
    _set(platform, None)


def open_login(platform, browser):
    """Open the platform's login page in the chosen browser."""
    url = PLATFORMS[platform]["login"]
    exe = _app_path(BROWSERS[browser][1]) if browser in BROWSERS else None
    if exe:
        subprocess.Popen([exe, url], close_fds=True)
        return BROWSERS[browser][0]
    os.startfile(url)
    return None


def whoami(platform):
    """(user name, rejected) for the saved login; best effort."""
    try:
        if platform == "tiktok":
            ex = _extractor("https://www.tiktok.com/@tiktok/posts")
            data = ex._extract_rehydration_data(
                "https://www.tiktok.com/", ["webapp.app-context"])
            user = data.get("user") or {}
            return user.get("uniqueId") or user.get("nickName"), False
        if platform == "instagram":
            ex = _extractor("https://www.instagram.com/instagram/posts/")
            user_id = ex.cookies.get("ds_user_id", domain=".instagram.com")
            if not user_id:
                return None, False
            return ex.api.user_by_id(user_id).get("username"), False
        if platform == "twitter":
            ex = _extractor("https://x.com/x/media")
            twid = unquote(ex.cookies.get("twid", domain=".x.com") or "")
            user_id = twid.partition("u=")[2]
            if not user_id:
                return None, False
            user = ex.api.user_by_rest_id(user_id)
            return ((user.get("core") or {}).get("screen_name") or
                    (user.get("legacy") or {}).get("screen_name")), False
    except Exception as exc:
        text = f"{exc.__class__.__name__}: {exc}".lower()
        rejected = getattr(exc, "status", 0) in (401, 403) or any(
            word in text for word in ("authorization", "authenticat",
                                      "login", "unauthorized"))
        log.warning("%s: couldn't look up the account (%r)", platform, exc)
        return None, rejected
    return None, False


def _extractor(url):
    ex = extractor.find(url)
    ex.initialize()
    return ex


def _set(platform, entry):
    with _lock:
        data = load()
        table = data.setdefault("cookies", {})
        if entry is None:
            table.pop(platform, None)
        else:
            table[platform] = entry
        save(data)
    apply()


def _update(platform, **values):
    with _lock:
        data = load()
        data.setdefault("cookies", {}).setdefault(platform, {}).update(values)
        save(data)


def _matches(domain, domains):
    domain = (domain or "").lstrip(".").lower()
    return any(domain == d or domain.endswith("." + d) for d in domains)


def _seconds(expires):
    # Newer Firefox versions store cookie expiry in milliseconds.
    if not expires:
        return None
    expires = int(expires)
    return expires // 1000 if expires > 100_000_000_000 else expires


def _app_path(exe):
    key_path = rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe}"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, key_path) as key:
                path = winreg.QueryValue(key, None)
        except OSError:
            continue
        if path and os.path.isfile(path.strip('"')):
            return path.strip('"')
    return None


def _browser_error(browser, exc):
    name = BROWSERS[browser][0]
    text = f"{exc.__class__.__name__}: {exc}".lower()
    if isinstance(exc, (PermissionError, sqlite3.OperationalError)) or any(
            word in text for word in ("locked", "being used", "permission",
                                      "unable to open database")):
        if browser in CHROMIUM:
            return (f"{name} is open and keeps its cookies locked. Close "
                    f"{name} completely (also check the system tray), then "
                    "read again. You only need to do this when logging in; "
                    "downloads use the saved copy. Firefox doesn't have this "
                    "limitation.")
        return f"{name}'s cookies are locked. Close {name}, then read again."
    if any(word in text for word in ("decrypt", "dpapi", "app-bound",
                                     "app_bound", "v20")):
        return (f"{name} encrypts its cookies so that only {name} itself can "
                "read them (Chrome and Edge do this on Windows). Use Firefox "
                "or another browser for logging in here.")
    if isinstance(exc, (FileNotFoundError, KeyError)) or \
            "no such file" in text or "not found" in text:
        return (f"Couldn't find {name}'s profile on this computer. Is it "
                "installed and has it been opened at least once?")
    return f"Couldn't read {name}'s cookies. Try closing {name}, then read again."
