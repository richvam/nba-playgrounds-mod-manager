"""The Campaign tab, driven the way a user drives it.

Builds the real tab against the real install with a stand-in host app, then
selects, edits, applies and restores through the widgets themselves. It catches
what `test_campaign` cannot: a screen that reads the model wrongly, a dropdown
offering a value the writer would refuse, or an edit that never reaches the
manager.

Needs a desktop session (it creates a hidden Tk window). Creates and then
removes only the manager's own override pak. Run:
    python tests/test_ui_campaign.py
"""

from __future__ import annotations

import os
import sys
import tkinter as tk

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from nbapg import campaign, gamepath, modmanager

FAILURES: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' - ' + detail) if detail else ''}")
    if not ok:
        FAILURES.append(name)


class FakeWorker:
    """Runs jobs inline, so the test never has to pump a message loop."""

    def __init__(self):
        self.errors: list[str] = []

    def submit(self, fn, on_done=None, on_error=None):
        try:
            result = fn()
        except Exception as exc:                    # noqa: BLE001 - reported below
            self.errors.append(str(exc))
            if on_error:
                on_error(exc, "")
        else:
            if on_done:
                on_done(result)


class FakeApp:
    """The three things a tab uses from the host, plus a note of what it said."""

    def __init__(self, manager):
        self.manager = manager
        self.worker = FakeWorker()
        self.status = ""
        self.errors: list[Exception] = []

    def set_status(self, text: str) -> None:
        self.status = text

    def report_error(self, exc, detail: str = "") -> None:
        self.errors.append(exc)

    def refresh_mod_state(self) -> None:
        pass


def main() -> int:
    root_path = gamepath.resolve_game_root()
    if root_path is None:
        print("NBA Playgrounds not found; cannot run verification.")
        return 2

    mm = modmanager.ModManager(root_path)
    print(f"game root: {mm.game_root}")
    print(f"mod pak:   {mm.mod_pak_path}")
    if mm.mod_count or mm.mod_pak_path.exists():
        print(f"\nrefusing to run: {mm.mod_count} mod(s) already active.")
        print("Restore all mods first so the test starts from a clean state.")
        return 2

    try:
        window = tk.Tk()
    except tk.TclError as exc:
        print(f"no desktop session available: {exc}")
        return 2
    window.withdraw()

    from ui.campaign import CampaignTab

    app = FakeApp(mm)
    tab = CampaignTab(window, app)

    try:
        # ------------------------------------------------------------ load
        print("\nloading")
        tab.load()
        check("no errors while loading", not app.errors and not app.worker.errors,
              "; ".join(app.worker.errors))
        check("the tab loaded", tab.loaded)
        check("13 tournaments are listed", tab.tournament_list.size() == 13,
              str(tab.tournament_list.size()))
        check("the first is selected and shows four rounds",
              tab.round_list.size() == 4)
        check("the opponent pickers list the roster",
              len(tab.player_labels) > 300, f"{len(tab.player_labels)} players")
        check("the title names the tournament and round",
              "T001" in tab.round_title_var.get()
              and "Round of 16" in tab.round_title_var.get(),
              tab.round_title_var.get())
        check("it opens on the stock bracket",
              tab.state_var.get() == "Stock bracket", tab.state_var.get())

        # Every dropdown must offer only what the writer would accept.
        print("\ndropdowns")
        from ui import campaign as ui_campaign
        for name, enum, title in ui_campaign.ROUND_FIELDS + ui_campaign.TOURNAMENT_FIELDS:
            offered = list(getattr(tab, f"box_{name}").cget("values"))
            literals = [campaign.short(v) for v in tab.enums[enum]]
            check(f"{title} offers exactly the game's {enum} values",
                  offered == literals, f"{len(offered)}")
        check("AI levels are in bracket order, not alphabetical",
              [campaign.short(v) for v in tab.enums["EAILevel"]][:4]
              == ["T1", "T1_Semi", "T1_Final", "T2"])

        # --------------------------------------------------------- editing
        print("\nediting")
        shipped = mm.shipped_campaign().by_uid("T001").rounds[0]
        check("the round shows the shipped opponents",
              tab.opponent_vars[0].get().startswith("Chauncey Billups"),
              tab.opponent_vars[0].get())

        bird = next(l for l in tab.player_labels if "037_Larry_Bird" in l)
        tab.opponent_vars[0].set(bird)
        tab._on_opponent(0)
        check("an opponent change reaches the model",
              tab.edits["T001"]["rounds"][0]["Opponents"][0] == "037_Larry_Bird_C")
        check("the untouched opponent keeps the shipped player",
              tab.edits["T001"]["rounds"][0]["Opponents"][1] == shipped.opponents[1])
        check("the tournament is marked in the list",
              tab.tournament_list.get(0).startswith("*"), tab.tournament_list.get(0))
        check("the round is marked in the list",
              tab.round_list.get(0).startswith("*"), tab.round_list.get(0))
        check("the state line says it is unapplied",
              "not applied yet" in tab.state_var.get(), tab.state_var.get())

        tab.choice_vars["RoundAILevel"].set("T13_Final")
        tab._on_choice("RoundAILevel", "EAILevel", False)
        tab.choice_vars["MatchDuration"].set("5Mins")
        tab._on_choice("MatchDuration", "EMatchTimeConfigs", False)
        tab.challenge_var.set("7")
        tab.description_var.set("Perform 7 BLOCKS in one game.")
        check("the round rules reach the model",
              tab.edits["T001"]["rounds"][0]["RoundAILevel"] == "EAILevel::AIL_T13_Final"
              and tab.edits["T001"]["rounds"][0]["MatchDuration"]
              == "EMatchTimeConfigs::MTC_5Mins"
              and tab.edits["T001"]["rounds"][0][campaign.CHALLENGE_VALUE] == 7
              and tab.edits["T001"]["rounds"][0][campaign.CHALLENGE_DESCRIPTION]
              == "Perform 7 BLOCKS in one game.")

        tab.choice_vars["CrazyEventToUnlock"].set("Fire")
        tab._on_choice("CrazyEventToUnlock", "ECrazyEvents", True)
        check("a tournament field reaches the model",
              tab.edits["T001"]["CrazyEventToUnlock"] == "ECrazyEvents::CE_Fire")

        # Setting a field back to what ships must remove it, not store it.
        tab.challenge_var.set(str(shipped.challenge_value))
        check("setting a field back to stock forgets it",
              campaign.CHALLENGE_VALUE not in tab.edits["T001"]["rounds"][0])

        # Switching away and back must show the edit, not the shipped value.
        tab.tournament_list.selection_clear(0, "end")
        tab.tournament_list.selection_set(1)
        tab._on_tournament()
        check("another tournament shows its own opponents",
              not tab.opponent_vars[0].get().startswith("Larry Bird"),
              tab.opponent_vars[0].get())
        tab.tournament_list.selection_clear(0, "end")
        tab.tournament_list.selection_set(0)
        tab._on_tournament()
        check("coming back shows the edit",
              tab.opponent_vars[0].get().startswith("Larry Bird"),
              tab.opponent_vars[0].get())
        check("and the edited field is highlighted",
              str(tab.field_labels["RoundAILevel"].cget("foreground"))
              == ui_campaign.CHANGED_COLOUR,
              str(tab.field_labels["RoundAILevel"].cget("foreground")))

        # ----------------------------------------------------------- apply
        print("\napply and restore")
        tab._apply()
        check("apply reported no error", not app.errors and not app.worker.errors,
              "; ".join(app.worker.errors))
        check("one asset is modded", mm.mod_count == 1)
        check("the game would see the swap",
              mm.campaign().by_uid("T001").rounds[0].opponents[0] == "037_Larry_Bird_C")
        check("the game would see the round rule",
              mm.campaign().by_uid("T001").rounds[0].minutes == 5)
        check("the state line says applied",
              "applied" in tab.state_var.get()
              and "not applied" not in tab.state_var.get(), tab.state_var.get())

        # A second tab, built fresh, must show what is installed.
        second = CampaignTab(window, FakeApp(mm))
        second.load()
        check("a fresh tab picks the edits back up",
              second.edits.get("T001", {}).get("rounds", {}).get(0, {}).get("Opponents")
              == ["037_Larry_Bird_C", shipped.opponents[1]])
        check("and marks the tournament",
              second.tournament_list.get(0).startswith("*"))

        # --------------------------------------------------------- restore
        tab._restore("T001")
        check("restore drops the edit", not tab.edits)
        check("and the mod", mm.mod_count == 0)
        check("the bracket is the shipped one again",
              mm.campaign().by_uid("T001").rounds[0].opponents == shipped.opponents)
        check("the list marks are cleared",
              not tab.tournament_list.get(0).startswith("*"))
        check("the form shows the shipped player again",
              tab.opponent_vars[0].get().startswith("Chauncey Billups"),
              tab.opponent_vars[0].get())

        # ---------------------------------------------------- bracket files
        print("\nbracket files")
        blob = {"format": "nbapg-campaign", "version": 1,
                "edits": {"T001": {"rounds": {"0": {"ChallengeValue": 9}}}}}
        import json
        import tempfile
        from pathlib import Path
        path = Path(tempfile.mkdtemp(prefix="nbapg-bracket-")) / "bracket.json"
        path.write_text(json.dumps(blob), encoding="utf-8")

        original_ask = ui_campaign.filedialog.askopenfilename
        ui_campaign.filedialog.askopenfilename = lambda **kw: str(path)
        try:
            tab._import_bracket()
        finally:
            ui_campaign.filedialog.askopenfilename = original_ask
        check("a loaded bracket replaces the working set",
              tab.edits == {"T001": {"rounds": {0: {"ChallengeValue": 9}}}},
              str(tab.edits))
        check("its round numbers survive JSON as numbers",
              0 in tab.edits["T001"]["rounds"])
        check("the screen shows the loaded value",
              tab.challenge_var.get() == "9", tab.challenge_var.get())
    finally:
        mm.restore_all()
        window.destroy()

    check("install left clean", mm.mod_count == 0 and not mm.mod_pak_path.exists())

    print(f"\n{'FAILED: ' + ', '.join(FAILURES) if FAILURES else 'All checks passed.'}")
    return 1 if FAILURES else 0


if __name__ == "__main__":
    raise SystemExit(main())
