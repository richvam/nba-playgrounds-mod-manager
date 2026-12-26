"""PG1's extra card packs: the file, the manager's switch and the tick box.

    python tests/test_unlockpacks.py
"""

from __future__ import annotations

import os
import sys
import tempfile
import tkinter as tk

_STORE = tempfile.mkdtemp(prefix="nbapg_unlock_store_")
os.environ["LOCALAPPDATA"] = _STORE          # must happen before nbapg is imported

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from ui import roster as ui_roster  # noqa: E402
from nbapg import campaign, gamepath, modmanager, realplayer, roster, sliders, unlockpacks, upackage, upak  # noqa: E402

TEST_PAK = "NBAPlaygrounds-WindowsNoEditor_ZZZUnlockTest_P.pak"
CONTENT = modmanager.DEFAULT_CONTENT_ASSET
FAILURES: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' - ' + detail) if detail else ''}")
    if not ok:
        FAILURES.append(name)


def read(data: bytes) -> tuple[list[dict], dict]:
    """(the level pack rows, XP per match) of an `NBDefaultContent`."""
    package = upackage.read_package(data)
    names = package.name_list()
    blob = package.export_blobs[sliders._export_index(package, "Default__NBDefaultContent_C")]
    props = {p.name: p for p in roster.walk_properties(blob, names, 0)}
    rows = [{p.name: roster.read_value(blob, p, names) for p in row}
            for row in campaign._elements(blob, names, props[unlockpacks.LEVEL_PACKS], "row")]
    return rows, {n: roster.read_value(blob, props[n], names) for n in unlockpacks.MATCHES}


def generous(data: bytes) -> bool:
    rows, xp = read(data)
    return (all(row[k] == v for row in rows for k, v in unlockpacks.PACK.items())
            and min(xp.values()) >= unlockpacks.MATCH_XP)


def tick_box(mm) -> None:
    print("\nthe tick box")

    class Now:
        def submit(self, work, done, failed=None):
            done(work())

    class App:
        manager, worker, said = mm, Now(), ""

        def set_status(self, text):
            self.said = text
        report_error = None

    root = tk.Tk()
    root.withdraw()
    tab = ui_roster.RosterTab(root, App())
    tab._set_roster_tools_enabled(True)
    check("it shows what is set", tab.unlock_var.get() is mm.unlock_packs is False)
    asked, answer = [], [False]
    ui_roster.messagebox.askokcancel = lambda *a, **k: asked.append(a) or answer[0]
    tab.btn_unlock.invoke()
    check("Cancel changes nothing", len(asked) == 1 and not tab.unlock_var.get()
          and not mm.unlock_packs)
    answer[0] = True
    tab.btn_unlock.invoke()
    check("OK turns it on", tab.unlock_var.get() and mm.unlock_packs, tab.app.said)
    tab.btn_unlock.invoke()
    check("unticking asks nothing", len(asked) == 2 and not mm.unlock_packs)
    root.destroy()


def main() -> int:
    root = gamepath.resolve_game_root()
    if root is None:
        print("game not found; skipped")
        return 0
    mm = modmanager.ModManager(root, pak_name=TEST_PAK, staging=True)
    test_pak = mm.mod_pak_path
    try:
        print("the file")
        shipped = mm.read_original(CONTENT)
        built = unlockpacks.build(shipped)
        check("the shipped packs are the usual ones", not generous(shipped))
        check("every level gives packs of new players", generous(built))
        check("nothing moves in the file", len(built) == len(shipped)
              and sum(a != b for a, b in zip(built, shipped)) < 60)
        check("packs hold five cards", sum(v for k, v in unlockpacks.PACK.items()
                                           if k != "NumPacksGiven") == 5)
        check("twice is the same as once", unlockpacks.build(built) == built)
        check("the paid roster unlock is left as it is",
              built.count(b"DLCUnlockRoster") == shipped.count(b"DLCUnlockRoster"))

        print("\nthe switch")
        check("off at first", not mm.unlock_packs and not mm.set_unlock_packs(False))
        check("on", mm.set_unlock_packs(True) and mm.unlock_packs
              and generous(mm.read_effective(CONTENT)) and "pak" in mm.pending)
        check("again is no change", not mm.set_unlock_packs(True))
        mm.checkpoint("unlock on")
        mm.set_loading_tips({0: "Dunk early."})
        mm.apply_sliders({"ExperienceWinOffline": 5000.0, "ExperienceLoseOffline": 10.0})
        xp = read(mm.read_effective(CONTENT))[1]
        check("tips and sliders share the file, and a higher XP slider wins",
              mm.loading_tips()[0] == "Dunk early." and generous(mm.read_effective(CONTENT))
              and xp["ExperienceWinOffline"] == 5000 and xp["ExperienceLoseOffline"] == 1000,
              str(xp))
        mm.set_unlock_packs(False)
        rows, xp = read(mm.read_effective(CONTENT))
        check("off gives the packs back and keeps the rest", rows == read(shipped)[0]
              and xp["ExperienceLoseOffline"] == 10 and mm.loading_tips()[0] == "Dunk early.")
        mm.set_loading_tips({})
        mm.restore_sliders()
        check("and then nothing is left", CONTENT not in mm.modded_assets())

        mm.set_unlock_packs(True)
        mm.checkpoint("on")
        mm.commit()
        mm.close()
        mm = modmanager.ModManager(root, pak_name=TEST_PAK, staging=True)
        check("it survives a restart", mm.unlock_packs and generous(mm.read_effective(CONTENT)))
        mm.set_unlock_packs(False)
        mm.checkpoint("off")
        mm.undo()
        mm.close()
        mm = modmanager.ModManager(root, pak_name=TEST_PAK, staging=True)
        check("undo brings it back", mm.unlock_packs)
        mm.restore_everything()
        check("Restore everything drops it", not mm.unlock_packs
              and CONTENT not in mm.modded_assets())

        print("\nReal Player %")
        check("off at first", not mm.real_player and not mm.set_real_player(False))
        mm.set_real_player(True)
        mm.checkpoint("rp on")
        mm.commit()
        entries = upak.read_index(str(mm.mod_pak_path))[1]
        check("alone it still makes a pak, which checks out",
              realplayer.PG1_SCREEN in entries and mm.verify_mod_pak()[0], mm.verify_mod_pak()[1])
        check("and leaves nothing in the mod list", not mm.modded_assets())
        mm.close()
        mm = modmanager.ModManager(root, pak_name=TEST_PAK, staging=True)
        check("it survives a restart", mm.real_player and mm.mod_pak_path.is_file()
              and mm.verify_mod_pak()[0], "; ".join(mm.startup_notes))
        mm.set_real_player(False)
        mm.commit()
        check("off removes it", not mm.mod_pak_path.is_file())
        tick_box(mm)
    finally:
        try:
            mm.staging = False
            mm.restore_all()
            mm.close()
        except Exception as exc:
            print("cleanup:", exc)
        test_pak.unlink(missing_ok=True)

    print()
    if FAILURES:
        print(f"{len(FAILURES)} FAILED: {', '.join(FAILURES)}")
        return 1
    print("all extra card pack checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
