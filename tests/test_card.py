"""The player card: drawn like the game's select screen, from the game's own art.

    python tests/test_card.py

Runs against a real install in a sandbox; the game folder is never written.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

_STORE = tempfile.mkdtemp(prefix="nbapg_card_store_")
os.environ["LOCALAPPDATA"] = _STORE          # must happen before nbapg is imported

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nbapg import card, gamepath, modmanager  # noqa: E402

TEST_PAK = "NBAPlaygrounds-WindowsNoEditor_ZZZCardTest_P.pak"
PARAMS = "NBAPlaygrounds/Content/Characters/Blueprints/Parameters/"
FONT = Path(__file__).resolve().parents[1] / "assets" / "fonts" / "ChakraPetch-BoldItalic.ttf"
FAILURES: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' - ' + detail) if detail else ''}")
    if not ok:
        FAILURES.append(name)


def main() -> int:
    print("\nthe game's colours and layout")
    check("values are red 1-3, orange 4-6, green 7-10",
          [card.value_colour(v) for v in (1, 3, 4, 6, 7, 10)]
          == [card.RED, card.RED, card.ORANGE, card.ORANGE, card.GREEN, card.GREEN])
    check("the stats run in the game's two columns",
          card.STAT_KEYS == ("DNK", "PT3", "PT2", "STL", "BLK", "SPD", "STM", "RBD"))
    check("the bio line reads like the game's",
          card.bio_text(card.CardData(weight=245, height_ft=6, height_in=10))
          == "Weight: 245 lbs / Height: 6 ft 10 in")

    root = gamepath.resolve_game_root()
    if root is None:
        print("game not found; the rest is skipped.")
        return 1 if FAILURES else 0
    mm = modmanager.ModManager(root, pak_name=TEST_PAK, staging=True)
    try:
        print("\nthe game's own pieces")
        reed = next(e for e in mm.players() if e.name == "Willis Reed")
        parts = mm.card_parts(reed.asset)
        silhouette = mm.load_image(mm.CARD_SILHOUETTE)
        check("a shipped player gets his own card art",
              parts.art.size == card.ART_SIZE and parts.art.tobytes() != silhouette.tobytes())
        check("all three rank balls load", all(b is not None for b in parts.balls))
        check("the Epic and Legend badges load as one frame of the select screen's sheet",
              set(parts.badges) == {"Epic", "Legendary"}
              and all(b.size == (196, 78) for b in parts.badges.values()))
        check("Willis Reed is Epic", mm.player_rarity(reed.asset) == "Epic")

        print("\ndrawing")
        fields = mm.player_fields(reed.asset)
        data = card.CardData(name="Willis Reed", weight=fields["Weight"].value,
                             height_ft=fields["HeightFeet"].value,
                             height_in=fields["HeightInches"].value,
                             stats={k: fields[k].value for k in card.STAT_KEYS},
                             rarity="Epic", rank=2)
        image, boxes = card.render(parts, data, 300, FONT)
        check("the card keeps the art's proportions", image.size == (300, 584), str(image.size))
        check("every editable value has a box on the card",
              set(boxes) == {"name", "weight", "height", *card.STAT_KEYS})
        check("every box lies on the card",
              all(0 <= x0 < x1 <= 300 and 0 <= y0 < y1 <= 584 for x0, y0, x1, y1 in boxes.values()))
        check("the stats sit on the panel, in the lower third",
              all(boxes[k][1] > 584 * 0.7 for k in card.STAT_KEYS))
        check("the left column is left of the right one",
              boxes["DNK"][2] < boxes["BLK"][0] and boxes["STL"][2] < boxes["RBD"][0])
        plain, _ = card.render(parts, card.CardData(name="Willis Reed", rarity="", rank=None),
                               300, FONT)
        check("the badge and the ball change the picture",
              plain.crop((0, 0, 150, 60)).tobytes() != image.crop((0, 0, 150, 60)).tobytes())

        print("\na custom player without card art of his own")
        record = mm.add_player(PARAMS + "003_Anfernee_Hardaway.uasset", "Card", "Test",
                               team="ChicagoBulls", index=388, apply=False)
        custom = mm.card_parts(record.asset)
        check("gets the game's blank silhouette card",
              custom.art.tobytes() == silhouette.tobytes())
        check("and is drawn like any other", card.render(custom, card.CardData(name="Card Test"),
                                                         260, FONT)[0].size == (260, 506))
    finally:
        try:
            mm.staging = False
            mm.restore_all()
            mm.close()
        except Exception as exc:
            print("cleanup:", exc)
        test_pak = gamepath.mod_pak_path(root).with_name(TEST_PAK)
        if test_pak.exists():
            test_pak.unlink()
        shutil.rmtree(_STORE, ignore_errors=True)

    print(f"\n{'FAILED: ' + ', '.join(FAILURES) if FAILURES else 'All checks passed.'}")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    raise SystemExit(main())
