"""Mod packs - one `.pgmod` file that carries a whole mod setup.

A pack is a zip holding `manifest.json` and the author's own imported files.
It never carries game files: textures, audio and models travel as the source
PNG / WAV / model the author imported, and everything else as a *recipe* -
player edits, an added player's donor and details, slider values, campaign
edits, rules and camera - that the receiving PC rebuilds from its own copy of
the game. A PG2-imported player is replayed from the receiver's own PG2
install, and skipped where there is none.

Manifest entries (`kind` decides the rest):

    texture   asset, file
    model     asset, file
    audio     asset, file
    player    asset, edits, identity, animations          (a shipped player)
    added     recipe (rosteradd fields), edits, animations, art: [texture...]
    pg2       recipe (pg2 options), edits
    sliders   values, preset, tournaments
    campaign  edits
    rules     values
    camera    values
    move      move (Dunk, ...), source, players + share | replaces

A player or added entry may hold `look`: which PG2 player and clothes (or which jersey) the look
came from. Looks and moves are made again from the receiver's own PG2.

Installing is ordinary edits through `ModManager`, so in the app it is staged
like anything else: previewable, undoable, and not in the game until Save.
"""

from __future__ import annotations

import json
import os
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from . import __version__

FILE_SUFFIX = ".pgmod"
FORMAT = 1
MANIFEST = "manifest.json"
MAX_FILE = 64 * 1024 * 1024

TEXTURE, MODEL, AUDIO = "texture", "model", "audio"
PLAYER, ADDED, PG2 = "player", "added", "pg2"
SLIDERS, CAMPAIGN, RULES, CAMERA = "sliders", "campaign", "rules", "camera"
TEAM, TIPS, PHYSICS = "team", "tips", "physics"
MOVE = "move"
LINE_UP = "team_order"
# A pack can name game plugins it wants, never carry or switch one on: plugins
# are programs, so the receiver turns them on themselves, and only plugins
# this app ships can be named at all.
PLUGIN = "plugin"
ORDER = (ADDED, PG2, TEAM, PLAYER, LINE_UP, TEXTURE, MODEL, AUDIO, SLIDERS, CAMPAIGN, TIPS, RULES,
         PHYSICS, CAMERA, MOVE, PLUGIN)
KIND_TITLES = {
    MOVE: "PG2 move", LINE_UP: "Player order",
    "tips": "Loading tips",
    "physics": "Physics",
    TEXTURE: "Texture", MODEL: "Model", AUDIO: "Sound", PLAYER: "Player edit",
    ADDED: "Added player", PG2: "PG2 player", TEAM: "Team name", SLIDERS: "CPU sliders",
    CAMPAIGN: "Campaign", RULES: "Match rules", CAMERA: "Camera", PLUGIN: "Game plugin",
}


class PackError(ValueError):
    pass


@dataclass
class Entry:
    id: str
    kind: str
    title: str
    data: dict = field(default_factory=dict)

    def to_json(self) -> dict:
        return {"id": self.id, "kind": self.kind, "title": self.title, **self.data}


@dataclass
class Pack:
    name: str
    author: str = ""
    description: str = ""
    entries: list[Entry] = field(default_factory=list)
    path: Path | None = None
    skipped: list[str] = field(default_factory=list)    # export notes


def _look(record) -> dict:
    return {"look": record.look["recipe"]} if record.look.get("recipe") else {}


def _short(asset: str) -> str:
    return asset.rsplit("/", 1)[-1].removesuffix(".uasset")


# --------------------------------------------------------------------------
# collecting what is active
# --------------------------------------------------------------------------

def collect(mm) -> tuple[Pack, dict[str, Path]]:
    """Everything active in `mm` as pack entries, plus the files they need."""
    from . import modmanager as M

    pack = Pack(name="My mods")
    files: dict[str, Path] = {}
    records = {a: r for a, r in mm._mods.items() if not r.is_placeholder}
    added_players = {a: r for a, r in records.items() if r.kind == M.ROSTER and r.is_added}

    def source_of(record, arcdir: str) -> str | None:
        src = Path(record.source_image) if record.source_image else None
        if src is None or not src.is_file():
            pack.skipped.append(f"{_short(record.asset)}: the imported source file is gone")
            return None
        if src.stat().st_size > MAX_FILE:
            pack.skipped.append(f"{_short(record.asset)}: source file over 64 MB")
            return None
        name = f"{arcdir}/{len(files):04d}_{src.name}"
        files[name] = src
        return name

    def owner(record) -> str:
        return (record.added or {}).get("owner", "")

    for asset, record in sorted(added_players.items()):
        recipe = {k: v for k, v in record.added.items() if k not in ("uid",)}
        art = []
        for a2, r2 in sorted(records.items()):
            if owner(r2) == asset and r2.kind == M.TEXTURE and "pg2" not in recipe \
                    and a2 not in record.look.get("files", ()):
                name = source_of(r2, "textures")
                if name:
                    art.append({"asset": a2, "file": name})
        kind = PG2 if "pg2" in recipe else ADDED
        title = f"{recipe.get('first_name', '')} {recipe.get('last_name', '')}".strip() \
            or _short(asset)
        pack.entries.append(Entry(f"{kind}:{asset}", kind, title, {
            "asset": asset, "recipe": recipe, "edits": record.edits,
            "identity": record.identity, "animations": record.animations,
            "art": art, **_look(record)}))

    for asset, record in sorted(records.items()):
        if record.is_added:
            continue                        # added players' own parts travel above
        if record.kind == M.TEXTURE:
            name = source_of(record, "textures")
            if name:
                pack.entries.append(Entry(f"texture:{asset}", TEXTURE, _short(asset),
                                          {"asset": asset, "file": name}))
        elif record.kind == M.MESH:
            name = source_of(record, "models")
            if name:
                pack.entries.append(Entry(f"model:{asset}", MODEL, _short(asset),
                                          {"asset": asset, "file": name}))
        elif record.kind == M.AUDIO:
            name = source_of(record, "audio")
            if name:
                pack.entries.append(Entry(f"audio:{asset}", AUDIO, _short(asset),
                                          {"asset": asset, "file": name}))
        elif record.kind == M.TEAM_KIND:
            team = record.identity.get("team", "")
            pack.entries.append(Entry(f"team:{team}", TEAM, record.label, {
                "asset": asset, "team": team, "name": record.identity.get("name", "")}))
        elif record.kind == M.ROSTER and (record.edits or record.identity
                                          or record.animations or record.look):
            pack.entries.append(Entry(f"player:{asset}", PLAYER,
                                      record.label or _short(asset), {
                                          "asset": asset, "edits": record.edits,
                                          "identity": record.identity,
                                          "animations": record.animations,
                                          **_look(record)}))

    for row in mm.imported_moves():
        to = {k: row[k] for k in ("players", "share", "replaces") if k in row}
        pack.entries.append(Entry(f"move:{row['id']}", MOVE, row["label"], {
            "move": row["kind"], "source": row["source"], **to}))

    if mm._sliders:
        pack.entries.append(Entry("sliders", SLIDERS, mm.slider_preset or "Custom set", {
            "values": mm._sliders, "preset": mm.slider_preset,
            "tournaments": mm.slider_tournaments}))
    if mm._campaign:
        pack.entries.append(Entry("campaign", CAMPAIGN,
                                  f"{len(mm._campaign)} tournament(s)",
                                  {"edits": mm._campaign}))
    if mm._tips:
        pack.entries.append(Entry("tips", TIPS, f"{len(mm._tips)} tip(s)",
                                  {"tips": {str(k): v for k, v in mm._tips.items()}}))
    orders = mm.team_orders()
    if orders:
        pack.entries.append(Entry("team_order", LINE_UP, f"{len(orders)} team(s)",
                                  {"teams": orders}))
    rules = mm.user_rules()
    if rules:
        pack.entries.append(Entry("rules", RULES, ", ".join(f"{k}={v}" for k, v in rules.items()),
                                  {"values": rules}))
    physics = mm.user_physics()
    if physics:
        pack.entries.append(Entry("physics", PHYSICS, f"{len(physics)} setting(s)",
                                  {"values": physics}))
    camera = mm.user_camera()
    if camera:
        pack.entries.append(Entry("camera", CAMERA, f"{len(camera)} setting(s)",
                                  {"values": camera}))
    from . import plugins
    shipped = {p.name for p in plugins.available()}
    for name in plugins.enabled(mm.game_root):
        if name in shipped:
            pack.entries.append(Entry(f"plugin:{name}", PLUGIN, name, {"plugin": name}))
    return pack, files


# --------------------------------------------------------------------------
# files
# --------------------------------------------------------------------------

def export(mm, path: str | os.PathLike, name: str, author: str = "",
           description: str = "", entry_ids: list[str] | None = None) -> Pack:
    """Write the chosen active mods (all when `entry_ids` is None) to a pack."""
    pack, files = collect(mm)
    if entry_ids is not None:
        wanted = set(entry_ids)
        pack.entries = [e for e in pack.entries if e.id in wanted]
    if not pack.entries:
        raise PackError("nothing to export")
    needed = set()
    for e in pack.entries:
        if "file" in e.data:
            needed.add(e.data["file"])
        needed.update(a["file"] for a in e.data.get("art", []))
    manifest = {"format": FORMAT, "name": name, "author": author,
                "description": description, "created": time.time(),
                "app_version": __version__,
                "entries": [e.to_json() for e in pack.entries]}
    path = Path(path)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(MANIFEST, json.dumps(manifest, indent=1))
        for arc in sorted(needed):
            z.write(files[arc], arc)
    os.replace(tmp, path)
    pack.name, pack.author, pack.description, pack.path = name, author, description, path
    return pack


def read(path: str | os.PathLike) -> Pack:
    path = Path(path)
    try:
        with zipfile.ZipFile(path) as z:
            blob = json.loads(z.read(MANIFEST).decode("utf-8"))
            names = set(z.namelist())
    except (OSError, KeyError, zipfile.BadZipFile, ValueError) as exc:
        raise PackError(f"not a mod pack: {exc}") from exc
    if blob.get("format") != FORMAT:
        raise PackError("this pack is from a newer version of the app")
    entries = []
    for raw in blob.get("entries", []):
        raw = dict(raw)
        kind = raw.pop("kind", "")
        if kind not in KIND_TITLES:
            continue
        for ref in [raw.get("file")] + [a.get("file") for a in raw.get("art", [])]:
            if ref is not None and (ref not in names or ref.startswith(("/", "..")) or ".." in ref):
                raise PackError(f"the pack is missing or misnames {ref}")
        entries.append(Entry(raw.pop("id", kind), kind, raw.pop("title", kind), raw))
    entries.sort(key=lambda e: ORDER.index(e.kind))
    return Pack(blob.get("name", path.stem), blob.get("author", ""),
                blob.get("description", ""), entries, path)


# --------------------------------------------------------------------------
# preview and install
# --------------------------------------------------------------------------

def preview(mm, pack: Pack) -> list[tuple[Entry, str, bool]]:
    """(entry, what installing it will do, whether it can be installed)."""
    rows = []
    taken = mm.taken_slots()
    pg2_ok = None
    for e in pack.entries:
        asset = e.data.get("asset", "")
        if e.kind in (TEXTURE, MODEL, AUDIO, PLAYER, TEAM):
            if asset not in mm.archive:
                rows.append((e, "not in your copy of the game", False))
                continue
            current = mm._mods.get(asset)
            rows.append((e, "replaces your own mod" if current else "new", True))
        elif e.kind in (ADDED, PG2):
            index = int(e.data["recipe"].get("index", -1))
            existing = mm._mods.get(asset)
            if existing is not None and existing.is_added:
                rows.append((e, "already added here - skipped", False))
            elif index in taken:
                rows.append((e, f"slot {index:03d} is taken here - skipped", False))
            elif e.kind == PG2 and not _pg2_enabled():
                rows.append((e, "PG2 import is switched off in this version - skipped", False))
            elif e.kind == PG2:
                if pg2_ok is None:
                    from . import pg2
                    pg2_ok = pg2.detect_pg2_root() is not None
                rows.append((e, "rebuilt from your NBA Playgrounds 2 install" if pg2_ok
                             else "needs NBA Playgrounds 2 installed - skipped", pg2_ok))
            else:
                rows.append((e, f"new player in slot {index:03d}", True))
        elif e.kind == MOVE:
            if pg2_ok is None:
                from . import pg2
                pg2_ok = pg2.detect_pg2_root() is not None
            rows.append((e, "made from your NBA Playgrounds 2 install" if pg2_ok
                         else "needs NBA Playgrounds 2 installed - skipped", pg2_ok))
        elif e.kind == SLIDERS:
            rows.append((e, "replaces your slider set" if mm._sliders else "new", True))
        elif e.kind == CAMPAIGN:
            rows.append((e, "replaces your campaign edits" if mm._campaign else "new", True))
        elif e.kind == TIPS:
            rows.append((e, "replaces your loading tips" if mm._tips else "new", True))
        elif e.kind == LINE_UP:
            both = set(mm.team_orders()) & set(e.data["teams"])
            rows.append((e, f"replaces your order for {len(both)} team(s)" if both else "new",
                         True))
        elif e.kind == RULES:
            rows.append((e, "replaces your rules" if mm.user_rules() else "new", True))
        elif e.kind == PHYSICS:
            rows.append((e, "replaces your physics" if mm.user_physics() else "new", True))
        elif e.kind == CAMERA:
            rows.append((e, "replaces your camera" if mm.user_camera() else "new", True))
        elif e.kind == PLUGIN:
            from . import plugins
            name = str(e.data.get("plugin", ""))
            if name in plugins.enabled(mm.game_root):
                rows.append((e, "asks for a game plugin you already have on", False))
            elif any(p.name == name for p in plugins.available()):
                rows.append((e, "asks for a game plugin (a program that runs in the game) - "
                                "not turned on; do that yourself on the Home tab", False))
            else:
                rows.append((e, "asks for a game plugin this app does not have - skipped",
                             False))
    return rows


# --------------------------------------------------------------------------
# conflicts: what the pack and your own mods both touch
# --------------------------------------------------------------------------

KEEP, TAKE, MERGE = "mine", "pack", "merge"
MERGEABLE = (PLAYER, RULES, CAMERA, CAMPAIGN, TIPS, PHYSICS)


@dataclass
class Conflict:
    entry: Entry
    lines: list[str]          # what differs, for the dialog
    mergeable: bool
    same: bool = False        # the pack's version equals yours: nothing to do


def _show(value):
    """A value as a conflict line shows it: a picked move set by its size, a
    player blueprint by its file name."""
    if isinstance(value, list):
        return f"{len(value)} picked moves"
    if isinstance(value, str) and value.endswith(".uasset"):
        return value.rsplit("/", 1)[-1].removesuffix(".uasset")
    return value


def _dict_diff(mine: dict, theirs: dict, labels: dict | None = None) -> list[str]:
    labels = labels or {}
    out = []
    for key in sorted(set(mine) | set(theirs)):
        a, b = mine.get(key), theirs.get(key)
        name = labels.get(key, key)
        if key not in theirs:
            out.append(f"{name}: yours {_show(a)} (the pack does not set it)")
        elif key not in mine:
            out.append(f"{name}: pack sets {_show(b)}")
        elif a != b:
            out.append(f"{name}: yours {_show(a)}, pack {_show(b)}")
    return out


def _plain_name(name: str) -> str:
    """Strip the store's hash prefix and the pack's counter from a file name."""
    import re
    return re.sub(r"^(\d{4}_)?([0-9a-f]{16}_)?", "", name)


def _digest_file(path: Path) -> str:
    import hashlib
    return hashlib.sha1(path.read_bytes()).hexdigest()


def _digest_member(pack: Pack, name: str) -> str:
    import hashlib
    with zipfile.ZipFile(pack.path) as z:
        return hashlib.sha1(z.read(name)).hexdigest()


def conflicts(mm, pack: Pack) -> list[Conflict]:
    """Every pack entry that overlaps one of your active mods, with the details."""
    from . import roster
    labels = {k: f.label for k, f in roster.ALL_FIELDS.items()}
    out = []
    by_index = {p.index: p.name for p in mm.players()}
    for e in pack.entries:
        d, asset = e.data, e.data.get("asset", "")
        mine = mm._mods.get(asset) if asset else None
        if e.kind in (TEXTURE, MODEL, AUDIO) and mine is not None:
            yours = Path(mine.source_image) if mine.source_image else None
            same = (yours is not None and yours.is_file()
                    and _digest_file(yours) == _digest_member(pack, d["file"]))
            out.append(Conflict(e, ["the same file as yours" if same else
                                    f"yours: {_plain_name(yours.name) if yours else 'imported earlier'}",
                                    f"pack's: {_plain_name(Path(d['file']).name)}"][:1 if same else 2],
                                False, same=same))
        elif e.kind == TEAM and mine is not None:
            yours = mine.identity.get("name", "")
            same = yours == d["name"]
            out.append(Conflict(e, ["the same name as yours"] if same else
                                [f"yours: {yours}, pack's: {d['name']}"], False, same=same))
        elif e.kind == PLAYER and mine is not None:
            lines = (_dict_diff(mine.edits, d.get("edits") or {}, labels)
                     + _dict_diff(mine.identity, d.get("identity") or {})
                     + _dict_diff(mine.animations, d.get("animations") or {}))
            out.append(Conflict(e, lines, True, same=not lines))
        elif e.kind in (ADDED, PG2):
            index = int(d["recipe"].get("index", -1))
            if mine is not None and mine.is_added:
                out.append(Conflict(e, ["you already have this added player"], False,
                                    same=True))
            elif index in by_index:
                out.append(Conflict(e, [f"slot {index:03d} is {by_index[index]} here"],
                                    False))
        elif e.kind == SLIDERS and mm._sliders:
            diff = sum(1 for k, v in d["values"].items() if mm._sliders.get(k) != v)
            diff += sum(1 for k in mm._sliders if k not in d["values"])
            lines = (["the same slider values as yours"] if diff == 0 else
                     [f"yours: {mm.slider_preset or 'custom'}, "
                      f"pack's: {d.get('preset') or 'custom'}",
                      f"{diff} slider(s) differ"])
            out.append(Conflict(e, lines, False, same=diff == 0))
        elif e.kind == CAMPAIGN and mm._campaign:
            mine_json = json.loads(json.dumps(mm._campaign))
            same = all(mine_json.get(t) == d["edits"][t] for t in d["edits"])
            both = sorted(set(mm._campaign) & set(d["edits"]))
            lines = (["the same edits as yours"] if same else
                     [f"both edit tournament {t}" for t in both]
                     or ["you edit other tournaments; merge keeps both"])
            out.append(Conflict(e, lines, True, same=same))
        elif e.kind == LINE_UP and set(mm.team_orders()) & set(d["teams"]):
            mine = mm.team_orders()
            both = [t for t in sorted(d["teams"]) if t in mine and mine[t] != d["teams"][t]]
            out.append(Conflict(e, [f"both order the players of {t}" for t in both]
                                or ["the same order as yours"], False, same=not both))
        elif e.kind == TIPS and mm._tips:
            theirs = {int(k): v for k, v in d["tips"].items()}
            both = [i for i in sorted(set(mm._tips) & set(theirs)) if mm._tips[i] != theirs[i]]
            same = not both and all(mm._tips.get(i) == v for i, v in theirs.items())
            lines = (["the same tips as yours"] if same else
                     [f"both change tip {i + 1}" for i in both]
                     or ["you change other tips; merge keeps both"])
            out.append(Conflict(e, lines, True, same=same))
        elif e.kind in (RULES, CAMERA, PHYSICS):
            current = (mm.user_rules() if e.kind == RULES else mm.user_camera()
                       if e.kind == CAMERA else mm.user_physics())
            if current:
                lines = _dict_diff(current, d["values"])
                out.append(Conflict(e, lines, True, same=not lines))
    return out


def _merged(mm, e: Entry) -> Entry:
    """The entry with your own values kept wherever the pack does not set them."""
    d = dict(e.data)
    if e.kind == PLAYER:
        mine = mm._mods.get(d["asset"])
        if mine is not None:
            d["edits"] = {**mine.edits, **(d.get("edits") or {})}
            d["identity"] = {**mine.identity, **(d.get("identity") or {})}
            d["animations"] = {**mine.animations, **(d.get("animations") or {})}
    elif e.kind == RULES:
        d["values"] = {**mm.user_rules(), **d["values"]}
    elif e.kind == CAMERA:
        d["values"] = {**mm.user_camera(), **d["values"]}
    elif e.kind == PHYSICS:
        d["values"] = {**mm.user_physics(), **d["values"]}
    elif e.kind == CAMPAIGN:
        merged = {t: dict(v) for t, v in mm._campaign.items()}
        for t, v in d["edits"].items():
            merged[t] = {**merged.get(t, {}), **v}
        d["edits"] = merged
    elif e.kind == TIPS:
        d["tips"] = {**{str(k): v for k, v in mm._tips.items()}, **d["tips"]}
    return Entry(e.id, e.kind, e.title, d)


def install(mm, pack: Pack, entry_ids: list[str] | None = None,
            work_dir: str | os.PathLike | None = None,
            choices: dict[str, str] | None = None) -> tuple[list[str], list[str]]:
    """Apply the chosen entries. Returns (done, problems).

    `choices` settles conflicts per entry id: "pack" (the default) takes the
    pack's version, "mine" skips the entry, "merge" keeps your values where the
    pack does not set them (players, rules, camera, campaign).
    """
    import tempfile
    choices = choices or {}
    wanted = None if entry_ids is None else set(entry_ids)
    plan = []
    for e, _, ok in preview(mm, pack):
        if wanted is not None and e.id not in wanted:
            continue
        choice = choices.get(e.id, TAKE)
        if choice == KEEP:
            continue
        if choice == MERGE and e.kind in MERGEABLE:
            e = _merged(mm, e)
        plan.append((e, ok))
    done, problems = [], []
    history = getattr(mm, "history", None)
    if history is not None:
        history.capture("Before installing a pack")
    start = history.pos if history is not None else None
    tmp = Path(work_dir) if work_dir else Path(tempfile.mkdtemp(prefix="nbapg_pack_"))
    tmp.mkdir(parents=True, exist_ok=True)
    opened: list = []

    def two():
        """The receiver's PG2, opened once and only when something needs it."""
        if not opened:
            from . import pg2
            root = pg2.detect_pg2_root()
            if root is None:
                raise PackError("NBA Playgrounds 2 is not installed")
            opened.append(pg2.PG2Archive(root))
        return opened[0]

    with zipfile.ZipFile(pack.path) as z:
        def extract(ref: str) -> Path:
            target = tmp / Path(ref).name
            with z.open(ref) as src, open(target, "wb") as dst:
                dst.write(src.read(MAX_FILE + 1)[:MAX_FILE])
            return target

        for e, ok in plan:
            if not ok:
                continue
            d = e.data
            try:
                if e.kind == TEXTURE:
                    mm.import_image(d["asset"], extract(d["file"]), apply=False)
                elif e.kind == MODEL:
                    mm.import_model(d["asset"], extract(d["file"]), apply=False)
                elif e.kind == AUDIO:
                    mm.queue_audio(d["asset"], extract(d["file"]))
                    mm.apply_audio_mods()
                elif e.kind == TEAM:
                    mm.rename_team(d["team"], d["name"], apply=False)
                elif e.kind == PLAYER:
                    mm.edit_player(d["asset"], d.get("edits"), d.get("identity"),
                                   apply=False, animations=d.get("animations") or None)
                    if d.get("look"):
                        _wear(mm, d["asset"], d["look"], two)
                elif e.kind == ADDED:
                    asset = _install_added(mm, d, extract)
                    if d.get("look"):
                        _wear(mm, asset, d["look"], two)
                elif e.kind == MOVE:
                    _install_move(mm, d, two())
                elif e.kind == PG2:
                    _install_pg2(mm, d)
                elif e.kind == SLIDERS:
                    mm.apply_sliders(d["values"], preset=d.get("preset", ""),
                                     tournaments=bool(d.get("tournaments")), apply=False)
                elif e.kind == CAMPAIGN:
                    mm.apply_campaign(d["edits"], apply=False)
                elif e.kind == TIPS:
                    mm.set_loading_tips({int(k): v for k, v in d["tips"].items()}, apply=False)
                elif e.kind == LINE_UP:
                    for team, names in d["teams"].items():
                        here = {p.file_name for p in mm.team_order(team)}
                        names = [n for n in names if n in here]
                        if names:
                            mm.set_team_order(team, names, apply=False)
                elif e.kind == RULES:
                    mm.apply_rules(d["values"])
                elif e.kind == CAMERA:
                    mm.apply_user_camera(d["values"])
                elif e.kind == PHYSICS:
                    mm.apply_physics(d["values"])
                done.append(f"{KIND_TITLES[e.kind]}: {e.title}")
            except Exception as exc:          # one bad entry must not stop the rest
                problems.append(f"{KIND_TITLES[e.kind]} {e.title}: {exc}")
    for archive in opened:
        archive.close()
    mm.rebuild_mod_pak()
    history = getattr(mm, "history", None)
    if history is not None and start is not None and history.pos > start:
        history.squash(start, f"Installed pack {pack.name}")
    return done, problems


_ADD_FIELDS = ("first_name", "last_name", "short_name", "team", "index", "rarity",
               "archetype", "models", "icons", "head_mesh", "body_mesh", "outfit_mesh",
               "own_art")


def _wear(mm, asset: str, recipe: dict, two) -> None:
    jersey = recipe.get("jersey")
    if jersey:                              # made of this game's own uniforms
        kit = next((k for k in mm.uniforms() if k.key == jersey["kit"]), None)
        if kit is None:
            raise PackError("the uniform of this jersey is not in your game")
        mm.wear_jersey(asset, kit, jersey["name"], jersey["number"], apply=False)
        return
    mm.wear_pg2_player(asset, two(), recipe.get("player", ""), bool(recipe.get("card")),
                       apply=False, items=recipe.get("items", ()))


def _install_move(mm, d: dict, archive) -> None:
    from . import crossmoves
    source = crossmoves.Game(archive)
    move = next((m for m in source.moves() if (m.kind, m.key) == (d["move"], d["source"])), None)
    if move is None:
        raise PackError(f"{d['source']} is not in your NBA Playgrounds 2")
    target = None
    if d.get("replaces"):
        target = next((m for m in mm.game_moves().moves()
                       if (m.kind, m.key) == (d["move"], d["replaces"])), None)
        if target is None:
            raise PackError(f"{d['replaces']} is not in your game")
    root = crossmoves.PG1_ROOT
    here = [p for p in (f"{root}{x}.uasset" for x in d.get("players", ()))
            if p in mm.archive or p in mm._mods]
    if target is None and not here:
        raise PackError("none of the players it was given to are here")
    mm.import_move(source, move, here, float(d.get("share", 0.5)), target, apply=False)


def _install_added(mm, d: dict, extract) -> str:
    recipe = d["recipe"]
    kwargs = {k: recipe[k] for k in _ADD_FIELDS if k in recipe}
    record = mm.add_player(recipe["donor"], kwargs.pop("first_name"),
                           kwargs.pop("last_name"), apply=False, **kwargs)
    if d.get("edits") or d.get("identity") or d.get("animations"):
        mm.edit_player(record.asset, d.get("edits"), d.get("identity"), apply=False,
                       animations=d.get("animations") or None)
    for art in d.get("art", []):
        mm.import_image(art["asset"], extract(art["file"]), apply=False)
    return record.asset


def _pg2_enabled() -> bool:
    from . import features
    return features.PG2_IMPORT


def _install_pg2(mm, d: dict) -> None:
    from . import pg2
    recipe = d["recipe"]
    opts = recipe.get("pg2", {})
    root = pg2.detect_pg2_root()
    if root is None:
        raise PackError("NBA Playgrounds 2 is not installed")
    archive = pg2.PG2Archive(root)
    player = next((p for p in pg2.list_players(archive)
                   if p.folder == opts.get("folder")), None)
    if player is None:
        raise PackError(f"{opts.get('folder')} is not in your NBA Playgrounds 2")
    jersey = recipe.get("jersey", {})
    mm.import_pg2_player(
        archive, player, donor_asset=recipe.get("donor", ""),
        index=recipe.get("index"), apply=False,
        mesh_method=opts.get("head_method", "transplant"),
        jersey_number=jersey.get("number", ""),
        jersey_route=jersey.get("route", "child"),
        face_route=opts.get("face_route", "own"),
        animations=d.get("animations") or None)
    if d.get("edits"):
        mm.edit_player(d["asset"], d["edits"], apply=False)
