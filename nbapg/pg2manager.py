"""The NBA 2K Playgrounds 2 side of the mod manager: store, staging and Save.

Everything PG2 lives under `<app data>/pg2/`, apart from PG1's store:

    mods/state.json         every value edit (roster, sliders, rules, ...)
    mods/files.json, files/ replaced textures, sounds and models
    committed/              the store as it was at the last Save
    history/ restore_points/ profiles/ save_backups/ replaced_paks/ cache/

Edits only change the store. `commit()` builds the override pak from the
shipped files and the store, writes `Game.ini` and the save, and takes a
restore point. Since a build always starts from the shipped files, edits never
stack, and whatever the store says is what the game gets.

PG2's pak assets are also used by its online modes: mods are for offline play.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import time
import zipfile
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from . import (courtstore, crossmoves, gamepath, pg1look, pg2, pg2audio, pg2campaign, pg2closet,
               pg2clothes, pg2config, pg2dress, pg2jersey, pg2look, pg2mesh, pg2pkg, pg2roster, pg2save, pg2tex, pg2tips, progressfile,
               realplayer, roster, savegame)
from . import pg2gameplay as gp
from .restorepoints import SAVE, EditHistory, Profiles, RestorePoints

GAME_EXE = "NBAPlaygrounds2-Win64-Shipping.exe"
PACK_FORMAT = "nbapg2-pack"
PACK_SUFFIX = ".pg2mod"
KINDS = ("texture", "audio", "mesh")
EXTENSIONS = (".uasset", ".uexp", ".ubulk")
MOVE = "move"                       # files that belong to an imported move
CLOTHES = "clothes"                 # files that belong to an item the user made
LOOK = "look"                       # files that belong to a player's imported look
PG1_DEFAULT_DONOR = "Characters/Blueprints/Parameters/003_Anfernee_Hardaway"
DICT_SECTIONS = ("sliders", "rules", "physics", "season", "season_teams", "tips", "ini")


# Lists beside the store that say what in the save came from this app.
SAVE_NOTES = ("added_players.json", "removed_players.json", "made_clothes_given.json",
              "clothes_given.json")
LEVELS = {"Silver": 2, "Gold": 3}


@dataclass
class Garment:
    """A piece in the closet, and the game's own rules about who may wear it."""
    item: pg2look.Item
    name: str
    only: tuple[str, ...] = ()      # player uids, when it is made for one star
    level: int = 1                  # card rank needed: 1 bronze, 2 silver, 3 gold

    @property
    def takes(self) -> set[int]:
        return pg2closet.TAKES[self.item.kind]


class PG2ManagerError(RuntimeError):
    pass


def game_running() -> bool:
    if os.name != "nt":
        return False
    try:
        out = subprocess.run(
            ["tasklist", "/FI", f"IMAGENAME eq {GAME_EXE}", "/NH", "/FO", "CSV"],
            capture_output=True, text=True, timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    # tasklist cuts long names short in its table, not in CSV.
    return GAME_EXE.lower() in out.lower()


def launch_game() -> None:
    os.startfile(f"steam://rungameid/{pg2.PG2_STEAM_APP_ID}")  # type: ignore[attr-defined]


def _write_json(path: Path, blob) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(blob, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)


def _read_json(path: Path, default):
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise PG2ManagerError(f"{path} is damaged: {exc}") from exc


def _sha1(path: Path) -> str:
    digest = hashlib.sha1()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


class PG2Manager:
    staging = True

    def __init__(self, root, data_dir=None, pak_path=None, save_path=None, ini_path=None):
        """`data_dir` moves the store (tests). The pak, save and ini must then be
        given too, so a trial store can never write over the real game's files."""
        if data_dir is not None and None in (pak_path, save_path, ini_path):
            raise ValueError("a separate data_dir needs its own pak, save and ini paths")
        self.archive = pg2.PG2Archive(root)
        self.game_root = self.archive.root
        self.data = Path(data_dir) if data_dir else gamepath.app_data_dir() / "pg2"
        self.pak_path = Path(pak_path) if pak_path else (
            pg2.pg2_paks_dir(self.game_root) / pg2pkg.MOD_PAK_NAME)
        self._save_path = Path(save_path) if save_path else None
        self.ini_path = Path(ini_path) if ini_path else pg2config.user_config_path()
        self.store = self.data / "mods"
        self.store.mkdir(parents=True, exist_ok=True)
        self.reader = gp.archive_reader(self.archive)

        # Game.ini is rebuilt from the store, so snapshots leave it out.
        unused = self.data / "no-config"
        self.history = EditHistory(self.data / "history", self.store, unused, lambda: None)
        self.points = RestorePoints(self.data / "restore_points", self.store, unused,
                                    self.save_path)
        self.profiles = Profiles(self.data / "profiles", self.store, unused, self.save_path)
        self._committed = RestorePoints(self.data / "committed", self.store, unused,
                                        lambda: None)
        self._base: dict = _read_json(self.data / "committed" / "base.json", {})
        self._textures: list | None = None
        self._game_moves: crossmoves.Game | None = None
        self._merging = False
        self._clothes_index: dict[str, str] | None = None
        self._items: dict[str, Garment] | None = None
        self._letterer: pg2jersey.Letterer | None = None
        self.courts = courtstore.CourtStore(2, self.store / "courts", self.data / "court_builds")
        self._load()
        self.history.capture("Opened")

    def close(self) -> None:
        self.archive.close()

    def save_path(self) -> Path | None:
        return self._save_path or pg2save.find_save()

    # ------------------------------------------------------------- the store

    def _load(self) -> None:
        state = _read_json(self.store / "state.json", {})
        self.values: dict[str, dict] = {k: dict(state.get(k, {})) for k in DICT_SECTIONS}
        self.camera: dict[str, dict] = {c: dict(state.get("camera", {}).get(c, {}))
                                        for c in pg2config.CAMERAS}
        self.slider_options: dict = dict(state.get("slider_options", {}))
        self.xp: dict[str, int] = dict(state.get("xp", {}))
        self.real_player: bool = bool(state.get("real_player"))     # see `realplayer`
        self.unlock: bool = bool(state.get("unlock"))
        # What Save does with the clothes: "on" gives them all, "off" takes back
        # those given earlier, "" leaves them alone.
        self.clothes: str = str(state.get("clothes") or "")
        # {player uid: item ids he wears from the next Save on}
        self.outfits: dict[str, list[str]] = {u: list(v) for u, v in
                                              state.get("outfits", {}).items()}
        self.roster = pg2roster.PG2Roster(self.archive, state.get("roster"))
        self.files: dict[str, dict] = _read_json(self.store / "files.json", {})
        # {player: {"label", "slots" (blueprint property: asset), "paths", "recipe"}}
        self.looks: dict[str, dict] = {a: dict(r) for a, r in state.get("looks", {}).items()}
        self.moves = crossmoves.MoveSet(state.get("moves", ()))
        self.made_clothes = [pg2clothes.Record(**r) for r in state.get("made_clothes", ())]
        # Jerseys made from a team's uniform: {"shirt", "shorts" (item ids), "kit",
        # "name", "number", "player" (whose uniform it is, or ""), "slots"}
        self.jerseys: list[dict] = [dict(r) for r in state.get("jerseys", ())]
        self.courts.load()

    def _state(self) -> dict:
        """The value edits, empty sections left out: no edits is no file."""
        state = {k: v for k, v in self.values.items() if v}
        cameras = {c: v for c, v in self.camera.items() if v}
        roster = {k: v for k, v in self.roster.state().items() if v}
        for key, value in (("camera", cameras), ("roster", roster), ("xp", self.xp),
                           ("real_player", self.real_player),
                           ("unlock", self.unlock), ("clothes", self.clothes),
                           ("outfits", self.outfits),
                           ("looks", self.looks), ("moves", self.moves.rows),
                           ("made_clothes", [r.to_dict() for r in self.made_clothes]),
                           ("jerseys", self.jerseys),
                           ("slider_options", self.slider_options if self.values["sliders"]
                            else {})):
            if value:
                state[key] = value
        return state

    def _write_store(self) -> None:
        for name, blob in (("state.json", self._state()), ("files.json", self.files)):
            path = self.store / name
            if blob:
                if _read_json(path, None) != blob:
                    _write_json(path, blob)
            else:
                path.unlink(missing_ok=True)

    def _edited(self, label: str) -> bool:
        if self._merging:
            return False                # `grouped` records one step at the end
        self._write_store()
        return self.history.capture(label)

    @contextmanager
    def grouped(self, label: str):
        """Several edits as one undo step. If one fails, none of them is kept."""
        before = self.history.points.snapshot()
        self._merging = True
        try:
            yield
        except BaseException:
            self.history.points.put_back(before)
            self._load()
            raise
        finally:
            self._merging = False
        self._edited(label)

    def _current(self) -> dict:
        return self.history.entries[self.history.pos]["files"]

    @property
    def pending(self) -> set[str]:
        """What Save would write: "pak", and "save" when XP, unlocks or outfits wait."""
        out = {"pak"} if self._current() != self._base else set()
        return out | ({"save"} if self.xp or self.unlock or self.clothes or self.outfits
                      else set())

    # ------------------------------------------------------------- undo etc.

    def undo(self) -> str:
        label = self.history.undo()
        self._load()
        return label

    def redo(self) -> str:
        label = self.history.redo()
        self._load()
        return label

    def discard(self) -> None:
        self._committed.put_back(self._base)
        self._load()
        self.history.reset("Last save")

    def _restoring(self, change, label: str) -> None:
        """Run `change` (which rewrites the store, perhaps the save) and Save.
        If that fails, everything is put back as it was."""
        self._need_closed_game()
        before = self.points.snapshot()
        try:
            change()
            self._load()
            self.commit(label)
        except BaseException:
            self.points.put_back(before)
            self._load()
            self.history.capture("Put back")
            raise

    # ------------------------------------------------------------- building

    def build(self) -> dict[str, bytes]:
        """{content path with extension: bytes} for the override pak."""
        v = self.values

        def roster_step(_read):
            built = self.roster.build()
            return {f[:-len(".uasset")]: (built[f], built[f[:-len(".uasset")] + ".uexp"])
                    for f in built if f.endswith(".uasset")}

        steps = [roster_step]
        if self.made_clothes:
            steps.append(lambda r: pg2clothes.build(r, self.made_clothes))
        dressed = self._dressings()
        if dressed:
            steps += [lambda r: {a: pg2dress.wear(self.archive, r(a), slots)
                                 for a, slots in dressed.items()}, self._variants_step]
        if self.moves:
            steps.append(self._moves_step)
        if v["sliders"]:
            options = self.slider_options
            steps.append(lambda r: gp.build_assets(
                r, v["sliders"], options.get("levels", gp.AI_LEVELS),
                bool(options.get("season"))))
        if v["rules"]:
            steps.append(lambda r: pg2config.build_rules(r, v["rules"]))
        if v["physics"]:
            steps.append(lambda r: pg2config.build_physics(r, v["physics"]))
        for cam, values in self.camera.items():
            if values:
                steps.append(lambda r, c=cam, x=values: pg2config.build_camera(r, x, c))
        if v["season"]:
            steps.append(lambda r: pg2campaign.build_season(r, v["season"]))
        if v["season_teams"]:
            steps.append(lambda r: pg2campaign.build_teams(r, v["season_teams"]))
        if v["tips"]:
            steps.append(lambda r: {pg2tips.TIPS_ASSET: pg2tips.build_tips(
                r(pg2tips.TIPS_ASSET), v["tips"])})
        # An added player has no shipped file to compare with, so his pairs are
        # layered here instead of through gp.stack.
        built: dict[str, gp.Pair] = {}
        for step in steps:
            built.update(step(gp.overlay(self.reader, built)))
        out = gp.pak_files({p: pair for p, pair in built.items()
                            if not self.archive.has(p) or pair != self.reader(p)})
        for path, row in self.files.items():
            for ext in row["exts"]:
                out[path + ext] = self._file(path, ext).read_bytes()
        self.courts.add_to(out, self.archive.read_file)
        if self.real_player:
            def read(path):
                pair = out.get(path + ".uasset"), out.get(path + ".uexp")
                return pair if None not in pair else self.reader(path)
            out.update(gp.pak_files(realplayer.build_pg2(read, {*self.archive.files, *out})))
        return out

    def set_real_player(self, on: bool) -> None:
        """Shots by rating, without the shot meter."""
        if bool(on) != self.real_player:
            self.real_player = bool(on)
            self._edited("Real Player %" if on else "Real Player % off")

    def put_court(self, court: courtstore.Court, games=None, progress=None) -> None:
        """Add a court, or change one that was added (see `courtstore`)."""
        self.courts.keep(court, games, progress)
        self._edited(f"Court {court.name}")

    def remove_court(self, stem: str) -> None:
        self._edited(f"Court {self.courts.remove(stem).name} removed")

    def _need_closed_game(self) -> None:
        if game_running():
            raise PG2ManagerError("Close NBA 2K Playgrounds 2 first: it holds the pak open.")

    def _forget_removed(self, save: pg2save.PG2Save | None) -> list[str]:
        """Take added players who are gone out of the save too, and name them.

        PG1 crashes on a save naming a player that is gone; assume PG2 does.
        Every ID this app ever added is kept in mind, because an older save can
        come back later (a restore point, a profile, a backup).
        """
        if save is None:
            return []
        here = {p.uid for p in self.roster.players()}
        gone = {uid: name for uid, name in self._ever_added().items() if uid not in here}
        named = [uid for uid in gone if save.names_player(uid)]
        save.remove(named)
        return [gone[uid] for uid in named]

    def _ever_added(self) -> dict[str, str]:
        return {**_read_json(self.data / "removed_players.json", {}),
                **_read_json(self.data / "added_players.json", {})}

    def _added_uids(self) -> dict[str, str]:
        return {p.uid: p.name for p in self.roster.players() if p.asset in self.roster.added}

    def commit(self, label: str = "") -> list[str]:
        """Write the pak, Game.ini and save. Returns what was written."""
        self._need_closed_game()
        path = self.save_path()
        save = pg2save.load(path) if path and Path(path).is_file() else None
        forgotten = self._forget_removed(save)
        if (self.xp or self.unlock or self.clothes or self.outfits) and save is None:
            raise PG2ManagerError("There is no PG2 save to put XP, players or clothes in: "
                                  "start the game once.")
        unlocked = save.unlock(self._earnable()) if self.unlock else 0
        made_note = self.data / "made_clothes_given.json"
        ever, made = set(_read_json(made_note, [])), {r.item_id for r in self.made_clothes}
        worn_out = False
        if save is not None and ever | made:
            # Taken out of the save with the item: the game may not start on a
            # save that names clothes it does not have.
            lost = {i for i in ever - made if pg2clothes.in_save(bytes(save.data), i)}
            save.lock_clothes(lost)
            stuck = [i for i in lost if pg2clothes.in_save(bytes(save.data), i)]
            if stuck:
                raise PG2ManagerError(
                    f"The save still needs the removed clothing {', '.join(stuck)}, probably as "
                    "a daily quest's prize. Undo the removal, or try again another day.")
            worn_out = bool(save.unlock_clothes(pg2clothes.owned(self.made_clothes)) or lost)
        given = _read_json(self.data / "clothes_given.json", [])
        if self.clothes == "on":
            closet = self._closet()
            given = sorted({*given, *(set(closet) - set(save.clothes))})
            save.unlock_clothes(closet.items())
        elif self.clothes == "off":
            save.lock_clothes(given)
            given = []
        if self.outfits:
            given = self._put_on(save, given)
        files = self.build()
        ini = pg2config.validate_ini(self.values["ini"])
        done, note = [], self.data / "written_ini.json"

        # The save goes first: a save without a player the pak still has is
        # harmless, the other way round could stop the game from starting.
        if self.xp or self.unlock or self.clothes or self.outfits or forgotten or worn_out:
            for uid, value in self.xp.items():
                save.set_experience(uid, value)
            if save.dirty:
                save.write(path, self.data / "save_backups")
                _write_json(made_note, sorted(ever | made))
                done.append(f"save file ({unlocked} players unlocked)" if unlocked
                            else "save file")
            if self.clothes or self.outfits:
                _write_json(self.data / "clothes_given.json", given)
            if forgotten:
                done.append(f"{', '.join(forgotten)} taken out of the save")
            self.xp, self.unlock, self.clothes, self.outfits = {}, False, "", {}
        if files or self.pak_path.exists():
            self._write_pak(files)
            done.append("mods" if files else "mod pak removed")
        if ini or self.ini_path.is_file():
            pg2config.write_user_ini(ini, self.ini_path, _read_json(note, {}))
            _write_json(note, ini)
            if ini:
                done.append("Game.ini")
        added = self._added_uids()
        _write_json(self.data / "removed_players.json",
                    {uid: name for uid, name in self._ever_added().items() if uid not in added})
        _write_json(self.data / "added_players.json", added)
        label = label or ", ".join(dict.fromkeys(
            e["label"] for e in self.history.entries[1:self.history.pos + 1])) or "Saved"
        self._write_store()
        self.history.reset("Saved")
        self._base = self._committed.snapshot()
        _write_json(self.data / "committed" / "base.json", self._base)
        for blob in self._committed.blobs.glob("*/*"):
            if blob.name not in self._base.values():
                blob.unlink(missing_ok=True)
        self.points.capture(label[:120])
        return done

    def _write_pak(self, files: dict[str, bytes]) -> None:
        note = self.data / "written_pak.json"
        if self.pak_path.exists() and \
                _sha1(self.pak_path) != _read_json(note, {}).get("sha1"):
            # Not one this store wrote. Keep a copy rather than lose it.
            kept = self.data / "replaced_paks" / f"{time.strftime('%Y%m%d-%H%M%S')}.pak"
            kept.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(self.pak_path, kept)
        if not files:
            self.pak_path.unlink(missing_ok=True)
            note.unlink(missing_ok=True)
            return
        pg2pkg.write_pak(self.pak_path, files)
        pg2pkg.verify_pak(self.pak_path)
        _write_json(note, {"sha1": _sha1(self.pak_path), "files": len(files)})

    # ------------------------------------------------------------- overview

    def counts(self) -> dict[str, int]:
        """How many edits of each kind the store holds."""
        out = Counter(row["kind"] for row in self.files.values() 
                      if row["kind"] not in (LOOK, MOVE, CLOTHES))
        state = self.roster.state()
        out.update({"player": len(state["players"]), "added player": len(state["added"]),
                    "team name": len(state["teams"]), "imported look": len(self.looks),
                    "imported move": len(self.moves.rows),
                    "added clothing": len(self.made_clothes), "jersey": len(self.jerseys), "court": len(self.courts),
                    "XP edit": len(self.xp), "player unlock": int(self.unlock),
                    "Real Player %": int(self.real_player),
                    "clothes unlock": int(bool(self.clothes)),
                    "outfit": len(self.outfits),
                    "camera setting": sum(len(v) for v in self.camera.values())})
        names = {"sliders": "slider", "rules": "rule", "physics": "physics setting",
                 "season": "season setting", "season_teams": "season team",
                 "tips": "loading tip", "ini": "Game.ini setting"}
        out.update({names[k]: len(v) for k, v in self.values.items()})
        return {k: n for k, n in out.items() if n}

    def overview(self) -> dict:
        note = _read_json(self.data / "written_pak.json", {})
        exists = self.pak_path.is_file()
        if not note:
            ok, text = not exists, ("no mod pak installed" if not exists else
                                    "a mod pak this app did not write is installed")
        elif not exists:
            ok, text = False, "the mod pak is missing from the game folder - restore a point"
        elif _sha1(self.pak_path) != note["sha1"]:
            ok, text = False, "the mod pak was changed outside the app"
        else:
            ok, text = True, f"the mod pak is in place ({note['files']} files)"
        save = {"path": self.save_path(), "characters": 0, "error": ""}
        if save["path"]:
            try:
                save["characters"] = len(pg2save.load(save["path"]).characters)
            except Exception as exc:
                save["error"] = str(exc)
        return {"counts": self.counts(), "pak_ok": ok, "pak_note": text, "save": save}

    def restore_everything(self) -> int:
        """Drop every edit except added players. Staged, like any edit."""
        before = sum(self.counts().values())
        added = self.roster.added
        for asset in [a for a in self.looks if a not in added]:
            self._drop_look(asset)
        self.moves.rows, self.made_clothes, self.jerseys = [], [], []
        self.courts.clear()
        for path in [p for p, row in self.files.items() if row["kind"] != LOOK]:
            self._drop_file(path)
        self.values = {k: {} for k in DICT_SECTIONS}
        self.camera = {c: {} for c in pg2config.CAMERAS}
        self.slider_options, self.xp, self.unlock, self.clothes = {}, {}, False, ""
        self.outfits = {}
        self.real_player = False
        edits = {a: r for a, r in self.roster.edits.items() if a in added}
        self.roster = pg2roster.PG2Roster(self.archive, {"added": added, "players": edits})
        self._edited("Restore everything")
        return before - sum(self.counts().values())

    def go_back_to(self, point_id: str, include_save: bool = False):
        point = next((p for p in self.points.list() if p.id == point_id), None)
        if point is None:
            raise KeyError(f"no restore point {point_id}")
        self.points.capture("Before going back")
        self._restoring(lambda: self.points.put_back(point.files, include_save),
                        f"Back to {point.when}")
        return point

    # ------------------------------------------------------------- profiles

    def save_profile(self, name: str, include_save: bool = False) -> None:
        if self.pending:
            raise PG2ManagerError("Save your changes first.")
        self.profiles.save(name, include_save)

    def switch_profile(self, name: str) -> None:
        if self.pending:
            raise PG2ManagerError("Save or discard your changes first.")
        self.profiles.get(name)
        active = self.profiles.active()
        if active and active in self.profiles.names():
            self.profiles.save(active, self.profiles.get(active)["include_save"])
        try:
            self._restoring(lambda: self.profiles.load(name), f"Profile {name}")
        except BaseException:
            blob = self.profiles._read()
            blob["active"] = active
            self.profiles._write_index(blob)
            raise

    # ------------------------------------------------------------- progress files

    def progress_summary(self, data: bytes | None = None) -> dict:
        """What a save holds, in a few numbers. Without `data`, the live save."""
        path = self.save_path()
        if data is None and not (path and Path(path).is_file()):
            return {}
        save = pg2save.PG2Save(Path(path).read_bytes() if data is None else data)
        if not save.digest_ok:
            raise PG2ManagerError("The save file is damaged.")
        return {"players": len(save.characters), "clothes": len(save.clothes),
                "profile XP": save.user_experience}

    def export_progress(self, path) -> progressfile.ProgressFile:
        """The save and the mods in one file to keep elsewhere."""
        if self.pending:
            raise PG2ManagerError("Save or discard your changes first.")
        return progressfile.write(path, progressfile.PG2, self.points, self.data,
                                  self.progress_summary(),
                                  {n: self.data / n for n in SAVE_NOTES})

    def import_progress(self, pack: progressfile.ProgressFile, with_mods: bool = True) -> None:
        """Put a progress file's save (and mods) in the game, at once."""
        progressfile.expect(pack, progressfile.PG2)
        if self.pending:
            raise PG2ManagerError("Save or discard your changes first.")
        self._need_closed_game()
        self.progress_summary(pack.save)                # raises if it is unreadable
        notes = {n: json.loads(d) for n, d in pack.notes().items() if n in SAVE_NOTES}
        if not with_mods:
            save = pg2save.PG2Save(pack.save)
            here = {p.uid for p in self.roster.players()}
            lost = [c.name for c in save.unknown_characters(here)]
            made = {r.item_id for r in self.made_clothes}
            lost += [i for i in notes.get("made_clothes_given.json", [])
                     if i not in made and pg2clothes.in_save(pack.save, i)]
            if lost:
                raise PG2ManagerError(
                    "This save has added players or clothes the game does not have now "
                    f"({', '.join(lost[:5])}{', ...' if len(lost) > 5 else ''}). Import it "
                    "together with its mods.")
        # On a new PC the game may not have made its save yet.
        target = Path(self.save_path() or pg2save.default_path())
        existed = target.is_file()
        if existed:
            savegame.backup(target, self.data / "save_backups")
        self.points.capture("Before importing progress")
        point = progressfile.add_point(pack, self.points, self.data, with_mods)
        old = {n: (self.data / n).read_bytes() for n in SAVE_NOTES if (self.data / n).is_file()}

        def change():
            for name, theirs in notes.items():
                mine = _read_json(self.data / name, type(theirs)())
                if name == "clothes_given.json":
                    mine = []                           # about the save being replaced
                _write_json(self.data / name, {**mine, **theirs} if isinstance(theirs, dict)
                            else sorted({*mine, *theirs}))
            if "clothes_given.json" not in notes:
                (self.data / "clothes_given.json").unlink(missing_ok=True)
            target.parent.mkdir(parents=True, exist_ok=True)
            self.points._write(target, point.files[SAVE])
            self.points.put_back(point.files)

        try:
            self._restoring(change, point.label)
        except BaseException:
            for name in SAVE_NOTES:
                if name in old:
                    (self.data / name).write_bytes(old[name])
                else:
                    (self.data / name).unlink(missing_ok=True)
            if not existed:
                target.unlink(missing_ok=True)
            raise

    # ------------------------------------------------------------- textures, audio, models

    def _file(self, path: str, ext: str) -> Path:
        return self.store / "files" / (path + ext)

    def _drop_file(self, path: str) -> None:
        for ext in self.files.pop(path)["exts"]:
            self._file(path, ext).unlink(missing_ok=True)

    def _put_files(self, path: str, kind: str, files: dict[str, bytes], source: str) -> None:
        if path in self.files:
            self._drop_file(path)
        for ext, data in files.items():
            target = self._file(path, ext)
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_name(target.name + ".tmp")
            tmp.write_bytes(data)
            os.replace(tmp, target)
        self.files[path] = {"kind": kind, "exts": sorted(files), "source": source}

    def _shipped(self, path: str) -> tuple[bytes, bytes, bytes]:
        return tuple(self.archive.read_file(path + e) if path + e in self.archive.files else b""
                     for e in EXTENSIONS)

    def _stored(self, path: str) -> dict[str, bytes]:
        return {e: self._file(path, e).read_bytes() for e in self.files[path]["exts"]}

    def texture_index(self, progress=None) -> list[pg2tex.TextureEntry]:
        if self._textures is None:
            cache = self.data / "cache" / "textures.json"
            signature = [[Path(p).name, os.path.getsize(p), int(os.path.getmtime(p))]
                         for p in self.archive.pak_paths]
            try:
                blob = _read_json(cache, {})
            except PG2ManagerError:
                blob = {}
            found = pg2tex.index_from_json(blob.get("index", {})) \
                if blob.get("paks") == signature else None
            if found is None:
                found = pg2tex.build_index(self.archive, progress)
                _write_json(cache, {"paks": signature, "index": pg2tex.index_to_json(found)})
            self._textures = found
        return self._textures

    def sound_index(self, progress=None):
        return pg2audio.get_index(self.archive, self._cache("sounds.json"), progress)

    def mesh_index(self, progress=None):
        return pg2mesh.get_index(self.archive, self._cache("meshes.json"), progress)

    def _cache(self, name: str) -> Path:
        path = self.data / "cache" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def texture_image(self, path: str, original: bool = False):
        if path in self.files and not original:
            files = self._stored(path)
        else:
            files = dict(zip(EXTENSIONS, self._shipped(path)))
        return pg2tex.decode(pg2pkg.Package.from_parts(files[".uasset"], files[".uexp"]),
                             files.get(".ubulk", b""))

    def replace_textures(self, images: dict[str, object]) -> int:
        """{content path: PIL image or file}. Each is resized to the shipped size."""
        if not images:
            return 0
        with self.grouped("Texture" if len(images) == 1 else f"{len(images)} textures"):
            for path, image in images.items():
                source = "image"
                if isinstance(image, (str, Path)):
                    source = Path(image).name
                    try:
                        with Image.open(image) as opened:
                            image = opened.convert("RGBA")
                    except OSError as exc:
                        raise PG2ManagerError(f"{source} is not an image: {exc}") from exc
                built = pg2tex.replace(*self._shipped(path), image)
                self._put_files(path, "texture",
                                {e: b for e, b in zip(EXTENSIONS, built) if b}, source)
        return len(images)

    def replace_sound(self, path: str, wav) -> dict:
        files, info = pg2audio.replace_sound(self.archive, path, wav)
        self._put_files(path, "audio", files, Path(wav).name)
        self._edited("Sound")
        return info

    def sound_wav(self, path: str, original: bool = False) -> bytes:
        if path in self.files and not original:
            return pg2audio.files_to_wav(self._stored(path))
        return pg2audio.sound_wav(self.archive, path)

    def replace_mesh(self, path: str, model):
        files, report = pg2mesh.replace_static_mesh(self.archive, path, model)
        self._put_files(path, "mesh", files, Path(model).name)
        self._edited("Model")
        return report

    def load_mesh(self, path: str):
        if path in self.files:
            files = self._stored(path)
            return pg2mesh.parse_mesh(files[".uasset"], files[".uexp"], path)
        return pg2mesh.load_mesh(self.archive, path)

    def restore_files(self, paths) -> int:
        paths = [p for p in paths if p in self.files and self.files[p]["kind"] in KINDS]
        for path in paths:
            self._drop_file(path)
        if paths:
            self._edited("Restore original")
        return len(paths)

    # ------------------------------------------------------------- value edits

    def shipped_values(self, section: str) -> dict:
        read = self.reader
        return {"sliders": lambda: gp.read_current(read),
                "rules": lambda: pg2config.shipped_rules(read),
                "physics": lambda: pg2config.shipped_physics(read),
                "season": lambda: pg2campaign.shipped_season(read),
                "tips": lambda: pg2tips.read_tips(read(pg2tips.TIPS_ASSET)),
                "ini": lambda: pg2config.shipped_ini(self.archive)}[section]()

    def set_values(self, section: str, values: dict) -> int:
        """Replace a section's edits. Values equal to the shipped ones are dropped."""
        if section == "sliders":
            return self.set_sliders(values)
        check = {"rules": pg2config.validate_rules, "physics": pg2config.validate_physics,
                 "season": pg2campaign.validate_season, "ini": pg2config.validate_ini,
                 "tips": lambda v: pg2tips.clean_edits(v, self.shipped_values("tips")),
                 }[section]
        shipped = self.shipped_values(section)
        self.values[section] = {k: v for k, v in check(values).items() if v != shipped.get(k)}
        self._edited({"rules": "Rules", "physics": "Physics", "season": "Season",
                      "ini": "Game.ini", "tips": "Loading tips"}[section])
        return len(self.values[section])

    def set_sliders(self, values: dict, levels=None, season: bool = False) -> int:
        """Kept as given: a CPU slider that matches one difficulty may still
        change the other three."""
        unknown = set(values) - set(gp.ALL_SLIDERS)
        if unknown:
            raise PG2ManagerError(f"not PG2 sliders: {', '.join(sorted(unknown))}")
        shipped = gp.read_globals(self.reader)
        clean = {}
        for key, value in values.items():
            spec = gp.ALL_SLIDERS[key]
            value = gp.clamp(spec, value)
            if spec.group == gp.GROUP_AI or not gp.same_value(spec.kind, value,
                                                              shipped.get(key)):
                clean[key] = value
        options = {}
        if levels is not None and set(levels) != set(gp.AI_LEVELS):
            options["levels"] = [x for x in gp.AI_LEVELS if x in levels]
        if season:
            options["season"] = True
        gp.build_assets(self.reader, clean)          # refuse what cannot be built
        self.values["sliders"], self.slider_options = clean, options
        self._edited("Sliders")
        return len(clean)

    def set_camera(self, cam: str, values: dict) -> int:
        stock = pg2config.read_camera(self.reader, cam)
        clean = pg2config.validate_camera(self.reader, values, cam)
        self.camera[cam] = {k: v for k, v in clean.items() if v != stock.get(k)}
        self._edited("Camera")
        return len(self.camera[cam])

    def set_season_teams(self, edits: dict[str, dict]) -> int:
        read = self.reader
        clean = {}
        for key, edit in edits.items():
            team = pg2campaign.read_team(read, key)
            row = {}
            if edit.get("power") not in (None, team.power):
                row["power"] = edit["power"]
            starters = [None if s == old else s for s, old in
                        zip(edit.get("starters") or (), team.starters)]
            if any(starters):
                row["starters"] = starters
            if row:
                clean[key] = row
        added = self.roster.build() if self.roster.added else {}
        extra = {a: (added[a + ".uasset"], added[a + ".uexp"]) for a in self.roster.added}
        pg2campaign.build_teams(gp.overlay(read, extra), clean)
        self.values["season_teams"] = clean
        self._edited("Season teams")
        return len(clean)

    # ------------------------------------------------------------- roster

    def roster_changed(self, label: str) -> bool:
        """Record what was just done through `self.roster`."""
        return self._edited(label)

    def remove_added(self, asset: str) -> None:
        """Take an added player out. Save also takes them out of the save file."""
        player = next((p for p in self.roster.players() if p.asset == asset), None)
        name = asset.rsplit("/", 1)[-1]
        used = [t for t, e in self.values["season_teams"].items()
                if name in (e.get("starters") or ())]
        if used:
            raise PG2ManagerError(f"{player.name} starts for {', '.join(used)} in Season. "
                                  "Pick another starter first.")
        self.roster.remove_added(asset)
        self._drop_look(asset)
        for row in self.jerseys:
            if row["player"] == asset:
                row.update(player="", slots={})         # it stays in the closet
        if self.moves.forget_player(asset):
            self._drop_spare_moves()
        self._edited("Remove player")

    # ------------------------------------------------------------- PG1 looks

    def _drop_look(self, asset: str) -> bool:
        row = self.looks.pop(asset, None)
        for path in row["paths"] if row else ():
            if path in self.files:
                self._drop_file(path)
        return row is not None

    def _dressings(self) -> dict[str, dict[str, str]]:
        """{player: blueprint property: asset}: imported looks, jerseys over them."""
        out = {a: dict(row["slots"]) for a, row in self.looks.items()}
        for row in self.jerseys:
            if row["player"]:
                out.setdefault(row["player"], {}).update(row["slots"])
        return out

    def _variants_step(self, read) -> dict[str, tuple[bytes, bytes]]:
        """Alternate-team entries inherit most of their look from the main player.
        Those of a player who is dressed differently get their own written in."""
        out, dressed = {}, self._dressings()
        for p in self.roster.players():
            main = dressed.get(p.parent)
            if main is None or not p.is_variant:
                continue
            kept = pg2look.Blueprint(self.archive, p.asset).inherited(main)
            own = dressed.get(p.asset, {})
            kept = {k: str(v).rsplit("::", 1)[-1] for k, v in kept.items() if v and k not in own}
            if kept:
                out[p.asset] = pg2dress.wear(self.archive, tuple(read(p.asset)), kept)
        return out

    def take_off_look(self, asset: str) -> bool:
        """Give a player their own look back."""
        return self._drop_look(asset) and self._edited("Original look")

    def put_on_look(self, asset: str, made: list, recipe: dict, label: str) -> None:
        """Dress a player in converted packages (`pg2dress.Files`)."""
        slots = {k: v for part in made for k, v in part.slots.items()}
        files = {k: v for part in made for k, v in part.files.items()}
        pg2dress.wear(self.archive, self.roster.read(asset), slots)            # refuse before storing
        self._drop_look(asset)
        for path, parts in files.items():
            self._put_files(path, LOOK, parts, label)
        self.looks[asset] = {"label": label, "slots": slots, "paths": sorted(files),
                             "recipe": recipe}
        self._edited(f"Look: {label}")

    def wear_pg1_player(self, asset: str, read, parameters: str, card: bool = True,
                        progress=None) -> None:
        """Replace how a player looks with an NBA Playgrounds player.

        `read` gives a PG1 package's bytes, `parameters` is the PG1 blueprint.
        Name, team, ratings and moves stay as they are.
        """
        say = progress or (lambda text: None)
        stem = asset.rsplit("/", 1)[-1] + "_PG1"
        painter = pg1look.Painter(read)
        try:
            say("Painting their skin, clothes and shoes")
            made = [pg2dress.convert(self.archive, painter, parameters,
                                     f"{pg2dress.PLAYERS}{stem}/", stem)]
            if card:
                say("Making their card pictures")
                made.append(pg2dress.write_cards(self.archive, painter, parameters, stem))
        except (pg2look.LookError, pg2pkg.PackageError, KeyError) as exc:
            raise PG2ManagerError(f"could not bring the player over: {exc}") from exc
        say("Saving")
        name = parameters.rsplit("/", 1)[-1].removesuffix(".uasset")
        self.put_on_look(asset, made, {"game": "pg1", "player": parameters, "card": card},
                         f"PG1 {name}")

    def add_pg1_player(self, read, parameters: str, donor: str = "", team: str = "",
                       index: int | None = None, stats: bool = True, progress=None) -> str:
        """Add an NBA Playgrounds player as a new one who looks as in that game.

        Name, team and ratings come from PG1; `donor` supplies the rest (price,
        bloodlines, moves). Returns the new player's asset.
        """
        blueprint = pg1look.Blueprint(read, parameters)
        full = str(blueprint.get("CharacterName") or "").strip()
        first, last = roster.split_name(full)
        if not team:
            team = str(blueprint.get("Team") or "").rsplit("/", 1)[-1].removesuffix("_C")
            team = team if self.roster.find_team(team) else ""
        with self.grouped(f"Add {full}"):
            asset = self.roster.add_player(donor or PG1_DEFAULT_DONOR, first, last,
                                           str(blueprint.get("ShortCharacterName") or ""),
                                           team, index)
            if stats:
                self.roster.edit(asset, pg2dress.ratings(blueprint))
            self.wear_pg1_player(asset, read, parameters, progress=progress)
        return asset

    # ------------------------------------------------------------- PG1 moves

    def game_moves(self) -> crossmoves.Game:
        """This game's animations and move lists."""
        if self._game_moves is None:
            self._game_moves = crossmoves.Game(self.archive)
        return self._game_moves

    def _moves_step(self, read) -> dict[str, tuple[bytes, bytes]]:
        changed = {*self.roster.added, *self.roster.edits, *self.looks,
                   *(p.asset for p in self.roster.players() if p.parent in self.looks)}
        return self.moves.build(self.game_moves(), lambda p: tuple(read(p)), changed)

    def _drop_spare_moves(self) -> None:
        used = self.moves.files()
        for path in [p for p, r in self.files.items() if r["kind"] == MOVE and p not in used]:
            self._drop_file(path)

    def imported_moves(self) -> list[dict]:
        return [dict(r) for r in self.moves.rows]

    def import_move(self, source: crossmoves.Game, move: crossmoves.Move, players=(),
                    share: float = 0.5, instead_of: crossmoves.Move | None = None) -> list[str]:
        """Bring a PG1 move over, for chosen players or in place of a move everyone has.
        Returns notes on what could not be carried."""
        try:
            made, notes = self.moves.add(self.game_moves(), source, move, list(players), share,
                                         instead_of)
        except (crossmoves.CrossError, pg2pkg.PackageError, KeyError) as exc:
            raise PG2ManagerError(f"{move.name} could not be brought over: {exc}") from exc
        for path, (uasset, uexp) in made.items():
            self._put_files(path, MOVE, {".uasset": uasset, ".uexp": uexp}, f"PG1 {move.name}")
        self._drop_spare_moves()
        self._edited(f"Move: {move.name}")
        return notes

    def remove_move(self, row_id: str) -> bool:
        if not self.moves.remove(row_id):
            return False
        self._drop_spare_moves()
        return self._edited("Remove move")

    def experience(self) -> dict[str, int]:
        """{player uid: XP} for owned players, waiting edits included."""
        path = self.save_path()
        if not path or not Path(path).is_file():
            return {}
        owned = pg2save.load(path).experience_map()
        return {**owned, **{uid: xp for uid, xp in self.xp.items() if uid in owned}}

    def set_experience(self, uid: str, value: int) -> None:
        path = self.save_path()
        owned = pg2save.load(path).experience_map() if path else {}
        if uid not in owned:
            raise PG2ManagerError("Only players the save already owns have XP.")
        value = max(0, min(1_000_000, int(value)))
        self.xp.pop(uid, None)
        if value != owned[uid]:
            self.xp[uid] = value
        self._edited("Player XP")

    def rank_xp(self, rarity: str) -> tuple[int, int]:
        """(silver, gold) totals for a card rarity, waiting slider edits included."""
        tiers = list(pg2save.LEVEL_XP)
        tier = tiers.index(rarity) if rarity in tiers else 0
        return tuple(int(self.values["sliders"].get(
            f"ExperienceToLevelUpCharacter[{tier}].{rank}", shipped))
            for rank, shipped in zip(("Silver", "Gold"), pg2save.LEVEL_XP[tiers[tier]]))

    def max_experience(self) -> int:
        """Take every owned player to gold at the next Save; returns how many change.

        Players waiting to be unlocked are included. Nobody loses XP.
        """
        path = self.save_path()
        if not path or not Path(path).is_file():
            raise PG2ManagerError("There is no PG2 save yet: start the game once.")
        have = pg2save.load(path).experience_map()
        if self.unlock:
            have.update({uid: 0 for uid, _, _ in self._earnable() if uid not in have})
        raised = 0
        for p in self.roster.players():
            gold = self.rank_xp(p.rarity)[1]
            if p.uid in have and self.xp.get(p.uid, have[p.uid]) < gold:
                self.xp.pop(p.uid, None)
                if have[p.uid] < gold:
                    self.xp[p.uid] = gold
                raised += 1
        if raised:
            self._edited("Max out every player")
        return raised

    def _earnable(self) -> list[tuple[str, str, str]]:
        """(uid, name, free bloodline) of the players card packs can give.

        Those who only come with a DLC, or are never in packs, are left out.
        """
        out = []
        for p in self.roster.players():
            free = next((b for b in p.bloodlines if pg2save.is_free(b)), None)
            if p.uid and p.in_roster and p.in_packs and free:
                out.append((p.uid, p.name, free))
        return out

    def unlock_counts(self) -> dict[str, int]:
        """How many players a pack can give, and how many of those are locked."""
        path = self.save_path()
        owned = pg2save.load(path).by_id if path and Path(path).is_file() else {}
        earnable = {uid for uid, _, _ in self._earnable()}
        return {"earnable": len(earnable), "locked": len(earnable - set(owned))}

    def set_unlock(self, on: bool) -> None:
        """Unlock every earnable player at the next Save, or no longer."""
        path = self.save_path()
        if on and not (path and Path(path).is_file()):
            raise PG2ManagerError("There is no PG2 save yet: start the game once.")
        if bool(on) != self.unlock:
            self.unlock = bool(on)
            self._edited("Unlock players" if on else "Do not unlock players")

    def _closet(self) -> dict[str, str]:
        """{item id: free bloodline} of the clothes. A DLC's would be left out."""
        if self._clothes_index is None:
            self._clothes_index = {}
            for asset in pg2look.item_assets(self.archive):
                item = pg2look.Blueprint(self.archive, asset)
                lines = [str(b).rsplit("::", 1)[-1] for b in item.get("Bloodlines") or ()]
                free = next((b for b in lines if pg2save.is_free(b)), None)
                if free and item.get("ItemID"):
                    self._clothes_index[str(item.get("ItemID"))] = free
        return self._clothes_index

    def clothes_counts(self) -> dict[str, int]:
        """How many clothes there are, how many are locked, how many Save gave."""
        path = self.save_path()
        owned = set(pg2save.load(path).clothes) if path and Path(path).is_file() else set()
        given = _read_json(self.data / "clothes_given.json", [])
        closet = set(self._closet())
        return {"all": len(closet), "locked": len(closet - owned), "given": len(owned & set(given))}

    def set_clothes(self, on: bool) -> None:
        """All clothes at the next Save, or only those the user earned."""
        path = self.save_path()
        if on and not (path and Path(path).is_file()):
            raise PG2ManagerError("There is no PG2 save yet: start the game once.")
        counts = self.clothes_counts()
        want = ("on" if counts["locked"] else "") if on else ("off" if counts["given"] else "")
        if want != self.clothes:
            self.clothes = want
            self._edited("Unlock clothes" if on else "Only clothes you earned")

    # ------------------------------------------------------------- what players wear

    def closet(self) -> dict[str, Garment]:
        """{item id: garment} of everything a player can wear, own clothes too."""
        if self._items is None:
            self._items = {}
            for asset in pg2look.item_assets(self.archive):
                blueprint = pg2look.Blueprint(self.archive, asset)
                uid = str(blueprint.get("ItemID") or "")
                if uid in self._closet():
                    item = pg2look.read_item(self.archive, asset)
                    self._items[uid] = Garment(
                        item, pg2look.item_name(item),
                        tuple(map(str, blueprint.get("ExclusiveCharacterIDs") or ())),
                        LEVELS.get(str(blueprint.get("CharacterLevelRequired")).rsplit("::", 1)[-1], 1))
        out = dict(self._items)
        if self.made_clothes:
            room = self._room()
            for r in self.made_clothes:
                out[r.item_id] = Garment(pg2look.read_item(room, r.asset),
                                         f"{r.kind}: {r.name} (yours)")
        return out

    def outfits_worn(self) -> dict[str, list[str]]:
        """{player uid: item ids} for every owned player, waiting edits included."""
        path = self.save_path()
        if not path or not Path(path).is_file():
            return {}
        out = {c.character_id: list(c.worn) for c in pg2save.load(path).characters}
        if self.unlock:
            out.update({uid: [] for uid, _, _ in self._earnable() if uid not in out})
        return {**out, **{u: list(v) for u, v in self.outfits.items() if u in out}}

    @staticmethod
    def with_clothes(worn: list[str], items: list[str], closet: dict) -> list[str]:
        """`worn` with `items` put on, in place of what covers the same parts."""
        def takes(uid):
            return closet[uid].takes if uid in closet else set()
        taken: set[int] = set()
        for i in items:
            if takes(i) & taken:
                raise PG2ManagerError(f"{closet[i].name} goes where another chosen piece "
                                      "already is.")
            taken |= takes(i)
        new = set().union(*map(takes, items))
        return [i for i in worn if i not in items and not takes(i) & new] + list(items)

    def _by_uid(self) -> dict[str, pg2roster.PlayerEntry]:
        return {p.uid: p for p in self.roster.players()}

    def cannot_wear(self, uid: str, items: list[str], closet: dict, xp: dict) -> str:
        """Why the game would not let this player wear these, or ""."""
        player = self._by_uid().get(uid)
        for piece in (closet[i] for i in items):
            if piece.only and uid not in piece.only:
                return f"{piece.name} is made for one player only."
            silver, gold = self.rank_xp(player.rarity if player else "Common")
            have = xp.get(uid, 0)
            if have < {2: silver, 3: gold}.get(piece.level, 0):
                rank = pg2save.LEVEL_NAMES[piece.level - 1]
                return (f"{piece.name} needs a {rank.lower()} player, and "
                        f"{player.name if player else uid} is not there yet.")
        return ""

    def dress(self, uids: list[str], items: list[str]) -> int:
        """Put clothes on owned players at the next Save. No items: their uniform.

        Pieces still locked are unlocked with it. Returns how many players change.
        """
        now, closet = self.outfits_worn(), self.closet() if items else {}
        if not now:
            raise PG2ManagerError("There is no PG2 save yet: start the game once.")
        unknown = [i for i in items if i not in closet]
        if unknown:
            raise PG2ManagerError(f"no such clothing: {', '.join(unknown)}")
        saved = {c.character_id: list(c.worn) for c in pg2save.load(self.save_path()).characters}
        xp = self.experience()
        for uid in uids:
            if uid not in now:
                raise PG2ManagerError("Only players you own can be dressed.")
            why = self.cannot_wear(uid, items, closet, xp)
            if why:
                raise PG2ManagerError(why)
        changed = 0
        for uid in uids:
            wear = self.with_clothes(now[uid], items, closet) if items else []
            if wear == now[uid]:
                continue
            changed += 1
            self.outfits.pop(uid, None)
            if wear != saved.get(uid, []):
                self.outfits[uid] = wear
        if changed:
            self._edited("Dress players" if items else "Back to the uniform")
        return changed

    def _put_on(self, save: pg2save.PG2Save, given: list[str]) -> list[str]:
        """Dress players in the save; returns the clothes this app has given."""
        free = {**self._closet(), **dict(pg2clothes.owned(self.made_clothes))}
        # A piece of the user's own may have been removed since.
        outfits = {u: [i for i in v if i in free or i in save.clothes]
                   for u, v in self.outfits.items()}
        locked = {i for v in outfits.values() for i in v} - set(save.clothes)
        save.unlock_clothes([(i, free[i]) for i in sorted(locked)])
        save.dress(outfits)
        return sorted({*given, *(locked & set(self._closet()))})

    def _room(self, asset: str = "") -> pg2clothes.Wardrobe:
        """The game's files with the staged ones in front, `asset`'s blueprint too."""
        files = {a + e: self._file(a, e).read_bytes() for a, row in self.files.items()
                 for e in row["exts"]}
        slots = self._dressings().get(asset)
        if slots or asset in self.roster.added or asset in self.roster.edits:
            parts = self.roster.read(asset)
            if slots:
                parts = pg2dress.wear(self.archive, parts, slots)
            files[asset + ".uasset"], files[asset + ".uexp"] = parts
        return pg2clothes.Wardrobe(self.archive, files)

    def dressed(self, asset: str, items: list[str]):
        """(look, painter) of a player in these clothes, for a picture."""
        room, closet = self._room(asset), self.closet() if items else {}
        look = pg2look.player_look(room, asset)
        chosen = [closet[i].item for i in items if i in closet]
        if chosen:
            look = pg2closet.wear(room, look, look, chosen)[0]
        return look, pg2look.Painter(room, 512)

    # ------------------------------------------------------------- the user's own clothes

    def add_clothes(self, base: str, name: str, images: dict, away_images: dict | None = None):
        """A new piece of clothing beside the shipped ones, from the user's picture."""
        if not name.strip():
            raise PG2ManagerError("Give the clothing a name first.")
        number = self._free_number(pg2clothes.as_base(self.archive, base).kind)
        try:
            files, record = pg2clothes.make(self.archive, self.reader, base, name, images,
                                            away_images, number)
        except (pg2look.LookError, pg2pkg.PackageError) as exc:
            raise PG2ManagerError(f"could not make {name}: {exc}") from exc
        self._keep_clothes(files, record)
        self._edited(f"Add clothing: {record.name}")
        return record

    def _free_number(self, kind: str) -> int:
        path = self.save_path()
        save = Path(path).read_bytes() if path and Path(path).is_file() else b""
        return pg2clothes.free_number(self.made_clothes, kind, save)

    def _keep_clothes(self, files: pg2dress.Files, record: pg2clothes.Record) -> None:
        for asset, parts in files.files.items():
            self._put_files(asset, CLOTHES, parts, record.item_id)
        self.made_clothes.append(record)

    def remove_clothes(self, item_id: str) -> bool:
        """Take one out again. Save takes it out of the save file too."""
        record = next((r for r in self.made_clothes if r.item_id == item_id), None)
        if record is None:
            return False
        self.made_clothes.remove(record)
        for asset in [a for a, row in self.files.items() if row["kind"] == CLOTHES
                      and a.startswith(pg2clothes.places(record))]:
            self._drop_file(asset)
        # A jersey goes with its shirt. Its shorts are the game's own, so a uniform
        # that names them still holds without the closet item.
        self.jerseys = [r for r in self.jerseys if r["shirt"] != item_id]
        for row in self.jerseys:
            if row["shorts"] == item_id:
                row["shorts"] = ""
        return self._edited(f"Remove clothing: {record.name}")

    # ------------------------------------------------------------- jerseys

    def kits(self, progress=None) -> list[pg2jersey.Kit]:
        """Every team uniform a jersey can be made from."""
        if self._letterer is None:
            signature = [[Path(p).name, os.path.getsize(p), int(os.path.getmtime(p))]
                         for p in self.archive.pak_paths]
            cache = self._cache("uniforms.json")
            blob = _read_json(cache, {}) if cache.is_file() else {}
            kits = None
            if isinstance(blob, dict) and blob.get("paks") == signature \
                    and blob.get("version") == pg2jersey.VERSION:
                kits = pg2jersey.kits_from_json(blob["kits"])
            if not kits:
                kits = pg2jersey.find_kits(self.archive, progress)
                _write_json(cache, {"paks": signature, "version": pg2jersey.VERSION,
                                    "kits": pg2jersey.kits_to_json(kits)})
            self._letterer = pg2jersey.Letterer(self.archive, kits, self._cache("letters.npz"),
                                                [pg2jersey.VERSION, signature])
        return self._letterer.kits

    def letter_jersey(self, kit: pg2jersey.Kit, side: str, name: str, number: str,
                      progress=None):
        """(lettering picture, characters borrowed from other uniforms)."""
        self.kits()
        try:
            return self._letterer.letter(kit, side, name, number, progress)
        except (pg2look.LookError, pg2jersey.LetterError) as exc:
            raise PG2ManagerError(str(exc)) from exc

    def show_jersey(self, kit: pg2jersey.Kit, side: str, name: str, number: str,
                    width: int, height: int, progress=None) -> list[Image.Image]:
        """A jersey that is not made yet, from the front and the back."""
        picture = self.letter_jersey(kit, side, name, number, progress)[0]
        try:
            return pg2jersey.previews(self.archive, kit, side, picture, width, height)
        except pg2look.LookError as exc:
            raise PG2ManagerError(str(exc)) from exc

    def add_jersey(self, kit: pg2jersey.Kit, name: str, number: str, player: str = "",
                   progress=None) -> dict:
        """A team's jersey with this name and number in the closet, with the team's
        shorts, and as `player`'s uniform in place of his own."""
        pictures = {side: self.letter_jersey(kit, side, name, number, progress)[0]
                    for side in pg2jersey.SIDES}
        number = str(number).strip()
        title = f"{kit.label} {name.strip()} #{number}"
        try:
            files, shirt, slots = pg2jersey.make_shirt(
                self.archive, self.reader, kit, pictures, title, self._free_number("Shirt"))
            shorts = next((r["shorts"] for r in self.jerseys
                           if r["kit"] == kit.key and r["shorts"]), "")
            made = None if shorts else pg2jersey.make_shorts(
                self.archive, self.reader, kit, self._free_number("Shorts"))
            if player:                                      # refuse before storing
                pg2dress.wear(self.archive, self.roster.read(player), slots)
        except (pg2look.LookError, pg2pkg.PackageError) as exc:
            raise PG2ManagerError(f"could not make the jersey: {exc}") from exc
        self._keep_clothes(files, shirt)
        if made:
            self._keep_clothes(*made)
            shorts = made[1].item_id
        for row in self.jerseys:
            if player and row["player"] == player:
                row.update(player="", slots={})
        row = {"shirt": shirt.item_id, "shorts": shorts, "kit": kit.key, "name": name.strip(),
               "number": number, "player": player, "slots": slots if player else {}}
        self.jerseys.append(row)
        self._edited(f"Jersey: {title}")
        return row

    def remove_jersey(self, shirt: str) -> bool:
        """Take a jersey out of the closet and off its player, and the shorts that
        came with it unless another jersey of that uniform is left."""
        row = next((r for r in self.jerseys if r["shirt"] == shirt), None)
        if row is None:
            return False
        last = not any(r["shorts"] == row["shorts"] for r in self.jerseys if r is not row)
        with self.grouped(f"Remove jersey: {row['name']} #{row['number']}"):
            self.remove_clothes(shirt)
            if row["shorts"] and last:
                self.remove_clothes(row["shorts"])
        return True

    # ------------------------------------------------------------- mod packs

    def export_pack(self, path, name: str = "", author: str = "") -> int:
        """Everything in the store but XP and unlocks, which belong to one save."""
        state = self._state()
        state.pop("xp", None)
        state.pop("unlock", None)
        state.pop("clothes", None)
        state.pop("outfits", None)
        if not state and not self.files:
            raise PG2ManagerError("There are no PG2 edits to export.")
        path = Path(path)
        tmp = path.with_name(path.name + ".tmp")
        try:
            with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
                z.writestr("pack.json", json.dumps(
                    {"format": PACK_FORMAT, "version": 1, "name": name or path.stem,
                     "author": author, "state": state, "files": self.files}, indent=1))
                for asset, row in self.files.items():
                    for ext in row["exts"]:
                        z.write(self._file(asset, ext), f"files/{asset}{ext}")
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
        return sum(n for k, n in self.counts().items() if k not in ("XP edit", "player unlock", "clothes unlock"))

    @staticmethod
    def read_pack(path) -> dict:
        try:
            with zipfile.ZipFile(path) as z:
                pack = json.loads(z.read("pack.json"))
        except (OSError, KeyError, ValueError, zipfile.BadZipFile) as exc:
            raise PG2ManagerError(f"{Path(path).name} is not a PG2 mod pack") from exc
        if not isinstance(pack, dict) or pack.get("format") != PACK_FORMAT:
            raise PG2ManagerError(f"{Path(path).name} is not a PG2 mod pack")
        return pack

    def install_pack(self, path) -> int:
        """Lay a pack over the current edits. Nothing is kept if it fails."""
        pack = self.read_pack(path)
        try:
            with self.grouped(f"Mod pack {pack.get('name', '')}".strip()):
                self._merge(pack, path)
                self.build()
        except (KeyError, TypeError, AttributeError) as exc:
            raise PG2ManagerError(f"the pack is damaged: {exc!r}") from exc
        return sum(self.counts().values())

    def _merge(self, pack: dict, path) -> None:
        state = pack.get("state", {})
        looks = state.get("looks", {})
        worn = {p for row in looks.values() for p in row["paths"] if not self.archive.has(p)}
        moved = crossmoves.MoveSet(state.get("moves", ()))
        made = [pg2clothes.Record(**r) for r in state.get("made_clothes", ())]
        mine = {r.item_id: r for r in self.made_clothes}
        clash = [r.name for r in made if mine.get(r.item_id, r) != r]
        if clash:
            raise PG2ManagerError(f"The pack's {clash[0]} has the number of clothing you added "
                                  "yourself. Remove yours first.")
        new = {r.item_id for r in made if r.item_id not in mine}
        self.made_clothes += [r for r in made if r.item_id in new]
        sewn = tuple(p for r in made for p in pg2clothes.places(r)) or ("\0",)
        moving = moved.files()          # new, or in place of a montage the game ships
        for asset in [a for a, row in self.looks.items() if worn & set(row["paths"])]:
            self._drop_look(asset)              # the same look again, or a newer one
        with zipfile.ZipFile(path) as z:
            for asset, row in pack.get("files", {}).items():
                # Shipped assets, or the new files of a look the pack also holds.
                known = asset in worn if row["kind"] == LOOK else \
                    asset in moving if row["kind"] == MOVE else \
                    asset.startswith(sewn) if row["kind"] == CLOTHES else \
                    row["kind"] in KINDS and self.archive.has(asset)
                if not known or ".." in asset.split("/") \
                        or not set(row["exts"]) <= set(EXTENSIONS):
                    raise PG2ManagerError(f"the pack replaces something unknown: {asset}")
                files = {e: z.read(f"files/{asset}{e}") for e in row["exts"]}
                pg2pkg.Package.from_parts(files[".uasset"], files[".uexp"])
                self._put_files(asset, row["kind"], files, str(row.get("source", "")))

        roster = state.get("roster", {})
        renamed: dict[str, str] = {}
        for asset, args in roster.get("added", {}).items():
            if self.roster.added.get(asset) == args:
                continue
            args = dict(args)
            if args["index"] in {p.index for p in self.roster.players()}:
                args["index"] = None                 # taken here: next free slot
            renamed[asset] = self.roster.add_player(**args)
        for asset, row in roster.get("players", {}).items():
            self.roster.edit(renamed.get(asset, asset), row.get("edits"), row.get("identity"))
        for asset, row in looks.items():
            asset = renamed.get(asset, asset)
            if not all(p in self.files for p in row["paths"]):
                raise PG2ManagerError(f"the pack is missing files of the look {row['label']}")
            pg2dress.wear(self.archive, self.roster.read(asset), row["slots"])
            self._drop_look(asset)
            self.looks[asset] = dict(row)
        for row in state.get("jerseys", ()):
            row = {**row, "player": renamed.get(row["player"], row["player"])}
            if row["shirt"] not in {r.item_id for r in self.made_clothes}:
                raise PG2ManagerError(f"the pack is missing the jersey of {row['name']}")
            if row["player"]:
                pg2dress.wear(self.archive, self.roster.read(row["player"]), row["slots"])
            for other in self.jerseys:
                if row["player"] and other["player"] == row["player"]:
                    other.update(player="", slots={})
            self.jerseys = [r for r in self.jerseys if r["shirt"] != row["shirt"]] + [row]
        for row in moved.rows:
            if "players" in row:
                row["players"] = [renamed.get(p, p) for p in row["players"]]
            if not all(p in self.files for p in row["files"]):
                raise PG2ManagerError(f"the pack is missing files of the move {row['label']}")
            self.moves.remove(row["id"])
            self.moves.rows.append(row)
        self._drop_spare_moves()
        for team, row in roster.get("teams", {}).items():
            self.roster.rename_team(team, row.get("name", ""), row.get("short_name", ""))

        stems = {a.rsplit("/", 1)[-1]: b.rsplit("/", 1)[-1] for a, b in renamed.items()}
        teams = {t: {**e, "starters": [stems.get(s, s) for s in e["starters"]]}
                 if e.get("starters") else e for t, e in state.get("season_teams", {}).items()}
        for section in ("rules", "physics", "season", "ini", "tips"):
            if state.get(section):
                self.set_values(section, {**self.values[section], **state[section]})
        if state.get("sliders"):
            options = state.get("slider_options", {})
            self.set_sliders({**self.values["sliders"], **state["sliders"]},
                             options.get("levels"), bool(options.get("season")))
        for cam, values in state.get("camera", {}).items():
            self.set_camera(cam, {**self.camera[cam], **values})
        if teams:
            self.set_season_teams({**self.values["season_teams"], **teams})
