"""Notes of a Rhythia map (.sspm v1 / v2): [(x, y, ms)] in Chromia's note order (sorted like Song.gd)."""
import struct


def read_notes(path):
    d = open(path, "rb").read()
    if d[:4] != b"SS+m":
        raise ValueError("not an .sspm")
    ver = struct.unpack_from("<H", d, 4)[0]
    if ver == 1:
        return _v1(d)
    if ver == 2:
        return _v2(d)
    raise ValueError("unknown .sspm version %d" % ver)


def _sort(notes):
    # Song.gd: markersort = by ms, then by the text of the array [x, y, ms]
    return sorted(notes, key=lambda n: (n[2], _gd_str(n)))


def _gd_str(n):
    f = lambda v: str(int(v)) if float(v).is_integer() else repr(float(v))
    return "[%s, %s, %s]" % (f(n[0]), f(n[1]), f(n[2]))


def _v1(d):
    p = 8
    for _ in range(3):
        p = d.index(b"\n", p) + 1
    p += 4
    count = struct.unpack_from("<I", d, p)[0]
    p += 5
    ct = d[p]; p += 1
    if ct == 1:
        p += 6
        clen = struct.unpack_from("<Q", d, p)[0]; p += 8 + clen
    elif ct == 2:
        clen = struct.unpack_from("<Q", d, p)[0]; p += 8 + clen
    if d[p] == 1:
        p += 1
        alen = struct.unpack_from("<Q", d, p)[0]; p += 8 + alen
    else:
        p += 1
    notes = []
    for _ in range(count):
        if p + 6 > len(d):
            break
        ms = struct.unpack_from("<I", d, p)[0]; p += 4
        if d[p] == 1:
            x, y = struct.unpack_from("<ff", d, p + 1); p += 9
        else:
            x, y = float(d[p + 1]), float(d[p + 2]); p += 3
        notes.append((x, y, ms))
    return _sort(notes)


def _v2(d):
    marker_count = struct.unpack_from("<I", d, 34)[0]
    mdb_off = struct.unpack_from("<Q", d, 96)[0]
    mb_off = struct.unpack_from("<Q", d, 112)[0]
    p = mdb_off
    ntypes = d[p]; p += 1
    types = []
    for _ in range(ntypes):
        l = struct.unpack_from("<H", d, p)[0]; p += 2
        name = d[p:p + l].decode("utf-8", "replace"); p += l
        n = d[p]; p += 1
        dts = list(d[p:p + n]); p += n + 1
        types.append((name, dts))
    p = mb_off
    notes = []
    sizes = {1: 1, 2: 2, 3: 4, 4: 8, 5: 4, 6: 8}
    for _ in range(marker_count):
        if p + 5 > len(d):
            break
        ms = struct.unpack_from("<I", d, p)[0]; tid = d[p + 4]; p += 5
        if tid >= len(types):
            break
        name, dts = types[tid]
        vals = []
        for dt in dts:
            if dt == 7:
                t = d[p]; p += 1
                if t == 0:
                    vals += [float(d[p]), float(d[p + 1])]; p += 2
                else:
                    vals += list(struct.unpack_from("<ff", d, p)); p += 8
            elif dt in sizes:
                p += sizes[dt]
            elif dt in (8, 9):
                l = struct.unpack_from("<H", d, p)[0]; p += 2 + l
            elif dt in (10, 11):
                l = struct.unpack_from("<I", d, p)[0]; p += 4 + l
            else:
                raise ValueError("marker data type %d not supported" % dt)
        if name == "ssp_note" and len(vals) >= 2:
            notes.append((vals[0], vals[1], ms))
    return _sort(notes)
