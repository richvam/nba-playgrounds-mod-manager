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
import json
import os
import shutil
import time
from dataclasses import dataclass, field, fields, replace
from pathlib import Path
from typing import Callable

from PIL import Image

from . import (audio, catalog, gamepath, material, mesh, meshbuild,
               meshexport, meshimport, meshindex, roster, savegame, sliders,
               uasset, upackage, upak)


TEXTURE = "texture"
ROSTER = "roster"
AUDIO = "audio"
MESH = "mesh"
SLIDERS = "sliders"

# Holds the XP awarded per match and the two character level thresholds.
DEFAULT_CONTENT_ASSET = "NBAPlaygrounds/Content/NBDefaultContent.uasset"
LEVEL_2_KEY = "CharacterExperienceForLevel2"
LEVEL_3_KEY = "CharacterExperienceForLevel3"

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

    @property
    def applied_text(self) -> str:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(self.applied_at))

    @property
    def summary(self) -> str:
        if self.kind == AUDIO:
            rate = f"{self.width} Hz" if self.width else ""
            channels = {1: "mono", 2: "stereo"}.get(self.height, "")
            return " ".join(p for p in (self.pixel_format, rate, channels) if p)
        if self.kind == MESH:
            return f"{self.height:,} triangles, {self.width:,} vertices"
        if self.kind == ROSTER:
            parts = []
            if self.edits:
                parts.append(f"{len(self.edits)} attribute(s)")
            if self.identity:
                parts.append(f"{len(self.identity)} detail(s)")
            return ", ".join(parts) or "no changes"
        return f"{self.pixel_format} {self.width}x{self.height}"

    @property
    def change_count(self) -> int:
        return len(self.edits) + len(self.identity)


class ModManagerError(RuntimeError):
    pass




class ModManager:
    def __init__(self, game_root: str | os.PathLike, pak_name: str | None = None,
                 save_path: str | os.PathLike | None = None):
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

        self.data_dir = gamepath.app_data_dir()
        self.files_dir = self.data_dir / "mods" / "files"
        self.sources_dir = self.data_dir / "mods" / "sources"
        self.queue_dir = self.data_dir / "mods" / "queue"
        self.backups_dir = self.data_dir / "mods" / "backups"
        self.save_backups_dir = self.data_dir / "savegames"
        for folder in (self.files_dir, self.sources_dir, self.queue_dir,
                       self.backups_dir, self.save_backups_dir):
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
        self._save: savegame.SaveFile | None = None
        self._sliders: dict[str, float] = {}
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
        self._load_state()
        self._load_audio_state()
        self._load_slider_state()
        self._reconcile()

    # ------------------------------------------------------- startup repair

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

        if self._mods:
            ok, why = self.verify_mod_pak()
            if not ok:
                self.rebuild_mod_pak()
                self.startup_notes.append(f"Rebuilt the override pak ({why}).")
        elif self.mod_pak_path.exists() and self.state_ok:
            # Nothing is installed and the list was read cleanly, so a pak here
            # is left over from an interrupted write.
            try:
                self.mod_pak_path.unlink()
                self.startup_notes.append("Removed an override pak with no mods behind it.")
            except OSError:
                pass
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
            orphans = [p for p in self.files_dir.glob("*.uasset")
                       if p.stem not in {self._key(a) for a in self._mods}]
        except OSError:
            return []
        if not orphans:
            return []

        by_key = self._asset_by_key()
        adopted: list[str] = []
        for path in orphans:
            asset = by_key.get(path.stem)
            if asset is None or asset in self._mods:
                continue
            try:
                data = path.read_bytes()
            except OSError:
                continue
            record = self._describe_stored_mod(asset, data, path)
            if record is None:
                continue
            self._mods[asset] = record
            adopted.append(asset)

        if adopted:
            self._save_state()
            self._invalidate_roster()
            self._sounds = None
            self.recovered.extend(adopted)
        return adopted

    def _describe_stored_mod(self, asset: str, data: bytes,
                             path: Path) -> ModRecord | None:
        """Work out what kind of mod a stored file is, by parsing it."""
        applied_at = path.stat().st_mtime if path.exists() else time.time()
        label = asset.rsplit("/", 1)[-1].removesuffix(".uasset")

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

        player = roster.parse_player(data, asset)
        if player is not None:
            edits, identity = self._diff_against_original(asset, player)
            return ModRecord(asset=asset, applied_at=applied_at, kind=ROSTER,
                             edits=edits, identity=identity,
                             label=player.get(roster.FULL_NAME) or label)

        try:
            texture = uasset.parse_texture(data)
        except Exception:
            texture = None
        if texture is not None:
            return ModRecord(asset=asset, applied_at=applied_at, kind=TEXTURE,
                             pixel_format=texture.pixel_format,
                             width=texture.top_width, height=texture.top_height)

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
        return self.files_dir / f"{self._key(asset)}.uasset"

    def _source_file(self, asset: str, suffix: str = ".png") -> Path:
        return self.sources_dir / f"{self._key(asset)}{suffix}"

    # -------------------------------------------------------------- queries

    def textures(self, progress=None, force: bool = False) -> list[catalog.TextureEntry]:
        return catalog.get_index(self.pak_paths, self.archive, progress, force)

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
        if asset not in self.archive:
            raise ModManagerError(f"{asset} is not in the game paks")
        return self.archive.read(asset)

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

        record = ModRecord(
            asset=asset,
            source_image=str(source_copy),
            pixel_format=tex.pixel_format,
            width=tex.top_width,
            height=tex.top_height,
            applied_at=time.time(),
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
        assets = sorted(n for n in self.archive.names() if roster.is_player_asset(n))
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
                    apply: bool = True) -> ModRecord | None:
        """Write attribute and identity changes into a player's blueprint.

        Numbers are patched over their existing 4-byte payloads; names, trivia
        and team references resize the package, which `upackage` rebuilds.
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

        if not changed and not changed_identity:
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

        self._mod_file(asset).write_bytes(editor.to_bytes())

        record = ModRecord(
            asset=asset,
            applied_at=time.time(),
            kind=ROSTER,
            edits={k: (int(v) if roster.ALL_FIELDS[k].kind == "int" else float(v))
                   for k, v in changed.items()},
            identity=changed_identity,
            label=label or asset.rsplit("/", 1)[-1].removesuffix(".uasset"),
        )
        self._mods[asset] = record
        self._save_state()
        self._invalidate_roster(asset)
        if apply:
            self.rebuild_mod_pak()
        return record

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

    def write_save_game(self):
        """Write the save back, keeping a timestamped copy of what was there."""
        save = self.save_game()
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
                row = {k: (v if v is not None else "") for k, v in raw.items()}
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

    def import_roster(self, path: str | os.PathLike,
                      progress: Callable[[int, int, str], bool | None] | None = None
                      ) -> dict:
        """Apply a roster file. Returns a summary of what changed."""
        path = Path(path)
        try:
            rows = self._load_roster_file(path)
        except ModManagerError:
            raise
        except Exception as exc:
            raise ModManagerError(f"could not read {path.name}: {exc}") from exc
        if not rows:
            raise ModManagerError(f"{path.name} contains no players")

        by_file = {p.file_name: p.asset for p in self.players()}
        by_asset = {p.asset for p in self.players()}

        applied = unchanged = 0
        unmatched: list[str] = []
        errors: list[tuple[str, str]] = []
        locked: set[str] = set()

        for i, row in enumerate(rows):
            asset = row.get("asset")
            if asset not in by_asset:
                asset = by_file.get(str(row.get("file", "")).strip())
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

                identity = {}
                for key in self.IDENTITY_KEYS:
                    if key in row and row[key] not in (None, ""):
                        identity[key] = str(row[key])
                if identity.get("team") and identity["team"] not in self.teams():
                    errors.append((asset, f"unknown team {identity['team']}"))
                    identity.pop("team")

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

        # Drop slider assets this set no longer touches before writing the
        # new ones, so switching from a tournament-wide set to a narrow one
        # does not leave the old files behind.
        for asset in [a for a in self._mods
                      if self._mods[a].kind == SLIDERS and a not in built]:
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
        self._save_state()
        self._level_xp = None      # NBDefaultContent may have been rewritten
        if apply:
            self.rebuild_mod_pak()
        return len(built)

    def restore_sliders(self, apply: bool = True) -> int:
        """Drop every slider mod and forget the set. Returns the count."""
        assets = [a for a, m in self._mods.items() if m.kind == SLIDERS]
        for asset in assets:
            self.restore(asset, apply=False)
        self._sliders = {}
        self._slider_preset = ""
        self._slider_tournaments = False
        self._save_slider_state()
        self._level_xp = None
        if apply:
            self.rebuild_mod_pak()
        return len(assets)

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
                self._mods[asset] = ModRecord(
                    asset=asset,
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

    def restore(self, asset: str, apply: bool = True) -> bool:
        """Drop one mod so the game falls back to its shipped original."""
        record = self._mods.pop(asset, None)
        if record is None:
            return False
        # Sources keep the extension they were imported with - .png for a
        # texture, .obj or .glb for a model - so they are cleared by key
        # rather than by guessing the suffix.
        paths = [self._mod_file(asset)]
        paths += list(self.sources_dir.glob(f"{self._key(asset)}.*"))
        for path in paths:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        self._save_state()
        if record.kind == ROSTER:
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
        self._sliders = {}
        self._slider_preset = ""
        self._slider_tournaments = False
        self._save_slider_state()
        self._level_xp = None
        self.rebuild_mod_pak()
        return count

    # ----------------------------------------------------------------- pak

    def rebuild_mod_pak(self) -> Path | None:
        """Write the override pak, or remove it when no mods are active."""
        target = self.mod_pak_path
        if not self._mods:
            try:
                target.unlink(missing_ok=True)
            except OSError as exc:
                raise ModManagerError(f"could not remove {target}: {exc}") from exc
            return None

        files: dict[str, bytes] = {}
        for asset in self._mods:
            path = self._mod_file(asset)
            if path.is_file():
                files[asset] = path.read_bytes()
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

    def verify_mod_pak(self) -> tuple[bool, str]:
        """Check the installed override pak matches the current mod set."""
        target = self.mod_pak_path
        if not self._mods:
            if target.exists():
                return False, "Mod pak is present but no mods are active."
            return True, "No mods active; no mod pak installed."
        if not target.is_file():
            return False, "Mods are active but the mod pak is missing."
        try:
            _, entries = upak.read_index(str(target))
        except Exception as exc:
            return False, f"Mod pak is unreadable: {exc}"
        missing = set(self._mods) - set(entries)
        extra = set(entries) - set(self._mods)
        if missing or extra:
            return False, f"Mod pak is out of date ({len(missing)} missing, {len(extra)} stale)."
        return True, f"{len(entries)} mod(s) installed in {target.name}."

    def close(self) -> None:
        self.archive.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
