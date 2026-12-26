# Contributing

Thanks for taking an interest. This is a small, focused tool — issues and pull
requests are welcome.

## Before you start

You need a real NBA Playgrounds install (Steam app `545270`). Most of the test
suite reads the shipped paks directly, so there is no way to run it without the
game.

```bash
python -m pip install -r requirements.txt
python app.py
```

## Layout

| Path | What lives there |
| --- | --- |
| `app.py` | Entry point and the Textures tab |
| `ui/audio.py`, `ui/models.py`, `ui/roster.py` | The other three tabs |
| `ui/` | The rest of the window: one module per tab, and what they share |
| `ui/pg2game.py`, `ui/values.py` | The NBA 2K Playgrounds 2 tabs, and the settings list they share |
| `nbapg/` | Everything that is not UI — pak, asset, texture, audio, mesh and roster code |
| `tests/` | One suite per area, run directly with `python` |
| `packaging/`, `tools/` | The installer, and the scripts that build a release and the plugins |
| `plugins/` | Programs that run inside the game, in C |
| `docs/` | The full guide, screenshots, the roadmap and the list of players only one game has |

The `nbapg` package has no dependency on the UI. Keep it that way: format and
container knowledge goes in `nbapg`, and the tab modules stay thin.

Rough map of `nbapg/`:

- `upak.py`, `upackage.py`, `uasset.py` — pak archives, package files, exports
- `gamepath.py` — locating the install
- `catalog.py`, `meshindex.py` — asset indexes
- `bcenc.py`, `material.py` — block-compression codecs and material lookup
- `audio.py`, `playback.py` — sound assets and preview playback
- `mesh.py`, `meshbuild.py`, `meshimport.py`, `meshexport.py`, `render3d.py` — geometry
- `roster.py` — player data
- `modmanager.py` — the mod store and override-pak lifecycle
- `pg2.py`, `pg2port.py` — reading NBA Playgrounds 2 (UE 4.20) paks, packages,
  textures and head meshes, and re-projecting a PG2 face onto a PG1 head
- `pg2manager.py` — the PG2 store, staging, Save, undo, restore points, profiles, packs
- `pg2pkg.py` — rebuilding PG2 packages and writing the PG2 mod pak
- `pg2tex.py`, `pg2audio.py`, `pg2mesh.py`, `pg2media.py` — PG2 textures, sounds, models
- `pg2roster.py`, `pg2save.py` — PG2 players, teams and the save file
- `pg2gameplay.py`, `pg2config.py`, `pg2campaign.py`, `pg2tips.py` — PG2 sliders;
  rules, cameras, physics and `Game.ini`; Season; loading tips

## Running the tests

Each suite runs on its own:

```bash
python tests/test_core.py
python tests/test_modmanager.py
python tests/test_roster.py
python tests/test_roster_tools.py
python tests/test_audio.py
python tests/test_models.py
python tests/test_meshmods.py
python tests/test_recovery.py
python tests/test_pg2.py        # also needs NBA Playgrounds 2; writes only to a temp pak
python tests/test_pg2manager.py # PG2: store, Save, undo, packs, on throwaway files
python tests/test_ui_pg2.py     # PG2: every tab, through its own buttons
```

`test_pg2pkg`, `test_pg2roster`, `test_pg2tex`, `test_pg2audio`, `test_pg2mesh`
and `test_pg2gameplay` cover the PG2 file formats. Run `test_jersey.py` on its
own: it checks that nothing was added to the game's Paks folder, and other
suites put a test pak there for a moment.

They refuse to run against an install that already has mods applied — restore
first rather than letting a suite clear your work. Set `NBAPG_MOD_PAK_NAME` to
run against a test-only pak name.

Run at least `test_core.py` plus the suite covering the area you touched before
opening a PR, and say in the PR which ones you ran.

## The compiled part

Game plugins (`plugins/`) are C, built with a self-contained compiler from pip:

```bash
python -m pip install ziglang
python tools/build_plugins.py
python tests/test_plugins.py
```

The rest of the app does not need it; the Home tab says so when the loader is
not built. Release builds compile the plugins and ship them with the app.

## Ground rules

- **Never modify the shipped paks.** Everything ships as an override pak. This
  is the single most important invariant in the project — a bug here costs
  someone an 11 GB redownload.
- **Game plugins run in the game, so they stay opt-in.** Nothing enables a
  plugin without the user ticking it, packs only name plugins the app ships,
  and the manager only ever removes an `XAPOFX1_5.dll` that carries its own
  marker.
- Match the surrounding style: standard library first, no new dependencies
  without a good reason, and no formatter run across untouched files.
- New format-parsing code should come with a round-trip test — parse, rebuild,
  assert byte equality.
- Do not commit game assets, extracted textures, paks, or personal mod folders.

## Reporting a bug

Include your Windows version, Python version, what you clicked, the full text
of any error, and whether the game folder was detected automatically or picked
by hand.

Please do not open issues asking for help pirating the game or for copyrighted
assets — those get closed.
