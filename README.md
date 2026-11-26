# Rhyclip

A standalone app that turns a Chromia replay (`.sspre`) or a Rhythia replay (`.rhr`) into an MP4 with the game's own UI.
Rhythia (`.rhm`) and `.sspm` maps are accepted too.

    ReplayToMP4.bat                 # opens the window (or: python app.py)
    python replay2mp4.py replay.sspre -o video.mp4 --resolution 1920x1080 --fps 60
    python replay2mp4.py a.sspre b.rhr --encoder h264_nvenc      # several at once, encoded on an NVIDIA GPU
    python replay2mp4.py replay.rhr --map map.rhm                # a replay whose map isn't installed in the game

## Install

**Easiest:** download the latest zip from [Releases](../../releases), extract it and open `rhyclip.exe`.
No Python needed: Godot and ffmpeg are already in `bin/`, and `replay2mp4.exe` is the command line
(same options as `replay2mp4.py` below).

**From source:** clone the repo, `pip install -r requirements.txt`, and put these in `bin/` (they're too big for the repo):

- `Godot_v3.5.3-stable_win64.exe` from [Godot 3.5.3](https://github.com/godotengine/godot/releases/tag/3.5.3-stable)
- `ffmpeg.exe` from [gyan.dev](https://www.gyan.dev/ffmpeg/builds/) or [BtbN](https://github.com/BtbN/FFmpeg-Builds/releases)

### Making a release

Push a version tag and GitHub Actions ([release.yml](.github/workflows/release.yml)) builds the exes with PyInstaller
(`ReplayToMP4.spec`), bundles them with `engine/`, `assets/`, Godot and ffmpeg, and publishes the zip as a release:

    git tag v1.0.0
    git push origin v1.0.0

## How it works

A replay stores only the cursor, hits/misses, pauses and the player's settings; the game draws everything else.
For the video to look identical, the app embeds the game's own engine (`engine/`, a copy of the Chromia project
plus Godot 3.5.3). It plays the replay with a fixed time step, captures every frame (over local TCP) and pipes it
into ffmpeg. The audio comes from the map, cut to match what the game actually played (speed mods, pauses,
skips), plus the hit sound. Volume is normalized (configs often leave the music at -28 dB);
"Use my in-game volumes" keeps yours.

Maps are read from the game's data folder (`%APPDATA%\SoundSpacePlus`): the replay's map must be installed.
Rendering needs a game window, but it's created outside every monitor: you don't see it (only a taskbar icon).
Don't close it from Task Manager. 1080p60 renders at roughly 0.5-0.9x real time.

## Updating to a new game version

    python sync_engine.py ..\Chromia     # re-copies the project, re-applies engine-hooks/ and re-imports (~1 min)

`engine-hooks/render-hooks.patch` holds the few lines the engine needs (fixed time per frame, no replay bar,
no networking) and `ReplayRender.gd` is the frame grabber. They only act when `--render-replay` is on the command line;
the original game (`../Chromia`) is never modified.

## Rhythia replays and maps (.rhr / .rhm)

- `.rhr`: the format was reverse-engineered from real samples (`formats/rhr.py`): a header (player, map, mods, speed,
  hits/misses/accuracy) and a 17-byte record per frame (hit flag, time, x, y, health). The app converts it into
  a temporary `.sspre` (`formats/rhr_to_sspre.py`) and the game engine plays it like any other replay.
  Misses are found from health drops (one per missed note) and matched to the map's notes; the hit/miss counts
  match the header. The replay doesn't store the player's visual settings (AR, FOV, background...):
  it uses your Chromia ones.
- `.rhm`: a zip with the notes as JSON plus the audio. The engine imports it through the game's own importer; if the map
  wasn't in your library yet, it gets added (just like dragging the file into the game).
- Where a `.rhr`'s map is looked up, in order: (1) `%APPDATA%\CapoRhythia` - its map cache
  (`cache\maps\*.rhc`, matched by LegacyId; the app builds a `.rhm` from the `.rhc` plus the audio in `cache\audio`),
  then `exports\*.rhm`; (2) the replay's own folder; (3) the game library, `%APPDATA%\SoundSpacePlus\maps`.
  The Map field (or `--map`) overrides everything. If nothing is found, the window tells you.
- A map that comes from CapoRhythia is imported by the engine only for the conversion: afterwards the app removes from
  your game library whatever the import added.
- `.rhc` (CapoRhythia cache): `RHYCACHE`, u32 version, u32 JSON size, u32 note count, u32 note bytes,
  u32 checksum, metadata JSON, 12-byte notes (ms u32, x f32, y f32). See `formats/rhc.py`.

## Rhythia settings (visuals)

- `--settings auto|chromia|rhythia|<file>` (in the window: the "Look" card). `auto`: a `.rhr` uses your Rhythia settings
  (`%APPDATA%\CapoRhythia\config.json`), a `.sspre` uses your Chromia ones. A `.rhs` package or a `config.json` also works.
- Applied: approach rate, spawn distance, FOV, fade length, half ghost, push back, note opacity and scale, cursor
  scale, trail and cursor color. It's the same mapping as Chromia's own `.rhs` importer (the AR/spawn defaults,
  40/40, are the same in both games). Verified: `gerhard2110.rhs` becomes AR 25 / spawn 9 / fade 0.05, matching Chromia.
- Not applied (units unconfirmed): parallax, camera spin, border, panels, hit/break effects. A built-in Rhythia
  colorset (e.g. "Chroma") isn't a file, so yours is kept; custom colorsets in `CapoRhythia\skins\colorsets` are used.
- Everything is applied in memory only, during the render: the game is prevented from writing your `settings.json`
  (verified by hashing before/after).

## Without Chromia

- The "Look" card decides where the visuals come from. **Rhythia** (default for `.rhr`) runs the engine in an empty,
  temporary data folder: nothing from Chromia is read or written (verified: no file in Chromia's folder changes during a render).
  The look is your Rhythia settings (`CapoRhythia\config.json`, or a chosen `.rhs` / `config.json`) on top of
  a built-in base (black "void" background, pastel colorset, square notes, no hit effects, no camera movement).
  The base lives in `converter.BASE_SETTINGS`. **Chromia** uses your Chromia settings and needs Chromia installed.
- The map comes from CapoRhythia (cache / exports), from a chosen `.rhm` / `.sspm`, or - for a `.sspre` - from the
  Chromia library, if present (read-only). Without Chromia installed, a `.sspre` needs the Map field.

## Autoplay showcase

- No replay needed: pick a map (`.rhm` / `.sspm`) and the game plays it by itself. In the window: "Autoplay showcase" mode;
  on the command line: `replay2mp4.py --autoplay map.rhm [--speed 1.25]`.
- The cursor uses its own smooth autoplay (`engine-hooks/Smooth.gd`): a continuous curve (Hermite spline with
  Catmull-Rom tangents) that passes through every note exactly on time, without stopping on notes (like the "bouncy"
  autoplay) and without reaction delay or jitter (like the "human" one). The engine picks this mover only for renders
  (`render_mover`, `Replay.gd`).
- Speeds in the window: 0.75, 0.8, 0.87, 1, 1.15, 1.25, 1.35 and 1.45x (the command line accepts anything from 0.25x to 3x).
  The look follows the "Look" card (default: your Rhythia settings on a black background).

## Replay viewer

- Watch the replay instead of making a video: the **Watch** button in the window, or `python replay2mp4.py replay.rhr --view`
  (`--resolution` becomes the window size, default 1280x720; also works with `--autoplay map.rhm`).
  Same map / look / settings as the conversion (`converter.view`).
- The engine opens in a normal window, in real time, with sound, and with the game's own replay controls (play/pause,
  seek bar, speed up to 4x). Space pauses, left/right arrows skip 5 s, up/down change the speed.
  When the replay ends it restarts paused at the beginning, keeping speed and options.
- Analyzer (`engine-hooks/ReplayAnalyzer.gd`; Tab hides it). The panel uses Rhyclip's identity (graphite, coral):
  the layers are a clickable legend, each in the color it has on the grid. Layers: Cursor Path (the recorded path,
  Path Window seconds before in blue and after in white), Cursor (the raw replay position, pink ring), Note Hitbox
  (hitboxes of the notes being judged: green hit, red miss, yellow inside the window), Frame Marker (one dot per
  recorded sample), Game Cursor (the game's cursor and trail). Delta = interval between the samples recorded right now,
  Avg = replay average (intervals above 200 ms, i.e. pauses, are left out), and the histogram counts intervals from 1 to 20+ ms.
- Viewer mode is `--render-view` in `ReplayRender.gd`. To debug without watching the screen, `--render-shot=file.png`
  (via `converter.view(..., extra_args=[...])`) saves the viewer 12 s after start and exits. The app's engine also skips
  the game's update prompt (`render-hooks.patch`, Savia.gd), which used to block startup.

## Interface

- `app.py` is the window (title: Rhyclip). It has its own clip-editor identity: graphite, a single color (coral, from
  the REC button) reserved for the main action, and a banner at the top with a timeline, a selected range and the playhead.
- `ui_art.py` draws the banner and the icon with Pillow. They ship pre-rendered in `assets/`; `python ui_art.py`
  regenerates them (uses Windows fonts).

## Importing a look

- In the window: "Import look" (Look card), with a `.rhs` package or a Rhythia settings `.json` / CapoRhythia profile.
  The look is stored in `%LOCALAPPDATA%\Rhyclip\looks` and shows up in the list; "Remove" deletes only that copy.
  On the command line, `--settings file.rhs` uses the package without storing it.
- Besides the settings, it brings whatever the package contains: note (`.obj`), border, cursor, trail, background,
  colorset, hit and miss sounds (`formats/looks.py`). Everything is applied in the render's temporary folder.
- Backgrounds: Rhythia background images (`BackgroundImages`) are drawn flat behind the game, at the position and size
  Rhythia stores (center, box, fit, rotation, mirror, tint), just like in the game. Background videos aren't supported yet.
- Limits: built-in Rhythia skins (e.g. the `thin.png` note) and built-in colorsets aren't files and don't come along.
  Chromia `.settings.json` profiles aren't accepted.
