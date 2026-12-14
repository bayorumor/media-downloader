"""Build dist/MediaDownloader/ (the app folder) and optionally its installer.

    .venv\\Scripts\\python.exe build.py [--ffmpeg PATH] [--installer]

Runs PyInstaller with MediaDownloader.spec, adds ffmpeg.exe (needed to merge
the separate video and audio streams some sites send), and with --installer
compiles installer.iss with Inno Setup into dist/MediaDownloader-Setup-*.exe.
"""

import argparse
import glob
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist" / "MediaDownloader"
ISCC = (
    Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 6"
    / "ISCC.exe",
    Path(os.environ.get("ProgramFiles(x86)", "")) / "Inno Setup 6" / "ISCC.exe",
    Path(os.environ.get("ProgramFiles", "")) / "Inno Setup 6" / "ISCC.exe",
)


def app_version():
    namespace = {}
    exec((ROOT / "app" / "version.py").read_text("utf-8"), namespace)
    return namespace["APP_VERSION"]


def find_ffmpeg():
    # Chocolatey's ffmpeg on PATH is a small shim that only works where
    # Chocolatey is installed; prefer the real binary behind it.
    patterns = [
        r"C:\ProgramData\chocolatey\lib\ffmpeg*\tools\**\bin\ffmpeg.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WinGet\Packages"
                           r"\*FFmpeg*\**\bin\ffmpeg.exe"),
    ]
    for pattern in patterns:
        found = glob.glob(pattern, recursive=True)
        if found:
            return Path(found[0])
    on_path = shutil.which("ffmpeg")
    if on_path and Path(on_path).stat().st_size > 10_000_000:
        return Path(on_path)
    return None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--ffmpeg", type=Path, help="path to ffmpeg.exe")
    parser.add_argument("--installer", action="store_true",
                        help="also build the Inno Setup installer")
    args = parser.parse_args()

    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm",
                    "--clean", str(ROOT / "MediaDownloader.spec")],
                   cwd=ROOT, check=True)

    ffmpeg = args.ffmpeg or find_ffmpeg()
    if ffmpeg and ffmpeg.is_file():
        target = DIST / "ffmpeg"
        target.mkdir(exist_ok=True)
        shutil.copy2(ffmpeg, target / "ffmpeg.exe")
        print(f"Added ffmpeg from {ffmpeg}")
    else:
        print("WARNING: ffmpeg.exe not found; pass --ffmpeg PATH. Without it "
              "Instagram videos can't be merged at the best quality.")

    print(f"\nApp folder: {DIST / 'MediaDownloader.exe'}")

    if args.installer:
        iscc = next((path for path in ISCC if path.is_file()), None)
        if iscc is None:
            sys.exit("Inno Setup 6 not found (winget install "
                     "JRSoftware.InnoSetup).")
        version = app_version()
        subprocess.run([str(iscc), f"/DAppVersion={version}",
                        str(ROOT / "installer.iss")], cwd=ROOT, check=True)
        print(f"Installer: {ROOT / 'dist' / f'MediaDownloader-Setup-{version}.exe'}")


if __name__ == "__main__":
    main()
