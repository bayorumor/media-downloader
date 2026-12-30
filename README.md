# Media Downloader

A local GUI on top of [gallery-dl](https://codeberg.org/mikf/gallery-dl) for **Windows** and **Android**: paste a profile or post link, pick what to keep, download it.

## Android

Download the newest `.apk` from the [Releases page](https://github.com/bayorumor/media-downloader/releases/latest), open it, and allow installing from your browser. Android 11 or newer, 64-bit ARM phones. Play Protect may warn about an unknown app: **More details → Install anyway**.

- Paste a link, or use **Share** in TikTok, X or your browser and choose Media Downloader.
- Tap selects, press and hold selects a range; in Gofile shares tap a folder to open it and its box to select it.
- Files go to `Download/MediaDownloader`, and downloads keep running in the background with a notification.
- **Accounts** is optional: it opens the platform's own login page inside the app and saves that login for downloads. Some sites refuse logins from inside an app (especially "Sign in with Google").
- **Updates** shows new app versions (from GitHub Releases) and updates gallery-dl and yt-dlp on their own. A banner appears when a new app version is out; download it and install over the old one. Your data stays.

## Running

**Packaged app:** run `MediaDownloader.exe` in the `MediaDownloader` folder. It opens in its own window (Microsoft Edge in app mode); closing the window stops the app. Keep the folder somewhere writable (not `Program Files`): logins, settings and updates are stored in its `data/` subfolder. Downloads go to `Downloads\Media Downloader` by default.

**From source:** double-click `run.bat` (first time: `python -m venv .venv` and `.venv/Scripts/python.exe -m pip install -r requirements.txt`).

### Building the app folder and installer

```bash
.venv/Scripts/python.exe -m pip install pyinstaller pillow
.venv/Scripts/python.exe build.py --installer
```

`--installer` needs Inno Setup 6 (`winget install JRSoftware.InnoSetup`) and produces `dist/MediaDownloader-Setup-<version>.exe`. The installer:

- installs per user to `%LOCALAPPDATA%\Programs\Media Downloader` (no admin rights; the folder must stay writable for `data/`),
- adds a Start menu shortcut (desktop shortcut optional),
- keeps `data/` (logins, settings, updates) when installing a newer version over an older one,
- asks on uninstall whether to delete `data/` too. Downloaded files are never touched.

The version comes from `app/version.py`; raise it before building a new installer. `assets/make_icon.py` redraws the icon.

The result is `dist/MediaDownloader/` (`MediaDownloader.exe`, `_internal/`, `ffmpeg/`). `build.py` copies `ffmpeg.exe` from a Chocolatey or WinGet install, or from `--ffmpeg PATH`; it's needed to merge the separate video and audio streams Instagram sends.

### Updates

The **Updates** button checks PyPI for new gallery-dl and yt-dlp versions (a dot appears when one is out). An update is downloaded into `data/packages/`, checked against what this app needs from it in a separate process, and only then used, after **Restart now**. **Revert** goes back to the version before. If an update stops loading, the app falls back to the bundled copy on its own.

## Using it

Pick a platform in the dropdown left of the input to look up a **username** (TikTok, X, Instagram, Imgur), or keep **Link** and paste any link gallery-dl supports. With a platform selected, links from another platform are refused, so a mismatch is caught before scanning.

For Instagram usernames a second dropdown picks the part of the profile: Posts, Reels, Highlights, Stories or Tagged. Highlights list each highlight as one card (double-click to see and pick its items); a highlight link (`instagram.com/stories/highlights/…`) opens that highlight directly. Instagram needs a login for all of these.

- **Profile**: all posts, newest first, with the profile picture and name.
  - Click = select one, Ctrl+click / checkbox = add or remove, Shift+click = range, Ctrl+A = all.
  - Posts with several items (TikTok photo posts, X and Instagram carousels) can be opened with a double-click to pick individual photos and videos.
  - Tick Videos / Photos / Music / Profile picture to choose file types.
  - Each card shows resolution and file size. Sizes load as cards scroll into view.
- **Single post**: every photo and video of the post is shown with its own checkbox.

Files are named `user_YYYYMMDD_id[_nn][_caption].ext` (UTC date). The caption part is optional (**Caption in file name**, first 60 characters, spaces turned into `_`). With **Subfolder per account** ticked they go to `<folder>/<platform>/<user>/`, otherwise straight into the folder. Existing files are skipped.

## Building the Android app

The APK is built by GitHub Actions (`.github/workflows/android.yml`) when a version tag is pushed: bump `APP_VERSION` in `app/version.py`, commit, then

```bash
git tag -a v1.2.0 -m "What's new"
git push origin main v1.2.0
```

It needs four repository secrets (Settings → Secrets and variables → Actions): `ANDROID_KEYSTORE_BASE64` (the release `.jks`, base64), `ANDROID_KEYSTORE_PASSWORD`, `ANDROID_KEY_ALIAS`, `ANDROID_KEY_PASSWORD`. Keep the keystore and its password backed up: without them, new versions can't be installed over old ones.

To build locally (JDK 21, Android SDK, Python 3.14):

```bash
cd android
./gradlew assembleDebug -Pabis=arm64-v8a,x86_64   # x86_64 is for the emulator
```

The Python code in `app/` is shared with the desktop app (run by [Chaquopy](https://chaquo.com/chaquopy/)); `android/` holds the window, the login screen, the download service and the video/audio muxer.

## Many links at once

Paste (or share) several links in **Link** mode, for example a whole chat message or a list with one link per line. Every link in the text is found, repeats are dropped and other words are ignored. They are read into one list with everything already selected, so one **Download** gets them all. A link that can't be read (deleted, private, needs a login) is listed under the grid with the reason and doesn't stop the others. The limit is 300 links at a time; **Enter** scans, **Shift+Enter** adds a line.

## File shares (Gofile)

Paste a `gofile.io/d/…` link in **Link** mode. A locked share asks for its password (used for that scan only, never stored). No premium account is needed; the app uses a temporary guest account.

- Folders open like in a file explorer (**Open** or double-click, **Back** / Backspace to go up). Selecting a folder selects everything inside it, at any depth.
- Downloads recreate the folder tree and keep the original file names (a second `a.mp4` in one folder becomes `a (2).mp4`).
- A subfolder that can't be opened (e.g. its own password) is listed in the status line.

## Download progress

The panel shows overall size, speed and time left, plus one row per file being downloaded. A file with no data for 30 s is dropped and resumed from where it stopped; busy servers (503, 429, …) are retried with growing pauses.

## Accounts (login)

Click **Accounts**, then for each platform (TikTok, X, Instagram, Imgur):

1. Choose the browser you use (only installed ones are listed) and click **Open login page**. It opens in that browser; sign in there.
2. Click **Read from browser**. The app copies that browser's login cookies into `cookies/` and shows *Logged in as @name*.

Chrome-based browsers (Chrome, Edge, Brave, Vivaldi, Opera) lock their cookies while open, so close them completely before reading. Firefox can stay open. After reading, scans use the saved copy, so the browser can be open again.

The dialog shows when each login expires and warns a week ahead. If a platform ends the session early (logout, password change), the scan error and the dialog say the login was rejected: sign in again and read again.

Cookies give full access to the account. They're stored only in `cookies/` and `settings.json` here; keep those private. Mass downloading can get an account rate-limited, so a secondary account is safer. With a login, private accounts work only if that account can already see them (an approved follower).

## Known limits

- TikTok's post list is sometimes cut short. The app retries and merges, but the count can stay below the profile's number, which also includes posts hidden from you.
- TikTok videos are capped at what TikTok's website serves (usually 720p).
- Live photos are saved as still photos.
- The app uses gallery-dl internals, so the version is pinned in `requirements.txt`. Upgrade gallery-dl deliberately and retest when TikTok changes.
- Thumbnails are cached in `.cache/thumbs` only while the app runs; the cache is cleared every time the app starts or closes.

`gallery-dl.conf` still works for TikTok command-line downloads with similar naming. It isn't identical (the CLI keeps spaces in captions and saves music as `.mp3`, the app uses `_` and `.m4a`), so CLI files aren't skipped by the app.

## License

GPL-2.0, see [LICENSE](LICENSE), because the app is built on gallery-dl (GPL-2.0).
