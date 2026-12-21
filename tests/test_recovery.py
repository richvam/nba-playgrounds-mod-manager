"""Mod state survives restarts, bad state files and a deleted override pak.

The failure this guards against is the nastiest kind: mods silently stop
applying, which from the player's side looks exactly like the game ignoring
them - the roster "resets to defaults" for no visible reason.

This suite runs against its own private mod store (LOCALAPPDATA is redirected
to a temp folder before anything is imported), so it can never disturb a real
install's mods. Run:

    python tests/test_recovery.py
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile

_STORE = tempfile.mkdtemp(prefix="nbapg_recovery_store_")
os.environ["LOCALAPPDATA"] = _STORE          # must happen before nbapg is imported

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nbapg import audio, gamepath, modmanager, roster, upak

FAILURES: list[str] = []

# The mod store is redirected above, but the override pak lives in the game
# folder. Writing under a test-only name means a real install's own pak is
# never touched, even when this suite tears its own down.
TEST_PAK = "NBAPlaygrounds-WindowsNoEditor_ZZZSelfTest_P.pak"


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' - ' + detail) if detail else ''}")
    if not ok:
        FAILURES.append(name)


def _real_pak_state(root) -> tuple:
    """Existence and size of the app's normal override pak, to prove it is untouched."""
    path = gamepath.mod_pak_path(root)
    return (path.exists(), path.stat().st_size if path.exists() else 0)


def main() -> int:
    root = gamepath.resolve_game_root()
    if root is None:
        print("NBA Playgrounds not found; cannot run verification.")
        return 2
    real_pak_before = _real_pak_state(root)

    print(f"game root:  {root}")
    print(f"mod store:  {_STORE}  (private to this test)")

    tmp = tempfile.mkdtemp(prefix="nbapg_recovery_")
    mm = modmanager.ModManager(root, pak_name=TEST_PAK)
    if mm.mod_count:
        print("\nrefusing to run: the private store already has mods.")
        return 2

    try:
        player = next(p for p in mm.players() if p.file_name == "059_Aaron_Gordon")
        clip = next(s for s in mm.sounds() if s.name == "COMMENT_ACTION_00_00")
        other = next(s for s in mm.sounds() if s.name == "COMMENT_ACTION_01_00")

        print("\nsetting up a roster mod and an audio mod")
        mm.edit_player(player.asset, {"DNK": 10, "Weight": 250},
                       {"last_name": "Gordonius", "team": "BostonCeltics"}, label="G")
        wav = os.path.join(tmp, "repl.wav")
        mm.export_wav(other.asset, wav)
        mm.queue_audio(clip.asset, wav)
        mm.apply_audio_mods()
        check("two mods installed", mm.mod_count == 2, f"{mm.mod_count}")
        check("override pak written", mm.mod_pak_path.is_file())
        pak_size = mm.mod_pak_path.stat().st_size
        mm.close()

        print("\na normal restart keeps everything")
        mm = modmanager.ModManager(root, pak_name=TEST_PAK)
        check("mods still listed", mm.mod_count == 2, f"{mm.mod_count}")
        check("state read cleanly", mm.state_ok)
        check("nothing needed repairing", not mm.startup_notes,
              str(mm.startup_notes))
        check("roster edit intact",
              mm.player_fields(player.asset)["DNK"].value == 10
              and mm.player_identity(player.asset)["last_name"] == "Gordonius")

        print("\nthe pak is rebuilt if it goes missing")
        # Steam validation, antivirus or a manual delete can all remove it.
        mm.mod_pak_path.unlink()
        mm.close()
        mm = modmanager.ModManager(root, pak_name=TEST_PAK)
        check("pak restored on next launch", mm.mod_pak_path.is_file())
        check("it holds every mod again",
              mm.mod_pak_path.stat().st_size == pak_size,
              f"{mm.mod_pak_path.stat().st_size} vs {pak_size}")
        check("the user is told", any("Rebuilt" in n for n in mm.startup_notes),
              str(mm.startup_notes))
        combined = upak.PakArchive(mm.pak_paths + [str(mm.mod_pak_path)])
        check("the game sees the roster edit again",
              roster.parse_player(combined.read(player.asset),
                                  player.asset).get("Weight") == 250)
        combined.close()

        print("\nmods are recovered when the list is lost but the files are not")
        # This is what left the game loading originals: an empty list, built
        # files still on disk, and the pak deleted because nothing claimed it.
        (mm.data_dir / "mods" / "mods.json").write_text('{"mods": []}', encoding="utf-8")
        mm.mod_pak_path.unlink(missing_ok=True)
        mm.close()
        mm = modmanager.ModManager(root, pak_name=TEST_PAK)
        check("both mods adopted again", mm.mod_count == 2, f"{mm.mod_count}")
        check("recovery reported", len(mm.recovered) == 2, str(len(mm.recovered)))
        check("pak written again", mm.mod_pak_path.is_file())
        kinds = sorted(mm.mod_record(a).kind for a in mm.modded_assets())
        check("kinds identified from the files", kinds == ["audio", "roster"], str(kinds))
        check("roster changes worked out again",
              mm.mod_record(player.asset).edits.get("DNK") == 10
              and mm.mod_record(player.asset).identity.get("last_name") == "Gordonius",
              str(mm.mod_record(player.asset).edits))
        check("the roster edit reads back",
              mm.player_identity(player.asset)["team"] == "BostonCeltics")

        print("\na corrupt state file never destroys the pak")
        (mm.data_dir / "mods" / "mods.json").write_text("{ this is not json",
                                                        encoding="utf-8")
        mm.close()
        mm = modmanager.ModManager(root, pak_name=TEST_PAK)
        check("the failure is flagged", mm.state_was_broken, mm.state_error[:40])
        check("and explained to the user",
              any("could not be read" in n for n in mm.startup_notes),
              str(mm.startup_notes))
        check("a copy of the bad file is kept",
              (mm.data_dir / "mods" / "mods.broken.json").is_file())
        check("mods recovered from the files anyway", mm.mod_count == 2,
              f"{mm.mod_count}")
        check("pak still present", mm.mod_pak_path.is_file())

        print("\nunknown fields in the state file do not discard a mod")
        blob = json.loads((mm.data_dir / "mods" / "mods.json").read_text(encoding="utf-8"))
        for row in blob["mods"]:
            row["some_future_field"] = 123          # written by a newer version
            row.pop("identity", None)               # missing from an older one
        (mm.data_dir / "mods" / "mods.json").write_text(json.dumps(blob), encoding="utf-8")
        mm.close()
        mm = modmanager.ModManager(root, pak_name=TEST_PAK)
        check("both mods still load", mm.mod_count == 2, f"{mm.mod_count}")
        check("no recovery was needed", not mm.recovered, str(mm.recovered))

        print("\nan empty store still cleans up a leftover pak")
        mm.restore_all()
        check("restore removed everything", mm.mod_count == 0
              and not mm.mod_pak_path.exists())
        mm.mod_pak_path.write_bytes(b"leftover")
        mm.close()
        mm = modmanager.ModManager(root, pak_name=TEST_PAK)
        check("a pak with nothing behind it is removed",
              not mm.mod_pak_path.exists())
        check("and that is reported", any("Removed" in n for n in mm.startup_notes),
              str(mm.startup_notes))
        kept = list((mm.data_dir / "orphaned_paks").glob(f"*_{TEST_PAK}"))
        check("but its contents are kept, not deleted",
              len(kept) == 1 and kept[0].read_bytes() == b"leftover", str(kept))

    finally:
        try:
            mm.restore_all()
            mm.clear_audio_queue()
        except Exception as exc:
            print(f"  cleanup warning: {exc}")
        mm.close()
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    check("install left clean", mm.mod_count == 0 and not mm.mod_pak_path.exists())
    check("the real install's own override pak was never touched",
          _real_pak_state(root) == real_pak_before,
          f"{real_pak_before} -> {_real_pak_state(root)}")
    if FAILURES:
        print(f"\n{len(FAILURES)} check(s) failed:")
        for name in FAILURES:
            print(f"  - {name}")
        return 1
    print("\nall checks passed")
    return 0


if __name__ == "__main__":
    try:
        code = main()
    finally:
        shutil.rmtree(_STORE, ignore_errors=True)
    raise SystemExit(code)
