"""Rhythia replay (.rhr) -> Chromia replay (.sspre), so the game's own player can render it."""
import json, os, re
from pathlib import Path
from . import rhr, rhm, rhc, sspm, sspre

MOD_NAMES = {"sudden_death": "m_sd", "extra_energy": "m_morehp", "more_hp": "m_morehp", "no_regen": "m_noregen",
             "mirror_x": "m_mirror_x", "mirror_y": "m_mirror_y", "nearsighted": "m_nsight", "ghost": "m_ghost",
             "chaos": "m_chaos", "invert_mouse": "m_im", "earthquake": "m_earthquake", "strobe": "m_strobe",
             "hardrock": "m_hardrock", "hard_rock": "m_hardrock", "hard_mode": "m_hardmode", "flashlight": "m_flashlight",
             "nofail": "m_nofail", "no_fail": "m_nofail"}

APPDATA = Path(os.environ.get("APPDATA", "~")).expanduser()
GAME_DATA = APPDATA / "SoundSpacePlus"
CAPO_DATA = APPDATA / "CapoRhythia"   # where Rhythia replays and maps come from: searched first


def game_settings():
    try:
        return json.loads((GAME_DATA / "settings.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def find_map(map_id, extra_dirs=()):
    """The map a replay was played on -> path (.rhc / .rhm / .sspm) or None. Looked for, in order:
    CapoRhythia's own data (its map cache, exports), folders given (the replay's folder), then the
    game's map library (by id, loosely like the game does)."""
    want = rhm.slug(map_id)
    if CAPO_DATA.is_dir():
        p = rhc.find(CAPO_DATA, map_id)
        if p:
            return p
    dirs = [CAPO_DATA / "exports", CAPO_DATA] + [Path(d) for d in extra_dirs]
    for d in dirs:
        if not d.is_dir():
            continue
        for p in list(d.glob("*.sspm")) + list(d.glob("*.rhm")):
            if rhm.slug(p.stem) == want:
                return p
        for p in d.glob("*.rhm"):
            try:
                if rhm.slug(rhm.read(p)["legacy_id"]) == want:
                    return p
            except ValueError:
                pass
    maps = GAME_DATA / "maps"
    if maps.is_dir():
        for p in maps.glob("*.sspm"):
            if rhm.slug(p.stem) == want:
                return p
        for p in maps.glob("*.sspm"):
            if want.startswith(rhm.slug(p.stem)) or rhm.slug(p.stem).startswith(want):
                return p
    return None


def notes_of(path):
    path = Path(path)
    if path.suffix.lower() == ".rhm":
        return rhm.read(path)["notes"]
    if path.suffix.lower() == ".rhc":
        return rhc.read(path)[1]
    return sspm.read_notes(path)


def convert(rhr_path, out_path, map_path=None, game_settings_dict=None):
    """Writes out_path (.sspre). Returns {"map": path of the map used, "id": ..., "player": ...}."""
    R = rhr.parse(rhr_path)
    recs = R["records"]
    if not recs:
        raise ValueError("this replay has no cursor data")
    if map_path is None:
        map_path = find_map(R["map_id"], extra_dirs=[Path(rhr_path).parent])
        if map_path is None:
            raise ValueError("The map of this replay (%s) is not installed. Pick its .rhm or .sspm file." % R["map_id"])
    notes = notes_of(map_path)
    hits = [r[1] for r in recs if r[0]]
    miss = rhr.miss_times(recs)
    if len(hits) + R["misses"] != len(notes):
        # not the same map as the replay (or an incomplete replay): hits and misses can't be placed on notes
        raise ValueError("This replay has %d hits and %d misses but the map has %d notes: it is not the map it was played on, "
                         "or the replay is incomplete." % (len(hits), R["misses"], len(notes)))
    try:
        results = rhr.match_results(hits, miss, [n[2] for n in notes])
    except ValueError as e:
        raise ValueError("Could not match this replay to the map (%s)." % e)

    st = game_settings() if game_settings_dict is None else game_settings_dict
    lead = float(st.get("lead_in_ms", 3000))
    speed = float(R["speed"]) or 1.0
    mods = [MOD_NAMES.get(re.sub(r"^mod_", "", m)) for m in R["mods"]]
    mods = [m for m in mods if m]
    parts = ["s:=" if abs(speed - 1) < 1e-6 else "s:c%.2f" % speed, "hitw:%d" % int(st.get("hitwindow_ms", 55)),
             "hbox:%.2f" % float(st.get("note_hitbox_size", 1.14)), "ar:1"] + mods
    state = ";".join(parts)

    # Rhythia: the cursor is centred on (0, 0) with y up; the game's grid has its centre at (1, 1) with rows
    # counted downwards, and the cursor's world position is (x, -y). Measured on real replays (cursor
    # against the notes it hit, with and without mirror mods): grid x = x + 1, grid y = 1 - y, whatever
    # the mods: they mirror the notes on screen, the recorded cursor is already where the player aimed.
    cursor = []
    for h, t, x, y, _w in recs:
        cursor.append((t / speed + lead, x + 1, -(1 - y)))
    first = cursor[0]
    cursor.insert(0, (0, first[1], first[2]))  # the lead-in: the cursor waits where the replay starts
    end_ms = cursor[-1][0] + 1
    rid = "%s.rhr-%s" % (R["map_id"], re.sub(r"[^A-Za-z0-9]", "", Path(rhr_path).stem)[-10:])
    sspre.write(out_path, rid, state, cursor, results, end_ms)
    return {"map": Path(map_path), "id": R["map_id"], "player": R["player"], "hits": len(hits), "misses": R["misses"]}
