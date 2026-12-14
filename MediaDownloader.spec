# PyInstaller build for Media Downloader (one folder, no console window).
# Build with:  .venv\Scripts\python.exe build.py

from PyInstaller.utils.hooks import collect_submodules, copy_metadata

# gallery-dl and yt-dlp load their site modules by name at runtime, so the
# import scan can't find them on its own.
hidden = collect_submodules("gallery_dl") + collect_submodules("yt_dlp")
hidden += ["server", "scanner", "downloader", "settings", "updater", "paths",
           "version"]

a = Analysis(
    ["app/launcher.py"],
    pathex=["app"],
    # Package metadata tells the updater which versions are bundled.
    datas=[("app/static", "static"), *copy_metadata("gallery-dl"),
           *copy_metadata("yt-dlp")],
    hiddenimports=hidden,
    excludes=["PyInstaller"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="MediaDownloader",
    console=False,
    icon="assets/icon.ico",
    upx=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    name="MediaDownloader",
    upx=False,
)
