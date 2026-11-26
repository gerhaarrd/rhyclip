"""CapoRhythia / Rhythia map cache (cache/maps/<hash>.rhc), worked out from real files:
  "RHYCACHE", u32 version (1), u32 json_len, u32 note_count, u32 notes_bytes, u32 (checksum),
  json (map metadata: SongName, Mappers, LegacyId, AudioFileName "/cache/audio/<hash>", ImagePath ...),
  note_count x (u32 ms, f32 x, f32 y).
The audio and cover are separate files under the app's data folder."""
import io, json, struct, zipfile
from pathlib import Path
from .sspm import _sort
from .rhm import slug


def read(path):
    """-> (meta dict, notes [(x, y, ms)] in game order)"""
    d = Path(path).read_bytes()
    if d[:8] != b"RHYCACHE":
        raise ValueError("not a map cache file")
    ver, jlen, count, nbytes = struct.unpack_from("<4I", d, 8)
    meta = json.loads(d[24:24 + jlen].decode("utf-8"))
    p = 24 + jlen
    notes = []
    for i in range(count):
        if p + 12 > len(d):
            break
        ms, x, y = struct.unpack_from("<Iff", d, p)
        notes.append((x, y, float(ms)))
        p += 12
    return meta, _sort(notes)


def meta_only(path):
    with open(path, "rb") as f:
        head = f.read(24)
        if head[:8] != b"RHYCACHE":
            return None
        jlen = struct.unpack_from("<I", head, 12)[0]
        return json.loads(f.read(jlen).decode("utf-8"))


def find(root, map_id):
    """The cached map whose LegacyId / song name matches `map_id` (a replay's map id) -> path or None."""
    want = slug(map_id)
    maps = Path(root) / "cache" / "maps"
    if not maps.is_dir():
        return None
    loose = None
    for p in maps.glob("*.rhc"):
        try:
            m = meta_only(p)
        except (OSError, ValueError):
            continue
        if not m:
            continue
        if slug(m.get("LegacyId") or "") == want:
            return p
        if loose is None and slug(m.get("SongName") or "") == want:
            loose = p
    return loose


def to_rhm(path, root, out):
    """Builds a .rhm (zip: map JSON + audio + cover) from a cached map, so the game can import it."""
    meta, notes = read(path)
    root = Path(root)
    audio = root / str(meta.get("AudioFileName", "")).lstrip("/\\")
    if not audio.is_file():
        raise ValueError("the map's audio is missing from the cache (%s)" % audio.name)
    m = dict(meta)
    m["Notes"] = [{"Time": int(n[2]), "X": n[0], "Y": n[1]} for n in notes]
    with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as z:
        z.writestr("map", json.dumps(m))
        z.write(audio, "audio")
        cover = root / str(meta.get("ImagePath", "")).lstrip("/\\")
        if meta.get("ImagePath") and cover.is_file():
            z.write(cover, "cover")
    return out
