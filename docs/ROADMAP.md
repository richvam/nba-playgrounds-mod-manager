# Roadmap — Campaign editor, camera presets, team editor

*Written 2026-09-02 against v1.4 build 289 (UE 4.14.3) and the mod manager at
commit `425e6bd`. Everything below was checked by decoding the shipped paks
with the project's own `upak` / `upackage` / `roster.walk_properties`; nothing
has been verified in a running game yet, and each section says what the first
in-game test should be.*

## The one finding that shapes all three features

The game keeps far more in data than the slider work assumed. Two containers
hold almost everything the next features need, and the manager already reads
and rewrites both:

| Container | What it turned out to hold | Already touched by |
|---|---|---|
| `NBDefaultContent.uasset` — CDO `Default__NBDefaultContent_C`, 237 tagged properties | The whole tournament mode (`TournamentsInformation`), pack rewards, XP economy, the `Teams` and `Arenas` registries, loading tips, store items | `rosteradd.py` (rewrites `Characters`), `sliders.py` (shot meter, Crazy Events), `savegame.py` (XP thresholds) |
| `NBAPlaygrounds/Config/DefaultGame.ini` — inside `…WindowsNoEditor_P.pak` | Match rules (`RoundTime`, `ShotClock`, `MatchMaxScore`), the gameplay camera (`NBSideCamera`, 26 keys), 94 `NBCharacter` keys, 49 `NBBall` keys, 23 `NBBasket` keys, and a commented-out "NBA JAM camera" the developers left behind | Nothing yet — the manager has never shipped a config file |

The consequence: the Campaign tab is a UI over one package the tool already
round-trips byte-for-byte, and camera presets are a text file. Neither needs
new format research. The one parsing detail that was missing is small: in 4.14
an array of structs carries an inner `StructProperty` tag (name, type, size,
index, struct name, 16-byte guid, has-guid byte) between the element count and
the first element. `walk_properties` handles the elements once you skip it.

---

## 1. Campaign tab

### What the data says

`TournamentsInformation` is 13 structs, one per tournament, in play order.
Each holds a `UID` (`T001`–`T013`), the `Tournament` enum, the `Arena` import,
the Crazy Event it unlocks, four sets of unlock texts, and `RoundsInfo` — four
round structs:

```
Round                 ETournamentRoundsEnum   8th / 4th / Semi / Final
RoundAILevel          EAILevel                AIL_T1 … AIL_T13_Final (39 values → the 52 AIConfig_T* assets)
RoundRarity           EPlayerRarity           Common / Rare / Epic / Legendary
MatchDuration         EMatchTimeConfigs       MTC_3Mins or MTC_5Mins — nothing else exists
Ball                  EBallsEnum              only "Ball" exists
ChallengeType         ETournamentChallengeTypesEnum   16 kinds (below)
ChallengeValue        int
ChallengeDescription  Text                    "Score 2 THREE-POINTERS in one game."
Opponents             2 × { CharacterParamsClass → <NNN>_<Name>_C import }
Unlocked / Played / ChallengeDone             bool defaults; live state is in the save
```

Challenge kinds: AlleyOops, AwesomeDunks, AwesomeDunksShortChar, Blocks,
BlocksOfDunkOrAlleyoop, ConsecutiveAwesomeDunks, ConsecutiveFieldScores,
ConsecutiveTriples, CrazyEvents, FieldPoints, Scores, ScoresFromOwnField,
Steals, Triples, WinWithMaxTriples, WinWithScoreAdvantage.

The shipped bracket, for reference: T001 New York opens with Billups & Grant
Hill on `AIL_T1` for 3 minutes with a "score 2 threes" challenge and ends with
a 5-minute final against Carmelo & Derrick Rose; T006 Las Vegas onward is all
Legendary-rarity rounds; T013 Miami's final is Bird & McHale, "score 50". Every
8th/4th/Semi is 3 minutes and every Final is 5. The full decode is in the
project doc `campaign-data-findings.md`.

### Scope agreed for v1: opponents, and round rules & challenges

| Edit | Mechanism | Effort |
|---|---|---|
| Swap either opponent in any round | Change the `CharacterParamsClass` import index. If the player is not already among the package's 1,035 imports, add an import pair (`<Name>_C` class + its package) — the same thing `rosteradd.build_roster_list` does for `Characters`. Added players work too. | Low |
| AI level, rarity, match length, challenge type, challenge value | Fixed-width byte/int writes in place; no resize | Trivial |
| Challenge description and the four unlock-text sets | `TextProperty` resize; `upackage` repairs offsets exactly as it does for roster trivia | Low |
| Crazy Event unlocked by a tournament | One byte enum (`CE_Dunk/Fire/Speed/Stars/Time/Triple`, `COUNT` = none) | Trivial |

Deferred (not in v1 but the data supports them): pack rewards per tournament
(`CardsPacksConfigTournament`), XP payouts (24 `Experience*` ints), arena per
tournament (any of the 13 arena imports), reordering tournaments.

### Built 2026-09-01

`nbapg/campaign.py` and `tests/test_campaign.py` are in: the array decodes,
rebuilds byte-equal, and takes opponent swaps, all six round enums, the
challenge value, a resizing challenge description and the Crazy Event. Enum
literals are checked against the package's own name table, so a value the exe
does not define cannot be written. The manager holds the edits (not the built
bytes) in `mods/campaign.json` and exposes `campaign()`, `shipped_campaign()`,
`apply_campaign()` and `restore_campaign()`. `ui/campaign.py` is the tab -
tournaments, rounds, the round editor, restore per tournament or whole, and
bracket files - with `tests/test_ui_campaign.py` driving it against the real
install. Still to do: the deferred items below, and an in-game test of a
played round.

Found while wiring it up: **three features write `NBDefaultContent` and each
built from the shipped original**, so applying a Crazy Events or shot-meter
slider silently dropped every added player from the roster, and a campaign edit
would have been a third way to lose the other two. `ModManager` now has one
`_rebuild_default_content()` that layers roster list, sliders and campaign in
order; `test_campaign` covers all three at once.

### Proposed shape

`nbapg/campaign.py` — `read_campaign(data) -> list[Tournament]`,
`apply_campaign(original, tournaments) -> bytes`. Like the roster list, the
array is always rebuilt from the *shipped* `NBDefaultContent` so campaign
edits, added players, and slider edits to the same package compose instead of
stacking. `modmanager` already treats `NBDefaultContent` as a single override
that several features contribute to; campaign edits become one more
contributor.

`ui/campaign.py` — left: 13 tournaments; middle: the 4 rounds; right: the
round editor with two opponent pickers (search across the roster, same widget
as *Copy from player…*), dropdowns for AI level / rarity / length / challenge
type, a number for the target, and the description text. A "Mod" tick per
tournament, *Restore this tournament*, *Restore all*, and JSON export/import of
the whole bracket so a community-night bracket can be shared.

### Risks and the first in-game tests

- **`ETournamentsEnum` is a 13-value C++ enum.** A 14th tournament is out of
  scope for a data mod; the map screen and progress save almost certainly
  index the enum. Reordering the array is *probably* safe because each entry
  carries its own enum value, but that is the first thing to test.
- **Tournament progress lives in the save.** Editing opponents in a tournament
  the player has already beaten will not un-beat it; that is fine, and the
  save side was deliberately left out of scope.
- **Two opponents is an assumption the gameplay code makes**, not just the
  data. Do not expose the array length.
- **Unlock text arrays are 3 entries each** — probably one per platform or
  per language fallback. Edit all three together until a test says otherwise.
- First test: swap T001's 8th-round opponents to two obviously different
  players, change the challenge to "Perform 1 BLOCK", and play the round.
  Second test: change T001 round 1 to `MTC_5Mins`. Third: reorder T001 and
  T002 and see which arena the map opens.

---

## 2. Camera presets — Broadcast, Arcade, and a 2K-style Drive

### What the data says

The match camera is `NBSideCamera`, configured entirely from
`[/Script/NBAPlaygrounds.NBSideCamera]` in `DefaultGame.ini`:

```
FieldOfView=30
bEnableCameraLag=True   CameraLagSpeed=8   CameraLagMaxDistance=500   CameraLagSideOffset=2
DistanceToTarget=2000
Rotation=(X=-9,Y=-90,Z=0)          ; pitch -9°, yaw -90° = looking across the court from the sideline
FixedHeight=300   HeightOffset=190   SideTeamOffset=335
BoundsMin=(X=-850,Y=-1100)   BoundsMax=(X=850,Y=1100)
VOffsetPlaygroundRange=(X=-300,Y=300)   VOffsetCameraRange=(X=110,Y=215)
UseLimits=False   OwnSideMinSoftX=0.2  OwnSideMaxSoftX=0.33  OtherSideMinSoftX=0.33  OtherSideMaxSoftX=0.66
HardLimitWidth=0.15   XSpeed=6000   OtherSideX=550
StopAndYawMinMaxDistance=(X=200.0,Y=2000.0)   MaxYaw=10.0   MaxYawSpeed=5.0
MoveDotRequiredToUpdateCameraTrans=0.95
```

Directly under it, commented out, is the developers' own alternative labelled
**"Settings for NBA JAM camera"**: `FieldOfView=35`, `Rotation=(X=-14,…)`,
`HeightOffset=164`, `SideTeamOffset=100`, tighter bounds. That is a shipped,
tuned second preset for free. The three-point contest uses a separate static
class (`NBCameraThreePoint`: `StaticLocation`, `StaticRotation`, `FieldOfView=50`).

### Built 2026-09-01

`ui/camera.py` is the Camera page, on the Gameplay tab beside the sliders,
with `tests/test_ui_camera.py` driving it. Broadcast and Arcade are in and
work; Drive has now been seen in game (2026-09-05) and retuned from the
footage - see "About Drive" below. Every key is
editable, drawn from the shape of the shipped value (number, vector, bool)
rather than from invented per-key ranges. Only keys that differ from the
shipped camera are written, and applying the shipped camera clears the
override entirely. Not done: the rules sliders (`RoundTime`, `ShotClock`,
`MatchMaxScore`), which the same `gameconfig` machinery now unblocks.

### The presets

| Preset | Idea | Starting values |
|---|---|---|
| **Broadcast** (stock) | The shipped sideline camera | as above |
| **Arcade / NBA JAM** | Lower, wider, closer — the devs' own commented block | FOV 35, pitch −14, HeightOffset 164, SideTeamOffset 100, bounds ±750/±1000 |
| **Drive (2K-style)** | High behind one baseline, looking down the floor at the far basket and tracking the ball | Yaw 180, FOV 55, pitch −30, `DistanceToTarget` 1900, double height, side offsets zeroed — *seen in game, see below* |
| **Custom** | Every key exposed as a slider, saved as a named preset | — |

**About Drive.** Step 1 was done on 2026-09-05: a yaw of 180 *does* give a
usable behind-the-play view. The camera sits behind one baseline and tracks the
ball the length of the floor. It does **not** flip ends - `Rotation` is a fixed
value, so the camera always faces the same hoop - which is the one part of a 2K
camera it cannot copy. Everything else is tuning, and the first pass had two
faults, both the same mistake in different keys:

* **The near basket in the middle of the shot.** `DistanceToTarget=2600` parked
  the camera behind the baseline and outside the arena (the court's tree is in
  frame), with the near backboard and stanchion between the camera and the
  play. Fixed by pulling the distance in to 1900, roughly doubling the height
  (`FixedHeight` 620, `HeightOffset` 700) and steepening the pitch to -30, which
  drops the near hoop to the bottom edge, and by capping `BoundsMax` so the
  camera cannot drift back out of the arena again.

* **Zooming in on a change of possession.** `SideTeamOffset`, `OtherSideX` and
  `CameraLagSideOffset` move the camera along the court's long axis when the
  ball changes ends. From the sideline that is a lateral pan; from down the
  floor it is a dolly straight at the play, so after a made basket the camera
  crowded the hoop and the far end went off screen. All three are zeroed, and
  `UseLimits` stays `False` because the `OwnSide`/`OtherSide` soft limits move
  the camera on the same axis.

A third fault, measured off a second clip on the same day: the camera lag is
wound the wrong way for this framing. With the ball at the far end the far
backboard is 52px wide in open play and 101px after a basket - the camera
closes to about half its distance, roughly 1300 units. The two possession
offsets are 885 of that; the remaining ~400 is `CameraLagMaxDistance=500`,
which lets the camera trail the target and then reel it back in. Sideways that
is a soft pan; head-on it is a zoom pump. So the leash is shortened to 150,
`CameraLagSpeed` raised to 12 and `XSpeed` to 9000, so the camera keeps up
rather than falling behind and rushing in.

A wider `FieldOfView` (55) is what puts the other end of the floor back on
screen, and a smaller `VOffsetCameraRange` takes out a vertical bob that is far
more obvious head-on than from the sideline.

**`BoundsMin`/`BoundsMax`/`XSpeed`: tried, reverted, leave them alone.** The
first tuned build reached the game on 2026-09-05 at 10:11 and the framing was
right - the near hoop and the overhanging tree were both out of shot and the
whole offensive half was visible, which is the reference framing. But on the
first made three the camera left the court and finished buried in the concrete,
the entire frame grey. The cause was this round's own change: widening the
bounds to +/-2600 and raising `XSpeed` to 9000, meant to stop the camera being
clamped into the play. Whatever else those bounds are, they are the volume that
keeps the camera inside the arena, and a fast down-court camera is exactly the
case that needs it. Both are back at the shipped values and a test asserts
Drive never writes them.
Step 3 - "report Drive as not possible from data" - is off the table; the
remaining work is per-court tuning, since the arenas differ in length.

**The tip-off dock, 2026-09-05.** With the framing fixed, a match opens with the
camera jammed against the far hoop - close enough to read spectators' faces -
easing back to its proper distance over about six seconds and resolving just as
the tip-off ends. The pull-back is smooth and monotonic, so it is the follow
logic reeling in a bad start pose rather than a cut, and the basket's screen
position moves as it goes, so the camera is travelling rather than just widening
its field of view.

`UseLimits` was the first guess and it is wrong: tried both ways in game, both
still dock. Off framed better on other counts, so Drive leaves it shipped. The
A/B was still worth running, because what it bought was an **elimination**. The
dock has survived every key this preset has ever touched, across five builds, so
the cause has to be one Drive has always left at the shipped value:

```
bEnableCameraLag  BoundsMin  BoundsMax  VOffsetPlaygroundRange
OwnSideMinSoftX  OwnSideMaxSoftX  OtherSideMinSoftX  OtherSideMaxSoftX
HardLimitWidth  XSpeed  StopAndYawMinMaxDistance  MaxYaw  MaxYawSpeed
MoveDotRequiredToUpdateCameraTrans
```

Of those, exactly one gates whether the camera updates its transform *at all*:
`MoveDotRequiredToUpdateCameraTrans`, shipped at **0.95** - a dot product inside
18 degrees of perfect alignment. Nobody is running before a tip-off, so the test
never passes, the transform is never updated, and the camera holds whatever pose
it was initialised with until the players break and the dot finally clears. That
is the observed timing exactly. It also explains why the shipped camera never
shows the fault: a stale transform seen from the sideline still frames the whole
court, whereas head-on a stale transform is a stale *distance*, which reads as a
zoom. Drive now sets it to 0.1.

If that is not it either, the next candidate is `StopAndYawMinMaxDistance=(X=200,
Y=2000)` - a distance range whose minimum of 200 is about where the camera docks.
`tools/camera_try.py` takes arbitrary `Key=Value` overrides now, so either can be
swept without touching the presets.

**Can it flip on a change of possession? No - settled 2026-09-05 from the
binary.** `ANBSideCamera` is a native class, so its whole config surface is its
reflected property list, which is in the shipping exe's name table as UTF-16
around `0x2089c68`-`0x208a408`:

```
CameraBoom  Camera  FieldOfView  bEnableCameraLag  CameraLagSpeed
CameraLagMaxDistance  DistanceToTarget  Rotation  FixedHeight  HeightOffset
SideTeamOffset  CameraLagSideOffset  UseLimits  DrawLimits  IsLeft
OwnSideMinSoftX  OwnSideMaxSoftX  OtherSideMinSoftX  OtherSideMaxSoftX
HardLimitWidth  LimitInterpolationSpeed  XSpeed  OtherSideX  BoundsMin
BoundsMax  VOffsetPlaygroundRange  VOffsetCameraRange
StopAndYawMinMaxDistance  MaxYaw  MaxYawSpeed
MoveDotRequiredToUpdateCameraTrans  InitYaw  CurrentMinLimit  CurrentMaxLimit
TargetBall  MyGameState  LocalPC
```

There is no property that rotates the camera by possession. `Rotation` is one
static value; the only dynamic rotation in the class is the `MaxYaw` swivel.
The camera *does* know which end play is at - that is `IsLeft`, and it is why
`SideTeamOffset`, `OtherSideX` and the `OwnSide`/`OtherSide` soft limits exist -
but it spends that knowledge on **position only**, never on rotation. A flip
would have to come from C++.

Three properties in that list are new, and none of them is in the shipped
config block:

| Property | Why it is interesting |
|---|---|
| `DrawLimits` | a debug bool sitting directly beside `UseLimits`; if it is honoured it draws the limit volume in game, which would finally settle what `BoundsMin`/`BoundsMax` clamp |
| `LimitInterpolationSpeed` | how fast the camera slides between the soft limits - another candidate for the lurch on a change of possession |
| `InitYaw` | the camera's starting yaw |

Whether any is a `UPROPERTY(config)`, and so reachable from an INI at all, the
name table does not say. `tools/camera_try.py` writes them so it can be tried:
`camera_try.py drive --draw-limits`, and `camera_try.py yaw 90` for the `MaxYaw`
experiment - a wide `MaxYaw` is the closest the class comes to a camera that
turns to follow the ball.

That tool also exists because three sessions of footage in a row came back
showing the *old* camera: "Apply to Game" writes what the running app's
`gameconfig` module holds, so editing the presets and applying without
restarting the Mod Manager writes the previous values. The tool imports fresh
each run and prints back what it wrote.

### How to ship a config change

Two options; the roadmap recommends A for v1 with B as the developer loop.

> **Tested 2026-09-01: option A does not work.** The spike
> (`tools/config_spike.py`, `nbapg/gameconfig.py`) shipped `FieldOfView=60` as
> a `NBAPlaygrounds/Config/DefaultGame.ini` entry in the override pak; the
> in-game camera was unchanged. A cooked build reads `Default*.ini` before, or
> otherwise independently of, the mod pak, so **anything INI-based must go
> through option B** - the user `Game.ini` layer. That applies to the camera
> presets and to the rules sliders alike. The editor, the mod kind and the
> round-trip test all stand; only the delivery step changes.
>
> **Tested 2026-09-01: option B works.** The same `FieldOfView=60`, written as a
> `[/Script/NBAPlaygrounds.NBSideCamera]` section in the user `Game.ini`, gave a
> visibly wider camera in game. So the user config layer is the delivery route
> for everything INI-backed - the camera presets and the rules sliders both -
> and it needs no pak rebuild: `write_user_camera` merges only the keys being
> changed, `clear_user_camera` takes the section back out. The open question is
> the one the roadmap already flagged: mods now live in two places, which
> "why did my mod stop applying" recovery has to know about.

**A — override `DefaultGame.ini` in the mod pak.** Read the shipped file from
`…_P.pak`, replace the `[NBSideCamera]` block, write the whole file into
`…_ZZZModManager_P.pak` under the same path. This is the model every other
feature uses, restores the same way, and stays inside the "never modify the
shipped paks" rule. Cooked UE4 builds read `Default*.ini` from the pak, so an
override pak should win; **this is the single thing to verify first**, because
if the engine reads config before mounting `_P` paks, option A silently does
nothing.

**B — user config layer.** UE4 also reads
`%LOCALAPPDATA%\NBAPlaygrounds\Saved\Config\WindowsNoEditor\Game.ini`, which
*merges* over `DefaultGame.ini`: write only the keys you change, no pak
rebuild, restore by deleting the file. It is the faster loop for tuning
presets by hand (edit, relaunch, look) and a good fallback if A fails. It is a
file in the player's own Saved folder, like the save-game edits — not a
shipped file — so it is within the ground rules, but it is also a second place
mods can live, which complicates "why did my mod stop applying" recovery.

`nbapg/gameconfig.py` — a small INI section reader/writer that preserves
comments and key order (the shipped file has both and `configparser` would
destroy them), plus `read_camera()`, `apply_camera(preset)`, and the built-in
presets. UI: a "Camera" category on the existing Gameplay tab rather than a
new tab — the preset dropdown, Load/Apply/Restore and Save Set/Load Set already
exist there.

---

## 3. Team editor

### What the data says

A team blueprint's CDO is small — `Name` (Text), `Icon`, `BigIcon`,
`SelectedIcon`, `CollectionIcon`, `CollectionSelectedIcon`,
`CollectionStatsIcon` (soft texture paths). There is **no roster list on the
team**: membership is the two team imports on each *player* asset, which the
roster editor already rewrites. The registry is `NBDefaultContent.Teams`, 32
entries: the 30 NBA franchises plus `SeattleSuperSonics_C` and
`ThePlaygrounders_C`; `EmptyTeam` and `EmptyOldTeam` are separate properties.
Arenas are a parallel registry (`Arenas`, 13 entries; each arena carries
`ArenaName`, `MapLevel`, `CardIcon`, `UnlockedByTournament`).

### Scope

| Feature | Mechanism | Effort |
|---|---|---|
| Rename a team | `Name` TextProperty in the team blueprint — same code path as player trivia | Low |
| Change logos / cards | Textures already editable on the Textures tab; the editor should just deep-link to the six icon textures | Trivial |
| Move players between teams in bulk | Filter roster by team → *Apply to all… → Team* ; today this is per-player only | Low |
| A real custom team | Clone a team blueprint the way `rosteradd.clone_player` clones a player (rename package, set `Name` and the six icon paths), append its import to `Teams`, then assign players to it. Cloning a logo set into the Textures tab's **Added Players**-style category is the same material/texture clone the appearance code already does | Medium |
| Team-level "apply to all" | Boost a whole team's gameplay ratings — already possible via filter + apply-to-all; expose it as one button on the team | Trivial |

### Risks

- A 33rd entry in `Teams` has the same unknowns as a 352nd player: the team
  selection grid, and anywhere a team index is saved. Test in the Customize
  Match team picker before building the UI.
- `TeamDefault` and `EmptyTeam` exist for a reason — check whether the game
  uses `EmptyTeam` as a sentinel (e.g. "free agent") before repurposing it.

---

## Found along the way — worth a line each

- **Match rules are INI keys**: `RoundTime=300`, `ShotClock=12`,
  `MatchMaxScore=99`, `NearPointValue=2`, `FarPointValue=3`. A "Rules" slider
  category (quarter length, shot clock, win score, 2s/3s worth) drops out of
  the same `gameconfig.py` the camera needs.
- **Ball, basket and character physics** — 49 + 23 + 94 INI keys — overlap
  the slider tab's Ball Physics / Reach categories but reach further
  (rim restitution ranges, dunk min/max distance, alley-oop fly time). The
  existing `.uasset` sliders should stay the source of truth where both exist;
  the INI keys extend them.
- **XP economy and pack odds** (`Experience*`, `CardsPacksConfigLevel`,
  `SilverCardsPackPrice=250`, `GoldCardsPackPrice=1000`) are plain ints/floats
  in `NBDefaultContent` — a "Progression" slider category costs an afternoon.
- **`LoadingTips` (30 Text entries)** — trivial to edit; fun for a community
  night build.
- **The exe reads `ETournamentsEnum`, `EAILevel` and friends by value**, so
  every enum edit should be validated against the name table
  (`EAILevel::AIL_T7_Semi` and so on) rather than typed freely.

## Suggested order

1. **Config delivery spike** (half a day): override `DefaultGame.ini` with
   `FieldOfView=60` in the mod pak; launch; confirm the camera changed. This
   unblocks camera presets *and* rules sliders, and tells us whether option A
   works at all.
2. **Camera presets** — Broadcast and Arcade are certain; Drive is the
   experiment, budget one evening and be willing to drop it.
3. **`campaign.py` + tests** — parse, rebuild unchanged, byte-equal; then the
   opponent swap and the round-rule edits; then the tab.
4. **Team editor** — rename + bulk move first (all existing code paths),
   custom team last.

## Verification standard

Same as the rest of the project: every new writer gets a round-trip test that
rebuilds the shipped asset unchanged and asserts byte equality
(`NBDefaultContent` already has this via `test_rosteradd`; the INI writer
needs one against the shipped `DefaultGame.ini`), plus a "read back through
the written pak" test. In-game behaviour stays listed under *Notes and limits*
until someone has actually seen it.

---

## PG2 head meshes (transplant since 2026-11-12; the reshape loaded in game)

The PG2 Import tab gives an imported player **his own head package** at
`Players/<file>/<file>_Head`, stored as a mesh companion of the player.
"Experimental: port head mesh" is on by default for players with a PG2 head.
`ModManager.port_pg2_head_mesh(method=...)` builds it two ways:

- **"transplant" (default, `pg2port.transplant_head`).** PG2's own skin
  triangles - exact shape, closed lids, PG2's mouth - in the donor head's
  package. UVs: each PG2 triangle takes the donor UV at its closest donor
  point; a triangle that straddles a donor UV seam keeps the side most of its
  corners chose and its odd corner is re-projected on that side (vertex split
  there); then each UV chart is re-solved as a cotangent-harmonic map pinned
  at its border with a weak pull toward the closest-point UVs, which removes
  most folds (3.5% of triangles left, slivers at island borders and inside the
  mouth). Every UV stays inside the donor's head islands, so the body's islands
  on the shared sheet are untouched. The head region of the sheet is then
  baked from PG2's maps through those UVs (`bake_transplant`; normal-map
  texels rotated from PG2's tangent frame to the new one), so texture and
  geometry agree. Neck: PG2's head runs ~18 cm lower; it is cut at the plane
  of the donor's neck ring and the cut loop moved onto that ring (up to 2.6 cm
  for Jordan, faded out over 6 cm); all 24 donor ring vertices are reproduced
  bit-exactly (position, packed normal, influences), PG2's 10 extra ring
  vertices lie on the ring's edges. Weights: the nearest donor skin vertex's.
  Eyeballs and teeth/tongue: the donor's own shells (their UVs point into the
  donor's eye texture and skin sheet), moved and scaled into PG2's sockets and
  mouth. `_Mars` AO is set flat at the donor's head mean, because PG2's AO is
  already in the synthesised colour; writing it to `_Mars` too gave the dark
  eye sockets seen in game.
- **"morph" (fallback, `pg2port.morph_head`).** The donor's topology pulled
  onto the PG2 surface by closest point. In game (2026-11-11) it loaded fine
  but looked wrong: closest point does not match features, so the eyelids
  were pulled open around bulging eyeballs, the mouth gaped over the teeth,
  and the face did not read as Jordan.

Measured for Jordan on Biyombo's head (scratchpad compare_v2.png): the
transplant's skin is within 0.012 cm (mean) of PG2's skin, and PG2's head above
the neck is covered to 0.021 cm mean, 2.2 cm max (the neck blend); the morph
left 0.29 cm mean / 1.2 cm p95 / 2.7 cm max, concentrated at lids and lips.

**What is proven (tests/test_pg2.py).**

- `nbapg/skelmesh.py` reads every field of a cooked 4.14 SkeletalMesh export
  (sections, index buffer, active/required bones, import map, GPU skin vertex
  buffer, optional colour buffer, adjacency, tail) and writes it back **byte for
  byte on all 297 shipped heads**. Layout notes are in its docstring; two
  details: `Size` is cooked as 0, and the colour buffer is present only when
  `bHasVertexColors` (strip(2), stride, count, raw - no bulk header).
- `pg2.read_skeletal_lod0` now parses 4.20 `FSkeletalMeshLODRenderData`
  forward from the reference skeleton (sections with bone maps, skin weight
  buffer, signed packed normals), validated on 398 of 404 PG2 heads; the
  other six fall back to the old header-search reader (geometry only).
- PG2 and PG1 use the *same* `Body_Type_01_Skeleton`: identical 85 bones in
  the same order and the same reference pose. No bone remapping is needed and
  PG2 heads have no eye bones. PG2 heads also ship the same eye (2 x 192 tris)
  and teeth/tongue shells (104 / 498 / 510 tris) as PG1's.
- The reshaped head parses back with the donor's vertex/triangle counts, bone
  indices inside each section's bone map, unchanged weights / UVs / indices,
  the neck loop exactly in place, bounds covering the new shape, and the
  renamed package still importing the donor's material (not a clone).

**Why the texture-sheet constraint shapes the transplant.** Writing PG2's vertices,
triangles, UVs and weights into the package works too
(`skelmesh.replace_lod0`; tested: writes, parses back, re-serialises, bones
valid) but is not wired in, because of the texture sheet: a PG1 head's skin
material is *also the body's* (`SkinMaterialInstanceAP` is set to it), and its
`_D` sheet holds the body's UV islands next to the head's. PG2 UVs would land
on top of the body's islands, and the donor player's own head (which keeps
using the same sheet with PG1 UVs) would show garbage. Fixing that needs a
private material (cloned materials crash PG1) or a UV repack into free sheet
space (there is not enough). The transplant therefore keeps PG2's geometry
but moves its UVs into the donor's head islands (above). Writing PG2's own
topology this way loaded in game for the morph's package layout; the
transplant changes vertex and index counts, so check it in game too.

**Still shared.** The face textures are repainted in place, so the donor
head's owner (e.g. Biyombo for Jordan) shows the new face on his own shape.
With the transplant the face is laid out for the PG2 head's UVs, which only
roughly follow the donor's features, so on the donor's own head it looks
more off than it did with the morph.

**First in-game checks.** (1) The added player loads into a match and his head
is not invisible / exploded (bad vertex buffer). (2) No crash when the donor
head's owner and the new player are on court together. (3) The neck seam and
lighting at the collar. If (1) fails, write the donor head unchanged under
the new path (`appearance._rename_self` only, no vertex rewrite) to separate
"renamed head package" from "rewritten vertices".

---

## Feature workshop — 2026-11-12 (draft for discussion)

*Planning only; nothing here is built. Written from the code and docs at
`93949a6` without access to the game files, so anything marked **data check**
has to be confirmed against the paks or the save before it is scoped, and
anything marked **in-game** needs to be seen running. The audience is a public
community, so sharing, safety and ease of install weigh more than they did
when the tool had one user.*

### Where the tool stands

The manager can already change almost every kind of content: textures, audio,
static meshes, 351 players plus added and PG2-imported ones, 178 gameplay
sliders, the 13-tournament bracket, the match camera and player XP. What it
lacks is mostly around those editors rather than inside them:

- **Nothing bundles a set of mods.** Roster, sliders, bracket and camera each
  export their own file; textures and audio export none. A community member
  cannot hand another one "my mod".
- **Mods live in three places** (the override pak, the user `Game.ini`, the
  save) with three separate restores and no single view of what is active.
- **Running it needs Python.** The README describes a PyInstaller build but no
  release ships one.
- **PG2 import works in game** (Michael Jordan with his own transplanted head,
  face and Bulls #23 jersey, confirmed 2026-11-12), but several other finished
  features are unverified in game, and two known gaps block added players from
  being usable by a stranger: unlocking, and card art.

### A. Sharing and tool quality of life

| # | Feature | What the user gets | Builds on | Unknowns |
|---|---|---|---|---|
| A1 | **Mod packs** — one `.pgmod` file (a zip with a manifest) — *built 2026-11-12 (`nbapg/modpack.py`, Home tab); PG2 players replay from the receiver's PG2* | Export everything active, or a chosen subset, as one file; someone else installs it with one click and sees what it will change first | The existing roster / slider / bracket / camera files; the stored import sources for textures, audio and models | **Decided 2026-11-12 (final): packs may carry replacement audio, repainted textures and replacement models** - the author's imported source files, never files extracted unchanged from the game. Added players travel as a *recipe* (donor, parts, edits) and are rebuilt on the receiving PC. PG2 imports can only be replayed where PG2 is installed |
| A2 | **Profiles** — *built 2026-11-12: dropdown in the Save bar, optional per-profile save, refuses to drop a played added player* | Named mod setups ("Stock+", "Community night", "2026 roster") switched from a dropdown; the pak, `Game.ini` section and optionally the save follow | The mod store is already one folder with one list; a profile is a folder per setup and a rebuild | Disk use for profiles with many own-art players (~15 MB each) |
| A3 | **Home tab** — *built 2026-11-12; Restore everything keeps added players (save-UID crash)* | One screen: what is active in the pak, in `Game.ini` and in the save; a health check; **Restore everything**; **Play** (launches through Steam); a warning when the game is running, since applies are read only at startup | `summary()`, `verify_mod_pak()`, the launch-time repair | None |
| A4 | **Release builds** — *built 2026-11-12: `.github/workflows/release.yml` on `v*` tags, one-folder zip; update notice on Home* | A downloadable `.exe` per version built by CI, and an in-app "new version available" notice | The PyInstaller recipe in the README | Antivirus false positives on one-file PyInstaller builds; a one-folder build may be the safer default |
| A5 | **One edit model: stage, Save, undo** | Superseded by section E below | — | — |
| A6 | **Pack conflict report** — *built 2026-11-12: per-item diff with Keep mine / Use pack's / Merge* | Installing a pack over existing mods shows which players, textures or sliders both touch, and lets the user pick | A1 | None |

A1 is the feature the audience answer points at most directly, and A2, A5 and
A6 fall out of the same manifest. Recommended first.

### B. Rosters and teams

| # | Feature | What the user gets | Builds on | Unknowns |
|---|---|---|---|---|
| B1 | **Unlock added players** — *built 2026-11-12 (`SaveFile.unlock_character`, Roster tab button); the game itself already appends added players on a save with the roster DLC* | An added or imported player is playable straight away, with an **Unlock all players** button beside it | `savegame.py` already parses `UnlockedCharacters`; today it only patches XP in place | Appending a struct resizes the save, and the save carries a checksum the tool does not recompute — **in-game**, first test of the session |
| B2 | **Team editor, part 1** — *built 2026-11-12 (Teams tab). In game the team Name text is never shown: menus, cards, loading, HUD and results use logo images only; a visible rename means repainting logos, now one click (Repaint logos), seen working in game* | Rename a team; move a filtered set of players to a team in one step; boost a whole team | Roadmap section 3; all existing code paths | None |
| B3 | **Custom team** — *tried 2026-11-12, blocked in game: a cloned team blueprint with its own six logos, appended to `NBDefaultContent`'s `Teams` array (32 class refs), loads and players can be moved onto it, but the Exhibition picker shows the 33rd entry as a blank NBA tile that cannot be selected and the grid's last page breaks, so its players vanish from play. The picker widget has fixed slots; going further means editing that UI blueprint. Code not kept* | A 33rd team with its own name and logos, assignable to players | `rosteradd.clone_player`-style clone of a team blueprint | Team picker grid and saved team indexes — **in-game** |
| B4 | **Card art generator** | An added or PG2 player gets his own card, round portrait and nameplate instead of the donor's | `render3d` figure preview, own-art texture clones, the jersey lettering code | Matching the shipped card style closely enough; needs a card template per team (**data check**: how uniform the shipped cards are) |
| B5 | **Batch PG2 import** — *PG2 import switched off 2026-11-14 (`nbapg/features.py`) pending curation: Lue's jersey kept the old 43, skin-tone match picked a white head, card art is the donor's.* *built 2026-11-13 (multi-select + Import all selected); seen in game: after Check Add-ons (Q, main menu) the game unlocks new players itself and PG2 Moses Malone played a match. The app's own save unlock (B1) produced a save the game rejected (licence screen), so it is switched off* | Tick many PG2-only players and import them in one run, with a progress list | `import_pg2_player` | Pak size (each is ~15 MB plus a head); lobby grid beyond 351 entries — **in-game** |
| B6 | **Rating tools** — *built 2026-11-12 (Roster > Rating tools...): sync tables read from the shipped roster, OVR view, seeded randomiser; randomised card seen in game. Inherited (unstored) ratings cannot be synced* | Sync card stats from gameplay ratings (they are independent today and confuse people); a sortable overall-rating view; a seeded roster randomizer | Roster fields, apply-to-all | The formula for a card value from a 0-100 rating; PG2 import already has one direction of it |
| B7 | **Roster update sheets** — *built 2026-11-12: Import roster takes name-based CSV sheets, merged on top of your edits, optional rating sync; example in `docs/`; seen in game. Retirements are not offered (removing a played player crashes the save)* | A community-maintained CSV (trades, retirements, rating changes) applied on top of the shipped roster, as a pack | Existing CSV import | None |
| B8 | **Name callouts for added players** | The announcer says something sensible for a new player | Audio tab | **Data check**: where a player is tied to his narrator clips is not known yet |

### C. Match rules and feel

| # | Feature | What the user gets | Builds on | Unknowns |
|---|---|---|---|---|
| C1 | **Rules page** — *built 2026-11-12 (Gameplay > Rules); presets cover the rules half of C2* | Game length, shot clock, winning score, what a two and a three are worth | `gameconfig.py` and the proven user-`Game.ini` delivery | Whether Customize Match's own time setting overrides `RoundTime` — **in-game** |
| C2 | **Game modes** — *built 2026-11-12 (Gameplay > Modes, `.pgmode` files); time/score modes dropped since Match Options decides those* | One-click bundles of rules, sliders and camera: "First to 21", "Simulation", "Arcade chaos", "Threes count four". Saved and shared like slider sets | C1, slider sets, camera presets | None beyond C1 |
| C3 | **Extended physics** — *built 2026-11-13 (Gameplay > Physics, 30 keys via Game.ini, in packs); seen in game: a raised tip-off height stalled the opening play until the shot clock ran out, so the INI keys do reach the game* | Rim bounce ranges, dunk distance, alley-oop flight time and the other INI keys the sliders do not reach | The 49 `NBBall` / 23 `NBBasket` / 94 `NBCharacter` keys already listed | Where an INI key and a `.uasset` slider overlap, which one wins — **in-game** |
| C4 | **Loading tips editor** — *built 2026-11-12 (Gameplay > Loading tips, `nbapg/tips.py`); seen in game, travels in packs* | Rewrite the 30 loading-screen tips | `NBDefaultContent` text edits | None |
| C5 | **Per-court camera tuning** | Drive preset values per arena | Camera presets | The config is global, so this means applying before a session, not per match |

### D. Campaign and progression

| # | Feature | What the user gets | Builds on | Unknowns |
|---|---|---|---|---|
| D1 | **Campaign extras** — *built 2026-11-13: arena and pack reward per tournament on the Campaign tab (XP payouts are in the D2 sliders). Arena seen in game: map label and the round's court both follow it. Pack reward not checked (needs a tournament won on a real save). 2026-11-26: reorder built as **Swap with...** - two tournaments trade arena and rounds while enum, rewards and save progress stay with the slot; the array itself is never reordered; seen in game: the slot's map label and rounds follow the swap, progress stays* | Arena per tournament, pack rewards per tournament, XP payouts | The deferred list in section 1 | Tournament reorder — **in-game** |
| D2 | **Progression sliders** — *built 2026-11-12 (three Sliders categories); rank thresholds seen working in game; PC has no coin store so pack prices are unconfirmed. 2026-11-26: level-up pack odds (`CardsPacksConfigLevel`, 4 tiers x 12 fields, edited in place) added as a fourth Sliders category; tournament pack odds were already on the Campaign tab (D1)* | XP per action, level thresholds, pack prices and odds | Plain ints and floats in `NBDefaultContent`, same layering as sliders | None |
| D3 | **Bracket generator** — *built 2026-11-12 (Campaign > Generate..., `nbapg/bracket.py`): four themes, seeds, rising difficulty; seen in game* | A themed or random campaign (all legends, one team per tournament, rising difficulty curve) produced as a bracket file | `apply_campaign` and bracket files | None |
| D4 | **Save manager** — *2026-11-13: tournament progress decoded (`Data.Tournaments`: Unlocked/Finished/reward flags, rounds Unlocked/Played/ChallengeDone, all in-tag bools, no resize); reset/complete on the Campaign tab, seen on the in-game map. Named save slots are the profiles' saves (A2). Coins (`GoldCoins`) not edited* | Named save slots, swap between them, reset or complete tournament progress, tied to a profile | Save backups and the save picker | **Data check**: tournament progress and currency fields in the save have not been decoded; checksum as in B1 |
| D5 | **Fresh-start campaign** — *built 2026-11-13: Tournament progress > Fresh start (reset all, lock all but the first, keep cards/XP); seen in game* | Pair a modded bracket with a clean save so the new campaign is playable from round one | D4, A2 | Same as D4 |

### Recommended order

1. **B1 Unlock added players** — smallest piece of work, largest fix for
   anyone who downloads the tool, and its in-game test also settles whether
   the save can be resized at all (which D4 depends on).
2. **C1 Rules page, then C2 Game modes** — delivery is already proven, and
   modes are the most visible "new way to play" for the least code.
3. **A3 Home tab and A4 Release builds** — what a first-time public user
   meets before any editor.
4. **A1 Mod packs**, then A6 and A2 on the same manifest.
5. **B2 Team editor part 1, D2 Progression sliders, C4 Loading tips** — all
   existing code paths.
6. **B4 Card art, B3 Custom team, B5 Batch import, D1, D3, D4** — each waits
   on a data check or an in-game result.

### In-game checks that unblock the most

Ordered so one session answers as many planning questions as possible. The
first four need only what the tool does today.

1. Add a player, start the game: is he selectable, or locked? (B1)
2. Does the character-select grid show a 352nd entry, and scroll? (B5)
3. Play the edited T001 round from section 1's test list. (D1, D3)
4. Does an imported PG2 player's transplanted head load beside its donor's
   owner? (roadmap, PG2 head meshes)
5. Hand-add `RoundTime=60` to the user `Game.ini` under the section it has in
   `DefaultGame.ini`, play a Customize Match game. (C1; needs the section name
   read from the pak first)
6. Once B1 has a build: does the game accept a save with an appended
   `UnlockedCharacters` entry? (B1, D4)

### Round 2 — decisions and additions from the owner, 2026-11-12

The recommended order stands. Three things changed or were added.

**Mod packs carry textures, models and audio** (A1 above). An earlier
audio-only answer was withdrawn the same day.

### E. One edit model: stage, Save, back up, undo

*Built 2026-11-12: staging in `ModManager(staging=True)`, one Save bar with Ctrl+S, a shared Ctrl+Z/Ctrl+Y history (`restorepoints.EditHistory`), Discard, an exit prompt, and restore points at every Save.*

Today each tab commits differently: a texture import rebuilds the pak at once,
the roster writes on **Save changes**, audio queues and then applies, sliders
and the bracket have **Apply to Game**, and only the save file is backed up
before a write. The request is one rule everywhere:

| Rule | Meaning |
|---|---|
| Nothing reaches the game until **Save** | Every tab stages its edits; one Save (Ctrl+S) writes the pak, `Game.ini` and the save file together. An unsaved-changes marker and a prompt on exit |
| Every Save is backed up first — *built 2026-11-12 as restore points (after every write, deduplicated, on the Home tab)* | A snapshot of the mod store, the `Game.ini` section and the save file is taken before writing, kept as a dated restore point with a cap on how many are kept |
| **Ctrl+Z** undoes, **Ctrl+Y** (or **Ctrl+Shift+Z**) redoes | One history across all tabs, for staged edits; each entry names what it did ("Curry: 3PT 9 to 10") |
| Undo past a Save | Stepping back beyond the last Save restages the earlier state and marks it unsaved; Save writes it. Restore points cover everything older |

This builds on what is already there: roster, sliders, bracket and camera
store *edits*, not built bytes, so an undo step is a small record. Textures,
audio and models store imported source files, so their undo step is a pointer
to the previous source. Open design point: Ctrl+Z inside a text box should
still undo typing in that box; the app-wide history applies when focus is
elsewhere or the field has been committed.

This replaces A5, and it should land **before A1 Mod packs**, because a pack
install is then just one large staged edit - previewable, undoable and backed
up for free. Revised order: B1, C1/C2, A3/A4, **E**, A1, then the rest.

### F. Animations

| # | Feature | Status and plan | Unknowns |
|---|---|---|---|
| F1 | **Any star's set on any player** | **Already built**: the Roster tab's Signature animations box copies a whole set per action (dunk, shot, dribble, pass, finger roll, block, alley-oop, rebound) | — |
| F2 | **Pick individual moves** — *built 2026-11-26: Roster > Signature animations > Pick moves... (`animations.list_moves`/`build_set`, `ModManager.set_animation_moves`). Each element is a whole move (montage plus its conditions); only `Disabled` and `Weight` are edited. Finding: `_Default` carries about 45 named signature moves (all eight actions) switched off, and a star's own set mostly switches his on. Seen in game: a resized picked set (77 to 67 dunks) loads and plays a match* | Build a player's set move by move from every montage in the game, rather than taking one star's whole array. The arrays are lists of structs pointing at montages, so this is list editing on the code F1 uses | Per-move fields besides the montage (weights, conditions) - **data check** |
| F3 | **PG2 signature animations (experiment)** | PG1 and PG2 share the same 85-bone skeleton in the same order and pose, which is the hard requirement. Three steps, each a go/no-go: (1) clone a PG1 montage and its animation under a new name and assign it - proves the game loads new animation packages; (2) decode a PG2 animation's compressed tracks to plain keys; (3) write those keys into the PG1 clone | PG2 is UE 4.20 and PG1 is 4.14; the cooked animation and compression layouts differ and neither is parsed yet. Montage notifies (ball release, contact frames) must be re-timed by hand or copied from a similar PG1 move - **in-game** |

### G. Courts

| # | Feature | Plan | Unknowns |
|---|---|---|---|
| G1 | **Court reskins** — *built 2026-11-26: a Court filter on the Textures and Models tabs (`nbapg/courts.py`): membership read from each court's maps by following package imports, shared assets dropped, arena art added by name; cached. No new writer, so nothing to check in game* | Group a court's textures and static meshes into one editable "court" view; possible today piece by piece on the Textures and Models tabs | None; shareable as a pack |
| G2 | **A 14th court** — *built 2026-12-28 for both games (`courtlist`, `courtmap`, `courtscene`, `courtwrite`, `courtbuild`, `courtstore`, `ui/courtmaker.py`). Both pickers take more courts; PG2 binds its opening's cameras by map name, so its sequences are renamed too, and it hides the scenery of the `_Cinematic` map after the opening. Seen in game* | Clone an arena blueprint and its map under a new name and append it to the `Arenas` registry (13 today), the same way players are added | Maps (`.umap`) have never been parsed or renamed by the tool; whether the court picker accepts a 14th entry - **in-game**, test with an unmodified clone first |
| G3 | **PG2 courts (experiment)** — *built 2026-12-28, both ways: a court is read into plain shapes and materials (`courtkit`) and written again as new packages into an emptied donor map; figures that move stay behind. Seen in game: San Francisco in PG1, Las Vegas in PG2* | Not a map conversion - a 4.20 level will not load in 4.14. Instead: clone a PG1 court (G2), then replace its static meshes and textures with ones read from the user's PG2 install, as the player import does | Needs a 4.20 static mesh reader, moving and adding actors inside a cooked map, lighting (baked lightmaps will not match new geometry), and the hoop, floor markings and camera bounds lining up with gameplay code. The largest research item on this list |

### H. Game plugins (decided 2026-11-12: in scope)

The owner has lifted the "data only" rule: the tool's scope has outgrown it,
and code running inside the game is now allowed. **"Never modify the shipped
paks" still stands** - a plugin loader does not need to touch them.

| # | Piece | Plan | Unknowns |
|---|---|---|---|
| H1 | **Loader** — *built 2026-11-27: `plugins/loader`, installed as XAPOFX1_5.dll (the game imports it for one function, CreateFX; not a KnownDLL; no clash with version.dll mods); Home tab switches; Restore everything removes it; foreign files left alone. Seen in game* | A small DLL the manager installs beside the game exe and removes on Restore everything; it loads plugin DLLs from a folder the manager owns. Shown on the Home tab like any other mod, with its own on/off switch | Which proxy DLL name the game loads cleanly (the README already notes `version.dll` hooks exist in the wild and would collide); antivirus reaction |
| H2 | **Engine access** — *built 2026-11-27: the exe is SteamStub-wrapped, so GNames and GUObjectArray are found at run time by scanning .data for structures that read back ("None"/"ByteProperty"; objects that know their index); UProperty offsets calibrated (+0x50). Seen in game: NBSideCamera.FieldOfView at +0x398* | Find the UE 4.14 object and name tables in the exe so a plugin can read and set properties and call functions by name. The exe's name table has already been read by hand for the camera work | Whether an existing UE4 scripting loader supports an engine this old, or this is written from scratch - **research first** |
| H3 | **First plugin: Drive camera flip** — *replaced 2026-11-27: the game is half-court (both teams attack one hoop, check after a change of possession), so there is nothing to flip to. Built instead: two camera plugins steering NBSideCamera live through InitYaw, DistanceToTarget and FieldOfView. Behind-the-ball aims from the ball handler at the hoop, clamped to 50 degrees off straight down the court. Smart side pans up to 20 degrees and zooms near the rim. Seen in game. On the way, the loader's memory checks moved from VirtualQuery to fault probes (a scan went from minutes to 10 ms) and its class-chain walks were capped* | Rotate `NBSideCamera` 180 degrees on a change of possession using `IsLeft`, which the roadmap proved data cannot do. Small, visible, and proves the whole chain | Smoothing the turn |
| H4 | **Plugin API and pack support** — *built 2026-11-27: `plugins/include/nbapg_plugin.h` and `plugins/README.md`; packs name shipped plugins and never enable them* | Document the interface so others can write plugins; a mod pack can name a plugin it needs | Plugins in packs are executable code from strangers - packs must show this plainly and never enable one silently |

Consequences to state in the README when H1 ships: plugin builds are
offline-only, the CONTRIBUTING ground rules need rewriting, and the tool gains
a compiled component (C or C++) and a build step for the first time.

### I. Far down the road: stats, season and playoffs as an in-game menu

Decided 2026-11-12: this is a **menu inside the game**, not a screen in the
manager. That makes it a game plugin from the start, built on H.

| Stage | What it is | Needs |
|---|---|---|
| I1 | **Match events** | The plugin watches a match: final score, and per player points, dunks, threes, blocks, steals. Written to a stats file the manager can also show | H2; finding the game-state and scoring functions |
| I2 | **Season menu** | A new entry on the main menu: pick a team (a pair of players), schedule, standings, next game. Starting a fixture launches a normal match with the right opponents, court, length and AI level | **Decided 2026-11-12: the menu must look native.** Primary route: real game-style widgets, either cooked with the UE 4.14 editor and shipped in the mod pak (needs an editor project that mirrors the game's classes) or built at runtime by the plugin from the game's own widget classes, fonts and textures. Fallback only if neither works: an overlay the plugin draws itself. First step is a spike - get one native-looking button onto the main menu - before any season logic is written |
| I3 | **Playoffs** | Seeded bracket from the standings, series, a champion screen | I2 |
| I4 | **Leaders and records** | Season leaders, career totals, box scores after each game | I1 |

Design question for later: teams field two players a game, so a season needs
a rule for lineups (fixed pair, or pick two from a team's roster per game).

### J. Restyle the app to match the game

The manager is stock Tkinter. The aim is for it to look like it belongs to
the game: its colours, type and street-court feel.

| # | Step | Plan | Unknowns |
|---|---|---|---|
| J1 | **Theme** — *built 2026-11-26 (`ui/theme.py`): dark asphalt, the game's orange tabs/accents, court-blue selection, rows sized to the font; every tab's colours come from one palette; Home > Classic look switches back on next start* | One theme module: dark asphalt background, the game's accent colours, larger tab bar, styled buttons, tables and sliders. Applied through `ttk` styles so the tab modules barely change | How far `ttk` can be pushed; if not far enough, a themed widget library is a new dependency to weigh |
| J2 | **Game art at runtime** — *built 2026-11-26: player card on the Roster tab, arena card on the Campaign tab, read from the user's paks (mods included), thumbnails cached in memory. 2026-11-27: team logos in the Teams list and both opponents' cards in the bracket editor* | Team logos beside team names, player card art in the roster and bracket editors, court cards in the campaign tab - read from the user's own paks through the texture code, so no game art ships with the app | Load time; cache thumbnails |
| J3 | **Layout pass** — *2026-11-27: Home opens with a game-style menu of big tiles, one per editor; the player's card heads the Roster editor (J2); one Save/undo bar already serves every tab (E). 2026-11-27: the player editor is now the game's card (nbapg/card.py, ui/card.py): card art, rarity badge, rank ball and the select screen's panel, laid out from the game's own screen, every value editable in place; added players without their own art show the game's Cards_empty silhouette* | Home tab as a game-style main menu; player editor laid out like a player card; consistent Save / undo bar from section E on every tab | Best done together with E, since both touch every tab |
| J4 | **Light touches** — *app icon built 2026-11-26: a basketball drawn with PIL at start-up (no image or game art ships). 2026-11-27: splash card at start-up, and optional menu sounds (the game's Pass_01/Accept_01 from the user's paks, off by default). Font done 2026-11-27: the game's UI font is TT Squares Black Italic (commercial); Chakra Petch Bold Italic (OFL, Google Fonts) is bundled in assets/fonts and registered privately for tabs, headings and the Home menu* | App icon, splash, optional menu sounds from the user's install | **Data check**: the game's UI font is inside the paks and cannot be bundled; pick a free look-alike |

Fits the order alongside A3 Home tab: the theme (J1) first, since everything
built after it inherits the look.
