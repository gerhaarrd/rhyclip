"""Writes a Chromia replay (.sspre, version 2) -- the format the game's replay player reads (Replay.gd).

v2 layout: "Ss*R", u16 2, u64 0, id\n, state\n, u8 0, u32 end_ms, u32 signal count, signals, 0x05.
signals: 0x00 cursor (u32 rms, f32 x, f32 y), 0x01 hit / 0x02 miss (u32 note index).
Version 2 has no settings block, so the viewer's own approach rate, FOV, etc. are used.
x/y are the cursor's world position in the game: (grid x, -grid y), the grid being 0..2 with the centre at (1, 1)."""
import struct

RS_CURSOR, RS_HIT, RS_MISS, RS_END = 0, 1, 2, 5


def write(path, replay_id, state, cursor, results, end_ms):
    """cursor: [(rms ms, x, y)]; results: [bool per note index]"""
    out = bytearray(b"Ss*R")
    out += struct.pack("<HQ", 2, 0)
    out += replay_id.encode() + b"\n" + state.encode() + b"\n"
    out += b"\x00"
    sigs = bytearray()
    n = 0
    for ms, x, y in cursor:
        sigs += struct.pack("<BIff", RS_CURSOR, int(max(ms, 0)), x, y); n += 1
    for i, hit in enumerate(results):
        sigs += struct.pack("<BI", RS_HIT if hit else RS_MISS, i); n += 1
    sigs += bytes([RS_END]); n += 1
    out += struct.pack("<II", int(end_ms), n) + sigs
    open(path, "wb").write(out)
