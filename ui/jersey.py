"""Jersey creator of NBA Playgrounds: any name and number on a team's uniform."""

from __future__ import annotations

from tkinter import messagebox

from nbapg import pg1_numbers
from ui.pg2jersey import TITLE, VIEW, PG2Jersey


class _View:
    """What the page asks of its game's window, on PG1's main one."""

    def __init__(self, app):
        self.app, self.worker = app, app.worker
        self.set_status, self.report_error = app.set_status, app.report_error

    @property
    def manager(self):
        return self.app.manager

    def run(self, work, status: str) -> None:
        def done(result):
            text = status.format(result)
            for tab in (self.app.roster_tab, self.app.teams_tab, self.app.models_tab):
                tab.invalidate()
            self.app.refresh_mod_state()    # also reads this page again
            self.app.jersey_tab.load()
            self.worker.submit(lambda: text, self.set_status)   # after the pages' own
        self.worker.submit(work, done, self.report_error)


class JerseyTab(PG2Jersey):
    HELP = ("Pick a team's uniform and a player, and check the name and number. The player gets "
            "it as his uniform, home and away, with the team's shorts. Nobody else changes. "
            "NBA Playgrounds has no closet, so a jersey always belongs to a player.")
    NUMBERS, KITS_WIDE = pg1_numbers.PRINTED, 52
    REMOVE = "Remove {}? The player gets his own uniform back."

    def __init__(self, parent, app):
        super().__init__(parent, _View(app))

    def read(self, m, progress):
        return m.uniforms(progress), m.players(), set()

    def kit_label(self, kit) -> str:
        return f"{kit.label}: {kit.who}  ({kit.colours})"

    def nobody(self) -> list[tuple[str, str]]:
        return []

    def jerseys(self, m) -> list[dict]:
        return [{**row, "player": asset} for asset, row in m.jerseys().items()]

    def _imported(self, player: str) -> str:
        """The label of the look from PG2 a player has on, if any."""
        look = self.view.manager.imported_looks().get(player, {})
        return "" if look.get("recipe", {}).get("jersey") else look.get("label", "")

    def warning(self, player) -> str:
        worn = self._imported(player.asset)
        return (f"{player.name} wears {worn} from the Import tab. A jersey takes the place of "
                "all of it." if worn else "")

    def show(self, m, kit, side, name, number, player, progress):
        return m.show_jersey(kit, side, name, number, *VIEW, progress, player)

    def allowed(self, player: str, who: str) -> bool:
        if not player:
            messagebox.showinfo(TITLE, "Pick a player first.")
            return False
        worn = self._imported(player)
        return not worn or messagebox.askyesno(
            TITLE, f"{who} wears {worn} from the Import tab. Take all of it off and give him "
                   "this jersey?")

    def make(self, m, kit, name, number, player, who, progress) -> None:
        self.view.run(lambda: m.wear_jersey(player, kit, name, number, progress=progress),
                      f"{who} wears {name} #{number}, {kit.label}. Save to have it in the game.")

    def drop(self, m, row: dict) -> None:
        m.take_off_look(row["player"])
