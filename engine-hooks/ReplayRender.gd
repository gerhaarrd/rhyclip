extends Node

# Replay -> video, by the game itself (tools/replay2mp4/replay2mp4.py starts it).
#
#   Godot --path <Chromia> --fixed-fps 60 --resolution 1920x1080 -- \
#       --render-replay=<file.sspre> --render-port=<tcp port> --render-dir=<dir> --render-fps=60
#
# The replay plays through the normal replay player (songload -> song scene),
# so the picture is exactly the game's: HUD, notes, cursor, trail, effects,
# the settings stored in the replay. Differences from watching it:
#   - time moves a fixed 1/fps per frame (NoteManager.gd reads
#     "replay_render_dt"), so the render doesn't depend on how fast the
#     computer is
#   - the replay controls (scrub bar) are not built (HUD.gd)
#   - every drawn frame is sent over TCP to the converter, which pipes it to
#     ffmpeg. Frame packet: f64 song ms, f64 replay ms, u8 flags (1 = music
#     playing), u16 hits, u16 misses, then width*height*4 bytes of RGBA (bottom row first).
#   - audio isn't recorded from the sound card: the song's audio, hit sound and
#     a "meta.json" (speeds, volumes) go in --render-dir, and the converter
#     builds the soundtrack from the per-frame song ms.

const META := "replay_render_params"
const MAGIC := "CRR1"

static func params() -> Dictionary:
	if Engine.has_meta(META):
		return Engine.get_meta(META)
	var out := {}
	for a in OS.get_cmdline_args():
		if a.begins_with("--render-"):
			var kv: PoolStringArray = a.substr(2).split("=", true, 1)
			out[kv[0]] = kv[1] if kv.size() > 1 else ""
	if not (out.has("render-replay") or out.has("render-autoplay")):
		out = {}
	Engine.set_meta(META, out)
	return out

static func wanted() -> bool:
	return not params().empty()

# --render-view: the replay viewer (watch it in a normal window, in real time, with sound, the game's replay
# controls and the analyzer from ReplayAnalyzer.gd) instead of a render to video
static func viewing() -> bool:
	return params().has("render-view")

# menu2.gd, every time the menu opens
static func menu_opened(tree: SceneTree):
	if not wanted():
		return
	var existing = tree.root.get_node_or_null("ReplayRender")
	if existing == null:
		var n = load("res://scripts/ReplayRender.gd").new()
		n.name = "ReplayRender"
		tree.root.call_deferred("add_child", n)
	elif viewing():
		existing.call_deferred("_menu_ready")

# Replay.gd, a replay that can't be played: say why and stop
static func fail(text: String):
	print("RENDER_ERROR: ", text)
	var tree: SceneTree = Engine.get_main_loop()
	tree.quit(2)

enum { WAIT_SOCKET, WAIT_SONG, CAPTURE, TAIL, DONE, VIEW, VIEW_END }
var state: int = WAIT_SOCKET
var peer := StreamPeerTCP.new()
var fps: int = 60
var out_dir: String = ""
var spawn = null
var game = null
var frames: int = 0
var tail_frames: int = 0
var hits: int = 0
var misses: int = 0
var started_real_ms: int = 0
var header_sent := false
var sent_size := Vector2.ZERO
const PIX_FORMATS := {Image.FORMAT_RGBA8: "rgba", Image.FORMAT_RGB8: "rgb24", Image.FORMAT_RGBAH: "rgbaf16le", Image.FORMAT_RGBAF: "rgbaf32le"}
const PIX_BYTES := {"rgba": 4, "rgb24": 3, "rgbaf16le": 8, "rgbaf32le": 16}
var sent_fmt := "rgba"
var sent_img_format: int = Image.FORMAT_RGBA8

func _ready():
	pause_mode = PAUSE_MODE_PROCESS
	var p := params()
	if viewing():
		# a normal game window in real time: no fixed time step, no capture, the replay controls stay
		Globals.fps_visible = false
		Globals.fps_disp.visible = false
		Rhythia.hide_replay_ui = false
		started_real_ms = OS.get_ticks_msec()
		call_deferred("_start_replay")
		return
	fps = int(p.get("render-fps", "60"))
	out_dir = String(p.get("render-dir", "")).replace("\\", "/")
	Engine.set_meta("replay_render_dt", 1.0 / float(fps))
	OS.window_maximized = false
	OS.window_borderless = true
	if p.has("render-resolution"):
		var wh: PoolStringArray = String(p["render-resolution"]).split("x")
		want_size = Vector2(int(wh[0]), int(wh[1]))
	_enforce_size()
	# (the debug build's fps counter must not be in the video)
	Globals.fps_visible = false
	Globals.fps_disp.visible = false
	Rhythia.disable_desync = true # no real audio plays here: nothing to resync
	if peer.connect_to_host("127.0.0.1", int(p.get("render-port", "0"))) != OK:
		fail("could not connect to the converter")
		return
	VisualServer.connect("frame_post_draw", self, "_post_draw")
	started_real_ms = OS.get_ticks_msec()

# the window is the picture: the game's own settings (fullscreen, borderless
# windowed = the screen's size) are put aside until the song has started
var want_size := Vector2.ZERO
func _enforce_size():
	if want_size == Vector2.ZERO:
		return
	if OS.window_fullscreen:
		OS.window_fullscreen = false
	OS.window_maximized = false
	OS.window_borderless = true
	if OS.window_size != want_size:
		OS.window_size = want_size
	# nobody needs to watch it: the window sits far outside every monitor
	# (--render-visible keeps it at the corner of the screen, for debugging)
	var pos := Vector2.ZERO if params().has("render-visible") else Vector2(-30000, -30000)
	if OS.window_position != pos:
		OS.window_position = pos

func _process(_delta):
	_enforce_size()
	if viewing():
		_process_view()
		return
	match state:
		WAIT_SOCKET:
			if peer.get_status() == StreamPeerTCP.STATUS_CONNECTED:
				peer.set_no_delay(true)
				_start_replay()
			elif peer.get_status() == StreamPeerTCP.STATUS_ERROR:
				fail("could not connect to the converter")
		WAIT_SONG:
			var cur = get_tree().current_scene
			if cur != null:
				var g = cur.get_node_or_null("Game")
				if g != null and not _images_placed:
					_place_screen_images(cur)
				if g != null and g.get_node_or_null("Spawn") != null:
					var s = g.get_node("Spawn")
					if s.notes_loaded and s.active and (want_size == Vector2.ZERO or get_viewport().size == want_size):
						game = g
						spawn = s
						_begin_capture()
			if OS.get_ticks_msec() - started_real_ms > 180000:
				fail("the song did not start within 3 minutes")
		CAPTURE:
			if game == null or not is_instance_valid(game):
				_finish()
			elif bool(game.get("ending")):
				state = TAIL
			else:
				# the game ends the song when its audio player has stopped, and that player runs in
				# real time: a render faster than real time would wait there for nothing. The song
				# is over when its time is up (hit window after the last note), so stop it then.
				var m = spawn.get_node_or_null("Music")
				if m != null and m.playing and float(spawn.ms) >= float(game.last_ms) + float(spawn.hit_window):
					m.stop()
		TAIL:
			# the song scene goes away 0.35 s after the end (fade to black first)
			if game == null or not is_instance_valid(game) or not game.is_inside_tree():
				_finish()

# ── the viewer ──
var _view_song = null
var _view_runs := 0
var _menu_back := false

# menu_opened: the song ended and the game went back to its menu
func _menu_ready():
	_menu_back = true

func _process_view():
	match state:
		WAIT_SONG:
			var cur = get_tree().current_scene
			if cur != null:
				var g = cur.get_node_or_null("Game")
				if g != null and not _images_placed:
					_place_screen_images(cur)
				if g != null and g.get_node_or_null("Spawn") != null:
					var s = g.get_node("Spawn")
					if s.notes_loaded and s.active:
						game = g
						spawn = s
						_begin_view()
			if OS.get_ticks_msec() - started_real_ms > 180000:
				fail("the song did not start within 3 minutes")
		VIEW:
			# (debugging: --render-shot=<file.png> saves the viewer as it looks 12 s in and closes it)
			var shot := String(params().get("render-shot", ""))
			if shot != "" and OS.get_ticks_msec() - _view_began_ms > 12000:
				var img: Image = get_viewport().get_texture().get_data()
				img.flip_y()
				img.convert(Image.FORMAT_RGBA8)
				img.save_png(shot)
				get_tree().quit()
				return
			if game == null or not is_instance_valid(game) or bool(game.get("ending")):
				_menu_back = false
				state = VIEW_END
		VIEW_END:
			# the replay is over: once the game is back at its menu, it starts again (paused at the start)
			if _menu_back:
				_menu_back = false
				_images_placed = false
				started_real_ms = OS.get_ticks_msec()
				_start_replay()

var _view_began_ms := 0

func _begin_view():
	state = VIEW
	_view_began_ms = OS.get_ticks_msec()
	var a = load("res://scripts/ReplayAnalyzer.gd").new()
	a.name = "ReplayAnalyzer"
	a.setup(game, spawn, _view_runs > 1)
	game.add_child(a)

func _finish():
	if state == DONE:
		return
	state = DONE
	peer.disconnect_from_host()
	get_tree().quit()

func _start_replay():
	state = WAIT_SONG
	# a map given on the command line (.rhm or .sspm): the replay plays on it whatever id it has
	# (Replay.gd already lets "web_replay_song" override the lookup by id)
	var mp := String(params().get("render-map", ""))
	var auto: bool = params().has("render-autoplay")
	var song = _view_song
	if _view_runs > 0:
		mp = "" # the viewer starting the replay again: the map and the look are already there
	if mp != "":
		if mp.get_extension().to_lower() == "rhm":
			var importer = load("res://scripts/content/RhmImporter.gd").new()
			add_child(importer)
			var before := _map_files()
			var res = yield(importer.import_rhm(mp), "completed")
			importer.queue_free()
			song = res.song
			# what the import added to the player's map folder: the converter removes it afterwards
			for f in _map_files():
				if not before.has(f):
					print("RENDER_NEW_FILE: ", OS.get_user_data_dir().plus_file("maps").plus_file(f))
			if song == null:
				fail("The map could not be imported: %s" % res.error)
				return
		else:
			song = Song.new()
			var err = song.load_from_sspm(mp)
			if err is String:
				fail("The map could not be read: %s" % err)
				return
			Rhythia.registry_song.check_and_remove_id(song.id)
			Rhythia.registry_song.add_item(song)
		Engine.set_meta("web_replay_song", song)
	_view_song = song
	if _view_runs == 0:
		_apply_settings(String(params().get("render-settings", "")))
	_view_runs += 1
	var path := String(params().get("render-replay", ""))
	if auto:
		# a showcase: the game's own autoplayer plays the map, with the smooth mover (Replay.gd picks it up)
		if song == null:
			fail("No map to play: give one with --render-map")
			return
		Rhythia.select_song(song)
		Engine.set_meta("render_mover", "res://scripts/cursordance/Smooth.gd")
		path = ""
	Rhythia.replay = Replay.new()
	Rhythia.replaying = true
	Rhythia.replay_path = path
	get_tree().change_scene("res://scenes/loaders/songload.tscn")

# Settings of another game (Rhythia's own) given as JSON by the converter: put over the player's, in memory
# only (Savia.save_settings does nothing while rendering). {"vars": {name: value}, "cursor_color": [r, g, b],
# "colorset_file": path}
func _apply_settings(path: String):
	if path == "":
		return
	var f := File.new()
	if f.open(path, File.READ) != OK:
		print("RENDER_WARN: settings file not readable")
		return
	var parsed = JSON.parse(f.get_as_text())
	f.close()
	if parsed.error != OK or typeof(parsed.result) != TYPE_DICTIONARY:
		print("RENDER_WARN: settings file is not valid")
		return
	var d: Dictionary = parsed.result
	var vars: Dictionary = d.get("vars", {})
	for k in vars:
		var v = vars[k]
		match typeof(Rhythia.get(k)):
			TYPE_BOOL: v = bool(v)
			TYPE_REAL: v = float(v)
			TYPE_INT: v = int(v)
		Rhythia.set(k, v)
		print("RENDER_SETTING: %s = %s" % [k, str(Rhythia.get(k))])
	# what to look at: ids of the game's own world (background), colorset and note mesh
	var picks := {"world": ["registry_world", "select_world"], "colorset": ["registry_colorset", "select_colorset"],
			"mesh": ["registry_mesh", "select_mesh"]}
	for k in picks:
		if d.has(k):
			var item = Rhythia.get(picks[k][0]).get_item(String(d[k]))
			if item != null:
				Rhythia.call(picks[k][1], item)
				print("RENDER_SETTING: %s = %s" % [k, d[k]])
			else:
				print("RENDER_WARN: no %s called %s" % [k, d[k]])
	_apply_look_files(d.get("assets", {}))
	if d.has("clear_color"):
		var cc: Array = d["clear_color"]
		_clear_color = Color8(int(cc[0]), int(cc[1]), int(cc[2]))
	if d.has("cursor_color"):
		var c: Array = d["cursor_color"]
		Rhythia.cursor_color = Color8(int(c[0]), int(c[1]), int(c[2]))
		Rhythia.cursor_color_type = Globals.CURSOR_CUSTOM_COLOR
		print("RENDER_SETTING: cursor_color = ", Rhythia.cursor_color)
	var cs := String(d.get("colorset_file", ""))
	if cs != "":
		Rhythia.load_color_txt(cs, "render_colorset")
		var item = Rhythia.registry_colorset.get_item("render_colorset")
		if item != null:
			Rhythia.select_colorset(item)
			print("RENDER_SETTING: colorset = ", cs.get_file())

# The files of an imported look (note mesh, cursor, trail, border, background, sounds), put where the game looks for
# its own. Only used on the render's temporary data folder (converter.py): the player's files are never there.
func _apply_look_files(assets: Dictionary):
	var dir := Directory.new()
	if assets.has("note"):
		dir.make_dir_recursive(Globals.p("user://meshes"))
		var src := String(assets["note"])
		if dir.copy(src, Globals.p("user://meshes/render_look.obj")) == OK:
			var mtl := src.get_basename() + ".mtl"
			if dir.file_exists(mtl):
				dir.copy(mtl, Globals.p("user://meshes/render_look.mtl"))
			Rhythia.registry_mesh.add_item(NoteMesh.new("render_look", "Look", "user://meshes/render_look.obj", "?"))
			Rhythia.select_mesh(Rhythia.registry_mesh.get_item("render_look"))
			print("RENDER_SETTING: note mesh = ", src.get_file())
	for k in ["cursor", "trail"]:
		if assets.has(k):
			var src := String(assets[k])
			if dir.copy(src, Globals.p("user://%s.%s" % [k, src.get_extension()])) == OK:
				print("RENDER_SETTING: %s image = %s" % [k, src.get_file()])
	if assets.has("border"):
		var src := String(assets["border"])
		if dir.copy(src, Globals.p("user://render_border.%s" % src.get_extension())) == OK:
			Rhythia.select_border(Border.new("render_look", "Look", "", "user://render_border"))
			print("RENDER_SETTING: border = ", src.get_file())
	_screen_images = assets.get("backgrounds", [])
	for k in ["hit", "miss"]:
		if assets.has(k):
			var snd = Rhythia.create_named_sound_from_file(k, "look", String(assets[k]))
			if snd != null:
				Rhythia.call("select_%s_sound" % k, snd)
				print("RENDER_SETTING: %s sound = %s" % [k, String(assets[k]).get_file()])

# Rhythia's background pictures: flat images on the screen, behind the game (not a sky). Each one: its centre and box
# as fractions of the screen, how it fits the box (0 stretch, 1 cover, 2 contain), rotation, mirror and tint.
var _screen_images: Array = []
var _clear_color = null
var _images_placed := false

func _place_screen_images(scene: Node):
	_images_placed = true
	if _clear_color != null:
		VisualServer.set_default_clear_color(_clear_color)
	if _screen_images.empty():
		return
	var world_env: Environment = get_viewport().find_world().environment
	if world_env == null:
		print("RENDER_WARN: no environment, background pictures skipped")
		return
	# the canvas layers at or under -100 are drawn as the background, behind the 3D scene (as BgLayersGame.gd does)
	var fill_color: Color = world_env.background_color if world_env.background_mode == Environment.BG_COLOR else 			ProjectSettings.get_setting("rendering/environment/default_clear_color")
	if _clear_color != null:
		fill_color = _clear_color
	fill_color.a = 1.0
	world_env.background_mode = Environment.BG_CANVAS
	world_env.background_canvas_max_layer = -100
	var layer := CanvasLayer.new()
	layer.layer = -100
	scene.add_child(layer)
	var fill := ColorRect.new()
	fill.color = fill_color
	fill.mouse_filter = Control.MOUSE_FILTER_IGNORE
	fill.anchor_right = 1
	fill.anchor_bottom = 1
	layer.add_child(fill)
	# the HUD panels' text is drawn by 2D sub-viewports sharing this environment: in BG_CANVAS mode they would
	# draw the background into themselves, so their environment is turned off (now and for any made later)
	_no_env_in_viewports(scene)
	if not get_tree().is_connected("node_added", self, "_no_env_in_viewports"):
		get_tree().connect("node_added", self, "_no_env_in_viewports")
	var screen: Vector2 = get_viewport().size
	for e in _screen_images:
		var img := Image.new()
		if img.load(String(e.get("file", ""))) != OK:
			print("RENDER_WARN: background picture not readable: ", String(e.get("file", "")).get_file())
			continue
		var tex := ImageTexture.new()
		tex.create_from_image(img, Texture.FLAG_FILTER | Texture.FLAG_MIPMAPS)
		var box := Vector2(float(e.get("ScaleX", 1.0)) * screen.x, float(e.get("ScaleY", 1.0)) * screen.y)
		var size: Vector2 = img.get_size()
		var fit := int(e.get("Fit", 2))
		if fit == 2:
			size *= min(box.x / size.x, box.y / size.y)
		elif fit == 1:
			size *= max(box.x / size.x, box.y / size.y)
		else:
			size = box
		var r := TextureRect.new()
		r.texture = tex
		r.expand = true
		r.stretch_mode = TextureRect.STRETCH_SCALE
		r.flip_h = bool(e.get("FlipHorizontal", false))
		r.rect_size = size
		r.rect_position = Vector2(float(e.get("CenterX", 0.5)) * screen.x, float(e.get("CenterY", 0.5)) * screen.y) - size / 2.0
		r.rect_pivot_offset = size / 2.0
		r.rect_rotation = float(e.get("Rotation", 0.0))
		r.modulate = Color8(int(e.get("TintRed", 255)), int(e.get("TintGreen", 255)), int(e.get("TintBlue", 255)),
				int(clamp(float(e.get("TintOpacity", 1.0)), 0.0, 1.0) * 255))
		r.mouse_filter = Control.MOUSE_FILTER_IGNORE
		layer.add_child(r)
		print("RENDER_SETTING: background picture = %s at %s, %s" % [String(e.get("file", "")).get_file(), r.rect_position, size])

func _no_env_in_viewports(n: Node):
	if n is Viewport and n != get_tree().root and not n.own_world and n.world == null 			and (n.usage == Viewport.USAGE_2D or n.usage == Viewport.USAGE_2D_NO_SAMPLING):
		VisualServer.viewport_set_disable_environment(n.get_viewport_rid(), true)
	for c in n.get_children():
		_no_env_in_viewports(c)

func _map_files() -> Array:
	var out := []
	var d := Directory.new()
	if d.open("user://maps") == OK:
		d.list_dir_begin(true, true)
		var n := d.get_next()
		while n != "":
			out.append(n)
			n = d.get_next()
	return out

func _begin_capture():
	_write_side_files()
	spawn.connect("hit", self, "_on_hit")
	spawn.connect("miss", self, "_on_miss")
	# the song's own sounds are not wanted from the sound card
	state = CAPTURE

# put_data can stop part way when the socket is full: send it all, or say it failed
func _send(data: PoolByteArray) -> bool:
	var total := data.size()
	var sent := 0
	var cur := data
	var stalls := 0
	while sent < total:
		var r: Array = peer.put_partial_data(cur)
		if r[0] != OK:
			return false
		if r[1] == 0:
			stalls += 1
			if stalls > 20000:
				return false
			OS.delay_usec(500)
			continue
		sent += r[1]
		if sent < total:
			cur = data.subarray(sent, total - 1)
	return true

func _on_hit(_c):
	hits += 1

func _on_miss(_c):
	misses += 1

func _post_draw():
	if state != CAPTURE and state != TAIL:
		return
	if spawn == null or not is_instance_valid(spawn):
		return
	var img: Image = get_viewport().get_texture().get_data()
	# (raw pixels, upside down: flipping and converting here took 60 ms a frame; ffmpeg does it for free)
	if header_sent and Vector2(img.get_width(), img.get_height()) != sent_size:
		print("RENDER_WARN: window resized to %sx%s mid-render, frame skipped" % [img.get_width(), img.get_height()])
		return
	if not header_sent:
		sent_size = Vector2(img.get_width(), img.get_height())
		header_sent = true
		# (the game's viewport is HDR: half floats, 8 bytes a pixel; ffmpeg reads them as they are)
		sent_img_format = img.get_format()
		sent_fmt = String(PIX_FORMATS.get(sent_img_format, ""))
		if sent_fmt == "":
			sent_img_format = Image.FORMAT_RGBA8
			sent_fmt = "rgba"
		_send(("%s %d %d %d %s\n" % [MAGIC, img.get_width(), img.get_height(), fps, sent_fmt]).to_ascii())
	if img.get_format() != sent_img_format:
		img.convert(sent_img_format) # (slow, but the format only changes if the renderer does)
	# Is the song playing at this frame? From the game's own state, not from the player node's
	# "playing": the audio driver here runs in real time, and a render slower than real time
	# would see the song "end" early and leave only the hit sounds.
	var playing: int = 1 if (bool(spawn.get("music_started")) and float(spawn.get("pause_state")) >= 0.0 and not bool(spawn.get("viewer_paused"))) else 0
	var rms: float = float(spawn.get("rms"))
	var ms: float = float(spawn.get("ms"))
	var buf := StreamPeerBuffer.new()
	buf.put_double(ms)
	buf.put_double(rms)
	buf.put_u8(playing)
	buf.put_u16(int(min(hits, 65535)))
	buf.put_u16(int(min(misses, 65535)))
	var pixels: PoolByteArray = img.get_data()
	buf.put_u32(pixels.size())
	if pixels.size() != int(sent_size.x * sent_size.y) * int(PIX_BYTES[sent_fmt]):
		print("RENDER_WARN: frame %d has %d bytes (format %d, %sx%s), expected %s" % [frames, pixels.size(), img.get_format(), img.get_width(), img.get_height(), sent_fmt])
	hits = 0
	misses = 0
	if not (_send(buf.data_array) and _send(pixels)):
		print("RENDER_LOST: the converter closed the connection")
		state = DONE
		get_tree().quit()
		return
	frames += 1
	if state == TAIL:
		tail_frames += 1
		if tail_frames >= int(float(fps) * 1.0):
			_finish()

# the song's audio, the hit sound and the numbers the converter needs for the soundtrack
func _write_side_files():
	if out_dir == "":
		return
	Directory.new().make_dir_recursive(out_dir)
	var song = Rhythia.selected_song
	var meta := {
		"song_id": String(song.id),
		"speed": float(spawn.speed_multi),
		"retain_pitch": bool(Rhythia.retain_song_pitch),
		"music_offset": float(Rhythia.music_offset),
		"start_ms": float(spawn.ms),
		"music_db": AudioServer.get_bus_volume_db(AudioServer.get_bus_index("Music")) + AudioServer.get_bus_volume_db(0),
		"hit_db": AudioServer.get_bus_volume_db(AudioServer.get_bus_index("HitSound")) + AudioServer.get_bus_volume_db(0),
		"play_hit_snd": bool(Rhythia.play_hit_snd),
		"audio_file": "",
		"hit_file": "",
		"end_ms": float(Rhythia.replay.end_ms),
		"fps": fps,
	}
	var buf = song.get_music_buffer()
	if buf is PoolByteArray and buf.size() > 0:
		var f := File.new()
		if f.open(out_dir.plus_file("audio.bin"), File.WRITE) == OK:
			f.store_buffer(buf)
			f.close()
			meta["audio_file"] = "audio.bin"
	var hs = Rhythia.hit_snd
	if hs is AudioStreamSample:
		var f := File.new()
		if f.open(out_dir.plus_file("hit.wav"), File.WRITE) == OK:
			_store_wav(f, hs)
			f.close()
			meta["hit_file"] = "hit.wav"
	elif hs != null and hs.get("data") is PoolByteArray and hs.data.size() > 0:
		var ext := "mp3" if hs is AudioStreamMP3 else "ogg"
		var f := File.new()
		if f.open(out_dir.plus_file("hit." + ext), File.WRITE) == OK:
			f.store_buffer(hs.data)
			f.close()
			meta["hit_file"] = "hit." + ext
	var mf := File.new()
	if mf.open(out_dir.plus_file("meta.json"), File.WRITE) == OK:
		mf.store_string(to_json(meta))
		mf.close()

func _store_wav(f: File, s: AudioStreamSample):
	var data: PoolByteArray = s.data
	var channels: int = 2 if s.stereo else 1
	var bits: int = 8 if s.format == AudioStreamSample.FORMAT_8_BITS else 16
	if s.format == AudioStreamSample.FORMAT_8_BITS:
		# (Godot keeps 8-bit samples signed; WAV wants them unsigned)
		var u := PoolByteArray()
		u.resize(data.size())
		for i in range(data.size()):
			u[i] = (data[i] + 128) & 255
		data = u
	f.store_buffer("RIFF".to_ascii())
	f.store_32(36 + data.size())
	f.store_buffer("WAVEfmt ".to_ascii())
	f.store_32(16)
	f.store_16(1)
	f.store_16(channels)
	f.store_32(s.mix_rate)
	f.store_32(s.mix_rate * channels * bits / 8)
	f.store_16(channels * bits / 8)
	f.store_16(bits)
	f.store_buffer("data".to_ascii())
	f.store_32(data.size())
	f.store_buffer(data)
