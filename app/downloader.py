"""Download the media a user picked, named user_date_id[_nn]_caption
(file shares like Gofile keep their own file names and folder tree)."""

import glob
import hashlib
import logging
import os
import re
import shutil
import threading
import time
import uuid
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

import requests

import paths

log = logging.getLogger("app.download")

WORKERS = 3
CHUNK = 1 << 16
# Sites whose file servers turn away several downloads at once from one
# address (Bunkr answers with 503).
SITE_LIMITS = {"bunkr": 1, "erome": 2, "gofile": 2}
# Answers that mean "busy, try again later" rather than "no such file".
RETRY_STATUS = {408, 429, 500, 502, 503, 504, 520, 521, 522, 523, 524}
RETRIES = 6
NAME_BYTES = 200        # Android limits a file name to 255 bytes, not letters
# Set by the Android app to make finished files show up in the gallery.
on_saved = None
CAPTION_LIMIT = 60
SPEED_WINDOW = 5.0      # seconds of history behind the speed shown
STALLED_AFTER = 8.0     # seconds without data before a file counts as stuck
RECONNECT_AFTER = 30    # ...and before it's dropped and resumed

CONTENT_EXT = {
    "image/jpeg": "jpg", "image/png": "png", "image/webp": "webp",
    "image/gif": "gif", "image/heic": "heic", "image/avif": "avif",
    "video/mp4": "mp4", "video/webm": "webm", "video/quicktime": "mov",
    "audio/mpeg": "mp3", "audio/mp4": "m4a", "audio/aac": "aac",
    "audio/ogg": "ogg", "audio/wav": "wav",
}
INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
RESERVED = re.compile(r"^(con|prn|aux|nul|com\d|lpt\d)(\.|$)", re.I)

_plain = requests.Session()
_plain.headers["User-Agent"] = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:140.0) "
    "Gecko/20100101 Firefox/140.0")


class Cancelled(Exception):
    pass


def clean(text, limit=None):
    text = re.sub(r"\s+", " ", INVALID.sub("", text or "")).strip()
    if limit:
        text = text[:limit]
    return text.rstrip(". ")


def safe_name(name, limit=150):
    """A file or folder name Windows accepts, keeping the extension."""
    name = re.sub(r"\s+", " ", INVALID.sub("_", name or "")).strip().rstrip(". ")
    if len(name) > limit:
        stem, dot, ext = name.rpartition(".")
        if dot and len(ext) <= 10:
            name = stem[:limit - len(ext) - 1].rstrip(". ") + "." + ext
        else:
            name = name[:limit].rstrip(". ")
    if paths.ANDROID and len(name.encode()) > NAME_BYTES:
        stem, dot, ext = name.rpartition(".")
        if dot and len(ext) <= 10:
            name = _fit(stem, NAME_BYTES - len(ext.encode()) - 1) + "." + ext
        else:
            name = _fit(name, NAME_BYTES)
    if not name:
        return "file"
    return "_" + name if RESERVED.match(name) else name


def _fit(text, limit):
    return text.encode()[:limit].decode("utf-8", "ignore").rstrip(". ")


def numbered_name(name, n):
    stem, dot, ext = name.rpartition(".")
    return f"{stem} ({n}).{ext}" if dot and stem else f"{name} ({n})"


def long_path(path):
    """Deep folder trees can pass Windows' 260-character limit."""
    text = os.path.abspath(path)
    if os.name != "nt" or len(text) < 200 or text.startswith("\\\\?\\"):
        return Path(text)
    if text.startswith("\\\\"):
        return Path("\\\\?\\UNC\\" + text[2:])
    return Path("\\\\?\\" + text)


def target_folder(dest, media, subfolders=True):
    post = media.post
    if post.platform == "gofile":
        # The share's folder tree is always recreated.
        base = Path(dest) / "gofile" if subfolders else Path(dest)
        return base.joinpath(*(safe_name(part, 100) for part in post.path))
    if not subfolders:
        return Path(dest)
    return Path(dest) / (clean(post.platform) or "other") / \
        (clean(post.user) or "other")


def file_stem(media, caption=True):
    post = media.post
    user = clean(post.user) or post.platform
    if media.kind == "avatar":
        digest = hashlib.sha1(
            media.urls[0].partition("?")[0].encode()).hexdigest()[:8]
        return f"{user}_avatar_{digest}"

    parts = [user]
    if post.timestamp:
        parts.append(datetime.fromtimestamp(post.timestamp, timezone.utc)
                     .strftime("%Y%m%d"))
    parts.append(post.id)
    visual = sum(m.kind in ("image", "video", "other") for m in post.media)
    if media.kind == "audio":
        parts.append("audio")
    elif visual > 1 or (post.type == "image" and media.kind == "image"):
        parts.append(f"{media.num:02}")
    # A file's own name (e.g. a Bunkr upload) says more than the album's.
    text = clean(media.title or post.desc, CAPTION_LIMIT).replace(" ", "_") \
        if caption else ""
    if text:
        parts.append(text)
    stem = "_".join(parts)
    return _fit(stem, NAME_BYTES) if paths.ANDROID else stem


def headers_for(media):
    headers = dict(media.headers or {})
    if media.post.platform == "tiktok":
        headers["Referer"] = "https://www.tiktok.com/"
    return headers


def extension(response, url, media):
    ctype = response.headers.get("Content-Type", "").split(";")[0].strip()
    if ctype.lower() in CONTENT_EXT:
        return CONTENT_EXT[ctype.lower()]
    match = re.search(r"\.([A-Za-z0-9]{2,5})$", urlsplit(url).path)
    if match:
        ext = match.group(1).lower()
        return "jpg" if ext == "jpeg" else ext
    return media.ext or {"video": "mp4", "audio": "mp3"}.get(media.kind, "jpg")


def probe_size(media):
    """Size in bytes from the server's headers, without downloading."""
    if media.size is not None:
        return media.size or None
    urls = [u for u in media.urls if not u.startswith(("ytdl:", "text:"))]
    size = 0
    if urls:
        session = media.session or _plain
        headers = headers_for(media)
        try:
            response = session.head(urls[0], headers=headers, timeout=15,
                                    allow_redirects=True)
            if response.status_code == 200:
                size = int(response.headers.get("Content-Length") or 0)
            if not size:
                # Some servers refuse HEAD; a one-byte range reveals the total.
                with session.get(urls[0], stream=True, timeout=15, headers={
                        **headers, "Range": "bytes=0-0"}) as response:
                    total = response.headers.get("Content-Range", "")
                    size = int(total.rpartition("/")[2] or 0) \
                        if total.rpartition("/")[2].isdigit() else 0
        except (requests.RequestException, ValueError):
            size = 0
    media.size = size
    return size or None


def _pick_streams(formats):
    """Format ids of the best video-only and audio-only streams that
    Android can put into an MP4 (H.264 and AAC preferred)."""
    def has(f, codec):
        return f.get(codec) not in (None, "none")

    videos = [f for f in formats if has(f, "vcodec") and not has(f, "acodec")]
    audios = [f for f in formats if has(f, "acodec") and not has(f, "vcodec")]
    if not videos or not audios:
        raise ValueError("no separate video and audio streams")
    video = max(videos, key=lambda f: (
        str(f.get("vcodec")).startswith("avc"), f.get("height") or 0,
        f.get("tbr") or 0))
    audio = max(audios, key=lambda f: (
        str(f.get("acodec")).startswith("mp4a"), f.get("tbr") or 0))
    return video["format_id"], audio["format_id"]


def _manifest_info(ydl, url, manifest):
    """Formats from a DASH/HLS manifest gallery-dl already fetched, the way
    gallery-dl's own yt-dlp downloader reads them."""
    from xml.etree import ElementTree
    extr = ydl.get_info_extractor("Generic")
    video_id = extr._generic_id(url)
    data, headers = manifest.get("data"), manifest.get("headers")
    if manifest["type"] == "dash":
        if data is None:
            formats, _ = extr._extract_mpd_formats_and_subtitles(
                url, video_id, headers=headers)
        else:
            if isinstance(data, str):
                data = ElementTree.fromstring(data)
            formats, _ = extr._parse_mpd_formats_and_subtitles(
                data, mpd_id="dash")
    elif manifest["type"] == "hls":
        if data is None:
            formats, _ = extr._extract_m3u8_formats_and_subtitles(
                url, video_id, "mp4", "m3u8_native", headers=headers)
        else:
            formats, _ = extr._parse_m3u8_formats_and_subtitles(
                data, url, "mp4", "m3u8_native", headers=headers)
    else:
        raise ValueError(f"Unsupported manifest type '{manifest['type']}'")
    if headers:
        for fmt in formats:
            fmt["http_headers"] = headers
    return {"extractor": "", "id": video_id, "title": video_id,
            "formats": formats}


# Leftovers of an interrupted download: our .part files, and the separate
# video/audio streams (name.f137.mp4) yt-dlp keeps until it merges them.
UNFINISHED = re.compile(r"(\.part|\.ytdl|\.f\d+\.\w+)$")


def _expected_size(response, offset):
    total = response.headers.get("Content-Range", "").rpartition("/")[2]
    if total.isdigit():
        return int(total)
    length = response.headers.get("Content-Length", "")
    return offset + int(length) if length.isdigit() else 0


def existing(folder, stem, exact=False):
    if exact:                       # stem is the whole file name
        return (folder / stem).is_file()
    pattern = os.path.join(glob.escape(str(folder)), glob.escape(stem) + ".*")
    return any(not UNFINISHED.search(p) for p in glob.glob(pattern))


class Job:
    def __init__(self, items, dest, subfolders=True, caption=True):
        self.id = uuid.uuid4().hex[:12]
        self.items = items
        self.dest = Path(dest)
        self.subfolders = subfolders
        self.caption = caption
        self.total = len(items)
        self.done = 0
        self.skipped = 0
        self.failed = 0
        self.bytes = 0              # received in this run
        self.finished_bytes = 0     # size of the files completed
        self.dropped_bytes = 0      # size of the files skipped or failed
        self.active = {}            # media key -> progress of that file
        self.reserved = set()       # exact file names claimed by this job
        self.errors = []
        self.folders = set()
        self.status = "running"     # running | done | cancelled | error
        self.cancelled = False
        self.lock = threading.Lock()
        self.limits = {site: threading.Semaphore(n)
                       for site, n in SITE_LIMITS.items()}

    def to_json(self):
        with self.lock:
            now = time.monotonic()
            active = [_snapshot(entry, now) for entry in self.active.values()]
            size_done = self.finished_bytes + sum(a["done"] for a in active)
            size_total = sum(m.size or 0 for m in self.items) \
                - self.dropped_bytes
            return {
                "id": self.id,
                "status": self.status,
                "total": self.total,
                "done": self.done,
                "skipped": self.skipped,
                "failed": self.failed,
                "bytes": self.bytes,
                "active": active,
                "queued": max(self.total - self.done - self.skipped
                              - self.failed - len(active), 0),
                "speed": sum(a["speed"] for a in active),
                "size_done": size_done,
                "size_total": max(size_total, size_done),
                "sizes_known": all(m.size for m in self.items),
                "errors": list(self.errors[-50:]),
                "folder": str(self.folder()),
            }

    def folder(self):
        if not self.folders:
            return self.dest
        return Path(os.path.commonpath([str(f) for f in self.folders]))

    def run(self):
        try:
            with ThreadPoolExecutor(WORKERS) as pool:
                list(pool.map(self._one, self.items))
            self.status = "cancelled" if self.cancelled else "done"
        except Exception as exc:
            log.exception("job failed")
            self.status = "error"
            self.errors.append(["", str(exc)])

    def _one(self, media):
        if self.cancelled:
            return
        shown = target_folder(self.dest, media, self.subfolders)
        folder = long_path(shown)
        exact = bool(media.filename)
        stem = media.filename or file_stem(media, self.caption)
        with self.lock:
            self.folders.add(shown)
        try:
            folder.mkdir(parents=True, exist_ok=True)
            if exact:
                stem, there = self._claim_name(folder, stem, media.size)
            else:
                there = existing(folder, stem)
        except OSError as exc:
            self._failed(media, stem, exc)
            return
        if there:
            with self.lock:
                self.skipped += 1
                self.dropped_bytes += media.size or 0
            return
        with self.limits.get(media.post.platform) or nullcontext():
            self._download_media(media, folder, stem)

    def _claim_name(self, folder, name, size):
        """(name to save as, whether that file is already there). A file of
        another size under the same name is a different file."""
        with self.lock:
            candidate, n = name, 2
            while True:
                key = (str(folder).lower(), candidate.lower())
                path = folder / candidate
                if key not in self.reserved:
                    if not path.is_file():
                        self.reserved.add(key)
                        return candidate, False
                    if not size or path.stat().st_size == size:
                        return candidate, True
                candidate, n = numbered_name(name, n), n + 1

    def _download_media(self, media, folder, stem):
        if self.cancelled:
            return
        now = time.monotonic()
        with self.lock:
            self.active[media.key] = {
                "name": stem, "done": 0, "total": media.size or 0,
                "state": "connecting", "since": now, "note": "",
                "attempt": 1, "retry_at": 0, "samples": deque()}
        try:
            urls, session = media.urls, media.session
            resolved = False
            if not urls and media.resolve:
                urls, session = media.resolve()
                resolved = True
            try:
                self._fetch(urls, session, folder, stem, media)
            except Cancelled:
                raise
            except Exception:
                if resolved or not media.resolve:
                    raise
                # Links in a scan expire after a few hours; get fresh ones.
                urls, session = media.resolve()
                self._fetch(urls, session, folder, stem, media)
            with self.lock:
                self.done += 1
                self.finished_bytes += \
                    media.size or self.active[media.key]["done"]
        except Cancelled:
            pass
        except Exception as exc:
            self._failed(media, stem, exc)
        finally:
            with self.lock:
                self.active.pop(media.key, None)

    def _failed(self, media, stem, exc):
        log.warning("%s: %s", stem, exc)
        with self.lock:
            self.failed += 1
            self.dropped_bytes += media.size or 0
            self.errors.append([stem, str(exc) or exc.__class__.__name__])

    def _state(self, media, **values):
        with self.lock:
            entry = self.active[media.key]
            if "state" in values:
                entry["since"] = time.monotonic()
                entry["samples"].clear()
            entry.update(values)

    def _progress(self, media, done, received):
        now = time.monotonic()
        with self.lock:
            self.bytes += received
            entry = self.active[media.key]
            entry.update(done=done, state="downloading", since=now)
            samples = entry["samples"]
            if len(samples) > 1 and now - samples[-2][0] < 0.25:
                samples[-1] = (now, done)
            else:
                samples.append((now, done))
            while len(samples) > 2 and now - samples[0][0] > SPEED_WINDOW:
                samples.popleft()

    def _fetch(self, urls, session, folder, stem, media):
        last_error = "no download link"
        for url in urls:
            if self.cancelled:
                raise Cancelled()
            if url.startswith("ytdl:"):
                # Best quality first; direct links (if any) follow as fallback.
                try:
                    return self._ytdl(url[5:], folder, stem, media, session)
                except Cancelled:
                    raise
                except Exception as exc:
                    last_error = str(exc)
                    continue
            try:
                return self._download(url, session, folder, stem, media)
            except Cancelled:
                raise
            except Exception as exc:
                last_error = str(exc) or exc.__class__.__name__
        raise RuntimeError(last_error)

    def _download(self, url, session, folder, stem, media):
        """Fetch one URL into folder/stem.<ext>. Busy servers are retried
        with growing pauses, and a partial file continues where it
        stopped (also one left by an earlier, cancelled run)."""
        session = session or _plain
        if media.filename:
            part = folder / f"{stem}.part"
        else:
            part = next((Path(p) for p in glob.glob(os.path.join(
                glob.escape(str(folder)), glob.escape(stem) + ".*.part"))),
                None)
        error = "no answer"
        for attempt in range(RETRIES + 1):
            if attempt:
                self._state(media, state="retrying", note=error,
                            attempt=attempt + 1,
                            retry_at=time.monotonic() + delay)
                self._pause(delay)
            delay = min(5 * 2 ** attempt, 60)
            self._state(media, state="connecting")
            headers = headers_for(media)
            offset = part.stat().st_size if part and part.exists() else 0
            if offset:
                headers["Range"] = f"bytes={offset}-"
            try:
                response = session.get(url, headers=headers, stream=True,
                                       timeout=(15, RECONNECT_AFTER))
            except requests.RequestException as exc:
                error = str(exc) or exc.__class__.__name__
                continue
            with response:
                status = response.status_code
                if status in RETRY_STATUS:
                    error = f"HTTP {status}"
                    retry_after = response.headers.get("Retry-After", "")
                    if retry_after.isdigit():
                        delay = min(int(retry_after), 300)
                    continue
                if status == 416 and offset:
                    part.unlink(missing_ok=True)     # stale partial file
                    error = "HTTP 416"
                    continue
                if status not in (200, 206):
                    raise RuntimeError(f"HTTP {status}")
                if media.validate and not media.validate(response):
                    # e.g. Bunkr serving its "maintenance" clip instead
                    error = "file server is in maintenance"
                    delay = 60
                    continue
                if part is None:
                    ext = extension(response, url, media)
                    part = folder / f"{stem}.{ext}.part"
                resume = status == 206 and offset
                total = _expected_size(response, offset if resume else 0)
                done = offset if resume else 0
                if total:
                    media.size = media.size or total
                    self._state(media, total=total)
                self._progress(media, done, 0)
                try:
                    with open(part, "ab" if resume else "wb") as fh:
                        for chunk in response.iter_content(CHUNK):
                            if self.cancelled:
                                raise Cancelled()
                            fh.write(chunk)
                            done += len(chunk)
                            self._progress(media, done, len(chunk))
                except (requests.RequestException, OSError) as exc:
                    error = f"connection dropped ({exc.__class__.__name__})"
                    continue
                if total and part.stat().st_size < total:
                    error = "download ended early"
                    continue
                final = folder / part.name[:-len(".part")]
                os.replace(part, final)
                self._saved(final)
                return
        raise RuntimeError(f"{error} (gave up after {RETRIES + 1} tries)")

    def _saved(self, path):
        if on_saved:
            try:
                on_saved(str(path))
            except Exception as exc:
                log.warning("after saving %s: %s", path, exc)

    def _pause(self, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if self.cancelled:
                raise Cancelled()
            time.sleep(0.5)

    def _ytdl(self, url, folder, stem, media, session):
        if paths.ANDROID:
            return self._ytdl_android(url, folder, stem, media, session)
        import yt_dlp
        options = self._ytdl_options(media, folder / (stem + ".%(ext)s"))
        options["format"] = "bv*+ba/b"
        options["merge_output_format"] = "mp4"
        if paths.FFMPEG.is_file():
            # The packaged app ships ffmpeg for merging video and audio.
            options["ffmpeg_location"] = str(paths.FFMPEG)
        with yt_dlp.YoutubeDL(options) as ydl:
            self._ytdl_login(ydl, session)
            if media.manifest:
                ydl.process_ie_result(
                    _manifest_info(ydl, url, media.manifest), download=True)
            else:
                ydl.download([url])
        if not existing(folder, stem):
            raise RuntimeError("yt-dlp didn't produce a file")

    def _ytdl_android(self, url, folder, stem, media, session):
        """No ffmpeg on the phone: fetch the video and audio streams apart
        and let Android's own muxer join them."""
        import yt_dlp
        from java import jclass
        work = paths.CACHE / "mux" / media.key
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True)
        try:
            options = self._ytdl_options(media, work / "%(format_id)s.%(ext)s")
            with yt_dlp.YoutubeDL(options) as ydl:
                self._ytdl_login(ydl, session)
                info = _manifest_info(ydl, url, media.manifest) \
                    if media.manifest else ydl.extract_info(url, download=False)
                video, audio = _pick_streams(info.get("formats") or ())
                # Only the formats: a choice yt-dlp already made (a merge it
                # can't do without ffmpeg) must not carry over.
                info = {key: info[key] for key in (
                    "id", "title", "extractor", "extractor_key", "formats")
                    if key in info}
                ydl.params["format"] = f"{video},{audio}"
                ydl.format_selector = ydl.build_format_selector(
                    ydl.params["format"])
                ydl.process_ie_result(info, download=True)
            files = {p.stem: p for p in work.iterdir() if p.is_file()}
            merged = work / "merged.mp4"
            jclass("io.github.bayorumor.mediadownloader.Muxer").merge(
                str(files[video]), str(files[audio]), str(merged))
            final = folder / f"{stem}.mp4"
            shutil.move(str(merged), str(final))
            self._saved(final)
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def _ytdl_login(self, ydl, session):
        # The site login lives in gallery-dl's session; pass it along.
        for cookie in getattr(session, "cookies", ()):
            ydl.cookiejar.set_cookie(cookie)

    def _ytdl_options(self, media, outtmpl):
        seen = {}

        def progress(info):
            # Count bytes like direct downloads do, and honour Cancel.
            if self.cancelled:
                raise Cancelled()
            done = info.get("downloaded_bytes") or 0
            name = info.get("filename") or ""
            total = info.get("total_bytes") or info.get("total_bytes_estimate")
            if total:
                self._state(media, total=int(total))
            self._progress(media, done, max(done - seen.get(name, 0), 0))
            seen[name] = done

        return {
            "outtmpl": str(outtmpl),
            "quiet": True,
            "no_warnings": True,
            "noprogress": True,
            "progress_hooks": [progress],
        }


def _snapshot(entry, now):
    """One file's progress as the page shows it."""
    idle = now - entry["since"]
    state, speed = entry["state"], 0
    samples = entry["samples"]
    if state == "downloading":
        if idle > STALLED_AFTER:
            state = "stalled"
        elif len(samples) > 1 and now > samples[0][0]:
            speed = (samples[-1][1] - samples[0][1]) / (now - samples[0][0])
    return {
        "name": entry["name"], "done": entry["done"], "total": entry["total"],
        "speed": int(speed), "state": state, "idle": int(idle),
        "note": entry["note"], "attempt": entry["attempt"],
        "attempts": RETRIES + 1, "reconnect_after": RECONNECT_AFTER,
        "retry_in": max(int(entry["retry_at"] - now + 0.5), 0),
    }
