"""Local web UI for gallery-dl: scan a link, pick what to keep, download it.

Started by launcher.py (run.bat, or MediaDownloader.exe when packaged).
"""

import atexit
import hashlib
import logging
import os
import shutil
import subprocess
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from flask import Flask, abort, jsonify, request, send_file, send_from_directory

import app_update
import downloader
import paths
import scanner
import settings
import updater
from version import APP_VERSION

STATIC = paths.STATIC
THUMB_CACHE = paths.CACHE / "thumbs"
DEFAULT_DEST = paths.DEFAULT_DEST
# Finished scans and jobs kept for the page; older ones are dropped so their
# sessions and metadata don't pile up while the app stays open.
KEEP_FINISHED = 5

HOST = "127.0.0.1"
PORT = int(os.environ.get("MDL_PORT", "8765"))
ALLOWED_HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
ALLOWED_ORIGINS = {f"http://{host}" for host in ALLOWED_HOSTS}
# On Android any other app on the phone can reach localhost, so the window
# gets a random token that every request must carry (as a cookie).
TOKEN = os.environ.get("MDL_TOKEN")

app = Flask(__name__, static_folder=None)
scans = {}
jobs = {}
# Set by setup(): how the launcher quits or restarts the app.
hooks = {"quit": None, "restart": None, "has_window": False}


@app.before_request
def guard():
    # Only this page may drive the API: other sites open in the browser
    # could otherwise make it download files or open folders.
    if request.host not in ALLOWED_HOSTS:
        abort(403)
    origin = request.headers.get("Origin")
    if origin and origin not in ALLOWED_ORIGINS:
        abort(403)
    if request.method == "POST" and not request.is_json:
        abort(415)
    if TOKEN and TOKEN not in (request.cookies.get("mdl"),
                               request.args.get("token")):
        abort(403)


@app.get("/")
def index():
    response = send_from_directory(STATIC, "index.html")
    if TOKEN:
        response.set_cookie("mdl", TOKEN, httponly=True, samesite="Strict")
    return response


@app.get("/static/<path:name>")
def static_file(name):
    return send_from_directory(STATIC, name)


@app.get("/api/config")
def config():
    return {"dest": str(DEFAULT_DEST), "has_window": hooks["has_window"],
            "version": APP_VERSION, "android": paths.ANDROID}


@app.get("/api/app-update")
def app_release():
    return app_update.check(refresh=request.args.get("refresh") == "1")


@app.post("/api/quit")
def quit_app():
    if hooks["quit"] is None:
        return {"error": "Can't quit from here"}, 400
    threading.Timer(0.3, hooks["quit"]).start()
    return {"ok": True}


@app.post("/api/restart")
def restart_app():
    if hooks["restart"] is None:
        return {"error": "Restart the app manually to apply updates"}, 400
    threading.Timer(0.3, hooks["restart"]).start()
    return {"ok": True}


@app.get("/api/updates")
def updates():
    return updater.overview(refresh=request.args.get("refresh") == "1")


@app.post("/api/updates/install")
def install_update():
    name = str(request.json.get("name") or "")
    if name not in updater.PACKAGES:
        return {"error": "Unknown package"}, 400
    try:
        updater.install(name)
    except ValueError as exc:
        return {"error": str(exc)}, 400
    return updater.overview()


@app.post("/api/updates/revert")
def revert_update():
    name = str(request.json.get("name") or "")
    if name not in updater.PACKAGES:
        return {"error": "Unknown package"}, 400
    updater.revert(name)
    return updater.overview()


@app.post("/api/choose-folder")
def choose_folder():
    initial = Path(str(request.json.get("initial") or "")).expanduser()
    if not initial.is_dir():
        initial = DEFAULT_DEST if DEFAULT_DEST.is_dir() else Path.home()
    # The dialog runs in its own process (Tk wants its own main thread) and
    # leaves its answer in a file.
    with tempfile.TemporaryDirectory() as temp:
        result_file = os.path.join(temp, "folder.txt")
        subprocess.run(
            [*paths.launcher_command(), "--pick-folder", result_file,
             str(initial)],
            timeout=900, creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            with open(result_file, encoding="utf-8") as fp:
                path = fp.read().strip()
        except OSError:
            path = ""
    return {"path": str(Path(path)) if path else None}


@app.post("/api/scan")
def start_scan():
    text = str(request.json.get("url") or "").strip()
    if not text:
        return {"error": "Enter a link or a username"}, 400
    links = scanner.find_links(text)
    if len(links) > scanner.MAX_LINKS:
        return {"error": f"That's {len(links)} links; the limit is "
                         f"{scanner.MAX_LINKS} at a time."}, 400
    if links:
        # A pasted chat message or list: the links are what counts.
        text = links[0]
    try:
        url, platform, username = scanner.resolve_input(
            text, "auto" if len(links) > 1 else
            str(request.json.get("platform") or "auto"),
            str(request.json.get("section") or "posts"))
    except ValueError as exc:
        return {"error": str(exc)}, 400
    password = str(request.json.get("password") or "") or None
    scan = scanner.Scan(url, platform, username, password,
                        links if len(links) > 1 else None)
    _prune(scans, lambda s: s.status != "running")
    scans[scan.id] = scan
    threading.Thread(target=scanner.run_scan, args=(scan,),
                     daemon=True).start()
    return {"id": scan.id}


@app.get("/api/scan/<sid>")
def scan_state(sid):
    scan = _get(scans, sid)
    if request.args.get("v") == str(scan.version):
        return {"version": scan.version, "unchanged": True,
                "status": scan.status, "message": scan.message}
    return jsonify(scan.to_json())


@app.post("/api/scan/<sid>/cancel")
def cancel_scan(sid):
    _get(scans, sid).cancelled = True
    return {"ok": True}


@app.get("/api/thumb/<sid>/<key>")
def thumb(sid, key):
    scan = _get(scans, sid)
    entry = scan.thumbs.get(key)
    if entry is None:
        abort(404)
    url, session, platform, site_headers = entry

    # Keyed without the query string (TikTok signs it per request), so a
    # rescan of the same profile reuses what is already on disk.
    name = hashlib.sha1(
        f"{platform}:{key}:{url.partition('?')[0]}".encode()).hexdigest()
    cached = next(THUMB_CACHE.glob(name + ".*"), None) \
        if THUMB_CACHE.exists() else None
    if cached is None:
        headers = dict(site_headers or {})
        if platform == "tiktok":
            headers["Referer"] = "https://www.tiktok.com/"
        try:
            response = (session or downloader._plain).get(
                url, headers=headers, timeout=20)
        except Exception:
            abort(502)
        if response.status_code != 200:
            abort(502)
        ctype = response.headers.get("Content-Type", "").split(";")[0]
        ext = downloader.CONTENT_EXT.get(ctype.strip().lower(), "img")
        THUMB_CACHE.mkdir(parents=True, exist_ok=True)
        cached = THUMB_CACHE / f"{name}.{ext}"
        # Two requests for the same picture may race; never leave half a file.
        partial = cached.with_name(f"{cached.name}.{threading.get_ident()}")
        partial.write_bytes(response.content)
        os.replace(partial, cached)

    mimetype = {"jpg": "image/jpeg", "img": "image/jpeg"}.get(
        cached.suffix[1:], f"image/{cached.suffix[1:]}")
    response = send_file(cached, mimetype=mimetype)
    response.headers["Cache-Control"] = "private, max-age=86400"
    return response


@app.post("/api/sizes")
def sizes():
    scan = _get(scans, str(request.json.get("scan")))
    keys = [k for k in (request.json.get("keys") or ())[:150]
            if k in scan.media]
    with ThreadPoolExecutor(8) as pool:
        found = list(pool.map(downloader.probe_size,
                              (scan.media[k] for k in keys)))
    return dict(zip(keys, found))


@app.get("/api/settings")
def get_settings():
    return settings.overview()


@app.post("/api/settings/browser")
def cookies_from_browser():
    return _settings_change(lambda platform: settings.read_browser(
        platform, str(request.json.get("browser") or "")))


@app.post("/api/settings/login")
def open_login_page():
    platform = str(request.json.get("platform") or "")
    if platform not in settings.PLATFORMS:
        return {"error": "Unknown platform"}, 400
    opened = settings.open_login(platform, str(request.json.get("browser")))
    return {"opened_in": opened}


@app.post("/api/settings/names")
def look_up_names():
    settings.fill_usernames()
    return settings.overview()


@app.post("/api/settings/clear")
def clear_cookies():
    return _settings_change(settings.clear)


def _settings_change(action):
    platform = str(request.json.get("platform") or "")
    if platform not in settings.PLATFORMS:
        return {"error": "Unknown platform"}, 400
    try:
        action(platform)
    except ValueError as exc:
        return {"error": str(exc)}, 400
    return settings.overview()


@app.post("/api/download")
def start_download():
    body = request.json
    scan = _get(scans, str(body.get("scan")))
    items = [scan.media[k] for k in body.get("keys") or ()
             if k in scan.media]
    if not items:
        return {"error": "Nothing selected"}, 400
    dest = Path(str(body.get("dest") or DEFAULT_DEST)).expanduser()
    if not dest.is_absolute():
        dest = paths.BASE / dest
    job = downloader.Job(items, dest, body.get("subfolders") is not False,
                         body.get("caption") is not False)
    _prune(jobs, lambda j: j.status != "running")
    jobs[job.id] = job
    threading.Thread(target=job.run, daemon=True).start()
    return {"id": job.id}


@app.get("/api/job/<jid>")
def job_state(jid):
    return jsonify(_get(jobs, jid).to_json())


@app.post("/api/job/<jid>/cancel")
def cancel_job(jid):
    _get(jobs, jid).cancelled = True
    return {"ok": True}


@app.post("/api/job/<jid>/open")
def open_job_folder(jid):
    folder = _get(jobs, jid).folder()
    if not folder.is_dir():
        return {"error": "Folder doesn't exist yet"}, 404
    os.startfile(folder)
    return {"ok": True}


def _prune(table, finished):
    done = [key for key, item in table.items() if finished(item)]
    for key in done[:-KEEP_FINISHED]:
        del table[key]


def _clear_thumb_cache():
    """Thumbnails only live for one session of the app."""
    shutil.rmtree(THUMB_CACHE, ignore_errors=True)


def _get(table, key):
    item = table.get(key)
    if item is None:
        abort(404)
    return item


def setup(quit_app=None, restart_app=None, has_window=False):
    """Everything the app needs before serving its first request."""
    hooks.update(quit=quit_app, restart=restart_app, has_window=has_window)
    console = logging.StreamHandler()
    console.setLevel(logging.WARNING)
    logging.getLogger().addHandler(console)
    scanner.install_log_handler()
    scanner.configure()
    settings.apply()
    # Cleared on start too: closing a console window kills the process
    # before exit handlers get to run.
    _clear_thumb_cache()
    atexit.register(_clear_thumb_cache)


def cleanup():
    _clear_thumb_cache()
