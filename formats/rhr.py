"""Rhythia replay (.rhr, as saved by Rhythia / CapoRhythia).

Layout (little endian), worked out from real files:
  c3 27 35 01          magic
  u8[4]                varint/id field (unknown)
  u8[4]                (unknown)
  str player           u8 length + bytes
  str map_id           u8 length + bytes
  u8 ?                 (0x34 in both samples)
  u8[7]                (1c 00 00 00 00 00 00)
  str source           "online_profile"
  u8 has_mods, str mods_json    '["mod_mirror_y"]'
  u8 ?, f32 speed
  u8[4] ?  u8[4] ?
  f32 accuracy %   u32 hits   u32 misses   f32 max combo   u32 (-1)
  str hash (64 hex)
  u8[4]                (unknown)
  records until EOF-1: u8 hit, u32 ms, f32 x, f32 y, f32 health(?)   (17 bytes)
"""
import re, struct, json


def parse(path):
    d = open(path, "rb").read()
    if d[:4] != b"\xc3\x27\x35\x01":
        raise ValueError("not a Rhythia replay (.rhr)")
    p = 12
    def s():
        nonlocal p
        l = d[p]; v = d[p + 1:p + 1 + l].decode("utf-8", "replace"); p += 1 + l
        return v
    player = s()
    map_id = s()
    m = re.search(rb"@([0-9a-f]{64})", d[:600])
    if not m:
        raise ValueError("unsupported .rhr (no chart hash found)")
    # the fixed block just before the hash
    pre = d[:m.start()]
    mods = []
    mm = re.search(rb"\x01.(\[[^\]]*\])", pre[p:])
    if mm:
        try:
            mods = json.loads(mm.group(1).decode())
        except ValueError:
            pass
    after_mods = p + mm.end() if mm else p
    speed = struct.unpack_from("<f", d, after_mods + 1)[0] if mm else 1.0
    tail = d[m.start() - 21:m.start()]
    accuracy, hits, misses, combo = struct.unpack_from("<fIIf", tail, 0)[0:4] if False else (None,) * 4
    base = m.start() - 21
    accuracy, hits, misses, combo = struct.unpack_from("<fIIxxxxf", d, base - 0) if False else (0, 0, 0, 0)
    start = m.end() + 4
    recs = []
    pos = start
    while pos + 17 <= len(d):
        h = d[pos]
        t, x, y, w = struct.unpack_from("<Ifff", d, pos + 1)
        recs.append((h, t, x, y, w))
        pos += 17
    acc, hdr_hits, hdr_misses, combo = struct.unpack_from("<fIIf", d, m.start() - 20)
    return {"accuracy": acc, "hits": hdr_hits, "misses": hdr_misses, "max_combo": combo,
            "player": player, "map_id": map_id, "mods": mods, "speed": speed, "records": recs,
            "hdr_bytes": d[m.start() - 30:m.start()], "trailing": len(d) - pos}



def miss_times(records):
    """The health value (4th float) drops once per missed note: when it drops is when the miss was registered."""
    return [records[i][1] for i in range(1, len(records)) if records[i][4] < records[i - 1][4] - 1e-6]


def match_results(hit_times, miss_events, note_times, penalty=120.0):
    """One result per note (True = hit). Every note is a hit (recorded at about its time) or a miss
    (registered a hit window after it). A monotone assignment of both event lists to the notes that
    minimises the time error; a few misses may have no event of their own (health can't drop twice
    at once) and are then placed where they cost least. State: misses with an event used so far, and
    misses without one."""
    import numpy as np
    H, M, N = len(hit_times), len(miss_events), len(note_times)
    D = N - H - M
    if D < 0 or D > 8:
        raise ValueError("%d hits + %d miss events do not fit %d notes" % (H, M, N))
    h = np.asarray(hit_times, dtype=np.float64)
    m = np.asarray(miss_events, dtype=np.float64)
    n = np.asarray(note_times, dtype=np.float64)
    INF = 1e18
    W = 55.0
    for _ in range(3):
        f = np.full((N + 1, M + 1, D + 1), INF)
        f[0, 0, 0] = 0.0
        back = np.zeros((N + 1, M + 1, D + 1), dtype=np.int8)   # 0 hit, 1 miss with event, 2 miss without
        ks = np.arange(M + 1)
        for i in range(N):
            for u in range(D + 1):
                j = i - ks - u                                   # hits used for each k
                ok = (j >= 0) & (j < H) & (ks <= i)
                if ok.any():
                    kk = ks[ok]
                    c = f[i, kk, u] + np.abs(h[j[ok]] - n[i])
                    better = c < f[i + 1, kk, u]
                    f[i + 1, kk[better], u] = c[better]
                    back[i + 1, kk[better], u] = 0
                km = ks[(ks < M) & (ks <= i)]
                if len(km):
                    c = f[i, km, u] + np.abs(m[km] - n[i] - W)
                    better = c < f[i + 1, km + 1, u]
                    f[i + 1, km[better] + 1, u] = c[better]
                    back[i + 1, km[better] + 1, u] = 1
                if u < D:
                    kk = ks[ks <= i]
                    c = f[i, kk, u] + penalty
                    better = c < f[i + 1, kk, u + 1]
                    f[i + 1, kk[better], u + 1] = c[better]
                    back[i + 1, kk[better], u + 1] = 2
        res = [False] * N
        k, u = M, D
        ev_notes = []
        for i in range(N, 0, -1):
            b = back[i, k, u]
            if b == 0:
                res[i - 1] = True
            elif b == 1:
                k -= 1; ev_notes.append(i - 1)
            else:
                u -= 1
        offs = [m[kk] - n[i] for kk, i in zip(range(M), sorted(ev_notes))]
        if not offs:
            break
        W = float(np.median(offs))
    return res
