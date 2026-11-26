r"""Rhythia's settings -> the Chromia settings that mean the same thing.

Sources: CapoRhythia's own config (%APPDATA%\CapoRhythia\config.json), a settings package (.rhs: a zip whose
"config" file is that same JSON) or a config .json. Every entry looks like {"Value": ...}.

Only what Chromia's own .rhs importer (scripts/content/RhsImporter.gd) maps is applied, with the same quirks:
approach rate, spawn distance, FOV, fade length, half ghost, push back, note opacity and scale, cursor scale,
trail and colour. Chromia's defaults for AR / spawn distance (40 / 40) are Rhythia's, so the numbers carry over
unchanged. Not applied, because the units aren't known to match: parallax, camera spin, border, panel and
effect settings. A built-in colorset (e.g. "Chroma") isn't a file, so it can't be carried over."""
import json, os, re, zipfile
from pathlib import Path

CAPO_CONFIG = Path(os.environ.get("APPDATA", "~")).expanduser() / "CapoRhythia" / "config.json"
CAPO_SKINS = CAPO_CONFIG.parent / "skins"


def load(path=None):
    """-> (config dict key -> value, source path). path None: CapoRhythia's own config."""
    path = Path(path) if path else CAPO_CONFIG
    if not path.is_file():
        raise ValueError("Rhythia settings not found: %s" % path)
    try:
        if path.suffix.lower() == ".rhs":
            raw = zipfile.ZipFile(path).read("config")
        else:
            raw = path.read_bytes()
        cfg = json.loads(raw.decode("utf-8-sig"))
    except (OSError, KeyError, zipfile.BadZipFile, ValueError) as e:
        raise ValueError("This is not a Rhythia settings file (%s)" % e)
    if not isinstance(cfg, dict):
        raise ValueError("This is not a Rhythia settings file")
    return {k: (v.get("Value") if isinstance(v, dict) else v) for k, v in cfg.items()}, path


def _slug(s):
    return re.sub(r"[^a-z0-9]+", "", str(s).lower())


def find_colorset(cfg):
    """The colorset file the settings name, if it is one of the player's own files."""
    name = str(cfg.get("ColorSet") or "")
    if not name or not CAPO_SKINS.is_dir():
        return None
    want = _slug(Path(name).stem)
    for p in (CAPO_SKINS / "colorsets").glob("*.txt"):
        # the app keeps copies as "name-<dates>.txt"
        if _slug(p.stem).startswith(want) and want:
            return p
    return None


def to_chromia(cfg):
    """-> {"vars": {chromia variable: value}, "cursor_color": [r, g, b], "colorset_file": str, "notes": [...]}"""
    v = {}
    notes = []

    def put(key, var, fn=lambda x: x):
        if key in cfg and cfg[key] is not None:
            v[var] = fn(cfg[key])

    put("ApproachRate", "approach_rate", float)
    put("SpawnDistance", "spawn_distance", float)
    if "CameraFov" in cfg:
        fov = float(cfg["CameraFov"])
        v["fov"] = 70.0 if abs(fov - 72.1) < 0.01 or abs(fov - 72.5) < 0.01 else fov   # as RhsImporter does
    put("FadeLength", "fade_length", float)
    put("HalfGhost", "half_ghost", bool)
    put("PushBack", "do_note_pushback", bool)
    put("NoteOpacity", "note_opacity", float)
    if "NoteScale" in cfg:
        sc = float(cfg["NoteScale"])
        v["note_size"] = 1.0 if 0.9 <= sc <= 1.0 else sc                                 # as RhsImporter does
    put("CursorScale", "cursor_scale", float)
    put("CursorTrailEnabled", "cursor_trail", bool)
    out = {"vars": v, "notes": notes}
    if all(k in cfg for k in ("CursorColorRed", "CursorColorGreen", "CursorColorBlue")):
        out["cursor_color"] = [int(cfg["CursorColorRed"]), int(cfg["CursorColorGreen"]), int(cfg["CursorColorBlue"])]
    if all(k in cfg for k in ("BackgroundRed", "BackgroundGreen", "BackgroundBlue")):
        out["clear_color"] = [int(cfg["BackgroundRed"]), int(cfg["BackgroundGreen"]), int(cfg["BackgroundBlue"])]
    cs = find_colorset(cfg)
    if cs:
        out["colorset_file"] = str(cs)
    elif cfg.get("ColorSet"):
        notes.append("colorset '%s' is built into Rhythia: keeping yours" % Path(str(cfg["ColorSet"])).stem)
    return out
