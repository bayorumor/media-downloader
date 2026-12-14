"""Starts Media Downloader: the local server plus the window it shows in.

The window is Microsoft Edge in app mode (no tabs or address bar) with its
own profile under data/window, so closing it also stops the app. Without
Edge it falls back to the default browser and the page shows a Quit button.

Also the entry point for two helper processes:
  --pick-folder RESULT_FILE INITIAL_DIR   folder dialog (needs its own Tk)
  --self-test NAME VERSION RESULT_FILE    checks a downloaded update
"""

import os
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

import paths
import updater

HOST = "127.0.0.1"
PORT = int(os.environ.get("MDL_PORT", "8765"))
EDGE = (
    Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
    / "Microsoft" / "Edge" / "Application" / "msedge.exe",
    Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
    / "Microsoft" / "Edge" / "Application" / "msedge.exe",
)


def main():
    args = sys.argv[1:]
    if args[:1] == ["--pick-folder"]:
        return pick_folder(args[1], args[2])
    if args[:1] == ["--self-test"]:
        return updater.self_test(*args[1:4])

    _redirect_output()
    updater.bootstrap()
    updater.verify_active()

    url = f"http://{HOST}:{PORT}/"
    restarted = "--restarted" in args
    if not restarted and _port_open():
        # Already running: just bring up another window for it.
        if "--no-window" in args:
            print(f"Port {PORT} is already in use (is the app running?)",
                  flush=True)
            sys.exit(1)
        open_window(url)
        return

    import server

    stop = threading.Event()
    windowed = "--no-window" not in args
    state = {"window": None}

    def quit_app():
        stop.set()

    def restart_app():
        subprocess.Popen(
            [*paths.launcher_command(), "--restarted",
             *(a for a in args if a == "--no-window")],
            creationflags=subprocess.DETACHED_PROCESS
            | subprocess.CREATE_NEW_PROCESS_GROUP, close_fds=True)
        stop.set()

    httpd = _serve(server.app, wait=restarted)
    server.setup(quit_app=quit_app, restart_app=restart_app,
                 has_window=windowed and _edge() is not None)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    print(f"Media Downloader running at {url}", flush=True)

    if windowed:
        window = state["window"] = open_window(url)
        if window is not None:
            def watch():
                window.wait()
                stop.set()
            threading.Thread(target=watch, daemon=True).start()

    try:
        stop.wait()
    except KeyboardInterrupt:
        pass
    window = state["window"]
    if window is not None and window.poll() is None:
        window.terminate()
    server.cleanup()
    # Stop the serving loop before closing its socket, or that thread dies
    # with an error in the log.
    httpd.shutdown()
    httpd.server_close()
    os._exit(0)


def open_window(url):
    """Edge app window owned by this app; the default browser otherwise."""
    edge = _edge()
    if edge is None:
        webbrowser.open(url)
        return None
    paths.BROWSER_PROFILE.mkdir(parents=True, exist_ok=True)
    return subprocess.Popen([
        str(edge), f"--app={url}",
        f"--user-data-dir={paths.BROWSER_PROFILE}",
        "--no-first-run", "--no-default-browser-check",
        "--disable-features=Translate", "--window-size=1280,880",
    ])


def pick_folder(result_file, initial):
    import tkinter
    from tkinter import filedialog
    root = tkinter.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    path = filedialog.askdirectory(parent=root, initialdir=initial,
                                   title="Choose the download folder")
    root.destroy()
    with open(result_file, "w", encoding="utf-8") as fp:
        fp.write(path or "")


def _edge():
    return next((path for path in EDGE if path.is_file()), None)


def _port_open():
    with socket.socket() as sock:
        sock.settimeout(0.5)
        return sock.connect_ex((HOST, PORT)) == 0


def _serve(app, wait):
    from werkzeug.serving import make_server
    # After a restart the old process may still hold the port for a moment.
    for _ in range(40 if wait else 1):
        try:
            return make_server(HOST, PORT, app, threaded=True)
        except OSError:
            if not wait:
                raise
            time.sleep(0.25)
    return make_server(HOST, PORT, app, threaded=True)


def _redirect_output():
    """A windowed .exe has no console; keep the log in data/logs instead."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    paths.LOGS.mkdir(parents=True, exist_ok=True)
    log_file = paths.LOGS / "app.log"
    if log_file.exists() and log_file.stat().st_size > 2_000_000:
        log_file.replace(log_file.with_suffix(".old.log"))
    stream = open(log_file, "a", encoding="utf-8", buffering=1)
    sys.stdout = sys.stderr = stream


if __name__ == "__main__":
    main()
