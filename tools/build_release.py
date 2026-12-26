"""Build what a release ships: the app folder, the portable zip, the installer.

    python -m pip install -r requirements.txt pyinstaller ziglang
    python tools/build_plugins.py
    python tools/build_release.py

The installer also needs Inno Setup 6 (https://jrsoftware.org/isinfo.php);
without it only the zip is made. Everything lands in dist/:

    NBA Playgrounds Mod Manager/      the app: one .exe, README, licence, app/
    NBA-Playgrounds-Mod-Manager-v1.2.3-portable.zip
    NBA-Playgrounds-Mod-Manager-v1.2.3-setup.exe

It is a folder and not one file: one-file builds unpack to a temporary folder
on every start and trip antivirus far more often.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from nbapg import APP_NAME, __version__  # noqa: E402
from ui.theme import ball_image  # noqa: E402

BUILD, DIST = ROOT / "build", ROOT / "dist"
FOLDER = DIST / APP_NAME
STEM = f"NBA-Playgrounds-Mod-Manager-v{__version__}"
INSIDE = "app"                  # everything but the .exe goes in this folder

VERSION_INFO = """VSVersionInfo(
  ffi=FixedFileInfo(filevers={four}, prodvers={four}, mask=0x3f, flags=0x0, OS=0x40004,
                    fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[StringFileInfo([StringTable('040904B0', [
          StringStruct('FileDescription', '{name}'), StringStruct('FileVersion', '{version}'),
          StringStruct('ProductName', '{name}'), StringStruct('ProductVersion', '{version}'),
          StringStruct('OriginalFilename', '{name}.exe')])]),
        VarFileInfo([VarStruct('Translation', [1033, 1200])])])
"""


def find_inno() -> Path | None:
    for base in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        root = Path(os.environ.get(base, ""))
        for exe in (root / "Inno Setup 6/ISCC.exe", root / "Programs/Inno Setup 6/ISCC.exe"):
            if exe.is_file():
                return exe
    return None


def main() -> int:
    plugins = ROOT / "plugins" / "build"
    if not (plugins / "XAPOFX1_5.dll").is_file():
        print("Build the plugins first: python tools/build_plugins.py")
        return 2
    BUILD.mkdir(exist_ok=True)
    icon, info = BUILD / "app.ico", BUILD / "version.txt"
    ball_image(256).save(icon, sizes=[(n, n) for n in (16, 24, 32, 48, 64, 128, 256)])
    four = tuple([*map(int, __version__.split(".")), 0, 0, 0][:4])
    info.write_text(VERSION_INFO.format(name=APP_NAME, version=__version__, four=four),
                    encoding="utf-8")
    subprocess.run([
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onedir", "--windowed",
        "--name", APP_NAME, "--contents-directory", INSIDE,
        "--icon", str(icon), "--version-file", str(info),
        "--add-data", f"{plugins}{os.pathsep}plugins",
        "--add-data", f"{ROOT / 'assets' / 'fonts'}{os.pathsep}assets/fonts",
        "--distpath", str(DIST), "--workpath", str(BUILD), "--specpath", str(BUILD),
        str(ROOT / "app.py")], check=True, cwd=ROOT)
    shutil.copyfile(ROOT / "packaging" / "README.txt", FOLDER / "README.txt")
    shutil.copyfile(ROOT / "LICENSE", FOLDER / "LICENSE.txt")
    top = sorted(p.name for p in FOLDER.iterdir())
    if top != sorted([f"{APP_NAME}.exe", "README.txt", "LICENSE.txt", INSIDE]):
        print(f"Loose files in the app folder: {top}")
        return 1
    made = shutil.make_archive(str(DIST / f"{STEM}-portable"), "zip", DIST, APP_NAME)
    print(f"made {made}")
    inno = find_inno()
    if inno is None:
        print("Inno Setup 6 was not found: no installer made")
        return 1 if os.environ.get("CI") else 0
    subprocess.run([str(inno), "/Qp", f"/DVersion={__version__}", f"/DSource={FOLDER}",
                    f"/DOut={DIST}", f"/DIcon={icon}",
                    str(ROOT / "packaging" / "installer.iss")], check=True)
    print(f"made {DIST / (STEM + '-setup.exe')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
