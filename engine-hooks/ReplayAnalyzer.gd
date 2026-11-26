extends CanvasLayer

# The replay viewer's analyzer. ReplayRender.gd adds it to the song scene when the game runs with
# --render-view (converter.view). An "Analyzer" panel, and drawings on the grid plane made from the
# replay's recorded cursor samples (Replay.cursor_positions: x, y, replay ms):
#   Cursor Path   the recorded path around now: Path Window seconds behind (bright) and ahead (dim)
#   Cursor        where the replay puts the cursor (raw: not kept inside the grid like the game's)
#   Note Hitbox   the hitbox of the notes about to be judged (green once hit, red once missed)
#   Frame Marker  a dot on every recorded sample of the path
#   Game Cursor   the game's own cursor and trail
#   Delta / Avg   time between recorded samples now / over the whole replay; the chart counts each delta
# Keys: Tab hides the panel, Left / Right seek 5 s, Up / Down change the speed, Space plays / pauses.
# The panel's choices and the speed carry over when the replay starts again (Engine metadata).

const SAVE := "replay_analyzer_state"
const BINS := 20                  # 1 .. 19 ms, then 20+
const STAT_MAX_MS := 200          # a longer gap is a pause or a break, not a frame
const SEEK_MS := 5000.0

# the panel wears Rhyclip's colours (app.py): warm graphite, one coral accent
const C_PANEL := Color("f019181c")
const C_WELL := Color("111013")
const C_LINE := Color("2b2a30")
const C_TEXT := Color("f4f2ef")
const C_MUTED := Color("a5a2a8")
const C_FAINT := Color("6f6c74")
const C_ACCENT := Color("ff6a3d")
const C_BAR := Color("4a4850")
const C_PAST := Color(0.35, 0.85, 1.0)
const C_AHEAD := Color(1.0, 1.0, 1.0)
const C_RAW := Color(1.0, 0.35, 0.65)
const C_HIT := Color(0.35, 0.95, 0.5)
const C_MISS := Color(1.0, 0.35, 0.35)
const C_LATE := Color(1.0, 0.85, 0.3)

var game
var spawn
var cursor
var replay
var restarted := false
var samples: Array = []           # Vector3(x, y, replay ms)
var flip_y := true                # replays from v3 keep the cursor's grid position (y down)
var autoplay := false
var opts := {"path": true, "cursor": true, "hitbox": false, "marker": false, "game_cursor": true, "window": 0.6, "speed": 1.0, "panel": true}
var trail_setting = null

var counts: Array = []
var avg_ms := 0.0

var ig: ImmediateGeometry
var root: Control
var panel: PanelContainer
var delta_val: Label
var avg_val: Label
var window_lbl: Label
var chart
var _font_data
var _font_light
var _font_mono
var _verts := PoolVector3Array()
var _cols := PoolColorArray()
var _z := 0.0

func setup(g, s, again: bool):
	game = g
	spawn = s
	restarted = again
	replay = Rhythia.replay
	cursor = spawn.get_node_or_null("Cursor")
	autoplay = replay == null or replay.autoplayer
	if not autoplay:
		samples = replay.cursor_positions
		flip_y = replay.sv >= 3
	if Engine.has_meta(SAVE):
		var saved: Dictionary = Engine.get_meta(SAVE)
		for k in saved:
			opts[k] = saved[k]
	trail_setting = Rhythia.get("cursor_trail")
	_count_deltas()

func _ready():
	layer = 90
	pause_mode = PAUSE_MODE_PROCESS
	_font_data = load("res://assets/font/Lato/Lato-Bold.ttf")
	_font_light = load("res://assets/font/Lato/Lato-Regular.ttf")
	_font_mono = load("res://assets/font/UbuntuMono/Bold.ttf")
	ig = ImmediateGeometry.new()
	ig.name = "AnalyzerDraw"
	var m := SpatialMaterial.new()
	m.flags_unshaded = true
	m.flags_no_depth_test = true
	m.flags_transparent = true
	m.vertex_color_use_as_albedo = true
	m.vertex_color_is_srgb = true
	m.params_cull_mode = SpatialMaterial.CULL_DISABLED
	m.render_priority = SpatialMaterial.RENDER_PRIORITY_MAX
	ig.material_override = m
	ig.cast_shadow = GeometryInstance.SHADOW_CASTING_SETTING_OFF
	spawn.add_child(ig)
	_build_panel()
	_apply_game_cursor()
	call_deferred("_apply_speed", float(opts.speed))
	if restarted and not autoplay:
		spawn.set_viewer_paused(true)

func _exit_tree():
	Engine.set_meta(SAVE, opts.duplicate())
	if trail_setting != null:
		Rhythia.set("cursor_trail", trail_setting)

# ── the numbers: time between recorded samples ──
func _count_deltas():
	counts = []
	for _i in range(BINS):
		counts.append(0)
	var total := 0.0
	var n := 0
	for i in range(1, samples.size()):
		var d: float = samples[i].z - samples[i - 1].z
		if d < 0 or d > STAT_MAX_MS:
			continue
		counts[_bin(d)] += 1
		total += d
		n += 1
	avg_ms = total / n if n > 0 else 0.0

func _bin(d: float) -> int:
	return int(clamp(round(d), 1, BINS)) - 1

func _now() -> float:
	return float(spawn.ms) if replay != null and replay.sv == 1 else float(spawn.rms)

func _first_at_or_after(t: float) -> int:
	var lo := 0
	var hi := samples.size()
	while lo < hi:
		var mid := (lo + hi) >> 1
		if samples[mid].z < t:
			lo = mid + 1
		else:
			hi = mid
	return lo

func _current_delta() -> float:
	var k := _first_at_or_after(_now())
	if k <= 0 or k >= samples.size():
		return -1.0
	return samples[k].z - samples[k - 1].z

# ── every frame ──
func _process(_delta):
	if spawn == null or not is_instance_valid(spawn):
		return
	if not autoplay:
		var d := _current_delta()
		delta_val.text = ("%d" % int(d)) if d >= 0 else "--"
		chart.current = _bin(d) if d >= 0 and d <= STAT_MAX_MS else -1
		chart.update()
	opts.speed = float(spawn.replay_view_speed)
	_place_panel()
	_draw_overlay()

func _place_panel():
	var vp := get_viewport().size
	var s: float = clamp(vp.y / 820.0, 0.9, 1.8)
	root.rect_scale = Vector2(s, s)
	root.visible = bool(opts.panel)
	var h := panel.rect_size.y * s
	root.rect_position = Vector2(round(18 * s), round(max(18 * s, (vp.y - h) / 2.0)))

# ── drawing on the grid ──
func _local(p: Vector3) -> Vector3:
	return Vector3(p.x, -p.y if flip_y else p.y, _z)

func _tri(a: Vector3, b: Vector3, c: Vector3, ca: Color, cb: Color, cc: Color):
	_verts.append(a); _cols.append(ca)
	_verts.append(b); _cols.append(cb)
	_verts.append(c); _cols.append(cc)

func _seg(a: Vector3, b: Vector3, w: float, ca: Color, cb: Color):
	var d := Vector2(b.x - a.x, b.y - a.y)
	if d.length_squared() < 1e-10:
		return
	var n2 := Vector2(-d.y, d.x).normalized() * w * 0.5
	var n := Vector3(n2.x, n2.y, 0)
	_tri(a + n, b + n, b - n, ca, cb, cb)
	_tri(a + n, b - n, a - n, ca, cb, ca)

func _square(c: Vector3, h: float, col: Color):
	var a := c + Vector3(-h, -h, 0)
	var b := c + Vector3(h, -h, 0)
	var d := c + Vector3(h, h, 0)
	var e := c + Vector3(-h, h, 0)
	_tri(a, b, d, col, col, col)
	_tri(a, d, e, col, col, col)

func _box(c: Vector3, h: float, w: float, col: Color):
	var p := [c + Vector3(-h, -h, 0), c + Vector3(h, -h, 0), c + Vector3(h, h, 0), c + Vector3(-h, h, 0)]
	for i in range(4):
		var a: Vector3 = p[i]
		var b: Vector3 = p[(i + 1) % 4]
		var dir := (b - a).normalized() * (w * 0.5)   # (corners overlap instead of leaving a notch)
		_seg(a - dir, b + dir, w, col, col)

func _ring(c: Vector3, r: float, w: float, col: Color, steps: int = 24):
	for i in range(steps):
		var a0 := TAU * i / steps
		var a1 := TAU * (i + 1) / steps
		var o0 := Vector3(cos(a0), sin(a0), 0)
		var o1 := Vector3(cos(a1), sin(a1), 0)
		var ri := r - w * 0.5
		var ro := r + w * 0.5
		_tri(c + o0 * ri, c + o0 * ro, c + o1 * ro, col, col, col)
		_tri(c + o0 * ri, c + o1 * ro, c + o1 * ri, col, col, col)

func _draw_overlay():
	_verts.resize(0)
	_cols.resize(0)
	_z = cursor.transform.origin.z + 0.01 if cursor != null else 0.01
	if bool(opts.hitbox):
		_draw_hitboxes()
	if not autoplay and samples.size() > 0:
		var now := _now()
		var w: float = float(opts.window) * 1000.0
		var i0 := _first_at_or_after(now - w)
		var i1 := _first_at_or_after(now + w)     # (exclusive)
		var here: Vector2 = replay.get_cursor_position(now)
		var here3 := Vector3(here.x, -here.y if flip_y else here.y, _z)
		if bool(opts.path):
			_draw_path(i0, i1, now, w, here3)
		if bool(opts.marker):
			for i in range(i0, i1):
				var age: float = abs(samples[i].z - now) / max(w, 1.0)
				var col := (C_PAST if samples[i].z <= now else C_AHEAD)
				col.a = lerp(1.0, 0.25, clamp(age, 0, 1))
				_square(_local(samples[i]), 0.014, col)
		if bool(opts.cursor):
			_ring(here3, 0.075, 0.018, C_RAW)
			_square(here3, 0.012, C_RAW)
	ig.clear()
	if _verts.size() == 0:
		return
	ig.begin(Mesh.PRIMITIVE_TRIANGLES)
	for i in range(_verts.size()):
		ig.set_color(_cols[i])
		ig.add_vertex(_verts[i])
	ig.end()

func _draw_path(i0: int, i1: int, now: float, w: float, here3: Vector3):
	# behind now: bright, fading out with age; ahead: dim, fading out with distance
	var pts := []
	var times := []
	var k := i0
	while k < i1 and samples[k].z <= now:
		pts.append(_local(samples[k])); times.append(samples[k].z); k += 1
	pts.append(here3); times.append(now)
	while k < i1:
		pts.append(_local(samples[k])); times.append(samples[k].z); k += 1
	for i in range(1, pts.size()):
		if times[i] - times[i - 1] > STAT_MAX_MS * 2:
			continue  # a pause or a skip: no line across it
		_seg(pts[i - 1], pts[i], 0.022, _path_col(times[i - 1], now, w), _path_col(times[i], now, w))

func _path_col(t: float, now: float, w: float) -> Color:
	var f: float = clamp(abs(t - now) / max(w, 1.0), 0, 1)
	var c := C_PAST if t <= now else C_AHEAD
	c.a = lerp(1.0, 0.1, f) if t <= now else lerp(0.55, 0.05, f)
	return c

func _draw_hitboxes():
	var notes: Array = spawn.notes
	var ms := float(spawn.ms)
	var hw := float(spawn.hit_window)
	var ahead: float = max(float(opts.window) * 1000.0, 300.0) * float(spawn.speed_multi)
	var hbs: float = Rhythia.note_hitbox_size / 2.0
	if hbs == 0.57: hbs = 0.56875
	if Rhythia.mod_hard_mode: hbs *= Rhythia.HARD_MODE_SCALE
	# the notes just judged (fading out), the ones in their hit window, and the next two coming
	var upcoming := 0
	var i: int = max(int(spawn.current_note) - 1, 0)
	while i < notes.size() and float(notes[i][1]) <= ms + ahead and upcoming < 2:
		var nm := float(notes[i][1])
		var st: int = notes[i][2]
		var col: Color
		if st == Globals.NSTATE_HIT or st == Globals.NSTATE_MISS:
			var since: float = ms - nm
			if since > hw + 150:
				i += 1
				continue
			col = C_HIT if st == Globals.NSTATE_HIT else C_MISS
			col.a = lerp(1.0, 0.0, clamp(since / (hw + 150), 0, 1))
		elif nm <= ms:
			col = C_LATE            # inside its hit window, not judged yet
		else:
			col = Color(1, 1, 1, lerp(0.9, 0.2, clamp((nm - ms) / ahead, 0, 1)))
			upcoming += 1
		var c: Vector3 = spawn._note_fx_pos(i)
		_box(Vector3(c.x, c.y, _z), hbs, 0.014, col)
		i += 1

# ── the game's cursor, the speed ──
func _apply_game_cursor():
	var on := bool(opts.game_cursor)
	if cursor != null:
		cursor.visible = on
	if trail_setting != null:
		Rhythia.set("cursor_trail", bool(trail_setting) and on)

func _controls():
	var hud = game.get_node_or_null("HUD") if game != null and is_instance_valid(game) else null
	if hud == null:
		return null
	var c = hud.get("replay_controls")
	return c if c != null and is_instance_valid(c) else null

func _apply_speed(v: float):
	v = clamp(v, 0.1, 4.0)
	var c = _controls()
	if c != null:
		c.speed_slider.max_value = 4.0       # (the game's bar stops at 2x)
		c.speed_slider.value = v            # its handler sets the speed and the label
	else:
		spawn.set_replay_view_speed(v)
	opts.speed = v

func _seek(by_ms: float):
	if autoplay or replay.sv == 1:
		return
	var was_paused: bool = spawn.viewer_paused
	spawn.seek_to_rms(float(spawn.rms) + by_ms)
	if not was_paused:
		spawn.set_viewer_paused(false)

func _unhandled_input(e):
	if not (e is InputEventKey and e.pressed):
		return
	match e.scancode:
		KEY_TAB:
			if not e.echo:
				opts.panel = not bool(opts.panel)
		KEY_LEFT:
			_seek(-SEEK_MS)
		KEY_RIGHT:
			_seek(SEEK_MS)
		KEY_UP:
			_apply_speed(stepify(float(spawn.replay_view_speed) + 0.05, 0.05))
		KEY_DOWN:
			_apply_speed(stepify(float(spawn.replay_view_speed) - 0.05, 0.05))
		KEY_SPACE:
			if e.echo or not autoplay:
				return  # (a replay's own pause key is handled by the game)
			spawn.set_viewer_paused(not spawn.viewer_paused)
		_:
			return
	get_viewport().set_input_as_handled()

# ── the panel ──
# Rhyclip's look rather than a settings list: a header with the record dot, the layers as a legend (each row
# shows the colour its drawing has on the grid, filled when it's on), a coral scrubber for the path window,
# two readouts and a slim chart where the current delta is the coral bar.
func _font(size: int, kind: String = "bold") -> DynamicFont:
	var f := DynamicFont.new()
	f.font_data = {"bold": _font_data, "light": _font_light, "mono": _font_mono}[kind]
	f.size = size
	f.use_filter = true
	return f

func _label(text: String, size: int, col: Color, kind: String = "bold", spacing: int = 0) -> Label:
	var l := Label.new()
	l.text = text
	var f := _font(size, kind)
	f.extra_spacing_char = spacing
	l.add_font_override("font", f)
	l.add_color_override("font_color", col)
	l.mouse_filter = Control.MOUSE_FILTER_IGNORE
	return l

func _box_style(col: Color, radius: int, margin: float, border: Color = Color(0, 0, 0, 0)) -> StyleBoxFlat:
	var sb := StyleBoxFlat.new()
	sb.bg_color = col
	sb.set_corner_radius_all(radius)
	sb.content_margin_left = margin
	sb.content_margin_right = margin
	sb.content_margin_top = margin
	sb.content_margin_bottom = margin
	sb.anti_aliasing = true
	if border.a > 0:
		sb.set_border_width_all(1)
		sb.border_color = border
	return sb

func _rule() -> ColorRect:
	var r := ColorRect.new()
	r.color = C_LINE
	r.rect_min_size = Vector2(0, 1)
	r.mouse_filter = Control.MOUSE_FILTER_IGNORE
	return r

func _bar_tex(w: int, h: int) -> ImageTexture:
	var img := Image.new()
	img.create(w, h, false, Image.FORMAT_RGBA8)
	img.fill(Color(1, 1, 1, 1))
	var t := ImageTexture.new()
	t.create_from_image(img, 0)
	return t

func _readout(parent: Control, title: String) -> Label:
	var cell := PanelContainer.new()
	cell.add_stylebox_override("panel", _box_style(C_WELL, 6, 8))
	cell.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	cell.mouse_filter = Control.MOUSE_FILTER_IGNORE
	parent.add_child(cell)
	var v := VBoxContainer.new()
	v.add_constant_override("separation", 0)
	cell.add_child(v)
	v.add_child(_label(title, 9, C_FAINT, "bold", 2))
	var line := HBoxContainer.new()
	line.add_constant_override("separation", 3)
	v.add_child(line)
	var val := _label("--", 22, C_TEXT, "mono")
	line.add_child(val)
	var unit := _label("ms", 12, C_MUTED, "mono")
	unit.size_flags_vertical = Control.SIZE_SHRINK_END
	line.add_child(unit)
	return val

func _build_panel():
	root = Control.new()
	root.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(root)
	panel = PanelContainer.new()
	panel.add_stylebox_override("panel", _box_style(C_PANEL, 8, 14, C_LINE))
	panel.rect_min_size = Vector2(216, 0)
	panel.mouse_filter = Control.MOUSE_FILTER_STOP
	root.add_child(panel)
	var col := VBoxContainer.new()
	col.add_constant_override("separation", 8)
	panel.add_child(col)

	# header: the record dot, the name, the key that hides it
	var head := HBoxContainer.new()
	head.add_constant_override("separation", 8)
	col.add_child(head)
	var dot := Dot.new()
	dot.color = C_ACCENT
	dot.rect_min_size = Vector2(8, 8)
	dot.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	head.add_child(dot)
	var name_lbl := _label("ANALYZER", 11, C_MUTED, "bold", 2)
	name_lbl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	head.add_child(name_lbl)
	var key := PanelContainer.new()
	var ks := _box_style(Color(0, 0, 0, 0), 4, 0, C_LINE)
	ks.content_margin_left = 5
	ks.content_margin_right = 5
	ks.content_margin_top = 1
	ks.content_margin_bottom = 1
	key.add_stylebox_override("panel", ks)
	key.mouse_filter = Control.MOUSE_FILTER_IGNORE
	key.add_child(_label("TAB", 9, C_FAINT, "mono"))
	head.add_child(key)
	col.add_child(_rule())

	# layers: a legend you click
	col.add_child(_label("LAYERS", 9, C_FAINT, "bold", 2))
	var layers := VBoxContainer.new()
	layers.add_constant_override("separation", 0)
	col.add_child(layers)
	for item in [["Cursor path", "path", C_PAST], ["Replay cursor", "cursor", C_RAW], ["Note hitbox", "hitbox", C_HIT],
			["Frame markers", "marker", C_AHEAD], ["Game cursor", "game_cursor", C_MUTED]]:
		var row := LayerRow.new()
		row.text = item[0]
		row.swatch = item[2]
		row.on = bool(opts[item[1]])
		row.font = _font(13)
		row.connect("toggled", self, "_on_toggle", [item[1]])
		if autoplay and item[1] in ["path", "cursor", "marker"]:
			row.on = false
			row.disabled = true
		layers.add_child(row)
	col.add_child(_rule())

	# the path window: label and value on one line, a coral scrubber under it
	var wrow := HBoxContainer.new()
	var wl := _label("PATH WINDOW", 9, C_FAINT, "bold", 2)
	wl.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	wl.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	wrow.add_child(wl)
	window_lbl = _label("", 13, C_TEXT, "mono")
	wrow.add_child(window_lbl)
	col.add_child(wrow)
	var sl := HSlider.new()
	sl.min_value = 0.1
	sl.max_value = 2.0
	sl.step = 0.05
	sl.value = float(opts.window)
	sl.focus_mode = Control.FOCUS_NONE
	sl.rect_min_size = Vector2(0, 16)
	sl.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
	var track := _box_style(C_LINE, 1, 0)
	track.content_margin_top = 2
	track.content_margin_bottom = 2
	var fill := _box_style(C_ACCENT, 1, 0)
	fill.content_margin_top = 2
	fill.content_margin_bottom = 2
	sl.add_stylebox_override("slider", track)
	sl.add_stylebox_override("grabber_area", fill)
	sl.add_stylebox_override("grabber_area_highlight", fill)
	var grab := _bar_tex(3, 14)            # a playhead, not a knob
	sl.add_icon_override("grabber", grab)
	sl.add_icon_override("grabber_highlight", grab)
	sl.connect("value_changed", self, "_on_window")
	col.add_child(sl)
	_on_window(sl.value)

	# the numbers
	var nums := HBoxContainer.new()
	nums.add_constant_override("separation", 6)
	col.add_child(nums)
	delta_val = _readout(nums, "DELTA")
	avg_val = _readout(nums, "AVG")
	avg_val.text = "%.1f" % avg_ms if not autoplay and avg_ms > 0 else "--"
	chart = Histogram.new()
	chart.counts = counts
	chart.font = _font(9, "mono")
	chart.rect_min_size = Vector2(0, 54)
	col.add_child(chart)
	var foot := _label("autoplay: nothing recorded" if autoplay else "space play  ·  arrows seek / speed", 10, C_FAINT, "light")
	col.add_child(foot)

func _on_toggle(on: bool, key: String):
	opts[key] = on
	if key == "game_cursor":
		_apply_game_cursor()

func _on_window(v: float):
	opts.window = v
	window_lbl.text = "%.2fs" % v

class Dot extends Control:
	var color := Color.white
	func _draw():
		draw_circle(rect_size / 2.0, min(rect_size.x, rect_size.y) / 2.0, color)

# one layer: its colour as a swatch (filled = on, outline = off), its name, and the row lights up under the mouse
class LayerRow extends Control:
	signal toggled(on)
	var text := ""
	var swatch := Color.white
	var on := false
	var disabled := false
	var font: Font
	var _hover := false

	func _init():
		rect_min_size = Vector2(0, 28)
		mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
		connect("mouse_entered", self, "_set_hover", [true])
		connect("mouse_exited", self, "_set_hover", [false])

	func _set_hover(v: bool):
		_hover = v and not disabled
		update()

	func _gui_input(e):
		if disabled:
			return
		if e is InputEventMouseButton and e.pressed and e.button_index == BUTTON_LEFT:
			on = not on
			update()
			emit_signal("toggled", on)
			accept_event()

	func _draw():
		if _hover:
			var bg := StyleBoxFlat.new()
			bg.bg_color = Color(1, 1, 1, 0.045)
			bg.set_corner_radius_all(5)
			draw_style_box(bg, Rect2(Vector2(-6, 0), rect_size + Vector2(12, 0)))
		var cy := rect_size.y / 2.0
		var sw := StyleBoxFlat.new()
		sw.set_corner_radius_all(3)
		sw.anti_aliasing = true
		var c := swatch
		if disabled:
			c.a = 0.25
		if on:
			sw.bg_color = c
		else:
			sw.bg_color = Color(0, 0, 0, 0)
			sw.set_border_width_all(2)
			sw.border_color = Color(c.r, c.g, c.b, c.a * 0.45)
		draw_style_box(sw, Rect2(0, cy - 6, 12, 12))
		var tc := Color("f4f2ef") if on else Color("6f6c74")
		if disabled:
			tc.a = 0.5
		draw_string(font, Vector2(22, cy + font.get_ascent() / 2.0 - 2), text, tc)
		# on / off as a word at the right edge, quiet
		var state := "on" if on else "off"
		var sf: float = font.get_string_size(state).x
		draw_string(font, Vector2(rect_size.x - sf, cy + font.get_ascent() / 2.0 - 2), state,
				Color("ff6a3d") if on and not disabled else Color("4a4850"))

# how many recorded samples are 1, 2, ... 19, 20+ ms apart: thin bars on a baseline, the current delta in coral
class Histogram extends Control:
	var counts: Array = []
	var current := -1
	var font: Font

	func _draw():
		if counts.empty():
			return
		var label_h := 12.0
		var base := rect_size.y - label_h
		var bw := rect_size.x / counts.size()
		var top := 1.0
		for c in counts:
			top = max(top, float(c))
		draw_rect(Rect2(0, base, rect_size.x, 1), Color("2b2a30"))
		for b in range(counts.size()):
			var x := b * bw
			var h: float = float(counts[b]) / top * (base - 2)
			if counts[b] > 0:
				h = max(h, 2.0)
			var col := Color("ff6a3d") if b == current else Color("4a4850")
			draw_rect(Rect2(x + bw * 0.2, base - h, bw * 0.6, h), col)
		for b in [0, 4, 9, 14, counts.size() - 1]:
			var txt := "20+" if b == counts.size() - 1 else str(b + 1)
			var tw: float = font.get_string_size(txt).x
			var tx: float = clamp(b * bw + bw / 2 - tw / 2, 0, rect_size.x - tw)
			draw_string(font, Vector2(tx, rect_size.y - 1), txt, Color("6f6c74"))
