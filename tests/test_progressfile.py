"""Progress files: export on one PC, import on a new one, for both games.

Each "PC" is a temporary folder; the real saves are only read, and the paks
written are test ones.

    python tests/test_progressfile.py
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

_REAL = Path(os.environ.get("LOCALAPPDATA", ""))
_TMP = Path(tempfile.mkdtemp(prefix="nbapg_progress_"))
os.environ["LOCALAPPDATA"] = str(_TMP / "old")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PIL import Image  # noqa: E402

from nbapg import (gamepath, modmanager, pg2, pg2manager, pg2save, progressfile,  # noqa: E402
                   savegame)
from pg2_save_copy import copy_save  # noqa: E402

TEST_PAK = "NBAPlaygrounds-WindowsNoEditor_ZZZProgressTest_P.pak"
FAILURES: list[str] = []


def check(name: str, ok, detail="") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{f' - {detail}' if detail != '' else ''}")
    if not ok:
        FAILURES.append(name)


def refused(name: str, call, *errors) -> None:
    try:
        call()
    except errors as exc:
        check(name, True, str(exc)[:90])
    else:
        check(name, False, "was accepted")


def rewrite(source: Path, target: Path, change) -> Path:
    """A copy of a progress file with `change(entries)` applied."""
    with zipfile.ZipFile(source) as z:
        entries = {n: z.read(n) for n in z.namelist()}
    change(entries)
    with zipfile.ZipFile(target, "w") as z:
        for name, data in entries.items():
            z.writestr(name, data)
    return target


def bad_files(good: Path) -> None:
    print("files that are not right")
    error = progressfile.ProgressError
    junk = _TMP / "junk.pgsave"
    junk.write_bytes(b"not a zip")
    refused("something else", lambda: progressfile.read(junk), error)
    refused("a changed save", lambda: progressfile.read(rewrite(
        good, junk, lambda e: e.update(save=e["save"][:-1] + b"\x07"))), error)
    refused("a missing part", lambda: progressfile.read(rewrite(
        good, junk, lambda e: e.pop("save"))), error)

    def escape(e):
        m = json.loads(e["manifest.json"])
        m["files"]["store/../../x"] = m["files"]["save"]
        e["store/../../x"], e["manifest.json"] = e["save"], json.dumps(m).encode()
    refused("a path outside the store", lambda: progressfile.read(rewrite(good, junk, escape)),
            error)

    def newer(e):
        e["manifest.json"] = e["manifest.json"].replace(b'"version": 1', b'"version": 99')
    refused("a newer version", lambda: progressfile.read(rewrite(good, junk, newer)), error)
    cut = _TMP / "cut.pgsave"
    cut.write_bytes(good.read_bytes()[:-400])
    refused("a file cut short", lambda: progressfile.read(cut), error)


def test_pg1(root) -> None:
    print("PG1")
    real = _REAL / savegame.SAVE_DIR / savegame.SAVE_NAME
    gamepath.game_running = lambda: False
    pak = None

    def pc(name: str):
        os.environ["LOCALAPPDATA"] = str(_TMP / name)
        return modmanager.ModManager(root, pak_name=TEST_PAK, staging=True)

    live = _TMP / "old" / savegame.SAVE_DIR / savegame.SAVE_NAME
    live.parent.mkdir(parents=True)
    shutil.copy2(real, live)
    mm = pc("old")
    # Players the user added himself are not in this empty store: give their
    # entries in the copy a shipped player's ID.
    known, data = {p.uid for p in mm.players()}, live.read_bytes()
    for c in savegame.SaveFile(data).characters:
        if c.character_id not in known:
            data = data.replace(c.character_id.encode() + b"\0", b"C059\0")
    live.write_bytes(data)
    try:
        pak = mm.mod_pak_path
        texture = next(t.asset for t in mm.textures() if t.name == "Basketball_Ball_02_D")
        png = _TMP / "ball.png"
        Image.new("RGBA", (64, 64), (20, 200, 30, 255)).save(png)
        mm.import_image(texture, png)
        mm.apply_rules({"FarPointValue": "4"})
        donor = next(p for p in mm.players() if p.name.startswith("Aaron")).asset
        uid = mm.add_player(donor, "Test", "Player").added["uid"]
        mm.save_game().unlock_character(uid, "Test Player")
        mm.write_save_game()
        out = _TMP / "pg1.pgsave"
        refused("not with unsaved changes", lambda: mm.export_progress(out),
                modmanager.ModManagerError)
        mm.commit()
        kept = live.read_bytes()
        pack = mm.export_progress(out)
        check("export holds the save as it is", pack.save == kept, pack.summary)
        check("and not where this PC keeps things",
              all(b"nbapg_progress_" not in d for k, d in pack.files.items()
                  if k.endswith(".json")))
        mm.close()
        pak.unlink()

        mm = pc("new")
        check("a new PC has nothing", not mm.has_save_game() and not mm.mod_count)
        read = progressfile.read(out)
        refused("progress alone is refused when the save needs an added player",
                lambda: mm.import_progress(read, with_mods=False), modmanager.ModManagerError)
        check("and nothing was written", not mm.has_save_game())
        mm.import_progress(read)
        mm.close()
        mm = pc("new")
        there = _TMP / "new" / savegame.SAVE_DIR / savegame.SAVE_NAME
        check("the save is there, byte for byte", there.read_bytes() == kept)
        check("with the added player", [p.uid for p in mm.added_players()] == [uid])
        check("the texture and the rules", texture in mm.modded_assets()
              and mm.user_rules() == {"FarPointValue": "4"})
        source = mm._mods[texture].source_image
        check("the texture's own picture is found here",
              str(_TMP / "new") in source and Path(source).is_file())
        check("the pak is built and nothing waits", mm.verify_mod_pak()[0] and not mm.unsaved)

        save = mm.save_game()
        save.set_all_experience(0)
        mm.write_save_game()
        mm.commit()
        mm.import_progress(read, with_mods=False)
        check("progress alone goes back over a newer save", there.read_bytes() == kept)
        check("which is kept as a backup", mm.save_game_backups())
        bad_files(out)
        if pg2.resolve_pg2_root():
            refused("the other game's file", lambda: progressfile.expect(read, progressfile.PG2),
                    progressfile.ProgressError)
    finally:
        mm.close()
        if pak:
            pak.unlink(missing_ok=True)


def test_pg2(root) -> None:
    print("PG2")
    pg2manager.game_running = lambda: False

    def pc(name: str):
        base = _TMP / name
        base.mkdir(exist_ok=True)
        return pg2manager.PG2Manager(root, base / "store", base / "mod.pak",
                                     base / "saves" / "save.sav", base / "Game.ini")

    a = pc("a")
    a.save_path().parent.mkdir()
    copy_save(_REAL / pg2save.SAVE_DIR / pg2save.SAVE_NAME, a.save_path(), keep=40)
    donor = next(p for p in a.roster.players() if p.asset.endswith("_LeBron_James"))
    asset = a.roster.add_player(donor.asset, "Test", "Player")
    asset = getattr(asset, "asset", asset)
    a.roster_changed("Add")
    a.set_values("rules", {"MapMatchTimeSetting[1].TimeValue": "60"})
    out = _TMP / "pg2.pgsave"
    refused("not with unsaved changes", lambda: a.export_progress(out), pg2manager.PG2ManagerError)
    a.commit()
    uid = next(p.uid for p in a.roster.players() if p.asset == asset)
    save = pg2save.load(a.save_path())
    save.unlock([(uid, "Test Player", "CoreGame")])
    save.write(a.save_path(), _TMP / "x")
    kept = a.save_path().read_bytes()
    pack = a.export_progress(out)
    check("export holds the save as it is", pack.save == kept, pack.summary)

    b = pc("b")
    read = progressfile.read(out)
    refused("progress alone is refused when the save needs an added player",
            lambda: b.import_progress(read, with_mods=False), pg2manager.PG2ManagerError)
    build, b.build = b.build, lambda: 1 / 0
    refused("a failure on the way", lambda: b.import_progress(read), ZeroDivisionError)
    b.build = build
    check("leaves nothing behind", not b.save_path().exists() and not b.counts()
          and not (b.data / "added_players.json").exists())
    b.import_progress(read)
    check("the save is there, byte for byte", b.save_path().read_bytes() == kept)
    check("with the mods", b.counts() == a.counts() and b.pak_path.is_file()
          and not b.pending, b.counts())
    b.remove_added(asset)
    b.commit()
    check("the new PC knows the player is an added one",
          not pg2save.load(b.save_path()).names_player(uid))
    older = b.save_path().read_bytes()
    refused("progress alone still needs him", lambda: b.import_progress(read, with_mods=False),
            pg2manager.PG2ManagerError)
    b.import_progress(read)
    check("a second import brings him back", b.save_path().read_bytes() == kept)
    check("the save it replaced is kept", any(
        p.read_bytes() == older for p in (b.data / "save_backups").glob("*.sav")))
    b.set_values("rules", {"MapMatchTimeSetting[1].TimeValue": "90"})
    b.commit()
    b.import_progress(read, with_mods=False)
    check("progress alone leaves the mods", b.save_path().read_bytes() == kept
          and b.values["rules"] == {"MapMatchTimeSetting[1].TimeValue": "90"})
    a.close()
    b.close()


def main() -> int:
    pg1, two = gamepath.resolve_game_root(), pg2.resolve_pg2_root()
    if pg1 and (_REAL / savegame.SAVE_DIR / savegame.SAVE_NAME).is_file():
        test_pg1(pg1)
    if two and (_REAL / pg2save.SAVE_DIR / pg2save.SAVE_NAME).is_file():
        test_pg2(two)
    print(f"\n{'FAILED: ' + ', '.join(FAILURES) if FAILURES else 'All checks passed.'}")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    try:
        code = main()
    finally:
        shutil.rmtree(_TMP, ignore_errors=True)
    raise SystemExit(code)
