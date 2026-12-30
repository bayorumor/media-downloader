"""Turn a link into posts and media using gallery-dl's extractors.

TikTok profiles take a fast path: the post list API already carries covers,
photos and music, so a profile scan needs a handful of requests instead of
one page load per post. Every other link (TikTok single posts and the other
platforms gallery-dl supports) goes through the extractor's normal message
stream.
"""

import logging
import re
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import partial

from gallery_dl import config as gdl_config, exception, extractor
from gallery_dl.extractor.message import Message
from gallery_dl.extractor.tiktok import TiktokExtractor

import settings
from downloader import numbered_name, safe_name

log = logging.getLogger("app.scan")

IMAGE_EXT = {"jpg", "jpeg", "png", "webp", "gif", "avif", "heic", "bmp"}
VIDEO_EXT = {"mp4", "webm", "mov", "mkv", "m4v"}
AUDIO_EXT = {"mp3", "m4a", "aac", "ogg", "opus", "wav", "flac"}
KINDS = {"video", "image", "audio", "avatar"}

# The TikTok post list endpoint sometimes stops paginating early, so a
# profile is listed several times and the results merged.
MAX_PROFILE_ATTEMPTS = 4

AUTH_WORDS = ("login", "log in", "authenticat", "unauthorized")

MAX_LINKS = 300
URL = re.compile(r"(?:https?://|www\.)[^\s<>\"'\u3000]+", re.I)


def find_links(text):
    """Every link in some pasted text, in order and without repeats: a
    chat message or a list of links works as well as a single link."""
    links = []
    for found in URL.findall(text or ""):
        link = found.rstrip(".,;:!?)]}>")
        if link.lower().startswith("www."):
            link = "https://" + link
        if link not in links:
            links.append(link)
    return links

_current = threading.local()


@dataclass(eq=False)
class Media:
    key: str
    kind: str                       # video | image | audio | avatar | other
    urls: list
    thumb: str | None = None        # remote URL shown as preview
    num: int = 0
    width: int = 0
    height: int = 0
    ext: str = ""
    session: object = None          # requests session able to fetch urls
    resolve: object = None          # () -> (urls, session), for expiring links
    size: int | None = None         # bytes; 0 = asked but unknown
    headers: dict | None = None     # extra request headers the site wants
    title: str | None = None        # the file's own name, when it has one
    validate: object = None         # (response) -> False if not the file
    filename: str | None = None     # save under exactly this name (Gofile)
    manifest: dict | None = None    # DASH/HLS data for "ytdl:" links
    post: "Post" = None

    def to_json(self, scan_id):
        return {
            "key": self.key,
            "kind": self.kind,
            "num": self.num,
            "w": self.width,
            "h": self.height,
            "size": self.size or None,
            "title": self.title,
            "name": self.filename,
            "thumb": f"/api/thumb/{scan_id}/{self.key}" if self.thumb else None,
        }


@dataclass(eq=False)
class Post:
    id: str
    type: str                       # video | image | avatar | other
    platform: str
    user: str = ""
    timestamp: int = 0
    desc: str = ""
    url: str = ""
    duration: int = 0
    thumb: str | None = None
    session: object = None
    media: list = field(default_factory=list)
    # Folder trees (Gofile): the folder's name, the folder it's in, and the
    # folder names leading to it, which downloads recreate.
    name: str = ""
    parent: str | None = None
    path: tuple = ()

    def to_json(self, scan_id):
        thumb = None
        if self.thumb:
            thumb = f"/api/thumb/{scan_id}/{self.id}-c"
        else:
            thumb = next((f"/api/thumb/{scan_id}/{m.key}"
                          for m in self.media if m.thumb), None)
        return {
            "id": self.id,
            "type": self.type,
            "platform": self.platform,
            "user": self.user,
            "ts": self.timestamp,
            "desc": self.desc,
            "url": self.url,
            "duration": self.duration,
            "thumb": thumb,
            "name": self.name,
            "parent": self.parent,
            "media": [m.to_json(scan_id) for m in self.media],
        }


class Scan:
    def __init__(self, url, platform=None, username=None, password=None,
                 urls=None):
        self.id = uuid.uuid4().hex[:12]
        self.url = url
        self.urls = urls or [url]   # several when a list of links was pasted
        self.failed_links = []      # [{"url", "error"}] for links that failed
        self.username = username    # set when scanning a profile by name
        self.password = password    # for password-protected folders (Gofile)
        self.needs_password = False
        self.locked_folders = []    # subfolders that couldn't be opened
        self.status = "running"     # running | done | error | cancelled
        self.message = "Starting…"
        self.error = None
        self.last_error = None      # last error gallery-dl logged
        self.platform = None
        self.profile = None
        self.avatar = None          # Media
        self.posts = {}             # post id -> Post
        self.media = {}             # media key -> Media
        self.thumbs = {}            # key -> (url, session, platform, headers)
        self.version = 0
        self.cancelled = False
        self.lock = threading.Lock()

    def add_post(self, post):
        with self.lock:
            if post.id in self.posts:
                return False
            self.posts[post.id] = post
            if post.thumb:
                self.thumbs[post.id + "-c"] = (
                    post.thumb, post.session, post.platform, None)
            for media in post.media:
                self._register(post, media)
            self.version += 1
            return True

    def add_media(self, post, media):
        with self.lock:
            post.media.append(media)
            self._register(post, media)
            self.version += 1

    def set_thumb(self, media, url):
        with self.lock:
            media.thumb = url
            self.thumbs[media.key] = (url, media.session,
                                      media.post.platform, media.headers)
            self.version += 1

    def set_avatar(self, owner, media):
        with self.lock:
            self.avatar = media
            self._register(owner, media)
            self.version += 1

    def _register(self, post, media):
        media.post = post
        self.media[media.key] = media
        if media.thumb:
            # The site's own headers (e.g. Bunkr's and Erome's Referer)
            # are needed for previews just as for downloads.
            self.thumbs[media.key] = (media.thumb, media.session,
                                      post.platform, media.headers)

    def to_json(self):
        with self.lock:
            posts = sorted(self.posts.values(), key=lambda p: -p.timestamp)
            return {
                "id": self.id,
                "url": self.url,
                "status": self.status,
                "message": self.message,
                "error": self.error,
                "needs_password": self.needs_password,
                "bulk": len(self.urls) > 1,
                "failed_links": list(self.failed_links),
                "platform": self.platform,
                "tree": self.platform == "gofile",
                "profile": self.profile,
                "avatar": self.avatar and self.avatar.to_json(self.id),
                "version": self.version,
                "posts": [p.to_json(self.id) for p in posts],
            }


def run_scan(scan):
    _current.scan = scan
    try:
        bulk = len(scan.urls) > 1
        if bulk:
            scan_links(scan)
        else:
            scan_one(scan)

        if scan.cancelled:
            scan.status = "cancelled"
            scan.message = "Scan stopped."
        elif not scan.posts and not scan.avatar:
            scan.status = "error"
            scan.error = _failed_summary(scan) if bulk \
                else _explain(scan, None)
        else:
            scan.status = "done"
            if bulk:
                scan.message = _links_summary(scan)
            elif scan.platform == "gofile":
                scan.message = _folder_summary(scan)
            elif not (scan.profile and scan.profile.get("missing")):
                scan.message = (f"Found {len(scan.posts)} post"
                               f"{'' if len(scan.posts) == 1 else 's'}.")
    except Exception as exc:
        log.warning("scan failed: %s (%s: %s)", scan.url,
                    exc.__class__.__name__, exc)
        scan.status = "error"
        scan.error = _explain(scan, exc)
    finally:
        if scan.password and scan.platform:
            gdl_config.unset(("extractor", scan.platform), "password")
        _current.scan = None
        with scan.lock:
            scan.version += 1


def scan_one(scan):
    ex = extractor.find(scan.url)
    if ex is None:
        raise ValueError("This link isn't recognized: the platform isn't "
                         "supported by gallery-dl, or the link is wrong.")
    scan.platform = ex.category
    if scan.password:
        # Read by the extractor (and its subfolders) while it runs.
        gdl_config.set(("extractor", ex.category), "password", scan.password)
    if ex.category == "tiktok" and ex.subcategory in ("user", "posts"):
        scan_tiktok_profile(scan, scan.username or ex.groups[0])
    elif scan.username or _profile_link(ex):
        scan.username = scan.username or ex.groups[0]
        scan_profile(scan)
    else:
        scan.message = "Reading link…"
        scan_generic(scan, ex)


def scan_links(scan):
    """Several links into one result: each link's posts join the same grid,
    and a link that fails is listed instead of stopping the others."""
    total = len(scan.urls)
    for number, url in enumerate(scan.urls, 1):
        if scan.cancelled:
            return
        scan.message = f"Reading link {number} of {total}…"
        scan.last_error = None
        scan.platform = None
        before = len(scan.media)
        try:
            ex = extractor.find(url)
            if ex is None:
                raise ValueError("Not a link gallery-dl recognizes.")
            scan.platform = ex.category
            scan_generic(scan, ex)
            if len(scan.media) == before:
                raise ValueError("No media found there.")
        except Exception as exc:
            log.warning("link failed: %s (%s: %s)", url,
                        exc.__class__.__name__, exc)
            with scan.lock:
                scan.failed_links.append(
                    {"url": url, "error": _explain(scan, exc) or str(exc)})
                scan.version += 1
    scan.platform = "links"


def _links_summary(scan):
    posts = len(scan.posts)
    text = (f"Found {posts} post{'' if posts == 1 else 's'} "
            f"in {len(scan.urls) - len(scan.failed_links)} of "
            f"{len(scan.urls)} links.")
    if scan.failed_links:
        text += f" {len(scan.failed_links)} couldn't be read: see below."
    return text


def _failed_summary(scan):
    first = scan.failed_links[0]["error"] if scan.failed_links else ""
    return f"None of the {len(scan.urls)} links could be read. {first}".strip()


def _folder_summary(scan):
    folders, files = len(scan.posts), len(scan.media)
    text = (f"Found {files} file{'' if files == 1 else 's'} in {folders} "
            f"folder{'' if folders == 1 else 's'}.")
    if scan.locked_folders:
        names = ", ".join(name for name, _ in scan.locked_folders[:5])
        text += (f" Couldn't open {len(scan.locked_folders)} "
                 f"({names}): {scan.locked_folders[0][1]}")
    return text


def _explain(scan, exc):
    """Turn a failure into a message that says what to do about it."""
    platform = scan.platform or ""
    name = settings.PLATFORMS.get(platform, {}).get("name", platform)
    detail = scan.last_error or (exc and (str(exc) or exc.__class__.__name__))
    auth = (isinstance(exc, (exception.AuthenticationError,
                             exception.AuthorizationError))
            or getattr(exc, "status", 0) in (401, 403)
            or any(word in (detail or "").lower() for word in AUTH_WORDS))
    # Instagram answers logged-out visitors with "not found".
    if platform == "instagram" and isinstance(exc, exception.NotFoundError):
        auth = True
        detail = (f"{detail}. Instagram reports profiles as missing to "
                  "logged-out visitors, so check the username only if you "
                  "are logged in")

    if isinstance(exc, ValueError) and not platform:
        return str(exc)
    if "password required" in (detail or "").lower():
        scan.needs_password = True
        return ("Wrong password. Check it and try again." if scan.password
                else "This folder is password-protected. Enter its password "
                     "below.")
    if isinstance(exc, exception.NotFoundError) or \
            getattr(exc, "status", 0) == 404:
        return "Not found: it may have been deleted, or the link is wrong."
    if not auth and exc is not None:
        return detail

    login = settings.status(platform) \
        if platform in settings.PLATFORMS else None
    lead = (f"{name} requires a login for this." if auth else
            "No media found. The account may be private, or this platform "
            "may require a login.")
    relogin = ("Sign in again in your browser, then click Read from browser "
               "under Accounts.")
    if login and login.get("expired"):
        hint = f"Your {name} login has expired. {relogin}"
    elif login and login.get("source") and (auth or login.get("rejected")):
        hint = (f"{name} rejected your saved login, so the session is "
                "probably no longer valid (logged out, password changed, or "
                f"revoked by the platform). {relogin}")
    elif login and login.get("source"):
        hint = (f"You're logged in to {name}. If posts should be visible, "
                f"the session may have ended. {relogin}")
    elif platform in settings.PLATFORMS:
        hint = f"Log in to {name} under Accounts."
    else:
        hint = "This platform has no login option in Accounts yet."
    if platform in settings.PLATFORMS:
        hint += (" For private accounts, the logged-in account must already "
                 "be an approved follower.")
    return f"{lead} {hint}" + (f" (Details: {detail})" if detail else "")


# --------------------------------------------------------------------------
# Profiles by user name

# platform -> (posts listing, profile picture, profile page)
PROFILE_PAGES = {
    "tiktok": ("https://www.tiktok.com/@{}", None,
               "https://www.tiktok.com/@{}"),
    "twitter": ("https://x.com/{}/media", "https://x.com/{}/photo",
                "https://x.com/{}"),
    "instagram": ("https://www.instagram.com/{}/posts/",
                  "https://www.instagram.com/{}/avatar/",
                  "https://www.instagram.com/{}/"),
    "imgur": ("https://imgur.com/user/{}", None, "https://imgur.com/user/{}"),
}
# Link forms that list a whole profile, so they get the profile header too.
PROFILE_SUBCATEGORIES = {
    "twitter": {"user", "media", "timeline", "tweets"},
    "instagram": {"user", "posts"},
    "imgur": {"user"},
}
LINK = re.compile(r"^(?:https?://|www\.|[\w-]+(?:\.[\w-]+)+/)", re.I)


PLATFORM_NAMES = {"tiktok": "TikTok", "twitter": "X", "instagram": "Instagram",
                  "imgur": "Imgur"}
# Parts of an Instagram profile that can be listed by user name.
INSTAGRAM_SECTIONS = {
    "posts": "https://www.instagram.com/{}/posts/",
    "reels": "https://www.instagram.com/{}/reels/",
    "highlights": "https://www.instagram.com/{}/highlights/",
    "stories": "https://www.instagram.com/stories/{}/",
    "tagged": "https://www.instagram.com/{}/tagged/",
}


def resolve_input(text, platform, section=None):
    """(url, platform, username) for a pasted link or a user name."""
    text = text.strip()
    if LINK.match(text):
        url = text if "://" in text else "https://" + text
        if platform in PLATFORM_NAMES:
            ex = extractor.find(url)
            if ex is None:
                raise ValueError(
                    f"This isn't a {PLATFORM_NAMES[platform]} link gallery-dl "
                    "recognizes. Check the link, or switch the dropdown to "
                    "Link.")
            if ex.category != platform:
                found = PLATFORM_NAMES.get(ex.category, ex.category)
                raise ValueError(
                    f"This link is from {found}, but "
                    f"{PLATFORM_NAMES[platform]} is selected. Switch the "
                    f"dropdown to {found if found != ex.category else 'Link'}.")
        return url, None, None
    if platform not in PROFILE_PAGES:
        raise ValueError("Choose a platform to look up a username, or paste "
                         "a full link.")
    name = text.lstrip("@").strip().strip("/")
    if not re.fullmatch(r"[\w.\-]{1,100}", name):
        raise ValueError(f"\"{text}\" doesn't look like a username.")
    listing = PROFILE_PAGES[platform][0]
    if platform == "instagram":
        listing = INSTAGRAM_SECTIONS.get(section, listing)
    return listing.format(name), platform, name


def _profile_link(ex):
    subcategories = PROFILE_SUBCATEGORIES.get(ex.category, ())
    groups = getattr(ex, "groups", ()) or ()
    return ex.subcategory in subcategories and groups and \
        isinstance(groups[0], str) and re.fullmatch(r"[\w.\-]+", groups[0])


def scan_profile(scan):
    name = scan.username
    listing, avatar, page = PROFILE_PAGES[scan.platform]
    scan.profile = {"user": name, "name": "", "url": page.format(name),
                    "expected": 0, "missing": 0}
    if avatar:
        scan.message = "Fetching profile…"
        try:
            _scan_avatar(scan, avatar.format(name))
        except Exception as exc:
            # The posts still matter; a login problem shows up there too.
            log.warning("%s: no profile picture (%s)", name, exc)
            scan.last_error = None
    scan.message = "Listing posts…"
    # The scan URL may be a section other than the default listing
    # (e.g. Instagram highlights).
    scan_generic(scan, extractor.find(scan.url), owner=name)


def _scan_avatar(scan, url):
    ex = extractor.find(url)
    for msg in ex:
        if msg[0] != Message.Url:
            continue
        kw = msg[2]
        owner = Post(id="avatar", type="avatar", platform=scan.platform,
                     user=scan.username, session=ex.session)
        scan.profile["name"] = _display_name(kw)
        scan.set_avatar(owner, Media(
            key="avatar", kind="avatar",
            urls=[msg[1], *(kw.get("_fallback") or ())], thumb=msg[1],
            ext=str(kw.get("extension") or "jpg"), session=ex.session))
        return


def _display_name(kw):
    for source in (kw, *(kw.get(k) for k in ("user", "author", "owner"))):
        if not isinstance(source, dict):
            continue
        for key in ("full_name", "displayName", "nick", "display_name"):
            if isinstance(source.get(key), str) and source[key].strip():
                return source[key].strip()
    return ""


# --------------------------------------------------------------------------
# TikTok

def scan_tiktok_profile(scan, username):
    profile_url = f"https://www.tiktok.com/@{username}"
    # gallery-dl caches profile pages for the whole process; drop them so a
    # scan after adding or removing cookies sees the profile as that login.
    TiktokExtractor.rehydration_data_cache.clear()
    ex = _tiktok_posts_extractor(username)

    scan.message = "Fetching profile…"
    info = ex._extract_rehydration_data_user(profile_url, ("userInfo",))
    user = info.get("user") or {}
    stats = info.get("stats") or {}
    name = user.get("uniqueId") or username
    expected = _int(stats.get("videoCount"))
    scan.profile = {
        "user": name,
        "name": user.get("nickname") or "",
        "url": profile_url,
        "expected": expected,
        "missing": 0,
    }

    avatar_url = (user.get("avatarLarger") or user.get("avatarMedium")
                  or user.get("avatarThumb"))
    if avatar_url:
        owner = Post(id="avatar", type="avatar", platform="tiktok", user=name)
        scan.set_avatar(owner, Media(
            key="avatar", kind="avatar", urls=[avatar_url],
            thumb=user.get("avatarMedium") or avatar_url, ext="jpg",
            session=ex.session))

    for attempt in range(1, MAX_PROFILE_ATTEMPTS + 1):
        if scan.cancelled:
            return
        if attempt > 1:
            scan.message = (f"{len(scan.posts)} of {expected} posts. "
                            f"Retrying for the rest ({attempt}/"
                            f"{MAX_PROFILE_ATTEMPTS})…")
            ex = _tiktok_posts_extractor(username)
        found = ex.posts() or {}
        added = 0
        for item in found.values():
            if item and scan.add_post(tiktok_post(item, ex.session)):
                added += 1
        if expected and len(scan.posts) >= expected:
            break
        if attempt > 1 and not added:
            break

    missing = max(expected - len(scan.posts), 0)
    scan.profile["missing"] = missing
    if missing:
        scan.message = (f"Found {len(scan.posts)} of {expected} posts. The "
                        "profile count also includes posts hidden from you "
                        "(private, friends-only or under review), and "
                        "TikTok sometimes cuts the list short: scan again "
                        "to retry.")


def _tiktok_posts_extractor(username):
    ex = extractor.find(f"https://www.tiktok.com/@{username}/posts")
    ex.initialize()
    return ex


def tiktok_post(item, session):
    """Build a Post from a TikTok item struct (list API or post page)."""
    pid = str(item["id"])
    author = item.get("author")
    user = author.get("uniqueId", "") if isinstance(author, dict) else \
        str(item.get("user") or author or "")
    is_photo = "imagePost" in item
    post = Post(
        id=pid,
        type="image" if is_photo else "video",
        platform="tiktok",
        user=user,
        timestamp=_int(item.get("createTime")),
        desc=item.get("desc") or "",
        url=f"https://www.tiktok.com/@{user}/"
            f"{'photo' if is_photo else 'video'}/{pid}",
        session=session,
    )

    if is_photo:
        image_post = item["imagePost"] or {}
        for num, img in enumerate(image_post.get("images") or (), 1):
            urls = (img.get("imageURL") or {}).get("urlList") or []
            if urls:
                post.media.append(Media(
                    key=f"{pid}-i{num}", kind="image", urls=urls,
                    thumb=urls[0], num=num, ext="jpg", session=session,
                    width=_int(img.get("imageWidth")),
                    height=_int(img.get("imageHeight"))))
        cover = ((image_post.get("cover") or {}).get("imageURL") or {}) \
            .get("urlList") or []
        post.thumb = cover[0] if cover else None
    else:
        video = item.get("video") or {}
        post.duration = _int(video.get("duration"))
        post.thumb = video.get("cover") or video.get("originCover") or None
        # The largest bitrate variant is the one that gets downloaded.
        best = max(video.get("bitrateInfo") or (), default=None,
                   key=lambda b: _int(b["PlayAddr"].get("Width")) *
                   _int(b["PlayAddr"].get("Height")))
        play = best["PlayAddr"] if best else {}
        # Video links from the list API are refused (403) until the post
        # page itself has been loaded, so they're resolved at download time.
        post.media.append(Media(
            key=f"{pid}-v", kind="video", urls=[], ext="mp4",
            width=_int(play.get("Width") or video.get("width")),
            height=_int(play.get("Height") or video.get("height")),
            size=_int(play.get("DataSize") or video.get("size")) or None,
            resolve=partial(resolve_tiktok_video, post.url)))

    music = item.get("music") or {}
    if music.get("playUrl"):
        post.media.append(Media(
            key=f"{pid}-a", kind="audio", urls=[music["playUrl"]],
            ext="mp3", session=session))
    return post


def resolve_tiktok_video(post_url):
    ex = extractor.find(post_url.replace("/photo/", "/video/", 1))
    for msg in ex:
        if msg[0] == Message.Url and msg[2].get("type") == "video":
            return [msg[1], *(msg[2].get("_fallback") or ())], ex.session
    raise RuntimeError("No video found on the post page")


# --------------------------------------------------------------------------
# Everything else

def scan_generic(scan, ex, depth=0, owner="", parent=None):
    """owner: user name known from a parent listing (e.g. an Imgur profile)."""
    current = None
    tiktok = ex.category == "tiktok"

    for msg in ex:
        if scan.cancelled:
            return
        kind = msg[0]

        if kind == Message.Directory:
            kw = msg[-1]
            if tiktok and "createTime" in kw:
                current = tiktok_post(kw, ex.session)
                current.media = [m for m in current.media if m.kind != "video"]
            else:
                current = _generic_post(scan, ex, kw, owner)
                if ex.category == "gofile":
                    _place_folder(scan, current, kw, parent)
            if not scan.add_post(current):
                current = scan.posts[current.id]

        elif kind == Message.Url:
            url, kw = msg[1], msg[2]
            if current is None:
                current = _generic_post(scan, ex, kw, owner)
                if not scan.add_post(current):
                    current = scan.posts[current.id]
            if tiktok and current.platform == "tiktok" and \
                    current.type in ("video", "image"):
                # Photos and music were already taken from the post data;
                # only the video link (valid for this session) is new here.
                if kw.get("type") == "video":
                    scan.add_media(current, Media(
                        key=f"{current.id}-v", kind="video",
                        urls=[url, *(kw.get("_fallback") or ())], ext="mp4",
                        width=_int(kw.get("width")),
                        height=_int(kw.get("height")), session=ex.session,
                        resolve=partial(resolve_tiktok_video, current.url)))
                continue
            if kw.get("type") == "preview":
                # X sends a video's poster image right after the video.
                video = next((m for m in reversed(current.media)
                              if m.kind == "video" and not m.thumb), None)
                if video:
                    scan.set_thumb(video, url)
                continue
            media = _generic_media(current, url, kw, ex)
            if media:
                scan.add_media(current, media)
                if current.type == "other" and media.kind in KINDS:
                    current.type = media.kind
                scan.message = f"{len(scan.media)} files found…"

        elif kind == Message.Queue and \
                depth < (20 if ex.category == "gofile" else 2):
            url, kw = msg[1], msg[2] if len(msg) > 2 else {}
            cls = kw.get("_extractor") if isinstance(kw, dict) else None
            child = cls.from_url(url) if cls else extractor.find(url)
            if child is None:
                continue
            try:
                scan_generic(scan, child, depth + 1,
                             _user_name(kw) or owner,
                             current if ex.category == "gofile" else None)
            except Exception as exc:
                # One failing section (e.g. a profile's highlights) shouldn't
                # throw away the posts already found in the others.
                if scan.posts:
                    log.warning("%s: %s", url, exc)
                    if ex.category == "gofile":
                        scan.locked_folders.append(
                            (str(kw.get("name") or url), str(exc)))
                else:
                    raise


def _place_folder(scan, post, kw, parent):
    """Remember where a Gofile folder sits, so the app can show (and
    download) the same tree."""
    name = str(kw.get("name") or kw.get("code") or post.id)
    taken = {p.name.lower() for p in scan.posts.values()
             if p.parent == (parent and parent.id)}
    unique, n = name, 2
    while unique.lower() in taken:
        unique, n = f"{name} ({n})", n + 1
    post.name = post.desc = unique
    post.parent = parent.id if parent else None
    # A shared account root is literally called "root", and a link to a
    # single file has no folder: neither is worth a folder on disk.
    own = (unique,) if kw.get("type") == "folder" and \
        not (parent is None and name.lower() == "root") else ()
    post.path = (parent.path if parent else ()) + own


def _generic_post(scan, ex, kw, owner=""):
    # Albums (Imgur and others) repeat the album info with every image, so
    # group by the album rather than by each image's own id.
    album = next((kw[key] for key in ("album", "gallery", "post")
                  if isinstance(kw.get(key), dict) and kw[key].get("id")), {})
    pid = str(album["id"]) if album else None
    for key in ("post_id", "tweet_id", "status_id", "gallery_id",
                "album_id", "id", "hash"):
        if pid is None and kw.get(key) not in (None, ""):
            pid = str(kw[key])
    if pid is None:
        pid = f"{ex.category}{len(scan.posts) + 1}"
    pid = re.sub(r"[^\w.-]", "_", pid)[:80]

    date = kw.get("date")
    timestamp = 0
    if isinstance(date, datetime):
        if date.tzinfo is None:
            date = date.replace(tzinfo=timezone.utc)
        timestamp = int(date.timestamp())

    desc = ""
    for source in (album, kw):
        for key in ("highlight_title", "album_name", "desc", "text",
                    "content", "caption", "description", "title"):
            if not desc and isinstance(source.get(key), str) and \
                    source[key].strip():
                desc = source[key]

    user = _user_name(kw) or _user_name(album) or owner
    post_url = kw.get("post_url") or kw.get("page_url") or \
        (album.get("url") if isinstance(album.get("url"), str) else "")
    return Post(
        id=pid, type="other", platform=ex.category, user=user,
        timestamp=timestamp, desc=desc,
        url=post_url if isinstance(post_url, str) else "",
        session=ex.session)


def _generic_media(post, url, kw, ex):
    if url.startswith("text:"):
        return None
    ext = str(kw.get("extension") or "").lower()
    if url.startswith("ytdl:"):
        kind = "video"
    elif kw.get("type") in KINDS:
        kind = kw["type"]
    elif ext in IMAGE_EXT:
        kind = "image"
    elif ext in VIDEO_EXT:
        kind = "video"
    elif ext in AUDIO_EXT:
        kind = "audio"
    else:
        kind = "other"
    # Counted here rather than taken from gallery-dl, whose numbering also
    # includes skipped items such as X video previews.
    num = sum(m.kind != "audio" for m in post.media) + 1
    thumb = url if kind in ("image", "avatar") else None
    # A site's own small preview beats loading the full file as one
    # (Instagram's still for a video; Bunkr and Gofile thumbnails).
    for key in ("display_url", "thumbnail"):
        if kind in ("video", "image") and isinstance(kw.get(key), str) \
                and kw[key].startswith("http"):
            thumb = kw[key]
            break
    # Files uploaded with a name of their own (Bunkr, Imgur titles).
    title = kw.get("name") if isinstance(kw.get("name"), str) else ""
    title = title.strip() or None
    if title and ext and title.lower().endswith("." + ext):
        title = title[:-len(ext) - 1]         # Gofile names keep the extension
    filename = None
    if ex.category == "gofile" and isinstance(kw.get("name"), str):
        filename = safe_name(kw["name"])
        taken = {m.filename.lower() for m in post.media if m.filename}
        n = 2
        while filename.lower() in taken:
            filename, n = numbered_name(safe_name(kw["name"]), n), n + 1
    if not post.timestamp and isinstance(kw.get("date"), datetime):
        date = kw["date"]
        post.timestamp = int((date if date.tzinfo else
                              date.replace(tzinfo=timezone.utc)).timestamp())
    return Media(
        key=f"{post.id}-m{len(post.media) + 1}", kind=kind,
        urls=[url, *(kw.get("_fallback") or ())],
        thumb=thumb,
        num=num, width=_int(kw.get("width")), height=_int(kw.get("height")),
        # Only trusted where gallery-dl reports a byte count.
        size=_int(kw.get("size")) or None
        if ex.category in ("imgur", "bunkr", "gofile") else None,
        headers=kw.get("_http_headers") or None,
        title=title,
        filename=filename,
        validate=kw.get("_http_validate")
        if callable(kw.get("_http_validate")) else None,
        manifest={"type": kw["_ytdl_manifest"],
                  "data": kw.get("_ytdl_manifest_data"),
                  "headers": kw.get("_ytdl_manifest_headers")}
        if url.startswith("ytdl:") and kw.get("_ytdl_manifest") else None,
        ext=ext, session=ex.session)


def _user_name(kw):
    for key in ("user", "username", "author", "uploader", "owner", "artist",
                "creator", "account", "account_url"):
        value = kw.get(key)
        if isinstance(value, str) and value:
            return value
        if isinstance(value, dict):
            for sub in ("username", "uniqueId", "handle", "screen_name",
                        "name", "nick"):
                if isinstance(value.get(sub), str) and value[sub]:
                    return value[sub]
    return ""


def _int(value):
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


# --------------------------------------------------------------------------
# Progress messages from gallery-dl's own logging

class _ProgressHandler(logging.Handler):
    PAGE = re.compile(r"item_list page \d+ \((\d+) items\)")

    def emit(self, record):
        scan = getattr(_current, "scan", None)
        if scan is None or record.name.startswith("app"):
            return
        text = record.getMessage()
        if record.levelno >= logging.ERROR:
            scan.last_error = text
        match = self.PAGE.search(text)
        if match:
            scan.message = f"Listing posts… {match.group(1)} found"


def configure():
    # Ask X for video posters; scan_generic turns them into thumbnails.
    gdl_config.set(("extractor", "twitter"), "previews", True)


def install_log_handler():
    # gallery-dl's extractors call log.traceback(), which normally comes from
    # the LoggerAdapter its own download jobs wrap them in.
    if not hasattr(logging.Logger, "traceback"):
        logging.Logger.traceback = \
            lambda self, exc: self.debug("", exc_info=exc)
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(_ProgressHandler())
