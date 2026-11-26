extends DanceMover

# Smooth autoplay for showcase videos (RhyClip): the cursor glides through every note exactly on time along one
# continuous curve (a cubic Hermite spline with Catmull-Rom tangents). Unlike the bouncy autoplay it never stops at
# a note, and unlike the realistic one it has no reaction delay, aim error or tremor: it is always inside the note
# when the note is due. Positions are in grid units (0..2 on both axes), like the other movers.

const CENTER := Vector2(1, 1)
const LEAD_MS := 1800.0       # the cursor glides in from the centre before the first note
const EDGE_MIN := -0.35       # stays where a real cursor can be
const EDGE_MAX := 2.35

var t: PoolRealArray = PoolRealArray()    # key times (map ms)
var p: PoolVector2Array = PoolVector2Array()
var idx: int = 0

func _init(song: Song):
	var raw := []
	for n in song.read_notes():
		var x: float = float(n[0])
		var y: float = float(n[1])
		if Rhythia.mod_mirror_x: x = 2 - x
		if Rhythia.mod_mirror_y: y = 2 - y
		var z: float = float(n[2])
		if raw.size() > 0 and z - raw[raw.size() - 1].z < 10.0:
			# notes at (almost) the same time: aim between them
			var last: Vector3 = raw[raw.size() - 1]
			raw[raw.size() - 1] = Vector3((last.x + x) / 2.0, (last.y + y) / 2.0, last.z)
		else:
			raw.append(Vector3(x, y, z))
	if raw.empty():
		t.append(0.0)
		p.append(CENTER)
		return
	t.append(raw[0].z - LEAD_MS)
	p.append(CENTER)
	for r in raw:
		t.append(r.z)
		p.append(Vector2(r.x, r.y))

# velocity at key i, grid units per ms (finite difference over the neighbours)
func _tangent(i: int) -> Vector2:
	var a: int = int(max(i - 1, 0))
	var b: int = int(min(i + 1, t.size() - 1))
	if b == a or t[b] <= t[a]:
		return Vector2.ZERO
	return (p[b] - p[a]) / (t[b] - t[a])

func _find(ms: float) -> int:
	# the segment i with t[i] <= ms < t[i+1]: usually the same one or the next; a seek may go anywhere
	var n: int = t.size()
	if idx < 0 or idx >= n - 1 or t[idx] > ms:
		var lo: int = 0
		var hi: int = n - 1
		while hi - lo > 1:
			var mid: int = (lo + hi) / 2
			if t[mid] <= ms: lo = mid
			else: hi = mid
		idx = lo
	while idx < n - 2 and t[idx + 1] <= ms:
		idx += 1
	return idx

func _update(ms: float) -> Vector2:
	var n: int = t.size()
	if ms <= t[0]: return p[0]
	if ms >= t[n - 1]: return p[n - 1]
	var i: int = _find(ms)
	var dt: float = t[i + 1] - t[i]
	if dt <= 0.0:
		return p[i + 1]
	var u: float = (ms - t[i]) / dt
	var u2: float = u * u
	var u3: float = u2 * u
	var m0: Vector2 = _tangent(i) * dt
	var m1: Vector2 = _tangent(i + 1) * dt
	var v: Vector2 = (2.0 * u3 - 3.0 * u2 + 1.0) * p[i] + (u3 - 2.0 * u2 + u) * m0 \
			+ (-2.0 * u3 + 3.0 * u2) * p[i + 1] + (u3 - u2) * m1
	return Vector2(clamp(v.x, EDGE_MIN, EDGE_MAX), clamp(v.y, EDGE_MIN, EDGE_MAX))
