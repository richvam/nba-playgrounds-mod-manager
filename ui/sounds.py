"""Menu sounds: the game's own clicks when moving around the app.

Off by default and switched on from the Home tab. The clips are the game's
interface sounds, decoded once from the user's own paks (a replaced sound plays
replaced) and kept as temporary WAV files; `winsound` plays them without
blocking. Nothing is bundled, and if a clip cannot be read the app just stays
quiet.
"""

from __future__ import annotations

import os
import tempfile

from nbapg import gamepath

CONFIG_KEY = "menu_sounds"
CLIPS = {
    "move": "NBAPlaygrounds/Content/Sounds/Interface/Pass_01.uasset",
    "choose": "NBAPlaygrounds/Content/Sounds/Interface/Accept_01.uasset",
}


def enabled() -> bool:
    return bool(gamepath.load_config().get(CONFIG_KEY, False))


def set_enabled(on: bool) -> None:
    cfg = gamepath.load_config()
    cfg[CONFIG_KEY] = bool(on)
    gamepath.save_config(cfg)


class MenuSounds:
    def __init__(self, app):
        self.app = app
        self.on = enabled()
        self._files: dict[str, str] = {}
        self._failed = False

    def set(self, on: bool) -> None:
        self.on = on
        set_enabled(on)

    def _file(self, kind: str) -> str:
        if kind in self._files or self._failed:
            return self._files.get(kind, "")
        manager = self.app.manager
        if manager is None:
            return ""
        try:
            wav = manager.sound_wav(manager.resolve_asset(CLIPS[kind]))
            path = os.path.join(tempfile.gettempdir(), f"nbapg_menu_{kind}.wav")
            with open(path, "wb") as fh:
                fh.write(wav)
            self._files[kind] = path
        except Exception:
            self._failed = True                 # stay quiet rather than complain
            return ""
        return path

    def play(self, kind: str) -> None:
        if not self.on:
            return
        path = self._file(kind)
        if not path:
            return
        try:
            import winsound
            winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC
                               | winsound.SND_NODEFAULT)
        except Exception:
            pass
