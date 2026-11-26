"""Rebuilds ./engine from a Chromia (Rhythia) checkout, so the app follows game updates.

    python sync_engine.py [path/to/Chromia]        (default: ../Chromia)

1. copies the project (without .git, builds, mobile exports),
2. applies engine-hooks/render-hooks.patch (the few lines that let the game render a replay to
   video: fixed time step per frame, no scrub bar, no network) and adds ReplayRender.gd,
3. runs the Godot editor once to build the .import cache (about a minute).
Needs git on PATH (for `git apply`). The Chromia checkout itself is never modified.
"""
import os, re, shutil, subprocess, sys, time
from pathlib import Path
import converter

HERE = Path(__file__).resolve().parent
# not needed to play a replay (VR, Discord, native file dialogs): about 50 MB
PRUNE = ["addons/discord_game_sdk", "addons/native_dialogs", "addons/godot-openvr", "discord-game-sdk-godot.dll",
         "discord_game_sdk.dll", "libgodot_openvr.dll", "libnativedialogs.dll", "openvr_api.dll"]
SKIP = {".git", ".github", "android", "ios", "build", "web", "docs", ".import", ".godot"}


def prune_imported_sources(root):
    """Deletes the source of every imported asset (png, obj, ...): the game reads the imported copy in
    .import/, and the official builds don't ship the sources either. Lossless (checked resource by
    resource: same textures, meshes, scenes). About 70 MB."""
    n = total = 0
    for d, _dirs, files in os.walk(root):
        if os.path.relpath(d, root).startswith(".import"):
            continue
        for f in files:
            if not f.endswith(".import"):
                continue
            src = os.path.join(d, f[:-7])
            if not os.path.exists(src):
                continue
            t = open(os.path.join(d, f), encoding="utf-8", errors="replace").read()
            m = re.search(r'^path="res://([^"]+)"', t, re.M)
            imp = re.search(r'^importer="([^"]+)"', t, re.M)
            if not m or not imp or imp.group(1) in ("keep", "skip") or not os.path.exists(os.path.join(root, m.group(1))):
                continue
            total += os.path.getsize(src)
            os.remove(src)
            n += 1
    print("removed %d imported sources (%.0f MB)" % (n, total / 1048576))


def main():
    src = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else HERE.parent / "Chromia"
    if not (src / "project.godot").exists():
        sys.exit("not a Chromia project: %s" % src)
    godot = converter.godot_path()
    if not godot or not shutil.which("git"):
        sys.exit("need Godot in ./bin and git on PATH")
    dst = converter.ENGINE
    if dst.exists():
        print("removing the old engine...")
        shutil.rmtree(dst)
    print("copying %s ..." % src)
    shutil.copytree(src, dst, ignore=lambda d, names: [n for n in names if n in SKIP and Path(d) == src])
    (dst / "CLAUDE.md").unlink(missing_ok=True)
    for rel in PRUNE:
        t = dst / rel
        shutil.rmtree(t) if t.is_dir() else t.unlink(missing_ok=True)
    print("applying the render hooks...")
    r = subprocess.run(["git", "apply", "--whitespace=nowarn", str(HERE / "engine-hooks" / "render-hooks.patch")], cwd=dst,
                       capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit("The hooks no longer apply to this version of the game (it changed those lines):\n%s\n"
                 "Update engine-hooks/render-hooks.patch for the new code." % r.stderr)
    shutil.copy(HERE / "engine-hooks" / "ReplayRender.gd", dst / "scripts" / "ReplayRender.gd")
    shutil.copy(HERE / "engine-hooks" / "ReplayAnalyzer.gd", dst / "scripts" / "ReplayAnalyzer.gd")
    shutil.copy(HERE / "engine-hooks" / "Smooth.gd", dst / "scripts" / "cursordance" / "Smooth.gd")
    print("importing the project (about a minute)...")
    p = subprocess.Popen([godot, "--no-window", "--editor", "--path", str(dst)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    prev, stable = -1, 0
    try:
        for _ in range(180):
            time.sleep(5)
            n = len(list((dst / ".import").glob("*"))) if (dst / ".import").exists() else 0
            stable = stable + 1 if n > 0 and n == prev else 0
            prev = n
            if stable >= 8:
                break
    finally:
        p.kill()
    prune_imported_sources(dst)
    print("done: %d imported files." % prev)


if __name__ == "__main__":
    main()
