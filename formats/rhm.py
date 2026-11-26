"""Rhythia map (.rhm): a zip with "map" (JSON: SongName, Mappers, LegacyId, Notes[{Time,X,Y}]), "audio", "cover"."""
import json, re, zipfile
from .sspm import _sort


def slug(s):
    return re.sub(r"[^a-z0-9_]+", "_", str(s).lower()).strip("_")


def read(path):
    """-> {"name", "mappers", "legacy_id", "notes": [(x, y, ms)] in game order}"""
    try:
        z = zipfile.ZipFile(path)
        data = json.loads(z.read("map").decode("utf-8-sig"))
    except (zipfile.BadZipFile, KeyError, ValueError) as e:
        raise ValueError("not a valid .rhm map (%s)" % e)
    notes = [(float(n.get("X", 0)), float(n.get("Y", 0)), float(n.get("Time", 0))) for n in data.get("Notes", []) if isinstance(n, dict)]
    return {"name": data.get("SongName") or data.get("Title") or "", "mappers": data.get("Mappers") or [],
            "legacy_id": data.get("LegacyId") or "", "notes": _sort(notes)}
