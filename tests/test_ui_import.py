"""The import tabs of both games, driven through their own handlers in the real window.

Reads both installed games' paks; what it writes is all in a temporary folder.
Set IMPORT_SHOTS to a folder to keep pictures of the pages.

    python tests/test_ui_import.py
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
from pathlib import Path
from tkinter import messagebox

_TMP = Path(tempfile.mkdtemp(prefix="nbapg_ui_import_"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nbapg import gamepath, modmanager, pg2, pg2manager  # noqa: E402

ROOT1, ROOT2 = gamepath.resolve_game_root(), pg2.resolve_pg2_root()
os.environ["LOCALAPPDATA"] = str(_TMP / "local")

import app as app_module  # noqa: E402

SHOTS = os.environ.get("IMPORT_SHOTS")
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
        end = time.time() + 180
        while not flag and time.time() < end:
            h.update()
            time.sleep(0.005)
        h.update()


def go(h, notebook, name: str) -> None:
    notebook.select(next(t for t in notebook.tabs() if notebook.tab(t, "text").strip() == name))
    h.update()
    settle(h)


def shot(h, name: str) -> None:
    if SHOTS:
        from PIL import ImageGrab
        h.lift()
        h.attributes("-topmost", True)
        for _ in range(12):
            h.update()
            time.sleep(0.03)
        x, y = h.winfo_rootx(), h.winfo_rooty()
        ImageGrab.grab((x, y, x + h.winfo_width(), y + h.winfo_height()),
                       all_screens=True).save(Path(SHOTS) / f"{name}.png")


def key(picker, text: str) -> str:
    return next(k for k, label in picker.rows if label.lower().startswith(text.lower()))


def players_page(h, tab, wear: str, over: str, add: str, looks, count) -> None:
    page = tab.players
    check("the other game's players are listed", len(page.source.rows) > 300,
          len(page.source.rows))
    page.source.pick(key(page.source, wear))
    settle(h)
    check("a picture is drawn", bool(page.view.cget("image")), page.view.cget("text"))
    page.mode.set("replace")
    page.show_mode()
    page.target.pick(key(page.target, over))
    shot(h, f"players_{tab.side.here[:7]}_{len(tab.pages)}")
    page.bring()
    settle(h, 5)
    check("their look is replaced", len(looks()) == 1, list(looks()))
    check("the page says so", "Now wears" in page.worn.cget("text"), page.worn.cget("text"))
    before = count()
    page.mode.set("new")
    page.source.pick(key(page.source, add))
    page.bring()
    settle(h, 5)
    check("a new player is added in their look", count() == before + 1 and len(looks()) == 2)
    page.mode.set("replace")
    page.target.pick(key(page.target, over))
    page.take_off()
    settle(h, 5)
    check("the first gets their own look back", len(looks()) == 1)


def moves_page(h, tab, who: str) -> None:
    go(h, tab.book, "Moves")
    page, m = tab.moves, tab.side.manager
    settle(h)
    fresh = len(page.tree.get_children())
    page.fresh.set(False)
    page.fill()
    check("moves are listed, and the new ones can be told apart",
          0 < fresh < len(page.tree.get_children()), (fresh, len(page.tree.get_children())))
    dunk = next(i for i, x in enumerate(page.moves) if x.kind == "Dunk" and x.players)
    page.tree.selection_set(str(dunk))
    h.update()
    settle(h)
    check("the move is played", page._film is not None and page.canvas.find_all())
    page.players.pick(key(page.players, who))
    shot(h, f"moves_{tab.side.here[:7]}_{len(tab.pages)}")
    page.bring()
    settle(h, 5)
    shoot = next(i for i, x in enumerate(page.moves) if x.kind == "Shoot")
    page.tree.selection_set(str(shoot))
    h.update()
    settle(h)
    page.mode.set("all")
    page.show_mode()
    page.instead.pick(page.instead.rows[0][0])
    page.bring()
    settle(h, 5)
    rows = m.imported_moves()
    check("one move for a player, one for everyone",
          [("players" in r, "replaces" in r) for r in rows] == [(True, False), (False, True)],
          [r["id"] for r in rows])
    check("both are listed", len(page.done.get_children()) == 2,
          [page.done.item(i, "values") for i in page.done.get_children()])
    page.done.selection_set(page.done.get_children()[0])
    page.remove()
    settle(h, 5)
    check("one is removed again", len(tab.side.manager.imported_moves()) == 1)


def main() -> int:
    if ROOT1 is None or ROOT2 is None:
        print("Both games are needed: skipped")
        return 0

    def say(kind, answer):
        def f(title="", message="", **_):
            SAID.append(f"{kind}: {message}")
            print("   ", kind, message[:300])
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
    real = pg2manager.PG2Manager
    pg2manager.PG2Manager = lambda root: real(root, _TMP / "store", _TMP / "pg2.pak",
                                              _TMP / "none.sav", _TMP / "Game.ini")
    gamepath.resolve_game_root = lambda *a: ROOT1
    pg2.resolve_pg2_root = lambda *a: ROOT2
    gamepath.game_running = pg2manager.game_running = lambda: False

    h = app_module.App()
    settle(h, 6)
    h.geometry("1280x800")
    m = h.manager
    check("opens", m is not None)

    print("PG2 to PG1: players")
    go(h, h.notebook, "Import from PG2")
    tab = h.import_tab
    players_page(h, tab, "Kevin Garnett", "LeBron James", "Michael Jordan", m.imported_looks,
                 m.added_player_count)

    print("PG2 to PG1: clothes")
    go(h, tab.book, "Clothes")
    page = tab.clothes
    settle(h)
    check("the whole closet is listed", len(page.closet) == 496, len(page.closet))
    page.kind.set("Jacket")
    page.fill()
    jacket = page.items.rows[3][0]
    page.items.pick(jacket)
    page.kind.set("Trousers")
    page.fill()
    page.items.pick(jacket, next(k for k, label in page.items.rows if "Trousers" in label))
    page.player.pick(key(page.player, "Stephen Curry"))
    settle(h)
    check("the clothes are drawn on the player", bool(page.view.cget("image")),
          page.view.cget("text"))
    shot(h, "clothes")
    page.put_on()
    settle(h, 5)
    check("the player wears them", any("Jacket" in x["label"] and "Trousers" in x["label"]
                                       for x in m.imported_looks().values()))
    new = m.added_assets()[0]
    page.items.pick(jacket)
    page.player.pick(new)
    settle(h)
    check("an imported player can be dressed too", bool(page.view.cget("image")),
          page.view.cget("text"))
    page.put_on()
    settle(h, 5)
    label = m.imported_looks()[new]["label"]
    check("and keeps their PG2 body", label.startswith("PG2") and "+" in label, label)

    print("PG2 to PG1: moves")
    moves_page(h, tab, "LeBron James")
    h.undo()
    settle(h, 8)
    check("Undo brings the removed move back", len(h.manager.imported_moves()) == 2,
          len(h.manager.imported_moves()))
    result = h.manager.commit() if hasattr(h.manager, "commit") else h.manager.save()
    check("it saves", (_TMP / "pg1.pak").is_file() and h.manager.verify_mod_pak()[0], result)

    print("PG1 to PG2")
    h.game.set("pg2")
    h._switch_game()
    settle(h, 6)
    v = h.pg2_view
    go(h, v.notebook, "Import from PG1")
    two, tab = v.manager, v.imports
    players_page(h, tab, "Shaquille", "LeBron James", "Allen Iverson", lambda: two.looks,
                 lambda: len(two.roster.added))
    moves_page(h, tab, "LeBron James")
    two.commit()
    check("it saves", (_TMP / "pg2.pak").is_file() and not two.pending)

    errors = [s for s in SAID if s.startswith("showerror")]
    check("no errors on the way", not errors, len(errors))
    h.manager.close()
    two.close()
    h.destroy()
    print(f"\n{len(FAILURES)} failure(s): {FAILURES}" if FAILURES else "\nall passed")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    try:
        code = main()
    finally:
        shutil.rmtree(_TMP, ignore_errors=True)
    raise SystemExit(code)
