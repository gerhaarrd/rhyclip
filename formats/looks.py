r"""Looks: a Rhythia settings source with the files it uses, kept by the app so it can be picked again.

A look can come from a skin package (.rhs: a zip with "config" and folders noteSkin, borderSkin, cursorSkin,
cursorTrailSkin, backgrounds, colorSet, hitSound, missSound) or a settings .json (Rhythia's config or a CapoRhythia
profile, which name their files by absolute path). Either way it is unpacked to a folder of fixed file names:

    look.json   {"name": ..., "config": {key: value}, "assets": {kind: file name}}
    note.obj, border.png, cursor.png, trail.png, background.jpg, colorset.txt, hit.wav, miss.wav ...

Imported looks live in %LOCALAPPDATA%\Rhyclip\looks\<name>. Nothing inside a package decides where a file is
written, and a package can come from anyone, so each file also has a size limit."""
import json, os, re, shutil, zipfile
from pathlib import Path, PurePosixPath

from . import rhythia_settings

LOOKS_DIR = Path(os.environ.get("LOCALAPPDATA", "~")).expanduser() / "Rhyclip" / "looks"
MAX_FILE = 64 * 1024 * 1024
IMAGES = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
SOUNDS = {".ogg", ".mp3", ".wav"}
# kind -> (folder inside a .rhs, config key in a .json, file name here, extensions)
KINDS = {"note": ("noteskin", "NoteSkin", "note", {".obj"}),
         "border": ("borderskin", "BorderSkin", "border", IMAGES),
         "cursor": ("cursorskin", "CursorSkin", "cursor", IMAGES),
         "trail": ("cursortrailskin", "CursorTrailSkin", "trail", IMAGES),
         "colorset": ("colorset", "ColorSet", "colorset", {".txt"}),
         "hit": ("hitsound", "HitSound", "hit", SOUNDS),
         "miss": ("misssound", "MissSound", "miss", SOUNDS)}
VIDEOS = {".mp4", ".mov", ".webm", ".mkv", ".avi"}
PLACEMENT = ("Fit", "CenterX", "CenterY", "ScaleX", "ScaleY", "Rotation", "FlipHorizontal",
             "TintRed", "TintGreen", "TintBlue", "TintOpacity")
LABELS = {"note": "note", "border": "border", "cursor": "cursor", "trail": "trail", "colorset": "colorset",
          "hit": "hit sound", "miss": "miss sound"}


def _from_rhs(path, dest):
    assets = {}
    with zipfile.ZipFile(path) as z:
        try:
            raw = z.read("config")
        except KeyError:
            raise ValueError("no settings inside: this is not a Rhythia skin package")
        cfg = _config(raw)
        pictures = {}
        for info in sorted(z.infolist(), key=lambda i: i.filename):
            if info.is_dir() or info.file_size > MAX_FILE:
                continue
            parts = PurePosixPath(info.filename.replace("\\", "/")).parts
            ext = PurePosixPath(info.filename).suffix.lower()
            if len(parts) >= 3 and parts[0].lower() == "backgrounds" and parts[1].isdigit():
                idx = int(parts[1])
                if ext in IMAGES and idx not in pictures and idx < 64:
                    name = "bg%d%s" % (idx, ext)
                    (dest / name).write_bytes(z.read(info))
                    pictures[idx] = name
                continue
            for kind, (folder, _key, name, exts) in KINDS.items():
                if len(parts) >= 2 and parts[0].lower() == folder and ext in exts and kind not in assets:
                    (dest / (name + ext)).write_bytes(z.read(info))
                    assets[kind] = name + ext
                elif kind == "note" and len(parts) >= 2 and parts[0].lower() == folder and ext == ".mtl":
                    (dest / "note.mtl").write_bytes(z.read(info))
    _backgrounds(cfg, assets, lambda i, entry: pictures.get(i))
    return cfg, assets


def _from_json(path, dest):
    cfg = _config(Path(path).read_bytes())
    assets = {}

    def take(kind, value):
        _folder, _key, name, exts = KINDS[kind]
        src = Path(str(value or ""))
        if src.suffix.lower() in exts and src.is_absolute() and src.is_file() and src.stat().st_size <= MAX_FILE:
            shutil.copyfile(src, dest / (name + src.suffix.lower()))
            assets[kind] = name + src.suffix.lower()

    for kind, (_folder, key, _name, _exts) in KINDS.items():
        if key:
            take(kind, cfg.get(key))
    def copy_picture(i, entry):
        src = Path(str(entry.get("Path", "")))
        if src.suffix.lower() in IMAGES and src.is_absolute() and src.is_file() and src.stat().st_size <= MAX_FILE:
            name = "bg%d%s" % (i, src.suffix.lower())
            shutil.copyfile(src, dest / name)
            return name
        return None
    _backgrounds(cfg, assets, copy_picture)
    return cfg, assets


def _backgrounds(cfg, assets, get_file):
    """Rhythia's background pictures, in order, each with where it goes on the screen (videos aren't played)."""
    out, videos = [], 0
    images = cfg.get("BackgroundImages")
    for i, entry in enumerate(images if isinstance(images, list) else []):
        if not isinstance(entry, dict):
            continue
        if Path(str(entry.get("Path", ""))).suffix.lower() in VIDEOS:
            videos += 1
            continue
        name = get_file(i, entry)
        if name:
            out.append(dict({k: entry[k] for k in PLACEMENT if k in entry}, file=name))
    if out:
        assets["backgrounds"] = out
    if videos:
        assets["videos_skipped"] = videos


def _config(raw):
    try:
        cfg = json.loads(raw.decode("utf-8-sig"))
    except ValueError as e:
        raise ValueError("the settings can't be read (%s)" % e)
    if not isinstance(cfg, dict) or "ApproachRate" not in cfg:
        raise ValueError("these are not Rhythia settings")
    return {k: (v.get("Value") if isinstance(v, dict) else v) for k, v in cfg.items()}


def unpack(src, dest, name=None):
    """Writes the look of `src` (.rhs or .json) to the folder `dest`. -> its look.json as a dict"""
    src, dest = Path(src), Path(dest)
    if not src.is_file():
        raise ValueError("file not found: %s" % src)
    dest.mkdir(parents=True, exist_ok=True)
    try:
        cfg, assets = (_from_rhs if src.suffix.lower() == ".rhs" else _from_json)(src, dest)
    except (OSError, zipfile.BadZipFile) as e:
        raise ValueError("this file can't be read (%s)" % e)
    look = {"name": name or src.stem, "config": cfg, "assets": assets}
    (dest / "look.json").write_text(json.dumps(look), encoding="utf-8")
    return look


def clean_name(stem):
    """A file name's stem without the "-20260922-214958" dates the game adds to its copies."""
    name = re.sub(r"(-\d{8}-\d{6})+$", "", stem).strip()
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).rstrip(". ") or "Look"


def import_look(src):
    """Keeps a copy of the look in the app's library. -> its name"""
    base = clean_name(Path(src).stem)
    name, i = base, 2
    while (LOOKS_DIR / name).exists():
        name, i = "%s (%d)" % (base, i), i + 1
    dest = LOOKS_DIR / name
    try:
        unpack(src, dest, name)
    except ValueError:
        shutil.rmtree(dest, ignore_errors=True)
        raise
    return name


def names():
    if not LOOKS_DIR.is_dir():
        return []
    return sorted((p.name for p in LOOKS_DIR.iterdir() if (p / "look.json").is_file()), key=str.lower)


def read(folder):
    look = json.loads((Path(folder) / "look.json").read_text(encoding="utf-8"))
    a = look.setdefault("assets", {})
    if "background" in a and "backgrounds" not in a:
        # imported before background pictures kept their place: the first picture of the settings is that file
        images = look.get("config", {}).get("BackgroundImages")
        first = images[0] if isinstance(images, list) and images and isinstance(images[0], dict) else {}
        a["backgrounds"] = [dict({k: first[k] for k in PLACEMENT if k in first}, file=a.pop("background"))]
    return look


def remove(name):
    target = (LOOKS_DIR / name).resolve()
    if target.parent == LOOKS_DIR.resolve() and target.is_dir():
        shutil.rmtree(target)


def summary(name):
    """What an imported look brings, for the window."""
    look = read(LOOKS_DIR / name)
    a = look["assets"]
    brought = [LABELS[k] for k in KINDS if k in a]
    if a.get("backgrounds"):
        brought.append("%d background picture%s" % (len(a["backgrounds"]), "s" if len(a["backgrounds"]) > 1 else ""))
    text = "Settings + " + ", ".join(brought) if brought else "Settings only"
    if a.get("videos_skipped"):
        text += " (background videos aren't supported yet)"
    return text


def for_game(folder):
    """The look as the game needs it: settings plus the absolute path of each file."""
    folder = Path(folder)
    look = read(folder)
    conv = rhythia_settings.to_chromia(look["config"])
    assets = {k: str(folder / v) for k, v in look["assets"].items() if k in KINDS}
    if look["assets"].get("backgrounds"):
        assets["backgrounds"] = [dict(e, file=str(folder / e["file"])) for e in look["assets"]["backgrounds"]]
    if "colorset" in assets:
        conv["colorset_file"] = assets.pop("colorset")
        conv["notes"] = [n for n in conv["notes"] if "colorset" not in n]
    conv["assets"] = assets
    return conv
