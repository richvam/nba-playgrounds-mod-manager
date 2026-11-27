"""Build the game plugin loader and the bundled plugins.

    python -m pip install ziglang      # once: a self-contained C compiler
    python tools/build_plugins.py

Writes plugins/build/XAPOFX1_5.dll (the loader) and one DLL per folder under
plugins/examples/ and plugins/bundled/. The manager installs from that folder;
release builds run this script and ship the result.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLUGINS = ROOT / "plugins"
OUT = PLUGINS / "build"
TARGET = ["-target", "x86_64-windows-gnu"]
FLAGS = ["-O2", "-shared", "-Wall", "-Wno-unused-function", "-s"]


def cc(sources: list[Path], out: Path) -> None:
    cmd = [sys.executable, "-m", "ziglang", "cc", *TARGET, *FLAGS,
           *(str(s) for s in sources), "-o", str(out)]
    print(" ".join(cmd[3:]))
    subprocess.run(cmd, check=True, cwd=ROOT)
    for junk in list(out.parent.glob("*.lib")) + list(out.parent.glob("*.pdb")):
        junk.unlink()


def main() -> int:
    try:
        import ziglang  # noqa: F401
    except ImportError:
        print("Needs the C compiler: python -m pip install ziglang")
        return 2
    OUT.mkdir(parents=True, exist_ok=True)
    cc([PLUGINS / "loader" / "nbapg_loader.c"], OUT / "XAPOFX1_5.dll")
    for group in ("examples", "bundled"):
        for folder in sorted((PLUGINS / group).glob("*")):
            sources = sorted(folder.glob("*.c"))
            if sources:
                cc(sources, OUT / f"{folder.name}.dll")
                about = folder / "plugin.txt"
                if about.exists():
                    shutil.copyfile(about, OUT / f"{folder.name}.txt")
    print(f"built into {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
