"""Moves carried between the two games: a dunk, shot, dribble or pass with its row.

`crossanim` turns the motion over. A move is more than motion, though: each game
keeps lists of variations (`DunkVariations`, ...) whose rows say when a montage
may play and when the ball must leave the hand. Both games use nearly the same
rows, so a row crosses as plain values and is laid over a row of the target
game, which supplies whatever the source has no equal of.

* **One player.** PG1 players own whole lists or none, so theirs is copied from
  what they inherit and the move added. PG2 players have short lists of their own
  (`Legendary*Variations`) on top of the common ones, and the move goes there.
* **Everyone.** The converted montage is saved under the name of the one it
  replaces, and every row naming that montage gets the new timing.
"""

from __future__ import annotations

import copy
import re
from collections.abc import Callable
from dataclasses import dataclass, field

from . import crossanim, pg2pkg, upackage
from .crossanim import PG1_ROOT, CrossError, PG1View
from .pg2pkg import Native, ObjectRef, Prop, SoftPath, StructArray

PARAMETERS = "Characters/Blueprints/Parameters/"
STOCK = {1: PARAMETERS + "_Default", 2: PARAMETERS + "_DefaultPlayerParameters"}
PREFIX = {1: "PG1_", 2: "PG2_"}             # new packages are named for their game

KINDS = {
    "Dunk": "Dunks", "AlleyOop": "Alley-oops", "Shoot": "Jump shots",
    "FingerRoll": "Layups and finger rolls", "Pass": "Passes", "Dribble": "Dribble moves",
    "Rebound": "Rebounds", "Blocking": "Blocks",
}
# What decides whether a row can play at all.
_WHEN = {
    "Dunk": ("BasketPosition",), "AlleyOop": ("BasketPosition",),
    "Shoot": ("BasketPosition", "ShotType", "ShotArea"), "FingerRoll": (),
    "Pass": ("PassDirection", "MoveDirection", "BouncingPass", "ThrowIn"),
    "Dribble": ("DribbleDirection",), "Rebound": ("Type", "DirectionMask"),
    "Blocking": ("Type",),
}
# What belongs to the motion rather than to when it plays.
_TIMING = ("MaxTime", "OkTime", "OkAmplitude", "PointTo", "PointToMirrorAxis",
           "PointToExtraAngle", "ExtraAngle", "AdjustDistance", "AdjustData", "AdjustTime",
           "PassReceiveOkTime", "OkPassStartTime")
_MONTAGES = ("Montage", "LowMontage", "HighMontage")
_OWN = {*_MONTAGES, "Description", "AnimSeqInstance", "BasketAnims", "CineType", "Weight",
        "Disabled", "RejectChance", "RandomProbability"}
# PG1's values its own lists happen not to use (read from its program).
_UNUSED = ("EShotAreaEnum::AS_InsideTwoPointsArea", "EShotAreaEnum::AS_OutsideTwoPointsArea",
           "EBasketPositionEnum::BP_Back", "EBasketPositionEnum::BP_Left",
           "EBasketPositionEnum::BP_Right", "EDribbleDirection::DD_Back")
_SAME = {"undefined": "indiferent", "indiferent": "undefined"}
# How much of the time a player's imported move is picked where it can be.
SHARES = {"Now and then": 0.25, "Often": 0.5, "Nearly always": 0.9}


def list_name(kind: str, game: int, own: bool = False) -> str:
    return ("Legendary" if own and game == 2 else "") + kind + "Variations"


class Sheet:
    """A blueprint's stored values, of either game, to read and rewrite."""

    def __init__(self, game: int, data):
        self.game = game
        if game == 1:
            self.view = PG1View(data)
            self.export = self.view.default_object()
            r = pg2pkg._Reader(self.view, self.view.payload(self.export))
            self.items = pg2pkg._read_props(r)
            self._tail = r.take(len(r.d) - r.p)
        else:
            self.view = pg2pkg.Package.from_parts(*data)
            self.export = self.view.default_object()
            self._list = self.view.properties(self.export)
            self.items = self._list.items

    def rows(self, name: str) -> list[list[Prop]]:
        p = crossanim.prop(self.items, name)
        return p.value.items if p is not None and isinstance(p.value, StructArray) else []

    def path(self, value) -> str:
        """The content path a montage value names."""
        text = value.path if isinstance(value, SoftPath) else \
            self.view.object_path(value.index) if isinstance(value, ObjectRef) and value.index \
            else ""
        return text.partition(".")[0].removeprefix("/Game/")

    def montage(self, path: str):
        """A value naming a montage, as this game stores it."""
        name = path.rsplit("/", 1)[-1]
        if self.game == 2:
            return SoftPath(f"/Game/{path}.{name}")
        view = self.view

        def imported(package, kind, outer, text):
            entry = upackage.ObjectImport(view.fname(package), view.fname(kind), outer,
                                          view.fname(text))
            if entry not in view.imports:
                view.imports.append(entry)
            return -view.imports.index(entry) - 1

        outer = imported("/Script/CoreUObject", "Package", 0, "/Game/" + path)
        return ObjectRef(imported("/Script/Engine", "AnimMontage", outer, name))

    def save(self):
        if self.game == 2:
            self._list.commit()
            return self.view.to_parts()
        self.view.package.set_export_blob(
            self.export, pg2pkg._write_props(self.view, self.items) + self._tail)
        return self.view.package.to_bytes()


# --------------------------------------------------------------------------
# rows as plain values
# --------------------------------------------------------------------------

def _word(value: str) -> str:
    """`EBasketPositionEnum::BP_Front` and `ENB2BasketPosition::Front` -> "front"."""
    return re.sub(r"^[A-Z]{2,4}_", "", value.rpartition("::")[2]).lower()


def _plain(value):
    if isinstance(value, Native):
        return {"native": list(value.values)}
    if isinstance(value, list):
        return {"struct": {p.name: _plain(p.value) for p in value if isinstance(p, Prop)}}
    if isinstance(value, str) and "::" in value:
        return {"enum": _word(value)}
    return value if isinstance(value, (int, float, bool, str)) else None


def read_row(items: list[Prop]) -> dict:
    """What a row says, without what only its own game understands."""
    out = {p.name: _plain(p.value) for p in items if p.name not in _OWN}
    return {k: v for k, v in out.items() if v is not None}


class Words:
    """The enum values one game's lists use, by plain word."""

    def __init__(self, stock: Sheet):
        self._by_enum: dict[str, dict[str, str]] = {}
        for text in _UNUSED if stock.game == 1 else ():
            self._by_enum.setdefault(text.partition("::")[0], {})[_word(text)] = text
        for kind in KINDS:
            for row in stock.rows(list_name(kind, stock.game)):
                for p in row:
                    if isinstance(p.value, str) and "::" in p.value:
                        known = self._by_enum.setdefault(p.value.partition("::")[0], {})
                        known.setdefault(_word(p.value), p.value)

    def find(self, like: str, word: str) -> str:
        known = self._by_enum.get(like.partition("::")[0], {})
        return known.get(word) or known.get(_SAME.get(word, ""), "")


def _lay(items: list[Prop], row: dict, words: Words, only=None) -> None:
    """Put a plain row's values into the properties of a stored one."""
    for p in items:
        new = row.get(p.name)
        if new is None or p.name in _OWN or (only is not None and p.name not in only):
            continue
        if isinstance(new, dict):
            if "enum" in new and isinstance(p.value, str):
                p.value = words.find(p.value, new["enum"]) or p.value
            elif "native" in new and isinstance(p.value, Native) \
                    and len(new["native"]) == len(p.value.values):
                p.value.values[:] = new["native"]
            elif "struct" in new and isinstance(p.value, list):
                _lay(p.value, new["struct"], words)
        elif isinstance(p.value, bool) == isinstance(new, bool) \
                and isinstance(p.value, (int, float, bool, str)):
            p.value = type(p.value)(new)


def _when(kind: str, row: dict) -> dict:
    return {k: row[k] for k in _WHEN[kind] if k in row}


def situation(kind: str, row: dict) -> str:
    """When a move plays, for people: "front", "left, moving"."""
    words = [v["enum"] for v in _when(kind, row).values()
             if isinstance(v, dict) and v.get("enum") not in ("any", "isnotvalid", None)]
    if kind in ("Dunk", "Shoot", "FingerRoll", "AlleyOop") and row.get("DistanceMax"):
        words.append(f"{row.get('DistanceMin', 0) / 100:.1f}-{row['DistanceMax'] / 100:.1f} m")
    return ", ".join(re.sub(r"(?<=[a-z])(?=\d)", " ", w) for w in words)


# --------------------------------------------------------------------------
# what a game has
# --------------------------------------------------------------------------

@dataclass
class Move:
    kind: str
    montages: dict[str, str]        # "Montage" (blocks: also Low and High) -> content path
    row: dict                       # `read_row`
    players: list[str] = field(default_factory=list)    # whose own move it is
    common: bool = True             # anyone may do it

    @property
    def key(self) -> str:
        return self.montages["Montage"]

    @property
    def name(self) -> str:
        return self.key.rsplit("/", 1)[-1]


class Game:
    """One game's animations and move lists.

    `read` gives a blueprint as stored: bytes for PG1, (uasset, uexp) for PG2.
    """

    def __init__(self, archive, read: Callable | None = None):
        self.archive = archive
        self.game = 2 if hasattr(archive, "package") else 1
        self.library = crossanim.library(archive)
        self._read = read or self.shipped
        self._bones = None
        self._lower = {p.lower(): p for p in self.library.paths}
        self.stock = Sheet(self.game, self.shipped(STOCK[self.game]))
        self.words = Words(self.stock)

    def shipped(self, path: str):
        if self.game == 1:
            return self.archive.read(f"{PG1_ROOT}{path}.uasset")
        return self.archive.read_file(path + ".uasset"), self.archive.read_file(path + ".uexp")

    def view(self, path: str):
        data = self.shipped(path)
        return PG1View(data) if self.game == 1 else pg2pkg.Package.from_parts(*data)

    @property
    def bones(self):
        if self._bones is None:
            self._bones = crossanim.read_bones(self.view(crossanim.SKELETON.removeprefix("/Game/")))
        return self._bones

    def draft(self, path: str):
        return crossanim.read_draft(self.view(path), self.game, "/Game/" + path)

    def sheet(self, path: str) -> Sheet:
        return Sheet(self.game, self._read(path))

    def players(self) -> list[str]:
        return sorted(p for p in self.library.paths if p.startswith(PARAMETERS)
                      and re.match(r"\d{3}_", p.rsplit("/", 1)[-1]))

    def _move(self, kind: str, sheet: Sheet, items: list[Prop]) -> Move | None:
        paths = {p.name: self._lower.get(sheet.path(p.value).lower(), "")   # names ignore case
                 for p in items if p.name in _MONTAGES}
        paths = {k: v for k, v in paths.items() if v}
        return Move(kind, paths, read_row(items)) if "Montage" in paths else None

    def moves(self, progress=None) -> list[Move]:
        """Every move of the game, common ones first, then players' own."""
        out: dict[tuple[str, str], Move] = {}

        def add(kind, sheet, items, player=""):
            off = crossanim.prop(items, "Disabled")
            idle = off is not None and off.value
            if player and idle:
                return
            move = self._move(kind, sheet, items)
            if move is None:
                return
            known = out.setdefault((kind, move.key), move)
            if known is move:
                move.common = not player and not idle
            if player and not known.common and player not in known.players:
                known.players.append(player)

        for kind in KINDS:
            for items in self.stock.rows(list_name(kind, self.game)):
                add(kind, self.stock, items)
        people = self.players()
        for i, path in enumerate(people):
            if progress and progress(i, len(people)) is False:
                break
            try:
                sheet = Sheet(self.game, self.shipped(path))
            except (pg2pkg.PackageError, upackage.PackageError):
                continue
            for kind in KINDS:
                for items in sheet.rows(list_name(kind, self.game, own=True)):
                    add(kind, sheet, items, path.rsplit("/", 1)[-1])
        order = list(KINDS)
        return sorted(out.values(), key=lambda m: (order.index(m.kind), m.name.lower()))

    def naming(self, montage: str) -> list[str]:
        """Blueprints with a row for `montage`."""
        found, montage = [], montage.lower()
        for path in [STOCK[self.game], *self.players()]:
            sheet = Sheet(self.game, self.shipped(path))
            if any(sheet.path(p.value).lower() == montage for _, row in _all_rows(sheet)
                   for p in row if p.name == "Montage"):
                found.append(path)
        return found


def _all_rows(sheet: Sheet):
    for kind in KINDS:
        for own in (False, True) if sheet.game == 2 else (False,):
            for row in sheet.rows(list_name(kind, sheet.game, own)):
                yield kind, row


# --------------------------------------------------------------------------
# converting
# --------------------------------------------------------------------------

def _clips(draft) -> list[str]:
    found: dict[str, None] = {}

    def see(ref):
        if ref.kind == "AnimSequence" and ref.path:
            found[ref.path.partition(".")[0]] = None
        return ref

    for item in draft.objects:
        crossanim._map(item.props, see)
    return list(found)


def _same_motion(a, b) -> bool:
    return (a.clip.data, a.clip.bones, a.clip.offsets) == (b.clip.data, b.clip.bones,
                                                          b.clip.offsets)


def convert(source: Game, target: Game, move: Move,
            instead_of: Move | None = None) -> tuple[dict[str, object], dict[str, str], list[str]]:
    """A move's packages for the other game: (path -> package, its montages, notes).

    `instead_of` names the montages after a move of the target game, so that they
    take its place. Clips the target already has with the same motion are reused.
    """
    if source.game == target.game:
        raise CrossError("that move is already in this game")
    template = target.stock_animation if hasattr(target, "stock_animation") else None
    if template is None:
        template = target.stock_animation = next(iter(
            target._move("Dunk", target.stock, r).key
            for r in target.stock.rows("DunkVariations")
            if target._move("Dunk", target.stock, r)))
    files: dict[str, object] = {}
    names: dict[str, str] = {}
    notes: list[str] = []
    clips: dict[str, str] = {}

    def renamed(path: str) -> str:
        folder, _, stem = path.rpartition("/")
        return f"{folder}/{PREFIX[source.game]}{stem}"

    for role, path in move.montages.items():
        if instead_of is not None and role not in instead_of.montages:
            continue
        draft = source.draft(path)
        for clip in _clips(draft):
            if clip in clips:
                continue
            at = clip.removeprefix("/Game/")
            motion = source.draft(at)
            twin = target.library.find(clip)
            if twin:
                try:
                    if _same_motion(motion.main, target.draft(twin).main):
                        clips[clip] = "/Game/" + twin
                        continue
                except (CrossError, AttributeError):
                    pass
            new = renamed(at)
            made = crossanim.translate(motion, "/Game/" + new, target.library, source.bones)
            files[new] = crossanim.build(made, target.view(template))
            notes += made.notes
            clips[clip] = "/Game/" + new
        new = instead_of.montages[role] if instead_of is not None else renamed(path)
        made = crossanim.translate(draft, "/Game/" + new, target.library, clips=clips)
        files[new] = crossanim.build(made, target.view(template))
        notes += made.notes
        names[role] = new
    return files, names, list(dict.fromkeys(notes))


# --------------------------------------------------------------------------
# rows for the target game
# --------------------------------------------------------------------------

def _inherited(target: Game, sheet: Sheet, name: str) -> Sheet:
    """Where a PG1 player's list comes from: a parent player, or the stock."""
    seen = sheet
    for _ in range(4):
        own = next((e for i, e in enumerate(seen.view.exports)
                    if seen.view.class_of(i) == "BlueprintGeneratedClass"), None)
        if own is None:
            break
        parent = seen.view.object_path(own.super_index).partition(".")[0].removeprefix("/Game/")
        if parent not in target.library.paths or parent == STOCK[1]:
            break
        seen = target.sheet(parent)
        if seen.rows(name):
            return seen
    return target.stock


def _moved(items: list[Prop], source: Sheet, target: Sheet) -> list[Prop]:
    """Rows of one PG1 blueprint with their montages named from another."""
    def ref(value):
        path = source.path(value)
        return target.montage(path) if path else ObjectRef(0)
    return crossanim._map(items, ref)


def _new_row(target: Game, move: dict) -> list[Prop]:
    """A stored row for a move, shaped by the target's own nearest one."""
    kind, row = move["kind"], move["row"]
    wanted = _when(kind, row)
    best, score = None, -1
    for items in target.stock.rows(list_name(kind, target.game)):
        have = read_row(items)
        n = sum(have.get(k) == v for k, v in wanted.items())
        if n > score:
            best, score = items, n
    if best is None:
        raise CrossError(f"this game has no list of {KINDS[kind].lower()}")
    new = copy.deepcopy(best)
    _lay(new, row, target.words)
    got = read_row(new)
    for key, value in wanted.items():
        if key in got and got[key] != value and not (
                isinstance(value, dict) and _SAME.get(value.get("enum")) == got[key].get("enum")):
            raise CrossError(f"{move['label']} plays in a situation this game does not have")
    return new


def give(target: Game, data, moves: list[dict]):
    """A player's blueprint with imported moves in their own lists.

    A move is {"kind", "label", "row", "montages", "share"}. Rows already naming
    one of its montages are replaced, so giving twice is the same as once.
    """
    sheet = Sheet(target.game, data)
    ours = {m["montages"]["Montage"].lower() for m in moves}
    for kind in dict.fromkeys(m["kind"] for m in moves):
        name = list_name(kind, target.game, own=True)
        stock = crossanim.prop(target.stock.items, list_name(kind, target.game))
        held = crossanim.prop(sheet.items, name)
        if held is None:
            if target.game == 1:
                origin = _inherited(target, sheet, name)
                held = _moved([crossanim.prop(origin.items, name)], origin, sheet)[0]
            else:
                held = copy.deepcopy(stock)
                held.name = held.value.name = name
                held.value.items = []
            _insert(sheet, held, target)
        rows = [r for r in held.value.items
                if sheet.path(crossanim.prop(r, "Montage").value).lower() not in ours]
        pool = rows if target.game == 1 else rows + target.stock.rows(list_name(kind, 2))
        for move in (m for m in moves if m["kind"] == kind):
            new = _new_row(target, move)
            when = _when(kind, read_row(new))
            weight = 0
            for r in pool:
                off = crossanim.prop(r, "Disabled")
                if (off is None or not off.value) and _when(kind, read_row(r)) == when:
                    weight += crossanim.prop(r, "Weight").value
            share = min(max(float(move.get("share", 0.5)), 0.01), 0.95)
            for p in new:
                if p.name in _MONTAGES:
                    path = move["montages"].get(p.name)
                    p.value = sheet.montage(path) if path else \
                        sheet.montage(target.stock.path(p.value))
                elif p.name == "Weight":
                    p.value = max(1, round(weight * share / (1 - share)))
                elif p.name == "Disabled":
                    p.value = False
                elif p.name == "RejectChance":
                    p.value = 0.0
                elif p.name == "PlayerLevel" and p.value > 0:
                    p.value = -1                # theirs from the start
            rows.append(new)
        held.value.items = rows
    return sheet.save()


def _insert(sheet: Sheet, held: Prop, target: Game) -> None:
    """Add a list where the game's own order of properties has it."""
    if sheet.game == 2:
        at = next((i for i, p in enumerate(sheet.items) if p.name in ("Rarity", "ItemID")),
                  len(sheet.items))
    else:
        order = {p.name: i for i, p in enumerate(target.stock.items)}
        mine = order[held.name]
        at = next((i for i, p in enumerate(sheet.items) if order.get(p.name, -1) > mine),
                  len(sheet.items))
    sheet.items.insert(at, held)


def retime(target: Game, data, moves: list[dict]):
    """A blueprint whose rows for replaced montages fit what they now play.

    Here a move's montages carry the names of the ones it replaces. Returns None
    when the blueprint has no such row.
    """
    by_path = {m["montages"]["Montage"].lower(): m for m in moves}
    sheet = Sheet(target.game, data)
    hit = False
    for kind, items in _all_rows(sheet):
        move = by_path.get(sheet.path(crossanim.prop(items, "Montage").value).lower())
        if move is not None and move["kind"] == kind:
            _lay(items, move["row"], target.words, _TIMING)
            hit = True
    return sheet.save() if hit else None


# --------------------------------------------------------------------------
# what a mod manager keeps
# --------------------------------------------------------------------------

class MoveSet:
    """The imported moves of one game, as plain rows a manager can store.

    A row: "id", "kind", "label", "row", "montages", "files" (content paths of its
    packages), "source" (the montage it came from), then either "players" and
    "share", or "replaces" (a montage) and "in" (the blueprints naming that).
    """

    def __init__(self, rows=()):
        self.rows: list[dict] = [dict(r) for r in rows]

    def __bool__(self) -> bool:
        return bool(self.rows)

    def files(self) -> set[str]:
        return {f for r in self.rows for f in r["files"]}

    def blueprints(self) -> set[str]:
        return {p for r in self.rows for p in (*r.get("players", ()), *r.get("in", ()))}

    def add(self, target: Game, source: Game, move: Move, players=(), share: float = 0.5,
            instead_of: Move | None = None) -> tuple[dict[str, object], list[str]]:
        """Import a move. Returns its packages and what could not be carried."""
        if bool(players) == (instead_of is not None):
            raise CrossError("choose players, or a move to replace")
        if instead_of is not None and instead_of.kind != move.kind:
            raise CrossError(f"{KINDS[move.kind]} can only replace {KINDS[move.kind].lower()}")
        made, montages, notes = convert(source, target, move, instead_of)
        row = {"kind": move.kind, "label": move.name, "row": move.row, "montages": montages,
               "files": sorted(made), "source": move.key}
        if instead_of is not None:
            row.update(id=f"all:{instead_of.key}", replaces=instead_of.key,
                       **{"in": target.naming(instead_of.key)})
        else:
            _new_row(target, row)                       # refuse before anything is kept
            row.update(id=f"players:{move.kind}:{move.key}", players=sorted(players),
                       share=share)
        self.rows = [r for r in self.rows if r["id"] != row["id"]] + [row]
        return made, notes

    def remove(self, row_id: str) -> bool:
        kept = [r for r in self.rows if r["id"] != row_id]
        gone, self.rows = len(kept) != len(self.rows), kept
        return gone

    def forget_player(self, player: str) -> bool:
        """Take a player out of every row, as when they leave the roster."""
        if not any(player in r.get("players", ()) for r in self.rows):
            return False
        for r in self.rows:
            if "players" in r:
                r["players"] = [p for p in r["players"] if p != player]
        self.rows = [r for r in self.rows if r.get("players") != []]
        return True

    def build(self, target: Game, read: Callable, also=()) -> dict[str, object]:
        """The blueprints the moves change. `read` gives each as it is so far;
        `also` are ones that may name a replaced montage without being shipped so."""
        out: dict[str, object] = {}
        by_player: dict[str, list[dict]] = {}
        for r in self.rows:
            for p in r.get("players", ()):
                by_player.setdefault(p, []).append(r)
        for path, moves in by_player.items():
            out[path] = give(target, read(path), moves)
        everyone = [r for r in self.rows if "replaces" in r]
        if everyone:
            named = {p for r in everyone for p in r["in"]}
            for path in sorted(named | set(by_player) | set(also)):
                data = retime(target, out.get(path) or read(path), everyone)
                if data is not None:
                    out[path] = data
        return out
