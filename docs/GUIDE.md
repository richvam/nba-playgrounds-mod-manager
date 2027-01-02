# Guide

Every feature in detail, how the files work, and what was checked in game. For a
quick look and the downloads, see the [README](../README.md).

## Features

### Textures

- **Browse** all 8,500+ textures in the game, with an image preview in the app.
- **Sort** by name, category, format, dimensions or asset size — click any column header.
- **Search and filter** by name, category, pixel format, or "modded only".
- **Mod column** shows a `✓` next to every texture with an active mod.
- **Export** one texture or a whole selection to PNG.
- **Import** a PNG (or TGA/BMP/JPG/DDS) into any texture, individually or a folder at a time.
- **Restore** a single original texture, or all of them at once.

### Audio

- **Browse all 2,137 sound clips** — commentary, crowd, music and effects — with
  live search, a language filter, a category filter and sortable columns.
- **Play any clip** in the app: `Play` uses your queued replacement if there is
  one, `Original` always plays the shipped clip so you can A/B them. Pause,
  resume and stop are all supported, and double-clicking a row plays it.
- **Tag the language** of a clip from a dropdown. Your tag is remembered; until
  you set one, the app guesses from the clip's name and folder.
- **Export WAV** saves the original clip; **Export listed** saves everything
  currently filtered.
- **Queue Replacement** stages a WAV against a clip, **Remove** clears it.
  Nothing touches the game until you apply.
- **Apply Audio Mods** writes every queued replacement into the game, saving
  each affected original to the backups folder first.
- **Restore Audio** puts the originals back and *keeps your queue*, so a set of
  replacements can be toggled on and off without rebuilding it.

### Models

- **Browse all 1,217 meshes** in the game - player heads and bodies, the crowd,
  every playground, the ball, the baskets - with search, a category filter and
  sortable columns.
- **Look at any of them** in an orbit viewport: drag to turn, wheel to zoom,
  right-drag to pan, double-click to reframe. Textured, shaded, flat or
  normals, with an optional wireframe.
- **See the rig.** Skeletal meshes draw their reference skeleton over the model.
- **Export** to `GLB`, `OBJ`, `PLY` or `STL` - one model or every one currently
  listed. GLB carries the base colour texture and the skeleton with it, so a
  player drops into Blender rigged and textured.
- **Import a replacement** for any static mesh from the same four formats, and
  **Restore** the shipped one whenever you like.

### Roster editor

- **Edit all 351 players**: card stats, gameplay ratings, movement speeds,
  height, weight and real-life season stats.
- **Change identity**: first and last name, short name, team, and the *Facts*
  and *Did you know* trivia shown on the card.
- **Copy attributes** from one player onto another, by group, optionally
  including their name, team and trivia.
- **Apply a value to every player** at once, across the whole roster or just
  the players currently filtered.
- **Edit XP and levels**: set any player's XP, take one player to gold, or
  **max out every player's XP** with one button. Bronze, silver and gold are
  shown in the list and update as you type.
- **Choose which save file to edit** — the game's own, or any other `.sav` on
  disk, remembered between runs.
- **Export and import the roster** as JSON or CSV — edit in a spreadsheet, share
  a roster with someone else, or keep a backup.
- **Sort and filter** by player, team, archetype or squad number.
- **Add players to the roster** — not replace one, add a 352nd. Clone any
  player into a free slot, or bring back one of the four the game shipped art
  for but never listed. Added players appear with a `+` and are edited like any
  other.
- **Build the player you want**: pick their head from all 297 in the game,
  their build from the six body types, and their outfit from the ones cut for
  that build — all independent of the donor, with a **live 3D preview** of the
  three assembled before anything is written.
- **Give them their own textures**: an added player can take a private copy of
  the donor's skin, home and away jerseys, shoes and card art. Those appear in
  the Textures tab under **Added Players**, where repainting them changes only
  that player.
- **Mod column** shows a `✓` next to every edited player.
- **Restore** one player or every edited player, leaving texture mods alone.

### Gameplay sliders

- **259 sliders across 18 categories**, covering every gameplay number the game
  keeps in its data: CPU shot selection and shot success, on-fire behaviour,
  passing and dribbling, blocks and steals, pushes and elbows, rebounding,
  defensive positioning, tempo and strategy, plus the global movement, block and
  rebound reach, ball physics, shot-meter and Crazy Event tuning.
- **Difficulty presets with 2K naming** — Rookie, Pro, All-Star, Superstar and
  Hall of Fame. Pick one as a starting point, then adjust individual sliders
  from there. Nothing is invented: the middle three *are* the game's shipped
  Easy, Normal and Hard CPU configs, and the outer two continue the same line.
- **Apply to Game / Restore Stock** — one button writes the set into the game,
  the other drops it and puts the shipped tuning back.
- **Save Set / Load Set** — keep your own slider combinations, reload them
  later, or send the file to a friend running the mod manager.
- **Search across every category**, reset a single slider or a whole category,
  and see at a glance which sliders you have moved off the preset and how many
  changes are still unapplied.
- Optionally **apply to the tournament AI** as well, not just the three
  difficulty settings.

### Real Player % (both games)

One box on the Sliders page. The shot meter goes away and it no longer matters
when you let go: whether a jump shot, layup or dunk goes in is decided by the
player's own ratings, distance and defence. Holding the button until the very
end can still miss. Alley-oops keep their timing, and the Three-Point Contest
keeps its meter. Untick it to get the meter back.

### Campaign editor

- **Rewrite the 13-tournament bracket** the single-player campaign plays
  through: every round of every tournament, in play order.
- **Swap either opponent in any round** from the whole roster - players you
  added included, since the reference to them is created along with the swap.
- **Set the round's rules**: AI level (all 39 the game defines), opponent
  rarity, 3 or 5 minutes, which of the 16 challenge types the round asks for,
  the target number, and the description shown on the round card.
- **Choose the Crazy Event a tournament unlocks.**
- **Restore one tournament or the whole bracket**, and **save or load a bracket
  as a file** so a community-night campaign can be shared.
- Only what you changed is stored, so anything you leave alone keeps coming
  from the shipped game - and dropping an edit is what restores it.


#### Arena and pack reward per tournament

The Tournament section of the Campaign tab now sets each tournament's
**Arena** (any of the 13 courts) and its **Pack reward**: how many packs,
gold or silver, the per-card odds of common, epic and legendary, the chance of
at least one of each, and how many new (not yet owned) cards are guaranteed.
Checked in game (2026-11-13): with Miami set to the Tokyo arena, the
tournament map and its preview title read "Tokyo" (the preview picture stayed
Miami's), and the tournament's round was played on the Tokyo court. Checked in
game (2026-12-21): New York's reward set to 5 packs, all legendary, gave 5 gold
packs after the final. Three held only legends; in the first two the game put
the new add-on rookies first.

#### Reorder tournaments

**Swap with...** on the Campaign tab trades the selected tournament's arena
and all four rounds (opponents, CPU level, rarity, match length, challenge)
with another tournament's - in effect, moving it to the other's place in the
campaign. What each position unlocks (its Crazy Event, ball and prize pack)
stays where it is, so the reward curve is unchanged, and so does your
progress in the save. The game's tournament list itself is never reordered:
the map and the save both index it by a fixed C++ enum. Swapping the same two
again puts them back. Checked in game (2026-11-26): with New York and Las
Vegas swapped, the first tournament's marker on the map read "Las Vegas",
opened on Las Vegas's opponents in every round and kept its own 4/4 progress;
its preview picture stayed New York's.

#### Tournament progress in your save

**Progress...** on the Campaign tab lists each tournament's state
from your save - challenges done (the map's "2/4"), finished, rounds played -
and can **Reset** tournaments (playable from the first round again, rewards
winnable again) or **Complete** them (every round won with its challenge).
Changes wait for Save, and the save is backed up first. Checked in game
(2026-11-13): a reset tournament showed 0/4 and a completed one 4/4 on the
map. Completing one whose challenge ball was never awarded makes the game
award it on the spot ("Congrats! You have completed all challenges").

**Fresh start...** resets every tournament and locks all but the first, as on
a new save, while keeping players, cards, XP and coins - the way to play a new
or generated bracket from round one. Checked in game (2026-11-13): only New
York was open (0/4) and the other twelve showed locked.

#### Generate a campaign

**Generate...** on the Campaign tab fills all 13 tournaments with new
opponents. Pick a theme - *Shuffle*, *Legends only*, *One team per
tournament* or *Rising stars* (commons early, Legendaries last) - and a seed;
the same theme and seed always give the same bracket, so a seed can be shared.
**Rising difficulty** spreads the game's 39 CPU levels evenly from the first
round to the last. The result loads into the editor to look over; **Apply to
Game** installs it and replaces your own campaign edits. Your added players
are left out, so removing one later cannot break the campaign. Checked in
game (2026-11-12): a generated Legends bracket showed on the tournament screen.

### Match camera

- **Camera presets** on the Gameplay tab: **Broadcast** (the shipped sideline
  camera), **Arcade (NBA JAM)** — the developers' own alternative, left
  commented out in the game's config — and **Drive**, an experiment that turns
  the camera to look down the floor. Drive is labelled experimental because it
  is: the camera code was written to follow play from the sideline, and whether
  it can usefully face down the court is not something the data answers.
- **Every camera setting is editable**: field of view, the pitch/yaw/roll of
  the camera, distance, heights, offsets, bounds, lag and limits. Each field
  says what the game ships in it, and resets to that on its own.
- Camera settings go into your own `Game.ini`, which the game merges over its
  packaged config — they are **not** in the mod pak, so "Restore All" on the
  other tabs leaves them alone and the Camera page has its own restore. Only
  the settings you actually change are written.

All six share one override pak, and the game folder is **auto-detected** with
manual selection as a fallback.

### Home

The first tab shows what is active in all three places mods live - the mod
pak, your `Game.ini` (rules and camera) and the save - with a health check of
the pak, a warning while the game is running (changes are read at startup),
**Play** (starts the game through Steam) and **Restore everything**. Restore
everything keeps added players and their own art; they are removed one by one
on the Roster tab. The save itself is never touched by it.

### Save, undo and restore points

**Nothing reaches the game until you Save.** Every tab's edits - textures,
audio, models, roster, sliders, rules, camera, campaign, XP and unlocks - are
staged: the mod store changes, but the game's pak, your `Game.ini` and the
save file are only written when you press **Save** in the bar above the tabs
(or Ctrl+S). The bar and a `*` in the title show what is unsaved; closing the
app with unsaved changes asks whether to save them.

- **Undo / Redo** (Ctrl+Z, Ctrl+Y or Ctrl+Shift+Z) step through one history
  shared by every tab; the buttons name the step. Inside a text box Ctrl+Z
  still undoes typing. Undo can step back past a Save; the result is then
  unsaved until you Save again.
- **Discard changes...** goes back to the last Save.
- **Restore points:** every Save first backs up the save file and then keeps
  a dated restore point of the mod store, `Game.ini` and the save, listed on
  the Home tab with what changed. **Go back to this point...** puts mods,
  rules and camera back and rebuilds the pak at once; the save is only put
  back if you tick the box. Going back is itself kept as a point, so it can
  be undone. Files are stored once by content, so a point costs only what
  changed; the newest 40 are kept in
  `%LOCALAPPDATA%\NBAPlaygroundsModManager\restore_points`.

Scripts and the test suites use `ModManager` without staging, so their writes
still go straight to the game.

### Mod packs

**Home > Export mod pack...** writes the mods you choose into one `.pgmod`
file to share; **Install mod pack...** shows what each item will do - new,
replaces one of your mods, or skipped and why - and installs the ones you
tick. An install is staged like any other edit: it is one Undo step, and it
reaches the game when you Save.

Anything the pack changes that your own mods already change is listed
separately, with what differs - each player field, rule or camera value
(yours and the pack's), how many sliders differ, which tournaments both edit,
whether a texture is the same file. Pick **Keep mine**, **Use pack's** or,
for players, rules, camera and campaign, **Merge** (your values stay wherever
the pack does not set one). Items identical to yours default to Keep mine.

A pack never contains the game's own files. Textures, models and sounds
travel as the PNG, model or WAV you imported; everything else travels as a
recipe the other PC rebuilds from its own copy of the game - player edits,
signature animations, added players (donor, name, team, slot and stats),
CPU sliders, campaign edits, rules and camera. An added player is skipped if
his slot is taken on the other PC. Players, clothes and moves from PG2 are
rebuilt from the other PC's own NBA Playgrounds 2 install, and skipped where
there is none. PG2's packs (`.pg2mod`) do carry what was imported from PG1.
Sounds applied before this version did not keep their WAV, so they cannot be
exported; re-import them once to include them.

### Profiles

A profile is a named setup - "Stock", "Community night", "2026 roster" - of
mods, rules and camera, and optionally its own save file. **Profile... > Save
current setup as a profile** stores what the game has now (save your changes
first); the **Profile** dropdown in the bar above the tabs switches. The
profile you leave is updated first, so nothing is lost, and switching writes
the new profile's pak and `Game.ini` at once.

A profile that should have its own progress - for example one with added
players the others lack - should carry its own save. The game crashes at the
title screen when a player in the save is missing, so an added player who is
removed, or dropped by switching or going back to a restore point, leaves a
hidden placeholder in his slot: on no team and in no card pack. Profiles live in
`%LOCALAPPDATA%\NBAPlaygroundsModManager\profiles`, with each file stored once.

### Export and import your progress

NBA 2K Playgrounds 2 keeps its save on your PC only: there is no Steam Cloud for
it, so a new PC or a reinstall starts you over. **Home > Export progress...**
(both games) writes one `.pgsave` file with the save, exactly as the game wrote
it, and your mods with it. Keep it on another drive or in the cloud, and make a
new one now and then: it holds your progress up to the moment you made it.

**Import progress...** shows what the file holds beside what the game has now,
and asks whether to bring the mods back too or only the progress. Install the
game and this app on the new PC first. The save being replaced is kept as a
backup and a restore point. A save with added players or clothes the game does
not have is refused without its mods, because the game can crash on it.

**Copy automatically...** (Home, under the save) does the exporting for you. Pick
one folder, best on another drive or in a cloud folder such as OneDrive, and both
games' progress is copied there whenever the save or the mods change. The app has
to be open for it: it looks when it starts, every minute, after a Save and when
it closes, and waits while a game is running or edits are not saved. What you
play while the app is closed is copied the next time you open it.

The newest 10 copies are kept, plus the last one of each of the newest 14 days
and of every month. Only copies this installation made are ever deleted, so after
a reinstall your old copies stay. If the folder cannot be reached, the Home tab
says so and the app keeps trying.

The file is checked in full before anything is written, so a damaged one changes
nothing. It is a personal backup: it holds built game files, so share a mod pack
instead. Not in it: graphics settings, "Skip the five-minute Please wait", game
plugins, profiles, older restore points, and PG2's small
`NBAPlaygrounds2Config.sav`, which is encrypted and not understood. NBA
Playgrounds does use Steam Cloud; if Steam reports a conflict after an import,
keep the files on this PC.

### Unlocking new players

New players start locked. To unlock them, start the game and press **Q (Check
Add-ons)** on the main menu: the game adds every new player to your save
itself ("Additional content has been refreshed"). Checked in game
(2026-11-13): after that, an added Moses Malone was in the 76ers list, could be
picked, and played an Exhibition match.

### Unlocking everybody else

Both games have a tick box on the Roster tab. They work differently, because the
games do.

- **NBA 2K Playgrounds 2: Unlock every player card packs can give.** Tick it and
  press Save: every locked player is written into your save, exactly as the game
  writes one won in a pack, and is there the next time you play (seen in game
  2026-12-22, 491 players). The old save is kept as a backup. The save must have
  its first players already, so open the first packs of a new game before.
- **NBA Playgrounds: Unlock players.** The game does not read a save that players
  were added to: it opens on the licence screen (tried twice; do not accept that
  screen, it starts a new save). So the tick box changes the card packs instead.
  Every level then gives 20 packs of five players you do not have, and an
  Exhibition match gives at least 1,000 XP, win or lose. A new save went from 30
  to 330 players after one lost match. Packs come up to level 50. Untick it when
  you have everybody.

**PG2 clothes: Unlock all clothing.** A second box on PG2's Roster tab puts all
496 shirts, jackets, trousers, shorts, shoes and outfits in the closet (Cards
Collection > a team > a player > Customize). Untick it and Save, and the ones it
gave are taken out again; clothes you won yourself stay.

Neither touches paid content. In PG1 the eight Rio, Toronto and Miami rookies stay
locked; in PG2, 30 players that packs never hold do.

### Rating tools

**Rating tools...** on the Roster tab opens a sortable table of every player
with his card stats and an overall rating (the card average x10).

The game keeps a player's 0-10 card stats and his gameplay ratings in step by
fixed tables (card DNK 7 means DunkStat and AlleyOopStat 85; SPD sets the four
run speeds; STM sets stamina recovery), but editing a card does not move the
gameplay side. The tables here are read from the shipped roster - 96-100% of
players follow them. **Out of step** counts the ratings that no longer match
the card; **Sync** puts them back. 2PT and the stamina costs follow no rule in
the shipped data and are left alone. Ratings a player inherits from the
default player rather than stores cannot be changed, so they are not counted.

**Randomise selected...** moves each card stat up or down by up to N points
(kept within 1-10) with a seed, so a shuffle can be repeated, and syncs the
gameplay ratings to match. Checked in game (2026-11-12): a randomised card
showed its new numbers in the team picker.

### Roster update sheets

**Import roster...** also takes a hand-written *update sheet*: a CSV that names
players and lists only what changes, so a community can keep one sheet of
trades and rating changes and everyone applies it on top of their own setup.
See `docs/roster-update-sheet-example.csv`:

```
player,current_team,team,DNK,3PT,2PT,STL,BLK,SPD,STM,RBD
Jimmy Butler,,Miami Heat,,,,,,,,
Kevin Durant,,,,9,,,,,,
Shaquille O'Neal,Los Angeles Lakers,,10,,,,,,,
```

- `player` finds the player by name (case, accents and apostrophes ignored).
- `current_team` picks one when several share a name (Shaq has six entries).
- `team` is the new team, by its shown name or its blueprint name.
- Card stats can be headed `DNK`, `3PT`, `2PT`... or `Dunk`, `Speed`...; any
  field from a full export works too. Blank cells change nothing.

A sheet is added on top of each player's existing edits rather than replacing
them, and the import can set gameplay ratings to match the card stats it
changes (see Rating tools). Names it cannot match are listed afterwards.
Checked in game (2026-11-12): a sheet trade moved Jimmy Butler off the Bulls.

### Teams

The **Teams** tab lists every team with its player count. For the selected
team you can:

- **Rename** it - the name the game shows, kept in the team's own blueprint.
  The new name gets its own text key, so the game cannot swap the shipped name
  back in from its translation table. **Shipped name** undoes it.
- **Set the order of its players**, first to last as the game's team picker
  shows them. Drag a player, or use *To top*, *Up*, *Down* and *To bottom* on
  one or several; *A to Z* and *Best first* sort the whole team. **Use this
  order**, then Save. *Game's order* goes back. A player who joins later goes
  last until you move him.
- **Move players onto it** in one step: filter the list, select several and
  move them. Each player keeps his other edits.
- **Boost this team**: set chosen card stats for every player on it. Alternate
  versions of a player that inherit their stats from the main entry are
  boosted through that entry.

Team renames and player orders travel in mod packs.

Checked in game (2026-12-22): with the Bulls reversed, the picker listed Michael
Jordan (an added player) first and Dennis Rodman last. NBA 2K Playgrounds 2 has
no such setting. With its list reversed it still sorted the Bulls by rarity and
then last name, a rule fixed in the game's program.

**Checked in game (2026-11-12): the team name text is not shown anywhere we
looked.** With the Bulls and Celtics renamed, the main menu, Exhibition team
picker, Cards Collection grid, a team's card page, the card's Stats and Bio
pages, the match loading screen, the match HUD and the results screen all
showed the shipped logos and player names only - every team name you see in
the game is painted into a logo image. A rename is still stored (and loads
fine), in case Tournaments, online lobbies or a later feature read it.

**Repaint logos from image...** is how a new team name becomes visible. Pick
one picture (a square PNG with a clear background works best) and it is
fitted onto all six of the team's logo images: the menu tile and its
highlighted version, the big faded background logo, the two team-card badges
and the card Stats page logo. Tiles keep their shipped frame and backing
colour. For teams 1-10 the greyed second-player team grid, which is a single
flat picture, is updated too. **Shipped logos** puts them all back. Checked in
game (2026-11-12): the main menu, both team-picker grids and the background
logo all showed the new art.

### Physics

**Gameplay > Physics** offers 30 ball, rim and player settings from the game's
`DefaultGame.ini` that the Sliders tab does not reach: tip-off height, rim and
net bounce, how soft a shot can be and still drop, hoop and scoring radius,
dunk and alley-oop distances, block reach, goaltending angle, turn speed and
more. Like the match rules they go into your own `Game.ini` (only the ones
that differ from shipped), are read when the game starts, are staged until
Save, and travel in mod packs. Checked in game (2026-11-13): with the tip-off
raised from 350 to 2500 cm, the players waited at center court for a ball
that never came down until the 12-second shot clock ran out - so these keys
do reach the game. Big changes can break play like that; move in small steps.
Each key's interaction with the matching slider (where one exists) has not
been tested one by one.

### Loading tips

**Gameplay > Loading tips** lists the 30 tips the game shows on the match
loading screen. Pick one, rewrite it (up to 300 characters) and **Apply**;
**Shipped tip** and **Restore all shipped tips** undo it. Tips live in
`NBDefaultContent` beside the roster list and campaign edits, so they go into
the mod pak, are staged until Save, and travel in mod packs (a pack can be
merged with your own tips). Checked in game (2026-11-12): the loading screen
showed a rewritten tip.

### Progression

Three groups on **Gameplay > Sliders** tune progression, layered into
`NBDefaultContent` like the Crazy Event sliders:

- **Progression - Your Level**: profile XP for wins, losses, rounds and
  tournaments, offline and online.
- **Progression - Player Cards**: XP each player earns per match, XP from
  duplicate cards, and the XP needed for silver and gold rank. Checked in game
  (2026-11-12): with the thresholds lowered, bronze players showed as gold.
- **Card Packs**: silver and gold pack prices and pack-content counts. The PC
  menus have no coin store, so these are unconfirmed.
- **Card Packs - Level-up Rewards**: the pack your profile gets on each level-up,
  in the game's four tiers (levels 1-10, 11-24, 25-49 and 50): how many packs,
  gold or silver, how many new cards of each rarity are guaranteed, the chance
  of each rarity per card, and the at-least-one-epic/legendary chances and how
  fast they grow. Tournament prize packs are on the Campaign tab.

Choosing a CPU difficulty preset now changes only the CPU sliders; event,
progression and pack values stay as you set them.

### Match rules

**Gameplay > Rules** sets the game length (`RoundTime`, shipped 300 seconds),
the shot clock (12), the winning score (99) and what a basket inside and beyond
the arc is worth (2 and 3). Presets: First to 21, Quick game, Threes count
four, Streetball. Like the camera, only the changed keys are written, to your
own `Game.ini`, and the page has its own **Restore shipped rules**. The
three-point contest keeps its own rules.

Seen in game (2026-11-12, exhibition): the point values apply (inside the arc
set to 1, each basket then counted 1). The game length does not: an exhibition
uses the Time chosen in Match Options (3 to 15 minutes), and the same menu's
Score picker presumably beats the winning-score key too. Those two keys may
still apply where the menu is not shown; that has not been checked.

### Game modes

**Gameplay > Modes** sets the match rules, the CPU sliders and the camera in
one click: Shipped, Arcade chaos, Threes count four, Streetball and
Simulation. **Save mode file...** writes the selected mode to a `.pgmode` file
(plain JSON) to share, and **Load mode file...** adds one. A mode can leave
the sliders or camera as they are. Game time and target score are picked in
the game's own Match Options.

### Players, clothes and moves from the other game

> **Requires both games installed on the same PC.** Everything is read from your
> own copies; neither game's shipped files are changed.

**Import from PG2** (on the PG1 side) and **Import from PG1** (on the PG2 side)
bring things across so that they look as they do in the game they come from.
Every import is staged, undone, packed and restored like any other edit.

**Players.** Pick one, or several, and choose each time:

- *Add as a new player*, with their name, team and ratings, or
- *Replace how someone looks*. They keep their name, ratings and moves.
  **Give their own look back** undoes it.

Head, face, body, skin, uniform, shoes and card pictures come over. Pictures of
the front, back and face are drawn before you commit. All 351 PG1 players can go
to PG2, and every PG2 player to PG1 except one, HipHopGamer, whose head PG2 does
not ship.

**Clothes** (PG2 to PG1). PG2's 496 shirts, jackets, trousers, shorts, shoes and
outfits - with the hats, glasses, bags and full heads that belong to an outfit -
go on any PG1 player. What a piece does not cover stays on.

**Glasses and hair.** Kareem's goggles and the glasses of Worthy, Mikan and
Rambis are see-through in PG1. Players imported by an older version of the app
have white ones: import their look again.

**Moves.** Dunks, alley-oops, jump shots, layups, passes, dribbles, rebounds and
blocks, shown as a moving stick figure. Choose each time:

- *Give it to the players picked here*, with how often it shows: now and then,
  often or nearly always (about 25, 50 or 90 percent of the times it could), or
- *Everyone does it, in place of another move*.

The motion itself is copied, not re-made, so a move plays exactly as it did in
its own game. It still only shows where that game allows it: Rick Barry's
underhand shot, for one, needs him to face the basket from 2 to 5 m.

What does not come over:

- Loose cloth such as capes and scarves moves with the body; its own swing stays
  in the other game.
- One PG2 pass (`BT01_Pass_T_LB_CB_01`), stored in a way this app does not read.
- A few sounds and effects that only one of the games has.
- Balls. Courts have a tab of their own (see below).

Alternate-team entries (Shaq in Miami, for example) keep their own look when the
main player is given another one. Each imported player adds roughly 10 to 25 MB to the
mod pak.

Checked in game (2026-12-22). In PG1: PG2's LeBron James, an added Kevin Garnett,
Stephen Curry in a jacket and trousers, LeBron in a costume with hat, glasses and
backpack, and Shaq as a robot, through whole matches; everyone shooting Kareem's
sky hook, which only PG2 has. In PG2: PG1's LeBron and Curry in the menu and on
court; everyone shooting a one-handed leaning shot that only PG1 has. In both,
a move given to chosen players. Dunks, dribbles and passes go through the same
steps but were not each singled out in game.

### Jersey creator (PG1)

The **Jersey creator** tab puts any last name and number on a uniform the game has:
128 of them, old and new, home and away with their shorts. Pick the uniform (the list
says who wears it) and the player, check the name and number (they start as his own)
and press Add to the game. He then wears it instead of his own uniform, home and away;
nobody else changes. **Remove** gives him his own back.

- PG1 has no closet, so a jersey always belongs to one player, and a player has one.
- The letters and digits are the team's own, in its colours, outline and curve. One
  that nobody on the team has comes from the jersey with the most similar lettering.
- His card keeps its picture, in the uniform he had.
- A jersey takes the place of a look or clothes imported from PG2; the app asks first.
- It is staged, undone, packed and restored like any other edit. A mod pack carries
  only the choice, and the jersey is made again from the other person's own game.

Some uniforms are not offered, because their lettering runs into the trim or a band and
does not come off cleanly. Most of these have a near twin in the list. Without one are
Tracy McGrady's Magic, Shawn Kemp's Cavaliers and Pete Maravich's Hawks.

The first time, reading the uniforms and their letters takes two to three minutes.

Checked in game (2027-01-01): LeBron James as a 76er and Kyrie Irving as a Charlotte
Hornet, home and away, in Exhibition matches.

### Courts

The **Courts** tab, in both games, adds courts to the game's list. The shipped ones
are never replaced.

- **Bring over...** copies courts from the other game: 17 that PG1 lacks, and the 7
  that PG2 lacks (Las Vegas, London, Madrid, Miami, Shanghai, Tokyo, Venice Beach).
- **New court...** starts from any court of either game.
- **The court editor** changes the floor, key, three-point area, lines, centre logo
  and LED walls. Each takes a colour, a picture of yours, or a piece of PG2's own
  court editor (which needs PG2 installed). PG2 also has a choice of hoop, and of
  crowd on the Court Editor street; the app adds stands under that crowd, as the
  game has none. **Falling snow** works on every court.
- **Keep this court** builds it, which takes up to a minute, and Save puts it in
  the game.
- **Share...** writes one court as a small `.pgcourt` file with your choices and
  pictures and nothing of the games'; **Load...** opens one. Mod packs do not carry
  courts.

What does not come over with a court from the other game: figures that move about
(walkers, birds, its DJ), animated water and screens, and its baked light, for which
the game's own light stands in. A court from the other game takes 35 to 160 MB in the mod pak.

Removing a court you have played is safe: PG2 remembers the last court, and falls
back to Santa Monica when it is gone.

Checked in game (2026-12-28). In PG1: San Francisco from PG2.
In PG2: Las Vegas from PG1, Santa Monica with a new floor, walls
and hoop, and the Court Editor street with every choice changed. Each through its
opening and into play. The other courts were all built and read back, but not each
one was played.

### The player card

The Roster tab shows the selected player's card the way the game's character
select screen does:

- **What's drawn:** his card art, the Epic or Legend badge, the bronze,
  silver or gold rank ball, and the tilted white panel with his name,
  "Weight / Height" and the eight card stats in the game's two columns.
- **Value colours:** as in the game, red for 1-3, orange for 4-6 and green
  for 7-10.
- **Editing:** click any value on the card (a stat, the name, weight or
  height) to change it in place, or scroll the mouse wheel over a stat to step
  it. The card and the attribute form underneath share their values, so Save,
  Reset and undo work as before.
- **Inherited values:** a value the player inherits rather than stores can't
  be changed, here or on the form.
- **Custom players:** a player you added who has no card art of his own shows
  the game's blank silhouette card instead of his donor's.

The art, badges and balls are the game's own images, read from your install.
The panel is drawn by the app, as the game draws it.

### Signature animations

About 40 PG1 stars have their own dunks, jump shots, dribbles, passes, finger
rolls, blocks or rebounds. The Roster tab's **Signature animations** box gives
any player any star's set per action, or puts them back on the shipped set.

A set adds the star's move to the ordinary ones, so it does not show every
time. Rick Barry's underhand shot, for example, is drawn only when facing the
basket from about 2 to 5 m, and then roughly one time in three. Checked in game
(2026-12-21): Bob Pettit, given Barry's set, shot underhand.

**Pick moves...** beside it builds one action's set move by move. The left list
is the player's set now; the right list is every distinct move in the game,
with when it is picked (direction, side of the hoop, distance band) and who
plays it. Add moves, remove them, switch them on or off, reorder them and set
their weight (how often one is picked among the moves that fit a situation).
Each move is copied whole, with all its conditions; only its on/off flag and
weight can be changed. The stock set already carries about 45 signature
moves switched off - Pippen's and Shaq's dunks, Nowitzki's and
Bird's jumpers, Iverson's and Maravich's dribbles, Magic's passes and more are
in every player's set - so switching one on is all it takes to share it. **Shipped set**
puts the player back. Picked sets travel in mod packs. Checked in game
(2026-11-26): Al Horford with a picked 67-move dunk set (ten stock moves
removed, Pippen's dunk switched on at weight 100) loaded and played an
Exhibition match. Which dunk the game then chose was not watched for.

## NBA 2K Playgrounds 2

The **Game** switch at the top of the window picks NBA Playgrounds or NBA 2K
Playgrounds 2 (Steam app `726590`, Unreal Engine 4.20). Each game has its own
mods, Save, undo, profiles, restore points and packs (`.pg2mod`). PG2's shipped
paks are never changed either: everything goes into one mod pak, and Restore
everything takes the edits out again.

- **Roster and Teams**: names, team, ratings, height, movement, XP, added
  players, team names. **Max out every player** takes everyone in your save to
  gold; your own profile level is left alone. The rank above it, diamond, comes
  from finishing a player's challenges in the game.
- **Textures, Audio, Models**: browse, export and replace, as for PG1. Only
  static models can be replaced from a file, not heads or bodies.
- **Gameplay**: sliders, both cameras, rules, ball physics, loading tips.
- **Season**: team strength, gift players and season rules.
- **Dress players**: put any clothes in the closet on one player or many, with a
  picture first (see below).
- **Clothes**: make your own beside the 496 the game has, or put any name and
  number on a team's jersey (see below).
- **Import from PG1**: players and moves (see above).
- **Courts**: more courts, and an editor for them (see above).

### Dress players

Pick players you own and up to one piece each for the chest, legs and feet, or an
outfit, which is all three. The picture shows the first player in it, over what
they already wear. **Put on** stages it, **Back to the uniform** takes everything
off, and Save writes it to your save file after a backup. It is the list the
game's own Customize screen keeps, so you can go on changing clothes there.

Who can wear what follows the game's own rules. Any player you own can wear 416 of
the 496 pieces. Another 61 need a silver or gold player, which **Max out every
player** takes care of. The last 19 are outfits made for one star each (Anthony
Davis, Dirk Nowitzki, Stephen Curry and others), and the app puts them on nobody
else: they are shaped for that star's build, so on another one hats float and arms
do not line up. Opening them up to players of the same build has not been tried.
On the PG1 side, Import from PG2 does not hold these rules, so look at the picture
before putting one of the 19 on someone.

A piece you had not unlocked is unlocked with it; unticking
**Unlock all clothing** takes it back, off whoever wears it.

Checked in game (2026-12-26): players dressed this way wear it in Cards Collection,
on the player select screen and through an Exhibition match, on the computer's team
too, and the game writes the same list when you dress someone there.

### Your own clothes

The Clothes tab adds pieces; it replaces none. Pick one of 41 shapes to start
from, give it one colour or your own picture (Save template writes the sheet to
paint on and a guide of where the cloth is), add logos and slide them into place,
give the away kit its own look if you like, name it and press Add to the game.
After Save it is in every player's closet, with a card of its own. It can also be
put on PG1 players, from PG1's Import tab under Clothes. Remove takes it out of
the game and the save.

Pieces that PG2 colours with a pattern mask cannot be started from. A piece that a
daily quest is offering as its prize cannot be removed until that quest is over.

### Jersey creator (PG2)

The second page of the Clothes tab puts any last name and number on any uniform
PG2's players wear: 147 of them, old and new, each with its home and away jersey
and the team's shorts. Pick the uniform and the player, check the name and number
(they start as his own) and press Add to the game. For example: LeBron James, #23,
Philadelphia 76ers 2017-18.

- The player gets it as his team uniform, home and away. **Remove** gives him his
  own back. Clothes from the closet hide the uniform, so take those off first under
  Dress players, **Back to the uniform**.
- The shirt and the shorts also go in the closet, for any other player to wear.
  Pick "(nobody: closet only)" to leave everyone's uniform alone.

The letters and digits are the team's own, in its colours, outline and curve. One
that nobody on the team has comes from the jersey with the most similar lettering.
On a few old jerseys with lines or shading drawn inside the letters (Cavaliers 1997,
Rockets 1995, Heat 1988) the new ones are plain or a paler shade. A name has up to 18 letters, A to Z and hyphens, and a
number one or two digits.

The first time, reading the uniforms and their letters takes about a minute.

Checked in game (2027-01-01) with a 76ers and a Thunder jersey: the player wears it in
Cards Collection, on the player select screen and through an Exhibition match, and both
shirts are in the closet with cards of their own.

### Using PG2

**Use it offline.** The mod pak also changes files the online modes use.

**The five-minute "Please wait".** After the title screen PG2 signs in to its
own servers, which closed in August 2026. Tick **Skip the five-minute "Please
wait"** on the PG2 Home tab and it takes about 10 seconds instead. It lowers the
time limits in your own `Engine.ini`, works without any mods, and stays on
until you untick it; Restore everything leaves it alone. **Startup movies can be
skipped** (Gameplay > Other settings) saves about 13 seconds more.

Checked in game (2026-12-21): name, short name, team, height and a rating; run
and sprint speeds; an added player through whole matches; team names in Season's
schedule and standings; XP rank; match length, shot clock and first-score bonus;
dunk distance and the tip-off; both cameras; Season's team strength, match
length, season length and playoff wins needed (one win per round took the
title); the three-point contest's timings; skippable startup
movies; a replaced ball model, menu music and team background; loading tips.

Checked, and they change nothing you can see: jump height, jump power and the
base movement speed. PG2 drives jumps by animation, and each player's own speeds
win. Not checked in game: the other ball physics values. Season's two gift
players per team are only given at a first season, to someone who does not own
two players of a team. The point value of a two or a three cannot be set in PG2.

Checked in game (2026-12-26): the closet with everything unlocked; a red and black
"Jordan 23" tee, shorts and shoes added beside the shipped ones, the tee worn
through a match in PG2 and by LeBron in PG1; Real Player % in both games (no meter,
early releases that score, makes and misses on both sides; make rates were not
counted); Kareem's goggles in PG1; starting both games after removing an added
player. Not tried in game: the Three-Point Contest with Real Player % on.

Removing an added player also takes him out of the save file when you press
Save, with his XP; the save is backed up first. If a season match had him as an
opponent, a player you own stands in.

## Requirements

- Windows
- To run it from the source, not from a release: Python 3.10 or newer ([python.org](https://www.python.org/downloads/) — tick
  *Add python.exe to PATH* during setup)
- NBA Playgrounds installed
- Optional, for the PG2 tabs: NBA 2K Playgrounds 2 installed (your own copy; no
  PG2 files are included with this app)

## Game plugins

The Home tab's **Game plugins** box switches on small programs that run inside
the game, for changes the data files can't make. Turning the first one on
installs a loader beside the game's exe: `XAPOFX1_5.dll`, named after a DLL
the game loads, which passes the game's own calls on to the real one in
Windows. **Restore everything** takes the loader and every plugin out again.
An `XAPOFX1_5.dll` that another tool put there is never touched.

Two camera plugins ship with the app. Only one can be on at a time:

- **Behind-the-ball camera:** a 2K-style view from behind the ball handler,
  aimed at the hoop. It swings round with him as he moves along the arc, but
  never more than 50 degrees off straight down the court, so it stays out of
  the stands.
- **Smart side camera:** the broadcast side view. It pans up to 20 degrees
  toward the play so the hoop stays in shot, and tightens as the ball handler
  nears the rim.

NBA Playgrounds is played half-court: both teams attack one hoop and check the
ball after a change of possession. So the camera never needs to turn round,
and both plugins aim at that one hoop. They steer the game's own camera by
feeding it targets each frame, and it eases toward them itself. **Checked in
game (2026-11-27):** both modes held up through Exhibition matches.

- **Plugins are code.** Turn on only ones you trust.
- **Mod packs:** a pack can name plugins that ship with this app, but never
  carries one and never turns one on.
- **Offline only.** Don't use plugins in online matches.
- **Checked in game (2026-11-27):** the loader started with the game, found
  the engine's name table and object list within seconds, and loaded the
  example plugin. That plugin read the match camera class and where its
  settings live in memory.

Writing a plugin: see [plugins/README.md](../plugins/README.md).

## The look

The Home tab opens like the game does, with a menu of big buttons - Roster,
Teams, Campaign, Gameplay, Textures, Models, Audio - above what is installed,
Play and the restore points.

The app wears the game's colours: dark asphalt, orange for the selected tab
and the Play button, court blue for selections, and tables sized to your
display. Every tab draws its highlight colours (edited, quiet, warning) from
one palette, so they stay readable. Tabs, headings and the Home menu use
Chakra Petch Bold Italic, a free look-alike for the game's own squared, heavy
italic lettering (TT Squares, a commercial font that can't be shipped). It's
bundled under the SIL Open Font License (`assets/fonts/OFL.txt`) and loaded
for the app only; nothing is installed in Windows. Prefer plain Windows? Tick **Classic look**
on the Home tab; it takes effect the next time the app starts.

A small splash card shows while the app starts. Tick **Menu sounds** on the
Home tab to hear the game's own interface clicks when you switch tabs or pick
a menu tile; they are read from your install (a replaced sound plays
replaced) and are off unless you turn them on.

Game art from your own install shows where it helps: the selected player's
card beside his details on the Roster tab (your repainted card, if you made
one), each team's logo in the Teams list, and on the Campaign tab the two
opponents' cards and the arena card of the round you are editing. Nothing from the
game is bundled with the app; it is read from your paks when shown.

## Running it

Double-click **`Run Mod Manager.bat`**. It installs the Python packages it needs
on first run, then launches the app.

Or from a clone:

```bash
git clone https://github.com/richvam/nba-playgrounds-mod-manager.git
cd nba-playgrounds-mod-manager
python -m pip install -r requirements.txt
python app.py
```

## How to mod a texture

1. Find the texture — the search box matches names like `Cards_102_Kyrie_Irving`
   or `102_Kyrie_Irving_Cloth_Purple_D`.
2. **Export PNG…** and edit it in any image editor.
3. **Import PNG…** and pick your edited file. The Mod column gets a `✓` and the
   override pak is rebuilt straight away.
4. Launch the game — no extra steps.

To undo, select the texture and hit **Restore original**, or **Restore all** to
return the whole game to its shipped art.

Images that are not the exact texture size are resized automatically, but you
will get the best results by keeping the dimensions shown in the Details panel.

### Batch modding

Name your PNGs after the textures (`Cards_102_Kyrie_Irving.png`), put them in a
folder, and use **Import folder…**. Anything that does not match a texture name
is skipped and reported.

### Reskin a whole court

The **Court** filter on the Textures and Models tabs narrows either list to one
of the 13 courts: the textures and meshes that court is built from, worked out
from the court's own maps (so New York's list finds its Rucker Park floor in a
folder that is not named after it), plus its arena card and reward art.
Anything every court shares, such as the hoop and the ball, is left out. The
first use after installing or updating the game takes about twenty seconds;
after that it is instant.

To reskin a court: pick it, click the list and press **Ctrl+A**, **Export
selected...** to a folder, repaint what you like, then put just the files you
changed in a folder of their own and **Import folder...** it - every PNG
imported becomes a mod, so unchanged ones are best left out. Meshes work the same way with
**Export listed...** on the Models tab. A finished court travels as a mod pack.

## How to replace a sound

1. Open the **Audio** tab and find a clip — search by name, or filter by
   category (`Narrator`, `Music`, `Crowd`, …) or language.
2. Select it and press **Play** to hear it, or double-click the row.
3. **Export WAV...** to get the original as a WAV you can edit.
4. Edit it in Audacity or anything else, then **Queue Replacement...** and pick
   your WAV. The row is marked `•`.
5. Press **Play** to hear your version and **Original** to hear the shipped one,
   so you can compare them back to back.
6. When you are happy, press **Apply Audio Mods**. The row becomes `✓`.

Any WAV works — the app resamples nothing, but it does re-encode to Ogg Vorbis
and rewrites the clip's sample rate, channel count, duration and PCM size to
match whatever you supplied, so a mono 22 kHz replacement for a stereo 44 kHz
clip is fine.

**Restore Audio** puts every clip back and keeps your queue, so you can apply
the same set again with one press.

### Why queue, then apply?

Textures are written as soon as you import them, but audio is staged first.
Replacing commentary usually means auditioning several takes, and rebuilding the
override pak on every attempt would be slow. Queueing lets you line up a whole
set, compare each against the original, and commit once.

## Looking at a model

Open the **Models** tab and pick anything from the list. It appears in the
viewport straight away, with its own texture on it.

| Do this | To |
|---|---|
| Drag | Orbit |
| Right-drag, or shift-drag | Pan |
| Wheel | Zoom |
| Double-click | Frame the model again |

**Shading** switches between the textured look, plain grey, faceted flat
shading, and a normals view that makes creases and flipped faces obvious.
**Wireframe** draws the triangles over the top. **Skeleton** overlays the
reference pose of a rigged mesh. **LOD** picks a detail level on the handful of
meshes that ship with more than one.

The viewport is drawn in software — there is no OpenGL and nothing extra to
install. It renders at reduced quality while you are dragging and sharpens up
when you stop, so a 122,000-triangle skyline turns as smoothly as a head does.

## Exporting a model

**Export model…** writes the selected mesh; the format comes from the extension
you choose.

| Format | Keeps | Good for |
|---|---|---|
| **GLB** | Geometry, normals, UVs, vertex colours, the base colour texture, and the skeleton | Blender, Substance, anything modern. The one to pick. |
| **OBJ** | Geometry, normals, UVs, per-section material groups, plus an `.mtl` and the texture as a PNG | Older tools, or when you want the texture as a separate file |
| **PLY** | Geometry, normals, UVs, vertex colours | Scanning and point-cloud tools, MeshLab |
| **STL** | Triangles only | 3D printing |

**Export listed…** writes every model the filters currently show, in one
format, into a folder — filter to `Player Models` first and you get all 300-odd
heads in one go.

Exports come out right-handed: OBJ, PLY and STL in Blender's own Z-up
centimetres, GLB in glTF's Y-up metres. Unreal is left-handed, so one axis is
mirrored on the way out and mirrored back on the way in.

## Replacing a model

1. **Export model…** the mesh you want to change — GLB or OBJ.
2. Edit it in Blender or anything else. Keep it roughly the size it started at
   and keep its UVs; the material slots are matched up by name.
3. **Import model…** and pick your file. You get a summary of what is about to
   change — triangle and vertex counts, and a warning if the replacement looks
   like it was saved in the wrong units — before anything is written.
4. Launch the game.

**Restore original** puts the shipped mesh back.

### What survives an import, and what does not

Everything about the asset except its geometry is left exactly as it was: the
material slots it uses, its sockets, its lighting guid. The replacement's
positions, normals, UVs, vertex colours and triangles are written fresh, and
tangents are computed from the UVs, because no two exporters agree on how to
hand tangents over.

Three things to know:

- **Only static meshes can be replaced.** A skeletal mesh — every player, every
  member of the crowd — stores skin weights against its own bone list, and a
  model file from a modelling package has no way to supply them. You can still
  view and export them.
- **Collision does not change.** It lives in a separate object in the package
  and still describes the old shape, so a replacement that is a very different
  shape will collide like the mesh it replaced.
- **Extra LODs are dropped** and lightmap UVs cannot survive a geometry change.
  Both are reported after the import rather than left to be discovered.

If your model has more material groups than the asset has slots, the extras
fold into the last one — the app says so — because adding a slot means adding a
material to the package, which is a different job from replacing geometry.

## How to edit a player

Open the **Roster** tab, pick a player, change any value, and press **Save
changes**. The Mod column gets a `✓` and the override pak is rebuilt right away.
**Reset fields** discards unsaved typing; **Restore this player** puts the
shipped values back.

### The two tiers of ratings

The game stores ratings twice, and they are independent:

| Group | Range | What it does |
|---|---|---|
| **Card stats** — `DNK`, `3PT`, `2PT`, `STL`, `BLK`, `SPD`, `STM`, `RBD` | 0–10 | The numbers printed on the player card. Display only. |
| **Gameplay ratings** — `DunkStat`, `TwoPointShotStat`, `StealStat`, … | 0–100 | What actually drives play. |

Raising a card stat does **not** make a player better, and buffing a gameplay
rating does **not** change the card. Change both if you want them to agree.

Height and weight are stored twice as well: imperial (`HeightFeet`,
`HeightInches`, `Weight`) is what the card shows, and the metric fields mirror
it for players who run the game in metric units.

### Roster tools

**Copy from player…** takes another player's attributes and applies them to the
one selected. Tick the groups you want; add *Name, team and trivia* to clone
their identity too. Anything the target's asset cannot store is skipped and
reported rather than failing the copy.

**Apply to all…** sets a single attribute to one value across either the whole
roster or just the players currently listed — filter to one team first to give
that team a boost. Players whose asset does not store the attribute are skipped.

**Export roster…** writes every player (or just the filtered ones) to `.json`
or `.csv`:

| Format | Good for |
|---|---|
| JSON | Sharing a complete roster, keeping a backup, exact round trips |
| CSV | Editing in Excel, Google Sheets or LibreOffice |

The CSV has one row per player and one column per attribute, plus `first_name`,
`last_name`, `short_name`, `team`, `facts` and `did_you_know`. **Import
roster…** reads either format back. Players the file does not mention are left
alone, rows are matched on the `file` column (e.g. `059_Aaron_Gordon`), and
exporting then re-importing without editing changes nothing at all.

### XP and levels

Ratings live in the game's assets, but XP does not — it is progression, so it
lives in your save file, which by default is:

```
%LOCALAPPDATA%\NBAPlaygrounds\Saved\SaveGames\NBAPlaygrounds.sav
```

**Any save file can be edited, not just that one.** The panel's **Save file**
row shows which one is in use; **Change...** points the app at another `.sav`
anywhere on disk — a copy from a second PC, an old backup, another Windows
account's save — and **Use default** goes back to the game's own. The file is
parsed before it is accepted, so a wrong pick is refused rather than
half-written, and the choice is remembered the next time the app starts. Every
XP read, write, backup and restore follows it, so several saves can be edited
one after another.

The **XP and level (save game)** panel reads it directly. The list gains an
**XP** and a **Level** column, both sortable, and the panel shows how far the
selected player is from their next ball:

| Level | XP | Ball |
|---|---|---|
| 1 | 0 | Bronze |
| 2 | 600 | Silver |
| 3 | 1,600 | Gold — the maximum |

Those thresholds are read from the game's own `NBDefaultContent` asset, so a
patch that changes them changes what the app shows.

- Type an XP total and press **Save XP**, or pick **Bronze**, **Silver** or
  **Gold** from the dropdown to fill in that level's total.
- **Max this player** takes the selected player to gold.
- **Max all players' XP** takes everyone in the save to gold.
- **Set XP for all…** gives every player — or just the ones currently listed — a
  chosen level or an exact XP total.

Two things to know:

- **Close the game first.** It rewrites the save when it exits, which would
  undo the edit.
- **Every change backs the save up first**, to
  `%LOCALAPPDATA%\NBAPlaygroundsModManager\savegames\`. **Restore a save
  backup…** puts any of them back. The save also carries a checksum this app
  does not recompute; if the game ever objects to an edited save, restore the
  backup.

Only XP is written — the file is patched four bytes at a time and never
rebuilt, so tournaments, cards and everything else are carried through exactly
as they were.

### Adding a player

Every other roster edit rewrites a player the game already has. **Add player…**
creates one, which needs a second file.

`NBDefaultContent` holds the roster: a `Characters` array of 351 references,
one per player. A player exists in the game if and only if it is in that array,
so adding one means writing two files into the override pak — the new player's
own parameters blueprint, and a rewritten `NBDefaultContent` that lists it. The
roster list is always rebuilt from the shipped original, so adding and removing
players compose instead of stacking edits on one another.

The new player is a copy of a **donor** you choose. A parameters blueprint is
entirely self-describing — the meshes, the materials and the three card
textures are soft object paths stored as plain strings — so cloning is a matter
of renaming the package and setting a handful of properties. Nothing is
compiled and no bytecode is touched. The donor supplies everything you do not
choose: ratings, movement, animations and trivia.

### Choosing what they look like

The head, the build and the outfit are picked independently of the donor, and
the preview shows the three of them assembled and textured before anything is
written:

| Part | Choices |
|---|---|
| Head | all **297** head meshes in the game |
| Build | 6 — Small, Medium or Tall, Slim or Strong |
| Outfit | the ones cut for that build, of 34 in total |

Outfits are modelled per body, so changing the build changes which outfits
exist; the list filters itself, and an outfit that no longer fits is swapped
for one that does.

**New geometry cannot be imported.** Heads, bodies and outfits are skeletal
meshes, and a skeletal mesh's vertices carry skin weights against a specific
bone list that no model file supplies. This is the same limit that stops the
Models tab importing over a player mesh. You can pick any head in the game; you
cannot bring in one of your own.

### Giving them their own textures

Left to itself a clone points at the donor's materials, which means repainting
its face would repaint the donor's too. **Give this player their own textures**
copies the whole tree into a folder of their own instead:

| What | Where it ends up |
|---|---|
| Skin, home and away jerseys, shoes | `Characters/Models/Players/<slot>_<Name>/` |
| Card, round portrait, nameplate (and its highlighted twin) | beside the game's own, named after the new player |

That is 5 material instances and around 14 textures, roughly **15 MB of mod
pak per player**. Materials and textures are single-export packages that name
themselves twice, so each one is cloned by rewriting two name-table entries;
the materials additionally have the imports naming their textures rewritten, so
the copies point at each other and never back at the donor. A material that is
shared — home and away shoes are usually the same one — is cloned once.

Every one of those textures then appears in the **Textures tab** under the
**Added Players** category, with the same preview, export and import as any
shipped texture. Repaint the face there, and only that player changes.

Restoring one of those textures puts back the copy it started as rather than
deleting it, because there is no shipped original to fall back on and the
player would otherwise be left pointing at nothing. Removing the player deletes
the whole set.

Added players are ordinary roster entries once they exist — the editor, copy,
apply-to-all and export all treat them like any shipped player, and their XP
lives in the save under `C<slot>` like everyone else's. **Restore this player**
removes an added player from the roster entirely rather than reverting them,
and says so before it does.

Alternate-team entries cannot be used as donors: they store almost nothing of
their own, so a clone of one would inherit its ratings from a base player and
open an empty editor. Clone that base player instead.

### The four players the game cut

Player models are keyed by the three-digit prefix on their folder name. Four of
those prefixes have art in the paks but no blueprint and no roster entry:

| Slot | Player | What shipped |
|---|---|---|
| 035 | Kevin Garnett | Skin material **and the full set of card art** |
| 135 | Anthony Bennett | Card art; of the model, only the shoes |
| 047 | Reggie Miller | Skin material |
| 000 | Kobe Bryant | Textures and materials |

None of the four kept its `_Head` mesh — the geometry was stripped before
release — so they still borrow a donor's face. Whatever did survive is used:
Kevin Garnett comes back with his own skin material and his own card, round
portrait and nameplate, all of them already in the game's paks.

Pick **Bring back a player the game cut** in the Add player dialog and the
name, short name, team and slot fill themselves in.

### What adding a player does not do

Not yet verified in-game, and worth knowing before you go looking:

- **Unlocking.** Characters are unlocked through card packs. On a save that
  owns the roster DLC the game unlocks added players by itself (Kobe and Jordan
  were appended with the `DLCUnlockRoster` source). For any other save,
  press **Q** (Check Add-ons) on the game's main menu: the game then adds every
  new player itself.
- **The lobby grid.** Nothing says the character-select screen copes with more
  than 351 entries.
- **Online play.** A modified roster will almost certainly desync or fail
  matchmaking. Treat added players as offline-only.

### Alternate-team entries

Players who appear for more than one franchise — `301_Shaquille_O_Neal_MIAMI`
and so on — are separate assets that inherit from the base player
(`050_Shaquille_O_Neal`). Anything they do not override comes from that base
player, so **editing the base player also changes every one of their alternate
entries**. The editor names the base player in the panel and greys out the
inherited fields. An imported look is the exception: it stays on the player it
was given to, and their alternate entries keep their own.

### Why some fields are read-only

A cooked class-default object only stores properties that differ from its
parent, so a value identical to the default is simply absent from the file.
Allen Iverson has no `HeightInches` because he is exactly 6'0" and zero is the
default. Those fields are shown greyed out with their inherited value, and are
skipped by copy, apply-to-all and import rather than causing an error.

The editor changes values that are already there rather than adding new ones,
because adding a property to a class-default object also changes what that class
inherits. In practice **84% of all player/field combinations are directly
editable**: 78 players expose all 40 fields and 294 expose at least 30. For a
player whose height is locked, edit the base player they inherit from.

## Tuning gameplay

Open the **Gameplay** tab.

1. Pick a **difficulty preset** — Rookie, Pro, All-Star, Superstar or Hall of
   Fame — and press **Load preset**. That fills all 259 sliders with a coherent
   starting point. All-Star is the game's stock tuning.
2. Choose a category on the left, or type in **Find** to search every category
   at once, and drag a slider or type an exact number next to it.
3. Anything you move off the preset turns orange and shows what it was. **Reset**
   puts one slider back; **Reset this category** puts the visible ones back.
4. Press **Apply to Game**. Restart the game if it is running.

The set is written into all three of the game's difficulty configs, so the
Easy/Normal/Hard buttons on the Customize Match screen no longer change how the
CPU plays — your sliders do. Tick **Also apply to tournament AI** to cover the
52 tournament round configs too; leave it off and tournaments keep their own
shipped difficulty ramp.

**Restore Stock** drops the set and puts the game's own tuning back. Your values
stay on screen, so you can put them back with one more press of Apply.

**Save Set** writes a small `.json` holding every slider value. **Load Set**
reads one back. The file is plain text and portable, so it is the thing to send
someone who wants to play with your tuning. A set saved by a newer version still
loads here — anything this version does not recognise is reported and skipped.

### What the sliders reach

| Group | What it changes |
|---|---|
| The nine **CPU** categories | The computer opponent only — 113 of the 114 properties in the game's AI configs |
| Movement & Stamina | Every player on the court, yours included |
| Blocks & Rebounds - Reach | Both sides |
| Ball Physics | The ball itself |
| Shot Meter & Scoring Rules | Both sides — including the width of the perfect-release window |
| Crazy Events | The event economy for both sides |

Two of the shipped values are worth knowing about before you drag them.
`AirControl` and `GravityScale` are both zero: the game drives jumps by
animation rather than by physics, so raising them changes how every jump in the
game lands. Restore Stock puts them back.

Checked in game (2026-12-21): rim bounce at 0 drops a miss beside the rim, and
at 3 sends it over the backboard. The CPU's shooting and defense sliders and
Team boost work too. **Jump power** (even at 3000) and the Physics page's **Net
bounce** (0 against 1.5) made no visible difference. Wall bounce was not seen
either way. The startup picture `UI/LoadingScreens/Boot/boot_bg` can be
replaced, but the game never showed it in a normal start.

## Where things are stored

| What | Where |
|---|---|
| Override pak | `<game>\NBAPlaygrounds\Content\Paks\NBAPlaygrounds-WindowsNoEditor_ZZZModManager_P.pak` |
| Modded assets, imported sources, mod list | `%LOCALAPPDATA%\NBAPlaygroundsModManager\mods\` |
| Queued audio replacements | `…\mods\queue\` |
| Backups of clips you have applied | `…\mods\backups\` |
| Audio queue and language tags | `…\mods\audio.json` |
| Texture index cache | `%LOCALAPPDATA%\NBAPlaygroundsModManager\texture_index.json` |
| Model index cache | `%LOCALAPPDATA%\NBAPlaygroundsModManager\mesh_index.json` |
| Game folder, and the save file you chose | `%LOCALAPPDATA%\NBAPlaygroundsModManager\config.json` |
| Save backups taken before an XP edit | `%LOCALAPPDATA%\NBAPlaygroundsModManager\savegames\` |
| The applied gameplay slider set | `…\mods\sliders.json` |
| Courts you added, and your pictures in them | `…\mods\courts\` (PG2: `courts\` in its own store) |
| Built courts, made again when missing | `%LOCALAPPDATA%\NBAPlaygroundsModManager\court_builds\` |

The **Open mods folder** button opens that folder.

### If mods stop applying

Three things have to agree for a mod to work: the mod list (`mods.json`), the
built file behind it, and the override pak the game actually reads. If they
drift apart the game quietly loads the originals — which looks exactly like the
roster or a texture "resetting to default". The app repairs this on launch and
tells you what it did:

| What happened | What the app does |
|---|---|
| The pak was deleted (Steam file validation, antivirus, or by hand) | Rebuilds it from the mod list |
| A mod's entry was lost but its built file is still there | Matches the file back to its asset and re-adopts it |
| `mods.json` is unreadable | Keeps a copy as `mods.broken.json` and rebuilds the list from the files |
| A pak is left over with no mods behind it | Removes it, so the game never loads a forgotten override |

Recovered roster mods have their changes worked out again by comparing against
the shipped asset, so the editor still shows exactly which fields were edited.

A mod list that cannot be read is never treated as "no mods installed" — that
would delete a working pak and throw the work away.

## How it works

**Archives.** The game ships pak format version 3 with an unencrypted index, so
no AES key and no `UnrealPak.exe` are needed. `nbapg/upak.py` both reads the
shipped paks and writes the override pak.

**Textures.** UE 4.14 predates the `.uexp`/`.ubulk` split, so a texture's header,
mip descriptors and every mip payload live in one `.uasset`. `nbapg/uasset.py`
parses that chain, and importing only rewrites mip payload bytes — the file
keeps its exact original length, so no offsets or export-map sizes need fixing.

Two details are easy to get wrong and are worth recording:

- The streamed mip blob ends **4 bytes before EOF**, because every package ends
  with a 4-byte `PACKAGE_FILE_TAG` (`0x9E2A83C1`). Assuming the blob runs to EOF
  shifts every block by half a BC block and decodes as colour noise over
  correct-looking geometry.
- `SizeX`/`SizeY` in the texture header are the **pre-cook source** dimensions.
  Most 1024² player textures record 2048² with `FirstMipToSerialize = 1`. The
  real top mip is the first entry in the mip chain.

**Encoding.** `nbapg/bcenc.py` implements BC1/BC3/BC4/BC5 in numpy: a
bounding-box endpoint fit followed by two least-squares refinement passes.
Re-encoding an untouched texture round-trips at ~43 dB PSNR for DXT1, ~47 dB for
DXT5 and ~69 dB for BC5; uncompressed BGRA is bit-exact.

**Roster.** Each player is a cooked `BlueprintGeneratedClass` under
`Characters/Blueprints/Parameters/`. `nbapg/roster.py` walks its class-default
object's tagged property list:

    FName Name | FName Type | int32 Size | int32 ArrayIndex
    [type-specific tag data]
    uint8 HasPropertyGuid | [16-byte guid if set]
    <Size bytes of value>

The `HasPropertyGuid` byte is easy to miss; without it every value reads shifted
one byte left, so `Weight` decodes as 56320 rather than 220.

Values are compared as float32, not as doubles. A stored `66.8` reads back as
`66.80000305`, so a double comparison would report untouched fields as edited.

**Gameplay sliders.** The game's play-balance is data, not code, which is the
only reason a slider screen is possible at all. `Characters/AI/AIConfig_*.uasset`
holds 56 instances of the native `NBAIConfig` class, each a flat list of 114
tagged properties - block and steal frequency, marking distances, how long the
CPU holds the ball, the probability it sinks each kind of shot. Three of them
(`Easy`, `Normal`, `Hard`) back the difficulty buttons on the Customize Match
screen and 52 more drive the tournament rounds. Four further assets hold the
global numbers: `NBCharacter` (block and rebound reach, jump, friction),
`Ball` (rim and wall bounce), `NBBasket_01` (the rebound area) and
`NBDefaultContent` (the shot-meter perfect window and the Crazy Event economy).

`nbapg/sliders.py` exposes 113 of the 114 CPU properties - `Level` is left
alone, since it names which config the file is rather than how the CPU plays -
alongside 62 global ones. One detail shapes the whole module: a cooked package
only serialises properties that *differ* from the native class default, so a
given config can simply be missing one. `AIConfig_Easy` has no
`PushProbabilities` at all, and its value is recorded nowhere in the file. The
only way to set it is to append a new tagged property before the list's
terminating `None` and let the package be rebuilt around it.

The five difficulty presets are derived rather than authored: Rookie, All-Star
and Superstar are the shipped Easy, Normal and Hard configs verbatim, Pro is the
midpoint of the first two, and Hall of Fame continues the Normal-to-Hard gap one
step further and clamps to each slider's range.

**Rewriting packages.** Numbers are fixed-width, but a name, a piece of trivia
or a team reference is not, so those edits resize the export and can need new
name-table entries. `nbapg/upackage.py` is a full reader/writer for this
package format:

    [summary][name table][import map][export map][extra][export data][tag]

It rebuilds the file and repairs every offset that moved. Correctness is not
assumed — the test suite parses all 351 player packages, writes them back
unchanged, and requires the result to be **byte-for-byte identical**. Both of
UE's serialised name hashes (`Strihash_DEPRECATED` and `StrCrc32`) are
reproduced exactly, checked against ~15,000 shipped names, so names this tool
adds are indistinguishable from the game's own.

Team reassignment rewrites the player's existing two team imports (the
`<Team>_C` class and its package) in place, rather than appending new ones, so
no orphaned reference to the old team is left behind.

One deliberate detail: field ranges are clamped to bounds wide enough to cover
the shipped data. One player ships with `AlleyOopStat` at 858, so that ceiling
is 1000 — a tidier 0-100 limit would silently rewrite the game's own value on a
plain export/import round trip.

**Load order.** The override pak is named `..._ZZZModManager_P.pak`. UE4 gives
`_P` paks priority and resolves ties alphabetically, so it sorts after the
game's own `..._P.pak` and wins.

### Sound clips

Every clip is a cooked `SoundWave` export: tagged properties (`SampleRate`,
`NumChannels`, `Duration`, `RawPCMDataSize`) followed by a format container
holding one entry. This title cooks **everything** to Ogg Vorbis — all 2,137
clips, no exceptions — so the payload is a complete `.ogg` file that plays as-is.

The bytes between the property terminator and that container are not fully
identified, so rather than assume a fixed offset the parser scans a short window
for a layout that *validates*: a plausible format count, a known format name, and
a bulk-data header whose recorded file offset lands exactly on the payload it
describes. A wrong guess cannot pass that check, and the test suite runs it
against every sound asset in the game.

Confirmation that the parse is right comes from the game's own numbers: the
decoded audio's sample rate, channel count, duration and PCM size all match what
the asset declares, to within a rounding error.

Replacements re-encode the WAV to Vorbis via `libsndfile`, patch the payload back
in, and update those four properties to describe the new audio. Everything before
the payload is preserved byte-for-byte and `upackage` repairs the offsets the
resize moves.

Playback uses Windows' built-in MCI layer through `winmm.dll` rather than
`winsound`, which can only start and stop — pause and resume need a real
transport.

### Meshes

Static and skeletal meshes both serialise their render data straight into the
`.uasset`, after the tagged property list. `nbapg/mesh.py` reads both into one
shape the viewport and the exporters share.

The detail that costs the most time to find sits between the two: after the
property list's `None` terminator there is a four-byte `bHasObjectGuid` flag
before the class's own data begins. Miss it and every subsequent field is four
bytes out — which does not fail, it just decodes into plausible nonsense.

Four more, all found the hard way:

- A cooked `FSkelMeshSection` **drops its `SoftVertices` array** — the GPU skin
  buffer holds them — and carries a one-byte deprecated cloth flag that ships
  as `0xCD`. That is MSVC's uninitialised-memory fill, baked into the retail
  data. Read it as anything but one opaque byte and every section after it
  desynchronises.
- Vertex layouts are derived from **the stride the asset records**, never from
  the field list. The skin vertex layout is solved for: the influence count
  that makes tangents, weights, position and UV sets add up to the recorded
  stride is the one the mesh was cooked with, and nothing else fits.
- Skin bone indices are **per-section**, into that section's own bone map, and
  have to be resolved through it before the whole LOD shares one numbering.
- `bHasSpeedTreeWind` is the same kind of trap as `bHasObjectGuid`, and worse
  for hiding. It reads as zero for every mesh in this title but three, so a
  field list that loses it still parses 584 of 587 static meshes — the bytes
  happen to add up. The three that set it carry a fixed **1460-byte**
  `FSpeedTreeWind` block before the material table, and anything that rewrites
  the export has to carry those bytes across or it writes a broken asset.

Correctness is not assumed here either. The suite parses every mesh in the
game, and for static meshes it parses the *entire* chain — sections, four
vertex buffers, five index buffers, the distance-field markers, bounds, and the
trailing material table — and requires the parse to finish on the export's last
byte. A layout that is merely plausible does not land there.

That trailing material table is the only place a cooked `StaticMesh` records
which material each slot uses: the `StaticMaterials` property keeps the slot
names but loses the object references during cooking.

**Writing meshes back.** `nbapg/meshbuild.py` rebuilds the render data around
new geometry and `upackage` repairs the offsets the resize moves. Tangents are
fitted from the UV gradients and packed the way the engine decodes them -
`b / 127.5 - 1`, which sends zero to the 128 the shipped data holds. The
adjacency buffer, which only a tessellating material ever reads, is written
with each triangle as its own neighbour: that is what the engine's own builder
writes for an edge with nothing across it.

The proof it works is a round trip. Every static mesh in the game is taken
apart, written back around its own geometry, and parsed again; positions,
indices, UVs, UV channel count, section slots and section sizes all have to
come back identical, and normals have to survive repacking to within a byte.

**The viewport.** `nbapg/render3d.py` is a software rasteriser, because Tkinter
has no 3D canvas and the app ships without native graphics dependencies. It is
deferred: rasterising records only which triangle won each pixel and the
barycentric weights, and lighting, texturing and the wireframe run once per
visible pixel afterwards — so shading cost does not multiply by overdraw and
never enters a Python loop. Coverage is vectorised by bucketing triangles by
the size of their screen bounding box, which makes one bucket one numpy
expression however many triangles are in it.

**Coordinates.** Unreal is left-handed, Z-up, centimetres. Exports mirror one
axis to become right-handed — `(x, -y, z)` for OBJ, PLY and STL, `(x, z, y)`
scaled to metres for GLB — and imports mirror back. A single mirror also
reverses the apparent winding, which is exactly the correction needed, so
indices are written in their original order. Reversing them as well, which
looks like the careful thing to do, turns every model inside out.

## Verifying

```bash
python tests/test_core.py
```

Checks pak parsing, texture parsing, decode/re-encode quality, mip-chain
integrity, and a pak writer round trip against your real install.

```bash
python tests/test_modmanager.py
```

Runs the whole lifecycle — export, import, override resolution, preview,
restore, restore-all — and leaves the install exactly as it found it. It refuses
to run if you already have mods active, so restore them first.

```bash
python tests/test_roster.py
```

Checks that all 351 players parse, that Aaron Gordon's decoded card matches the
in-game card exactly, that inheritance resolves to the base player, and that
edits round-trip through the override pak without changing the asset length.

```bash
python tests/test_roster_tools.py
```

Checks the byte-exact package round trip and name hashes, name/team/trivia
edits reading back through the pak, lossless JSON and CSV export/import,
copy-between-players and apply-to-all.

```bash
python tests/test_rosteradd.py
```

Checks that the roster array decodes to exactly the 351 shipped players, that a
cloned player gets its own identity and inherits from `_Default`, that the
rewritten `NBDefaultContent` grows by exactly one entry and leaves all 236 of
its other properties byte-identical, that both files read back correctly out of
the written pak, that taken slots and unusable donors are refused, that a cut
player comes back with their own art, that added players are recovered from
their own files if the mod list is lost, and that removing them puts the
shipped roster back. It uses its own app-data folder and its own pak name, so
it never touches your mods.

```bash
python tests/test_appearance.py
```

Checks the part catalogues against the install, that a streamed 11-mip face
texture and a single-mip card both still decode with every mip landing
correctly after being cloned to a new path, that a cloned material points only
at the new player's own textures and keeps its parent, that both fields of a
nested outfit struct survive being set one after the other, that a custom
player wears the parts chosen for them with no dangling reference, that their
art reaches the Textures tab and the pak, that repainting their face leaves the
donor untouched, that the preview assembles head, body and outfit into one
textured figure, and that removing the player takes all of it with them. Like
the roster-add suite it uses its own app-data folder and pak name.

```bash
python tests/test_sliders.py
```

Checks that every slider names a real property and that every CPU property is
exposed, that the five presets match the game's own Easy/Normal/Hard data, that
a rebuilt config round-trips and correctly gains a property the shipped asset
omitted, that slider sets save and reload, and that apply/restore leaves the
install byte-for-byte as it found it.

```bash
python tests/test_savegame.py
```

Parses a save built by hand and then a copy of your real one (in a temporary
profile - your actual save is never touched), checking that every character's
XP is found, that the bronze/silver/gold thresholds sort correctly, that an
edit changes one integer and nothing else, that a save anywhere on disk can be
edited without disturbing the default one, and that a backup of the previous
save is taken before every write.

```bash
python tests/test_audio.py
```

Parses all 2,137 sound clips, checks the decoded audio agrees with the numbers
each asset declares, and exercises language tagging, WAV export, and the
queue / apply / restore cycle including the backups and the A/B split between
`Play` and `Original`.

```bash
python tests/test_models.py
```

Parses every mesh in the game, checks that static meshes parse to the last byte
of their export, that skin weights sum to one and normals are unit length, that
a player's reference skeleton lands inside the body it deforms, and that OBJ,
PLY, STL and GLB exports read back with the right counts, coordinates, winding
and bind pose. Also renders, including a depth-order check and a camera placed
inside a model. It never writes to the game folder, so it is safe to run with
mods active.

```bash
python tests/test_meshmods.py
```

Rebuilds **every static mesh in the game** around its own geometry and requires
it to come back unchanged, reads replacement models in all four formats, and
runs the whole import lifecycle — warn, import, verify the pak, restore, and
recover a mod whose entry was lost. Like `test_recovery`, it uses a private mod
store and a test-only pak name.

```bash
python tests/test_recovery.py
```

Checks that mods survive a restart, that a deleted override pak is rebuilt,
that mods are recovered when the mod list is lost but the built files remain,
and that a corrupt or newer-format mod list never destroys anything.

```bash
python tests/test_crossgame.py
python tests/test_crossmanagers.py
python tests/test_ui_import.py
```

Need both games. The first converts looks, clothes and moves both ways and checks
that each reads back, moves the same and is the size of a person. The second
installs them with both mod managers and checks undo, removal, mod packs and that
alternate-team entries are left alone. The third drives the two Import tabs in
the real window. All write only to a temporary folder.

```bash
python tests/test_courtmaker.py
python tests/test_ui_courts.py 1
python tests/test_ui_courts.py 2
```

The first checks the court store, the editor's paint, and courts built for each
game. The other two drive the Courts tab of one game in the real window, through
Save. All write only to a temporary folder.

**These suites will not run against an install that already has mods** — they
stop and say so, rather than clearing your work to get a clean slate.
`test_recovery` goes further and runs entirely on its own: it redirects
`LOCALAPPDATA` to a temp folder for the mod store and writes its pak under a
test-only name, then asserts the real override pak was never touched. Set
`NBAPG_MOD_PAK_NAME` to run any of the others the same way.

## Distributing it

**Releases are built by GitHub Actions.** Pushing a tag such as `v1.1.0`
(matching `__version__` in `nbapg/__init__.py`, which the workflow checks)
builds the app on Windows, tries it (`tools/check_release.ps1` starts the
portable copy, installs, updates and uninstalls) and attaches
`NBA-Playgrounds-Mod-Manager-v1.1.0-setup.exe` and `...-portable.zip` to a
GitHub release with the text of `packaging/release-notes.md`, so rewrite that
first. Running the workflow by hand makes the same files without a release.
The app folder holds the `.exe`, `README.txt`, `LICENSE.txt` and `app\`, which
has everything else. It is a folder rather than one file: one-file builds unpack
themselves on every start and trip antivirus far more often. The Home tab checks
the releases page once per start and says when a newer version is out (set
`NBAPG_NO_UPDATE_CHECK=1` to turn that off).

To build the same thing by hand (the installer needs
[Inno Setup 6](https://jrsoftware.org/isinfo.php); without it you get the zip):

```bash
python -m pip install -r requirements.txt pyinstaller ziglang
python tools/build_plugins.py
python tools/build_release.py
```

The result lands in `dist\`. Nothing is hard-coded to one machine — the game
folder is detected at runtime from the Steam registry entry and
`libraryfolders.vdf` across every drive, and can always be set by hand.

## Troubleshooting

**"That folder does not look like an NBA Playgrounds install."**
Pick the folder containing `NBAPlaygrounds.exe`. The app also accepts the inner
`NBAPlaygrounds\Content\Paks` folder.

**"No permission to write … .pak"**
Close the game and try again. If the game is installed under `C:\Program Files`,
run the manager as administrator.

**Mods do not show up in game.**
Make sure the game was fully closed when you applied them — the paks are read at
startup. Check the status bar reports the mod pak is installed.

**Third-party DLLs.** A `version.dll` or `SmokeAPI64.dll` in the game root is a
Steam API hook, not something the game ships. Those inject into the same process
a mod loader would and can interfere with loading or make crashes harder to
diagnose. Worth knowing if mods behave oddly.

## Notes and limits

- `PF_DXT3` textures can be viewed and exported but not re-encoded. This title
  does not appear to use that format; all 8,573 indexed textures are DXT1, DXT5,
  BC5 or uncompressed BGRA.
- Renaming a player changes the text on their card, not their portrait, their
  card artwork or their name plate — those are textures, editable on the
  Textures tab.
- Reassigning a team changes which team the player belongs to, not their jersey
  textures, which are per-player assets.
- Editing a player leaves `CharacterIndex`, bloodlines and the mesh/material
  references alone; they wire the player into the rest of the game and are not
  roster data. Adding a player is the one exception — a new roster entry needs
  an index and a UID of its own, and it inherits its donor's meshes.
- Heads, builds and outfits can be chosen from everything the game ships, or
  brought over from PG2, but not imported from a model file. They are skeletal meshes, whose skin weights are bound to a
  specific bone list that a model file cannot supply — the same reason the
  Models tab cannot import over a player mesh.
- An added player who is not given their own textures shares the donor's, so
  repainting one repaints both. The Textures tab cannot tell you this; the
  roster panel says which of the two a player is.
- The four cut players had their head meshes stripped before release, so they
  borrow a donor's face whatever else is chosen for them.
- A player with their own art costs about 15 MB of mod pak. Ten of them is
  150 MB, which the game loads without complaint but which is worth knowing
  before making a full custom roster.
- Whether an added player can actually be unlocked, whether the lobby grid
  copes with more than 351 entries, and how online play reacts have not been
  verified in-game. Assume added players are offline-only.
- Importing a roster file does not create players. A file that names an added
  player who is no longer in the roster reports them as unmatched rather than
  adding them back.
- Audio replacements are re-encoded to Ogg Vorbis, so a clip that has been
  replaced and exported again is a generation lossier than the original. Export
  from the untouched clip (`Export WAV` always uses the true original) if you
  want to start over.
- Language tags are your own labels for filtering. The game ships one commentary
  track, so tagging does not switch anything in-game — it is there to keep a
  multi-language replacement set organised.
- Playback and the language dropdown cover clips only. Sound cues, classes and
  mixes are not listed, because they contain no audio of their own.
- Normal maps (`_N`, BC5) store only X and Y. Exports show the two stored
  channels; imports use the red and green channels of your image.
- Only static meshes can be replaced. Skeletal meshes — every player, every
  member of the crowd — can be viewed and exported but not imported over from a
  file: their
  vertices carry skin weights against a specific bone list that a model file
  cannot supply.
- A cloth-simulated surface is stored twice: the copy the simulation drives,
  and an unsimulated twin the engine turns off. Every player outfit is built
  this way. Only the live copy is drawn and exported — the twin would land in
  Blender as a second jersey sitting exactly inside the first.
- A replaced mesh keeps the collision shape of the mesh it replaced, and loses
  any extra LODs and its lightmap UVs. The import reports each of these when it
  applies.
- The viewport shows the base colour texture of the first material slot. A mesh
  whose material this app cannot follow — an effect, a shader with no diffuse
  parameter — is drawn untextured rather than not drawn.
- Meshes are drawn in their reference pose. There is no animation playback.
- Applying a slider set writes the same values into all three difficulty
  configs, so the Easy/Normal/Hard buttons on the Customize Match screen stop
  making a difference. That is the point of a slider system — it overrides the
  preset — but it does mean **Restore Stock** is how you get the three
  difficulties back, not the in-game button.
- The CPU sliders only reach the computer opponent. Your own player's ratings
  live in the roster, not here; the Movement, Reach, Ball Physics, Shot Meter
  and Crazy Event categories are global and change both sides at once.
- Each slider's minimum and maximum are this app's judgement, not the game's.
  UE4 records no range for these properties, so the limits are set wide enough
  to be useful and narrow enough to stay sane. The shipped value is always
  inside its range, and Restore Stock always works.
- `Level` is the one CPU property left uneditable: it identifies which config a
  file is rather than describing how the CPU plays, and rewriting it would make
  two configs claim to be the same difficulty.
- Mods were verified structurally — the override pak parses, resolves ahead of
  the shipped paks, and reads back with exactly the intended texture data,
  attribute values, mesh geometry and slider values. Behaviour inside a running
  game was not tested here. That goes double for replaced meshes, where the
  engine is stricter about geometry than it is about pixels, and it is worth
  keeping in mind for the two physics sliders (`AirControl`, `GravityScale`)
  that the game ships at zero.
- This title had online multiplayer. Client-side texture swaps do not normally
  affect gameplay, but the publisher's terms may still treat a modified client
  as a violation. Use mods offline if that matters to you.
