"""Mod state, import/export, and override-pak generation.

The shipped paks are only ever read. Every active mod is a rebuilt .uasset held
in the user's app-data folder, and applying mods means writing a single small
override pak that UE4 resolves after the game's own patch pak. Restoring an
original is therefore just dropping the file from that pak - nothing to undo and
no 11 GB backup to keep.
"""

from __future__ import annotations

import csv
import hashlib
import io
import itertools
import json
import math
import os
import re
import shutil
import struct
import time
from dataclasses import dataclass, field, fields, replace
from pathlib import Path
from typing import Callable

from PIL import Image, ImageDraw

from . import (animations, appearance, audio, campaign, catalog, courts, courtstore, crossmoves,
               gameconfig, gamepath, material, mesh, meshbuild, plugins,
               meshexport, meshimport, meshindex, render3d, roster, rosteradd,
               progressfile, realplayer, restorepoints, savegame, sliders, teamorder, uasset,
               unlockpacks,
               upackage, upak)
from . import jersey as jersey_art
from . import tips as tips_mod


TEXTURE = "texture"
ROSTER = "roster"
AUDIO = "audio"
MESH = "mesh"
SLIDERS = "sliders"
# The roster list itself, rewritten whenever a player is added or removed.
ROSTER_LIST = "roster_list"
# A material instance belonging to an added player. Textures belonging to one
# keep the ordinary TEXTURE kind, so the Textures tab handles them unchanged.
MATERIAL = "material"
# A shipped config file (DefaultGame.ini) overridden in the mod pak. The camera
# and the match rules live there rather than in any .uasset.
CONFIG = "config"
# Campaign edits. Like the roster list and some sliders, they land in
# NBDefaultContent, which is why that one asset has a single rebuild path.
CAMPAIGN = "campaign"
TEAM_KIND = "team"

# Holds the roster, the XP awarded per match and the two character level
# thresholds.
DEFAULT_CONTENT_ASSET = rosteradd.DEFAULT_CONTENT_ASSET

# A material this big embeds a compiled shader map (~1 MB); without one it is
# about 10 KB. A full copy of such a material keeps the game from loading.
FULL_MATERIAL_BYTES = 200_000
LEVEL_2_KEY = "CharacterExperienceForLevel2"
LEVEL_3_KEY = "CharacterExperienceForLevel3"

# Cloned for everything a PG2 import does not supply. Hardaway stores every
# card, gameplay, bio and season field plus PlayerArchetype.
DEFAULT_PLAYER_ASSET = "NBAPlaygrounds/Content/Characters/Blueprints/Parameters/_Default.uasset"
PG2_DEFAULT_DONOR = "NBAPlaygrounds/Content/Characters/Blueprints/Parameters/003_Anfernee_Hardaway.uasset"

ROSTER_FORMAT = "nbapg-roster"
ROSTER_FORMAT_VERSION = 1


@dataclass
class ModRecord:
    asset: str
    source_image: str = ""     # what the user imported, for reference
    pixel_format: str = ""
    width: int = 0
    height: int = 0
    applied_at: float = 0.0
    kind: str = TEXTURE
    edits: dict = field(default_factory=dict)     # roster mods: field -> value
    identity: dict = field(default_factory=dict)  # roster mods: name/team/facts
    label: str = ""                               # roster mods: player name
    added: dict = field(default_factory=dict)     # set when the player is new
    # roster mods: action ("Dunk", ...) -> the player asset its array came from
    animations: dict = field(default_factory=dict)
    # roster mods: an imported look. "paths": slot -> soft path of the part worn,
    # "recipe": where it came from, enough to make it again.
    look: dict = field(default_factory=dict)

    @property
    def is_added(self) -> bool:
        """True for anything this app created that the game never shipped."""
        return bool(self.added)

    @property
    def is_added_player(self) -> bool:
        """A player this app put in the roster, rather than art serving one.

        The kind is the discriminator rather than the owner field, because a
        record recovered from its own file has no owner until it is matched
        back to its player - and until then it must still not be mistaken for
        a roster entry.
        """
        return self.is_added and self.kind == ROSTER

    @property
    def is_placeholder(self) -> bool:
        """What stays in the roster of a removed player the save still names."""
        return bool(self.added.get("removed"))

    @property
    def is_added_art(self) -> bool:
        """A texture or material that exists only to serve an added player."""
        return self.is_added and self.kind != ROSTER

    @property
    def applied_text(self) -> str:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(self.applied_at))

    @property
    def summary(self) -> str:
        if self.kind == ROSTER_LIST:
            return "roster list"
        if self.kind == AUDIO:
            rate = f"{self.width} Hz" if self.width else ""
            channels = {1: "mono", 2: "stereo"}.get(self.height, "")
            return " ".join(p for p in (self.pixel_format, rate, channels) if p)
        if self.kind == MESH:
            return f"{self.height:,} triangles, {self.width:,} vertices"
        if self.kind == ROSTER:
            parts = []
            if self.is_added:
                parts.append(f"added as {self.added.get('uid', 'a new player')}")
            if self.edits:
                parts.append(f"{len(self.edits)} attribute(s)")
            if self.identity:
                parts.append(f"{len(self.identity)} detail(s)")
            if self.animations:
                parts.append(f"{len(self.animations)} animation set(s)")
            if self.look:
                parts.append(f"wears {self.look.get('label') or 'an imported look'}")
            return ", ".join(parts) or "no changes"
        return f"{self.pixel_format} {self.width}x{self.height}"

    @property
    def change_count(self) -> int:
        return (len(self.edits) + len(self.identity) + len(self.animations)
                + (1 if self.look else 0) + (1 if self.is_added else 0))


# The idle second-player team grid: a flat picture of team tiles 01-10.
GREYED_PICKER = "NBAPlaygrounds/Content/UI/Textures/Disable_teams.uasset"
GREYED_COLUMNS = [(0, 142), (158, 300)]
GREYED_ROWS = [(0, 142), (159, 301), (318, 460), (476, 618), (635, 777)]


# Column headings a hand-written update sheet may use, mapped to field keys.
SHEET_ALIASES = {
    "name": "player", "player name": "player", "3pt": "PT3", "2pt": "PT2",
    "dunk": "DNK", "steal": "STL", "block": "BLK", "speed": "SPD", "stamina": "STM",
    "rebound": "RBD", "dnk": "DNK", "stl": "STL", "blk": "BLK", "spd": "SPD",
    "stm": "STM", "rbd": "RBD", "pt3": "PT3", "pt2": "PT2", "new_team": "team",
    "new team": "team", "current team": "current_team", "from_team": "current_team",
}


def _name_key(text: str) -> str:
    """"Shaquille O'Neal" and "shaquille oneal" compare equal; accents ignored."""
    import unicodedata
    plain = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode()
    return "".join(ch for ch in plain.lower() if ch.isalnum())


def _is_tile(img: Image.Image) -> bool:
    """A logo drawn on a solid square (opaque at the middle of each edge)."""
    w, h = img.size
    alpha = img.getchannel("A")
    edges = [(3, h // 2), (w - 4, h // 2), (w // 2, 3), (w // 2, h - 4)]
    return all(alpha.getpixel(p) > 200 for p in edges)


def _logo_canvas(shipped: Image.Image, art: Image.Image) -> Image.Image:
    """Place `art` centred on the shipped image's size.

    A tile keeps its backing colour and its rounded-corner outline, so the new
    logo sits in the same frame the menus expect; a free-standing logo gets a
    clear background.
    """
    w, h = shipped.size
    if not _is_tile(shipped):
        canvas = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        canvas.alpha_composite(art, ((w - art.width) // 2, (h - art.height) // 2))
        return canvas
    # Keep the shipped frame; cover what is inside it with the tile's own fill
    # colour, read from the bottom corners where team art rarely reaches.
    edge = shipped.getpixel((1, h // 2))
    inset = 1
    while inset < min(w, h) // 8 and sum(
            abs(a - b) for a, b in zip(shipped.getpixel((inset, h // 2))[:3], edge[:3])) < 60:
        inset += 1
    inset += 1
    patch = [shipped.getpixel((x, y))[:3]
             for cx in (round(w * 0.12), round(w * 0.88)) for x in range(cx - 3, cx + 4)
             for y in range(round(h * 0.88) - 3, round(h * 0.88) + 4)]
    fill = tuple(sum(px[c] for px in patch) // len(patch) for c in range(3))
    canvas = shipped.copy()
    ImageDraw.Draw(canvas).rounded_rectangle(
        (inset, inset, w - 1 - inset, h - 1 - inset), radius=max(6, w // 14), fill=fill + (255,))
    canvas.alpha_composite(art, ((w - art.width) // 2, (h - art.height) // 2))
    canvas.putalpha(shipped.getchannel("A"))
    return canvas


class ModManagerError(RuntimeError):
    pass


class MissingAsset(ModManagerError, KeyError):
    """An asset the paks do not have. A KeyError too, as an archive raises."""
    __str__ = Exception.__str__




def _pg2_chest(details: dict) -> str:
    """The home jersey material path a PG2 Parameters blueprint names."""
    return _pg2_chest_path(details.get("DefaultOutfitChestMaterial"))


def _pg2_chest_path(value) -> str:
    return str(value.get("HomeMaterialInstanceAP", "")) if isinstance(value, dict) else ""


# Team codes in PG2 kit names -> PG1 team blueprints.
KIT_TEAMS = {
    "ATL": "AtlantaHawks", "BOS": "BostonCeltics", "BRK": "BrooklynNets",
    "NJN": "BrooklynNets", "CHO": "CharlotteHornets", "CHA": "CharlotteHornets",
    "CHI": "ChicagoBulls", "CLE": "ClevelandCavaliers", "DAL": "DallasMavericks",
    "DEN": "DenverNuggets", "DET": "DetroitPistons", "GSW": "GoldenStateWarriors",
    "HOU": "HoustonRockets", "IND": "IndianaPacers", "LAC": "LosAngelesClippers",
    "LAL": "LosAngelesLakers", "MEM": "MemphisGrizzlies", "MIA": "MiamiHeat",
    "MIL": "MilwaukeeBucks", "MIN": "MinnesotaTimberwolves", "NOP": "NewOrleansPelicans",
    "NYK": "NewYorkKnicks", "OKC": "OklahomaCityThunder", "ORL": "OrlandoMagic",
    "PHI": "Philadelphia76ers", "PHO": "PhoenixSuns", "PHX": "PhoenixSuns",
    "POR": "PortlandTrailBlazers", "SAC": "SacramentoKings", "SAS": "SanAntonioSpurs",
    "SEA": "SeattleSuperSonics", "TOR": "TorontoRaptors", "UTA": "UtahJazz",
    "WAS": "WashingtonWizards",
}


def _pg2_kit(material_path: str) -> str:
    """'CHI_1992' out of '..._CHI_1992_Shirt_Assoc...', or ''."""
    m = re.search(r"_([A-Z]{3}_\d{4})_", material_path or "")
    return m.group(1) if m else ""


class ModManager:
    def __init__(self, game_root: str | os.PathLike, pak_name: str | None = None,
                 save_path: str | os.PathLike | None = None, staging: bool = False):
        """`pak_name` overrides the override-pak file name.

        The mod store can be redirected with LOCALAPPDATA, but the pak itself
        lives in the game folder, so tests need this too in order to leave a
        real install's mods completely alone.
        """
        root = gamepath.normalise_game_root(game_root)
        if root is None:
            raise ModManagerError(f"{game_root} is not an NBA Playgrounds install")
        self._pak_name = pak_name or os.environ.get("NBAPG_MOD_PAK_NAME") or None
        self.game_root = root
        self.pak_paths = gamepath.pak_files(root)
        self.archive = upak.PakArchive(self.pak_paths)

        self._letterer = None               # the jersey creator's, once it is used
        self.data_dir = gamepath.app_data_dir()
        self.files_dir = self.data_dir / "mods" / "files"
        self.sources_dir = self.data_dir / "mods" / "sources"
        self.queue_dir = self.data_dir / "mods" / "queue"
        self.backups_dir = self.data_dir / "mods" / "backups"
        # An added player has no shipped original to compare against, so the
        # clone it started life as is kept here and stands in for one.
        self.added_dir = self.data_dir / "mods" / "added"
        self.save_backups_dir = self.data_dir / "savegames"
        for folder in (self.files_dir, self.sources_dir, self.queue_dir,
                       self.backups_dir, self.added_dir, self.save_backups_dir):
            folder.mkdir(parents=True, exist_ok=True)

        self._mods: dict[str, ModRecord] = {}
        self._players: list[roster.PlayerEntry] | None = None
        self._roster_cache: dict[str, tuple] = {}
        self._teams: list[str] | None = None
        self._sounds: list[audio.SoundEntry] | None = None
        self._queue: dict[str, dict] = {}
        self._languages: dict[str, str] = {}
        self._key_map: dict[str, str] | None = None
        self._lowercase_assets: dict[str, str] | None = None
        self._mesh_cache: tuple[tuple[str, bool], mesh.MeshAsset] | None = None
        self._anim_index: dict[str, list[str]] | None = None
        self._move_cache: dict | None = None
        self._courts: dict[str, frozenset[str]] | None = None
        self._thumbs: dict | None = None
        self._card_ui: tuple | None = None
        self._save: savegame.SaveFile | None = None
        self._sliders: dict[str, float] = {}
        self._campaign: dict[str, dict] = {}
        self._tips: dict[int, str] = {}
        self._team_order: dict[str, list[str]] = {}    # team -> player file names
        self._shipped_list: list[str] | None = None
        self._order_stale = False       # a player changed since the list was built
        self._moves = crossmoves.MoveSet()
        self._game_moves: crossmoves.Game | None = None
        self._family: dict[str, list[str]] | None = None
        self._slider_preset = ""
        self._slider_tournaments = False
        self._slider_presets: dict[str, dict[str, float]] | None = None
        # An explicit save file wins; otherwise use whichever one the user
        # last chose, and fall back to the game's own when there is none.
        self._save_path: Path | None = (
            Path(save_path).resolve() if save_path else gamepath.remembered_save_path())
        self._level_xp: tuple[int, int, int] | None = None
        self.state_ok = True
        self.state_was_broken = False
        self.state_error = ""
        self.recovered: list[str] = []
        self.startup_notes: list[str] = []
        # Staging: edits change the mod store and staged copies of Game.ini and
        # the save; nothing reaches the game until `commit()`. Off for scripts
        # and tests, on in the app.
        self.staging = staging
        self.staged_dir = self.data_dir / "staged"
        self.pending: set[str] = set()
        self.saved_pos = 0
        self.saved_files: dict[str, str] | None = None   # what the last Save wrote
        self.history = None
        if staging:
            self.staged_dir.mkdir(parents=True, exist_ok=True)
            self._load_pending()
        self._load_state()
        self._load_audio_state()
        self._load_slider_state()
        self._load_campaign_state()
        self._load_tips_state()
        self._load_order_state()
        self._load_moves()
        self.courts = courtstore.CourtStore(1, self.data_dir / "mods" / "courts",
                                            self.data_dir / "court_builds")
        self._reconcile()
        self.restore_points = restorepoints.RestorePoints(
            self.data_dir / "restore_points", self.data_dir / "mods",
            gameconfig.user_config_path(), lambda: self.configured_save_path)
        if staging:
            self.history = restorepoints.EditHistory(
                self.data_dir / "history", self.data_dir / "mods",
                self.config_target(), lambda: self._staged_save_path)
            self._adopt_config()
            if self.history.capture("Opened the app"):
                if len(self.history.entries) > 1:
                    # The store moved outside the app, or an unsaved session
                    # was left behind: treat that as unsaved.
                    self.pending |= self._parts_not_saved()
                else:
                    self._mark_saved()
                self._save_pending()
        else:
            self.checkpoint("State when the app started")

    # ------------------------------------------------------------ staging

    @property
    def _staged_save_path(self) -> Path:
        return self.staged_dir / "save.sav"

    @property
    def _staged_config_path(self) -> Path:
        return self.staged_dir / "Game.ini"

    def config_target(self) -> Path:
        """Where rules and camera are written: the staged copy while staging."""
        real = gameconfig.user_config_path()
        if not self.staging:
            return real
        staged = self._staged_config_path
        if "config" in self.pending and staged.exists():
            return staged
        # No rule waits for Save, so the real file is the right one: the game
        # or the user may have changed it since the copy was made.
        data = real.read_bytes() if real.is_file() else b""
        if not staged.exists() or staged.read_bytes() != data:
            staged.parent.mkdir(parents=True, exist_ok=True)
            staged.write_bytes(data)
            self._adopt_config()
        return staged

    def _adopt_config(self) -> None:
        """Take a Game.ini changed outside the app into the undo list.

        It is not an edit made here, so undoing one must not put the older
        file back.
        """
        if self.history is None or "config" in self.pending \
                or not 0 <= self.history.pos < len(self.history.entries):
            return
        now = self.history.points._put(self._staged_config_path)
        key = restorepoints.CONFIG
        was = self.history.entries[self.history.pos]["files"].get(key)
        if was == now:
            return
        for files in [e["files"] for e in self.history.entries] + [self.saved_files or {}]:
            if files.get(key) == was:
                files[key] = now
        self.history._save()
        self._save_pending()

    def _mark_saved(self) -> None:
        """What is staged now is what the game has."""
        self.saved_pos = self.history.pos if self.history else 0
        self.saved_files = self.history.points.snapshot() if self.history else None

    def _parts_not_saved(self) -> set[str]:
        """The parts that differ from the last Save.

        Only these may be written: the staged save is a copy from the last
        time it was edited, so writing it without need undoes later play.
        """
        entries = self.history.entries
        saved = self.saved_files
        if saved is None:                       # stored by an older version
            if not 0 <= self.saved_pos < len(entries):
                return {"pak"}
            saved = entries[self.saved_pos]["files"]
        now = entries[self.history.pos]["files"]
        names = {restorepoints.CONFIG: "config", restorepoints.SAVE: "save"}
        return {names.get(k, "pak") for k in set(now) | set(saved) if now.get(k) != saved.get(k)}

    def _load_pending(self) -> None:
        try:
            blob = json.loads((self.staged_dir / "pending.json").read_text(encoding="utf-8"))
            self.pending = set(blob.get("pending", []))
            self.saved_pos = int(blob.get("saved_pos", 0))
            self.saved_files = blob.get("saved_files")
        except (OSError, ValueError):
            self.pending, self.saved_pos = set(), 0

    def _save_pending(self) -> None:
        if not self.staging:
            return
        path = self.staged_dir / "pending.json"
        path.write_text(json.dumps({"pending": sorted(self.pending),
                                    "saved_pos": self.saved_pos,
                                    "saved_files": self.saved_files}), encoding="utf-8")

    @property
    def unsaved(self) -> bool:
        return bool(self.pending)

    def _stage(self, part: str) -> None:
        self.pending.add(part)
        self._save_pending()

    def commit(self) -> list[str]:
        """Write everything staged to the game: the pak, Game.ini and the save."""
        if not self.staging:
            return []
        done = []
        if "pak" in self.pending:
            self._write_mod_pak()
            done.append("mod pak")
        if "config" in self.pending:
            staged, real = self._staged_config_path, gameconfig.user_config_path()
            if staged.is_file():
                data = staged.read_bytes()
                if data.strip() or real.is_file():
                    real.parent.mkdir(parents=True, exist_ok=True)
                    tmp = real.with_suffix(".ini.tmp")
                    tmp.write_bytes(data)
                    os.replace(tmp, real)
                    done.append("Game.ini")
        if "save" in self.pending and self._staged_save_path.is_file():
            target = self.configured_save_path
            if target is not None:
                if target.is_file():
                    savegame.backup(target, self.save_backups_dir)
                target.parent.mkdir(parents=True, exist_ok=True)
                tmp = target.with_suffix(target.suffix + ".tmp")
                shutil.copyfile(self._staged_save_path, tmp)
                os.replace(tmp, target)
                done.append("save file")
        self.pending.clear()
        self._mark_saved()
        self._save_pending()
        self.checkpoint("Saved: " + (", ".join(done) or "no changes"))
        return done

    def discard(self) -> None:
        """Throw the staged edits away: back to the last Save. Reopen afterwards."""
        if not self.staging or self.history is None:
            return
        if 0 <= self.saved_pos < len(self.history.entries):
            # Puts the store and the staged copies back as they were at Save.
            self.history._go(self.saved_pos)
            # Discarded edits are gone for good, not waiting behind Redo.
            del self.history.entries[self.saved_pos + 1:]
            self.history._save()
        self.pending.clear()
        self._save_pending()

    def _after_history_move(self) -> None:
        self.pending = self._parts_not_saved()
        self._save_pending()

    def undo(self) -> str:
        """Undo the last staged edit. Reopen the manager afterwards."""
        if not self.staging or not self.history.can_undo():
            return ""
        label = self.history.undo()
        self._after_history_move()
        return label

    def redo(self) -> str:
        if not self.staging or not self.history.can_redo():
            return ""
        label = self.history.redo()
        self._after_history_move()
        return label

    def go_back_to(self, point_id: str, include_save: bool = True, force: bool = False):
        """Put everything back as it was at a restore point, then rebuild the pak.

        The current state is captured first, so going back can itself be
        undone. This manager is stale afterwards: the caller must reopen it.
        An added player the save has already seen but the point has not stays
        behind as a hidden placeholder (unless `force`): without one the game
        crashes at the title screen.
        """
        point = next((p for p in self.restore_points.list() if p.id == point_id), None)
        if point is None:
            raise ModManagerError(f"no restore point {point_id}")
        keep = [] if force else self.dropped_played_players(
            point.files, self.restore_points, include_save)
        self.checkpoint("Before going back to an earlier point")
        self.restore_points.restore(point_id, include_save)
        self.restore_points.capture(f"Went back to {point.when}")
        self._after_snapshot_load(f"Went back to {point.when}", keep)
        return point

    def _after_snapshot_load(self, label: str, keep: list[dict] = ()) -> None:
        """The store, Game.ini and maybe the save were replaced: rebuild and re-sync.

        `keep` lists the dropped players who need a placeholder.
        """
        fresh = ModManager(self.game_root, self._pak_name, self._save_path)
        try:
            for player in keep:
                fresh._put_placeholder(player["asset"], player["added"], player["label"])
            if keep:
                fresh._sync_roster_list()
                fresh._save_state()
            fresh.rebuild_mod_pak()
        finally:
            fresh.close()
        if self.staging:
            # What was just loaded is now what the game has: start the staged
            # copies and the unsaved marker afresh from it.
            for path in (self._staged_save_path, self._staged_config_path):
                path.unlink(missing_ok=True)
            self.history.points.config_path = self.config_target()
            self.history.capture(label)
            self.pending.clear()
            self._mark_saved()
            self._save_pending()

    # ------------------------------------------------- played-player guard

    @staticmethod
    def _added_in_state(blob: bytes) -> dict[str, dict]:
        """{uid: record} for the added players a mods.json lists."""
        try:
            records = json.loads(blob.decode("utf-8")).get("mods", [])
        except (ValueError, UnicodeDecodeError):
            return {}
        out = {}
        for r in records:
            added = r.get("added") or {}
            if r.get("kind") == ROSTER and added.get("uid"):
                out[added["uid"]] = r
        return out

    def dropped_played_players(self, files: dict[str, str], store: "restorepoints.RestorePoints",
                               include_save: bool) -> list[dict]:
        """Records of added players a snapshot lacks although the save names them."""
        current_state = self.data_dir / "mods" / "mods.json"
        now = self._added_in_state(current_state.read_bytes()) \
            if current_state.is_file() else {}
        key = f"{restorepoints.STORE}/mods.json"
        target = self._added_in_state(store.blob(files[key])) if key in files else {}
        dropped = {uid: r for uid, r in now.items() if uid not in target}
        if not dropped:
            return []
        try:
            if include_save and restorepoints.SAVE in files:
                save = savegame.SaveFile(store.blob(files[restorepoints.SAVE]))
            else:
                save = self.save_game()
        except Exception:
            return list(dropped.values())       # not readable: keep them all
        return [r for uid, r in dropped.items() if save.names_player(uid)]

    def _save_may_name(self, uid: str) -> bool:
        """False when there is no save, or a readable one does not mention the player."""
        if not self.has_save_game():
            return False
        try:
            return self.save_game().names_player(uid)
        except Exception:
            return True

    def _put_placeholder(self, asset: str, added: dict, label: str) -> None:
        """Leave a hidden, teamless player with the same UID in this slot."""
        donors = [d for d in (added.get("donor"), PG2_DEFAULT_DONOR) if d in self.archive]
        for donor in dict.fromkeys(donors):
            try:
                data = rosteradd.placeholder(self.archive.read(donor), donor, asset)
                break
            except (ValueError, roster.RosterEditError):
                continue                        # stores too little to stand alone
        else:
            raise ModManagerError(f"no placeholder could be made for {label}")
        self._added_base_file(asset).write_bytes(data)
        self._mod_file(asset).write_bytes(data)
        kept = {k: added[k] for k in ("uid", "index", "first_name", "last_name") if k in added}
        self._mods[asset] = ModRecord(
            asset=asset, applied_at=time.time(), kind=ROSTER,
            label=label.removesuffix(" (removed)") + " (removed)",
            added={**kept, "donor": donor, "removed": True})
        self._invalidate_roster(asset)

    # ------------------------------------------------------------- profiles

    @property
    def profiles(self) -> "restorepoints.Profiles":
        if getattr(self, "_profiles", None) is None:
            self._profiles = restorepoints.Profiles(
                self.data_dir / "profiles", self.data_dir / "mods",
                gameconfig.user_config_path(), lambda: self.configured_save_path)
        return self._profiles

    def save_profile(self, name: str, include_save: bool = False) -> None:
        """Store what the game has now (the last Save) under a name."""
        if self.staging and self.pending:
            raise ModManagerError("Save or discard your changes first.")
        self.profiles.save(name, include_save)

    def switch_profile(self, name: str, force: bool = False) -> None:
        """Make a profile the game's setup. The current one is updated first."""
        if self.staging and self.pending:
            raise ModManagerError("Save or discard your changes first.")
        profile = self.profiles.get(name)
        keep = [] if force else self.dropped_played_players(
            profile["files"], self.profiles.points, profile["include_save"])
        active = self.profiles.active()
        if active and active != name:
            self.profiles.save(active, self.profiles.get(active)["include_save"])
        self.checkpoint(f"Before switching to profile {name}")
        self.profiles.load(name)
        self.checkpoint(f"Switched to profile {name}")
        self._after_snapshot_load(f"Switched to profile {name}", keep)

    # ------------------------------------------------------- progress files

    def progress_summary(self, data: bytes | None = None) -> dict:
        """What a save holds, in a few numbers. Without `data`, the live save."""
        path = self.save_path
        if data is None and path is None:
            return {}
        save = savegame.SaveFile(path.read_bytes() if data is None else data)
        gold = self.level_thresholds()[-1]
        return {"players": len(save),
                "gold players": sum(xp >= gold for xp in save.experience_map().values()),
                "tournaments finished": sum(bool(t.get("Finished"))
                                            for t in save.tournament_progress())}

    def export_progress(self, path: str | os.PathLike) -> progressfile.ProgressFile:
        """The save, the mods and Game.ini in one file to keep elsewhere."""
        if self.staging and self.pending:
            raise ModManagerError("Save or discard your changes first.")
        return progressfile.write(path, progressfile.PG1, self.restore_points, self.data_dir,
                                  self.progress_summary())

    def import_progress(self, pack: progressfile.ProgressFile, with_mods: bool = True):
        """Put a progress file's save (and mods) in the game. Reopen afterwards."""
        progressfile.expect(pack, progressfile.PG1)
        if self.staging and self.pending:
            raise ModManagerError("Save or discard your changes first.")
        if gamepath.game_running():
            raise ModManagerError("Close NBA Playgrounds first.")
        save = savegame.SaveFile(pack.save)             # raises SaveError if unreadable
        if not with_mods:
            known = {p.uid for p in self.players()} | {
                r.added.get("uid") for r in self._mods.values() if r.added}
            lost = [c.name or c.character_id for c in save.characters
                    if c.character_id not in known]
            if lost:
                raise ModManagerError(
                    f"This save has added players the game does not have now "
                    f"({', '.join(lost[:5])}{', ...' if len(lost) > 5 else ''}), and would crash "
                    "on them. Import it together with its mods.")
        if self.save_path is not None:
            savegame.backup(self.save_path, self.save_backups_dir)
        self.checkpoint("Before importing progress")
        point = progressfile.add_point(pack, self.restore_points, self.data_dir, with_mods)
        self.go_back_to(point.id, include_save=True)
        self._save = None

    def describe_points(self, limit: int = 40) -> list[tuple]:
        """(point, summary of what changed since the point before it)."""
        points = self.restore_points.list()[:limit + 1]
        out = []
        for i, point in enumerate(points[:limit]):
            before = points[i + 1].files if i + 1 < len(points) else {}
            changed = sorted(k for k in set(point.files) | set(before)
                             if point.files.get(k) != before.get(k))
            names = []
            for key in changed:
                if key == restorepoints.SAVE:
                    names.append("save file")
                elif key == restorepoints.CONFIG:
                    names.append("Game.ini")
                elif key.startswith("store/files/") or key.startswith("store/added/"):
                    names.append(key.rsplit("/", 1)[-1].removesuffix(".uasset"))
            summary = ", ".join(dict.fromkeys(names)) if before else "first point"
            out.append((point, summary or "mod settings"))
        return out

    def checkpoint(self, label: str):
        """Take a restore point; never lets a snapshot failure break a write."""
        if (os.environ.get("NBAPG_NO_RESTORE_POINTS")
                or getattr(self, "restore_points", None) is None):
            return None             # still inside __init__ (startup repair)
        try:
            return self.restore_points.capture(label)
        except OSError:
            return None

    # ------------------------------------------------------- startup repair

    def _set_pak_aside(self) -> Path:
        """Move the override pak out of the game folder, into the app's data."""
        folder = self.data_dir / "orphaned_paks"
        folder.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        kept = folder / f"{stamp}_{self.mod_pak_path.name}"
        n = 1
        while kept.exists():
            n += 1
            kept = folder / f"{stamp}-{n}_{self.mod_pak_path.name}"
        shutil.copy2(self.mod_pak_path, kept)
        self.mod_pak_path.unlink()
        return kept

    def _reconcile(self) -> None:
        """Make the mod list, the stored files and the override pak agree.

        Three things can drift apart between runs: the list of mods, the built
        files behind them, and the pak the game actually reads. Recovering here
        means a mod never silently stops working just because one of them was
        lost - which otherwise looks exactly like the game ignoring the mod.
        """
        recovered = self.recover_orphaned_mods()
        if recovered:
            self.startup_notes.append(
                f"Recovered {len(recovered)} mod(s) whose entry in the mod list had "
                "been lost.")

        healed = self._heal_cloned_materials()
        if healed:
            self.startup_notes.append(
                f"Repaired {healed} material(s) of added players that kept matches "
                "from loading.")
        healed = self._heal_cloned_textures()
        if healed:
            self.startup_notes.append(
                f"Repaired {healed} copied texture(s) the game could show in the "
                "wrong colours.")

        if self.staging and "pak" in self.pending:
            # The app closed without saving or discarding. The pak still holds
            # the last Save and the store is ahead of it on purpose, so neither
            # rebuild it nor treat it as an orphan. The Save bar already says so.
            pass
        elif self._has_mods:
            ok, why = self.verify_mod_pak()
            if not ok:
                # Everything in the store was saved, so this is a repair and
                # not an edit: write it even while staging.
                try:
                    self._write_mod_pak()
                    self.startup_notes.append(f"Rebuilt the override pak ({why}).")
                except (OSError, ModManagerError) as exc:   # the game holds it open
                    self.rebuild_mod_pak()
                    self.startup_notes.append(
                        f"The override pak needs rebuilding ({why}) but could not be "
                        f"written: {exc}. Close the game and press Save.")
        elif self.mod_pak_path.exists() and self.state_ok:
            # Nothing is installed and the list was read cleanly, so a pak here
            # is left over from an interrupted write - or this store is a new
            # or emptied one and the pak holds somebody's mods. The two look
            # the same from here, so it is moved aside, never deleted.
            try:
                kept = self._set_pak_aside()
                self.startup_notes.append(
                    f"Removed an override pak with no mods behind it; kept a copy at {kept}.")
            except OSError as exc:
                self.startup_notes.append(
                    f"Found an override pak with no mods behind it, and left it alone ({exc}).")
        elif self.mod_pak_path.exists():
            self.startup_notes.append(
                "The mod list could not be read, so the existing override pak has "
                "been left alone.")

    def _asset_by_key(self) -> dict[str, str]:
        if self._key_map is None:
            self._key_map = {self._key(name): name for name in self.archive.names()}
        return self._key_map

    def recover_orphaned_mods(self) -> list[str]:
        """Re-adopt built mod files that no longer have an entry in the list.

        The file name is `<hash of the asset path>_<asset name>`, so the asset
        each orphan belongs to can be recovered by hashing every asset in the
        game and matching. Its kind is worked out by parsing the file.
        """
        try:
            known = {self._key(a) for a in self._mods}
            orphans = [p for p in (*self.files_dir.glob("*.uasset"),
                                   *self.files_dir.glob("*.ini"))
                       if p.stem not in known]
        except OSError:
            return []
        if not orphans:
            return []

        by_key = self._asset_by_key()
        adopted: list[str] = []
        for path in orphans:
            try:
                data = path.read_bytes()
            except OSError:
                continue
            asset = by_key.get(path.stem)
            if asset is None:
                # Not an asset the game ships, so it can only be a player this
                # app added. A parameters package names its own class, so the
                # file itself says which asset it is.
                asset = (rosteradd.own_asset_of(data)
                         or appearance.own_asset_of(data))
                if not asset or self._key(asset) != path.stem:
                    continue
            if asset in self._mods:
                continue
            record = self._describe_stored_mod(asset, data, path)
            if record is None:
                continue
            self._mods[asset] = record
            adopted.append(asset)

        if adopted:
            self._relink_added_assets()
            if any(self._mods[a].is_added_player for a in adopted):
                self._sync_roster_list()
            self._save_state()
            self._invalidate_roster()
            self._sounds = None
            self.recovered.extend(adopted)
        return adopted

    def _relink_added_assets(self) -> None:
        """Match recovered textures and materials back to the player they serve.

        Nothing inside a texture records who it belongs to, but an added
        player's art is named after them, so the owner can be recovered from
        the file name rather than kept in a second state file that could
        disagree with this one.
        """
        players = {a: m for a, m in self._mods.items() if m.is_added_player}
        if not players:
            return
        stems = sorted(
            ((a.rsplit("/", 1)[-1].removesuffix(".uasset"), a) for a in players),
            key=lambda pair: -len(pair[0]))
        for asset, record in self._mods.items():
            if not record.is_added_art or record.added.get("owner"):
                continue
            name = asset.rsplit("/", 1)[-1].removesuffix(".uasset")
            for stem, owner in stems:
                if stem in name:
                    record.added["owner"] = owner
                    break

    def _describe_stored_mod(self, asset: str, data: bytes,
                             path: Path) -> ModRecord | None:
        """Work out what kind of mod a stored file is, by parsing it."""
        applied_at = path.stat().st_mtime if path.exists() else time.time()
        label = asset.rsplit("/", 1)[-1].removesuffix(".uasset")

        if asset.lower().endswith(".ini"):
            return ModRecord(asset=asset, applied_at=applied_at, kind=CONFIG,
                             label=asset.rsplit("/", 1)[-1])

        # Slider mods are recognised by which asset they replace: an AI config
        # or one of the four gameplay assets is never modded for any other
        # reason, and parsing tells the kinds apart no better than the path.
        if sliders.is_slider_asset(asset):
            return ModRecord(asset=asset, applied_at=applied_at, kind=SLIDERS,
                             label=label, pixel_format=self._slider_preset)

        clip = audio.parse_soundwave(data, asset)
        if clip is not None:
            queued = self._queue.get(asset) or {}
            return ModRecord(asset=asset, applied_at=applied_at, kind=AUDIO,
                             label=queued.get("source_name", label),
                             width=clip.sample_rate, height=clip.channels,
                             pixel_format=audio.format_duration(clip.duration))

        if asset == DEFAULT_CONTENT_ASSET:
            # Only ever modded to carry an added player, and rebuilt from the
            # original on the next sync anyway.
            return ModRecord(asset=asset, applied_at=applied_at, kind=ROSTER_LIST,
                             label=label)

        player = roster.parse_player(data, asset)
        if player is not None:
            if asset not in self.archive:
                # A player this app added, recovered from its own file. The
                # donor it came from is not recorded anywhere in the package, so
                # the file stands in as its own baseline.
                base = self._added_base_file(asset)
                if not base.is_file():
                    try:
                        base.write_bytes(data)
                    except OSError:
                        pass
                index = player.get(roster.CHARACTER_INDEX)
                first, last = roster.split_name(player.get(roster.FULL_NAME) or "")
                return ModRecord(
                    asset=asset, applied_at=applied_at, kind=ROSTER,
                    label=player.get(roster.FULL_NAME) or label,
                    added={"donor": "", "index": index if index is not None else -1,
                           "uid": player.get(roster.UID) or "",
                           "first_name": first, "last_name": last,
                           "short_name": player.get(roster.SHORT_NAME) or "",
                           "team": player.team()})
            edits, identity = self._diff_against_original(asset, player)
            return ModRecord(asset=asset, applied_at=applied_at, kind=ROSTER,
                             edits=edits, identity=identity,
                             label=player.get(roster.FULL_NAME) or label)

        # An asset the game never shipped can only belong to an added player.
        # Its owner is worked out once every orphan has been adopted.
        owned = {"owner": "", "part": ""} if asset not in self.archive else {}
        if owned and not self._added_base_file(asset).is_file():
            try:
                self._added_base_file(asset).write_bytes(data)
            except OSError:
                pass

        try:
            texture = uasset.parse_texture(data)
        except Exception:
            texture = None
        if texture is not None:
            return ModRecord(asset=asset, applied_at=applied_at, kind=TEXTURE,
                             pixel_format=texture.pixel_format,
                             width=texture.top_width, height=texture.top_height,
                             added=owned, label=label if owned else "")
        if owned:
            # An added player's own head mesh (a PG2 import) is a mesh.
            try:
                model = mesh.parse_mesh(data, asset)
            except Exception:
                model = None
            if model is not None:
                return ModRecord(asset=asset, applied_at=applied_at, kind=MESH,
                                 label=label, pixel_format=model.kind,
                                 width=model.vertex_count, height=model.triangle_count,
                                 added=owned)
            # A material instance: not a texture, not a mesh, and only here
            # because an added player needed its own copy of one.
            return ModRecord(asset=asset, applied_at=applied_at, kind=MATERIAL,
                             label=label, added=owned)

        try:
            model = mesh.parse_mesh(data, asset)
        except Exception:
            model = None
        if model is not None:
            return ModRecord(asset=asset, applied_at=applied_at, kind=MESH,
                             label=label, pixel_format=model.kind,
                             width=model.vertex_count, height=model.triangle_count)
        return None

    def _diff_against_original(self, asset: str, player) -> tuple[dict, dict]:
        """Rebuild a roster record's change list by comparing with the original."""
        edits: dict = {}
        identity: dict = {}
        try:
            original = roster.parse_player(self.read_original(asset), asset)
        except Exception:
            return edits, identity
        if original is None:
            return edits, identity
        for key, spec in roster.ALL_FIELDS.items():
            new = player.by_name.get(key)
            old = original.by_name.get(key)
            if new is None or old is None:
                continue
            new_value = roster.read_value(player.blob, new, player.names)
            old_value = roster.read_value(original.blob, old, original.names)
            if not roster.same_value(spec.kind, new_value, old_value):
                edits[key] = (int(new_value) if spec.kind == "int" else float(new_value))
        for label, getter in (
                ("short_name", lambda p: p.get(roster.SHORT_NAME) or ""),
                ("team", lambda p: p.team()),
                ("facts", lambda p: p.text_of("Facts")),
                ("did_you_know", lambda p: p.text_of("DidYouKnow"))):
            try:
                if getter(player) != getter(original):
                    identity[label] = getter(player)
            except Exception:
                pass
        try:
            new_first, new_last = roster.split_name(player.get(roster.FULL_NAME) or "")
            old_first, old_last = roster.split_name(original.get(roster.FULL_NAME) or "")
            if new_first != old_first:
                identity["first_name"] = new_first
            if new_last != old_last:
                identity["last_name"] = new_last
        except Exception:
            pass
        return edits, identity

    # ---------------------------------------------------------------- state

    @property
    def _state_path(self) -> Path:
        return self.data_dir / "mods" / "mods.json"

    def _load_state(self) -> None:
        """Read the mod list.

        An unreadable or partly unreadable list must never be mistaken for "no
        mods are installed" - that would delete the override pak and silently
        throw away work. `state_ok` records whether the file was understood in
        full, and everything destructive is gated on it.
        """
        self.state_ok = True
        self.state_error = ""
        if not self._state_path.exists():
            return
        try:
            blob = json.loads(self._state_path.read_text(encoding="utf-8"))
            rows = blob["mods"]
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self.state_ok = False
            self.state_was_broken = True
            self.state_error = str(exc)
            # Keep the unreadable file so nothing overwrites it before it can
            # be looked at, and carry on with recovery from the stored files.
            self._preserve_broken_state()
            self.startup_notes.append(
                "The mod list could not be read, so a copy was kept as "
                "mods.broken.json and the mods were rebuilt from their files.")
            return

        known = {f.name for f in fields(ModRecord)}
        for row in rows:
            if not isinstance(row, dict) or "asset" not in row:
                self.state_ok = False
                continue
            # Tolerate fields added or removed by another version rather than
            # discarding the record, which would orphan its file.
            clean = {k: v for k, v in row.items() if k in known}
            clean.setdefault("kind", TEXTURE)    # records written before roster mods
            try:
                record = ModRecord(**clean)
            except TypeError as exc:
                self.state_ok = False
                self.state_was_broken = True
                self.state_error = str(exc)
                continue
            if self._mod_file(record.asset).is_file():
                self._mods[record.asset] = record
            else:
                # The built file is gone, so this mod cannot be applied.
                self.state_error = self.state_error or "a mod's stored file was missing"

    def _preserve_broken_state(self) -> None:
        backup = self._state_path.with_suffix(".broken.json")
        try:
            if self._state_path.exists() and not backup.exists():
                shutil.copy2(self._state_path, backup)
        except OSError:
            pass

    def _save_state(self) -> None:
        blob = {"mods": [vars(m) for m in self._mods.values()]}
        tmp = self._state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(blob, indent=2), encoding="utf-8")
        os.replace(tmp, self._state_path)
        # Once a good list has been written the file is trustworthy again.
        self.state_ok = True

    def _key(self, asset: str) -> str:
        digest = hashlib.sha1(asset.encode("utf-8")).hexdigest()[:16]
        stem = asset.rsplit("/", 1)[-1].removesuffix(".uasset")[:48]
        return f"{digest}_{stem}"

    def _mod_file(self, asset: str) -> Path:
        # Config mods keep their own extension: the recovery pass tells a
        # stored mod's kind from its file, and a .ini is not a package.
        suffix = ".ini" if asset.lower().endswith(".ini") else ".uasset"
        return self.files_dir / f"{self._key(asset)}{suffix}"

    def _source_file(self, asset: str, suffix: str = ".png") -> Path:
        return self.sources_dir / f"{self._key(asset)}{suffix}"

    # -------------------------------------------------------------- queries

    def textures(self, progress=None, force: bool = False) -> list[catalog.TextureEntry]:
        """Every texture in the game, plus the ones added players own.

        An added player's art is the whole point of adding them, so it is
        listed with everything else rather than being invisible to the tab that
        exists to repaint textures.
        """
        found = list(catalog.get_index(self.pak_paths, self.archive, progress, force))
        found.extend(self.added_texture_entries())
        found.sort(key=lambda t: t.name.lower())
        return found

    def added_texture_entries(self) -> list[catalog.TextureEntry]:
        """Catalogue rows for textures that exist only because of an added player."""
        rows: list[catalog.TextureEntry] = []
        for asset, record in self._mods.items():
            if record.kind != TEXTURE or not record.is_added_art:
                continue
            try:
                data = self.read_effective(asset)
                peeked = uasset.peek_texture(data)
            except Exception:
                peeked = None
            if peeked is None:
                continue
            pixel_format, width, height = peeked
            folder, _, filename = asset.rpartition("/")
            rows.append(catalog.TextureEntry(
                asset=asset, name=filename.removesuffix(".uasset"), folder=folder,
                category="Added Players", pixel_format=pixel_format,
                width=width, height=height, size=len(data)))
        return rows

    def is_modded(self, asset: str) -> bool:
        return asset in self._mods

    def mod_record(self, asset: str) -> ModRecord | None:
        return self._mods.get(asset)

    @property
    def mod_count(self) -> int:
        return len(self._mods)

    @property
    def texture_mod_count(self) -> int:
        return sum(1 for m in self._mods.values() if m.kind == TEXTURE)

    @property
    def mesh_mod_count(self) -> int:
        return sum(1 for m in self._mods.values() if m.kind == MESH)

    @property
    def roster_mod_count(self) -> int:
        return sum(1 for m in self._mods.values() if m.kind == ROSTER)

    def modded_assets(self) -> list[str]:
        return list(self._mods)

    @property
    def mod_pak_path(self) -> Path:
        if self._pak_name:
            return gamepath.mod_pak_path(self.game_root).with_name(self._pak_name)
        return gamepath.mod_pak_path(self.game_root)

    def read_original(self, asset: str) -> bytes:
        """The unmodded asset - or, for an added player, the clone it began as.

        Nothing outside this method needs to know that an added player has no
        shipped version, so every diff, revert and inheritance walk keeps
        working on players the game never had.
        """
        base = self._added_base(asset)
        if base is not None:
            return base
        if asset not in self.archive:
            raise MissingAsset(f"{asset} is not in the game paks")
        return self.archive.read(asset)

    def _added_base_file(self, asset: str) -> Path:
        return self.added_dir / f"{self._key(asset)}.uasset"

    def _added_base(self, asset: str) -> bytes | None:
        """The pristine clone behind an added player, or None if not added."""
        record = self._mods.get(asset)
        if record is None or not record.is_added:
            return None
        path = self._added_base_file(asset)
        if path.is_file():
            return path.read_bytes()
        # The base was lost. The built file is still the player, so adopt it
        # as the baseline rather than leaving every field looking edited.
        current = self._mod_file(asset)
        if current.is_file():
            data = current.read_bytes()
            try:
                path.write_bytes(data)
            except OSError:
                pass
            return data
        raise ModManagerError(f"the files behind added player {asset} are missing")

    def read_effective(self, asset: str) -> bytes:
        """The modded asset if one is active, otherwise the shipped one."""
        if asset in self._mods:
            return self._mod_file(asset).read_bytes()
        return self.read_original(asset)

    def load_image(self, asset: str, modded: bool | None = None) -> Image.Image:
        """Decode a texture to an RGBA image for previewing or exporting."""
        use_mod = self.is_modded(asset) if modded is None else modded
        data = self.read_effective(asset) if use_mod else self.read_original(asset)
        tex = uasset.parse_texture(data)
        if tex is None:
            raise ModManagerError(f"{asset} is not a cooked Texture2D asset")
        return uasset.decode_texture(data, tex)

    def texture_info(self, asset: str) -> uasset.Texture:
        tex = uasset.parse_texture(self.read_original(asset))
        if tex is None:
            raise ModManagerError(f"{asset} is not a cooked Texture2D asset")
        return tex

    # --------------------------------------------------------------- export

    def export_png(self, asset: str, dst: str | os.PathLike, modded: bool | None = None) -> Path:
        dst = Path(dst)
        dst.parent.mkdir(parents=True, exist_ok=True)
        self.load_image(asset, modded).save(dst)
        return dst

    def export_many(
        self,
        assets: list[str],
        dst_dir: str | os.PathLike,
        progress: Callable[[int, int, str], bool | None] | None = None,
    ) -> tuple[int, list[tuple[str, str]]]:
        """Export several textures as PNGs. Returns (written, [(asset, error)])."""
        dst_dir = Path(dst_dir)
        dst_dir.mkdir(parents=True, exist_ok=True)
        written = 0
        errors: list[tuple[str, str]] = []
        used: set[str] = set()

        for i, asset in enumerate(assets):
            stem = asset.rsplit("/", 1)[-1].removesuffix(".uasset")
            name = stem
            n = 2
            while name.lower() in used:
                name = f"{stem}_{n}"
                n += 1
            used.add(name.lower())
            try:
                self.export_png(asset, dst_dir / f"{name}.png")
                written += 1
            except Exception as exc:
                errors.append((asset, str(exc)))
            if progress is not None and progress(i + 1, len(assets), asset) is False:
                break
        return written, errors

    # --------------------------------------------------------------- import

    def import_image(self, asset: str, image_path: str | os.PathLike,
                     apply: bool = True) -> ModRecord:
        """Encode an image into `asset` and register it as an active mod."""
        original = self.read_original(asset)
        tex = uasset.parse_texture(original)
        if tex is None:
            raise ModManagerError(f"{asset} is not a cooked Texture2D asset")
        if not tex.encodable:
            raise ModManagerError(
                f"{asset} uses {tex.pixel_format}, which this tool cannot write")

        with Image.open(image_path) as opened:
            img = opened.convert("RGBA")

        rebuilt = uasset.rebuild(original, tex, uasset.encode_mips(img, tex))
        self._mod_file(asset).write_bytes(rebuilt)

        source_copy = self._source_file(asset)
        try:
            img.save(source_copy)
        except OSError:
            source_copy = Path(image_path)

        existing = self._mods.get(asset)
        record = ModRecord(
            asset=asset,
            source_image=str(source_copy),
            pixel_format=tex.pixel_format,
            width=tex.top_width,
            height=tex.top_height,
            applied_at=time.time(),
            # Repainting an added player's face must not sever the texture from
            # the player, or removing them would leave it behind in the pak.
            added=dict(existing.added) if existing is not None else {},
            label=existing.label if existing is not None else "",
        )
        self._mods[asset] = record
        self._save_state()
        if apply:
            self.rebuild_mod_pak()
        return record

    def import_many(
        self,
        pairs: list[tuple[str, str]],
        progress: Callable[[int, int, str], bool | None] | None = None,
    ) -> tuple[int, list[tuple[str, str]]]:
        """Import several (asset, image_path) pairs, then apply once."""
        applied = 0
        errors: list[tuple[str, str]] = []
        for i, (asset, image_path) in enumerate(pairs):
            try:
                self.import_image(asset, image_path, apply=False)
                applied += 1
            except Exception as exc:
                errors.append((asset, str(exc)))
            if progress is not None and progress(i + 1, len(pairs), asset) is False:
                break
        if applied:
            self.rebuild_mod_pak()
        return applied, errors

    # ---------------------------------------------------------- roster edits

    def players(self, progress: Callable[[int, int], bool | None] | None = None
                ) -> list[roster.PlayerEntry]:
        """Every player parameter asset, sorted by name."""
        if self._players is not None:
            return self._players
        assets = sorted({n for n in self.archive.names() if roster.is_player_asset(n)}
                        | {a for a in self.added_assets() if not self._mods[a].is_placeholder})
        found: list[roster.PlayerEntry] = []
        for i, asset in enumerate(assets):
            try:
                entry = roster.describe_player(self.read_effective(asset), asset)
            except Exception:
                entry = None
            if entry is not None:
                found.append(entry)
            if progress is not None and (i % 25 == 0 or i == len(assets) - 1):
                if progress(i + 1, len(assets)) is False:
                    raise KeyboardInterrupt("roster scan cancelled")
        # A player who stores no Team inherits the default player's, which is
        # the Hawks - nine shipped Hawks (Pettit, Wilkins, Webb...) do this.
        try:
            default_team = roster.parse_player(
                self.read_original(DEFAULT_PLAYER_ASSET), DEFAULT_PLAYER_ASSET).team()
        except Exception:
            default_team = ""
        if default_team:
            for entry in found:
                if not entry.team:
                    entry.team = default_team
        found.sort(key=lambda e: e.sort_key)
        self._players = found
        return found

    def _roster_reader(self):
        """Reader that sees active roster mods, so edits round-trip correctly."""
        return self.read_effective

    def player_fields(self, asset: str) -> dict[str, roster.ResolvedField]:
        """Resolved field values for one player, including inherited ones."""
        return roster.resolve_fields(self._roster_reader(), asset, self._roster_cache)

    def player_original_fields(self, asset: str) -> dict[str, roster.ResolvedField]:
        """The same, but ignoring any active mods."""
        return roster.resolve_fields(self.read_original, asset, {})

    def teams(self) -> list[str]:
        """Every team blueprint a player can be assigned to."""
        if self._teams is None:
            self._teams = sorted(
                roster.team_name_from_asset(n) for n in self.archive.names()
                if n.startswith(roster.TEAMS_DIR) and n.endswith(".uasset")
                and not n.rsplit("/", 1)[-1].startswith("_"))
        return self._teams

    # --------------------------------------------------------------- teams

    def team_asset(self, team: str) -> str:
        return f"{roster.TEAMS_DIR}{team}.uasset"

    def team_display_name(self, team: str, original: bool = False) -> str:
        """The name the game shows for a team ("Chicago Bulls")."""
        asset = self.team_asset(team)
        data = self.read_original(asset) if original else self.read_effective(asset)
        team_bp = roster.parse_player(data, asset)
        prop = team_bp.by_name.get("Name") if team_bp else None
        decoded = roster.decode_text(team_bp.blob, prop) if prop else None
        return decoded[4] if decoded else team

    def team_players(self, team: str) -> list[roster.PlayerEntry]:
        return [p for p in self.players() if p.team == team]

    def rename_team(self, team: str, new_name: str, apply: bool = True) -> ModRecord | None:
        """Change the name the game shows for a team. Same as shipped = restore.

        The text gets a key of its own: the shipped key could be looked up in
        the game's localisation table, which would show the old name again.
        """
        if team not in self.teams():
            raise ModManagerError(f"unknown team {team}")
        new_name = new_name.strip()
        asset = self.team_asset(team)
        if not new_name or new_name == self.team_display_name(team, original=True):
            if asset in self._mods:
                self.restore(asset, apply=apply)
            return None
        original = self.read_original(asset)
        editor = roster.PlayerEditor(original, asset)
        prop = editor.by_name.get("Name")
        decoded = roster.decode_text(editor.player.blob, prop) if prop else None
        if decoded is None or decoded[1] != 0:
            raise ModManagerError(f"{team} has no editable name")
        flags, history, namespace, _, _ = decoded
        key = "NBPG_TEAM_" + team.upper()
        editor._edits[editor._index_of("Name")] = roster.encode_text(
            flags, history, namespace, key, new_name)
        self._mod_file(asset).write_bytes(editor.to_bytes())
        record = ModRecord(asset=asset, applied_at=time.time(), kind=TEAM_KIND,
                           label=new_name, identity={"team": team, "name": new_name})
        self._mods[asset] = record
        self._save_state()
        if apply:
            self.rebuild_mod_pak()
        return record

    def move_players_to_team(self, assets: list[str], team: str,
                             apply: bool = True) -> tuple[int, list[tuple[str, str]]]:
        """Put many players on one team. Returns (moved, errors)."""
        if team not in self.teams():
            raise ModManagerError(f"unknown team {team}")
        moved, errors = 0, []
        for asset in assets:
            try:
                identity = self._current_identity(asset)
                identity["team"] = team
                self.edit_player(asset, dict(self._current_edits(asset)), identity=identity,
                                 apply=False, animations=None)
                moved += 1
            except Exception as exc:
                errors.append((asset, str(exc)))
        if moved and apply:
            self.rebuild_mod_pak()
        return moved, errors

    # The order of a team's players in the picker: see `teamorder`.

    @property
    def _order_state_path(self) -> Path:
        return self.data_dir / "mods" / "team_order.json"

    def _load_order_state(self) -> None:
        try:
            blob = json.loads(self._order_state_path.read_text(encoding="utf-8"))
            self._team_order = {str(t): [str(p) for p in row]
                                for t, row in blob["teams"].items()}
        except (OSError, ValueError, AttributeError, KeyError, TypeError):
            self._team_order = {}
        self._team_order = {t: [rosteradd.package_path_of(p) for p in row]
                            for t, row in self._team_order.items()}

    def team_orders(self) -> dict[str, list[str]]:
        """{team: player file names, first shown first}, for the teams changed."""
        return {t: [p.rsplit("/", 1)[-1] for p in row]
                for t, row in self._team_order.items()}

    def _save_order_state(self) -> None:
        if not self._team_order:
            self._order_state_path.unlink(missing_ok=True)
            return
        tmp = self._order_state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"teams": self.team_orders()}, indent=2), encoding="utf-8")
        os.replace(tmp, self._order_state_path)

    def _team_of(self) -> dict[str, str]:
        return {rosteradd.package_path_of(p.asset): p.team for p in self.players()}

    def team_order(self, team: str, original: bool = False) -> list[roster.PlayerEntry]:
        """`team`'s players as the game lists them, first to last.

        A blueprint the game's own list leaves out is not shown in game and so
        is not here either.
        """
        if self._shipped_list is None:
            self._shipped_list = rosteradd.read_roster_list(
                self.archive.read(DEFAULT_CONTENT_ASSET)).entries
        listed = list(self._shipped_list)
        known = set(listed)
        listed += [p for p in (rosteradd.package_path_of(a) for a in sorted(self.added_assets()))
                   if p not in known]
        players = {rosteradd.package_path_of(p.asset): p for p in self.players()}
        return [players[p] for p in teamorder.line_up(
            listed, {k: p.team for k, p in players.items()}, team,
            () if original else self._team_order.get(team, ()))]

    def set_team_order(self, team: str, players: list[str], apply: bool = True) -> bool:
        """Set `team`'s order from assets or file names; True if it changed.

        Players left out follow in the game's order. The game's own order, or
        an empty list, drops the edit.
        """
        if team not in self.teams():
            raise ModManagerError(f"unknown team {team}")
        wanted = list(dict.fromkeys(rosteradd.package_path_of(p) for p in players))
        natural = [rosteradd.package_path_of(p.asset)
                   for p in self.team_order(team, original=True)]
        strangers = [p.rsplit("/", 1)[-1] for p in wanted if p not in natural]
        if strangers:
            raise ModManagerError(f"not in {team}'s list: {', '.join(strangers)}")
        full = wanted + [p for p in natural if p not in wanted]
        previous = dict(self._team_order)
        self._team_order.pop(team, None)
        if wanted and full != natural:
            self._team_order[team] = full
        if self._team_order == previous:
            return False
        try:
            self._rebuild_default_content()
        except ModManagerError:
            self._team_order = previous
            raise
        self._save_order_state()
        self._save_state()
        if apply:
            self.rebuild_mod_pak()
        return True

    def team_logos(self, team: str) -> list[str]:
        """The logo and team-card textures a team's blueprint points at.

        In game these images are the only place a team's name is seen, so
        repainting them is how a rename becomes visible.
        """
        data = self.read_original(self.team_asset(team))
        out = []
        for ref in re.findall(rb"/Game/UI/Textures/[A-Za-z0-9_/\-]+", data):
            asset = "NBAPlaygrounds/Content/" + ref.decode()[len("/Game/"):] + ".uasset"
            if asset in self.archive and asset not in out:
                out.append(asset)
        # The cooked name table stores "TeamLogo_14" as "TeamLogo" plus a
        # number, so the small logos are found through the team's card number.
        numbers = {m.group(1) for a in out
                   for m in [re.search(r"/TeamCard_(\d+[A-Z]?)(?:_ON)?\.uasset$", a)] if m}
        folder = "NBAPlaygrounds/Content/UI/Textures/TeamLogo/"
        for n in sorted(numbers):
            for asset in (f"{folder}TeamLogo_{n}.uasset", f"{folder}TeamLogo_{n}_ON.uasset"):
                if asset in self.archive and asset not in out:
                    out.insert(0, asset)
            # The card Stats page has its own copy, not linked from the team.
            stats = f"NBAPlaygrounds/Content/UI/Textures/TeamLogo_Stats/TeamCard_Stat_{n}_"
            out.extend(a for a in sorted(self.archive.names())
                       if a.startswith(stats) and a.endswith(".uasset") and a not in out)
        return out

    def _team_number(self, team: str) -> int | None:
        for asset in self.team_logos(team):
            m = re.search(r"/TeamLogo_(\d+)\.uasset$", asset)
            if m:
                return int(m.group(1))
        return None

    def _refresh_greyed_picker(self) -> None:
        """Keep the greyed second-player team grid in step with repainted tiles.

        That grid is one flat picture of the first ten team tiles (two columns
        of five, numbered down each column), not the tiles themselves.
        """
        sheet = GREYED_PICKER
        if sheet not in self.archive:
            return
        cells = {}
        for n in range(1, 11):
            tile = f"NBAPlaygrounds/Content/UI/Textures/TeamLogo/TeamLogo_{n:02d}.uasset"
            if tile in self._mods:
                cells[n] = tile
        if not cells:
            if sheet in self._mods:
                self.restore(sheet, apply=False)
            return
        img = self.load_image(sheet, modded=False)
        for n, tile in cells.items():
            col, row = (n - 1) // 5, (n - 1) % 5
            x0, x1 = GREYED_COLUMNS[col]
            y0, y1 = GREYED_ROWS[row]
            art = self.load_image(tile).resize((x1 - x0 + 1, y1 - y0 + 1), Image.LANCZOS)
            img.paste(art, (x0, y0))
        tmp = self._source_file(sheet, ".fit.png")
        img.save(tmp)
        self.import_image(sheet, tmp, apply=False)
        tmp.unlink(missing_ok=True)
        self._mods[sheet].label = "Greyed team picker"

    def repaint_team_logos(self, team: str, image_path: str | os.PathLike,
                           assets: list[str] | None = None,
                           apply: bool = True) -> tuple[int, list[tuple[str, str]]]:
        """Paint one image onto every logo of a team, centred and not stretched."""
        targets = assets if assets is not None else self.team_logos(team)
        with Image.open(image_path) as opened:
            art = opened.convert("RGBA")
        done, errors = 0, []
        for asset in targets:
            try:
                info = self.texture_info(asset)
                w, h = info.top_width, info.top_height
                shipped = self.load_image(asset, modded=False)
                margin = 0.82 if _is_tile(shipped) else 1.0
                scale = margin * min(w / art.width, h / art.height)
                fitted = art.resize((max(1, round(art.width * scale)),
                                     max(1, round(art.height * scale))), Image.LANCZOS)
                canvas = _logo_canvas(shipped, fitted)
                tmp = self._source_file(asset, ".fit.png")
                canvas.save(tmp)
                self.import_image(asset, tmp, apply=False)
                record = self._mods.get(asset)
                if record is not None:
                    record.label = f"{team} logo"
                tmp.unlink(missing_ok=True)
                done += 1
            except Exception as exc:
                errors.append((asset, str(exc)))
        if done:
            self._refresh_greyed_picker()
            self._save_state()
            if apply:
                self.rebuild_mod_pak()
        return done, errors

    def restore_team_logos(self, team: str, apply: bool = True) -> int:
        """Put a team's shipped logos back."""
        modded = [a for a in self.team_logos(team) if a in self._mods]
        for asset in modded:
            self.restore(asset, apply=False)
        if modded:
            self._refresh_greyed_picker()
            self._save_state()
            if apply:
                self.rebuild_mod_pak()
        return len(modded)

    def boost_team(self, team: str, values: dict[str, float]):
        """Set attributes for every player on a team (apply-to-all, one team)."""
        return self.apply_field_to_all(values, [p.asset for p in self.team_players(team)])

    def player_identity(self, asset: str, original: bool = False) -> dict:
        """Name, team and trivia for a player, with what can be edited.

        Values resolve up the class chain so alternate-team entries still show a
        name, but only properties stored in this asset can be changed.
        """
        data = self.read_original(asset) if original else self.read_effective(asset)
        player = roster.parse_player(data, asset)
        if player is None:
            raise ModManagerError(f"{asset} is not a player parameters blueprint")

        out = {
            "first_name": "", "last_name": "", "short_name": "",
            "team": player.team(), "facts": "", "did_you_know": "",
        }
        editable = {
            "name": roster.FULL_NAME in player.by_name,
            "short_name": roster.SHORT_NAME in player.by_name,
            "team": roster.TEAM in player.by_name,
            "facts": "Facts" in player.by_name,
            "did_you_know": "DidYouKnow" in player.by_name,
        }

        current, depth, seen = player, 0, set()
        while current is not None and depth < 8:
            if not out["first_name"] and not out["last_name"]:
                full = current.get(roster.FULL_NAME)
                if full:
                    out["first_name"], out["last_name"] = roster.split_name(full)
            for key, prop in (("short_name", roster.SHORT_NAME),
                              ("facts", "Facts"), ("did_you_know", "DidYouKnow")):
                if not out[key]:
                    value = (current.get(prop) if prop == roster.SHORT_NAME
                             else current.text_of(prop))
                    if value:
                        out[key] = value
            if not out["team"]:
                out["team"] = current.team()
            parent = current.parent
            if not parent or parent in seen:
                break
            seen.add(parent)
            try:
                current = roster.parse_player(self.read_effective(parent), parent)
            except Exception:
                break
            depth += 1

        if not out["first_name"] and not out["last_name"]:
            stem = asset.rsplit("/", 1)[-1].removesuffix(".uasset")
            out["first_name"], out["last_name"] = roster.split_name(
                stem.split("_", 1)[-1].rsplit("_", 1)[0].replace("_", " "))
        out["editable"] = editable
        return out

    def edit_player(self, asset: str, edits: dict[str, float] | None = None,
                    identity: dict | None = None, label: str = "",
                    apply: bool = True, animations: dict | None = None,
                    look: dict | None = None) -> ModRecord | None:
        """Write attribute and identity changes into a player's blueprint.

        Numbers are patched over their existing 4-byte payloads; names, trivia
        and team references resize the package, which `upackage` rebuilds.

        `animations` (action -> source player) replaces the player's copied
        animation sets; None keeps whatever he has. On a shipped player they
        are re-copied over every rebuild, since the rebuild starts from the
        shipped file. An added player's sets live in his baseline instead.
        `look` (an imported appearance, `ModRecord.look`) works the same way.
        """
        edits = edits or {}
        identity = identity or {}
        original = self.read_original(asset)
        player = roster.parse_player(original, asset)
        if player is None:
            raise ModManagerError(f"{asset} is not a player parameters blueprint")

        clean: dict[str, float] = {}
        for key, value in edits.items():
            spec = roster.ALL_FIELDS.get(key)
            if spec is None:
                raise ModManagerError(f"unknown field {key}")
            prop = player.by_name.get(key)
            if prop is None or not prop.editable:
                raise ModManagerError(
                    f"{key} is not stored in this player's asset and cannot be changed")
            clean[key] = roster.clamp(spec, value)

        # Drop edits that match the shipped value so the mod stays minimal.
        changed = {
            k: v for k, v in clean.items()
            if not roster.same_value(roster.ALL_FIELDS[k].kind, v,
                                     roster.read_value(player.blob, player.by_name[k],
                                                       player.names))
        }
        shipped_identity = self.player_identity(asset, original=True)
        changed_identity = {
            k: v for k, v in identity.items()
            if v is not None and str(v) != str(shipped_identity.get(k, ""))
        }

        existing = self._mods.get(asset)
        if animations is None:
            animations = dict(existing.animations) if existing is not None else {}
        if look is None:
            look = dict(existing.look) if existing is not None else {}
        added = existing is not None and existing.is_added
        regraft = {} if added else animations
        redress = {} if added else look.get("paths", {})
        if not changed and not changed_identity and not regraft and not redress:
            if existing is not None and existing.is_added:
                # An added player with no edits left still has to ship, so put
                # the clone back instead of deleting the player outright.
                self._mod_file(asset).write_bytes(original)
                existing.edits, existing.identity = {}, {}
                existing.animations, existing.look = animations, look
                self._save_state()
                self._invalidate_roster(asset)
                if apply:
                    self.rebuild_mod_pak()
                return existing
            # Everything matches the shipped values, so drop any existing mod
            # rather than storing an identical copy of the original asset.
            self.restore(asset, apply=apply)
            return None

        editor = roster.PlayerEditor(original, asset)
        try:
            for key, value in changed.items():
                editor.set_number(key, value)
            if "first_name" in changed_identity or "last_name" in changed_identity:
                editor.set_name(
                    identity.get("first_name", shipped_identity["first_name"]),
                    identity.get("last_name", shipped_identity["last_name"]))
            if "short_name" in changed_identity:
                editor.set_string(roster.SHORT_NAME, changed_identity["short_name"])
            if "team" in changed_identity:
                if changed_identity["team"] not in self.teams():
                    raise ModManagerError(f"unknown team {changed_identity['team']}")
                editor.set_team(changed_identity["team"])
            if "facts" in changed_identity:
                editor.set_text("Facts", changed_identity["facts"])
            if "did_you_know" in changed_identity:
                editor.set_text("DidYouKnow", changed_identity["did_you_know"])
        except roster.RosterEditError as exc:
            raise ModManagerError(str(exc)) from exc

        built = editor.to_bytes()
        if regraft:
            built = self._graft_animations(built, asset, regraft)
        if redress:
            built = self._dress(built, asset, redress)
        self._mod_file(asset).write_bytes(built)

        record = ModRecord(
            asset=asset,
            applied_at=time.time(),
            kind=ROSTER,
            edits={k: (int(v) if roster.ALL_FIELDS[k].kind == "int" else float(v))
                   for k, v in changed.items()},
            identity=changed_identity,
            label=label or asset.rsplit("/", 1)[-1].removesuffix(".uasset"),
            added=dict(existing.added) if existing is not None else {},
            animations=dict(animations),
            look=dict(look),
        )
        self._mods[asset] = record
        self._save_state()
        self._invalidate_roster(asset)
        if apply:
            self.rebuild_mod_pak()
        return record

    # -------------------------------------------------- imported looks

    def _dress(self, data: bytes, asset: str, slots: dict[str, str]) -> bytes:
        from . import animations as anim, crosslook
        try:
            return crosslook.wear(data, asset, slots, self.archive.read(PG2_DEFAULT_DONOR),
                                  self._default_property_order())
        except (crosslook.LookError, anim.AnimationError, roster.RosterEditError) as exc:
            raise ModManagerError(f"the look could not be put on: {exc}") from exc

    def imported_looks(self) -> dict[str, dict]:
        """{player asset: the look they wear from the other game}."""
        return {a: r.look for a, r in self._mods.items() if r.look}

    def undressed(self, asset: str) -> bytes:
        """`read_effective`, but a player comes without an imported look."""
        data, record = self.read_effective(asset), self._mods.get(asset)
        if record is None or not record.look:
            return data
        return self._dress(data, asset, record.look.get("before", {}))

    def _variants(self) -> dict[str, list[str]]:
        """{main player: their alternate-team entries}, for players with imported looks."""
        looks = self.imported_looks()
        if not looks:
            return {}
        if self._family is None:
            self._family = {}
            for asset in self.archive.names():
                if roster.is_player_asset(asset):
                    entry = roster.describe_player(self.archive.read(asset), asset)
                    if entry is not None and entry.is_variant:
                        self._family.setdefault(entry.parent, []).append(asset)
        return {a: self._family[a] for a in looks if a in self._family}

    def _kept_looks(self) -> dict[str, dict[str, str]]:
        """{alternate-team entry: the parts it would lose} while the main player, from
        whom it inherits them, wears an imported look."""
        from . import pg1look
        out = {}
        for main, variants in self._variants().items():
            for asset in variants:
                kept = pg1look.Blueprint(self.undressed, asset).inherited(
                    self._mods[main].look["paths"])
                worn = self._mods[asset].look if asset in self._mods else {}
                kept = {k: v for k, v in kept.items() if v and k not in worn.get("paths", {})}
                if kept:
                    out[asset] = kept
        return out

    def _built_variants(self, files: dict[str, bytes]) -> dict[str, bytes]:
        """Alternate-team entries with the parts they keep written into them."""
        return {asset: self._dress(files.get(asset) or self.archive.read(asset), asset, kept)
                for asset, kept in self._kept_looks().items()}

    def take_off_look(self, asset: str, apply: bool = True) -> None:
        """Put a player back in the parts he had before a look was imported."""
        record = self._mods.get(asset)
        if record is None or not record.look:
            return
        for owned in record.look.get("files", []):
            self.restore(owned, apply=False, _cascade=True)
        before = record.look.get("before", {})
        if record.is_added:
            for path, data in ((self._added_base_file(asset), self.read_original(asset)),
                               (self._mod_file(asset), self.read_effective(asset))):
                path.write_bytes(self._dress(data, asset, before))
            record.look = {}
            self._save_state()
            self._invalidate_roster(asset)
        else:
            self.edit_player(asset, dict(record.edits), dict(record.identity),
                             label=record.label, apply=False, look={})
        self._mesh_cache = None
        if apply:
            self.rebuild_mod_pak()

    def put_on_look(self, asset: str, files: dict[str, bytes], kinds: dict[str, str],
                    slots: dict[str, str], recipe: dict, label: str,
                    apply: bool = True) -> ModRecord:
        """Give a player parts of his own: new packages, and the slots naming them.

        `files` are new packages by asset, `kinds` what each is ("texture",
        "material" or a mesh), `slots` slot -> soft path (`crosslook.paths`).
        An earlier imported look is taken off first.
        """
        self.take_off_look(asset, apply=False)
        for path in files:
            if path in self._mods or path in self.archive:
                raise ModManagerError(f"{path} already exists")
        player = roster.parse_player(self.read_effective(asset), asset)
        if player is None:
            raise ModManagerError(f"{asset} is not a player parameters blueprint")
        editor = roster.PlayerEditor(self.read_effective(asset), asset)
        before = {slot: (editor.struct_asset_path(*slot.split(".")) if "." in slot
                         else player.get(slot) or "") for slot in slots}
        for path, data in files.items():
            kind = {"texture": TEXTURE, "material": MATERIAL}.get(kinds.get(path, ""), MESH)
            record = ModRecord(asset=path, applied_at=time.time(), kind=kind,
                               label=f"{label}: {path.rsplit('_', 1)[-1].removesuffix('.uasset')}",
                               added={"owner": asset, "part": "Imported look"})
            if kind == TEXTURE:
                texture = uasset.parse_texture(data)
                record.pixel_format, record.width, record.height = (
                    texture.pixel_format, texture.mips[0].width, texture.mips[0].height)
            elif kind == MESH:
                parsed = mesh.parse_mesh(data, path)
                record.pixel_format, record.width, record.height = (
                    parsed.kind, parsed.vertex_count, parsed.triangle_count)
            self._added_base_file(path).write_bytes(data)
            self._mod_file(path).write_bytes(data)
            self._mods[path] = record
        look = {"label": label, "paths": dict(slots), "files": sorted(files),
                "before": {k: v for k, v in before.items() if v}, "recipe": recipe}
        existing = self._mods.get(asset)
        if existing is not None and existing.is_added:
            for path, data in ((self._added_base_file(asset), self.read_original(asset)),
                               (self._mod_file(asset), self.read_effective(asset))):
                path.write_bytes(self._dress(data, asset, slots))
            existing.look = look
            self._save_state()
            self._invalidate_roster(asset)
        else:
            self.edit_player(asset, dict(existing.edits) if existing else {},
                             dict(existing.identity) if existing else {},
                             label=existing.label if existing else "", apply=False, look=look)
        self._mesh_cache = None
        if apply:
            self.rebuild_mod_pak()
        return self._mods[asset]

    def wear_pg2_player(self, asset: str, archive, parameters: str = "", card: bool = True,
                        apply: bool = True, progress=None, items=()) -> ModRecord:
        """Replace how a player looks with a PG2 player: head, body and clothes.

        `parameters` is the PG2 player's blueprint. `card` also brings his card
        pictures. Names, team, ratings and moves stay as they are.
        `items` are PG2 clothes (asset paths) to put on; with no `parameters` the
        player only changes clothes, over the PG2 look worn now if there is one.
        """
        from . import crosslook, pg1look, pg2closet, pg2look
        say = progress or (lambda text: None)
        stem = asset.rsplit("/", 1)[-1].removesuffix(".uasset")
        folder, name = f"{appearance.PLAYER_MODELS_DIR}{stem}/", f"{stem}_PG2"
        record = self._mods.get(asset)
        worn = record.look.get("recipe", {}) if record is not None else {}
        if not parameters and worn.get("player"):
            parameters, card = worn["player"], bool(worn.get("card"))
        try:
            chosen = [pg2look.read_item(archive, i) for i in items]
            if parameters:
                say("Reading the NBA Playgrounds 2 player")
                look = pg2look.player_look(archive, parameters)
                away = pg2look.player_look(archive, parameters, away=True)
            elif chosen:
                say("Reading the player")
                look = pg1look.player_look(self.undressed, asset)
                away = pg1look.player_look(self.undressed, asset, away=True)
            else:
                raise crosslook.LookError("nothing was chosen")
            say("Painting their skin, clothes and shoes")
            if chosen:
                made = pg2closet.convert(self.read_effective, archive, look, away, folder,
                                         name, chosen, own_head=not parameters)
            else:
                made = crosslook.convert(self.archive.read, pg2look.Painter(archive), look,
                                         folder, name, away)
            files, kinds, slots = made.files, made.kinds, crosslook.paths(made)
            if card and parameters:
                say("Making the card pictures")
                cards, card_paths = crosslook.write_cards(
                    self.archive.read,
                    crosslook.card_pictures(pg2look.Painter(archive), parameters), name)
                files.update(cards)
                kinds.update(dict.fromkeys(cards, "texture"))
                slots.update({k: appearance.soft_path(v) for k, v in card_paths.items()})
        except (crosslook.LookError, KeyError, ValueError) as exc:
            raise ModManagerError(f"could not bring the look over: {exc}") from exc
        say("Saving")
        label = " + ".join(([f"PG2 {look.name}"] if parameters else [])
                           + [f"PG2 {pg2look.item_name(i)}" for i in chosen])
        return self.put_on_look(asset, files, kinds, slots,
                                {"game": "pg2", "player": parameters, "items": list(items),
                                 "card": card}, label, apply=apply)

    # -------------------------------------------------- jersey creator

    def uniforms(self, progress=None) -> list:
        """Every team uniform a jersey can be made from (`pg1jersey.Kit`)."""
        from . import pg1jersey
        if self._letterer is None:
            signature = [[Path(p).name, os.path.getsize(p), int(os.path.getmtime(p))]
                         for p in self.archive.pak_paths]
            folder = self.data_dir / "cache"
            folder.mkdir(parents=True, exist_ok=True)
            cache, kits = folder / "uniforms.json", None
            try:
                blob = json.loads(cache.read_text(encoding="utf-8"))
                if blob["paks"] == signature and blob["version"] == pg1jersey.VERSION:
                    kits = pg1jersey.kits_from_json(blob["kits"])
            except (OSError, ValueError, KeyError, TypeError):
                pass                        # none yet, or damaged: read them again
            if not kits:
                kits = pg1jersey.find_kits(self.archive, progress)
                tmp = cache.with_suffix(".tmp")
                tmp.write_text(json.dumps({"paks": signature, "version": pg1jersey.VERSION,
                                           "kits": pg1jersey.kits_to_json(kits)}),
                               encoding="utf-8")
                os.replace(tmp, cache)
            self._letterer = pg1jersey.Letterer(self.archive, kits, folder / "letters.npz",
                                                [pg1jersey.VERSION, signature])
        return self._letterer.kits

    def _body_of(self, asset: str) -> str:
        from . import pg1look
        return pg1look.Blueprint(self.undressed, asset).get(roster.BODY_MESH) or ""

    def show_jersey(self, kit, side: str, name: str, number: str, width: int, height: int,
                    progress=None, asset: str = "") -> list[Image.Image]:
        """A jersey that is not made yet, from the front and the back, on a player or
        on the first who wears that uniform."""
        from . import pg1jersey, pg1look
        self.uniforms()
        asset = asset or kit.worn[0].player
        try:
            pictures, worn, _ = self._letterer.make(kit, side, name, number, progress)
            look = pg1look.player_look(self.undressed, asset, away=side == "away")
            outfit = pg1jersey.outfit_for(self.archive, kit, self._body_of(asset))
            return pg1jersey.previews(self.archive.read, pg1look.Painter(self.undressed), look,
                                      pictures, worn, side, outfit, width, height)
        except (pg1look.LookError, pg1jersey.LetterError) as exc:
            raise ModManagerError(str(exc)) from exc

    def wear_jersey(self, asset: str, kit, name: str, number: str, apply: bool = True,
                    progress=None) -> ModRecord:
        """A team's uniform with this name and number, as `asset`'s own, home and away.
        It takes the place of a look imported from PG2."""
        from . import crosslook, pg1jersey, pg1look
        self.uniforms()
        stem = asset.rsplit("/", 1)[-1].removesuffix(".uasset")
        name, number = name.strip(), str(number).strip()
        try:
            pictures = {side: self._letterer.make(kit, side, name, number, progress)[:2]
                        for side in pg1jersey.SIDES}
            made = pg1jersey.package(self.archive, kit, pictures,
                                     f"{appearance.PLAYER_MODELS_DIR}{stem}/", f"{stem}_Jersey",
                                     self._body_of(asset))
        except (pg1look.LookError, pg1jersey.LetterError) as exc:
            raise ModManagerError(f"could not make the jersey: {exc}") from exc
        return self.put_on_look(asset, made.files, made.kinds, crosslook.paths(made),
                                {"game": "pg1", "jersey": {"kit": kit.key, "name": name,
                                                           "number": number}},
                                f"{kit.team} {name} #{number}", apply=apply)

    def jerseys(self) -> dict[str, dict]:
        """{player asset: {"kit", "name", "number"}} of the jerseys made here."""
        return {a: look["recipe"]["jersey"] for a, look in self.imported_looks().items()
                if look.get("recipe", {}).get("jersey")}

    # -------------------------------------------------- animation sets

    def _default_property_order(self) -> list[str]:
        player = roster.parse_player(self.read_original(DEFAULT_PLAYER_ASSET))
        return [p.name for p in player.properties] if player is not None else []

    def _graft_animations(self, data: bytes, asset: str, sets: dict) -> bytes:
        """Give `data` each action's set.

        A set is either a source player's asset (his whole array is copied) or
        a list of picked moves, `{"from": asset, "index": n, "disabled":
        bool|None, "weight": int|None}`, built into a new array.
        """
        sources = {}
        picked = {}
        for action, source in sets.items():
            if isinstance(source, list):
                picked[action] = source
                continue
            sources[action] = self.read_original(source)
            self._check_montages(sources[action], action, source)
        order = self._default_property_order()
        try:
            if sources:
                data = animations.copy_sets(data, sources, order, asset)
            for action, moves in picked.items():
                cache: dict[str, bytes] = {}
                picks = []
                for move in moves:
                    src = str(move.get("from") or DEFAULT_PLAYER_ASSET)
                    if src not in cache:
                        cache[src] = self.read_original(src)
                        self._check_montages(cache[src], action, src)
                    picks.append((cache[src], int(move["index"]), move.get("disabled"),
                                  move.get("weight")))
                data = animations.build_set(data, action, picks, order, asset)
            return data
        except (animations.AnimationError, KeyError, TypeError, ValueError) as exc:
            raise ModManagerError(f"could not build the animation set: {exc}") from exc

    def animation_moves(self, asset: str, action: str) -> list[dict]:
        """The moves `asset` plays for `action` now, as move-set entries.

        Each entry is a pick (`from`, `index`, `disabled`, `weight`) plus the
        move's `label`, so the editor can show it and hand the list straight
        back to `set_animation_moves`.
        """
        current = self.player_animations(asset).get(action)
        record = self._mods.get(asset)
        stored = record.animations.get(action) if record is not None else None
        if isinstance(stored, list):
            out = []
            for move in stored:
                src = move.get("from") or DEFAULT_PLAYER_ASSET
                info = self._move_info(src, action, int(move["index"]))
                out.append({**move, "from": src, "label": info.label if info else "?",
                            "situation": info.situation if info else "",
                            "disabled": move.get("disabled") if move.get("disabled") is not None
                            else (info.disabled if info else False),
                            "weight": move.get("weight") if move.get("weight") is not None
                            else (info.weight if info else None)})
            return out
        src = (current if current and current != "own"
               else asset if current == "own" else DEFAULT_PLAYER_ASSET)
        return [{"from": src, "index": m.index, "disabled": m.disabled, "weight": m.weight,
                 "label": m.label, "situation": m.situation}
                for m in self._moves_of(src, action)]

    def _moves_of(self, asset: str, action: str) -> list:
        key = (asset, action)
        if self._move_cache is None:
            self._move_cache = {}
        if key not in self._move_cache:
            try:
                self._move_cache[key] = animations.list_moves(self.read_original(asset),
                                                              action, asset)
            except animations.AnimationError:
                self._move_cache[key] = []
        return self._move_cache[key]

    def _move_info(self, asset: str, action: str, index: int):
        moves = self._moves_of(asset, action)
        return moves[index] if 0 <= index < len(moves) else None

    def move_pool(self, action: str) -> list[dict]:
        """Every distinct move for `action` in the shipped game, stock first.

        Each is a pick (`from`, `index`) with its `label`, whether the stock
        set has it switched off, and `owners`: the players whose own set plays
        it when the stock set does not ("" entries never appear). A move
        several sets share is listed once.
        """
        by_key: dict[str, dict] = {}
        out = []
        owners = [(DEFAULT_PLAYER_ASSET, "")] + [
            (e.asset, e.name) for e in self.animation_sources(action)]
        for asset, owner in owners:
            for move in self._moves_of(asset, action):
                entry = by_key.get(move.key)
                if entry is None:
                    entry = by_key[move.key] = {
                        "from": asset, "index": move.index, "label": move.label,
                        "situation": move.situation,
                        "stock": not owner and not move.disabled, "owners": [],
                        "weight": move.weight}
                    out.append(entry)
                if owner and not move.disabled and not entry["stock"] \
                        and owner not in entry["owners"]:
                    entry["owners"].append(owner)
        return out

    def set_animation_moves(self, target_asset: str, action: str, moves: list[dict] | None,
                            apply: bool = True) -> ModRecord | None:
        """Give `target_asset` a move-by-move set for `action` (None: his shipped set)."""
        if action not in animations.ACTIONS:
            raise ModManagerError(f"unknown animation action {action}")
        clean = None
        if moves is not None:
            if not moves:
                raise ModManagerError("a move set needs at least one move")
            clean = []
            for move in moves:
                src = str(move.get("from") or DEFAULT_PLAYER_ASSET)
                index = int(move["index"])
                info = self._move_info(src, action, index)
                if info is None:
                    raise ModManagerError(f"{src.rsplit('/', 1)[-1]} has no {action} move {index}")
                entry = {"from": src, "index": index}
                if move.get("disabled") is not None and bool(move["disabled"]) != info.disabled:
                    entry["disabled"] = bool(move["disabled"])
                if move.get("weight") is not None and info.weight is not None \
                        and int(move["weight"]) != info.weight:
                    entry["weight"] = max(0, int(move["weight"]))
                clean.append(entry)
            # Exactly the set he ships with is no edit at all.
            own = action in animations.overridden_actions(self.read_original(target_asset))
            shipped = target_asset if own else DEFAULT_PLAYER_ASSET
            if clean == [{"from": shipped, "index": i}
                         for i in range(len(self._moves_of(shipped, action)))]:
                clean = None
        return self._store_animation_sets(target_asset, {action: clean}, apply)

    def _check_montages(self, data: bytes, action: str, source: str) -> None:
        """Refuse a set that names a montage the paks do not have (case-blind)."""
        missing = [pkg for pkg in animations.package_paths(animations.montages(data, action))
                   if not self.resolve_asset(animations.asset_of_package(pkg))]
        if missing:
            raise ModManagerError(
                f"{source.rsplit('/', 1)[-1]}'s {action} set names montages that are not "
                f"in the game paks: {', '.join(missing[:3])}")

    def animation_sources(self, action: str) -> list[roster.PlayerEntry]:
        """Shipped players whose own blueprint stores a set for `action`."""
        prop = animations.property_for(action)
        if self._anim_index is None:
            index: dict[str, list[str]] = {}
            added = set(self.added_assets())
            for entry in self.players():
                if entry.asset in added or entry.asset == DEFAULT_PLAYER_ASSET:
                    continue
                try:
                    player = roster.parse_player(self.read_original(entry.asset))
                except Exception:
                    continue
                for p in (player.properties if player else []):
                    if p.name in animations.ACTIONS.values():
                        index.setdefault(p.name, []).append(entry.asset)
            self._anim_index = index
        wanted = set(self._anim_index.get(prop, []))
        return [e for e in self.players() if e.asset in wanted]

    def player_animations(self, asset: str) -> dict[str, str]:
        """action -> where the player's set comes from.

        The source player's asset for a copied set, "picked" for a set built
        move by move, "own" for a set his shipped blueprint stores itself, ""
        for the stock `_Default` set.
        """
        record = self._mods.get(asset)
        copied = dict(record.animations) if record is not None else {}
        own = set(animations.overridden_actions(self.read_original(asset)))
        out = {}
        for action in animations.ACTIONS:
            value = copied.get(action)
            out[action] = ("picked" if isinstance(value, list) else value) \
                or ("own" if action in own else "")
        return out

    def copy_animation_set(self, target_asset: str, source_asset: str | None,
                           actions: list[str], apply: bool = True) -> ModRecord | None:
        """Give `target_asset` the `actions` sets of `source_asset`.

        Grafts each `*Variations` array (tag, struct elements, montage imports
        with their package outers, and names) into the target's CDO, or
        replaces the one it stores. `source_asset` None/"" puts the target
        back on his shipped set (an added player: the stock `_Default` set).
        """
        actions = list(actions)
        for action in actions:
            if action not in animations.ACTIONS:
                raise ModManagerError(f"unknown animation action {action}")
        if source_asset:
            have = animations.overridden_actions(self.read_original(source_asset))
            for action in actions:
                if action not in have:
                    raise ModManagerError(
                        f"{source_asset.rsplit('/', 1)[-1]} has no {action} set of his own")
        return self._store_animation_sets(
            target_asset, {a: (source_asset or None) for a in actions}, apply)

    def _store_animation_sets(self, target_asset: str, changes: dict,
                              apply: bool = True) -> ModRecord | None:
        """Record `changes` (action -> source asset, move list, or None for the
        shipped set) on the player and rebuild his blueprint."""
        existing = self._mods.get(target_asset)
        sets = dict(existing.animations) if existing is not None else {}
        for action, value in changes.items():
            if value:
                sets[action] = value
            else:
                sets.pop(action, None)
        put = {a: v for a, v in changes.items() if v}
        drop = [a for a, v in changes.items() if not v]

        if existing is not None and existing.is_added:
            # Part of who the added player is: baseline and current file both,
            # as with his jersey, so reverting his attributes keeps them.
            def regraft(data: bytes) -> bytes:
                if drop:
                    data = animations.remove_sets(data, drop, target_asset)
                if put:
                    data = self._graft_animations(data, target_asset, put)
                return data
            current = regraft(self.read_effective(target_asset))
            base = regraft(self.read_original(target_asset))
            self._added_base_file(target_asset).write_bytes(base)
            self._mod_file(target_asset).write_bytes(current)
            existing.animations = sets
            self._save_state()
            self._invalidate_roster(target_asset)
            if apply:
                self.rebuild_mod_pak()
            return existing

        if target_asset not in self.archive:
            raise ModManagerError(f"{target_asset} is not in the game paks")
        return self.edit_player(target_asset,
                                dict(existing.edits) if existing is not None else {},
                                dict(existing.identity) if existing is not None else {},
                                label=existing.label if existing is not None else "",
                                apply=apply, animations=sets)

    # ------------------------------------------------ moves from PG2

    @property
    def _moves_path(self) -> Path:
        return self.data_dir / "mods" / "moves.json"

    def _move_file(self, path: str) -> Path:
        return self.data_dir / "mods" / "moves" / f"{path}.uasset"

    @staticmethod
    def _content_path(asset: str) -> str:
        return asset.removeprefix(crossmoves.PG1_ROOT).removesuffix(".uasset")

    def _load_moves(self) -> None:
        try:
            rows = json.loads(self._moves_path.read_text(encoding="utf-8"))["moves"]
            rows = [r for r in rows if all(self._move_file(f).is_file() for f in r["files"])]
        except (OSError, ValueError, KeyError, TypeError):
            rows = []
        self._moves = crossmoves.MoveSet(rows)

    def _save_moves(self) -> None:
        folder = self.data_dir / "mods" / "moves"
        used = {self._move_file(f) for f in self._moves.files()}
        for path in folder.rglob("*.uasset") if folder.is_dir() else ():
            if path not in used:
                path.unlink(missing_ok=True)
        if not self._moves:
            self._moves_path.unlink(missing_ok=True)
            return
        tmp = self._moves_path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"moves": self._moves.rows}, indent=1), encoding="utf-8")
        os.replace(tmp, self._moves_path)

    def game_moves(self) -> crossmoves.Game:
        """This game's animations and move lists."""
        if self._game_moves is None:
            self._game_moves = crossmoves.Game(self.archive)
        return self._game_moves

    def _built_moves(self, files: dict[str, bytes]) -> dict[str, bytes]:
        """What imported moves add to the pak whose other files are `files`."""
        if not self._moves:
            return {}
        root = crossmoves.PG1_ROOT

        def read(path: str) -> bytes:
            asset = f"{root}{path}.uasset"
            return files.get(asset) or self.archive.read(asset)

        changed = [self._content_path(a) for a in files if roster.is_player_asset(a)]
        try:
            built = self._moves.build(self.game_moves(), read, changed)
        except (crossmoves.CrossError, upackage.PackageError, KeyError) as exc:
            raise ModManagerError(f"the imported moves could not be built: {exc}") from exc
        built.update({p: self._move_file(p).read_bytes() for p in self._moves.files()})
        return {f"{root}{p}.uasset": data for p, data in built.items()}

    def imported_moves(self) -> list[dict]:
        return [dict(r) for r in self._moves.rows]

    def import_move(self, source: crossmoves.Game, move: crossmoves.Move, players=(),
                    share: float = 0.5, instead_of: crossmoves.Move | None = None,
                    apply: bool = True) -> list[str]:
        """Bring a PG2 move over, for chosen players or in place of a move everyone has.

        `players` are player assets. Returns notes on what could not be carried.
        """
        try:
            made, notes = self._moves.add(self.game_moves(), source, move,
                                          [self._content_path(p) for p in players], share,
                                          instead_of)
        except (crossmoves.CrossError, upackage.PackageError, KeyError) as exc:
            raise ModManagerError(f"{move.name} could not be brought over: {exc}") from exc
        for path, data in made.items():
            target = self._move_file(path)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        self._save_moves()
        if apply:
            self.rebuild_mod_pak()
        return notes

    def remove_move(self, row_id: str, apply: bool = True) -> bool:
        if not self._moves.remove(row_id):
            return False
        self._save_moves()
        if apply:
            self.rebuild_mod_pak()
        return True

    # ---------------------------------------------------------------- courts

    def put_court(self, court: "courtstore.Court", games=None, progress=None,
                  apply: bool = True) -> None:
        """Add a court, or change one that was added (see `courtstore`)."""
        self.courts.keep(court, games, progress)
        if apply:
            self.rebuild_mod_pak()

    def remove_court(self, stem: str, apply: bool = True) -> None:
        self.courts.remove(stem)
        if apply:
            self.rebuild_mod_pak()

    # ------------------------------------------------------- adding players

    def added_assets(self) -> list[str]:
        """Assets for players this app put in the roster, not shipped ones.

        An added player's textures and materials are added assets too, but they
        are not players and must never reach the roster array, so they are told
        apart by the owner they name.
        """
        return [a for a, m in self._mods.items() if m.is_added_player]

    def added_player_count(self) -> int:
        return sum(not self._mods[a].is_placeholder for a in self.added_assets())

    def added_players(self) -> list[roster.PlayerEntry]:
        """The added players, described the same way shipped ones are."""
        added = set(self.added_assets())
        return [p for p in self.players() if p.asset in added]

    def taken_slots(self) -> set[int]:
        """Every character index in use: shipped, added and removed players'."""
        return rosteradd.used_slots(self.players()) | {
            int(m.added["index"]) for m in self._mods.values() if m.is_placeholder}

    def next_character_slot(self) -> int:
        return rosteradd.next_free_slot(self.players(), self.taken_slots())

    def cut_players(self) -> list[tuple[rosteradd.CutPlayer, bool]]:
        """Players the game shipped art for but never listed, and whether each
        one is already in the roster."""
        taken = self.taken_slots()
        return [(cut, cut.index in taken) for cut in rosteradd.CUT_PLAYERS]

    def appearance_parts(self) -> dict[str, list[appearance.Part]]:
        """The heads, builds and outfits an added player can be assembled from."""
        names = self.archive.names()
        return {"heads": appearance.heads(names),
                "builds": appearance.builds(names),
                "outfits": appearance.outfits(names)}

    def added_companions(self, player_asset: str) -> list[str]:
        """The textures and materials that exist only for one added player."""
        return sorted(a for a, m in self._mods.items()
                      if m.added.get("owner") == player_asset)

    def companion_owner(self, asset: str) -> str:
        record = self._mods.get(asset)
        return record.added.get("owner", "") if record else ""

    def donor_candidates(self) -> list[roster.PlayerEntry]:
        """Players a new one can be cloned from.

        Alternate-team entries are left out: they store almost nothing of their
        own, so a clone of one would inherit its ratings from a base player and
        show an empty editor.
        """
        return [p for p in self.players() if not p.is_variant]

    def add_player(self, donor_asset: str, first_name: str, last_name: str,
                   short_name: str = "", team: str = "", index: int | None = None,
                   rarity: str = "", archetype: str = "",
                   models: dict | None = None, icons: dict | None = None,
                   head_mesh: str = "", body_mesh: str = "", outfit_mesh: str = "",
                   own_art: bool = False, apply: bool = True) -> ModRecord:
        """Put a new player in the roster, cloned from `donor_asset`.

        Two files come out of this: the player's own parameters blueprint, and
        a rewritten `NBDefaultContent` whose roster array now lists it. Both go
        in the override pak, and the second is always rebuilt from the shipped
        original so that adding and removing players compose.
        """
        if index is None:
            index = self.next_character_slot()
        index = int(index)
        taken = self.taken_slots()
        if index in taken:
            raise ModManagerError(
                f"character slot {index:03d} is already taken; "
                f"{self.next_character_slot():03d} is free")
        if team and team not in self.teams():
            raise ModManagerError(f"unknown team {team}")

        request = rosteradd.NewPlayer(
            index=index, first_name=first_name, last_name=last_name,
            short_name=short_name, team=team, rarity=rarity, archetype=archetype,
            models=dict(models or {}), icons=dict(icons or {}))
        if request.asset in self._mods or request.asset in self.archive:
            raise ModManagerError(f"{request.file_name} already exists")

        donor_data = self.read_effective(donor_asset)
        donor = roster.parse_player(donor_data, donor_asset)
        if donor is None:
            raise ModManagerError(f"{donor_asset} is not a player parameters blueprint")

        # A private copy of the donor's materials and card art, so repainting
        # this player's face never touches the player it was cloned from.
        kit = None
        if own_art:
            try:
                kit = appearance.build_kit(self.read_effective, donor,
                                           request.file_name)
            except appearance.AppearanceError as exc:
                raise ModManagerError(f"could not copy the donor's art: {exc}") from exc
            for slot, path in kit.paths.items():
                target = request.icons if slot in roster.ICON_PROPERTIES else request.models
                target.setdefault(slot, path)

        # Chosen parts win over the donor's, and over the kit.
        for key, chosen in ((roster.HEAD_MESH, head_mesh),
                            (roster.BODY_MESH, body_mesh),
                            (roster.OUTFIT_MESH, outfit_mesh)):
            if chosen:
                request.models[key] = (chosen if chosen.startswith("/Game/")
                                       else appearance.soft_path(chosen))

        try:
            data = rosteradd.clone_player(donor_data, donor_asset, request)
        except rosteradd.RosterAddError as exc:
            raise ModManagerError(str(exc)) from exc

        asset = request.asset
        self._added_base_file(asset).write_bytes(data)
        self._mod_file(asset).write_bytes(data)
        self._mods[asset] = ModRecord(
            asset=asset,
            applied_at=time.time(),
            kind=ROSTER,
            label=request.full_name,
            added={
                "donor": donor_asset,
                "index": index,
                "uid": request.uid,
                "first_name": first_name,
                "last_name": last_name,
                "short_name": short_name,
                "team": team,
                "own_art": bool(kit),
            },
        )
        if kit is not None:
            self._store_kit(asset, kit)
        self._sync_roster_list()
        self._save_state()
        self._invalidate_roster(asset)
        if apply:
            self.rebuild_mod_pak()
        return self._mods[asset]

    def player_appearance(self, asset: str) -> dict:
        """Which parts and materials a player wears, ready to preview or clone.

        Resolves the three meshes to pak paths and the five materials to soft
        paths, so the result can be handed straight to `figure_scene` or used
        as the starting point for a new player's appearance.
        """
        player = roster.parse_player(self.read_effective(asset), asset)
        if player is None:
            raise ModManagerError(f"{asset} is not a player parameters blueprint")
        editor = roster.PlayerEditor(self.read_effective(asset), asset)
        out = {
            "head": appearance.asset_of(player.get(roster.HEAD_MESH) or ""),
            "body": appearance.asset_of(player.get(roster.BODY_MESH) or ""),
            "outfit": appearance.asset_of(player.get(roster.OUTFIT_MESH) or ""),
            "skin": player.get(roster.SKIN_MATERIAL) or "",
        }
        out["cloth"] = editor.struct_asset_path(appearance.HOME_OUTFIT,
                                                appearance.CLOTH_MATERIAL)
        out["shoes"] = editor.struct_asset_path(appearance.HOME_OUTFIT,
                                                appearance.SHOES_MATERIAL)
        return out

    def preview_figure(self, look: dict, width: int = 240, height: int = 320,
                       camera=None, draft: bool = False):
        """Render one appearance to an image, for the create-a-player dialog."""
        scene = self.figure_scene(
            head_asset=look.get("head", ""), body_asset=look.get("body", ""),
            outfit_asset=look.get("outfit", ""), skin_material=look.get("skin", ""),
            cloth_material=look.get("cloth", ""), shoes_material=look.get("shoes", ""))
        options = render3d.RenderOptions(supersample=1 if draft else 2)
        return render3d.render(scene, camera or self.figure_camera(scene),
                               width, height, options), scene

    def figure_scene(self, head_asset: str = "", body_asset: str = "",
                     outfit_asset: str = "", skin_material: str = "",
                     cloth_material: str = "", shoes_material: str = ""):
        """One renderable figure assembled from a head, a body and an outfit.

        The three meshes are authored against the same skeleton in the same
        reference pose, so their vertices already line up - the head sits above
        the shoulders without anything being moved. They are concatenated into
        a single scene, each triangle tagged with the texture its material slot
        resolves to, so the preview shows a dressed player rather than three
        untextured shapes.
        """
        import numpy as np

        positions, normals, uvs, indices, triangle_textures = [], [], [], [], []
        textures: list = []
        by_material: dict[str, int] = {}
        offset = 0

        def texture_slot(material_asset: str, fallback: str) -> int:
            """Index into `textures` for a material, loading it at most once."""
            key = material_asset or fallback
            if key in by_material:
                return by_material[key]
            image = None
            try:
                texture_asset = self.resolve_added(appearance.asset_of(key)) if key else ""
                if texture_asset:
                    read = lambda path: self.read_effective(self.resolve_added(path))
                    found = material.base_colour_texture(read, texture_asset)
                    if found:
                        image = self.load_image(self.resolve_added(found))
            except Exception:
                image = None
            by_material[key] = len(textures)
            textures.append(None if image is None
                            else np.asarray(image.convert("RGB"), dtype=np.uint8))
            return by_material[key]

        # An outfit mesh names placeholder materials - `Default_Outfit_Cloth_Mat`
        # and `Default_Outfit_Shoes_Mat` - which the game swaps for the player's
        # own at runtime, and a body mesh names whichever player it was authored
        # from. The preview does the same swap so it shows this player's kit
        # rather than the placeholders'.
        for asset in (body_asset, head_asset, outfit_asset):
            if not asset:
                continue
            try:
                parsed = self.mesh(asset)
            except Exception:
                continue
            lod = parsed.lods[0]
            positions.append(lod.positions)
            normals.append(lod.normals if lod.normals is not None
                           else np.zeros_like(lod.positions))
            uvs.append(lod.uvs[0] if lod.uvs else np.zeros((len(lod.positions), 2),
                                                           dtype=np.float32))
            for section in lod.drawn_sections:
                slot_name = ""
                slot_material = ""
                if 0 <= section.material_index < len(parsed.materials):
                    slot = parsed.materials[section.material_index]
                    slot_name = slot.name or ""
                    resolved = self.resolve_asset(
                        material.package_to_asset(slot.asset)) if slot.asset else ""
                    slot_material = appearance.soft_path(resolved) if resolved else ""

                chosen = slot_material
                if asset == outfit_asset:
                    if "shoes" in slot_name.lower():
                        chosen = shoes_material or slot_material
                    else:
                        chosen = cloth_material or slot_material
                elif "eye" not in slot_name.lower():
                    # Everything on the head and body wears the skin material,
                    # except the eyes, which have one of their own.
                    chosen = skin_material or slot_material
                tris = lod.indices[section.first_triangle:
                                   section.first_triangle + section.num_triangles]
                if not tris.size:
                    continue
                indices.append(tris.astype(np.int64) + offset)
                triangle_textures.append(
                    np.full(len(tris), texture_slot(chosen, slot_material),
                            dtype=np.int32))
            offset += len(lod.positions)

        if not positions:
            raise ModManagerError("nothing to preview")
        return render3d.Scene(
            positions=np.concatenate(positions).astype(np.float32),
            indices=np.concatenate(indices).astype(np.uint32),
            normals=np.concatenate(normals).astype(np.float32),
            uvs=np.concatenate(uvs).astype(np.float32),
            textures=textures,
            triangle_textures=np.concatenate(triangle_textures))

    @staticmethod
    def figure_camera(scene) -> render3d.Camera:
        """A camera looking the player in the face, framed on the whole figure."""
        camera = render3d.Camera()
        camera.yaw = math.radians(35.0)
        camera.pitch = math.radians(6.0)
        camera.frame(*scene.bounds)
        return camera

    def resolve_added(self, asset: str) -> str:
        """Like `resolve_asset`, but an added player's own art counts too."""
        if asset in self._mods:
            return asset
        return self.resolve_asset(asset)

    def add_cut_player(self, cut: rosteradd.CutPlayer, donor_asset: str,
                       apply: bool = True) -> ModRecord:
        """Restore one of the players the game shipped art for but never listed.

        Whatever survived of their own art is used - skin material, and cards
        where they exist - and the donor supplies the rest, head mesh included.
        """
        request = rosteradd.cut_player_request(cut)
        return self.add_player(
            donor_asset=donor_asset,
            first_name=request.first_name, last_name=request.last_name,
            short_name=request.short_name, team=request.team, index=request.index,
            models=request.models, icons=request.icons, apply=apply)

    # ------------------------------------------------------------ PG2 import

    def pg2_players(self, archive) -> list:
        """PG2's players, each flagged `in_pg1` when PG1's roster has the name."""
        from . import pg2
        players = archive.players()
        pg2.mark_in_pg1(players, [p.name for p in self.players()])
        return players

    def head_skin_textures(self, head_asset: str) -> dict[str, str]:
        """The skin material a head mesh wears and its `_D`/`_N`/`_Mars` maps.

        Returns {"material": asset, "D": asset, "N": asset, "Mars": asset},
        leaving out whatever is not found. Eye slots are ignored.
        """
        parsed = self.mesh(head_asset, modded=False)
        out: dict[str, str] = {}
        for slot in parsed.materials:
            if "eye" in (slot.name or "").lower() or not slot.asset:
                continue
            out["material"] = material.package_to_asset(slot.asset)
            break
        if not out:
            return out
        try:
            params = material.texture_parameters(self.read_original(out["material"]))
        except Exception:
            params = []
        for _, texture in params:
            stem = texture.removesuffix(".uasset").lower()
            for suffix, role in (("_d", "D"), ("_n", "N"), ("_mars", "Mars")):
                if stem.endswith(suffix) and role not in out:
                    out[role] = texture
        return out

    def head_tone(self, head_asset: str) -> tuple[float, float, float] | None:
        """Median linear skin colour of a head's base-colour map (small mip)."""
        cache = self.__dict__.setdefault("_head_tones", {})
        if head_asset in cache:
            return cache[head_asset]
        tone = None
        try:
            texture = self.head_skin_textures(head_asset).get("D")
            if texture:
                import numpy as np
                data = self.read_original(texture)
                tex = uasset.parse_texture(data)
                mip = min((m for m in tex.mips if m.width >= 32), key=lambda m: m.width,
                          default=tex.mips[0])
                img = np.asarray(uasset.decode_mip(data, tex, mip).convert("RGB"),
                                 np.float32) / 255.0
                px = img.reshape(-1, 3)
                px = px[px.sum(1) > 0.05]
                lin = np.where(px <= 0.04045, px / 12.92, ((px + 0.055) / 1.055) ** 2.4)
                tone = tuple(float(v) for v in np.median(lin, axis=0))
        except Exception:
            tone = None
        cache[head_asset] = tone
        return tone

    def suggest_pg2_head(self, skin_linear, limit: int = 1) -> list[str]:
        """PG1 heads whose complexion is closest to a PG2 skin colour.

        Matching tone matters because the head mesh carries its own material:
        the body is recoloured to match, but a far-off tone shows at the seams.
        """
        import numpy as np
        target = np.log(np.maximum(np.asarray(skin_linear, np.float32), 1e-4))
        scored = []
        for part in appearance.heads(self.archive.names()):
            tone = self.head_tone(part.asset)
            if tone is None:
                continue
            diff = np.log(np.maximum(np.asarray(tone, np.float32), 1e-4)) - target
            scored.append((float((diff ** 2).sum()), part.asset))
        scored.sort()
        return [asset for _, asset in scored[:limit]]

    def import_pg2_batch(self, archive, players: list,
                         progress: Callable[[int, int, str], bool | None] | None = None
                         ) -> tuple[list[ModRecord], list[tuple[str, str]]]:
        """Import several PG2 players with the single-import defaults.

        Each gets the PG1 head closest to his skin tone, his own head mesh and
        face when PG2 ships one (name and stats only when it does not), his
        PG2 stats, and a kit chosen as for a single import. The pak is built
        once at the end. Returns (records, [(name, error)]).
        """
        from . import pg2port
        done: list[ModRecord] = []
        errors: list[tuple[str, str]] = []
        neutral = (0.35, 0.22, 0.16)        # a mid tone, for players without a face
        for i, player in enumerate(players):
            if progress is not None and progress(i, len(players), player.name) is False:
                break
            try:
                tone = neutral
                if player.textures:
                    tone = pg2port.load_face(archive, player, size=256).skin_linear()
                heads = self.suggest_pg2_head(tone)
                if not heads:
                    raise ModManagerError("no PG1 head to start from")
                own = bool(player.head_mesh)
                from . import pg2_numbers
                done.append(self.import_pg2_player(
                    archive, player, head_asset=heads[0], port_textures=own,
                    port_mesh=own, face_route="own" if own else "repaint", apply=False,
                    jersey_number=pg2_numbers.number_for(player.name)))
                self._players = None
            except Exception as exc:          # one bad player must not stop the rest
                errors.append((player.name, str(exc)))
        if done:
            self.rebuild_mod_pak()
        if progress is not None:
            progress(len(players), len(players), "")
        return done, errors

    def head_users(self, head_asset: str) -> list[str]:
        """Names of roster players whose blueprint wears this head."""
        soft = appearance.soft_path(head_asset)
        users = []
        for p in self.players():
            try:
                player = roster.parse_player(self.read_effective(p.asset), p.asset)
            except Exception:
                continue
            if player is not None and player.get(roster.HEAD_MESH) == soft:
                users.append(p.name)
        return users

    def _pg2_head(self, archive, pg2_player):
        from . import pg2
        if not pg2_player.head_mesh:
            raise ModManagerError(f"{pg2_player.name} has no head mesh in PG2 to project from")
        try:
            return pg2.read_skeletal_lod0(archive.package(pg2_player.head_mesh))
        except pg2.PG2Error as exc:
            raise ModManagerError(f"could not read {pg2_player.name}'s PG2 head: {exc}") from exc

    def port_pg2_head_mesh(self, archive, pg2_player, head_asset: str,
                           dst_asset: str = "", method: str = "transplant"):
        """A PG1 head package with a PG2 head's shape. Writes nothing.

        `method`:

        * "transplant" (default): PG2's own skin geometry - exact shape, closed
          lids, PG2's mouth - re-UV'd into the donor head's UV islands of the
          shared skin/body sheet, cut at and welded to the donor's neck ring
          (every ring vertex is the donor's, exactly), with the donor's eyeballs
          and teeth moved into PG2's sockets and mouth (`pg2port.transplant_head`).
          Pass the result to `port_pg2_face(transplant=...)` to bake the face
          for those UVs.
        * "morph": the older fallback. The donor's topology, UVs and weights are
          kept and pulled onto the PG2 surface by closest point
          (`pg2port.morph_head`). It cannot match features: in game the lids
          read as pulled open and the mouth as gaping.

        Either way the material slots are the donor's (materials are never
        cloned). With `dst_asset` the package is renamed to that path, so the
        donor's owner keeps his own head shape.

        Returns (package bytes, TransplantResult or MorphResult).
        """
        import numpy as np
        from . import pg2port, skelmesh

        pg2_mesh = self._pg2_head(archive, pg2_player)
        data = self.read_original(head_asset)
        try:
            pkg, index, skel = skelmesh.read_package_mesh(data)
        except (skelmesh.SkelError, mesh.MeshError, upackage.PackageError) as exc:
            raise ModManagerError(f"{head_asset} could not be read for a mesh port: {exc}") from exc
        if skel.to_bytes() != pkg.export_blobs[index]:
            raise ModManagerError(f"{head_asset} does not round-trip; refusing to rewrite it")
        lod = skelmesh.decode_lod(skel.lods[0])
        parsed = mesh.parse_mesh(data, head_asset).lods[0]

        if method == "transplant":
            lod["sign"] = np.where(skel.lods[0].vertices[:, 7] > 127, 1, -1)
            try:
                result = pg2port.transplant_head(lod, skel.lods[0].sections, pg2_mesh)
                new = skelmesh.replace_lod0(skel, result.sections)
            except (pg2port.PortError, skelmesh.SkelError) as exc:
                raise ModManagerError(f"could not transplant the PG2 head: {exc}") from exc
            if not result.ring_exact:
                raise ModManagerError("the neck ring could not be matched; refusing to write the head")
            if not all(np.isfinite(s.positions).all() for s in result.sections):
                raise ModManagerError("the transplanted head has invalid vertices")
        elif method == "morph":
            result = pg2port.morph_head(parsed.positions, parsed.normals, parsed.tangents,
                                        parsed.indices, pg2_mesh)
            if result.neck_moved > 1e-4:
                raise ModManagerError("the neck seam moved; refusing to write the head")
            if not np.isfinite(result.positions).all():
                raise ModManagerError("the reshaped head has invalid vertices")
            new = skelmesh.with_lod0_positions(skel, result.positions, result.normals,
                                               result.tangents)
        else:
            raise ModManagerError(f"unknown head port method {method!r}")
        pkg.set_export_blob(index, new.to_bytes())
        if dst_asset:
            appearance._rename_self(pkg, head_asset, dst_asset)
        out = pkg.to_bytes()
        # The result must parse back to the topology just written.
        check = mesh.parse_mesh(out, dst_asset or head_asset).lods[0]
        want = new.lods[0]
        if (check.vertex_count != want.num_vertices
                or not np.array_equal(np.asarray(check.indices).ravel().astype(np.int64),
                                      np.asarray(want.indices).ravel().astype(np.int64))):
            raise ModManagerError("the rewritten head did not parse back")
        return out, result

    def port_pg2_face(self, archive, pg2_player, head_asset: str,
                      port_normals: bool = True, positions=None, transplant=None):
        """Re-project a PG2 face onto a PG1 head's maps. Writes nothing.

        Each texel of the head's skin sheet is mapped through 3D to the closest
        point on the PG2 head (`pg2port.correspond`). Pass `positions` - the
        head's vertices after `port_pg2_head_mesh` reshaped it - and the map is
        exact; without them the PG2 head is fitted onto the PG1 head's shape
        (scale + translation ICP on the face) first.

        With `transplant` (the result of `port_pg2_head_mesh(method=
        "transplant")`) the head region of the sheet is instead baked for the
        transplanted head's own UVs (`pg2port.bake_transplant`): exact, since
        that head is PG2's geometry.

        Returns (PortedTextures, {"D"/"N"/"Mars": pg1 texture asset}).
        """
        import numpy as np
        from . import pg2port

        targets = self.head_skin_textures(head_asset)
        if "D" not in targets:
            raise ModManagerError(f"could not find the skin textures of {head_asset}")
        if transplant is not None:
            donor = {role: self.load_image(asset, modded=False)
                     for role, asset in targets.items() if role in ("D", "N", "Mars")}
            parsed = self.mesh(head_asset, modded=False)
            face = pg2port.load_face(archive, pg2_player, size=1024)
            ported = pg2port.bake_transplant(face, transplant, parsed.lods[0].uvs[0],
                                             donor.get("D"), donor.get("N"), donor.get("Mars"),
                                             port_normals=port_normals)
            return ported, {k: v for k, v in targets.items() if k != "material"}
        pg2_mesh = self._pg2_head(archive, pg2_player)

        parsed = self.mesh(head_asset, modded=False)
        lod = parsed.lods[0]
        tris = [lod.indices[s.first_triangle:s.first_triangle + s.num_triangles]
                for s in lod.drawn_sections
                if 0 <= s.material_index < len(parsed.materials)
                and "eye" not in (parsed.materials[s.material_index].name or "").lower()]
        if not tris or not lod.uvs:
            raise ModManagerError(f"{head_asset} has no skin section to paint")
        verts = lod.positions if positions is None else np.asarray(positions, np.float32)
        # Teeth, tongue and eyes are separate shells; leave the donor's own there.
        skin_tris = pg2port.main_surface(verts, np.concatenate(tris))
        donor = {role: self.load_image(asset, modded=False)
                 for role, asset in targets.items() if role in ("D", "N", "Mars")}
        size = donor["D"].width
        corr = pg2port.correspond(verts, lod.uvs[0], skin_tris, pg2_mesh, size,
                                  align=positions is None)
        face = pg2port.load_face(archive, pg2_player, size=max(512, min(size, 1024)))
        ported = pg2port.port_textures(face, corr, donor.get("D"), donor.get("N"),
                                       donor.get("Mars"), port_normals=port_normals)
        return ported, {k: v for k, v in targets.items() if k != "material"}

    def team_outfit_sources(self, team: str) -> list[roster.PlayerEntry]:
        """PG1 players on `team` who wear their own outfit (variants skipped)."""
        return [p for p in self.players() if p.team == team and not p.is_variant]

    def pg2_team_outfit(self, team: str, size: str = "", frame: str = "",
                        kit_hint: str = "", source_asset: str = "",
                        prefer: set | None = None, number: str = "") -> dict:
        """The outfit an imported player should wear, borrowed from a PG1 player.

        PG1 dresses a player through his blueprint: the outfit mesh (which must
        fit the build) and the home / away cloth and shoe materials. A player
        on the same team is picked - same build first, then one named in
        `prefer` (players whose PG2 counterpart wears the same kit), then one
        whose cloth material names `kit_hint`, then by name - unless
        `source_asset` names one. Returns {"player": name,
        "asset": blueprint, "outfit": mesh asset, "models": {struct.field: path}}
        or {} when the team has nobody to borrow from.
        """
        if source_asset:
            candidates = [p for p in self.players() if p.asset == source_asset]
        else:
            candidates = self.team_outfit_sources(team) if team else []
            # Only players wearing the kit the game shipped them in: an edited
            # or added player may wear anything (seen: a Timberwolves entry in
            # a Knicks kit, which an import then copied).
            shipped = [p for p in candidates if p.asset not in self._mods]
            candidates = shipped or candidates
        parts = self.appearance_parts()
        scored = []
        for p in candidates:
            try:
                look = self.player_appearance(p.asset)
            except ModManagerError:
                continue
            outfit_part = next((o for o in parts["outfits"] if o.asset == look.get("outfit")), None)
            body_part = appearance.build_of(look.get("body", ""), parts["builds"])
            if not look.get("cloth"):
                continue
            score = 0
            if body_part is not None and body_part.size == size and body_part.frame == frame:
                score += 4
            elif body_part is not None and body_part.frame == frame:
                score += 2
            if prefer and p.name in prefer:
                score += 3
            if kit_hint and kit_hint.lower() in (look.get("cloth") or "").lower():
                score += 1
            scored.append((-score, p.name, p, look, outfit_part))
        if not scored:
            return {}
        scored.sort(key=lambda s: (s[0], s[1]))
        _, _, p, look, outfit_part = scored[0]
        if number and not source_asset:
            # The new number is painted onto the borrowed kit, which only works
            # where the kit's own numbers can be read: try it in memory and
            # take the best-ranked kit that re-letters cleanly.
            for entry in scored:
                try:
                    self.own_jersey_art(entry[2].asset, number=number)
                except Exception:
                    continue
                _, _, p, look, outfit_part = entry
                break
        editor = roster.PlayerEditor(self.read_effective(p.asset), p.asset)
        models = {}
        for struct_key in appearance.OUTFIT_STRUCTS:
            for field_key in appearance.OUTFIT_FIELDS:
                try:
                    value = editor.struct_asset_path(struct_key, field_key)
                except Exception:
                    value = ""
                if value:
                    models[f"{struct_key}.{field_key}"] = value
        outfit = look.get("outfit", "")
        # The outfit mesh has to fit the new player's build; take the same
        # family in the right size when the source wears a different build.
        if outfit_part is not None and size and frame:
            fits = appearance.outfits_for(parts["outfits"], size, frame)
            same = next((o for o in fits if o.family == outfit_part.family), None)
            outfit = same.asset if same is not None else outfit
        return {"player": p.name, "asset": p.asset, "outfit": outfit, "models": models}

    def add_pg2_player(self, archive, parameters: str, donor_asset: str = "",
                       index: int | None = None, team: str | None = None,
                       stats: bool = True, apply: bool = True, progress=None,
                       items=()) -> ModRecord:
        """Add a PG2 player as a new one who looks as he does in PG2.

        `parameters` is his PG2 blueprint. His name, team and ratings come from
        it too; `donor_asset` supplies what PG2 has no equal of (tendencies,
        unlock rules, moves).
        """
        from . import pg2, pg2look

        details = pg2look.Blueprint(archive, parameters)
        first, last = roster.split_name(str(details.get("CharacterName") or
                                            pg2.pretty_name(parameters.rsplit("/", 1)[-1])).strip())
        if team is None:
            team = str(details.get("Team") or "").rsplit("/", 1)[-1].removesuffix("_C")
            if team not in self.teams():        # no team, but perhaps a team's kit
                kit = _pg2_kit(_pg2_chest_path(details.get("DefaultOutfitChestMaterial")))
                team = KIT_TEAMS.get(kit.split("_")[0], "")
            team = team if team in self.teams() else ""
        record = self.add_player(donor_asset or PG2_DEFAULT_DONOR, first, last,
                                 short_name=str(details.get("ShortCharacterName") or ""),
                                 team=team, index=index, apply=False)
        asset = record.asset
        try:
            if stats:
                stored = roster.parse_player(self.read_effective(asset), asset)
                edits = {k: v for k, v in pg2.pg1_stat_edits(details).items()
                         if k in stored.by_name and stored.by_name[k].editable}
                self.edit_player(asset, edits=edits, apply=False)
            self.wear_pg2_player(asset, archive, parameters, apply=False,
                                 progress=progress, items=items)
        except Exception:
            self.restore(asset, apply=False)        # never leave him half made
            raise
        if apply:
            self.rebuild_mod_pak()
        return self._mods[asset]

    def import_pg2_player(self, archive, pg2_player, donor_asset: str = "",
                          head_asset: str = "", port_textures: bool = True,
                          port_normals: bool = True, port_stats: bool = True,
                          port_mesh: bool = True, outfit_source: str = "",
                          index: int | None = None, apply: bool = True,
                          mesh_method: str = "transplant", jersey_number: str = "",
                          jersey_route: str = "child", face_route: str = "own",
                          animations: dict[str, str] | None = None) -> ModRecord:
        """Add a PG2 player to PG1: name, team, stats, kit, head shape and face.

        `donor_asset` is the blueprint cloned for every property PG2 does not
        supply (defaults to Anfernee Hardaway, who stores every field).

        `head_asset` is the PG1 head used as the base. With `port_mesh` the
        player gets his **own head package** at `Players/<file>/<file>_Head`:
        by default (`mesh_method="transplant"`) PG2's own head geometry fitted
        into that head's UV islands, neck ring and material slots; with
        `mesh_method="morph"` the older fallback, the donor head reshaped onto
        the PG2 surface. Either way the donor head's owner keeps his shape.

        `face_route` says where the ported face is painted:

        * "own" (default, needs the own head): new `_D`/`_N`/`_Mars` textures in
          the player's folder and `<file>_Head_Mat`, a child instance of the
          donor head's shipped skin material (no shader map; full material
          clones crash PG1) overriding only those textures. His head mesh and
          body skin (`SkinMaterialInstanceAP`) wear it, so the shared head/body
          sheet is his alone and the donor's textures are never touched.
        * "repaint": the older fallback. The donor head's shipped textures are
          repainted in place, so the donor's owner shows the new face too.

        The jersey: PG2's team picks a PG1 player on the same team (or
        `outfit_source`, a PG1 blueprint) whose outfit mesh and home / away
        cloth and shoe materials are copied. With `jersey_number` he then gets
        a jersey of his own (`give_own_jersey`, by `jersey_route`): that kit
        re-lettered with his surname and number.
        """
        import tempfile
        from . import pg2, pg2port

        donor_asset = donor_asset or PG2_DEFAULT_DONOR
        details = pg2.player_details(archive, pg2_player)
        full = str(details.get("CharacterName") or pg2_player.name).strip()
        first, last = roster.split_name(full)
        short = str(details.get("ShortCharacterName") or "")
        team = str(details.get("Team") or "").removesuffix("_C")
        if team not in self.teams():
            # Some PG2 players name no team but wear a team's kit
            # ("..._ATL_2007_Shirt..."): take the team from the kit's code.
            code = _pg2_kit(_pg2_chest(details)).split("_")[0]
            team = KIT_TEAMS.get(code, "")
        if team not in self.teams():
            from . import pg2_numbers
            team = pg2_numbers.team_for(pg2_player.name)
        if team not in self.teams():
            team = ""
        port_mesh = port_mesh and bool(pg2_player.head_mesh)
        if face_route not in ("own", "repaint"):
            raise ModManagerError(f"unknown face route {face_route!r}")
        if face_route == "own" and port_textures and not port_mesh:
            raise ModManagerError("a face of his own needs his own head mesh; "
                                  "port the head mesh or use face_route='repaint'")

        face = None
        if not head_asset:
            face = pg2port.load_face(archive, pg2_player, size=256)
            picks = self.suggest_pg2_head(face.skin_linear())
            if not picks:
                raise ModManagerError("no PG1 head could be matched; choose one")
            head_asset = picks[0]
        skin = self.head_skin_textures(head_asset).get("material", "")

        body = outfit = ""
        size = frame = ""
        parts = self.appearance_parts()
        m = re.search(r"(Small|Medium|Tall)(Slim|Strong)", str(details.get("BodyType", "")))
        if m:
            size, frame = m.group(1)[0], m.group(2)
            build = next((b for b in parts["builds"]
                          if b.size == size and b.frame == frame), None)
            if build is not None:
                body = build.asset

        models: dict[str, str] = {}
        if skin:
            models[roster.SKIN_MATERIAL] = appearance.soft_path(skin)
        chest = _pg2_chest(details)
        kit = _pg2_kit(chest)
        prefer = set()
        if kit and team and not outfit_source:
            # Team-mates whose PG2 selves wear the same kit (e.g. CHI_1992)
            # are the right era: Pippen rather than Wade for Jordan.
            names = {p.name for p in self.team_outfit_sources(team)}
            for other in archive.players():
                if other.name in names:
                    try:
                        if _pg2_kit(_pg2_chest(pg2.player_details(archive, other))) == kit:
                            prefer.add(other.name)
                    except Exception:
                        pass
        kit_source = self.pg2_team_outfit(team, size, frame, kit,
                                          source_asset=outfit_source, prefer=prefer,
                                          number=jersey_number)
        notes: list[str] = []
        if kit_source:
            outfit = kit_source["outfit"]
            models.update(kit_source["models"])
        else:
            notes.append(f"no PG1 player on {team or 'that team'} to borrow a kit from; "
                         "the donor's kit is kept")
        if body and not outfit:
            fits = appearance.outfits_for(parts["outfits"], size, frame)
            outfit = fits[0].asset if fits else ""
            if not outfit:
                body = ""          # keep the donor's matched body and outfit

        index = int(index) if index is not None else self.next_character_slot()
        file_name = rosteradd.file_name_for(index, first, last)

        head_data = morph = None
        own_head = ""
        if port_mesh:
            own_head = (f"NBAPlaygrounds/Content/Characters/Models/Players/{file_name}/"
                        f"{file_name}_Head.uasset")
            if own_head in self._mods or own_head in self.archive:
                raise ModManagerError(f"{own_head} already exists")
            head_data, morph = self.port_pg2_head_mesh(archive, pg2_player, head_asset,
                                                       dst_asset=own_head, method=mesh_method)

        record = self.add_player(
            donor_asset, first, last, short_name=short, team=team, index=index,
            models=models, head_mesh=own_head or head_asset, body_mesh=body,
            outfit_mesh=outfit, apply=False)
        asset = record.asset

        if head_data is not None:
            self._added_base_file(own_head).write_bytes(head_data)
            self._mod_file(own_head).write_bytes(head_data)
            parsed = mesh.parse_mesh(head_data, own_head)
            self._mods[own_head] = ModRecord(
                asset=own_head, applied_at=time.time(), kind=MESH,
                label="Head (PG2 shape)", pixel_format=parsed.kind,
                width=parsed.vertex_count, height=parsed.triangle_count,
                added={"owner": asset, "part": "Head (PG2 shape)"})

        if port_stats:
            edits = pg2.pg1_stat_edits(details)
            stored = roster.parse_player(self.read_effective(asset), asset)
            edits = {k: v for k, v in edits.items()
                     if stored is not None and k in stored.by_name
                     and stored.by_name[k].editable}
            if edits:
                try:
                    self.edit_player(asset, edits=edits, apply=False)
                except ModManagerError as exc:
                    notes.append(f"stats not applied: {exc}")

        face_assets: list[str] = []
        own_face: dict = {}
        coverage = 0.0
        if port_textures and pg2_player.head_mesh:
            ported, targets = self.port_pg2_face(
                archive, pg2_player, head_asset, port_normals=port_normals,
                positions=morph.positions if morph is not None and mesh_method == "morph" else None,
                transplant=morph if morph is not None and mesh_method == "transplant" else None)
            coverage = ported.coverage
            images = {"D": ported.diffuse, "N": ported.normal, "Mars": ported.mars}
            if face_route == "own":
                own_face = self._give_own_head_material(
                    asset, own_head, skin,
                    images={r: i for r, i in images.items() if r in targets})
                face_assets = [own_face["textures"][r] for r in ("D", "N", "Mars")
                               if r in own_face["textures"] and images.get(r) is not None]
            folder = Path(tempfile.mkdtemp(prefix="nbapg_pg2_"))
            try:
                for role, image in (images.items() if face_route == "repaint" else ()):
                    if image is None or role not in targets:
                        continue
                    png = folder / f"{role}.png"
                    image.save(png)
                    self.import_image(targets[role], png, apply=False)
                    face_assets.append(targets[role])
            finally:
                shutil.rmtree(folder, ignore_errors=True)

        jersey_info = {}
        if jersey_number and kit_source:
            try:
                jersey_info = self.give_own_jersey(asset, number=jersey_number, name=last,
                                                   route=jersey_route, apply=False)
            except ModManagerError as exc:
                notes.append(f"own jersey not made: {exc}")

        # Optional signature moves: action -> the PG1 player to copy them from.
        by_source: dict[str, list[str]] = {}
        for action, source in (animations or {}).items():
            if source:
                by_source.setdefault(source, []).append(action)
        for source, actions in by_source.items():
            try:
                self.copy_animation_set(asset, source, actions, apply=False)
            except ModManagerError as exc:
                notes.append(f"animations not copied from {source.rsplit('/', 1)[-1]}: {exc}")

        record = self._mods[asset]
        record.added["pg2"] = {
            "folder": pg2_player.folder,
            "head": head_asset,
            "own_head": own_head,
            "head_moved_cm": round(morph.moved, 2) if morph is not None else 0.0,
            "head_method": mesh_method if morph is not None else "",
            "head_users": [n for n in self.head_users(head_asset) if n != full]
                          if face_assets and not own_face else [],
            "face_route": ("own" if own_face else "repaint") if face_assets else "",
            "own_face": own_face.get("material", ""),
            "face_textures": face_assets,
            "face_coverage": round(coverage, 3),
            "kit_from": kit_source.get("player", "") if kit_source else "",
            "own_jersey": bool(jersey_info),
            "notes": notes,
        }
        self._save_state()
        if apply:
            self.rebuild_mod_pak()
        return record

    # ------------------------------------------------------------ own face

    def _set_skin_material(self, asset: str, soft: str) -> None:
        """Point an added player's body skin at `soft`, in baseline and current."""
        def repoint(data: bytes) -> bytes:
            editor = roster.PlayerEditor(data, asset)
            editor.set_asset_path(roster.SKIN_MATERIAL, soft)
            return editor.to_bytes()

        current = repoint(self.read_effective(asset))
        base = repoint(self.read_original(asset))
        self._added_base_file(asset).write_bytes(base)
        self._mod_file(asset).write_bytes(current)
        self._invalidate_roster(asset)

    def _give_own_head_material(self, asset: str, own_head: str, skin_material: str,
                                images: dict | None = None) -> dict:
        """Give an added player's own head a skin material of his own.

        The head (and the body, through `SkinMaterialInstanceAP`) wears the
        donor head's skin material, whose `_D`/`_N`/`_Mars` sheet holds both
        the head and the body islands. This clones those three textures into
        the player's folder and makes `<file>_Head_Mat`, a child instance of the
        donor's shipped material (no shader map, `jersey.child_material`) that
        overrides only the textures. The player's head mesh and body skin are
        repointed at it, so the donor's shipped textures are left alone.

        `images` ({"D"/"N"/"Mars": PIL image}) is painted into the new
        textures. Without it they start as the donor's *current* textures
        (lossless), which is how an earlier repaint is moved over.
        Returns {"material": asset, "textures": {role: asset}}.
        """
        import tempfile

        targets = {k: v for k, v in self.head_skin_textures(own_head).items()
                   if k in ("D", "N", "Mars")}
        if not targets:
            raise ModManagerError(f"could not find the skin textures of {skin_material}")
        stem = asset.rsplit("/", 1)[-1].removesuffix(".uasset")
        folder = f"{appearance.PLAYER_MODELS_DIR}{stem}/"
        dst_mat = f"{folder}{stem}_Head_Mat.uasset"
        owned = {role: f"{folder}{stem}_Head_{role}.uasset" for role in targets}
        for dst in [dst_mat, *owned.values()]:
            if dst in self._mods or dst in self.archive:
                raise ModManagerError(f"{dst} already exists")
        if own_head not in self._mods:
            raise ModManagerError(f"{own_head} is not the player's own head")

        texture_map = {targets[role]: owned[role] for role in targets}
        try:
            mat_data = jersey_art.child_material(self.read_original(skin_material),
                                                 skin_material, dst_mat, texture_map)
            head_base = jersey_art.repoint_import(self.read_original(own_head),
                                                  skin_material, dst_mat)
            head_current = jersey_art.repoint_import(self.read_effective(own_head),
                                                     skin_material, dst_mat)
        except (jersey_art.JerseyError, appearance.AppearanceError) as exc:
            raise ModManagerError(f"own head material: {exc}") from exc

        files = {dst_mat: (mat_data, mat_data)}
        for role, src in targets.items():
            base = appearance.clone_texture(self.read_original(src), src, owned[role])
            current = (base if images is not None
                       else appearance.clone_texture(self.read_effective(src), src, owned[role]))
            files[owned[role]] = (base, current)
        for dst, (base, current) in files.items():
            self._added_base_file(dst).write_bytes(base)
            self._mod_file(dst).write_bytes(current)
            label = "Head material" if dst == dst_mat else "Head texture"
            self._mods[dst] = ModRecord(
                asset=dst, applied_at=time.time(),
                kind=MATERIAL if dst == dst_mat else TEXTURE, label=label,
                added={"owner": asset, "part": label})

        self._added_base_file(own_head).write_bytes(head_base)
        self._mod_file(own_head).write_bytes(head_current)
        self._mesh_cache = None
        self._set_skin_material(asset, appearance.soft_path(dst_mat))

        if images:
            tmp = Path(tempfile.mkdtemp(prefix="nbapg_face_"))
            try:
                for role, image in images.items():
                    if image is None or role not in owned:
                        continue
                    png = tmp / f"{role}.png"
                    image.save(png)
                    self.import_image(owned[role], png, apply=False)
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
        return {"material": dst_mat, "textures": owned}

    def move_face_to_own_material(self, asset: str, apply: bool = True) -> dict:
        """Move an earlier PG2 import's repainted face onto a material of his own.

        For a player imported before own head materials existed: his face was
        painted over the donor head's shipped textures. Those repaints are
        copied byte for byte into new textures of his own, his head and body
        are pointed at a child material that uses them, and the donor's three
        textures are restored to the shipped ones. Nothing else changes - not
        his slot, UID, stats or jersey.
        """
        record = self._mods.get(asset)
        info = (record.added.get("pg2") if record is not None else None) or {}
        own_head = info.get("own_head", "")
        if not own_head or own_head not in self._mods:
            raise ModManagerError("the player has no head mesh of his own")
        if info.get("own_face"):
            raise ModManagerError("the player already has his own head material")
        skin = self.head_skin_textures(own_head).get("material", "")
        if not skin or skin not in self.archive:
            raise ModManagerError("the player's head does not wear a shipped skin material")
        shared = list(info.get("face_textures") or [])
        result = self._give_own_head_material(asset, own_head, skin, images=None)
        for texture in shared:
            if texture in self._mods and texture in self.archive:
                self.restore(texture, apply=False)
        info.update({"own_face": result["material"],
                     "face_textures": list(result["textures"].values()),
                     "head_users": [], "face_route": "own"})
        record.added["pg2"] = info
        self._save_state()
        self._invalidate_roster(asset)
        if apply:
            self.rebuild_mod_pak()
        return {**result, "restored": shared}

    def _store_kit(self, player_asset: str, kit: appearance.AppearanceKit) -> None:
        """Register an added player's own textures and materials as mods.

        Each one is stored twice, as every added asset is: the clone it began
        as, which stands in for a shipped original, and the current version the
        pak is built from. Repainting a face then reads and reverts exactly the
        way editing a shipped texture does.
        """
        for companion, data in kit.files.items():
            if companion in self._mods or companion in self.archive:
                raise ModManagerError(f"{companion} already exists")
            self._added_base_file(companion).write_bytes(data)
            self._mod_file(companion).write_bytes(data)
            self._mods[companion] = ModRecord(
                asset=companion,
                applied_at=time.time(),
                kind=MATERIAL if companion in kit.materials else TEXTURE,
                label=kit.labels.get(companion, ""),
                added={"owner": player_asset, "part": kit.labels.get(companion, "")},
            )

    def _heal_cloned_materials(self) -> int:
        """Replace full copies of shipped materials with small child instances.

        Before 2026-12-21 a new player's own art held full copies, compiled
        shaders and all, and a match with such a player never finished loading
        (see `appearance.own_material`). Returns how many were replaced; one
        whose shipped material cannot be found is left alone.
        """
        healed = 0
        for asset, record in self._mods.items():
            if record.kind != MATERIAL or not record.is_added_art:
                continue
            for path in (self._mod_file(asset), self._added_base_file(asset)):
                try:
                    if path.stat().st_size < FULL_MATERIAL_BYTES:
                        continue
                    data = path.read_bytes()
                    source = self._material_copied_from(data, record)
                    if not source:
                        continue
                    shipped = self.archive.read(source)
                    textures = dict(zip(
                        (t for _, t in material.texture_parameters(shipped)),
                        (t for _, t in material.texture_parameters(data))))
                    path.write_bytes(appearance.own_material(
                        shipped, source, asset, textures))
                except (OSError, ValueError, struct.error):
                    continue
                healed += path == self._mod_file(asset)
        return healed

    def _heal_cloned_textures(self) -> int:
        """Correct the mip positions in textures copied before 2026-12-22.

        See `uasset.restore_offsets`. Returns how many were repaired.
        """
        healed = 0
        for asset, record in self._mods.items():
            if record.kind != TEXTURE:
                continue
            for path in (self._mod_file(asset), self._added_base_file(asset)):
                try:
                    data = path.read_bytes()
                    fixed = uasset.restore_offsets(data)
                    if fixed is data:
                        continue
                    path.write_bytes(fixed)
                except (OSError, ValueError, struct.error):
                    continue
                healed += path == self._mod_file(asset)
        return healed

    def _material_copied_from(self, data: bytes, record: ModRecord) -> str:
        """The shipped material a full copy was made of, or "".

        Copying only renames, so the copy's one export is byte for byte the
        original's. The player's donor is tried first; a recovered player has
        none on record, and then every shipped player material is compared.
        """
        blob = upackage.read_package(data).export_blobs[0]
        owner = self._mods.get(record.added.get("owner", ""))
        donor = owner.added.get("donor", "") if owner is not None else ""
        likely: list[str] = []
        if donor in self.archive:
            player = roster.parse_player(self.archive.read(donor), donor)
            if player is not None:
                likely = [appearance.asset_of(path)
                          for path in appearance.donor_paths(player).values()]
        folder = appearance.PLAYER_MODELS_DIR
        others = (n for n in self.archive.names() if n.startswith(folder)
                  and FULL_MATERIAL_BYTES < self.archive.size_of(n)
                  and "mat" in n.rsplit("/", 1)[-1].lower())
        for source in itertools.chain(likely, others):
            if source not in self.archive:
                continue
            package = upackage.read_package(self.archive.read(source))
            if len(package.exports) == 1 and package.export_blobs[0] == blob:
                return source
        return ""

    # ------------------------------------------------------------ own jersey

    def _cloth_textures(self, material_asset: str) -> dict[str, str]:
        """A jersey material's textures by role: "D" colour, "N" normal, "M" MARS."""
        roles: dict[str, str] = {}
        for _, texture in material.texture_parameters(self.read_effective(material_asset)):
            leaf = texture.rsplit("/", 1)[-1].removesuffix(".uasset").lower()
            role = "N" if leaf.endswith("_n") else "M" if "mars" in leaf else "D"
            roles.setdefault(role, texture)
        return roles

    def _kit_art(self, material_asset: str, name: str = "",
                 number: str = "") -> "jersey_art.KitArt | None":
        try:
            roles = self._cloth_textures(material_asset)
            if set(roles) != {"D", "N", "M"}:
                return None
            images = {role: self.load_image(texture, modded=texture in self._mods)
                      for role, texture in roles.items()}
        except Exception:
            return None
        return jersey_art.KitArt.from_images(images, name=name, number=number)

    def _cloth_materials(self, asset: str) -> dict[str, str]:
        """A player's {"home": material asset, "away": material asset}."""
        editor = roster.PlayerEditor(self.read_effective(asset), asset)
        out = {}
        for side, struct_key in (("home", appearance.HOME_OUTFIT),
                                 ("away", appearance.AWAY_OUTFIT)):
            try:
                path = editor.struct_asset_path(struct_key, appearance.CLOTH_MATERIAL)
            except Exception:
                path = ""
            if path:
                out[side] = appearance.asset_of(path)
        return out

    def own_jersey_art(self, asset: str, number: str = "", name: str = "",
                       numbers: dict[str, str] | None = None) -> dict:
        """The player's current home and away kits re-lettered; nothing is stored.

        Glyphs are borrowed from team-mates on the same jersey template (every
        player on the team, labelled by surname; digits only from those whose
        number is in `numbers` or `jersey.KNOWN_NUMBERS`), so the new name and
        number come out in the kit's own font. A digit nobody supplies is
        drawn. Returns {side: (KitArt, notes)}.
        """
        known = dict(jersey_art.KNOWN_NUMBERS)
        known.update(numbers or {})
        entry = next((p for p in self.players() if p.asset == asset), None)
        if entry is None:
            raise ModManagerError(f"{asset} is not in the roster")
        materials = self._cloth_materials(asset)
        team = [p for p in self.players() if p.team == entry.team and p.asset != asset]
        worn = {p.asset: self._cloth_materials(p.asset) for p in team}
        result = {}
        for side, material_asset in materials.items():
            owner = next((p for p in team if worn[p.asset].get(side) == material_asset), None)
            donor = self._kit_art(material_asset,
                                  name=owner.last_name if owner else "",
                                  number=known.get(owner.name, "") if owner else "")
            if donor is None:
                raise ModManagerError(f"{material_asset} is not a three-texture jersey")
            others = []
            for p in team:
                other = worn[p.asset].get(side)
                if not other or other == material_asset:
                    continue
                art = self._kit_art(other, name=p.last_name, number=known.get(p.name, ""))
                if art is not None:
                    others.append(art)
            try:
                result[side] = jersey_art.make(donor, others, name=name, number=number)
            except jersey_art.JerseyError as exc:
                raise ModManagerError(f"{side} jersey: {exc}") from exc
        return result

    def _swap_cloth(self, asset: str, materials: dict[str, str]) -> None:
        """Point a player's cloth slots at `materials`, in baseline and current file.

        Both, so the jersey is part of who the added player is rather than an
        edit that reverting his attributes would undo.
        """
        def repoint(data: bytes) -> bytes:
            editor = roster.PlayerEditor(data, asset)
            for side, mat in materials.items():
                struct_key = appearance.HOME_OUTFIT if side == "home" else appearance.AWAY_OUTFIT
                editor.set_struct_asset_path(struct_key, appearance.CLOTH_MATERIAL,
                                             appearance.soft_path(mat))
            return editor.to_bytes()

        current = repoint(self.read_effective(asset))
        base = repoint(self.read_original(asset))
        self._added_base_file(asset).write_bytes(base)
        self._mod_file(asset).write_bytes(current)
        self._invalidate_roster(asset)

    def give_own_jersey(self, asset: str, number: str = "", name: str = "",
                        route: str = "child", single_side: str = "away",
                        numbers: dict[str, str] | None = None,
                        art: dict | None = None, apply: bool = True) -> dict:
        """Give an added player a jersey of his own, with his name and number.

        The player's current home and away kits (usually a team-mate's) are
        re-lettered by `own_jersey_art`, then worn one of two ways
        (`jersey.ROUTES`):

        - "child": new texture packages in the player's folder plus, per side,
          a small material instance whose parent is the kit he wore before.
          No shader map is copied. Not yet proven in game.
        - "commentator": the courtside commentator's shipped jersey textures
          are repainted with the `single_side` kit and both of the player's
          cloth slots point at the commentator's shipped material. Nothing new
          is created, so it loads like any texture mod.

        `art` may carry a ready `own_jersey_art` result. Returns a summary,
        also kept as the player's `added["jersey"]`.
        """
        import tempfile

        record = self._mods.get(asset)
        if record is None or not record.is_added_player:
            raise ModManagerError("only an added player can be given his own jersey")
        if route not in jersey_art.ROUTES:
            raise ModManagerError(f"unknown jersey route {route!r}")
        if record.added.get("jersey"):
            raise ModManagerError("the player already has his own jersey")
        entry = next((p for p in self.players() if p.asset == asset), None)
        name = name or record.added.get("last_name") or (entry.last_name if entry else "")
        materials = self._cloth_materials(asset)
        if not materials:
            raise ModManagerError("the player has no jersey materials to start from")
        if any(m not in self.archive for m in materials.values()):
            # A cloned jersey (own_art) is a full copy of a shipped one, shader
            # map and all - the kind that crashed the game. Start from the
            # donor's shipped jersey instead, so the clone is never worn.
            donor = record.added.get("donor", "")
            shipped = self._cloth_materials(donor) if donor else {}
            for side, mat in list(materials.items()):
                if mat not in self.archive:
                    if shipped.get(side) not in self.archive:
                        raise ModManagerError(f"no shipped {side} jersey to start from")
                    materials[side] = shipped[side]
            self._swap_cloth(asset, materials)
            art = None
        art = art or self.own_jersey_art(asset, number=number, name=name, numbers=numbers)

        stem = asset.rsplit("/", 1)[-1].removesuffix(".uasset")
        folder = f"{appearance.PLAYER_MODELS_DIR}{stem}/"
        worn: dict[str, str] = {}
        kit = appearance.AppearanceKit()
        paint: dict[str, Image.Image] = {}

        if route == "child":
            for side, parent in materials.items():
                if side not in art:
                    continue
                texture_map = {}
                for role, src in self._cloth_textures(parent).items():
                    suffix = {"D": "D", "N": "N", "M": "Mars"}[role]
                    dst = f"{folder}{stem}_Cloth_{side.title()}_{suffix}.uasset"
                    kit.files[dst] = appearance.clone_texture(self.read_effective(src), src, dst)
                    kit.textures.append(dst)
                    kit.labels[dst] = f"{side.title()} jersey texture"
                    texture_map[src] = dst
                    paint[dst] = art[side][0].images()[role]
                mat = f"{folder}{stem}_Cloth_{side.title()}_Mat.uasset"
                try:
                    kit.files[mat] = jersey_art.child_material(
                        self.read_effective(parent), parent, mat, texture_map)
                except jersey_art.JerseyError as exc:
                    raise ModManagerError(f"{side} jersey material: {exc}") from exc
                kit.materials.append(mat)
                kit.labels[mat] = f"{side.title()} jersey material"
                worn[side] = mat
            for dst in kit.files:
                if dst in self._mods or dst in self.archive:
                    raise ModManagerError(f"{dst} already exists")
        else:
            single = single_side if single_side in art else next(iter(art))
            for role, dst in self._cloth_textures(jersey_art.COMMENTATOR_MATERIAL).items():
                paint[dst] = art[single][0].images()[role]
            worn = {side: jersey_art.COMMENTATOR_MATERIAL for side in materials}

        if kit.files:
            self._store_kit(asset, kit)
        painted = []
        tmp = Path(tempfile.mkdtemp(prefix="nbapg_jersey_"))
        try:
            for i, (dst, image) in enumerate(paint.items()):
                png = tmp / f"{i}.png"
                image.save(png)
                self.import_image(dst, png, apply=False)
                painted.append(dst)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        self._swap_cloth(asset, worn)
        summary = {
            "route": route,
            "number": str(number),
            "name": name.upper(),
            "materials": worn,
            "worn_before": materials,
            "textures": painted,
            "notes": sorted({n for _, notes in art.values() for n in notes}),
        }
        record = self._mods[asset]
        record.added["jersey"] = summary
        self._save_state()
        self._invalidate_roster(asset)
        if apply:
            self.rebuild_mod_pak()
        return summary

    def remove_own_jersey(self, asset: str, apply: bool = True) -> bool:
        """Undo `give_own_jersey`: back into the kit he wore before.

        The child route's textures and materials are deleted; the commentator
        route's repainted textures go back to the shipped ones.
        """
        record = self._mods.get(asset)
        info = record.added.get("jersey") if record is not None else None
        if not info:
            return False
        self._swap_cloth(asset, info["worn_before"])
        if info["route"] == "child":
            for owned in list(info["materials"].values()) + list(info["textures"]):
                if owned in self._mods:
                    self.restore(owned, apply=False, _cascade=True)
        else:
            for shipped in info["textures"]:
                if shipped in self._mods:
                    self.restore(shipped, apply=False)
        del record.added["jersey"]
        if "pg2" in record.added:
            record.added["pg2"]["own_jersey"] = False
        self._save_state()
        if apply:
            self.rebuild_mod_pak()
        return True

    def _sync_roster_list(self) -> None:
        """Kept as the name the added-player paths call; the work is shared."""
        self._rebuild_default_content()

    def _rebuild_default_content(self) -> None:
        """Rebuild `NBDefaultContent` from every feature that contributes to it.

        Several features write this one package: the roster list an added player
        needs and team orders rearrange, the Crazy Event and shot-meter sliders,
        campaign edits, loading tips and the extra card packs.
        Each of them builds from the shipped original - which is what makes
        them individually re-appliable - so they have to be layered here in one
        pass. Doing it anywhere else means the last feature applied silently
        undoes the others, which looks exactly like a mod that stopped working.
        """
        asset = DEFAULT_CONTENT_ASSET
        paths = [rosteradd.package_path_of(a) for a in sorted(self.added_assets())]
        slider_values = self._sliders if self._content_sliders_active() else {}
        edits = self._campaign
        tip_edits = self._tips

        orders = self._team_order
        packs = self.unlock_packs

        if not (paths or slider_values or edits or tip_edits or orders or packs):
            record = self._mods.get(asset)
            if record is not None and record.kind in (ROSTER_LIST, SLIDERS, CAMPAIGN):
                self._mods.pop(asset)
                try:
                    self._mod_file(asset).unlink(missing_ok=True)
                except OSError:
                    pass
            self._level_xp = None
            return

        data = self.archive.read(asset)
        try:
            if paths:
                data = rosteradd.build_roster_list(data, paths)
            if orders:
                data = rosteradd.reorder_roster_list(data, teamorder.arrange(
                    rosteradd.read_roster_list(data).entries, self._team_of(), orders))
            self._order_stale = False
            if slider_values:
                built = sliders.build_assets(
                    lambda a, current=data: current if a == asset else self.read_original(a),
                    slider_values, [])
                data = built.get(asset, data)
            if edits:
                data = campaign.apply_campaign(data, edits)
            if tip_edits:
                data = tips_mod.build_tips(data, tip_edits)
            if packs:                           # last: it raises some slider values
                data = unlockpacks.build(data)
        except (tips_mod.TipsError, rosteradd.RosterAddError, sliders.SliderError,
                campaign.CampaignError, upackage.PackageError, ValueError) as exc:
            raise ModManagerError(f"could not rebuild {asset.rsplit('/', 1)[-1]}: {exc}") from exc

        # One file, so one record: whichever contributor a user would name it
        # by, most specific first.
        if paths:
            kind, label = ROSTER_LIST, f"Roster list ({len(paths)} added)"
        elif orders:
            kind, label = ROSTER_LIST, f"Player order ({len(orders)} team(s))"
        elif edits:
            kind, label = CAMPAIGN, f"Campaign ({len(edits)} tournament(s))"
        elif packs and not tip_edits and not slider_values:
            kind, label = CAMPAIGN, "Extra card packs"
        elif tip_edits and not slider_values:
            kind, label = CAMPAIGN, f"Loading tips ({len(tip_edits)} changed)"
        else:
            kind, label = SLIDERS, "NBDefaultContent"
        self._mod_file(asset).write_bytes(data)
        self._mods[asset] = ModRecord(
            asset=asset, applied_at=time.time(), kind=kind, label=label,
            pixel_format=self._slider_preset if kind == SLIDERS else "")
        self._level_xp = None

    def _content_sliders_active(self) -> bool:
        """True when the applied slider set moves anything NBDefaultContent holds."""
        if not self._sliders:
            return False
        content = {name for name, spec in sliders.ALL_SLIDERS.items()
                   if spec.group == sliders.GROUP_CONTENT}
        stock = self.slider_stock()
        return any(name in content and stock.get(name) != value
                   for name, value in self._sliders.items())

    # --------------------------------------------------- save game: player XP

    def level_thresholds(self) -> tuple[int, int, int]:
        """XP needed for bronze, silver and gold, read from the game's own data."""
        if self._level_xp is None:
            silver = gold = None
            try:
                data = self.read_effective(DEFAULT_CONTENT_ASSET)
                package = upackage.read_package(data)
                names = package.name_list()
                for i, export in enumerate(package.exports):
                    if not package.name_text(export.object_name[0]).startswith("Default__"):
                        continue
                    props = roster.walk_properties(package.export_blobs[i], names, 0)
                    for prop in props or []:
                        if prop.name == LEVEL_2_KEY:
                            silver = roster.read_value(package.export_blobs[i], prop, names)
                        elif prop.name == LEVEL_3_KEY:
                            gold = roster.read_value(package.export_blobs[i], prop, names)
                    break
            except Exception:
                pass
            self._level_xp = savegame.level_thresholds(silver, gold)
        return self._level_xp

    # ------------------------------------------------------------ save file
    #
    # The game writes one save into the user's profile, but people keep more
    # than one - a copy taken before an experiment, a save from another PC, a
    # second Windows account's. `save_path` is therefore a setting: point it
    # anywhere and every XP read, write, backup and restore follows it. The
    # choice is remembered between runs, and clearing it goes back to the
    # profile's own save.

    @property
    def configured_save_path(self) -> Path | None:
        """The save file the app is pointed at, whether or not it exists."""
        if self._save_path is not None:
            return self._save_path
        return savegame.save_dir() / savegame.SAVE_NAME

    @property
    def save_path(self) -> Path | None:
        """The save file being edited, or None when it is not there."""
        path = self.configured_save_path
        return path if path is not None and path.is_file() else None

    @property
    def using_default_save(self) -> bool:
        return self._save_path is None

    def set_save_path(self, path: str | os.PathLike | None,
                      remember: bool = True) -> Path | None:
        """Point the app at another save file. `None` restores the default.

        The file is parsed before it is accepted, so a wrong pick fails here
        rather than half way through a write.
        """
        chosen = Path(path).resolve() if path else None
        if chosen is not None:
            savegame.load(chosen)                    # raises SaveError if it is not one
        self._save_path = chosen
        self._save = None
        if remember:
            gamepath.remember_save_path(chosen)
        return chosen

    def save_game(self, reload: bool = False) -> savegame.SaveFile:
        """The parsed save file. Raises SaveError when there is none."""
        if self._save is None or reload:
            # The staged copy only matters while a save edit waits for Save.
            # Otherwise the game may have written newer progress since, and
            # editing on top of the old copy would throw that progress away.
            if (self.staging and "save" in self.pending
                    and self._staged_save_path.is_file()):
                self._save = savegame.load(self._staged_save_path)
                self._save.path = self.configured_save_path
            else:
                self._save = savegame.load(self._save_path)
        return self._save

    def has_save_game(self) -> bool:
        return self.save_path is not None

    def character_experience(self) -> dict[str, int]:
        """`{"C059": 200, ...}`, empty when there is no save file."""
        try:
            return self.save_game().experience_map()
        except savegame.SaveError:
            return {}

    def set_character_experience(self, uid: str, value: int, write: bool = True) -> bool:
        """Set one player's XP. False when the save does not list them."""
        save = self.save_game()
        if not save.set_experience(uid, value):
            return False
        if write:
            self.write_save_game()
        return True

    def set_all_character_experience(self, value: int, uids: list[str] | None = None,
                                     write: bool = True) -> int:
        """Set XP for every character in the save. Returns how many changed."""
        save = self.save_game()
        changed = save.set_all_experience(value, uids)
        if changed and write:
            self.write_save_game()
        return changed

    def max_character_experience(self, uids: list[str] | None = None,
                                 write: bool = True) -> int:
        """Take every character to gold - the highest level the game shows."""
        return self.set_all_character_experience(
            self.level_thresholds()[-1], uids, write)

    def locked_players(self, added_only: bool = False) -> list[roster.PlayerEntry]:
        """Players with a UID that the save does not list as unlocked."""
        save = self.save_game()
        pool = self.added_players() if added_only else self.players()
        return [p for p in pool if p.uid and not save.is_unlocked(p.uid)]

    # Faster unlocking through card packs: see `unlockpacks`.

    @property
    def _unlock_state_path(self) -> Path:
        return self.data_dir / "mods" / "unlock_packs.json"

    @property
    def unlock_packs(self) -> bool:
        """True while the generous card packs are on."""
        return self._unlock_state_path.is_file()

    def _drop_unlock_packs(self) -> None:
        self._unlock_state_path.unlink(missing_ok=True)

    def set_unlock_packs(self, on: bool, apply: bool = True) -> bool:
        """Turn the generous card packs on or off. True if that changed."""
        if bool(on) == self.unlock_packs:
            return False
        before = self.unlock_packs

        def put(value: bool) -> None:
            if value:
                self._unlock_state_path.write_text('{"on": true}', encoding="utf-8")
            else:
                self._drop_unlock_packs()

        put(on)
        try:
            self._rebuild_default_content()
        except ModManagerError:
            put(before)
            raise
        self._save_state()
        if apply:
            self.rebuild_mod_pak()
        return True

    # Real Player %: see `realplayer`. Added as the pak is written, never stored.

    @property
    def _real_player_path(self) -> Path:
        return self.data_dir / "mods" / "real_player.json"

    @property
    def real_player(self) -> bool:
        return self._real_player_path.is_file()

    def set_real_player(self, on: bool, apply: bool = True) -> bool:
        """Shots by rating, without the shot meter. True if that changed."""
        if bool(on) == self.real_player:
            return False
        if on:
            self._real_player_path.write_text('{"on": true}', encoding="utf-8")
        else:
            self._real_player_path.unlink(missing_ok=True)
        if apply:
            self.rebuild_mod_pak()
        return True

    def tournament_progress(self) -> list[dict]:
        """Per tournament in the save: flags, rounds and challenges done."""
        try:
            return self.save_game().tournament_progress()
        except savegame.SaveError as exc:
            raise ModManagerError(str(exc)) from exc

    def set_tournament_progress(self, tournaments: list[str], mode: str,
                                write: bool = True) -> int:
        """Reset or complete tournaments in the save. Returns how many changed."""
        save = self.save_game()
        try:
            changed = sum(1 for t in tournaments if save.set_tournament_progress(t, mode))
        except savegame.SaveError as exc:
            raise ModManagerError(str(exc)) from exc
        if changed and write:
            self.write_save_game()
        return changed

    def fresh_start_campaign(self, write: bool = True) -> int:
        """Every tournament back to unplayed, only the first one open - the
        campaign as a new save has it, keeping everything else in the save."""
        names = [t["tournament"] for t in self.tournament_progress()]
        if not names:
            return 0
        changed = self.set_tournament_progress(names[:1], "reset", write=False)
        changed += self.set_tournament_progress(names[1:], "lock", write=False)
        if changed and write:
            self.write_save_game()
        return changed

    def write_save_game(self):
        """Write the save back, keeping a timestamped copy of what was there."""
        save = self.save_game()
        if self.staging:
            save.write(path=self._staged_save_path)
            self._stage("save")
            return self._staged_save_path
        return save.write(backup_dir=self.save_backups_dir)

    def save_game_backups(self) -> list[Path]:
        """Every save backup this app has taken, newest first."""
        files = [p for p in self.save_backups_dir.glob("*.sav") if p.is_file()]
        return sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)

    def restore_save_game(self, backup_path: str | os.PathLike) -> Path:
        """Put a backup back, after copying the current save aside as well."""
        source = Path(backup_path)
        if not source.is_file():
            raise ModManagerError(f"{source} is not a save backup")
        target = self.configured_save_path
        if target is None:
            raise ModManagerError("there is no save file to restore over")
        if self.staging:
            shutil.copy2(source, self._staged_save_path)
            self._save = None
            self._stage("save")
            return target
        if target.is_file():
            savegame.backup(target, self.save_backups_dir)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        self._save = None
        return target

    def _invalidate_roster(self, asset: str | None = None) -> None:
        if asset:
            self._roster_cache.pop(asset, None)
        else:
            self._roster_cache.clear()
        self._players = None
        self._order_stale = True

    # ------------------------------------------------------- roster tooling

    def copy_player_attributes(self, source: str, target: str,
                               keys: list[str] | None = None,
                               include_identity: bool = False,
                               apply: bool = True) -> tuple[ModRecord | None, list[str]]:
        """Copy attributes from one player onto another.

        Returns (record, skipped) - fields the target cannot store are skipped
        rather than failing the whole copy.
        """
        if source == target:
            raise ModManagerError("source and target are the same player")
        source_fields = self.player_fields(source)
        target_player = roster.parse_player(self.read_original(target), target)
        if target_player is None:
            raise ModManagerError(f"{target} is not a player parameters blueprint")

        wanted = keys if keys is not None else list(roster.ALL_FIELDS)
        edits: dict[str, float] = {}
        skipped: list[str] = []
        for key in wanted:
            prop = target_player.by_name.get(key)
            if prop is None or not prop.editable:
                skipped.append(key)
                continue
            edits[key] = source_fields[key].value

        identity: dict = {}
        if include_identity:
            source_identity = self.player_identity(source)
            for key in ("first_name", "last_name", "short_name", "team",
                        "facts", "did_you_know"):
                identity[key] = source_identity[key]

        label = self.player_identity(target).get("last_name") or target
        record = self.edit_player(target, edits, identity, label=label, apply=apply)
        return record, skipped

    def apply_field_to_all(self, values: dict[str, float], assets: list[str] | None = None,
                           progress: Callable[[int, int, str], bool | None] | None = None
                           ) -> tuple[int, int, list[tuple[str, str]]]:
        """Set one or more attributes across many players at once.

        Returns (changed, skipped, errors). Players that cannot store a field
        are skipped for that field only.
        """
        targets = assets if assets is not None else [p.asset for p in self.players()]
        changed = skipped = 0
        errors: list[tuple[str, str]] = []

        for i, asset in enumerate(targets):
            try:
                player = roster.parse_player(self.read_original(asset), asset)
                if player is None:
                    skipped += 1
                    continue
                usable = {k: v for k, v in values.items()
                          if k in player.by_name and player.by_name[k].editable}
                if not usable:
                    skipped += 1
                else:
                    merged = dict(self._current_edits(asset))
                    merged.update(usable)
                    if self.edit_player(asset, merged,
                                        identity=self._current_identity(asset),
                                        apply=False) is not None:
                        changed += 1
            except Exception as exc:
                errors.append((asset, str(exc)))
            if progress is not None and progress(i + 1, len(targets), asset) is False:
                break

        self.rebuild_mod_pak()
        self._invalidate_roster()
        return changed, skipped, errors

    def apply_player_values(self, per_asset: dict[str, dict[str, float]]
                            ) -> tuple[int, list[tuple[str, str]]]:
        """Set different values on different players in one step.

        Like apply-to-all, a field an alternate-team entry inherits rather
        than stores is left to the entry it inherits from.
        """
        changed, errors = 0, []
        for asset, values in per_asset.items():
            try:
                player = roster.parse_player(self.read_original(asset), asset)
                usable = {k: v for k, v in values.items()
                          if player is not None and k in player.by_name
                          and player.by_name[k].editable}
                if not usable:
                    continue
                merged = dict(self._current_edits(asset))
                merged.update(usable)
                if self.edit_player(asset, merged, identity=self._current_identity(asset),
                                    apply=False) is not None:
                    changed += 1
            except Exception as exc:
                errors.append((asset, str(exc)))
        self.rebuild_mod_pak()
        self._invalidate_roster()
        return changed, errors

    # ------------------------------------------------------- rating tools

    def rating_tables(self):
        """Card value -> gameplay value tables, read from the shipped roster."""
        from . import ratings
        if getattr(self, "_rating_tables", None) is None:
            added = set(self.added_assets())
            rows = [{k: f.value for k, f in self.player_original_fields(p.asset).items()}
                    for p in self.players() if p.asset not in added]
            self._rating_tables = ratings.build_tables(rows)
        return self._rating_tables

    def ratings_overview(self) -> list[dict]:
        """Per player: card stats, overall and how many ratings are out of step."""
        from . import ratings
        tables = self.rating_tables()
        out = []
        for p in self.players():
            resolved = self.player_fields(p.asset)
            card = {k: resolved[k].value if k in resolved else None for k in ratings.CARD_KEYS}
            # Only ratings this player stores can be changed, so only those
            # count as out of step; inherited ones follow the default player.
            stored = {k: f.value for k, f in resolved.items() if f.stored}
            out.append({"asset": p.asset, "name": p.name, "team": p.team, "card": card,
                        "overall": ratings.overall(card),
                        "out_of_step": ratings.out_of_step({**stored, **card}, tables)})
        return out

    def sync_ratings(self, assets: list[str]) -> tuple[int, list[tuple[str, str]]]:
        """Set each player's gameplay ratings from his card stats."""
        from . import ratings
        tables = self.rating_tables()
        per = {}
        for asset in assets:
            fields = {k: f.value for k, f in self.player_fields(asset).items()}
            per[asset] = ratings.synced_values(fields, tables)
        return self.apply_player_values(per)

    def randomize_ratings(self, assets: list[str], seed: int, spread: int = 2,
                          sync: bool = True) -> tuple[int, list[tuple[str, str]]]:
        """Nudge card stats at random (repeatable by seed), then sync gameplay."""
        import random
        from . import ratings
        rng = random.Random(seed)
        tables = self.rating_tables()
        per = {}
        for asset in sorted(assets):
            fields = {k: f.value for k, f in self.player_fields(asset).items()}
            card = ratings.randomised_card(fields, rng, spread)
            values = dict(card)
            if sync:
                values.update(ratings.synced_values(card, tables))
            per[asset] = values
        return self.apply_player_values(per)

    def _current_edits(self, asset: str) -> dict:
        record = self._mods.get(asset)
        return dict(record.edits) if record and record.kind == ROSTER else {}

    def _current_identity(self, asset: str) -> dict:
        record = self._mods.get(asset)
        return dict(record.identity) if record and record.kind == ROSTER else {}

    # --------------------------------------------------- roster import/export

    IDENTITY_KEYS = ("first_name", "last_name", "short_name", "team",
                     "facts", "did_you_know")

    def roster_snapshot(self, assets: list[str] | None = None,
                        progress: Callable[[int, int, str], bool | None] | None = None
                        ) -> list[dict]:
        """Current values for every player, ready to serialise."""
        targets = assets if assets is not None else [p.asset for p in self.players()]
        rows: list[dict] = []
        for i, asset in enumerate(targets):
            try:
                identity = self.player_identity(asset)
                fields = self.player_fields(asset)
            except Exception:
                continue
            row = {
                "asset": asset,
                "file": asset.rsplit("/", 1)[-1].removesuffix(".uasset"),
            }
            row.update({k: identity[k] for k in self.IDENTITY_KEYS})
            row["stats"] = {k: f.value for k, f in fields.items()}
            row["locked"] = sorted(k for k, f in fields.items() if not f.stored)
            rows.append(row)
            if progress is not None and progress(i + 1, len(targets), asset) is False:
                break
        return rows

    def export_roster(self, path: str | os.PathLike, assets: list[str] | None = None,
                      progress: Callable[[int, int, str], bool | None] | None = None
                      ) -> int:
        """Write the roster to .json or .csv. Returns the number of players."""
        path = Path(path)
        rows = self.roster_snapshot(assets, progress)

        if path.suffix.lower() == ".csv":
            columns = (["file"] + list(self.IDENTITY_KEYS) + list(roster.ALL_FIELDS))
            with open(path, "w", newline="", encoding="utf-8-sig") as fh:
                writer = csv.DictWriter(fh, fieldnames=columns, extrasaction="ignore")
                writer.writeheader()
                for row in rows:
                    flat = {k: row.get(k, "") for k in ["file"] + list(self.IDENTITY_KEYS)}
                    flat.update(row["stats"])
                    writer.writerow(flat)
        else:
            blob = {
                "format": ROSTER_FORMAT,
                "version": ROSTER_FORMAT_VERSION,
                "exported_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "players": rows,
            }
            path.write_text(json.dumps(blob, indent=2, ensure_ascii=False),
                            encoding="utf-8")
        return len(rows)

    def _load_roster_file(self, path: Path) -> list[dict]:
        if path.suffix.lower() == ".csv":
            with open(path, "r", newline="", encoding="utf-8-sig") as fh:
                rows = list(csv.DictReader(fh))
            out = []
            for raw in rows:
                row = {SHEET_ALIASES.get(str(k).strip().lower(), str(k).strip()):
                       (v if v is not None else "") for k, v in raw.items() if k is not None}
                stats = {}
                for key in roster.ALL_FIELDS:
                    text = (row.pop(key, "") or "").strip()
                    if text:
                        try:
                            stats[key] = float(text)
                        except ValueError:
                            pass
                row["stats"] = stats
                out.append(row)
            return out

        blob = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(blob, dict):
            if blob.get("format") not in (None, ROSTER_FORMAT):
                raise ModManagerError(f"{path.name} is not a roster file")
            return blob.get("players", [])
        if isinstance(blob, list):
            return blob
        raise ModManagerError(f"{path.name} is not a roster file")

    def is_update_sheet(self, path: str | os.PathLike) -> bool:
        """True for a sheet that names players rather than their files."""
        try:
            rows = self._load_roster_file(Path(path))
        except Exception:
            return False
        return bool(rows) and not any(r.get("file") or r.get("asset") for r in rows)

    def _team_from_sheet(self, text: str) -> str | None:
        """A team by blueprint name ("ChicagoBulls") or shown name ("Chicago Bulls")."""
        key = _name_key(text)
        for team in self.teams():
            if _name_key(team) == key:
                return team
        for team in self.teams():
            try:
                if _name_key(self.team_display_name(team)) == key:
                    return team
            except Exception:
                continue
        return None

    def _match_sheet_row(self, row: dict, players: list) -> tuple[str | None, str]:
        """(asset, problem) for a row that names a player."""
        name = str(row.get("player") or " ".join(
            str(row.get(k) or "") for k in ("first_name", "last_name"))).strip()
        if not name:
            return None, "no player name"
        hits = [p for p in players if _name_key(p.name) == _name_key(name)]
        where = str(row.get("current_team") or "").strip()
        if where:
            team = self._team_from_sheet(where)
            hits = [p for p in hits if p.team == team]
        if len(hits) > 1:
            base = [p for p in hits if not p.is_variant]
            hits = base if len(base) == 1 else hits
        if not hits:
            return None, f"{name}: no such player"
        if len(hits) > 1:
            return None, (f"{name}: {len(hits)} players have this name; add a "
                          "current_team column")
        return hits[0].asset, ""

    def import_roster(self, path: str | os.PathLike,
                      progress: Callable[[int, int, str], bool | None] | None = None,
                      merge: bool | None = None, sync: bool = False) -> dict:
        """Apply a roster file. Returns a summary of what changed.

        A full export names each player's file and replaces his edits. An
        update sheet names players ("Kevin Durant") and lists only what
        changes, so by default it is added on top of the edits already there.
        `sync` sets gameplay ratings from any card stats the file changes.
        """
        path = Path(path)
        try:
            rows = self._load_roster_file(path)
        except ModManagerError:
            raise
        except Exception as exc:
            raise ModManagerError(f"could not read {path.name}: {exc}") from exc
        if not rows:
            raise ModManagerError(f"{path.name} contains no players")

        players = self.players()
        by_file = {p.file_name: p.asset for p in players}
        by_asset = {p.asset for p in players}
        sheet = not any(r.get("file") or r.get("asset") for r in rows)
        if merge is None:
            merge = sheet
        tables = None
        if sync:
            from . import ratings as ratings_mod
            tables = self.rating_tables()

        applied = unchanged = 0
        unmatched: list[str] = []
        errors: list[tuple[str, str]] = []
        locked: set[str] = set()

        for i, row in enumerate(rows):
            asset = row.get("asset")
            if asset not in by_asset:
                asset = by_file.get(str(row.get("file", "")).strip())
            if not asset and sheet:
                asset, problem = self._match_sheet_row(row, players)
                if not asset:
                    unmatched.append(problem)
                    continue
            if not asset:
                unmatched.append(str(row.get("file") or row.get("asset") or "?"))
                continue
            try:
                player = roster.parse_player(self.read_original(asset), asset)
                stats = row.get("stats") or {}
                edits = {}
                for key, value in stats.items():
                    spec = roster.ALL_FIELDS.get(key)
                    if spec is None or value in (None, ""):
                        continue
                    prop = player.by_name.get(key)
                    if prop is None or not prop.editable:
                        locked.add(key)
                        continue
                    edits[key] = float(value)

                if tables is not None and any(k in edits for k in ratings_mod.CARD_KEYS):
                    current = {k: f.value for k, f in self.player_fields(asset).items()}
                    card = {k: edits.get(k, current.get(k)) for k in ratings_mod.CARD_KEYS}
                    for key, value in ratings_mod.synced_values(card, tables).items():
                        prop = player.by_name.get(key)
                        if key not in stats and prop is not None and prop.editable:
                            edits[key] = float(value)

                identity = {}
                for key in self.IDENTITY_KEYS:
                    if key in row and row[key] not in (None, ""):
                        identity[key] = str(row[key])
                if sheet:
                    # The name only finds the player; it is not a rename.
                    identity.pop("first_name", None)
                    identity.pop("last_name", None)
                if identity.get("team") and identity["team"] not in self.teams():
                    team = self._team_from_sheet(identity["team"])
                    if team:
                        identity["team"] = team
                    else:
                        errors.append((asset, f"unknown team {identity['team']}"))
                        identity.pop("team")
                if merge:
                    edits = {**self._current_edits(asset), **edits}
                    identity = {**self._current_identity(asset), **identity}

                record = self.edit_player(asset, edits, identity,
                                          label=str(row.get("last_name") or ""),
                                          apply=False)
                if record is None:
                    unchanged += 1
                else:
                    applied += 1
            except Exception as exc:
                errors.append((asset, str(exc)))
            if progress is not None and progress(i + 1, len(rows), asset) is False:
                break

        self.rebuild_mod_pak()
        self._invalidate_roster()
        return {
            "applied": applied,
            "unchanged": unchanged,
            "unmatched": unmatched,
            "errors": errors,
            "locked_fields": sorted(locked),
            "total": len(rows),
            "sheet": sheet,
        }

    # -------------------------------------------------------------- sliders
    #
    # A slider set is one thing the user tunes, but it lands in up to 59
    # separate assets. The set itself therefore lives in its own file and the
    # rebuilt assets are ordinary mods, so the pak builder, the recovery pass
    # and "Restore All" all keep working without knowing what a slider is.

    @property
    def _slider_state_path(self) -> Path:
        return self.data_dir / "mods" / "sliders.json"

    def _load_slider_state(self) -> None:
        try:
            blob = json.loads(self._slider_state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        values = blob.get("values")
        if not isinstance(values, dict):
            return
        self._sliders = {k: float(v) for k, v in values.items()
                         if k in sliders.ALL_SLIDERS and isinstance(v, (int, float))}
        self._slider_preset = str(blob.get("preset") or "")
        self._slider_tournaments = bool(blob.get("tournaments"))

    def _save_slider_state(self) -> None:
        if not self._sliders:
            try:
                self._slider_state_path.unlink(missing_ok=True)
            except OSError:
                pass
            return
        blob = {
            "values": self._sliders,
            "preset": self._slider_preset,
            "tournaments": self._slider_tournaments,
        }
        tmp = self._slider_state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(blob, indent=2), encoding="utf-8")
        os.replace(tmp, self._slider_state_path)

    @property
    def slider_mod_count(self) -> int:
        return sum(1 for m in self._mods.values() if m.kind == SLIDERS)

    @property
    def sliders_active(self) -> bool:
        return self.slider_mod_count > 0

    @property
    def slider_preset(self) -> str:
        return self._slider_preset

    @property
    def slider_tournaments(self) -> bool:
        return self._slider_tournaments

    def slider_presets(self) -> dict[str, dict[str, float]]:
        """The five difficulty tiers, derived from the game's shipped data."""
        if self._slider_presets is None:
            self._slider_presets = sliders.presets(self.read_original)
        return self._slider_presets

    def slider_stock(self) -> dict[str, float]:
        """What the sliders read with no mods applied."""
        return self.slider_presets()[sliders.DEFAULT_PRESET]

    def slider_values(self) -> dict[str, float]:
        """The working set: the applied one, or the stock starting point.

        The stored set is authoritative when there is one. When there is not -
        a fresh install, or a state file lost between runs - the values are
        read back out of the assets the game will actually load, so what the
        screen shows is always what is installed.
        """
        if self._sliders:
            return dict(self._sliders)
        if self.sliders_active:
            try:
                return sliders.read_current(self.read_effective)
            except Exception:
                pass
        return dict(self.slider_stock())

    def slider_targets(self, tournaments: bool) -> list[str]:
        """Which AI configs a set is written into."""
        targets = list(sliders.DIFFICULTY_ASSETS)
        if tournaments:
            targets += sliders.tournament_assets(self.archive.names())
        return targets

    def apply_sliders(self, values: dict[str, float], preset: str = "",
                      tournaments: bool = False, apply: bool = True) -> int:
        """Write a slider set into the game. Returns the asset count.

        Every asset is rebuilt from the shipped original, never from a previous
        slider mod, so applying twice is the same as applying once.
        """
        clean = {k: sliders.clamp(sliders.ALL_SLIDERS[k], v)
                 for k, v in values.items() if k in sliders.ALL_SLIDERS}
        if not clean:
            raise ModManagerError("no slider values to apply")

        try:
            built = sliders.build_assets(self.read_original, clean,
                                         self.slider_targets(tournaments))
        except (sliders.SliderError, upackage.PackageError, ValueError) as exc:
            raise ModManagerError(f"could not build the slider mods: {exc}") from exc

        # NBDefaultContent is shared with added players and campaign edits, so
        # it is not written here - `_rebuild_default_content` layers all three.
        built.pop(DEFAULT_CONTENT_ASSET, None)

        # Drop slider assets this set no longer touches before writing the
        # new ones, so switching from a tournament-wide set to a narrow one
        # does not leave the old files behind.
        for asset in [a for a in self._mods
                      if self._mods[a].kind == SLIDERS and a not in built
                      and a != DEFAULT_CONTENT_ASSET]:
            self.restore(asset, apply=False)

        now = time.time()
        for asset, data in built.items():
            self._mod_file(asset).write_bytes(data)
            self._mods[asset] = ModRecord(
                asset=asset, applied_at=now, kind=SLIDERS,
                label=asset.rsplit("/", 1)[-1].removesuffix(".uasset"),
                pixel_format=preset)

        self._sliders = clean
        self._slider_preset = preset
        self._slider_tournaments = bool(tournaments)
        self._save_slider_state()
        self._rebuild_default_content()
        self._save_state()
        if apply:
            self.rebuild_mod_pak()
        return len(built) + (1 if DEFAULT_CONTENT_ASSET in self._mods else 0)

    def restore_sliders(self, apply: bool = True) -> int:
        """Drop every slider mod and forget the set. Returns the count."""
        assets = [a for a, m in self._mods.items()
                  if m.kind == SLIDERS and a != DEFAULT_CONTENT_ASSET]
        for asset in assets:
            self.restore(asset, apply=False)
        shared = DEFAULT_CONTENT_ASSET in self._mods
        self._sliders = {}
        self._slider_preset = ""
        self._slider_tournaments = False
        self._save_slider_state()
        # Leaves the roster list and any campaign edits in place; the shared
        # asset only goes away if the sliders were the only reason for it.
        self._rebuild_default_content()
        self._save_state()
        if apply:
            self.rebuild_mod_pak()
        return len(assets) + (1 if shared and DEFAULT_CONTENT_ASSET not in self._mods
                              else 0)

    # ------------------------------------------------------------- campaign
    #
    # The bracket is one array in NBDefaultContent, so - like the sliders - the
    # edits themselves are the state and the rebuilt asset is an ordinary mod.
    # Keeping the edits rather than the built bytes is what lets a campaign
    # edit, an added player and a slider set share the file.

    @property
    def _campaign_state_path(self) -> Path:
        return self.data_dir / "mods" / "campaign.json"

    def _load_campaign_state(self) -> None:
        try:
            blob = json.loads(self._campaign_state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        edits = blob.get("edits")
        if not isinstance(edits, dict):
            return
        # Round numbers survive JSON as strings; the writer takes either, but
        # normalising here keeps every reader of the state simple.
        clean: dict[str, dict] = {}
        for uid, edit in edits.items():
            if not isinstance(edit, dict):
                continue
            rounds = edit.get("rounds")
            if isinstance(rounds, dict):
                edit = dict(edit)
                edit["rounds"] = {int(k): v for k, v in rounds.items()
                                  if str(k).isdigit() and isinstance(v, dict)}
            clean[str(uid)] = edit
        self._campaign = clean

    def _save_campaign_state(self) -> None:
        if not self._campaign:
            try:
                self._campaign_state_path.unlink(missing_ok=True)
            except OSError:
                pass
            return
        tmp = self._campaign_state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"edits": self._campaign}, indent=2),
                       encoding="utf-8")
        os.replace(tmp, self._campaign_state_path)

    def bracket_opponents(self) -> list:
        """Every player as a campaign opponent, with team and card rarity."""
        from . import bracket
        out = []
        added = set(self.added_assets())
        for p in self.players():
            # An added player could later be removed, leaving the campaign
            # pointing at a class that no longer exists; shipped players only.
            if p.asset in added:
                continue
            try:
                rarity = roster.parse_player(self.read_effective(p.asset), p.asset).get(
                    roster.RARITY)
                if rarity is None and p.is_variant:
                    rarity = roster.parse_player(self.read_effective(p.parent),
                                                 p.parent).get(roster.RARITY)
            except Exception:
                rarity = None
            short_rarity = str(rarity or "PR_Common").split("::")[-1].removeprefix("PR_")
            if short_rarity == "VIP":
                short_rarity = "Legendary"
            out.append(bracket.Opponent(f"{p.file_name}_C", p.name, p.team, short_rarity))
        return out

    def generate_bracket(self, theme: str, seed: int, rising: bool = False) -> dict[str, dict]:
        """Campaign edits for a generated bracket; apply them with apply_campaign."""
        from . import bracket
        try:
            return bracket.generate(self.shipped_campaign(), self.bracket_opponents(),
                                    theme, seed, rising)
        except bracket.BracketError as exc:
            raise ModManagerError(str(exc)) from exc

    def campaign(self) -> campaign.Campaign:
        """The bracket the game will actually play, added players included."""
        return campaign.read_campaign(self.read_effective(DEFAULT_CONTENT_ASSET))

    def shipped_campaign(self) -> campaign.Campaign:
        """The bracket as it ships, for "restore this tournament" and diffs."""
        return campaign.read_campaign(self.archive.read(DEFAULT_CONTENT_ASSET))

    def campaign_edits(self) -> dict[str, dict]:
        """A copy of the edits, not the state itself.

        Round numbers come back as ints, not the strings a JSON round trip
        would leave behind - callers index rounds by number.
        """
        copy = json.loads(json.dumps(self._campaign))
        for edit in copy.values():
            rounds = edit.get("rounds")
            if isinstance(rounds, dict):
                edit["rounds"] = {int(k): v for k, v in rounds.items()}
        return copy

    @property
    def campaign_mod_count(self) -> int:
        return len(self._campaign)

    def apply_campaign(self, edits: dict[str, dict], apply: bool = True) -> int:
        """Replace the campaign edits with `edits`. Returns the tournament count.

        The whole edit set is written each time rather than merged, so the
        caller's model is what lands - and dropping a tournament from the set
        restores it.
        """
        clean = {uid: edit for uid, edit in (edits or {}).items() if edit}
        try:
            campaign.apply_campaign(self.archive.read(DEFAULT_CONTENT_ASSET), clean)
        except campaign.CampaignError as exc:
            raise ModManagerError(f"could not apply the campaign edits: {exc}") from exc

        previous, self._campaign = self._campaign, clean
        try:
            self._rebuild_default_content()
        except ModManagerError:
            self._campaign = previous
            raise
        self._save_campaign_state()
        self._save_state()
        self._invalidate_roster()
        if apply:
            self.rebuild_mod_pak()
        return len(clean)

    # ------------------------------------------------------- loading tips

    @property
    def _tips_state_path(self) -> Path:
        return self.data_dir / "mods" / "tips.json"

    def _load_tips_state(self) -> None:
        try:
            blob = json.loads(self._tips_state_path.read_text(encoding="utf-8"))
            self._tips = {int(k): str(v) for k, v in blob.get("tips", {}).items()}
        except (OSError, ValueError, AttributeError):
            self._tips = {}

    def _save_tips_state(self) -> None:
        if not self._tips:
            self._tips_state_path.unlink(missing_ok=True)
            return
        tmp = self._tips_state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"tips": {str(k): v for k, v in self._tips.items()}},
                                  indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self._tips_state_path)

    def shipped_tips(self) -> list[str]:
        return tips_mod.read_tips(self.archive.read(DEFAULT_CONTENT_ASSET))

    def loading_tips(self) -> list[str]:
        """The 30 tips as the game will show them."""
        out = self.shipped_tips()
        for i, text in self._tips.items():
            if 0 <= i < len(out):
                out[i] = text
        return out

    def tip_edits(self) -> dict[int, str]:
        return dict(self._tips)

    def set_loading_tips(self, edits: dict[int, str], apply: bool = True) -> int:
        """Replace the tip edits. A tip equal to the shipped one is dropped."""
        shipped = self.shipped_tips()
        try:
            clean = tips_mod.clean_edits(edits or {}, len(shipped))
        except tips_mod.TipsError as exc:
            raise ModManagerError(str(exc)) from exc
        clean = {i: t for i, t in clean.items() if t != " ".join(shipped[i].split())}
        previous, self._tips = self._tips, clean
        try:
            self._rebuild_default_content()
        except ModManagerError:
            self._tips = previous
            raise
        self._save_tips_state()
        self._save_state()
        if apply:
            self.rebuild_mod_pak()
        return len(clean)

    def restore_campaign(self, uid: str = "", apply: bool = True) -> bool:
        """Drop one tournament's edits, or all of them. True if anything changed."""
        if uid:
            if uid not in self._campaign:
                return False
            edits = {k: v for k, v in self._campaign.items() if k != uid}
        else:
            if not self._campaign:
                return False
            edits = {}
        self.apply_campaign(edits, apply=apply)
        return True

    # --------------------------------------------------------------- config
    #
    # The match camera and the match rules are INI keys, not package
    # properties, so this feature ships a whole shipped file as an override
    # entry in the same pak everything else goes in. Whether a cooked build
    # honours that is what `camera_spike` exists to answer.

    def config_original(self) -> bytes:
        """The shipped DefaultGame.ini."""
        return self.read_original(gameconfig.CONFIG_ASSET)

    def config_modded(self) -> bool:
        return gameconfig.CONFIG_ASSET in self._mods

    def config_preset(self) -> str:
        record = self._mods.get(gameconfig.CONFIG_ASSET)
        return record.pixel_format if record else ""

    def camera_values(self) -> dict[str, str]:
        """The camera keys the game will actually read."""
        return gameconfig.read_camera(self.read_effective(gameconfig.CONFIG_ASSET))

    def camera_presets(self) -> dict[str, dict[str, str]]:
        return gameconfig.camera_presets(self.config_original())

    def apply_camera(self, values: dict[str, str], preset: str = "",
                     apply: bool = True) -> Path | None:
        """Override DefaultGame.ini with a camera set. Returns the mod pak."""
        try:
            built = gameconfig.apply_camera(self.config_original(), values)
        except gameconfig.ConfigError as exc:
            raise ModManagerError(f"could not build the camera mod: {exc}") from exc

        asset = gameconfig.CONFIG_ASSET
        self._mod_file(asset).write_bytes(built)
        self._mods[asset] = ModRecord(
            asset=asset, applied_at=time.time(), kind=CONFIG,
            label=asset.rsplit("/", 1)[-1], pixel_format=preset)
        self._save_state()
        return self.rebuild_mod_pak() if apply else None

    def camera_spike(self, apply: bool = True) -> Path | None:
        """The pak-side spike. Kept for the record: the game ignored it."""
        return self.apply_camera(gameconfig.SPIKE_CAMERA, preset="Spike", apply=apply)

    # The route that reaches the game. The user config layer is a file in the
    # player's Saved folder, not the mod pak, so it is not a mod record and
    # "Restore All" does not touch it - it has its own restore.

    def _staged_config(self, result):
        """Note a Game.ini change; while staging it waits for Save."""
        if self.staging:
            self._stage("config")
        return result

    def user_camera_path(self) -> Path:
        return gameconfig.user_config_path()

    def user_camera(self) -> dict[str, str]:
        """The camera keys the user config layer overrides, if any."""
        return gameconfig.user_camera(self.config_target())

    def user_camera_active(self) -> bool:
        return bool(self.user_camera())

    def effective_camera(self) -> dict[str, str]:
        """What the game will actually use: the shipped set, merged over."""
        values = gameconfig.read_camera(self.config_original())
        values.update(self.user_camera())
        return values

    def apply_user_camera(self, values: dict[str, str]) -> Path | None:
        """Write a camera set into the user `Game.ini`. Returns the file.

        Only keys that differ from the shipped camera are written: the layer
        merges, so anything left out keeps coming from the game and a later
        patch that retunes the camera still moves it. A set identical to the
        shipped one therefore writes nothing and clears the override instead.
        """
        shipped = gameconfig.read_camera(self.config_original())
        changed = {key: str(value) for key, value in values.items()
                   if str(value) != shipped.get(key)}
        if not changed:
            self.restore_user_camera()
            return None
        try:
            return self._staged_config(gameconfig.write_user_camera(changed, self.config_target()))
        except gameconfig.ConfigError as exc:
            raise ModManagerError(f"could not write the camera settings: {exc}") from exc

    # ------------------------------------------------------------- rules

    def shipped_rules(self) -> dict[str, str]:
        return gameconfig.shipped_rules(self.config_original())

    def user_rules(self) -> dict[str, str]:
        return gameconfig.user_rules(self.config_target())

    def effective_rules(self) -> dict[str, str]:
        values = self.shipped_rules()
        values.update(self.user_rules())
        return values

    def apply_rules(self, values: dict[str, str]) -> Path | None:
        """Write the rules that differ from shipped into the user `Game.ini`."""
        shipped = self.shipped_rules()
        changed = {k: str(v).strip() for k, v in values.items()
                   if str(v).strip() != shipped.get(k)}
        try:
            if not changed:
                self._staged_config(gameconfig.clear_user_rules(self.config_target()))
                return None
            return self._staged_config(gameconfig.write_user_rules(changed, self.config_target()))
        except gameconfig.ConfigError as exc:
            raise ModManagerError(f"could not write the match rules: {exc}") from exc

    def restore_rules(self) -> bool:
        try:
            return self._staged_config(gameconfig.clear_user_rules(self.config_target()))
        except gameconfig.ConfigError as exc:
            raise ModManagerError(str(exc)) from exc

    # ------------------------------------------------------------ physics

    def shipped_physics(self) -> dict[str, str]:
        return gameconfig.shipped_physics(self.config_original())

    def user_physics(self) -> dict[str, str]:
        return gameconfig.user_physics(self.config_target())

    def apply_physics(self, values: dict[str, str]) -> Path | None:
        """Write the physics settings that differ from shipped into Game.ini."""
        shipped = self.shipped_physics()

        def same(k, v):
            try:
                return float(str(v)) == float(shipped.get(k, "nan"))
            except ValueError:
                return False
        changed = {k: str(v).strip() for k, v in values.items() if not same(k, v)}
        try:
            if not changed:
                self._staged_config(gameconfig.clear_user_physics(self.config_target()))
                return None
            return self._staged_config(
                gameconfig.write_user_physics(changed, self.config_target()))
        except gameconfig.ConfigError as exc:
            raise ModManagerError(f"could not write the physics settings: {exc}") from exc

    def restore_physics(self) -> bool:
        try:
            return self._staged_config(gameconfig.clear_user_physics(self.config_target()))
        except gameconfig.ConfigError as exc:
            raise ModManagerError(str(exc)) from exc

    def apply_mode(self, mode) -> list[str]:
        """Apply a `modes.Mode`: rules, then sliders, then camera.

        Parts set to None are left alone. Returns a line per part changed.
        """
        from . import modes
        mode.validate()
        done = []
        self.apply_rules(mode.rules)
        done.append("rules " + ("set" if mode.rules else "shipped"))
        if mode.sliders == modes.SHIPPED:
            self.restore_sliders()
            done.append("sliders shipped")
        elif mode.sliders:
            self.apply_sliders(self.slider_presets()[mode.sliders], preset=mode.sliders)
            done.append(f"sliders {mode.sliders}")
        if mode.camera:
            self.apply_user_camera(self.camera_presets()[mode.camera])
            done.append(f"camera {mode.camera}")
        return done

    def camera_preset_name(self) -> str:
        """Which preset the installed camera matches, or Custom / Broadcast."""
        current = self.effective_camera()
        for name, values in self.camera_presets().items():
            if values == current:
                return name
        return gameconfig.CUSTOM

    def user_camera_spike(self) -> Path:
        return self.apply_user_camera(gameconfig.SPIKE_CAMERA)

    def restore_user_camera(self) -> bool:
        """Take our section out of the user `Game.ini`. True if there was one."""
        try:
            return self._staged_config(gameconfig.clear_user_camera(self.config_target()))
        except gameconfig.ConfigError as exc:
            raise ModManagerError(f"could not write the camera settings: {exc}") from exc

    def restore_config(self, apply: bool = True) -> bool:
        """Drop the config override so the shipped DefaultGame.ini applies again."""
        return self.restore(gameconfig.CONFIG_ASSET, apply=apply)

    # ---------------------------------------------------------------- audio

    @property
    def _audio_state_path(self) -> Path:
        return self.data_dir / "mods" / "audio.json"

    def _load_audio_state(self) -> None:
        try:
            blob = json.loads(self._audio_state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        self._languages = {k: v for k, v in blob.get("languages", {}).items()
                           if isinstance(v, str)}
        for asset, row in blob.get("queue", {}).items():
            # Drop queue entries whose staged file has gone missing.
            if self._queue_file(asset).is_file():
                self._queue[asset] = row

    def _save_audio_state(self) -> None:
        blob = {"queue": self._queue, "languages": self._languages}
        tmp = self._audio_state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(blob, indent=2), encoding="utf-8")
        os.replace(tmp, self._audio_state_path)

    def _queue_file(self, asset: str) -> Path:
        return self.queue_dir / f"{self._key(asset)}.uasset"

    def _backup_file(self, asset: str) -> Path:
        return self.backups_dir / f"{self._key(asset)}.uasset"

    def sounds(self, progress: Callable[[int, int], bool | None] | None = None,
               force: bool = False) -> list[audio.SoundEntry]:
        """Every playable clip in the game, sorted by name."""
        if self._sounds is not None and not force:
            return self._sounds
        assets = sorted(n for n in self.archive.names() if audio.is_sound_asset(n))
        found: list[audio.SoundEntry] = []
        for i, asset in enumerate(assets):
            try:
                entry = audio.describe_sound(self.read_original(asset), asset)
            except Exception:
                entry = None
            if entry is not None:
                found.append(entry)
            if progress is not None and progress(i + 1, len(assets)) is False:
                break
        found.sort(key=lambda e: e.sort_key)
        self._sounds = found
        return found

    @property
    def audio_mod_count(self) -> int:
        return sum(1 for m in self._mods.values() if m.kind == AUDIO)

    @property
    def audio_queue_count(self) -> int:
        return len(self._queue)

    def is_queued(self, asset: str) -> bool:
        return asset in self._queue

    def queue_entry(self, asset: str) -> dict | None:
        return self._queue.get(asset)

    def language_of(self, asset: str) -> str:
        """The clip's language: the user's tag if set, otherwise a guess."""
        return self._languages.get(asset) or audio.guess_language(asset)

    def is_language_tagged(self, asset: str) -> bool:
        return asset in self._languages

    def set_language(self, asset: str, language: str | None) -> None:
        """Tag a clip's language. Passing None clears back to the guess."""
        if language and language != audio.guess_language(asset):
            self._languages[asset] = language
        else:
            self._languages.pop(asset, None)
        self._save_audio_state()

    def languages_in_use(self) -> list[str]:
        seen = {self.language_of(e.asset) for e in self.sounds()}
        ordered = [l for l in audio.LANGUAGES if l in seen]
        return ordered + sorted(seen - set(ordered))

    def sound_payload(self, asset: str, modded: bool | None = None) -> bytes:
        """The clip's compressed audio: queued replacement, applied mod, or original."""
        if modded is False:
            data = self.read_original(asset)
        elif modded is True or self.is_queued(asset):
            data = (self._queue_file(asset).read_bytes() if self.is_queued(asset)
                    else self.read_effective(asset))
        else:
            data = self.read_effective(asset)
        wave_asset = audio.parse_soundwave(data, asset)
        if wave_asset is None:
            raise ModManagerError(f"{asset} is not a sound clip")
        return wave_asset.payload

    def sound_wav(self, asset: str, modded: bool | None = None) -> bytes:
        """Decode a clip to WAV bytes, for playback or export."""
        try:
            return audio.payload_to_wav(self.sound_payload(asset, modded))
        except audio.AudioError as exc:
            raise ModManagerError(str(exc)) from exc

    def export_wav(self, asset: str, dst: str | os.PathLike,
                   modded: bool | None = False) -> Path:
        """Save a clip as a WAV file. Defaults to the true original."""
        path = Path(dst)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(self.sound_wav(asset, modded))
        return path

    def export_wavs(self, assets: list[str], folder: str | os.PathLike,
                    progress: Callable[[int, int, str], bool | None] | None = None
                    ) -> tuple[int, list[tuple[str, str]]]:
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        written = 0
        errors: list[tuple[str, str]] = []
        for i, asset in enumerate(assets):
            try:
                self.export_wav(asset, folder / f"{audio.display_name(asset)}.wav")
                written += 1
            except Exception as exc:
                errors.append((asset, str(exc)))
            if progress is not None and progress(i + 1, len(assets), asset) is False:
                break
        return written, errors

    def queue_audio(self, asset: str, wav_path: str | os.PathLike) -> dict:
        """Stage a WAV as this clip's replacement, without touching the game."""
        original = self.read_original(asset)
        try:
            rebuilt, info = audio.build_replacement(original, wav_path, asset)
        except audio.AudioError as exc:
            raise ModManagerError(str(exc)) from exc

        self._queue_file(asset).write_bytes(rebuilt)
        entry = {
            "source": str(wav_path),
            "source_name": os.path.basename(str(wav_path)),
            "queued_at": time.time(),
            "sample_rate": info["sample_rate"],
            "channels": info["channels"],
            "duration": info["duration"],
            "encoded_bytes": info["encoded_bytes"],
        }
        self._queue[asset] = entry
        self._save_audio_state()
        return entry

    def unqueue_audio(self, asset: str) -> bool:
        """Drop a staged replacement. Anything already applied stays applied."""
        if asset not in self._queue:
            return False
        self._queue.pop(asset)
        self._queue_file(asset).unlink(missing_ok=True)
        self._save_audio_state()
        return True

    def clear_audio_queue(self) -> int:
        count = len(self._queue)
        for asset in list(self._queue):
            self.unqueue_audio(asset)
        return count

    def apply_audio_mods(self, progress: Callable[[int, int, str], bool | None] | None = None
                         ) -> tuple[int, list[tuple[str, str]]]:
        """Write every staged replacement into the game.

        Each affected clip's original bytes are copied to the backups folder
        before it is applied, so the originals can be put back even if the
        game's own archives are later replaced.
        """
        if not self._queue:
            return 0, []
        applied = 0
        errors: list[tuple[str, str]] = []
        for i, asset in enumerate(list(self._queue)):
            try:
                staged = self._queue_file(asset)
                if not staged.is_file():
                    errors.append((asset, "staged file is missing"))
                    continue
                backup = self._backup_file(asset)
                if not backup.is_file():
                    backup.write_bytes(self.read_original(asset))
                self._mod_file(asset).write_bytes(staged.read_bytes())
                entry = self._queue[asset]
                # Keep the WAV the user chose, so a mod pack can carry it.
                source = Path(entry.get("source", ""))
                source_copy = self._source_file(asset, source.suffix.lower() or ".wav")
                try:
                    shutil.copyfile(source, source_copy)
                except OSError:
                    source_copy = source
                self._mods[asset] = ModRecord(
                    asset=asset,
                    source_image=str(source_copy),
                    applied_at=time.time(),
                    kind=AUDIO,
                    label=entry.get("source_name", ""),
                    width=int(entry.get("sample_rate", 0)),
                    height=int(entry.get("channels", 0)),
                    pixel_format=audio.format_duration(entry.get("duration", 0.0)),
                )
                applied += 1
            except Exception as exc:
                errors.append((asset, str(exc)))
            if progress is not None and progress(i + 1, len(self._queue), asset) is False:
                break
        self._save_state()
        self._sounds = None
        self.rebuild_mod_pak()
        return applied, errors

    def restore_audio(self) -> int:
        """Put every modded clip back to its original. The queue is kept."""
        assets = [a for a, m in self._mods.items() if m.kind == AUDIO]
        for asset in assets:
            self._mods.pop(asset, None)
            self._mod_file(asset).unlink(missing_ok=True)
            self._backup_file(asset).unlink(missing_ok=True)
        if assets:
            self._save_state()
            self._sounds = None
            self.rebuild_mod_pak()
        return len(assets)

    def restore_audio_clip(self, asset: str) -> bool:
        record = self._mods.get(asset)
        if record is None or record.kind != AUDIO:
            return False
        self._mods.pop(asset)
        self._mod_file(asset).unlink(missing_ok=True)
        self._backup_file(asset).unlink(missing_ok=True)
        self._save_state()
        self._sounds = None
        self.rebuild_mod_pak()
        return True

    # --------------------------------------------------------------- meshes

    def meshes(self, progress: Callable[[int, int, int], bool | None] | None = None,
               force: bool = False) -> list[meshindex.MeshEntry]:
        """Every StaticMesh and SkeletalMesh in the game, sorted by name."""
        return meshindex.get_index(self.pak_paths, self.archive, progress, force)

    def _thumbnail(self, texture: str, size: tuple[int, int]) -> Image.Image | None:
        """A texture shrunk to fit `size`, as the game will show it (mods included)."""
        if not texture:
            return None
        key = (texture, self.is_modded(texture), size)
        if self._thumbs is None:
            self._thumbs = {}
        if key not in self._thumbs:
            try:
                img = self.load_image(texture).convert("RGBA")
                img.thumbnail(size, Image.LANCZOS)
            except Exception:
                img = None
            self._thumbs[key] = img
        return self._thumbs[key]

    def player_card(self, asset: str, size: tuple[int, int] = (150, 210)) -> Image.Image | None:
        """The player's card art from the game's own paks, or None."""
        try:
            player = roster.parse_player(self.read_effective(asset), asset)
        except Exception:
            return None
        path = player.get(roster.LOBBY_ICON) if player is not None else None
        if not path:
            return None
        texture = self.resolve_asset(animations.asset_of_package(str(path).split(".", 1)[0]))
        return self._thumbnail(texture, size)

    CARD_UI = "NBAPlaygrounds/Content/UI/Textures/"
    CARD_SILHOUETTE = CARD_UI + "Character_Cards/Cards_empty.uasset"

    def card_parts(self, asset: str):
        """What `card.render` needs for this player: his card art, the rank
        balls and the rarity badges - all the game's own images.

        An added player without card art of his own (he still points at his
        donor's) gets the game's blank silhouette card, `Cards_empty`, so the
        editor never shows him as someone else.
        """
        from . import card as card_mod
        if self._card_ui is None:
            def first_frame(name: str):
                # The select screen animates the badge from a 10x10 sheet;
                # its first frame is the resting badge.
                sheet = self.load_image(self.CARD_UI + name)
                return sheet.crop((0, 0, sheet.width // 10, sheet.height // 10))
            try:
                balls = tuple(self.load_image(f"{self.CARD_UI}Char_{c}Ball.uasset")
                              for c in ("Bronze", "Silver", "Gold"))
                badges = {"Epic": first_frame("Epic_Icon_Amim.uasset"),
                          "Legendary": first_frame("Legend_Icon_Amim.uasset")}
            except (ModManagerError, KeyError, ValueError):
                balls, badges = (None, None, None), {}
            self._card_ui = (balls, badges)
        balls, badges = self._card_ui
        texture = ""
        try:
            player = roster.parse_player(self.read_effective(asset), asset)
            path = player.get(roster.LOBBY_ICON) if player is not None else None
            if path:
                texture = self.resolve_asset(
                    animations.asset_of_package(str(path).split(".", 1)[0]))
        except Exception:
            texture = ""
        record = self._mods.get(asset)
        if record is not None and record.is_added:
            own = self._mods.get(texture)
            if own is None or not own.is_added_art:
                texture = ""
        try:
            art = self.load_image(texture or self.CARD_SILHOUETTE)
        except Exception:
            art = self.load_image(self.CARD_SILHOUETTE)
        return card_mod.CardParts(art, balls, badges)

    def player_rarity(self, asset: str) -> str:
        """"Common", "Rare", "Epic" or "Legendary" (or "")."""
        try:
            player = roster.parse_player(self.read_effective(asset), asset)
            value = player.get(roster.RARITY) if player is not None else ""
        except Exception:
            return ""
        return str(value or "").split("::")[-1].removeprefix("PR_")

    def team_icon(self, team: str, size: tuple[int, int] = (32, 32)) -> Image.Image | None:
        """A team's small logo (the plain one, not its highlighted twin), or None."""
        try:
            logos = self.team_logos(team)
        except Exception:
            return None
        plain = [a for a in logos if "/TeamLogo/" in a and not a.endswith("_ON.uasset")]
        return self._thumbnail(plain[0], size) if plain else None

    def arena_card(self, arena_class: str, size: tuple[int, int] = (240, 150)
                   ) -> Image.Image | None:
        """The card art of an arena (`Arena_Tokyo_C`), or None."""
        stem = arena_class.removesuffix("_C").removeprefix("Arena_")
        for court in courts.COURTS:
            stems = court.cards + (court.folder,)
            if any(stem.startswith(s) or s.startswith(stem) for s in stems):
                for s in (stem,) + court.cards:
                    for folder in courts.ARENA_ART:
                        texture = self.resolve_asset(f"{folder}Arena_{s}.uasset")
                        if texture:
                            return self._thumbnail(texture, size)
        return None

    def court_assets(self, progress: Callable[[int, int], None] | None = None
                     ) -> dict[str, frozenset[str]]:
        """court name -> the shipped assets that make it look like itself.

        Read from each court's maps (see `courts`), cached on disk; the first
        call after a game update takes about twenty seconds.
        """
        if self._courts is None:
            index = courts.get_index(self.pak_paths, self.archive, progress)
            self._courts = {name: frozenset(assets) for name, assets in index.items()}
        return self._courts

    def resolve_asset(self, asset: str) -> str:
        """Match a package path to a pak entry, ignoring case.

        Asset references inside packages do not always agree with the paks on
        capitalisation - `Crowd_optimized` against `Crowd_Optimized` - and the
        game does not care, so neither can we.
        """
        if not asset:
            return ""
        if asset in self.archive:
            return asset
        if self._lowercase_assets is None:
            self._lowercase_assets = {n.lower(): n for n in self.archive.names()}
        return self._lowercase_assets.get(asset.lower(), "")

    def mesh(self, asset: str, modded: bool | None = None) -> mesh.MeshAsset:
        """Parse a mesh asset, keeping the most recent one to hand."""
        use_mod = self.is_modded(asset) if modded is None else modded
        key = (asset, use_mod)
        if self._mesh_cache is not None and self._mesh_cache[0] == key:
            return self._mesh_cache[1]
        data = self.read_effective(asset) if use_mod else self.read_original(asset)
        try:
            parsed = mesh.parse_mesh(data, asset)
        except mesh.MeshError as exc:
            raise ModManagerError(f"{asset} is not a mesh this app can read: {exc}")
        self._mesh_cache = (key, parsed)
        return parsed

    def mesh_texture_asset(self, parsed: mesh.MeshAsset, slot: int = 0) -> str:
        """The base colour texture behind one of a mesh's material slots."""
        if not 0 <= slot < len(parsed.materials):
            return ""
        material_asset = self.resolve_asset(
            material.package_to_asset(parsed.materials[slot].asset))
        if not material_asset:
            return ""

        def read(path: str) -> bytes:
            resolved = self.resolve_asset(path)
            if not resolved:
                raise ModManagerError(f"{path} is not in the game paks")
            return self.read_effective(resolved)

        return self.resolve_asset(material.base_colour_texture(read, material_asset))

    def mesh_texture(self, parsed: mesh.MeshAsset, slot: int = 0) -> Image.Image | None:
        """The base colour texture as an image, or None if there is not one.

        A mesh whose material cannot be resolved is shown untextured rather
        than not shown, so every failure here is quiet on purpose.
        """
        texture_asset = self.mesh_texture_asset(parsed, slot)
        if not texture_asset:
            return None
        try:
            return self.load_image(texture_asset)
        except Exception:
            return None

    def export_mesh(self, asset: str, dst: str | os.PathLike,
                    options: meshexport.ExportOptions | None = None,
                    with_texture: bool = True) -> list[Path]:
        """Write a mesh out in whatever format `dst`'s extension names."""
        parsed = self.mesh(asset)
        options = options or meshexport.ExportOptions()
        if with_texture and options.texture_png is None:
            image = self.mesh_texture(parsed)
            if image is not None:
                buffer = io.BytesIO()
                image.convert("RGBA").save(buffer, format="PNG")
                options.texture_png = buffer.getvalue()
        return meshexport.export_mesh(parsed, dst, options)

    def import_model(self, asset: str, model_path: str | os.PathLike,
                     scale: float | None = None, apply: bool = True
                     ) -> tuple[ModRecord, meshbuild.BuildReport]:
        """Replace a StaticMesh's geometry with a model file's, and apply it.

        Skeletal meshes are read and exported but not replaced: their vertices
        carry skin weights bound to a specific bone list, and a replacement
        from a modelling package has no way to supply them.
        """
        original = self.read_original(asset)
        parsed = self.mesh(asset, modded=False)
        if parsed.kind != mesh.STATIC_MESH:
            raise ModManagerError(
                f"{asset.rsplit('/', 1)[-1]} is a skeletal mesh; only static "
                "meshes can be replaced")

        imported = meshimport.load(model_path, scale)
        rebuilt, report = meshbuild.build_static_mesh(original, imported)
        self._mod_file(asset).write_bytes(rebuilt)

        source = Path(model_path)
        source_copy = self._source_file(asset, source.suffix.lower())
        try:
            shutil.copyfile(source, source_copy)
        except OSError:
            source_copy = source

        record = ModRecord(
            asset=asset,
            source_image=str(source_copy),
            pixel_format=mesh.STATIC_MESH,
            width=report.vertices,
            height=report.triangles,
            applied_at=time.time(),
            kind=MESH,
            label=source.name,
        )
        self._mods[asset] = record
        self._mesh_cache = None
        self._save_state()
        if apply:
            self.rebuild_mod_pak()
        return record, report

    def compare_to_original(self, asset: str,
                            imported: meshimport.ImportedMesh) -> list[str]:
        """Warnings worth showing before a replacement is committed.

        The one that matters is scale. A model authored in metres and imported
        as centimetres lands a hundred times too small, which looks in the
        viewport exactly like a model that failed to load - so it is called out
        before the mod is written rather than puzzled over afterwards.
        """
        notes: list[str] = []
        try:
            parsed = self.mesh(asset, modded=False)
        except Exception:
            return notes
        lod = parsed.lod
        was = (lod.positions.max(axis=0) - lod.positions.min(axis=0)).max()
        now = float(imported.size().max())
        if was > 1e-3 and now > 1e-6:
            ratio = now / float(was)
            if ratio > 20 or ratio < 0.05:
                notes.append(
                    f"the replacement is {ratio:.3g}x the size of the original "
                    f"({now:.0f} cm across against {was:.0f} cm) - check the "
                    "units it was saved in")
        if imported.triangle_count > lod.triangle_count * 20:
            notes.append(
                f"the replacement has {imported.triangle_count:,} triangles "
                f"against the original's {lod.triangle_count:,}")
        return notes

    def export_meshes(self, assets: list[str], folder: str | os.PathLike,
                      suffix: str = "glb",
                      options: meshexport.ExportOptions | None = None,
                      with_texture: bool = True,
                      progress: Callable[[int, int, str], bool | None] | None = None
                      ) -> tuple[int, list[tuple[str, str]]]:
        """Export several meshes into one folder, reporting what failed.

        A mesh that will not parse or will not write is recorded and skipped;
        one bad asset does not abandon the rest of the batch.
        """
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        written = 0
        errors: list[tuple[str, str]] = []
        for i, asset in enumerate(assets):
            name = asset.rsplit("/", 1)[-1].removesuffix(".uasset")
            try:
                # Each export gets its own options: the texture is per mesh.
                per_mesh = replace(options) if options else meshexport.ExportOptions()
                per_mesh.texture_png = None
                self.export_mesh(asset, folder / f"{name}.{suffix}", per_mesh,
                                 with_texture)
                written += 1
            except Exception as exc:
                errors.append((asset, str(exc)))
            if progress is not None and progress(i + 1, len(assets), asset) is False:
                break
        return written, errors

    def restore(self, asset: str, apply: bool = True,
                _cascade: bool = False) -> bool:
        """Drop one mod so the game falls back to its shipped original.

        Two kinds of added asset need something other than deletion. A texture
        or material belonging to an added player has no shipped original to
        fall back to, so restoring it puts back the clone it started as and
        keeps it in the pak - deleting it would leave the player pointing at
        nothing. Removing the player itself takes its whole set of art with it;
        if the save names him, a hidden placeholder keeps his slot.
        """
        record = self._mods.get(asset)
        if record is None:
            return False

        if record.is_added_art and not _cascade:
            base = self._added_base_file(asset)
            if not base.is_file():
                return False
            self._mod_file(asset).write_bytes(base.read_bytes())
            record.edits, record.identity = {}, {}
            record.source_image = ""
            self._save_state()
            if record.kind == MESH:
                self._mesh_cache = None
            if apply:
                self.rebuild_mod_pak()
            return True

        companions = self.added_companions(asset) if record.kind == ROSTER else []
        for companion in companions:
            self.restore(companion, apply=False, _cascade=True)

        record = self._mods.pop(asset, None)
        if record is None:
            return False
        # Sources keep the extension they were imported with - .png for a
        # texture, .obj or .glb for a model - so they are cleared by key
        # rather than by guessing the suffix.
        paths = [self._mod_file(asset)]
        paths += list(self.sources_dir.glob(f"{self._key(asset)}.*"))
        if record.is_added:
            paths.append(self._added_base_file(asset))
        for path in paths:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        if record.is_added_player:
            # The player no longer exists, so it must leave the roster array as
            # well - otherwise the game loads a reference to a missing package.
            self._sync_roster_list()
            if self._moves.forget_player(self._content_path(asset)):
                self._save_moves()
            if not record.is_placeholder and self._save_may_name(record.added.get("uid", "")):
                self._put_placeholder(asset, record.added, record.label)
                self._sync_roster_list()
        self._save_state()
        if record.kind == ROSTER_LIST and self._team_order:
            self._team_order = {}
            self._save_order_state()
        if record.kind in (ROSTER, ROSTER_LIST):
            self._invalidate_roster(asset)
        if record.kind == MESH:
            self._mesh_cache = None
        if apply:
            self.rebuild_mod_pak()
        return True

    def restore_all(self) -> int:
        count = len(self._mods)
        for asset in list(self._mods):
            self.restore(asset, apply=False)
        self._moves.rows = []
        self._save_moves()
        count += self.courts.clear()
        self._sliders = {}
        self._slider_preset = ""
        self._slider_tournaments = False
        self._save_slider_state()
        self._campaign = {}
        self._save_campaign_state()
        self._tips = {}
        self._save_tips_state()
        self._team_order = {}
        self._save_order_state()
        self._drop_unlock_packs()
        self._real_player_path.unlink(missing_ok=True)
        # Everything that contributes to NBDefaultContent is now gone, but a
        # stale entry here would otherwise keep the pak alive with nothing in it.
        self._rebuild_default_content()
        self._level_xp = None
        self.rebuild_mod_pak()
        return count

    # ----------------------------------------------------------------- pak

    def rebuild_mod_pak(self) -> Path | None:
        """Write the override pak - or, while staging, mark it to be written."""
        if self._team_order and self._order_stale:
            # Somebody may have joined or left a team whose order is set.
            self._rebuild_default_content()
            self._save_state()
        if self.staging:
            self._stage("pak")
            return self.mod_pak_path
        return self._write_mod_pak()

    @property
    def _has_mods(self) -> bool:
        return bool(self._mods or self._moves or self.real_player or len(self.courts))

    def _write_mod_pak(self) -> Path | None:
        """Write the override pak, or remove it when no mods are active."""
        target = self.mod_pak_path
        if not self._has_mods:
            try:
                target.unlink(missing_ok=True)
            except OSError as exc:
                raise ModManagerError(f"could not remove {target}: {exc}") from exc
            return None

        self._heal_cloned_materials()       # a mod pack or restore point may be old
        self._heal_cloned_textures()
        files: dict[str, bytes] = {}
        for asset in self._mods:
            path = self._mod_file(asset)
            if path.is_file():
                files[asset] = path.read_bytes()
        files.update(self._built_variants(files))
        files.update(self._built_moves(files))
        try:
            self.courts.add_to(files, self.read_original)
        except (ValueError, KeyError, struct.error, OSError) as exc:
            raise ModManagerError(f"an added court could not be built: {exc}") from exc
        if self.real_player:
            try:
                files.update(realplayer.build_pg1(
                    lambda a: files.get(a) or self.read_original(a),
                    set(self.archive.names()) | set(files)))
            except (ValueError, KeyError, struct.error) as exc:
                raise ModManagerError(f"Real Player % could not be built: {exc}") from exc
        if not files:
            try:
                target.unlink(missing_ok=True)
            except OSError:
                pass
            return None

        try:
            upak.write_pak(str(target), files)
        except PermissionError as exc:
            raise ModManagerError(
                f"No permission to write {target}.\n"
                "Close the game and try again, or run the manager as administrator."
            ) from exc
        except OSError as exc:
            raise ModManagerError(f"could not write {target}: {exc}") from exc
        return target

    # ------------------------------------------------------------- home

    def mods_by_kind(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for record in self._mods.values():
            counts[record.kind] = counts.get(record.kind, 0) + 1
        if self._moves:
            counts["moves"] = len(self._moves.rows)
        if self.real_player:
            counts["Real Player %"] = 1
        if len(self.courts):
            counts["court"] = len(self.courts)
        return counts

    def overview(self) -> dict:
        """Everything that is active, in the three places mods live."""
        ok, pak_note = self.verify_mod_pak()
        if self.unsaved and "pak" in self.pending:
            ok, pak_note = True, "Unsaved changes - press Save (Ctrl+S) to write them to the game."
        save = {"path": None, "characters": 0, "locked": None, "error": ""}
        try:
            game = self.save_game()
            save.update(path=str(game.path) if game.path else None,
                        characters=len(game))
            save["locked"] = len(self.locked_players())
        except Exception as exc:
            save["error"] = str(exc)
        return {
            "pak_ok": ok, "pak_note": pak_note, "pak_path": str(self.mod_pak_path),
            "mods": self.mods_by_kind(),
            "rules": self.user_rules(), "camera": self.user_camera(),
            "config_path": str(gameconfig.user_config_path()),
            "unsaved": sorted(self.pending),
            "save": save,
        }

    def restore_everything(self) -> dict[str, int | bool]:
        """Every edit back to shipped, rules and camera included.

        Added players and everything that exists only for them (their own
        textures, materials, head and the roster list) are KEPT: once a match
        has been played with one, the save holds their UID, and removing them
        crashes the game at the title screen. They are removed one at a time
        on the Roster tab instead. The save file itself is left alone.
        """
        keep = {a for a, r in self._mods.items() if r.is_added}
        # A shipped player's imported look goes with his other changes.
        worn = {a for a in keep if self.companion_owner(a) in self._mods
                and not self._mods[self.companion_owner(a)].is_added}
        keep -= worn
        removed = 0
        for asset in [a for a in self._mods if a not in keep and a not in worn
                      and a != DEFAULT_CONTENT_ASSET]:
            self.restore(asset, apply=False)
            removed += 1
        removed += len(self._moves.rows)
        self._moves.rows = []
        self._save_moves()
        removed += self.courts.clear()
        self._sliders = {}
        self._slider_preset = ""
        self._slider_tournaments = False
        self._save_slider_state()
        self._campaign = {}
        self._save_campaign_state()
        self._drop_unlock_packs()
        self._real_player_path.unlink(missing_ok=True)
        self._rebuild_default_content()      # keeps only the roster list, if any
        self._level_xp = None
        self._save_state()
        self.rebuild_mod_pak()
        # Plugins live beside the game's exe, outside any pak. A manager pointed
        # at a test pak (the test suites) must not take out the user's.
        plugins_removed = False
        if self._pak_name is None:
            try:
                plugins_removed = plugins.remove_all(self.game_root)
            except plugins.PluginError as exc:
                raise ModManagerError(str(exc)) from exc
        return {"mods": removed, "kept": len(keep),
                "rules": self.restore_rules(),
                "camera": self.restore_user_camera(),
                "plugins": plugins_removed}

    def verify_mod_pak(self) -> tuple[bool, str]:
        """Check the installed override pak matches the current mod set."""
        target = self.mod_pak_path
        if not self._has_mods:
            if target.exists():
                return False, "Mod pak is present but no mods are active."
            return True, "No mods active; no mod pak installed."
        if not target.is_file():
            return False, "Mods are active but the mod pak is missing."
        try:
            _, entries = upak.read_index(str(target))
        except Exception as exc:
            return False, f"Mod pak is unreadable: {exc}"
        wanted = set(self._mods) | {f"{crossmoves.PG1_ROOT}{p}.uasset" for p in
                                    self._moves.files() | self._moves.blueprints()}
        wanted |= set(self._kept_looks())
        if len(self.courts):
            wanted |= {DEFAULT_CONTENT_ASSET, *self.courts.arenas()}
        missing = wanted - set(entries)
        extra = {a for a in set(entries) - wanted if not self.courts.owns(a)}
        if self.real_player:
            extra = {a for a in extra if not realplayer.is_pg1_asset(a)}
            missing |= {realplayer.PG1_SCREEN} - set(entries)
        if missing or extra:
            return False, f"Mod pak is out of date ({len(missing)} missing, {len(extra)} stale)."
        return True, f"{len(entries)} mod(s) installed in {target.name}."

    def close(self) -> None:
        self.archive.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


# --------------------------------------------------------------------------
# restore points: one after every method that writes something the game reads
# --------------------------------------------------------------------------

def _checkpointed(method, label: str):
    import functools

    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        result = method(self, *args, **kwargs)
        if not self.staging:
            self.checkpoint(label)
        elif self.history is not None:      # None while __init__ is still running
            self.history.capture(label)
        return result
    return wrapper


for _name, _label in (
        ("rebuild_mod_pak", "Mods changed"),
        ("write_save_game", "Save file changed"),
        ("restore_save_game", "Save backup restored"),
        ("apply_rules", "Match rules changed"),
        ("restore_rules", "Match rules restored"),
        ("apply_user_camera", "Camera changed"),
        ("restore_user_camera", "Camera restored")):
    setattr(ModManager, _name, _checkpointed(getattr(ModManager, _name), _label))
