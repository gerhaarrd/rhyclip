#!/usr/bin/env python3
"""Command line for ReplayToMP4:  python replay2mp4.py replay.(sspre|rhr) [--map map.(rhm|sspm)] | --autoplay map.(rhm|sspm) [--speed 1.25] [-o out.mp4] [--resolution 1920x1080] [--fps 60] [--view]"""
import argparse, sys
import converter


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("replay", nargs="+", help="one or more replays: .sspre (Chromia) or .rhr (Rhythia); with --autoplay: maps (.rhm / .sspm)")
    ap.add_argument("--autoplay", action="store_true", help="showcase: a smooth autoplay of the map(s) instead of a replay")
    ap.add_argument("--speed", type=float, default=None, help="autoplay speed, e.g. 1.25 (default 1.0)")
    ap.add_argument("--map", help="the map (.rhm or .sspm) to play it on, when it isn't installed in the game")
    ap.add_argument("--settings", default="auto", help="whose look to use: auto (a .rhr gets your Rhythia settings, a .sspre your Chromia ones), chromia, rhythia (CapoRhythia's config) or the path of a Rhythia settings file (.rhs / config .json)")
    ap.add_argument("-o", "--output", help="output .mp4 (only with one replay; default: next to the replay)")
    ap.add_argument("--resolution", default="1920x1080")
    ap.add_argument("--fps", type=int, default=60)
    ap.add_argument("--crf", type=int, default=18, help="quality, lower = better (default 18)")
    ap.add_argument("--preset", default="medium")
    ap.add_argument("--encoder", default="libx264", help="e.g. h264_nvenc for an NVIDIA GPU")
    ap.add_argument("--raw-volume", action="store_true", help="use the volumes of the player's settings")
    ap.add_argument("--no-audio", action="store_true")
    ap.add_argument("--max-seconds", type=float, default=0, help="stop after this much video (testing)")
    ap.add_argument("--view", action="store_true", help="watch it in the replay viewer (real time, speed control, analyzer) "
                    "instead of making a video; --resolution is the window size (default 1280x720)")
    a = ap.parse_args()
    if a.view:
        if len(a.replay) > 1:
            sys.exit("--view opens one replay at a time")
        try:
            converter.view(a.replay[0], map_file=a.map, settings=a.settings, autoplay=a.autoplay,
                           speed=a.speed if a.autoplay else None,
                           resolution=a.resolution if a.resolution != "1920x1080" else "1280x720",
                           progress=lambda f, t: print(t))
        except converter.ConvertError as e:
            sys.exit("error: %s" % e)
        return
    if a.output and len(a.replay) > 1:
        sys.exit("-o works with a single replay")
    bad = 0
    for r in a.replay:
        print(r)
        last = [""]

        def progress(f, t):
            line = "  %3d%%  %s" % (f * 100, t)
            if line != last[0]:
                print(line.ljust(78), end="\r" if f < 1 else "\n", flush=True)
                last[0] = line
        try:
            converter.convert(r, a.output, a.resolution, a.fps, a.crf, a.preset, a.encoder, a.raw_volume,
                              not a.no_audio, a.max_seconds, progress, map_file=a.map, settings=a.settings,
                              autoplay=a.autoplay, speed=a.speed if a.autoplay else None)
        except converter.ConvertError as e:
            print("\n  error: %s" % e)
            bad += 1
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
