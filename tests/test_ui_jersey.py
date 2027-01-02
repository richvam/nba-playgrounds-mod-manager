"""The Jersey creator tab of NBA Playgrounds, driven in the real window.

Reads the installed game only; what it writes is in a temp folder.

    python tests/test_ui_jersey.py [picture of the page]
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
from pathlib import Path
from tkinter import messagebox

_TMP = Path(tempfile.mkdtemp(prefix="nbapg_ui_jersey_"))
_CACHE = Path(os.environ.get("LOCALAPPDATA", "")) / "NBAPlaygroundsModManager/cache"
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nbapg import gamepath, modmanager, pg2  # noqa: E402

ROOT = gamepath.resolve_game_root()
os.environ["LOCALAPPDATA"] = str(_TMP / "local")

import app as app_module  # noqa: E402

FAILURES: list[str] = []
SAID: list[str] = []


def check(name: str, ok, detail="") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{f' - {detail}' if detail != '' else ''}")
    if not ok:
        FAILURES.append(name)


def settle(h, rounds: int = 3) -> None:
    for _ in range(rounds):
        flag = []
        h.worker.submit(lambda: 1, flag.append)
        end = time.time() + 240
        while not flag and time.time() < end:
            h.update()
            time.sleep(0.005)
        h.update()


def main() -> int:
    if ROOT is None:
        print("NBA Playgrounds is not installed: skipped")
        return 0

    def say(kind, answer):
        def f(title="", message="", **_):
            SAID.append(f"{kind}: {message}")
            print("   ", kind, message[:200])
            return answer
        return f
    for name in ("showinfo", "showwarning", "showerror"):
        setattr(messagebox, name, say(name, "ok"))
    messagebox.askyesno = say("askyesno", True)

    class Manager(modmanager.ModManager):
        @property
        def mod_pak_path(self) -> Path:          # never the game folder
            return _TMP / "pg1.pak"
    modmanager.ModManager = Manager
    gamepath.resolve_game_root = lambda *a: ROOT
    pg2.resolve_pg2_root = lambda *a: None
    gamepath.game_running = lambda: False

    h = app_module.App()
    settle(h, 6)
    h.geometry("1280x800")
    cache = h.manager.data_dir / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    for file in _CACHE.glob("*"):           # slow to make, the same every time
        if file.name in ("uniforms.json", "letters.npz"):
            shutil.copyfile(file, cache / file.name)

    book, j = h.notebook, h.jersey_tab
    book.select(next(t for t in book.tabs() if book.tab(t, "text").strip() == "Jersey creator"))
    h.update()
    settle(h)
    check("it lists the uniforms and the players", len(j.kits) > 110 and len(j.players) > 300,
          (len(j.kits), len(j.players)))
    check("nobody is not offered", all(k for k, _ in j.player.rows))
    j.add()
    check("a uniform is asked for", "uniform" in SAID[-1], SAID[-1])
    j.kit.pick(next(k for k, kit in j.kits.items()
                    if any("Joel_Embiid" in w.player for w in kit.worn)))
    j.name.set("James")
    j.number.set("23")
    j.add()
    check("and a player", "player" in SAID[-1] and not h.manager.jerseys(), SAID[-1])
    lebron = next(a for a in j.players if "104_LeBron" in a)
    j.player.pick(lebron)
    check("his name and number are filled in", (j.name.get(), j.number.get()) == ("James", "23"),
          (j.name.get(), j.number.get()))
    j.side.set("away")
    j.draw_soon()
    end = time.time() + 240
    while j.photo is None and time.time() < end:
        time.sleep(0.05)
        settle(h, 1)
    check("the jersey is drawn", j.photo is not None)
    if len(sys.argv) > 1:
        from PIL import ImageGrab
        h.lift()
        h.attributes("-topmost", True)
        for _ in range(12):
            h.update()
            time.sleep(0.03)
        x, y = h.winfo_rootx(), h.winfo_rooty()
        ImageGrab.grab((x, y, x + h.winfo_width(), y + h.winfo_height()),
                       all_screens=True).save(sys.argv[1])
    j.number.set("234")
    j.add()
    check("three digits are refused", "one or two digits" in SAID[-1], SAID[-1])
    j.number.set("23")
    j.add()
    settle(h, 6)
    check("he wears it", lebron in h.manager.jerseys() and "#23" in j.mine.get(0)
          and "LeBron James" in j.mine.get(0), j.mine.get(0))
    h.undo()
    settle(h, 8)
    check("Undo takes it back", not h.manager.jerseys() and not j.mine.size())
    h.redo()
    settle(h, 8)
    check("and Redo brings it back", lebron in h.manager.jerseys())
    h.manager.commit()
    check("it saves", (_TMP / "pg1.pak").is_file() and h.manager.verify_mod_pak()[0],
          h.manager.verify_mod_pak())
    h.jersey_tab.invalidate()
    h.jersey_tab.load()
    settle(h, 3)
    j.mine.selection_set(0)
    j.remove()
    settle(h, 6)
    check("Remove gives him his own back", not h.manager.jerseys() and not j.mine.size())
    check("no errors on the way", not [s for s in SAID if s.startswith("showerror")])
    h.manager.close()
    h.destroy()
    print(f"\n{len(FAILURES)} failure(s): {FAILURES}" if FAILURES else "\nall passed")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    try:
        code = main()
    finally:
        shutil.rmtree(_TMP, ignore_errors=True)
    raise SystemExit(code)
