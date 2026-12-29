# NBA Playgrounds Mod Manager

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
![Platform: Windows](https://img.shields.io/badge/platform-Windows-lightgrey.svg)

Mod **NBA Playgrounds** and **NBA 2K Playgrounds 2** from one Windows app: players,
teams, clothes, textures, sounds, models and gameplay. The games' own files are never
changed, so everything can be undone.

![Home tab](docs/images/home.png)

## Download

Get the [latest release](https://github.com/richvam/nba-playgrounds-mod-manager/releases/latest).
No Python needed.

| File | For |
|---|---|
| `...-setup.exe` | Installs the app, with a Start menu entry and an uninstaller |
| `...-portable.zip` | Unzip anywhere and run `NBA Playgrounds Mod Manager.exe` |

The app is not code-signed, so Windows may warn the first time: **More info > Run
anyway**. You need your own copy of either game.

## Quick start

1. Open the app. It finds your games by itself; if not, press **Choose folder...**
2. Pick the game at the top, then edit anything on any tab.
3. Close the game and press **Save**. Nothing reaches the game before that.
4. Press **Play** on the Home tab.

**Undo** steps back, and every Save makes a restore point you can return to.
**Restore everything** on the Home tab takes your mods out. Play offline while mods
are installed.

## What it does

### Players and teams

Edit names, ratings, size, team and XP. Add new players, unlock the ones card packs
give, reorder a team or repaint its logos.

![Roster tab](docs/images/roster.png)

![Teams tab](docs/images/teams.png)

### Bring players across games

With both games installed, copy players and signature moves either way, and PG2's
clothes to PG1.

![Import from PG2 tab](docs/images/import.png)

### Gameplay and campaign

Difficulty presets and 259 sliders, cameras, match rules, ball physics and loading
tips. **Real Player %** drops the shot meter and lets ratings decide. In PG1, rewrite
the tournaments: opponents, rules, arenas and rewards.

![Gameplay tab](docs/images/gameplay.png)

![Campaign tab](docs/images/campaign.png)

### Courts

Add courts to either game. Bring over the ones it lacks, or start from any court and
make it yours. The floor, lines, logo and LED walls take colours, your own pictures or
the pieces of PG2's own court editor.

![Courts tab](docs/images/courts.png)

### Textures, models and sounds

Preview, export and replace them. Player heads and bodies can be exported, but not
replaced from a file.

![Textures tab](docs/images/textures.png)

![Models tab](docs/images/models.png)

![Audio tab](docs/images/audio.png)

### NBA 2K Playgrounds 2

Most of the above, plus season settings, the full closet, clothes you design
yourself, and a way to skip the five-minute "Please wait".

![PG2 Roster tab](docs/images/pg2-roster.png)

![PG2 Dress players tab](docs/images/pg2-dress.png)

![PG2 Clothes tab](docs/images/pg2-clothes.png)

## Keep your progress safe

NBA 2K Playgrounds 2 has no Steam Cloud saves, so a new PC starts you over. On the
Home tab:

- **Export progress...** puts your save and mods in one file. **Import progress...**
  brings them back.
- **Copy automatically...** does it for you, for both games, into a folder you pick.
  Use another drive or a cloud folder.

To share mods with someone else, use **Export mod pack...** instead.

## If something goes wrong

- **Mods do not show up:** close the game fully, press Save, then start it again.
- **No permission to write:** close the game. If it is under `C:\Program Files`, run
  the app as administrator.
- **Game folder not found:** choose the folder that holds the game's `.exe`.

## More

- [Guide](docs/GUIDE.md): every feature in detail, file locations, and
  [known limits](docs/GUIDE.md#notes-and-limits)
- [Players only one of the games has](docs/exclusive-players.md)
- [Contributing](CONTRIBUTING.md) and [writing a game plugin](plugins/README.md)

To run from source, install Python 3.10 or newer and double-click
`Run Mod Manager.bat`.

## License

[MIT](LICENSE). An unofficial fan project, not affiliated with Saber Interactive, 2K,
the NBA or the NBPA. The app includes no game files, and game images shown
here belong to their owners. Do not share files extracted from the games. Mod at your
own risk.
