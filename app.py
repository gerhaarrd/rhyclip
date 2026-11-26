"""Rhyclip: pick a Rhythia / Chromia replay (.rhr / .sspre) or a map, get an MP4 of it as the game shows it."""
import os, queue, subprocess, sys, threading, tkinter
from pathlib import Path
from tkinter import filedialog

import customtkinter as ctk
from PIL import Image

import converter
import ui_art
from formats import looks, rhr, rhr_to_sspre

ctk.set_appearance_mode("dark")

# palette: warm graphite, one coral accent (the record button) kept for the main action
BG, CARD, LINE = "#111013", "#19181c", "#2b2a30"
FIELD, FIELD_LINE = "#0e0d10", "#302f36"
BTN, BTN_HOVER = "#232227", "#2e2d33"
SELECTED, SELECTED_HOVER = "#3a3940", "#45444c"
TEXT, MUTED, FAINT = "#f4f2ef", "#a5a2a8", "#6f6c74"
ACCENT, ACCENT_HI, ON_ACCENT = "#ff6a3d", "#ff855f", "#1a100c"
OK, WARN, ERR = "#7fd6a4", "#ffc266", "#ff7b72"
FONT = "Segoe UI"

RESOLUTIONS = {"720p": "1280x720", "1080p": "1920x1080", "1440p": "2560x1440", "4K": "3840x2160"}
HERO_HEIGHT = 120
NO_LOOK = "No imported look"
MAX_W, MAX_H = 1180, 770      # on a bigger window the page stays this size, centred
GAP = 12
RADIUS = 8


def font(size, weight="normal"):
    return ctk.CTkFont(family=FONT, size=size, weight=weight)


class Section(ctk.CTkFrame):
    """A panel with a small label at its top."""

    def __init__(self, master, title, hint=None):
        super().__init__(master, fg_color=CARD, border_color=LINE, border_width=1, corner_radius=RADIUS)
        head = ctk.CTkFrame(self, fg_color="transparent")
        head.pack(fill="x", padx=16, pady=(12, 0))
        self.title_lbl = ctk.CTkLabel(head, text=title.upper(), font=font(11, "bold"), text_color=MUTED, height=20)
        self.title_lbl.pack(side="left")
        self.hint_lbl = ctk.CTkLabel(head, text=hint or "", font=font(12), text_color=FAINT, height=20)
        self.hint_lbl.pack(side="left", padx=(10, 0))
        self.body = ctk.CTkFrame(self, fg_color="transparent")
        self.body.pack(fill="x", padx=16, pady=(8, 14))


class App(ctk.CTk):
    def __init__(self):
        super().__init__(fg_color=BG)
        self.title("Rhyclip")
        icon = ui_art.ASSETS / "icon.ico"
        if icon.exists():
            try:
                self.iconbitmap(str(icon))
            except tkinter.TclError:
                pass
        height = min(MAX_H, self.winfo_screenheight() - 90)
        self.geometry("1120x%d" % height)
        self.minsize(960, 600)
        self.q = queue.Queue()
        self.worker = None
        self.cancel_flag = False
        self.last_output = None

        self.replay_var = ctk.StringVar()
        self.map_var = ctk.StringVar()
        self.out_var = ctk.StringVar()

        # ── hero: fixed at the top, cut from a wide picture to fit the window ──
        self.hero_full = Image.open(ui_art.ASSETS / "hero.png").convert("RGB")
        self.page = ctk.CTkFrame(self, fg_color="transparent", corner_radius=0)
        self.page.pack(fill="both", expand=True)
        self.hero = ctk.CTkLabel(self.page, text="", height=HERO_HEIGHT, fg_color=BG)
        self.hero.pack(fill="x")
        self._hero_w = 0
        self._hero_job = None
        self.bind("<Configure>", self._hero_resize, add=True)

        # ── the action bar stays at the bottom; the cards scroll between the two if the window is short ──
        foot = ctk.CTkFrame(self.page, fg_color=CARD, border_color=LINE, border_width=1, corner_radius=RADIUS)
        foot.pack(side="bottom", fill="x", padx=(20, 28), pady=(8, 18))
        foot.grid_columnconfigure(0, weight=1)
        left = ctk.CTkFrame(foot, fg_color="transparent")
        left.grid(row=0, column=0, sticky="ew", padx=(18, 16), pady=14)
        top = ctk.CTkFrame(left, fg_color="transparent")
        top.pack(fill="x")
        self.status = ctk.CTkLabel(top, text="Pick a replay to start.", font=font(13), text_color=MUTED, anchor="w",
                                   justify="left", wraplength=540)
        self.status.pack(side="left", fill="x", expand=True)
        self.pct = ctk.CTkLabel(top, text="", font=font(13, "bold"), text_color=TEXT)
        self.pct.pack(side="right")
        self.bar = ctk.CTkProgressBar(left, height=6, corner_radius=3, progress_color=LINE, fg_color=LINE)
        self.bar.set(0)
        self.bar.pack(fill="x", pady=(8, 2))
        self.open_btn = ctk.CTkButton(foot, text="Show in folder", height=48, width=130, corner_radius=RADIUS, font=font(13, "bold"),
                                      fg_color=BTN, hover_color=BTN_HOVER, border_width=1, border_color=LINE,
                                      text_color=TEXT, command=self.show_output)
        self.watch_btn = ctk.CTkButton(foot, text="Watch", width=140, height=48, corner_radius=RADIUS, font=font(14, "bold"),
                                       fg_color=BTN, hover_color=BTN_HOVER, border_width=1, border_color=LINE,
                                       text_color=TEXT, text_color_disabled=FAINT, command=self.watch)
        self.watch_btn.grid(row=0, column=2, sticky="e", padx=(0, 10), pady=14)
        self.button = ctk.CTkButton(foot, text="Convert", width=210, height=48, corner_radius=RADIUS, font=font(15, "bold"),
                                    fg_color=ACCENT, hover_color=ACCENT_HI, text_color=ON_ACCENT, command=self.start)
        self.button.grid(row=0, column=3, sticky="e", padx=(0, 14), pady=14)

        wrap = ctk.CTkScrollableFrame(self.page, fg_color="transparent", corner_radius=0, scrollbar_button_color=BG,
                                      scrollbar_button_hover_color=LINE)
        wrap.pack(fill="both", expand=True, padx=(20, 12))

        # ── mode ──
        self.mode = "replay"
        self.mode_seg = self._seg(wrap, ["Replay to video", "Autoplay showcase"], self._set_mode, height=36, size=13)
        self.mode_seg.configure(width=340, dynamic_resizing=False)
        self.mode_seg.set("Replay to video")
        self.mode_seg.pack(anchor="w", pady=(2, GAP))

        # ── files: what goes in, what comes out ──
        c = Section(wrap, "Files")
        c.pack(fill="x", pady=(0, GAP))
        self.source_row, self.source_lbl, self.source_hint = self._file_row(
            c.body, self.replay_var, "Choose a replay (.rhr or .sspre)…", self.pick_replay, "Replay")
        self.info = ctk.CTkLabel(c.body, text="", font=font(12), text_color=FAINT, anchor="w", justify="left", wraplength=900)
        self.map_row = self._file_row(c.body, self.map_var, "Optional: .rhm or .sspm, only if the replay's map isn't found",
                                      self.pick_map, "Map")[0]
        self.map_row.pack_configure(pady=(8, 0))
        self.save_row = self._file_row(c.body, self.out_var, "video.mp4", self.pick_output, "Save as")[0]
        self.save_row.pack_configure(pady=(8, 0))

        # ── options: two columns of the same height ──
        cols = ctk.CTkFrame(wrap, fg_color="transparent")
        cols.pack(fill="x")
        cols.grid_columnconfigure((0, 1), weight=1, uniform="col")
        cols.grid_rowconfigure(0, weight=1)

        c = Section(cols, "Video")
        c.grid(row=0, column=0, rowspan=2, sticky="nsew", padx=(0, GAP // 2))
        grid = c.body
        grid.grid_columnconfigure(1, weight=1)

        def row(r, label):
            lbl = ctk.CTkLabel(grid, text=label, font=font(13), text_color=MUTED, anchor="w", width=84)
            lbl.grid(row=r, column=0, sticky="w", pady=5)
            return lbl

        row(0, "Resolution")
        self.res_seg = self._seg(grid, list(RESOLUTIONS))
        self.res_seg.set("1080p")
        self.res_seg.grid(row=0, column=1, sticky="ew", pady=5)
        row(1, "Frame rate")
        self.fps_seg = self._seg(grid, ["30", "60", "120"])
        self.fps_seg.set("60")
        self.fps_seg.grid(row=1, column=1, sticky="ew", pady=5)
        row(2, "Encoder")
        self.enc_seg = self._seg(grid, ["CPU (x264)", "NVIDIA GPU"])
        self.enc_seg.set("CPU (x264)")
        self.enc_seg.grid(row=2, column=1, sticky="ew", pady=5)
        self.speed_lbl = row(3, "Speed")
        self.speed_seg = self._seg(grid, ["0.75x", "0.8x", "0.87x", "1x", "1.15x", "1.25x", "1.35x", "1.45x"], size=11)
        self.speed_seg.set("1x")
        self.speed_seg.grid(row=3, column=1, sticky="ew", pady=5)
        self.speed_lbl.grid_remove()
        self.speed_seg.grid_remove()
        row(4, "Quality")
        q = ctk.CTkFrame(grid, fg_color="transparent")
        q.grid(row=4, column=1, sticky="ew", pady=5)
        q.grid_columnconfigure(0, weight=1)
        self.crf = ctk.CTkSlider(q, from_=28, to=12, number_of_steps=16, command=self._quality_label, height=16,
                                 progress_color=ACCENT, button_color=TEXT, button_hover_color="#ffffff", fg_color=LINE)
        self.crf.set(18)
        self.crf.grid(row=0, column=0, sticky="ew", padx=(0, 12))
        self.q_label = ctk.CTkLabel(q, text="", font=font(12, "bold"), text_color=TEXT, width=118, anchor="e")
        self.q_label.grid(row=0, column=1)
        self._quality_label(18)

        c = Section(cols, "Look", "whose settings the video uses")
        c.grid(row=0, column=1, sticky="nsew", padx=(GAP // 2, 0), pady=(0, GAP))
        self.look_seg = self._seg(c.body, ["Auto", "Chromia", "Rhythia"], self._look_hint)
        self.look_seg.set("Auto")
        self.look_seg.pack(fill="x")
        self.look_hint = ctk.CTkLabel(c.body, text="", font=font(12), text_color=FAINT, anchor="w", justify="left", wraplength=500)
        self.look_hint.pack(fill="x", pady=(6, 8))
        row_ = ctk.CTkFrame(c.body, fg_color="transparent")
        row_.pack(fill="x")
        self.look_menu = ctk.CTkOptionMenu(row_, values=[NO_LOOK], command=self._look_picked, height=38, corner_radius=RADIUS,
                                           font=font(13), dropdown_font=font(13), fg_color=FIELD, button_color=BTN,
                                           button_hover_color=BTN_HOVER, text_color=TEXT, dropdown_fg_color=CARD,
                                           dropdown_hover_color=BTN_HOVER, dropdown_text_color=TEXT, dynamic_resizing=False)
        self.look_menu.pack(side="left", fill="x", expand=True)
        self._small_btn(row_, "Import look", self.import_look, 104).pack(side="left", padx=(8, 0))
        self.remove_btn = self._small_btn(row_, "Remove", self.remove_look, 78)
        self._refresh_looks()
        self._look_hint("Auto")

        c = Section(cols, "Audio")
        c.grid(row=1, column=1, sticky="ew", padx=(GAP // 2, 0))
        self.audio_var = ctk.BooleanVar(value=True)
        self.raw_var = ctk.BooleanVar(value=False)
        sw = ctk.CTkFrame(c.body, fg_color="transparent")
        sw.pack(anchor="w")
        for text, var in (("Song + hit sounds", self.audio_var), ("My in-game volumes", self.raw_var)):
            ctk.CTkSwitch(sw, text=text, variable=var, font=font(13), text_color=MUTED, progress_color=ACCENT,
                          button_color=TEXT, button_hover_color="#ffffff", fg_color=LINE).pack(side="left", padx=(0, 24))

        self.protocol("WM_DELETE_WINDOW", self.close)
        self.after(100, self.poll)

        problems = []
        if not converter.godot_path() or not converter.ffmpeg_path():
            problems.append("Godot / ffmpeg not found in the bin folder.")
        if not (converter.ENGINE / ".import").exists():
            problems.append("The engine isn't imported yet: run sync_engine.py.")
        if problems:
            self.set_status(" ".join(problems), ERR)
            self.button.configure(state="disabled", fg_color=BTN, text_color_disabled=FAINT)
            self.watch_btn.configure(state="disabled")

    # ── small pieces ──
    def _hero_resize(self, event):
        if event.widget is self and self._hero_job is None:
            self._hero_job = self.after(60, self._hero_draw)

    def _hero_draw(self):
        self._hero_job = None
        scale = self.hero._get_widget_scaling()
        win_w, win_h = int(self.winfo_width() / scale), int(self.winfo_height() / scale)
        if win_w < 100:
            return
        w = min(win_w, MAX_W)
        self.page.pack(fill="both", expand=True, padx=(win_w - w) // 2, pady=max(0, (win_h - MAX_H) // 2))
        if w == self._hero_w:
            return
        self._hero_w = w
        full = self.hero_full
        cut = min(w * 2, full.size[0])           # the picture is at 2x
        self.hero.configure(image=ctk.CTkImage(light_image=full.crop((0, 0, cut, full.size[1])), size=(w, HERO_HEIGHT)))

    def _seg(self, parent, values, command=None, height=34, size=12):
        return ctk.CTkSegmentedButton(parent, values=values, command=command, font=font(size, "bold"), height=height,
                                      fg_color=FIELD, unselected_color=FIELD, unselected_hover_color=BTN_HOVER,
                                      selected_color=SELECTED, selected_hover_color=SELECTED_HOVER, text_color=TEXT,
                                      corner_radius=RADIUS, border_width=2)

    def _file_row(self, parent, var, placeholder, command, label=None):
        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.pack(fill="x")
        lbl = None
        if label:
            lbl = ctk.CTkLabel(row, text=label, font=font(13), text_color=MUTED, anchor="w", width=72)
            lbl.pack(side="left")
        entry = ctk.CTkEntry(row, textvariable=var, height=38, corner_radius=RADIUS, font=font(13), fg_color=FIELD,
                             border_color=FIELD_LINE, border_width=1, text_color=TEXT)
        entry.pack(side="left", fill="x", expand=True)
        # (CTkEntry shows no placeholder when it has a textvariable: this one sits over the empty field)
        hint = ctk.CTkLabel(entry, text=placeholder, font=font(13), text_color=FAINT, fg_color=FIELD, height=26)
        hint.bind("<Button-1>", lambda e: entry.focus(), add=True)

        def show_hint(*_):
            if var.get():
                hint.place_forget()
            else:
                hint.place(x=12, rely=0.5, anchor="w")
        var.trace_add("write", show_hint)
        show_hint()
        ctk.CTkButton(row, text="Browse", width=84, height=38, corner_radius=RADIUS, font=font(13, "bold"), fg_color=BTN,
                      hover_color=BTN_HOVER, border_width=1, border_color=LINE, text_color=TEXT, command=command
                      ).pack(side="left", padx=(8, 0))
        return row, lbl, hint

    def set_info(self, text="", color=MUTED):
        """The line about the chosen file, under its row: only there when it has something to say."""
        self.info.configure(text=text, text_color=color)
        if text:
            self.info.pack(fill="x", padx=(72, 0), pady=(6, 0), after=self.source_row)
        else:
            self.info.pack_forget()

    def _look_hint(self, v):
        self.look_hint.configure(text={
            "Auto": "A .rhr uses your Rhythia settings, a .sspre your Chromia settings.",
            "Chromia": "Your Chromia settings and background. Needs Chromia installed.",
            "Rhythia": "Your Rhythia settings on a plain black background. Works without Chromia."}[v], text_color=FAINT)
        if self.look_menu.get() != NO_LOOK:
            self.look_menu.set(NO_LOOK)
            self.remove_btn.pack_forget()

    # ── imported looks ──
    def _small_btn(self, parent, text, command, width):
        return ctk.CTkButton(parent, text=text, width=width, height=38, corner_radius=RADIUS, font=font(13, "bold"), fg_color=BTN,
                             hover_color=BTN_HOVER, border_width=1, border_color=LINE, text_color=TEXT, command=command)

    def _refresh_looks(self, pick=None):
        self.look_menu.configure(values=[NO_LOOK] + looks.names())
        self.look_menu.set(pick or NO_LOOK)
        self._look_picked(pick or NO_LOOK)

    def _look_picked(self, name):
        if name == NO_LOOK:
            self.remove_btn.pack_forget()
            self._look_hint(self.look_seg.get())
        else:
            self.remove_btn.pack(side="left", padx=(8, 0))
            self.look_hint.configure(text="%s: %s." % (name, looks.summary(name)), text_color=MUTED)

    def import_look(self):
        start = Path(os.environ.get("APPDATA", "~")).expanduser() / "CapoRhythia"
        p = filedialog.askopenfilename(title="Import a look", initialdir=str(start) if start.exists() else None,
                                       filetypes=[("Rhythia looks", "*.rhs *.json"), ("All files", "*.*")])
        if not p:
            return
        try:
            self._refresh_looks(looks.import_look(p))
            self.set_status("Look imported.", OK)
        except ValueError as e:
            self.set_status("Couldn't import that look: %s" % e, ERR)

    def remove_look(self):
        name = self.look_menu.get()
        if name != NO_LOOK:
            looks.remove(name)
            self._refresh_looks()
            self.set_status("Look removed: %s." % name)

    def _quality_label(self, v):
        crf = int(round(float(v)))
        name = "Maximum" if crf <= 14 else "Very high" if crf <= 18 else "High" if crf <= 22 else "Medium" if crf <= 25 else "Small file"
        self.q_label.configure(text="%s  ·  CRF %d" % (name, crf))

    def set_bar(self, v):
        # (at 0 the bar would still paint a coral dot)
        self.bar.configure(progress_color=ACCENT if v > 0 else LINE)
        self.bar.set(v)

    def set_status(self, text, color=MUTED):
        self.status.configure(text=text, text_color=color)

    # ── mode: a replay to video, or a smooth autoplay showcase of a map ──
    def _set_mode(self, value):
        self.mode = "autoplay" if value.startswith("Autoplay") else "replay"
        self.replay_var.set("")
        self.out_var.set("")
        self.set_info()
        if self.mode == "autoplay":
            self.source_lbl.configure(text="Map")
            self.source_hint.configure(text="Choose a map (.rhm or .sspm): a smooth autoplay plays it, no replay needed")
            self.map_row.pack_forget()
            self.speed_lbl.grid()
            self.speed_seg.grid()
            self.set_status("Pick a map to show.")
        else:
            self.source_lbl.configure(text="Replay")
            self.source_hint.configure(text="Choose a replay (.rhr or .sspre)…")
            self.map_row.pack(fill="x", pady=(8, 0), before=self.save_row)
            self.speed_lbl.grid_remove()
            self.speed_seg.grid_remove()
            self.set_status("Pick a replay to start.")

    def pick_map_to_show(self):
        capo = Path(os.environ.get("APPDATA", "~")).expanduser() / "CapoRhythia" / "exports"
        maps = converter.DEFAULT_REPLAYS.parent / "maps"
        start = capo if capo.exists() else maps if maps.exists() else Path.home()
        p = filedialog.askopenfilename(title="Choose a map", initialdir=str(start),
                                       filetypes=[("Maps", "*.rhm *.sspm"), ("All files", "*.*")])
        if p:
            self.replay_var.set(p)
            self.out_var.set(str(Path(p).with_name(Path(p).stem + " (showcase).mp4")))
            try:
                notes = rhr_to_sspre.notes_of(p)
                secs = notes[-1][2] / 1000 if notes else 0
                self.set_info("%s    ·    %d notes    ·    ~%d:%02d" % (Path(p).stem, len(notes), secs // 60, secs % 60))
            except Exception:
                self.set_info("This doesn't look like a valid map.", ERR)

    # ── choosing files ──
    def pick_replay(self):
        if self.mode == "autoplay":
            return self.pick_map_to_show()
        capo = Path(os.environ.get("APPDATA", "~")).expanduser() / "CapoRhythia" / "exports"
        start = converter.DEFAULT_REPLAYS if converter.DEFAULT_REPLAYS.exists() else capo if capo.exists() else Path.home()
        p = filedialog.askopenfilename(title="Choose a replay", initialdir=str(start),
                                       filetypes=[("Replays", "*.rhr *.sspre"), ("All files", "*.*")])
        if p:
            self.replay_var.set(p)
            self.out_var.set(str(Path(p).with_suffix(".mp4")))
            self.describe(p)

    def describe(self, p):
        """What the file is, and whether its map is there (Rhythia replays name their map)."""
        p = Path(p)
        try:
            if p.suffix.lower() == ".rhr":
                r = rhr.parse(p)
                secs = r["records"][-1][1] / 1000 / (r["speed"] or 1) if r["records"] else 0
                found = rhr_to_sspre.find_map(r["map_id"], [p.parent]) if not self.map_var.get() else self.map_var.get()
                txt = "Rhythia replay by %s    ·    ~%d:%02d    ·    %s" % (r["player"], secs // 60, secs % 60, r["map_id"])
                if found:
                    self.set_info(txt)
                else:
                    self.set_info(txt + "\nThat map isn't installed: pick its .rhm or .sspm in the Map field below.", WARN)
                return
            info = converter.read_header(p)
        except Exception:
            info = None
        if info is None:
            self.set_info("This doesn't look like a valid replay.", ERR)
        else:
            self.set_info("~%d:%02d    ·    %s" % (info["end_ms"] // 60000, info["end_ms"] // 1000 % 60, info["id"].rsplit(".", 1)[0]))

    def pick_map(self):
        p = filedialog.askopenfilename(title="Choose the map", filetypes=[("Maps", "*.rhm *.sspm"), ("All files", "*.*")])
        if p:
            self.map_var.set(p)
            if self.replay_var.get():
                self.describe(self.replay_var.get())

    def pick_output(self):
        p = filedialog.asksaveasfilename(title="Save video as", defaultextension=".mp4", filetypes=[("MP4 video", "*.mp4")],
                                         initialfile=Path(self.out_var.get() or "replay.mp4").name,
                                         initialdir=str(Path(self.out_var.get()).parent) if self.out_var.get() else None)
        if p:
            self.out_var.set(p)

    # ── converting ──
    def set_busy(self, busy):
        if busy:
            self.button.configure(text="Cancel", fg_color=BTN, hover_color=BTN_HOVER, text_color=TEXT, command=self.cancel)
            self.watch_btn.configure(state="disabled")
            self.open_btn.grid_forget()
        else:
            self.button.configure(text="Convert", fg_color=ACCENT, hover_color=ACCENT_HI, text_color=ON_ACCENT, command=self.start)
            self.watch_btn.configure(state="normal")

    def _source(self):
        replay = self.replay_var.get().strip().strip('"')
        if not replay:
            self.set_status("Choose a map first." if self.mode == "autoplay" else "Choose a replay first.", ERR)
        return replay

    def _look_choice(self):
        return "look:" + self.look_menu.get() if self.look_menu.get() != NO_LOOK else self.look_seg.get().lower()

    # ── watching: the replay viewer (the game in a window, real time, speed control, analyzer) ──
    def watch(self):
        replay = self._source()
        if not replay:
            return
        kwargs = dict(map_file=self.map_var.get().strip().strip('"') or None, settings=self._look_choice())
        if self.mode == "autoplay":
            kwargs.update(autoplay=True, map_file=None, speed=float(self.speed_seg.get().rstrip("x")))
        self.cancel_flag = False
        self.watch_btn.configure(text="Close viewer", command=self.cancel)
        self.button.configure(state="disabled", fg_color=BTN, text_color_disabled=FAINT)
        self.set_bar(0)
        self.pct.configure(text="")
        self.set_status("Opening the viewer…")

        def run():
            try:
                converter.view(replay, progress=lambda f, t: self.q.put(("view", t)), cancel=lambda: self.cancel_flag, **kwargs)
                self.q.put(("view_end", None))
            except converter.Cancelled:
                self.q.put(("view_end", None))
            except converter.ConvertError as e:
                self.q.put(("view_end", str(e)))
            except Exception as e:  # a bug: show it instead of dying silently
                self.q.put(("view_end", "%s: %s" % (type(e).__name__, e)))
        self.worker = threading.Thread(target=run, daemon=True)
        self.worker.start()

    def _view_ended(self, error):
        self.watch_btn.configure(text="Watch", command=self.watch)
        self.button.configure(state="normal", fg_color=ACCENT, text_color=ON_ACCENT)
        if error:
            self.set_status("Error: %s" % error, ERR)
        else:
            self.set_status("Viewer closed.")

    def start(self):
        replay = self._source()
        if not replay:
            return
        out = self.out_var.get().strip().strip('"') or None
        enc = "h264_nvenc" if self.enc_seg.get() == "NVIDIA GPU" else "libx264"
        kwargs = dict(output=out, resolution=RESOLUTIONS[self.res_seg.get()], fps=int(self.fps_seg.get()),
                      crf=int(round(self.crf.get())), encoder=enc, raw_volume=self.raw_var.get(), audio=self.audio_var.get(),
                      map_file=self.map_var.get().strip().strip('"') or None, settings=self._look_choice())
        if self.mode == "autoplay":
            kwargs["autoplay"] = True
            kwargs["map_file"] = None
            kwargs["speed"] = float(self.speed_seg.get().rstrip("x"))
        self.cancel_flag = False
        self.set_bar(0)
        self.pct.configure(text="")
        self.set_status("Starting…")
        self.set_busy(True)

        def run():
            try:
                p = converter.convert(replay, progress=lambda f, t: self.q.put(("p", f, t)), cancel=lambda: self.cancel_flag, **kwargs)
                self.q.put(("done", str(p)))
            except converter.Cancelled:
                self.q.put(("cancelled",))
            except converter.ConvertError as e:
                self.q.put(("error", str(e)))
            except Exception as e:  # a bug: show it instead of dying silently
                self.q.put(("error", "%s: %s" % (type(e).__name__, e)))
        self.worker = threading.Thread(target=run, daemon=True)
        self.worker.start()

    def cancel(self):
        self.cancel_flag = True
        self.set_status("Cancelling…")

    def poll(self):
        try:
            while True:
                m = self.q.get_nowait()
                if m[0] == "view":
                    if m[1].startswith("Opening"):
                        self.set_status("Viewer open. Space: play / pause, the bar at the bottom: seek and speed, "
                                        "arrows: seek 5 s / speed, Tab: hide the analyzer.", OK)
                    else:
                        self.set_status(m[1])
                elif m[0] == "view_end":
                    self._view_ended(m[1])
                elif m[0] == "p":
                    self.set_bar(m[1])
                    self.pct.configure(text="%d%%" % round(m[1] * 100))
                    self.set_status(m[2])
                elif m[0] == "done":
                    self.last_output = m[1]
                    self.set_bar(1)
                    self.pct.configure(text="100%")
                    self.set_status("Done: %s" % Path(m[1]).name, OK)
                    self.set_busy(False)
                    self.open_btn.grid(row=0, column=1, padx=(0, 10), pady=14)
                elif m[0] == "cancelled":
                    self.set_bar(0)
                    self.pct.configure(text="")
                    self.set_status("Cancelled.")
                    self.set_busy(False)
                elif m[0] == "error":
                    self.set_bar(0)
                    self.pct.configure(text="")
                    self.set_status("Error: %s" % m[1], ERR)
                    self.set_busy(False)
        except queue.Empty:
            pass
        self.after(100, self.poll)

    def show_output(self):
        if self.last_output and sys.platform == "win32":
            subprocess.Popen(["explorer", "/select,", os.path.normpath(self.last_output)])

    def close(self):
        self.cancel_flag = True
        if self.worker and self.worker.is_alive():
            self.worker.join(timeout=10)  # lets convert() stop the game and ffmpeg
        self.destroy()


if __name__ == "__main__":
    App().mainloop()
