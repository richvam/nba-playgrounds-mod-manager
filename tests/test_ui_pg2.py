"""Every PG2 tab, driven through its own handlers.

Reads the installed game's paks; what it writes is all in a temporary folder.

    python tests/test_ui_pg2.py
"""

from __future__ import annotations

import math
import os
import shutil
import struct
import sys
import tempfile
import time
import tkinter as tk
import wave
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

_REAL = Path(os.environ.get("LOCALAPPDATA", ""))
_REAL_SAVE = _REAL / "NBAPlaygrounds2/Saved/SaveGames/NBA2KPlaygrounds2.sav"
_CACHE = _REAL / "NBAPlaygroundsModManager/pg2/cache"
_TMP = Path(tempfile.mkdtemp(prefix="nbapg_ui_pg2_"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PIL import Image  # noqa: E402

from nbapg import pg2, pg2manager, pg2server  # noqa: E402
from pg2_save_copy import copy_save  # noqa: E402

ROOT = pg2.resolve_pg2_root()
os.environ["LOCALAPPDATA"] = str(_TMP / "local")

import app as app_module  # noqa: E402
from ui import pg2game as ui_pg2game  # noqa: E402
from ui import progress as ui_progress  # noqa: E402

FAILURES: list[str] = []
SAID: list[str] = []
FILES: list[str] = []


def check(name: str, ok, detail="") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{f' - {detail}' if detail != '' else ''}")
    if not ok:
        FAILURES.append(name)


def fake_dialogs() -> None:
    def say(kind, answer):
        def f(title="", message="", **_):
            SAID.append(f"{kind}: {message}")
            return answer
        return f
    for name in ("showinfo", "showwarning", "showerror"):
        setattr(messagebox, name, say(name, "ok"))
    messagebox.askyesno = say("askyesno", True)
    messagebox.askyesnocancel = say("askyesnocancel", True)
    for name in ("askopenfilename", "asksaveasfilename", "askdirectory"):
        setattr(filedialog, name, lambda **_: FILES.pop(0))


class Host(tk.Tk):
    def __init__(self):
        super().__init__()
        self.geometry("1180x740")
        self.worker = app_module.Worker(self)
        self.progress = ttk.Progressbar(self)
        self.status, self.errors = "", []
        self.copies = ui_progress.Copies(self)
        self.view = ui_pg2game.PG2View(self, self)
        self.view.pack(fill="both", expand=True)

    def set_status(self, text):
        self.status = text

    def report_error(self, exc, detail=""):
        self.errors.append(f"{exc}\n{detail}")
        print("   [error]", exc, detail[-900:])

    def pg2_opened(self):
        pass

    def settle(self, rounds: int = 3):
        for _ in range(rounds):
            flag = []
            self.worker.submit(lambda: 1, flag.append)
            end = time.time() + 120
            while not flag and time.time() < end:
                self.update()
                time.sleep(0.005)
            self.update()

    def go(self, name: str, page: str = ""):
        nb = self.view.notebook
        nb.select(next(t for t in nb.tabs() if nb.tab(t, "text").strip() == name))
        if page:
            g = self.view.gameplay
            g.select(next(t for t in g.tabs() if g.tab(t, "text").strip() == page))
        self.update()
        self.settle()


def tone(path: Path) -> Path:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(22050)
        w.writeframes(b"".join(struct.pack("<h", int(9000 * math.sin(i / 8)))
                               for i in range(11025)))
    return path


def main() -> int:
    if ROOT is None:
        print("PG2 is not installed: skipped")
        return 0
    fake_dialogs()
    pg2manager.game_running = lambda: False
    data = _TMP / "store"
    if _CACHE.is_dir():                       # the lists take a while to build
        shutil.copytree(_CACHE, data / "cache")
    save = _TMP / "save.sav"
    if _REAL_SAVE.is_file():
        copy_save(_REAL_SAVE, save, keep=40)
    real = pg2manager.PG2Manager
    pg2manager.PG2Manager = lambda root: real(root, data, _TMP / "mod.pak", save,
                                              _TMP / "Game.ini")
    pg2.remember_pg2_root = lambda root: None
    h = Host()
    v = h.view
    v.open(ROOT)
    h.settle()
    m = v.manager
    check("opens", m is not None and not h.errors)
    check("Home shows the state", "No PG2 edits" in v.home.sections["pak"].cget("text"))
    engine = m.ini_path.with_name("Engine.ini")
    check("short server wait starts off", not v.home.quick.get())
    v.home.quick.set(True)
    v.home.set_quick()
    check("ticking it writes Engine.ini at once, beside this manager's Game.ini",
          pg2server.is_quick(engine) and not m.pending)
    v.home.load()
    check("Home reads it back", v.home.quick.get())
    v.home.quick.set(False)
    v.home.set_quick()
    check("unticking takes it out", not pg2server.is_quick(engine))

    print("roster")
    h.go("Roster")
    r = v.roster
    check("players listed", len(r.shown) > 500, len(r.shown))
    lebron = next(p.asset for p, _ in r.players if p.file_name.endswith("_LeBron_James"))
    curry = next(p.asset for p, _ in r.players if p.file_name.endswith("_Stephen_Curry"))
    r.tree.selection_set(lebron)
    h.settle()
    panel = r.panel
    check("a player's values load", panel.value("last_name") == "James" and "DNK" in panel.items)

    def choose(panel, key, text):
        panel.search.set("")
        panel.tree.item("group:" + panel.items[key].group, open=True)
        panel.tree.selection_set(key)
        panel.update()
        panel.var.set(text)
        return panel.set_current()

    check("typing a rating", choose(panel, "DNK", "30") and panel.edits["DNK"] == 30)
    check("out of range is refused", not choose(panel, "DNK", "300") and panel.edits["DNK"] == 30)
    check("words are refused", not choose(panel, "DNK", "abc"))
    choose(panel, "last_name", "TEST")
    check("a team by its shown name", choose(panel, "team", "Chicago Bulls")
          and panel.edits["team"] == "ChicagoBulls", panel.edits)
    r.apply()
    h.settle()
    check("Apply stages the player", m.roster.identity(lebron)["last_name"] == "TEST"
          and m.roster.fields(lebron)["DNK"].value == 30 and m.pending == {"pak"})
    check("as one undo step", m.history.undo_label().startswith("Edit LeBron"))
    check("the list follows", r.tree.set(lebron, "team") == "Chicago Bulls"
          and r.tree.set(lebron, "mod") == ui_pg2game.CHECK)

    answers: list[dict] = []
    ui_pg2game.ask = lambda *a, **k: answers.pop(0)
    r.tree.selection_set(curry)
    h.settle()
    answers.append({"team": "Atlanta Hawks"})
    r.move()
    h.settle()
    check("Move to team", r.tree.set(curry, "team") == "Atlanta Hawks")
    label = next(k for k, a in r._labels().items() if a == lebron)
    answers.append({"who": label})
    r.copy()
    h.settle()
    check("Copy ratings", m.roster.fields(curry)["DNK"].value == 30)
    r.search.set("curry")
    n = len(r.shown)
    answers.append({"field": "Ratings: SPD  Speed", "value": "90"})
    r.apply_all()
    h.settle()
    check("Set one value for all listed", n and all(
        m.roster.fields(p.asset)["SPD"].value == 90 for p, _ in r.shown), n)
    answers.append({"spread": "5", "seed": "3"})
    r.randomize()
    h.settle()
    check("Randomize", "changed" in h.status and not h.errors, h.status)
    r.tree.selection_set(curry)
    r.restore()
    h.settle()
    check("Restore selected", curry not in m.roster.edits)
    r.search.set("")
    r.tree.selection_set(curry)
    h.settle()
    donor = next(k for k, a in r._labels().items() if a == curry)
    answers.append({"first": "Zed", "last": "Overnight", "donor": donor, "team": "Chicago Bulls"})
    r.add()
    h.settle()
    zed = next(iter(m.roster.added), None)
    check("Add player", zed is not None and r.tree.exists(zed) and r.tree.set(zed, "mod") == "+")
    r.tree.selection_set(zed)
    h.settle()
    r.remove()
    h.settle()
    check("Remove added player", not m.roster.added and not h.errors)
    FILES.append(str(_TMP / "players.json"))
    r.export_file()
    h.settle()
    m.roster.restore(lebron)
    m.roster_changed("x")
    FILES.append(str(_TMP / "players.json"))
    r.import_file()
    h.settle()
    check("Export then import", m.roster.identity(lebron)["last_name"] == "TEST", h.status)
    if save.is_file():
        locked = m.unlock_counts()["locked"]
        check("the unlock box says how many are locked", str(locked) in r.unlock_box["text"]
              or not locked, r.unlock_box["text"])
        for on in (True, False):
            if locked:
                r.unlock_box.invoke()
                h.settle()
                check(f"ticking it {'on' if on else 'off'}", m.unlock is on
                      and r.unlock.get() is on and ("save" in m.pending) is on, h.status)
        check("the clothing box counts them", " of " in r.clothes_box["text"],
              r.clothes_box["text"])
        for on in (True, False):
            r.clothes_box.invoke()
            h.settle()
            check(f"clothing {'on' if on else 'off'}", (m.clothes == "on") is on
                  and r.clothes.get() is on and ("save" in m.pending) is on, h.status)
        uid = next(iter(m.experience()))
        owned = next(p.asset for p, _ in r.players if p.uid == uid)
        r.tree.selection_set(owned)
        h.settle()
        choose(r.panel, ui_pg2game.XP_KEY, "777")
        r.apply()
        h.settle()
        check("XP is staged", m.xp == {uid: 777}, m.xp)
        r.max_out()
        h.settle()
        check("Max out every player", len(m.xp) > 1 and m.xp[uid] >= 900
              and "will be gold" in h.status, h.status)
        r.max_out()
        h.settle()
        check("a second press has nothing to do", "already gold" in h.status, h.status)

    if save.is_file():
        print("dress players")
        h.go("Dress players")
        d = v.dress
        uid = d.players_all[0][0]
        shirt, other = [i for i, g in d.closet.items() if g.item.kind == "Shirt"
                        and g.level == 1][:2]
        check("players and clothes are listed", len(d.players_all) > 20
              and len(d.items_all) > 400, h.status)
        d.players.pick(uid)
        h.settle()
        check("he is drawn in what he wears", d._photo is not None and "uniform" in d.now["text"])
        d.kind.set("Shirt")
        d.fill()
        check("the closet can be narrowed", len(d.items.shown) == 86, len(d.items.shown))
        d._photo = None
        d.items.pick(shirt)
        h.settle()
        check("and in what is picked", d._photo is not None and str(d.view["image"]))
        d.put_on()
        h.settle(6)
        check("Put on", m.outfits == {uid: [shirt]} and d.names[shirt] in d.now["text"], h.status)
        d.items.pick(shirt, other)
        h.settle()
        check("a clash is said, not drawn", "already is" in d.view["text"], d.view["text"])
        d.items.pick()
        d.take_off()
        h.settle(6)
        check("Back to the uniform", not m.outfits, h.status)

    print("clothes")
    h.go("Clothes")
    c = v.clothes
    logo = _TMP / "logo.png"
    Image.new("RGBA", (64, 32), (255, 255, 255, 255)).save(logo)
    end = time.time() + 30
    while not c.photos and time.time() < end:       # it is drawn a moment later
        time.sleep(0.05)
        h.settle(1)
    check("the Clothes tab lists what to start from", len(c.bases) > 20 and c.photos, h.status)
    FILES.append(str(logo))
    c.load_picture()
    FILES.append(str(logo))
    c.add_logo()
    c.kit.set("away")
    c.show_kit()
    c.where["x"].set(0.7)
    c.moved()
    check("the away kit is its own", c.kits["away"].logos[0]["x"] == 0.7
          and c.kits["home"].logos[0]["x"] == 0.5)
    FILES.append(str(_TMP))
    c.save_template()
    h.settle()
    check("the template is saved", list(_TMP.glob("*_Guide.png")), h.status)
    c.name.set("Test tee")
    c.add()
    h.settle()
    check("the piece is added", [r.name for r in m.made_clothes] == ["Test tee"]
          and "Test tee" in c.mine.get(0), h.status)
    c.mine.selection_set(0)
    c.remove()
    h.settle()
    check("and removed", not m.made_clothes and not c.mine.size(), h.status)

    print("jersey creator")
    v.wardrobe.select(v.jersey)
    h.update()
    h.settle()
    j = v.jersey
    check("it lists the uniforms and the players", len(j.kits) > 140 and len(j.players) > 500,
          h.status)
    j.kit.pick(next(k for k, kit in j.kits.items() if kit.label == "Philadelphia 76ers 2017-18"))
    j.player.pick("Characters/Blueprints/Parameters/104_LeBron_James")
    check("his name and number are filled in", (j.name.get(), j.number.get()) == ("TEST", "23"),     # renamed above
          (j.name.get(), j.number.get()))
    end = time.time() + 120
    while j.photo is None and time.time() < end:
        time.sleep(0.05)
        h.settle(1)
    check("and the jersey is drawn", j.photo is not None, h.status)
    if len(sys.argv) > 1:
        h.geometry("1280x800")
        h.update()
        h.lift()
        h.update()
        from PIL import ImageGrab
        x, y = h.winfo_rootx(), h.winfo_rooty()
        ImageGrab.grab((x, y, x + h.winfo_width(), y + h.winfo_height())).save(sys.argv[1])
    j.number.set("234")
    j.add()
    check("three digits are refused", "one or two digits" in SAID[-1] and not m.jerseys, SAID[-1])
    j.number.set("23")
    j.add()
    h.settle(6)
    check("the jersey is made", len(m.jerseys) == 1 and "LeBron TEST" in j.mine.get(0), h.status)
    j.mine.selection_set(0)
    j.remove()
    h.settle(6)
    check("and taken off again", not m.jerseys and not m.made_clothes and not j.mine.size(),
          h.status)
    v.wardrobe.select(v.clothes)

    print("teams")
    h.go("Teams")
    t = v.teams
    t.tree.selection_set("ChicagoBulls")
    h.settle()
    choose(t.panel, "name", "Chicago Tests")
    choose(t.panel, "power", "2")
    starter = next(k for k, s in t.starter_names.items() if "James (104)" in s
                   or k.endswith("_LeBron_James"))
    choose(t.panel, "starter0", t.starter_names[starter])
    t.apply()
    h.settle()
    season = m.values["season_teams"].get("ChicagoBulls", {})
    check("team name, strength and starter", t.tree.set("ChicagoBulls", "name") == "Chicago Tests"
          and season == {"power": 2, "starters": [starter, None]}, season)

    print("textures")
    h.go("Textures")
    x = v.textures
    check("textures listed", len(x.entries) > 1000, len(x.entries))
    logo = next(e for e in x.entries if e.category == "Team Logos")
    Image.new("RGBA", (32, 32), (0, 220, 0, 255)).save(_TMP / f"{logo.name}.png")
    x.tree.selection_set(logo.path)
    h.settle()
    check("a preview shows", x.image is not None and x.canvas.find_all())
    FILES.append(str(_TMP / f"{logo.name}.png"))
    x.replace()
    h.settle()
    check("Import image", logo.path in m.files
          and x.tree.set(logo.path, "mod") == ui_pg2game.CHECK)
    x.restore()
    h.settle()
    check("Restore original", logo.path not in m.files)
    twins = [e for e in x.entries if e.name == logo.name]
    out = _TMP / "out"
    out.mkdir()
    x.tree.selection_set([e.path for e in twins])
    FILES.append(str(out))
    x.export()
    h.settle()
    check("textures sharing a name export apart", len(list(out.iterdir())) == len(twins) > 1,
          len(twins))
    Image.new("RGB", (8, 8)).save(out / "no such texture.png")
    FILES.append(str(out))
    x.replace_folder()
    h.settle()
    check("Import folder finds them all", {e.path for e in twins} <= set(m.files)
          and "no such texture" in SAID[-1])

    print("audio")
    h.go("Audio")
    a = v.audio
    check("sounds listed", len(a.sounds) > 5000, len(a.sounds))
    a.search_var.set("menu")
    a.tree.selection_set("0")
    h.settle()
    clip = a.current.asset
    FILES.append(str(tone(_TMP / "tone.wav")))
    a._queue()
    h.settle()
    check("Replace with WAV", m.files.get(clip, {}).get("kind") == "audio"
          and a.tree.set("0", a.tree["columns"][0]) != "")
    FILES.append(str(_TMP / "clip.wav"))
    a._export()
    h.settle()
    check("Export WAV", (_TMP / "clip.wav").stat().st_size > 44)
    a._remove()
    h.settle()
    check("Restore sound", clip not in m.files)

    names = ui_pg2game._TabManager._names(["a/x", "b/X", "c/y"])
    check("bulk exports never share a file name",
          names == {"a/x": "a+x", "b/X": "b+X", "c/y": "y"}, names)

    print("models")
    h.go("Models")
    d = v.models
    check("models listed", len(d.entries) > 500, len(d.entries))
    d.search_var.set("ball")
    index = next(i for i, e in enumerate(d.view) if e.kind == "StaticMesh" and e.triangles > 100)
    d.tree.selection_set(str(index))
    h.settle(5)
    check("a model draws", d.parsed is not None and d.canvas.find_all())
    entry = d.current
    FILES.append(str(_TMP / "ball.obj"))
    d._export()
    h.settle()
    check("Export model", (_TMP / "ball.obj").is_file())
    FILES.append(str(_TMP / "ball.obj"))
    d._import()
    h.settle(6)
    check("Import model", m.files.get(entry.asset, {}).get("kind") == "mesh")
    check("and it shows the new one", d.parsed is not None)
    d._restore()
    h.settle(5)
    check("Restore model", entry.asset not in m.files)

    print("gameplay and season")
    for name, key, text, stored in (
            ("Rules", "MapMatchTimeSetting[1].TimeValue", "60",
             lambda: m.values["rules"].get("MapMatchTimeSetting[1].TimeValue") == "60"),
            ("Physics", "ReboundMinHeight", "123",
             lambda: m.values["physics"] == {"ReboundMinHeight": "123"}),
            ("Camera 1", "FieldOfView", "60",
             lambda: m.camera["original"] == {"FieldOfView": "60"}),
            ("Other settings", "IntroRoundSeconds", "7",
             lambda: m.values["ini"] == {"IntroRoundSeconds": "7"})):
        h.go("Gameplay", name)
        page = v.gameplay.nametowidget(v.gameplay.select())
        choose(page.panel, key, text)
        check(f"{name}: shows not applied", "not applied" in page.state.cget("text"))
        page.apply()
        h.settle()
        check(f"{name}: applies", stored() and "not applied" not in page.state.cget("text"))
    h.go("Season")
    lengths = [v.season.panel.text("TimeRegularMatch", f"MatchTime_{i}") for i in range(4)]
    check("Season shows match lengths in minutes",
          lengths == ["3 minutes", "1 minute", "8 minutes", "12 minutes"], lengths)
    h.go("Gameplay", "Camera 1")
    page = v.cameras[0]
    page.preset.set(list(page.presets)[1])
    page.use_preset()
    check("camera preset fills the page", len(page.panel.edits) > 3)
    h.go("Gameplay", "Loading tips")
    first = next(iter(v.tips.panel.items))
    choose(v.tips.panel, first, "Hello there")
    v.tips.apply()
    h.settle()
    check("tips", m.values["tips"] == {first: "Hello there"})
    h.go("Season")
    choose(v.season.panel, "MatchForWinPlayOff", "1")
    v.season.apply()
    h.settle()
    check("season", m.values["season"] == {"MatchForWinPlayOff": "1"})

    h.go("Gameplay", "Sliders")
    s = v.sliders
    s.preset.set("Superstar")
    s.use_preset()
    s.levels["Easy"].set(False)
    s._changed()
    s.apply()
    h.settle()
    count = len(m.values["sliders"])
    check("a preset is kept whole", count > 50 and m.slider_options
          == {"levels": ["Medium", "Hard", "NBA"]}, count)
    check("and the ticks survive a reload", not s.levels["Easy"].get()
          and s.levels["Hard"].get())
    FILES.append(str(_TMP / "set.json"))
    s.save_set()
    s.restore_all()
    h.settle()
    check("Restore all shipped values", not m.values["sliders"])
    FILES.append(str(_TMP / "set.json"))
    s.load_set()
    check("a slider set loads", len(s.panel.edits) == count)
    s.apply()
    h.settle()

    print("save, undo and Home")
    counts = m.counts()
    check("everything builds and saves", "mods" in m.commit() and not m.pending, counts)
    v.reload()
    h.go("Home")
    check("Home lists it", "OK" in v.home.sections["pak"].cget("text")
          and len(v.home.tree.get_children()) >= 1)
    FILES.append(str(_TMP / "all.pg2mod"))
    v.home.export_pack()
    h.settle()
    v.home.restore_everything()
    h.settle()
    check("Restore everything", not m.counts() and "pak" in m.pending)
    FILES.append(str(_TMP / "all.pg2mod"))
    v.home.install_pack()
    h.settle()
    after = m.counts()
    check("a pack brings it all back", after == {k: n for k, n in counts.items()
                                                 if k != "XP edit"}, after)
    m.undo()
    v.reload()
    h.settle()
    check("Undo takes the pack out", not m.counts())
    v.home.tree.selection_set(v.home.tree.get_children()[0])
    v.home.go_back()
    h.settle()
    check("Go back to a point", m.counts() == after and not m.pending)
    kept = m.save_path().read_bytes()
    FILES.append(str(_TMP / "mine.pgsave"))
    v.home.export_progress()
    h.settle()
    check("Export progress", (_TMP / "mine.pgsave").is_file(), h.status)
    m.save_path().write_bytes(b"lost")
    FILES.append(str(_TMP / "mine.pgsave"))
    v.home.import_progress()
    h.settle()
    check("Import progress", m.save_path().read_bytes() == kept and m.counts() == after)

    check("no errors on the way", not h.errors, len(h.errors))
    a.shutdown()
    m.close()
    h.destroy()
    print(f"\n{len(FAILURES)} failure(s): {FAILURES}" if FAILURES else "\nall passed")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    try:
        code = main()
    finally:
        shutil.rmtree(_TMP, ignore_errors=True)
    raise SystemExit(code)
