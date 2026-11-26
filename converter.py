"""Replay (.sspre) -> MP4: the conversion itself (used by app.py and replay2mp4.py).

The game's own engine (Godot 3.5.3 + the Chromia project in ./engine, with the
render hooks from engine-hooks/) plays the replay with a fixed time step and sends
every drawn frame over a local TCP socket; the frames are piped to ffmpeg. The
soundtrack is cut from the map's audio to match what the game played (speed mods,
pauses, skips) plus the hit sounds, and muxed in.
"""
import json, os, shutil, socket, struct, subprocess, tempfile, threading, time, wave
from pathlib import Path

import numpy as np

from formats import looks, rhc, rhr_to_sspre, rhythia_settings

import sys
HERE = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
ENGINE = HERE / "engine"
BIN = HERE / "bin"
SR = 48000
PIX_BYTES = {"rgba": 4, "rgb24": 3, "rgbaf16le": 8, "rgbaf32le": 16}
DEFAULT_REPLAYS = Path(os.environ.get("APPDATA", "~")) / "SoundSpacePlus" / "replays"


class ConvertError(Exception):
    pass


class Cancelled(ConvertError):
    pass


def godot_path():
    p = os.environ.get("GODOT")
    if p:
        return p
    m = sorted(BIN.glob("Godot*win64.exe"))
    return str(m[0]) if m else shutil.which("godot")


def ffmpeg_path():
    p = os.environ.get("FFMPEG")
    if p:
        return p
    return str(BIN / "ffmpeg.exe") if (BIN / "ffmpeg.exe").exists() else shutil.which("ffmpeg")


def read_header(path):
    """What the .sspre says about itself: {version, id, end_ms, signals} (None if it isn't a replay)."""
    try:
        with open(path, "rb") as f:
            if f.read(4) != b"Ss*R":
                return None
            sv = struct.unpack("<H", f.read(2))[0]
            if sv == 0 or sv > 4:
                return None
            f.read(8)
            line = lambda: b"".join(iter(lambda: f.read(1), b"\n")).decode("utf-8", "replace")
            if sv >= 4:
                line()
            rid = line()
            line()  # settings string
            if sv >= 3:
                f.read(7 * 4 + 1 + 4)
            f.read(1)
            end_ms, sigs = struct.unpack("<II", f.read(8))
            return {"version": sv, "id": rid, "end_ms": end_ms, "signals": sigs}
    except Exception:
        return None


def _recv_exact(sock, n, into=None):
    buf = bytearray(n) if into is None else into
    view = memoryview(buf)
    got = 0
    while got < n:
        k = sock.recv_into(view[got:], n - got)
        if k == 0:
            return None
        got += k
    return buf


def _run(cmd):
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=_NOWIN)
    if r.returncode != 0:
        raise ConvertError("ffmpeg failed: " + r.stderr.decode(errors="replace")[-1200:])
    return r


_NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _atempo_chain(r):
    parts = []
    while r > 2.0:
        parts.append("atempo=2.0"); r /= 2.0
    while r < 0.5:
        parts.append("atempo=0.5"); r /= 0.5
    parts.append("atempo=%.6f" % r)
    return ",".join(parts)


def _music_segments(frames, fps, meta):
    """frames: [(song ms, music playing)] -> [(video start s, audio start s, video seconds)]"""
    step = meta["speed"] * 1000.0 / fps
    off = meta["music_offset"]
    segs, cur = [], None
    for i, (ms, playing) in enumerate(frames):
        pos = ms + off
        if playing:
            if cur is not None and abs(pos - (cur["last"] + step)) < 80:
                cur["n"] += 1
                cur["last"] = pos
                continue
            if cur is not None:
                segs.append(cur)
            cur = {"i": i, "pos": pos, "last": pos, "n": 1}
        elif cur is not None:
            segs.append(cur)
            cur = None
    if cur is not None:
        segs.append(cur)
    return [(s["i"] / fps, max(s["pos"], 0.0) / 1000.0, s["n"] / fps) for s in segs]


def _build_audio(tmp, ffmpeg, meta, frames, hit_frames, fps, total_s, raw_volume):
    audio = tmp / meta["audio_file"] if meta.get("audio_file") else None
    segs = _music_segments(frames, fps, meta) if audio and audio.exists() else []
    speed = meta["speed"]
    # the player's volumes are for their speakers (often -28 dB): a video wants a normal
    # level, so the music is at full scale and hit sounds keep their level relative to it
    music_db = meta.get("music_db", 0.0) if raw_volume else 0.0
    hit_db = meta.get("hit_db", 0.0) - (0.0 if raw_volume else meta.get("music_db", 0.0))
    filt, labels = [], []
    for k, (vt, ap, dur) in enumerate(segs):
        chain = "[0:a]aresample=%d,atrim=start=%.4f:end=%.4f,asetpts=PTS-STARTPTS" % (SR, ap, ap + dur * speed)
        if abs(speed - 1.0) > 1e-6:
            if meta.get("retain_pitch"):
                chain += "," + _atempo_chain(speed)
            else:
                chain += ",asetrate=%d,aresample=%d" % (round(SR * speed), SR)
        d = int(round(vt * 1000))
        filt.append(chain + ",adelay=%d|%d[m%d]" % (d, d, k))
        labels.append("[m%d]" % k)
    mix = np.zeros((int(total_s * SR) + SR, 2), dtype=np.float32)
    if segs:
        filt.append(("%samix=inputs=%d:normalize=0,volume=%.4fdB[out]" % ("".join(labels), len(labels), music_db)) if len(labels) > 1
                    else "%svolume=%.4fdB[out]" % (labels[0], music_db))
        raw = _run([ffmpeg, "-v", "error", "-i", str(audio), "-filter_complex", ";".join(filt), "-map", "[out]",
                    "-ac", "2", "-ar", str(SR), "-t", "%.3f" % total_s, "-f", "f32le", "-"]).stdout
        m = np.frombuffer(raw, dtype=np.float32).reshape(-1, 2)
        mix[:len(m)] += m[:len(mix)]
    hitf = tmp / meta["hit_file"] if meta.get("hit_file") else None
    if meta.get("play_hit_snd") and hitf and hitf.exists() and hit_frames:
        raw = _run([ffmpeg, "-v", "error", "-i", str(hitf), "-ac", "2", "-ar", str(SR), "-f", "f32le", "-"]).stdout
        hs = np.frombuffer(raw, dtype=np.float32).reshape(-1, 2) * (10 ** (hit_db / 20.0))
        for fi, count in hit_frames:
            s0 = int(fi / fps * SR)
            if s0 >= len(mix):
                continue
            e0 = min(len(mix), s0 + len(hs))
            mix[s0:e0] += hs[:e0 - s0] * count
    mix = mix[:int(total_s * SR)]
    peak = float(np.abs(mix).max()) if len(mix) else 0.0
    if peak > 0.98:
        mix *= 0.98 / peak  # no clipping where hit sounds pile up
    out = tmp / "audio.wav"
    with wave.open(str(out), "wb") as w:
        w.setnchannels(2); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes((np.clip(mix, -1, 1) * 32767.0).astype("<i2").tobytes())
    return out


REPLAY_TYPES = {".sspre": "Chromia / Rhythia+ replay", ".rhr": "Rhythia replay"}
MAP_TYPES = {".rhm": "Rhythia map", ".sspm": "Sound Space map"}


def convert(replay, output=None, resolution="1920x1080", fps=60, crf=18, preset="medium", encoder="libx264",
            raw_volume=False, audio=True, max_seconds=0, progress=None, cancel=None, keep_temp=False, map_file=None, settings="auto", autoplay=False, speed=None):
    """Render `replay` (.sspre or .rhr) to `output` (default: next to it). Returns the output path.
    autoplay=True: `replay` is a map (.rhm / .sspm) and the video is a showcase of it played by the smooth autoplayer
    (speed: 0.5-2.0, default as in the settings).
    map_file: a .rhm or .sspm to play it on (needed when the map isn't installed in the game).
    settings: whose look to use: "auto" (a .rhr gets your Rhythia settings, a .sspre your Chromia ones), "chromia",
    "rhythia" (CapoRhythia's config) or the path of a Rhythia settings file (.rhs / config .json).

    progress(fraction 0..1, text) is called while it runs; cancel() -> True stops it
    (raises Cancelled). Raises ConvertError with a readable message on failure."""
    progress = progress or (lambda f, t: None)
    cancel = cancel or (lambda: False)
    replay, ext, map_file = _check_inputs(replay, map_file, autoplay, speed)
    out = Path(output).resolve() if output else replay.with_suffix(".mp4")
    tmp = Path(tempfile.mkdtemp(prefix="replay2mp4_"))
    try:
        return _convert(replay, ext, out, map_file, tmp, resolution, fps, crf, preset, encoder, raw_volume, audio,
                        max_seconds, progress, cancel, keep_temp, settings, autoplay, speed)
    finally:
        _remove_imported_maps(tmp)
        if not keep_temp:
            shutil.rmtree(tmp, ignore_errors=True)


def _check_inputs(replay, map_file, autoplay, speed):
    """-> (replay path, its kind: ".sspre" / ".rhr" / ".autoplay", map path or None), or ConvertError."""
    replay = Path(replay).resolve()
    if autoplay:
        if not replay.is_file() or replay.suffix.lower() not in MAP_TYPES:
            raise ConvertError("Pick the map to show: a .rhm or .sspm file.")
        if speed is not None and not 0.25 <= float(speed) <= 3.0:
            raise ConvertError("The speed must be between 0.25x and 3x.")
        return replay, ".autoplay", None
    if not replay.is_file():
        raise ConvertError("Replay not found: %s" % replay)
    if replay.stat().st_size == 0:
        raise ConvertError("This replay file is empty (0 bytes).")
    ext = replay.suffix.lower()
    if ext in MAP_TYPES:
        raise ConvertError("A %s is a map, not a replay. Choose the replay (.rhr or .sspre); a map can go in the Map field." % ext)
    map_file = Path(map_file).resolve() if map_file else None
    if map_file is not None and (not map_file.is_file() or map_file.suffix.lower() not in MAP_TYPES):
        raise ConvertError("The map must be an existing .rhm or .sspm file.")
    return replay, ext, map_file


def _check_tools():
    godot, ffmpeg = godot_path(), ffmpeg_path()
    if not godot or not ffmpeg:
        raise ConvertError("Godot or ffmpeg not found in ./bin (or the GODOT / FFMPEG variables).")
    if not (ENGINE / ".import").exists():
        raise ConvertError("The engine has no .import cache. Run sync_engine.py.")
    return godot, ffmpeg


_ENC_OK = {}


def _encoder_works(ffmpeg, encoder):
    """Encode a few blank frames to check the encoder runs here (NVENC needs a recent NVIDIA driver and GPU)."""
    if encoder == "libx264":
        return True
    if encoder not in _ENC_OK:
        try:
            r = subprocess.run([ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=256x256:r=30", "-frames:v", "5",
                                "-c:v", encoder, "-pix_fmt", "yuv420p", "-f", "null", "-"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30, creationflags=_NOWIN)
            _ENC_OK[encoder] = r.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            _ENC_OK[encoder] = False
    return _ENC_OK[encoder]


def _tail(path, n=1200):
    try:
        return Path(path).read_text(errors="replace").strip()[-n:]
    except OSError:
        return ""


def _game_error(log_path):
    """The reason the game gave for stopping (a RENDER_ERROR line in its log), or None."""
    try:
        lines = Path(log_path).read_text(errors="replace").splitlines()
    except OSError:
        return None
    for i, line in enumerate(lines):
        if line.startswith("RENDER_ERROR"):
            extra = lines[i + 1] if i + 1 < len(lines) and lines[i + 1].startswith("(") else ""
            return (line.split(":", 1)[1].strip() + " " + extra).strip()
    return None


def _game_env(tmp, isolated):
    env = os.environ.copy()
    if isolated:
        (tmp / "appdata").mkdir(exist_ok=True)
        env["APPDATA"] = str(tmp / "appdata")    # the engine's user:// is %APPDATA%\SoundSpacePlus
    return env


def view(replay, map_file=None, settings="auto", autoplay=False, speed=None, resolution="1280x720", progress=None, cancel=None,
         keep_temp=False, extra_args=()):
    """The replay viewer: opens the game in a normal window and plays `replay` (or, with autoplay=True, the map
    `replay`) in real time, with sound, the game's replay controls (play / pause, seek bar, speed) and the
    analyzer panel (engine-hooks/ReplayAnalyzer.gd). Blocks until the window is closed; cancel() -> True closes it.
    The map, look and settings options are the same as convert()'s. Raises ConvertError on failure."""
    progress = progress or (lambda f, t: None)
    cancel = cancel or (lambda: False)
    replay, ext, map_file = _check_inputs(replay, map_file, autoplay, speed)
    tmp = Path(tempfile.mkdtemp(prefix="replayview_"))
    try:
        prep = _prepare(replay, ext, map_file, tmp, settings, autoplay, speed, progress)
        godot, _ = _check_tools()
        cmd = [godot, "--path", str(ENGINE), "--resolution", resolution, "--",
               ("--render-autoplay" if autoplay else "--render-replay=%s" % prep["replay_file"]), "--render-view"]
        if prep["play_map"] is not None:
            cmd.append("--render-map=%s" % prep["play_map"])
        if prep["settings_file"] is not None:
            cmd.append("--render-settings=%s" % prep["settings_file"])
        cmd += list(extra_args)   # (e.g. --render-shot=<png> for debugging)
        progress(0.0, "Opening the viewer...")
        with open(tmp / "godot.log", "wb") as log:
            game = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, cwd=str(ENGINE),
                                    env=_game_env(tmp, prep["isolated"]))
            try:
                while game.poll() is None:
                    if cancel():
                        game.kill()
                        game.wait()
                        raise Cancelled("Closed.")
                    time.sleep(0.2)
            except BaseException:
                if game.poll() is None:
                    game.kill()
                raise
        err = _game_error(tmp / "godot.log")
        if err:
            raise ConvertError(err)
    finally:
        _remove_imported_maps(tmp)
        if not keep_temp:
            shutil.rmtree(tmp, ignore_errors=True)


def _remove_imported_maps(tmp):
    """A map handed to the game (.rhm) is imported into the player's map folder: take back what this render added."""
    try:
        lines = (tmp / "godot.log").read_text(errors="replace").splitlines()
    except OSError:
        return
    maps = (rhr_to_sspre.GAME_DATA / "maps").resolve()
    for line in lines:
        if line.startswith("RENDER_NEW_FILE:"):
            f = Path(line.split(":", 1)[1].strip())
            try:
                if f.parent.resolve() == maps and f.suffix.lower() == ".sspm" and f.is_file():
                    f.unlink()
            except OSError:
                pass


# The look the video gets when it doesn't come from the player's Chromia: Chromia's defaults, but plain: a black
# background, the pastel colorset, square notes, no hit effects and no camera movement (the Rhythia settings that
# would set those aren't carried over). It is the Chromia setup the app was developed against, so a render
# without Chromia installed matches one with it.
BASE_SETTINGS = {"vars": {"parallax": 0.0, "ui_parallax": 0.0, "grid_parallax": 0.0, "cam_unlock": False, "edge_drift": 0.0,
                          "show_hit_effect": False, "hit_effect_at_cursor": False, "play_miss_snd": False,
                          "hit_fov_additive": False},
                 "world": "ssp_void", "colorset": "ssp_pastel", "mesh": "ssp_square"}


def _chromia_installed():
    return (rhr_to_sspre.GAME_DATA / "settings.json").is_file()


def _look(settings, ext, tmp, progress):
    """-> (settings JSON for the game or None, run against the player's Chromia data folder?)

    Chromia look (explicit, or auto for a .sspre): the game runs on the player's own Chromia data.
    Otherwise the game runs on an empty, temporary data folder (no Chromia needed, nothing of the player's
    is read or written) with BASE_SETTINGS plus the Rhythia settings."""
    s = str(settings or "auto")
    low = s.lower()
    if low == "chromia" or (low == "auto" and ext == ".sspre"):
        if _chromia_installed():
            return None, True
        progress(0.0, "Chromia isn't installed: using default settings")
        low = "default"
    conv = {"vars": dict(BASE_SETTINGS["vars"]), "notes": [], **{k: BASE_SETTINGS[k] for k in ("world", "colorset", "mesh")}}
    try:
        if low.startswith("look:"):
            folder, label = looks.LOOKS_DIR / s[5:], s[5:]         # an imported look
            if not (folder / "look.json").is_file():
                raise ValueError("The look '%s' isn't in the app any more." % label)
        elif low in ("default", "chromia"):
            folder = None
        else:
            src = None if low in ("auto", "rhythia") else Path(s)  # a settings file, or CapoRhythia's own config
            if src is None and low == "auto" and not rhythia_settings.CAPO_CONFIG.is_file():
                folder = None
            else:
                src = src or rhythia_settings.CAPO_CONFIG
                label = Path(src).name
                folder = tmp / "look"
                looks.unpack(src, folder)
        if folder is not None:
            r = looks.for_game(folder)
            conv["vars"].update(r["vars"])
            conv["notes"] = r["notes"]
            for k in ("cursor_color", "colorset_file", "assets", "clear_color"):
                if k in r:
                    conv[k] = r[k]
            progress(0.0, "Using the look from %s%s" % (label, (" (" + "; ".join(r["notes"]) + ")") if r["notes"] else ""))
    except ValueError as e:
        raise ConvertError(str(e))
    path = tmp / "rhythia_settings.json"
    path.write_text(json.dumps(conv), encoding="utf-8")
    return path, False


def _with_vars(settings_file, tmp, extra):
    """The settings JSON for the game with `extra` variables added (made if there was none)."""
    path = tmp / "rhythia_settings.json"
    conv = json.loads(settings_file.read_text(encoding="utf-8")) if settings_file else {"vars": {}}
    conv.setdefault("vars", {}).update(extra)
    path.write_text(json.dumps(conv), encoding="utf-8")
    return path


def _prepare(replay, ext, map_file, tmp, settings, autoplay, speed, progress):
    """What the game needs to play it (shared by convert and view): {replay_file (.sspre or None for autoplay),
    play_map (a map to hand the game, or None), settings_file, isolated (temporary data folder), info (end_ms...)}"""
    play_map = map_file  # handed to the game only when it can't find the map itself
    settings_file, chromia_data = _look(settings, ext, tmp, progress)
    isolated = not chromia_data   # the game gets a temporary data folder instead of the player's Chromia one
    if autoplay and speed is not None:
        settings_file = _with_vars(settings_file, tmp, {"mod_speed_level": 7 if abs(float(speed) - 1.0) > 1e-6 else 0,
                                                        "custom_speed": float(speed)})
    if autoplay:
        replay_file = None
        play_map = replay
        try:
            notes = rhr_to_sspre.notes_of(replay)
        except (ValueError, OSError) as e:
            raise ConvertError("This map could not be read: %s" % e)
        if not notes:
            raise ConvertError("This map has no notes.")
        # lead-in (3 s) + the map at the chosen speed + the closing second
        info = {"end_ms": notes[-1][2] / float(speed or 1.0) + 4000}
    elif ext == ".rhr":
        progress(0.0, "Reading the Rhythia replay...")
        converted = tmp / "from_rhr.sspre"
        try:
            info = rhr_to_sspre.convert(replay, converted, map_file, None if chromia_data else {})
        except (ValueError, OSError) as e:
            raise ConvertError(str(e))
        replay_file = converted
        found = info["map"]
        if play_map is None and found.suffix.lower() == ".rhc":
            # CapoRhythia's cached map: turned into a .rhm the game can import
            progress(0.0, "Preparing the map from CapoRhythia's cache...")
            try:
                play_map = rhc.to_rhm(found, rhr_to_sspre.CAPO_DATA, tmp / "map.rhm")
            except (ValueError, OSError) as e:
                raise ConvertError(str(e))
        elif play_map is None and found.suffix.lower() in (".rhm", ".sspm") and (isolated or not str(found).startswith(str(rhr_to_sspre.GAME_DATA))):
            play_map = found         # the game imports / reads it for this render
    else:
        replay_file = replay
        if isolated and play_map is None:
            # the temporary game has no map library: hand it the replay's map
            head = read_header(replay_file)
            mid = head["id"].rsplit(".", 1)[0] if head else ""
            found = rhr_to_sspre.find_map(mid, [replay.parent]) if mid else None
            if found is None:
                raise ConvertError("The map of this replay (%s) was not found. Pick its .rhm or .sspm file." % mid)
            if found.suffix.lower() == ".rhc":
                try:
                    found = rhc.to_rhm(found, rhr_to_sspre.CAPO_DATA, tmp / "map.rhm")
                except (ValueError, OSError) as e:
                    raise ConvertError(str(e))
            play_map = found
    if not autoplay:
        info = read_header(replay_file)
        if info is None:
            raise ConvertError("This is not a valid replay.")
    return {"replay_file": replay_file, "play_map": play_map, "settings_file": settings_file, "isolated": isolated, "info": info}


def _convert(replay, ext, out, map_file, tmp, resolution, fps, crf, preset, encoder, raw_volume, audio,
             max_seconds, progress, cancel, keep_temp, settings="auto", autoplay=False, speed=None):
    progress = progress or (lambda f, t: None)
    cancel = cancel or (lambda: False)
    prep = _prepare(replay, ext, map_file, tmp, settings, autoplay, speed, progress)
    replay_file, play_map, settings_file, isolated, info = (prep[k] for k in ("replay_file", "play_map", "settings_file",
                                                                               "isolated", "info"))
    godot, ffmpeg = _check_tools()
    expect_s = max(info["end_ms"] / 1000.0, 1.0)
    if not _encoder_works(ffmpeg, encoder):
        progress(0.0, "GPU encoder unavailable on this PC, using CPU (x264)...")
        encoder = "libx264"

    srv = socket.socket()
    srv.bind(("127.0.0.1", 0)); srv.listen(1); srv.settimeout(1.0)
    port = srv.getsockname()[1]
    cmd = [godot, "--path", str(ENGINE), "--fixed-fps", str(fps), "--resolution", resolution, "--position", "-30000,-30000", "--audio-driver", "Dummy",
           "--", ("--render-autoplay" if autoplay else "--render-replay=%s" % replay_file), "--render-port=%d" % port, "--render-dir=%s" % tmp,
           "--render-fps=%d" % fps, "--render-resolution=%s" % resolution]
    if play_map is not None:
        cmd.append("--render-map=%s" % play_map)
    if settings_file is not None:
        cmd.append("--render-settings=%s" % settings_file)
    log = open(tmp / "godot.log", "wb")
    game = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, cwd=str(ENGINE), env=_game_env(tmp, isolated))
    enc = None
    enc_log = None
    frames, hit_frames = [], []

    def game_error():
        if not log.closed:
            log.flush()
        return _game_error(tmp / "godot.log")

    try:
        progress(0.0, "Starting the game...")
        deadline = time.time() + 300
        conn = None
        while conn is None:
            if cancel():
                raise Cancelled("Cancelled.")
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                if game.poll() is not None or time.time() > deadline:
                    raise ConvertError(game_error() or "The game closed before rendering.")
        conn.settimeout(2.0)
        hdr = b""
        deadline = time.time() + 600
        while not hdr.endswith(b"\n"):
            if cancel():
                raise Cancelled("Cancelled.")
            try:
                c = conn.recv(1)
            except socket.timeout:
                if game.poll() is not None or time.time() > deadline:
                    raise ConvertError(game_error() or "The game stopped before the first frame.")
                continue
            if not c:
                time.sleep(0.3)
                raise ConvertError(game_error() or "The game closed before the first frame.")
            hdr += c
        magic, w, h, vfps, pixfmt = hdr.decode().split()
        w, h, vfps = int(w), int(h), int(vfps)
        if magic != "CRR1" or pixfmt not in PIX_BYTES:
            raise ConvertError("Unexpected data from the game: %r" % hdr)
        bpp = PIX_BYTES[pixfmt]
        silent = tmp / "video.mp4"
        enc_args = ["-c:v", encoder]
        if encoder == "libx264":
            enc_args += ["-preset", preset, "-crf", str(crf)]
        elif "nvenc" in encoder:
            enc_args += ["-cq", str(crf), "-preset", "p5"]
        enc_log = open(tmp / "ffmpeg.log", "wb")
        enc = subprocess.Popen([ffmpeg, "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", pixfmt, "-s", "%dx%d" % (w, h),
                                "-r", str(vfps), "-i", "-", "-vf", "vflip"] + enc_args + ["-pix_fmt", "yuv420p", str(silent)],
                               stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=enc_log, creationflags=_NOWIN)

        def enc_failed():
            try:
                enc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
            enc_log.flush()
            return ConvertError("The video encoder (%s) stopped: %s" % (encoder, _tail(tmp / "ffmpeg.log") or "no details"))
        conn.settimeout(120)
        pk = struct.Struct("<ddBHHI")
        buf = bytearray(w * h * bpp)
        t0 = time.time()
        while True:
            if cancel():
                raise Cancelled("Cancelled.")
            head = _recv_exact(conn, pk.size)
            if head is None:
                break
            ms, rms, playing, hits, misses, nbytes = pk.unpack(head)
            if not (-1e7 < ms < 1e8) or nbytes != len(buf):
                raise ConvertError("The frame stream from the game went out of sync (frame %d)." % len(frames))
            if _recv_exact(conn, len(buf), buf) is None:
                break
            try:
                enc.stdin.write(buf)
            except OSError:
                raise enc_failed()
            i = len(frames)
            frames.append((ms, playing))
            if hits:
                hit_frames.append((i, hits))
            if i % 10 == 0:
                done = i / vfps
                el = max(time.time() - t0, 1e-6)
                progress(min(0.9 * done / expect_s, 0.9), "Rendering %.0fs of ~%.0fs (%.1fx real time)" % (done, expect_s, done / el))
            if max_seconds and i / vfps >= max_seconds:
                break
        try:
            enc.stdin.close()
        except OSError:
            raise enc_failed()
        if enc.wait() != 0:
            raise enc_failed()
        conn.close()
    except BaseException:
        if enc is not None:
            try:
                enc.stdin.close()
            except Exception:
                pass
            enc.kill()
        if game.poll() is None:
            game.kill()
        raise
    finally:
        try:
            game.wait(timeout=15)
        except subprocess.TimeoutExpired:
            game.kill()
        log.close()
        if enc_log is not None:
            enc_log.close()
        srv.close()

    try:
        err = game_error()
        if err:
            raise ConvertError(err)
        if not frames:
            raise ConvertError("No frames were rendered.")
        total_s = len(frames) / vfps
        out.parent.mkdir(parents=True, exist_ok=True)
        if not audio or not (tmp / "meta.json").exists():
            shutil.move(str(silent), out)
        else:
            progress(0.93, "Building the soundtrack...")
            meta = json.loads((tmp / "meta.json").read_text())
            wav = _build_audio(tmp, ffmpeg, meta, frames, hit_frames, vfps, total_s, raw_volume)
            progress(0.97, "Joining video and audio...")
            _run([ffmpeg, "-y", "-v", "error", "-i", str(silent), "-i", str(wav), "-c:v", "copy", "-c:a", "aac",
                  "-b:a", "192k", "-movflags", "+faststart", "-shortest", str(out)])
        progress(1.0, "Done: %s (%.1fs)" % (out.name, total_s))
        return out
    finally:
        pass
