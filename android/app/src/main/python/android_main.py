"""What the Android app calls: start the local server, save logins, and
report download progress for the notification."""

import os
import secrets
import socket
import threading

# Kept the same between launches: the page's saved preferences belong to it.
PORT = 47821

_lock = threading.Lock()
_url = None


def start(data_dir, static_dir, download_dir):
    """Start the server once per process and return the page's address."""
    global _url
    with _lock:
        if _url:
            return _url
        port = _free_port()
        token = secrets.token_urlsafe(24)
        os.environ.update(
            MDL_ANDROID="1", MDL_DATA=data_dir, MDL_STATIC=static_dir,
            MDL_DEST=download_dir, MDL_PORT=str(port), MDL_TOKEN=token)

        # Updates must be in place before gallery_dl is first imported.
        import updater
        updater.bootstrap()
        updater.verify_active()

        import downloader
        import server
        from werkzeug.serving import make_server

        server.setup(has_window=True)
        downloader.on_saved = _add_to_gallery
        httpd = make_server("127.0.0.1", port, server.app, threaded=True)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        _url = f"http://127.0.0.1:{port}/?token={token}"
        return _url


def _free_port():
    for port in (PORT, PORT + 1, 0):
        with socket.socket() as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind(("127.0.0.1", port))
            except OSError:
                continue
            return sock.getsockname()[1]
    raise OSError("no free port")


def _add_to_gallery(path):
    """Tell Android about a new file so gallery apps show it."""
    from java import jclass
    app = jclass("com.chaquo.python.Python").getPlatform().getApplication()
    jclass("android.media.MediaScannerConnection").scanFile(
        app, [path], None, None)


def login_info(platform):
    """[name, login page, cookie domains...] for the login screen."""
    import settings
    info = settings.PLATFORMS[platform]
    return [info["name"], info["login"], *info["domains"]]


def save_login(platform, domains, cookie_headers):
    """Returns an error message, or "" once the login is saved."""
    import settings
    try:
        settings.save_app_login(platform, dict(zip(domains, cookie_headers)))
    except ValueError as exc:
        return str(exc)
    except Exception as exc:
        return f"Couldn't save the login: {exc}"
    return ""


def download_status():
    """[text, files finished, files in total], or None when nothing runs."""
    import server
    running = [job.to_json() for job in list(server.jobs.values())
               if job.status == "running"]
    if not running:
        return None
    total = sum(job["total"] for job in running)
    finished = sum(job["done"] + job["skipped"] + job["failed"]
                   for job in running)
    speed = sum(job["speed"] for job in running)
    return [f"{finished} of {total} files · {speed / 1e6:.1f} MB/s",
            finished, total]
