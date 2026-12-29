"""The Courts tab of both games, driven through its own handlers in the real window.

Reads both installed games' paks; what it writes is all in a temporary folder.
Set COURT_SHOTS to a folder to keep pictures of the tab.

    python tests/test_ui_courts.py [1|2]        one game only; both without a number
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
from pathlib import Path
from tkinter import colorchooser, filedialog, messagebox

_TMP = Path(tempfile.mkdtemp(prefix="nbapg_ui_courts_"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PIL import Image  # noqa: E402

from nbapg import courtlist, courtstore, gamepath, modmanager, pg2, pg2manager, upak  # noqa: E402

ROOT1, ROOT2 = gamepath.resolve_game_root(), pg2.resolve_pg2_root()
os.environ["LOCALAPPDATA"] = str(_TMP / "local")

import app as app_module  # noqa: E402
from ui import courtmaker  # noqa: E402

SHOTS = os.environ.get("COURT_SHOTS")
FAILURES: list[str] = []
SAID: list[str] = []
PICKS: list[list[str]] = []
OFFERED: list[list] = []


def check(name: str, ok, detail="") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{f' - {detail}' if detail != '' else ''}", flush=True)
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


class FakePick:
    """Stands in for the dialog that lists courts."""

    def __init__(self, parent, title, label, rows, many=False):
        OFFERED.append(rows)
        want = PICKS.pop(0)
        self.picked = [next(k for k, text in rows if text.startswith(w)) for w in want]


def drawn(tab) -> bool:
    return bool(tab.picture.cget("image"))


def usable(tab, choice: str) -> bool:
    return "disabled" not in tab.rows[choice][1].state()


def edit(h, tab, picture: Path) -> None:
    """Every kind of pick: a colour, a piece of PG2's and an own picture."""
    colorchooser.askcolor = lambda *a, **k: ((16, 32, 64), "#102040")
    filedialog.askopenfilename = lambda **k: str(picture)
    tab.colour("floor")
    tab.own("logo")
    dialogs = []
    real = courtmaker.PieceDialog
    courtmaker.PieceDialog = lambda *a: dialogs.append(real(*a))
    tab.choose("key")
    settle(h, 2)
    settle(h, 2)
    courtmaker.PieceDialog = real
    dialog = dialogs[0]
    check("PG2's pieces are shown as pictures", len(dialog.photos) > 5, len(dialog.photos))
    dialog.lift()
    dialog.attributes("-topmost", True)
    shot(dialog, f"pieces{tab.game}")
    dialog.take(tab.pieces["key"][3])
    settle(h)
    check("a new floor gets lines", "White" in tab.rows["lines"][0].cget("text"))
    check("the three picks are in the draft", set(tab.draft.edit) == {"floor", "logo", "key"},
          tab.draft.edit)
    check("and the picture is drawn", drawn(tab), tab.picture.cget("text"))


def first_game(h, picture: Path) -> None:
    print("NBA Playgrounds")
    go(h, h.notebook, "Courts")
    tab = h.courts_tab
    check("nothing is added yet", tab.list.size() == 0 and not usable(tab, "floor"))
    PICKS.append(["Paris"])
    tab.new()
    settle(h)
    check("every court of both games can be the start", len(OFFERED[-1]) == 37 + len(courtstore.MADE), len(OFFERED[-1]))
    check("Paris is drawn", drawn(tab), tab.picture.cget("text"))
    shot(h, "new1")
    tab.keep()
    settle(h, 5)
    check("it is listed and waits for Save", tab.list.size() == 1 and "pak" in h.manager.pending)
    PICKS.append(["San Francisco"])
    tab.bring()
    settle(h, 5)
    check("courts of PG2 come over", [c.name for c in h.manager.courts] ==
          ["Paris 2", "San Francisco"], [c.name for c in h.manager.courts])
    check("PG1 is offered only the courts it lacks", len(OFFERED[-1]) == 17, len(OFFERED[-1]))
    check("no hoop or crowd choice in PG1", not usable(tab, "hoop") and not usable(tab, "crowd"))
    edit(h, tab, picture)
    tab.name.set("My San Francisco")
    tab.keep()
    settle(h, 5)
    check("a changed court keeps its place", [c.name for c in h.manager.courts] ==
          ["Paris 2", "My San Francisco"])
    shot(h, "edited1")
    h.undo()
    settle(h, 8)
    check("Undo takes the change back", [c.name for c in h.manager.courts][1:] == ["San Francisco"])
    h.redo()
    settle(h, 8)
    check("Redo puts it there again, with its picture",
          [c.name for c in h.manager.courts][1:] == ["My San Francisco"]
          and all(h.manager.courts.picture(d) for c in h.manager.courts for d in c.pictures()))
    h.manager.commit()
    pak = upak.PakArchive([str(_TMP / "pg1.pak")])
    listed = courtlist.pg1_courts(pak.read(courtlist.PG1_LIST))
    pak.close()
    check("the pak lists 15 courts", len(listed) == 15, len(listed))
    ok, why = h.manager.verify_mod_pak()
    check("the pak passes its check", ok, why)
    go(h, h.notebook, "Courts")
    tab = h.courts_tab
    settle(h)
    tab.list.selection_set(1)
    tab.pick()
    settle(h)
    check("the list still opens after undo", drawn(tab) and tab.name.get() == "My San Francisco")
    shared = _TMP / "mine.pgcourt"
    filedialog.asksaveasfilename = lambda **k: str(shared)
    tab.share()
    settle(h)
    check("a court is shared as a file", shared.is_file() and shared.stat().st_size < 100_000)
    tab.remove()
    settle(h, 4)
    check("Remove takes it out", len(h.manager.courts) == 1 and tab.list.size() == 1)
    filedialog.askopenfilename = lambda **k: str(shared)
    tab.load_file()
    settle(h)
    check("the file opens again", drawn(tab) and set(tab.draft.edit) == {"floor", "logo", "key"})
    counts = h.manager.mods_by_kind()
    check("Home counts it", counts.get("court") == 1, counts)
    h.manager.restore_everything()
    check("Restore everything takes courts out too", len(h.manager.courts) == 0)


def second_game(h, picture: Path) -> None:
    print("NBA 2K Playgrounds 2")
    h.game.set("pg2")
    h._switch_game()
    settle(h, 6)
    v = h.pg2_view
    go(h, v.notebook, "Courts")
    tab = v.courts
    PICKS.append(["Las Vegas", "Tokyo"])
    tab.bring()
    settle(h, 6)
    check("PG2 is offered the seven it lacks", len(OFFERED[-1]) == 7, [r[1] for r in OFFERED[-1]])
    check("two come over in one go", [c.name for c in v.manager.courts] == ["Las Vegas", "Tokyo"])
    PICKS.append(["Court Editor street"])
    tab.new()
    settle(h)
    check("hoop and crowd are offered on the street", usable(tab, "hoop") and usable(tab, "crowd"))
    edit(h, tab, picture)
    tab.set("hoop", {"piece": "Baskets/005"})
    tab.name.set("Street party")
    tab.keep()
    settle(h, 5)
    shot(h, "edited2")
    v.manager.commit()
    check("it saves", (_TMP / "pg2.pak").is_file() and not v.manager.pending)
    check("Home counts them", v.manager.counts().get("court") == 3, v.manager.counts())
    h.undo()
    settle(h, 4)
    check("Undo after Save leaves the saved courts alone", len(v.manager.courts) == 3)


def main() -> int:
    if ROOT1 is None or ROOT2 is None:
        print("Both games are needed: skipped")
        return 0

    def say(kind, answer):
        def f(title="", message="", **_):
            SAID.append(f"{kind}: {message}")
            print("   ", kind, message[:600])
            return answer
        return f
    for name in ("showinfo", "showwarning", "showerror"):
        setattr(messagebox, name, say(name, "ok"))
    messagebox.askyesno = say("askyesno", True)
    courtmaker.BaseDialog = FakePick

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
    picture = _TMP / "logo.png"
    Image.new("RGB", (64, 64), (200, 30, 30)).save(picture)

    h = app_module.App()
    settle(h, 6)
    h.geometry("1280x900")

    games = sys.argv[1:] or ["1", "2"]
    if "1" in games:
        first_game(h, picture)
    if "2" in games:
        second_game(h, picture)

    errors = [s for s in SAID if s.startswith("showerror")]
    check("no errors on the way", not errors, len(errors))
    h.manager.close()
    if h.pg2_view is not None and h.pg2_view.manager is not None:
        h.pg2_view.manager.close()
    h.destroy()
    print(f"\n{len(FAILURES)} failure(s)" if FAILURES else "\nAll passed")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    try:
        code = main()
    finally:
        shutil.rmtree(_TMP, ignore_errors=True)
    sys.exit(code)
