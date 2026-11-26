"""Application de l'écran AKP02 : icône dans la zone de notification + fenêtre de configuration.

Lancée sans argument (au démarrage de Windows), elle se place dans la zone de notification et affiche le mode choisi.
Avec --config, ou au tout premier lancement, elle ouvre aussi la fenêtre de configuration. Un second lancement
ne crée pas de doublon : il demande à celle qui tourne d'ouvrir sa fenêtre.
"""
from __future__ import annotations

import json
import logging
import logging.handlers
import os
import queue
import socket
import sys
import threading
import time
import traceback
import webbrowser
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import paths  # noqa: E402  (emplacements valables aussi dans AKP02.exe)

os.chdir(paths.DATA)
CONFIG = paths.CONFIG
SETTINGS_FILE = CONFIG / "settings.json"
LOGS = paths.LOGS
PORT = 47302  # un seul exemplaire : le second envoie « show » au premier sur ce port local
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "AKP02"

DEFAULTS = {"mode": "discord", "brightness": 80, "image": "", "animation": "", "fit": "Recadrer", "autostart": True,
            "sc_auto_switch": True}

LOGS.mkdir(parents=True, exist_ok=True)
log = logging.getLogger("akp02")
log.setLevel(logging.INFO)
_h = logging.handlers.RotatingFileHandler(LOGS / "akp02.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8")
_h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
log.addHandler(_h)
if sys.stdout is None:  # pythonw : pas de console
    sys.stdout = sys.stderr = open(LOGS / "sortie.log", "a", encoding="utf-8", buffering=1)


# ---- réglages ----------------------------------------------------------------------------
def load_settings() -> tuple[dict, bool]:
    try:
        s = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        return {**DEFAULTS, **s}, False
    except (OSError, ValueError):
        return dict(DEFAULTS), True


def save_settings(s: dict) -> None:
    CONFIG.mkdir(parents=True, exist_ok=True)
    SETTINGS_FILE.write_text(json.dumps(s, indent=2, ensure_ascii=False), encoding="utf-8")


launch_command = paths.launch_command


def set_autostart(on: bool) -> None:
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE | winreg.KEY_QUERY_VALUE) as k:
        if on:
            winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, launch_command())
        else:
            try:
                winreg.DeleteValue(k, RUN_NAME)
            except FileNotFoundError:
                pass


# ---- moteur : fait tourner le mode choisi sur l'écran ---------------------------------------
class Runner:
    def __init__(self):
        self.screen = None
        self.screen_status = "Écran : recherche…"
        self.mode_status = ""
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self, settings: dict) -> None:
        self.stop()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, args=(self._stop, __import__("copy").deepcopy(settings)), daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)

    def set_brightness(self, v: int) -> None:
        scr = self.screen
        if scr:
            try:
                scr.brightness(v)
            except OSError:
                pass

    def _status(self, text: str) -> None:
        if text != self.mode_status:
            log.info(text)
        self.mode_status = text

    def _loop(self, stop: threading.Event, s: dict) -> None:
        from akp02 import AKP02, ScreenError
        from modes import MODES

        while not stop.is_set():
            try:
                scr = AKP02(wait_s=2)
            except OSError:
                self.screen_status = "Écran : introuvable, nouvel essai…"
                stop.wait(3)
                continue
            self.screen = scr
            try:
                try:
                    ver = scr.version()
                except OSError:
                    ver = "?"
                self.screen_status = f"Écran : connecté ({ver})"
                scr.brightness(s["brightness"])
                scr.clear_base()
                stop.wait(0.2)
                MODES[s["mode"]][1](scr, stop, s, self._status)
            except ScreenError as e:
                log.warning("écran perdu : %s", e)
                self.screen_status = "Écran : perdu, reconnexion…"
                stop.wait(3)
            except Exception as e:  # une erreur d'un mode ne doit pas arrêter l'application
                log.error("mode %s : %s", s["mode"], traceback.format_exc())
                self._status(f"Erreur : {e}")
                stop.wait(5)
            finally:
                self.screen = None
                try:
                    scr.close()
                except Exception:
                    pass


# ---- fenêtre ----------------------------------------------------------------------------------
def make_icon(size: int = 64):
    from PIL import Image, ImageDraw

    im = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    s = size / 64
    d.rounded_rectangle([2 * s, 18 * s, 62 * s, 46 * s], radius=6 * s, fill="#1e1f22", outline="#5865f2", width=int(3 * s))
    d.rounded_rectangle([9 * s, 25 * s, 30 * s, 39 * s], radius=3 * s, fill="#23a55a")
    d.rounded_rectangle([34 * s, 25 * s, 55 * s, 39 * s], radius=3 * s, fill="#5865f2")
    return im


PREVIEW_W = 960  # aperçu à mi-taille de l'écran (1920×462)
GRID_W = 930     # grille modifiable de l'onglet Widgets
GRID_H = round(462 * GRID_W / 1920)
GRID_S = GRID_W / 1920
ACCENT, MUTED = "#57a6ff", "#9aa4b2"


class App:
    def __init__(self, show: bool):
        import tkinter as tk
        from tkinter import ttk

        self.tk, self.ttk = tk, ttk
        self.settings, first = load_settings()
        from widgets import DEFAULT_LAYOUT, DEFAULT_SC_LAYOUT
        if not self.settings.get("widgets"):
            self.settings["widgets"] = [dict(w) for w in DEFAULT_LAYOUT]
        if not self.settings.get("widgets_sc"):
            self.settings["widgets_sc"] = [dict(w) for w in DEFAULT_SC_LAYOUT]
        self.events: queue.Queue = queue.Queue()
        self.runner = Runner()
        self._visible = False
        # bascule automatique sur Star Citizen : None (jeu fermé), "active", ou "dismissed" (l'utilisateur a
        # choisi un autre mode pendant la partie ; on ne rebascule qu'au prochain lancement du jeu)
        self._sc_override: str | None = None
        self._game_running = False

        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
        self.root = tk.Tk()
        self.root.title("Écran AKP02")
        self.root.withdraw()
        self.root.protocol("WM_DELETE_WINDOW", self.hide)
        ico = paths.RES / "assets" / "akp02.ico"
        if ico.exists():
            self.root.iconbitmap(str(ico))
        try:
            import sv_ttk
            sv_ttk.set_theme("dark")
        except Exception:
            pass
        self._build()

        try:
            set_autostart(self.settings["autostart"])
        except OSError as e:
            log.warning("démarrage automatique : %s", e)
        self._start_runner()
        self._start_tray()
        threading.Thread(target=self._listen, daemon=True).start()
        threading.Thread(target=self._watch_game, daemon=True).start()
        if show or first:
            self.show()
        self.root.after(300, self._tick)
        self.root.after(500, self._preview_tick)

    # ================================================================= construction
    def _build(self) -> None:
        tk, ttk = self.tk, self.ttk
        r = self.root
        r.minsize(1010, 0)
        st = ttk.Style()
        st.configure("Title.TLabel", font=("Segoe UI Variable Display", 20, "bold"))
        # le thème Sun Valley ignore la couleur des styles dérivés : elle est posée sur chaque libellé en fin de construction
        self._label_colors = {"Muted.TLabel": MUTED, "Small.TLabel": MUTED, "Accent.TLabel": ACCENT}

        main = ttk.Frame(r, padding=(20, 16, 20, 16))
        main.pack(fill="both", expand=True)

        # --- en-tête
        head = ttk.Frame(main)
        head.pack(fill="x")
        ttk.Label(head, text="Écran AKP02", style="Title.TLabel").pack(side="left")
        self.lbl_screen = ttk.Label(head, text="", style="Muted.TLabel")
        self.lbl_screen.pack(side="right", pady=(8, 0))

        # --- aperçu de ce qu'affiche l'écran
        pv = ttk.Frame(main, padding=(0, 12, 0, 4))
        pv.pack(fill="x")
        self._pv = pv
        self.preview = tk.Label(pv, bg="#0b0d10", bd=0, highlightthickness=1, highlightbackground="#2a2f37")
        self.preview.pack()
        self.lbl_mode = ttk.Label(main, text="", style="Muted.TLabel")
        self.lbl_mode.pack(fill="x", pady=(2, 10))

        # --- onglets
        nb = ttk.Notebook(main)
        nb.pack(fill="both", expand=True)
        self.nb = nb

        def on_tab(_=None):  # l'onglet Widgets a sa propre grille : l'aperçu du haut s'efface pour lui laisser la place
            if nb.index("current") == 1:
                pv.pack_forget()
            elif not pv.winfo_ismapped():
                pv.pack(fill="x", before=self.lbl_mode)
        nb.bind("<<NotebookTabChanged>>", on_tab)
        for title, builder in (("Affichage", self._tab_display), ("Widgets", self._tab_widgets),
                               ("Image et animation", self._tab_media), ("Discord", self._tab_discord),
                               ("Général", self._tab_general)):
            f = ttk.Frame(nb, padding=16)
            nb.add(f, text=f"  {title}  ")
            builder(f)

        # --- pied
        foot = ttk.Frame(main, padding=(0, 14, 0, 0))
        foot.pack(fill="x")
        self.lbl_dirty = ttk.Label(foot, text="", style="Accent.TLabel")
        self.lbl_dirty.pack(side="left")
        ttk.Button(foot, text="Fermer", command=self.hide, width=12).pack(side="right")
        ttk.Button(foot, text="Appliquer", command=self.apply, style="Accent.TButton", width=14).pack(side="right", padx=8)
        self._color_labels(r)

    def _color_labels(self, w) -> None:
        for ch in w.winfo_children():
            if isinstance(ch, self.ttk.Label):
                col = self._label_colors.get(str(ch.cget("style")))
                if col:
                    ch.configure(foreground=col)
            self._color_labels(ch)

    def _section(self, parent, text: str, row: int, col: int = 0, colspan: int = 1, pady=(0, 6)):
        self.ttk.Label(parent, text=text, font=("Segoe UI Variable Text", 11, "bold")).grid(
            row=row, column=col, columnspan=colspan, sticky="w", pady=pady)

    def _changed(self, *_):
        self.lbl_dirty.config(text="Modifications non appliquées")

    # ----- onglet Affichage
    def _tab_display(self, f) -> None:
        tk, ttk = self.tk, self.ttk
        from modes import MODES

        DESC = {"widgets": "Horloge, processeur, carte graphique, média, météo… à composer dans l'onglet Widgets",
                "discord": "Membres du salon vocal où tu es, qui parle, micros coupés",
                "tableau": "Heure, processeur, mémoire et réseau, version simple",
                "image": "Une image fixe, choisie dans l'onglet Image et animation",
                "animation": "Un GIF ou un WebP animé en boucle",
                "demo": "Le panneau vocal avec des membres simulés",
                "eteint": "Rétroéclairage coupé"}
        self._section(f, "Mode", 0)
        self.v_mode = tk.StringVar(value=self.settings["mode"])
        self.v_mode.trace_add("write", self._changed)
        for i, (key, (label, _)) in enumerate(MODES.items()):
            ttk.Radiobutton(f, text=label, value=key, variable=self.v_mode).grid(row=i + 1, column=0, sticky="w", pady=3)
            ttk.Label(f, text=DESC.get(key, ""), style="Muted.TLabel").grid(row=i + 1, column=1, sticky="w", padx=(18, 0))
        n = len(MODES) + 1
        ttk.Separator(f).grid(row=n, column=0, columnspan=2, sticky="ew", pady=14)
        self._section(f, "Luminosité", n + 1)
        lum = ttk.Frame(f)
        lum.grid(row=n + 2, column=0, columnspan=2, sticky="w")
        self.v_bright = tk.IntVar(value=self.settings["brightness"])
        ttk.Scale(lum, from_=0, to=100, length=360, variable=self.v_bright, command=self._on_bright).pack(side="left")
        self.lbl_bright = ttk.Label(lum, text=f"{self.settings['brightness']} %", width=6)
        self.lbl_bright.pack(side="left", padx=(12, 0))
        ttk.Label(lum, text="appliquée tout de suite", style="Small.TLabel").pack(side="left", padx=(8, 0))

    # ----- onglet Widgets
    def _tab_widgets(self, f) -> None:
        tk, ttk = self.tk, self.ttk
        from widgets import CATALOG

        # deux dispositions : la principale (mode Widgets) et celle du jeu (mode Star Citizen)
        self.layouts = {"widgets": [dict(w) for w in self.settings["widgets"]],
                        "widgets_sc": [dict(w) for w in self.settings["widgets_sc"]]}
        self.layout = self.layouts["widgets"]
        f.columnconfigure(1, weight=1)

        left = ttk.Frame(f)
        left.grid(row=0, column=0, sticky="nsw")
        self._section(left, "Disposition, de gauche à droite", 0, colspan=2)
        self.v_which = tk.StringVar(value="Principale (mode Widgets)")
        names = {"Principale (mode Widgets)": "widgets", "Star Citizen (pendant le jeu)": "widgets_sc"}
        cb = ttk.Combobox(left, textvariable=self.v_which, values=list(names), state="readonly", width=30)
        cb.grid(row=1, column=0, columnspan=2, sticky="w", pady=(0, 8))

        def switch_layout(*_):
            self.layout = self.layouts[names[self.v_which.get()]]
            self._refresh_list(0)
        cb.bind("<<ComboboxSelected>>", switch_layout)
        self.lst = tk.Listbox(left, height=8, width=30, activestyle="none", exportselection=False,
                              bg="#1c1f24", fg="#e6e9ef", selectbackground="#2f5fa8", selectforeground="white",
                              highlightthickness=1, highlightbackground="#2a2f37", relief="flat",
                              font=self._body_font())
        self.lst.grid(row=2, column=0, rowspan=4, sticky="nsew")
        self.lst.bind("<<ListboxSelect>>", lambda e: self._select_widget())
        btns = ttk.Frame(left)
        btns.grid(row=2, column=1, sticky="n", padx=(8, 0))
        for txt, cmd in (("Monter", lambda: self._move(-1)), ("Descendre", lambda: self._move(1)),
                         ("Retirer", self._remove_widget)):
            ttk.Button(btns, text=txt, command=cmd, width=11).pack(pady=(0, 6))
        add = ttk.Frame(left)
        add.grid(row=6, column=0, columnspan=2, sticky="w", pady=(10, 0))
        self.v_add = tk.StringVar(value=CATALOG["horloge"][0])
        ttk.Combobox(add, textvariable=self.v_add, values=[v[0] for v in CATALOG.values()], state="readonly",
                     width=22).pack(side="left")
        ttk.Button(add, text="Ajouter", command=self._add_widget).pack(side="left", padx=(8, 0))

        right = ttk.Frame(f)
        right.grid(row=2, column=1, sticky="nsew", padx=(24, 0))
        self._section(right, "Réglages du widget", 0, colspan=2)
        self.props = ttk.Frame(right)
        self.props.grid(row=1, column=0, sticky="nw")

        # --- grille modifiable : l'aperçu de la disposition, sur lequel on agit directement
        top = ttk.Frame(f)
        top.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 14))
        self.wcanvas = tk.Canvas(top, width=GRID_W, height=GRID_H, bg="#0b0d10", bd=0, highlightthickness=1,
                                 highlightbackground="#2a2f37", cursor="arrow", takefocus=1)
        self.wcanvas.pack(anchor="w")
        ttk.Label(top, text="Clic : choisir · glisser : déplacer avant ou après un autre widget · poignées bleues : "
                            "largeur et hauteur · clic droit : menu · Suppr : retirer.\nÀ l'écran, Discord, Star Citizen "
                            "et Média disparaissent tant que leur application est fermée ; ici ils restent visibles.",
                  style="Small.TLabel").pack(anchor="w", pady=(6, 0))
        self._wdrag = None
        self._whover = None
        cv = self.wcanvas
        cv.bind("<Button-1>", self._grid_press)
        cv.bind("<B1-Motion>", self._grid_drag)
        cv.bind("<ButtonRelease-1>", self._grid_release)
        cv.bind("<Motion>", self._grid_hover)
        cv.bind("<Leave>", lambda e: (setattr(self, "_whover", None), self._draw_overlays()))
        cv.bind("<Button-3>", self._grid_menu)
        cv.bind("<Delete>", lambda e: self._remove_widget())
        left.grid(row=2, column=0, sticky="nsw")
        self._refresh_list(0)

    def _body_font(self):
        from tkinter import font as tkfont

        try:
            return tkfont.nametofont("SunValleyBodyFont")
        except Exception:
            return ("Segoe UI", 9)

    def _label_of(self, w: dict) -> str:
        from widgets import CATALOG

        from widgets import size_of

        name = CATALOG.get(w.get("type"), (w.get("type"),))[0]
        extra = w.get("ville") or (w.get("texte") or "")[:18]
        ww, hh = size_of(w)
        return f"{name}{' · ' + extra if extra else ''}   {ww} × {hh}"

    def _refresh_list(self, sel: int | None = None) -> None:
        self.lst.delete(0, "end")
        for w in self.layout:
            self.lst.insert("end", "  " + self._label_of(w))
        if self.layout:
            sel = 0 if sel is None else max(0, min(sel, len(self.layout) - 1))
            self.lst.selection_set(sel)
        self._select_widget()
        self._render_wpreview(force=True)

    def _cur(self) -> int | None:
        s = self.lst.curselection()
        return s[0] if s else None

    def _select_widget(self) -> None:
        tk, ttk = self.tk, self.ttk
        from widgets import CATALOG

        for ch in self.props.winfo_children():
            ch.destroy()
        i = self._cur()
        if i is None:
            ttk.Label(self.props, text="Ajoute un widget à gauche.", style="Muted.TLabel").grid(row=0, column=0)
            return
        w = self.layout[i]
        entry = CATALOG.get(w["type"])
        ttk.Label(self.props, text="Largeur").grid(row=0, column=0, sticky="w", pady=4)
        v = tk.IntVar(value=int(w.get("largeur", 1)))

        def set_width(*_):
            try:
                w["largeur"] = max(1, min(6, int(v.get())))
            except (tk.TclError, ValueError):
                return
            self._widget_edited(i)
        ttk.Spinbox(self.props, from_=1, to=6, textvariable=v, width=5, command=set_width).grid(row=0, column=1, sticky="w", padx=(12, 0))
        v.trace_add("write", set_width)
        ttk.Label(self.props, text="colonnes", style="Muted.TLabel").grid(row=0, column=2, sticky="w", padx=(8, 0))

        from widgets import ROWS, size_of
        ttk.Label(self.props, text="Hauteur").grid(row=1, column=0, sticky="w", pady=4)
        hv = tk.IntVar(value=size_of(w)[1])

        def set_height(*_):
            try:
                w["hauteur"] = max(1, min(ROWS, int(hv.get())))
            except (tk.TclError, ValueError):
                return
            self._widget_edited(i)
        ttk.Spinbox(self.props, from_=1, to=ROWS, textvariable=hv, width=5, command=set_height).grid(row=1, column=1, sticky="w", padx=(12, 0))
        hv.trace_add("write", set_height)
        ttk.Label(self.props, text="rangées (1 = moitié, 2 = toute la hauteur)", style="Muted.TLabel").grid(
            row=1, column=2, sticky="w", padx=(8, 0))
        for r, (key, (label, default)) in enumerate(entry[3].items(), start=2):
            if isinstance(default, bool):
                bv = tk.BooleanVar(value=bool(w.get(key, default)))

                def on_bool(k=key, var=bv):
                    w[k] = bool(var.get()); self._widget_edited(i)
                ttk.Checkbutton(self.props, text=label, variable=bv, command=on_bool).grid(row=r, column=0, columnspan=2, sticky="w", pady=4)
            else:
                ttk.Label(self.props, text=label).grid(row=r, column=0, sticky="w", pady=4)
                sv = tk.StringVar(value=w.get(key, default))
                ttk.Entry(self.props, textvariable=sv, width=30).grid(row=r, column=1, sticky="w", padx=(12, 0))

                def on_str(*_, k=key, var=sv):
                    w[k] = var.get(); self._widget_edited(i, list_only=True)
                sv.trace_add("write", on_str)
        if w["type"] == "meteo":
            ttk.Label(self.props, text="Données Open-Meteo, mises à jour tous les quarts d'heure",
                      style="Small.TLabel").grid(row=9, column=0, columnspan=3, sticky="w")
        self._color_labels(self.props)
        self._draw_overlays()

    def _widget_edited(self, i: int, list_only: bool = False) -> None:
        self.lst.delete(i)
        self.lst.insert(i, "  " + self._label_of(self.layout[i]))
        self.lst.selection_set(i)
        self._changed()
        if not list_only:
            self._render_wpreview(force=True)

    def _move(self, step: int) -> None:
        i = self._cur()
        if i is None or not 0 <= i + step < len(self.layout):
            return
        self.layout[i], self.layout[i + step] = self.layout[i + step], self.layout[i]
        self._changed()
        self._refresh_list(i + step)

    def _remove_widget(self) -> None:
        i = self._cur()
        if i is None:
            return
        del self.layout[i]
        self._changed()
        self._refresh_list(i)

    def _add_widget(self) -> None:
        from widgets import CATALOG

        key = next(k for k, v in CATALOG.items() if v[0] == self.v_add.get())
        w = {"type": key, "largeur": CATALOG[key][4], "hauteur": CATALOG[key][5]}
        w.update({k: d for k, (_, d) in CATALOG[key][3].items()})
        i = (self._cur() if self._cur() is not None else len(self.layout) - 1) + 1
        self.layout.insert(i, w)
        self._changed()
        self._refresh_list(i)

    def _render_wpreview(self, force: bool = False) -> None:
        from PIL import Image, ImageTk

        import widgets

        if not self._visible or not hasattr(self, "wcanvas"):
            return
        try:
            src = widgets.sources_for(self.layout)
            img = widgets.render(self.layout, src, hide_closed_apps=False).resize((GRID_W, GRID_H), Image.LANCZOS)
        except Exception as e:
            log.warning("aperçu des widgets : %s", e)
            return
        self._wprev_img = ImageTk.PhotoImage(img)
        cv = self.wcanvas
        cv.delete("img")
        cv.create_image(0, 0, image=self._wprev_img, anchor="nw", tags="img")
        cv.tag_lower("img")
        self._draw_overlays()

    # ----- grille modifiable
    def _grid_boxes(self) -> list[tuple[float, float, float, float]]:
        import widgets

        return [(b.x * GRID_S, b.y * GRID_S, b.r * GRID_S, b.b * GRID_S) for b in widgets.boxes(self.layout)]

    def _hit(self, x: float, y: float) -> int | None:
        for k, (x0, y0, x1, y1) in enumerate(self._grid_boxes()):
            if x0 <= x <= x1 and y0 <= y <= y1:
                return k
        return None

    def _handle_at(self, x: float, y: float) -> str | None:
        """'w' sur la poignée du bord droit du widget choisi, 'h' sur celle du bord bas."""
        i = self._cur()
        if i is None or i >= len(self.layout):
            return None
        x0, y0, x1, y1 = self._grid_boxes()[i]
        if abs(x - x1) <= 8 and y0 <= y <= y1:
            return "w"
        if abs(y - y1) <= 8 and x0 <= x <= x1:
            return "h"
        return None

    def _draw_overlays(self) -> None:
        if not hasattr(self, "wcanvas"):
            return
        cv = self.wcanvas
        cv.delete("ov")
        sel = self._cur()
        boxes = self._grid_boxes()
        for k, (x0, y0, x1, y1) in enumerate(boxes):
            if k == sel:
                cv.create_rectangle(x0 + 1, y0 + 1, x1 - 1, y1 - 1, outline=ACCENT, width=3, tags="ov")
                ym, xm = (y0 + y1) / 2, (x0 + x1) / 2
                cv.create_rectangle(x1 - 5, ym - 16, x1 + 3, ym + 16, fill=ACCENT, outline="#0b0d10", tags="ov")
                cv.create_rectangle(xm - 16, y1 - 5, xm + 16, y1 + 3, fill=ACCENT, outline="#0b0d10", tags="ov")
            elif k == self._whover:
                cv.create_rectangle(x0 + 1, y0 + 1, x1 - 1, y1 - 1, outline="#7f8ea3", width=1, dash=(4, 3), tags="ov")
        d = self._wdrag
        if d and d["kind"] == "move" and d["moved"]:
            gx0, gy0, gx1, gy1 = boxes[d["index"]]
            dx, dy = d["x"] - d["x0"], d["y"] - d["y0"]
            cv.create_rectangle(gx0 + dx, gy0 + dy, gx1 + dx, gy1 + dy, outline=ACCENT, width=2, dash=(6, 4), tags="ov")
            tgt = d.get("target")
            if tgt is not None:
                t, after = tgt
                tx0, ty0, tx1, ty1 = boxes[t]
                lx = tx1 + 3 if after else tx0 - 3
                cv.create_line(lx, ty0, lx, ty1, fill=ACCENT, width=5, tags="ov")
        cv.tag_raise("ov")

    def _select_index(self, k: int) -> None:
        self.lst.selection_clear(0, "end")
        self.lst.selection_set(k)
        self.lst.see(k)
        self._select_widget()
        self._draw_overlays()

    def _grid_press(self, e) -> None:
        self.wcanvas.focus_set()
        h = self._handle_at(e.x, e.y)
        if h:
            i = self._cur()
            import widgets
            cells, cols = widgets.grid(self.layout)
            unit = (1920 - 2 * widgets.MARGIN - widgets.GAP * (cols - 1)) / cols * GRID_S
            self._wdrag = {"kind": h, "index": i, "box": self._grid_boxes()[i], "unit": unit,
                           "gap": widgets.GAP * GRID_S, "row": (GRID_H - (2 * widgets.MARGIN + widgets.GAP) * GRID_S) / 2}
            return
        k = self._hit(e.x, e.y)
        if k is None:
            return
        self._select_index(k)
        self._wdrag = {"kind": "move", "index": k, "x0": e.x, "y0": e.y, "x": e.x, "y": e.y, "moved": False}

    def _grid_drag(self, e) -> None:
        d = self._wdrag
        if not d:
            return
        i = d["index"]
        w = self.layout[i]
        if d["kind"] == "w":  # largeur : nombre de colonnes jusqu'au curseur
            n = max(1, min(6, round((e.x - d["box"][0] + d["gap"]) / (d["unit"] + d["gap"]))))
            if n != int(w.get("largeur", 1)):
                w["largeur"] = n
                self._widget_edited(i)
            return
        if d["kind"] == "h":  # hauteur : une rangée ou deux
            n = 2 if e.y > d["box"][1] + d["row"] * 1.5 else 1
            if n != int(w.get("hauteur", 2)):
                w["hauteur"] = n
                self._widget_edited(i)
            return
        d["x"], d["y"] = e.x, e.y
        if abs(e.x - d["x0"]) + abs(e.y - d["y0"]) > 6:
            d["moved"] = True
            self.wcanvas.config(cursor="fleur")
        t = self._hit(e.x, e.y)
        if t is None or t == i:
            d["target"] = None
        else:
            x0, _, x1, _ = self._grid_boxes()[t]
            d["target"] = (t, e.x > (x0 + x1) / 2)
        self._draw_overlays()

    def _grid_release(self, e) -> None:
        d, self._wdrag = self._wdrag, None
        self.wcanvas.config(cursor="arrow")
        if not d:
            return
        if d["kind"] in ("w", "h"):
            self._select_widget()  # met à jour les champs largeur / hauteur
            self._draw_overlays()
            return
        if not d["moved"] or not d.get("target"):
            self._draw_overlays()
            return
        i = d["index"]
        t, after = d["target"]
        item = self.layout.pop(i)
        if t > i:
            t -= 1
        new = t + 1 if after else t
        self.layout.insert(new, item)
        self._changed()
        self._refresh_list(new)

    def _grid_hover(self, e) -> None:
        if self._wdrag:
            return
        h = self._handle_at(e.x, e.y)
        k = self._hit(e.x, e.y)
        self.wcanvas.config(cursor={"w": "sb_h_double_arrow", "h": "sb_v_double_arrow"}.get(h, "hand2" if k is not None else "arrow"))
        if k != self._whover:
            self._whover = k
            self._draw_overlays()

    def _grid_menu(self, e) -> None:
        k = self._hit(e.x, e.y)
        if k is None:
            return
        self._select_index(k)
        tk = self.tk
        w = self.layout[k]
        m = tk.Menu(self.root, tearoff=0)
        wm = tk.Menu(m, tearoff=0)
        hm = tk.Menu(m, tearoff=0)

        def setv(key, v):
            w[key] = v
            self._widget_edited(k)
            self._select_widget()
        for n in range(1, 7):
            wm.add_radiobutton(label=f"{n} colonne{'s' if n > 1 else ''}", command=lambda n=n: setv("largeur", n),
                               variable=self._menu_vars[0], value=n)
        for n, lab in ((1, "1 rangée (moitié)"), (2, "2 rangées (toute la hauteur)")):
            hm.add_radiobutton(label=lab, command=lambda n=n: setv("hauteur", n),
                               variable=self._menu_vars[1], value=n)
        m.add_cascade(label="Largeur", menu=wm)
        m.add_cascade(label="Hauteur", menu=hm)
        m.add_separator()
        m.add_command(label="Dupliquer", command=lambda: (self.layout.insert(k + 1, dict(w)), self._changed(),
                                                          self._refresh_list(k + 1)))
        m.add_command(label="Retirer", command=self._remove_widget)
        try:
            m.tk_popup(e.x_root, e.y_root)
        finally:
            m.grab_release()

    # ----- onglet Image et animation
    def _tab_media(self, f) -> None:
        tk, ttk = self.tk, self.ttk
        self.v_image = tk.StringVar(value=self.settings["image"])
        self.v_anim = tk.StringVar(value=self.settings["animation"])
        for v in (self.v_image, self.v_anim):
            v.trace_add("write", self._changed)
        self._section(f, "Fichiers", 0, colspan=3)
        self._file_row(f, 1, "Image", self.v_image, [("Images", "*.png *.jpg *.jpeg *.bmp *.webp *.gif"), ("Tous", "*.*")])
        self._file_row(f, 2, "Animation", self.v_anim, [("Animations", "*.gif *.webp *.png"), ("Tous", "*.*")])
        ttk.Label(f, text="Cadrage").grid(row=3, column=0, sticky="w", pady=(10, 0))
        self.v_fit = tk.StringVar(value=self.settings["fit"])
        self.v_fit.trace_add("write", self._changed)
        ttk.Combobox(f, textvariable=self.v_fit, values=["Recadrer", "Ajuster", "Étirer"], state="readonly",
                     width=14).grid(row=3, column=1, sticky="w", pady=(10, 0), padx=(12, 0))
        ttk.Label(f, text="L'écran fait 1920 × 462 pixels, soit environ 4,2 fois plus large que haut.",
                  style="Small.TLabel").grid(row=4, column=1, columnspan=2, sticky="w", padx=(12, 0), pady=(8, 0))

    def _file_row(self, parent, row, label, var, types) -> None:
        from tkinter import filedialog

        ttk = self.ttk
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", pady=4)
        ttk.Entry(parent, textvariable=var, width=60).grid(row=row, column=1, sticky="w", padx=(12, 0))

        def browse():
            p = filedialog.askopenfilename(parent=self.root, filetypes=types,
                                           initialdir=str(Path(var.get()).parent) if var.get() else None)
            if p:
                var.set(str(Path(p)))
        ttk.Button(parent, text="Parcourir…", command=browse).grid(row=row, column=2, padx=(8, 0))

    # ----- onglet Discord
    def _tab_discord(self, f) -> None:
        tk, ttk = self.tk, self.ttk
        from discord_rpc import CONF_FILE

        conf = {}
        try:
            conf = json.loads(CONF_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        self._section(f, "Application Discord", 0, colspan=3)
        self.v_cid = tk.StringVar(value=conf.get("client_id", ""))
        self.v_secret = tk.StringVar(value=conf.get("client_secret", ""))
        for v in (self.v_cid, self.v_secret):
            v.trace_add("write", self._changed)
        ttk.Label(f, text="Client ID").grid(row=1, column=0, sticky="w", pady=4)
        ttk.Entry(f, textvariable=self.v_cid, width=40).grid(row=1, column=1, sticky="w", padx=(12, 0))
        ttk.Label(f, text="Client Secret").grid(row=2, column=0, sticky="w", pady=4)
        self.e_secret = ttk.Entry(f, textvariable=self.v_secret, width=40, show="•")
        self.e_secret.grid(row=2, column=1, sticky="w", padx=(12, 0))
        self.v_showsecret = tk.BooleanVar(value=False)
        ttk.Checkbutton(f, text="Afficher", variable=self.v_showsecret,
                        command=lambda: self.e_secret.config(show="" if self.v_showsecret.get() else "•")
                        ).grid(row=2, column=2, padx=(10, 0))
        help_ = ttk.Frame(f)
        help_.grid(row=3, column=0, columnspan=3, sticky="w", pady=(12, 0))
        link = ttk.Label(help_, text="Ouvrir le portail des développeurs Discord", style="Accent.TLabel", cursor="hand2")
        link.pack(side="left")
        link.bind("<Button-1>", lambda e: webbrowser.open("https://discord.com/developers/applications"))
        ttk.Label(help_, text="· redirection OAuth2 à déclarer : http://localhost", style="Muted.TLabel").pack(side="left", padx=(8, 0))
        ttk.Separator(f).grid(row=4, column=0, columnspan=3, sticky="ew", pady=14)
        self._section(f, "Autorisation", 5, colspan=3)
        self.lbl_discord = ttk.Label(f, text="", style="Muted.TLabel")
        self.lbl_discord.grid(row=6, column=0, columnspan=3, sticky="w")
        ttk.Button(f, text="Oublier l'autorisation", command=self._forget_token).grid(row=7, column=0, columnspan=2,
                                                                                    sticky="w", pady=(8, 0))

    # ----- onglet Général
    def _tab_general(self, f) -> None:
        tk, ttk = self.tk, self.ttk
        self._section(f, "Démarrage", 0)
        self.v_auto = tk.BooleanVar(value=self.settings["autostart"])
        self.v_auto.trace_add("write", self._changed)
        ttk.Checkbutton(f, text="Lancer au démarrage de Windows", variable=self.v_auto).grid(row=1, column=0, sticky="w")
        ttk.Label(f, text="L'application démarre dans la zone de notification, sans ouvrir de fenêtre.",
                  style="Muted.TLabel").grid(row=2, column=0, sticky="w", pady=(2, 0))
        ttk.Separator(f).grid(row=3, column=0, sticky="ew", pady=14)
        self._section(f, "Star Citizen", 4)
        sc = ttk.Frame(f)
        sc.grid(row=5, column=0, sticky="w")
        self.lbl_sc = ttk.Label(sc, text="", style="Muted.TLabel")
        self.lbl_sc.pack(side="left")
        self.btn_sc = ttk.Button(sc, text="", command=self._toggle_sc)
        self.btn_sc.pack(side="left", padx=(12, 0))
        ttk.Label(f, text="Ouvre le service de télémétrie du jeu sur 127.0.0.1:2942, lu par les widgets Star Citizen.\n"
                          "À faire une fois ; quitte ensuite complètement le lanceur RSI puis relance-le.",
                  style="Muted.TLabel").grid(row=6, column=0, sticky="w", pady=(4, 0))
        self.v_sc_switch = tk.BooleanVar(value=bool(self.settings.get("sc_auto_switch", True)))
        self.v_sc_switch.trace_add("write", self._changed)
        ttk.Checkbutton(f, text="Basculer sur l'affichage Star Citizen quand le jeu est lancé, revenir ensuite",
                        variable=self.v_sc_switch).grid(row=13, column=0, sticky="w", pady=(8, 0))
        ttk.Label(f, text="Sa disposition se règle dans l'onglet Widgets, « Star Citizen (pendant le jeu) ». "
                          "Choisir un autre mode pendant la partie l'emporte jusqu'à la prochaine.",
                  style="Muted.TLabel").grid(row=14, column=0, sticky="w", pady=(2, 0))
        self._sc_refresh()
        ttk.Separator(f).grid(row=7, column=0, sticky="ew", pady=14)
        self._section(f, "Dossiers", 8)
        row = ttk.Frame(f)
        row.grid(row=9, column=0, sticky="w")
        ttk.Button(row, text="Ouvrir le journal", command=lambda: os.startfile(LOGS / "akp02.log")).pack(side="left")
        ttk.Button(row, text="Ouvrir le dossier du programme", command=lambda: os.startfile(paths.DATA)).pack(side="left", padx=8)
        ttk.Separator(f).grid(row=10, column=0, sticky="ew", pady=14)
        ttk.Button(f, text="Quitter l'application", command=self.quit).grid(row=11, column=0, sticky="w")
        ttk.Label(f, text="L'écran revient sur son affichage d'origine une quinzaine de secondes après.",
                  style="Muted.TLabel").grid(row=12, column=0, sticky="w", pady=(4, 0))

    # ----- Star Citizen : variable d'environnement de l'utilisateur lue par le jeu au lancement
    SC_VAR = "GRPC_CLIENT_SERVER_ENABLED"

    def _sc_enabled(self) -> bool:
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
                return str(winreg.QueryValueEx(k, self.SC_VAR)[0]).lower() in ("1", "true")
        except OSError:
            return False

    def _sc_refresh(self) -> None:
        on = self._sc_enabled()
        self.lbl_sc.config(text="Télémétrie du jeu : activée" if on else "Télémétrie du jeu : désactivée")
        self.btn_sc.config(text="Désactiver" if on else "Activer")

    def _toggle_sc(self) -> None:
        import ctypes
        import winreg

        on = not self._sc_enabled()
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE) as k:
            if on:
                winreg.SetValueEx(k, self.SC_VAR, 0, winreg.REG_SZ, "true")
            else:
                try:
                    winreg.DeleteValue(k, self.SC_VAR)
                except FileNotFoundError:
                    pass
        # prévient Windows : les programmes lancés ensuite (dont le lanceur RSI) voient le changement
        res = ctypes.c_ulong()
        ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "Environment", 0x0002, 3000, ctypes.byref(res))
        log.info("télémétrie Star Citizen %s", "activée" if on else "désactivée")
        self._sc_refresh()

    # ================================================================= actions
    def _on_bright(self, _=None) -> None:
        v = int(float(self.v_bright.get()))
        self.lbl_bright.config(text=f"{v} %")
        if getattr(self, "_bright_job", None):
            self.root.after_cancel(self._bright_job)

        def commit():
            self.settings["brightness"] = v
            save_settings(self.settings)
            self.runner.set_brightness(v)
        self._bright_job = self.root.after(120, commit)

    def _forget_token(self) -> None:
        from tkinter import messagebox

        from discord_rpc import TOKEN_FILE

        TOKEN_FILE.unlink(missing_ok=True)
        messagebox.showinfo("Discord", "Autorisation oubliée : Discord la redemandera à la prochaine connexion.",
                            parent=self.root)
        from sources import stop_all
        stop_all()
        self.runner.start(self.settings)

    def apply(self) -> None:
        import copy

        from discord_rpc import CONF_DIR, CONF_FILE, TOKEN_FILE

        old = copy.deepcopy(self.settings)
        self.settings.update(mode=self.v_mode.get(), brightness=int(float(self.v_bright.get())),
                             image=self.v_image.get().strip(), animation=self.v_anim.get().strip(),
                             fit=self.v_fit.get(), autostart=bool(self.v_auto.get()),
                             widgets=copy.deepcopy(self.layouts["widgets"]),
                             widgets_sc=copy.deepcopy(self.layouts["widgets_sc"]),
                             sc_auto_switch=bool(self.v_sc_switch.get()))
        save_settings(self.settings)
        try:
            prev = json.loads(CONF_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            prev = {}
        conf = {**prev, "client_id": self.v_cid.get().strip(), "client_secret": self.v_secret.get().strip()}
        conf.setdefault("redirect_uri", "http://localhost")
        creds_changed = conf != prev
        if creds_changed:
            CONF_DIR.mkdir(exist_ok=True)
            CONF_FILE.write_text(json.dumps(conf, indent=2), encoding="utf-8")
            if conf["client_id"] != prev.get("client_id"):
                TOKEN_FILE.unlink(missing_ok=True)  # jeton d'une autre application
            from sources import stop_all
            stop_all()
        try:
            set_autostart(self.settings["autostart"])
        except OSError as e:
            log.warning("démarrage automatique : %s", e)
        if old.get("mode") != self.settings["mode"] and self._sc_override == "active":
            self._sc_override = "dismissed"  # choix manuel pendant la partie : il l'emporte
        if not self.settings["sc_auto_switch"] and self._sc_override == "active":
            self._sc_override = "dismissed"
        if creds_changed or any(old.get(k) != self.settings[k]
                                for k in ("mode", "image", "animation", "fit", "widgets", "widgets_sc", "sc_auto_switch")):
            self._start_runner()
        log.info("réglages appliqués : mode %s", self.settings["mode"])
        self.lbl_dirty.config(text="")
        if hasattr(self, "tray"):
            self.tray.update_menu()

    def set_mode(self, key: str) -> None:
        self.v_mode.set(key)
        self.settings["mode"] = key
        save_settings(self.settings)
        if self._sc_override == "active":
            self._sc_override = "dismissed"  # choix manuel pendant la partie : il l'emporte
        self._start_runner()
        self.lbl_dirty.config(text="")

    def _start_runner(self) -> None:
        """Lance le mode choisi, ou l'affichage Star Citizen tant que la bascule automatique est active."""
        if self._sc_override == "active":
            self.runner.start({**self.settings, "mode": "starcitizen"})
        else:
            self.runner.start(self.settings)

    def _watch_game(self) -> None:
        import psutil

        while True:
            try:
                running = any((p.info.get("name") or "").lower() == "starcitizen.exe"
                              for p in psutil.process_iter(["name"]))
            except Exception:
                running = self._game_running
            if running != self._game_running:
                self._game_running = running
                self.events.put("game:" + ("on" if running else "off"))
            time.sleep(3)

    def _on_game(self, running: bool) -> None:
        if running and self.settings.get("sc_auto_switch") and self.settings["mode"] != "starcitizen" \
                and self._sc_override is None:
            log.info("Star Citizen lancé : bascule sur l'affichage du jeu")
            self._sc_override = "active"
            self._start_runner()
        elif not running:
            was = self._sc_override
            self._sc_override = None
            if was == "active":
                log.info("Star Citizen fermé : retour au mode %s", self.settings["mode"])
                self._start_runner()

    def show(self) -> None:
        self._visible = True
        self.root.deiconify()
        self._dark_titlebar()
        self.root.lift()
        self.root.attributes("-topmost", True)
        self.root.after(200, lambda: self.root.attributes("-topmost", False))
        self.root.focus_force()
        self._render_wpreview(force=True)

    def _dark_titlebar(self) -> None:
        try:
            import ctypes
            hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id())
            v = ctypes.c_int(1)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(v), ctypes.sizeof(v))
        except Exception:
            pass

    def hide(self) -> None:
        self._visible = False
        self.root.withdraw()

    def quit(self) -> None:
        log.info("arrêt demandé")
        self.runner.stop()
        if hasattr(self, "tray"):
            self.tray.stop()
        self.root.destroy()

    # ================================================================= boucles tkinter
    def _tick(self) -> None:
        while True:
            try:
                ev = self.events.get_nowait()
            except queue.Empty:
                break
            if ev == "show":
                self.show()
            elif ev == "quit":
                self.quit()
                return
            elif ev.startswith("mode:"):
                self.set_mode(ev[5:])
            elif ev.startswith("game:"):
                self._on_game(ev == "game:on")
        self.lbl_screen.config(text=self.runner.screen_status)
        prefix = "Star Citizen lancé, bascule automatique · " if self._sc_override == "active" else ""
        self.lbl_mode.config(text=prefix + self.runner.mode_status)
        if hasattr(self, "lbl_discord"):
            from discord_rpc import TOKEN_FILE
            self.lbl_discord.config(text="Autorisation accordée, le jeton se renouvelle tout seul."
                                    if TOKEN_FILE.exists() else "Pas encore autorisée : Discord la demandera.")
        self.root.after(300, self._tick)

    def _preview_tick(self) -> None:
        """Aperçu en direct : copie réduite de la dernière image envoyée à l'écran."""
        from PIL import Image, ImageDraw, ImageTk

        if self._visible:
            scr = self.runner.screen
            fb = getattr(scr, "fb", None) if scr else None
            if fb is not None and fb is not getattr(self, "_last_fb", None):
                self._last_fb = fb
                img = fb.resize((PREVIEW_W, 462 * PREVIEW_W // 1920), Image.LANCZOS)
                self._prev_img = ImageTk.PhotoImage(img)
                self.preview.config(image=self._prev_img)
            elif fb is None and getattr(self, "_last_fb", 1) is not None:
                self._last_fb = None
                img = Image.new("RGB", (PREVIEW_W, 462 * PREVIEW_W // 1920), "#0b0d10")
                ImageDraw.Draw(img).text((PREVIEW_W / 2, 115), "Écran non connecté", fill="#6b7380", anchor="mm")
                self._prev_img = ImageTk.PhotoImage(img)
                self.preview.config(image=self._prev_img)
            if self.nb.index("current") == 1:  # onglet Widgets : aperçu vivant
                now = time.time()
                if now - getattr(self, "_wprev_t", 0) > 1:
                    self._wprev_t = now
                    self._render_wpreview()
        self.root.after(250, self._preview_tick)

    # ================================================================= zone de notification
    def _start_tray(self) -> None:
        import pystray
        from pystray import Menu, MenuItem as Item

        from modes import MODES

        def mode_item(key, label):
            return Item(label, lambda: self.events.put(f"mode:{key}"),
                        checked=lambda _: self.settings["mode"] == key, radio=True)

        menu = Menu(
            Item("Configuration…", lambda: self.events.put("show"), default=True),
            Menu.SEPARATOR,
            *[mode_item(k, lbl) for k, (lbl, _) in MODES.items()],
            Menu.SEPARATOR,
            Item("Quitter", lambda: self.events.put("quit")),
        )
        self.tray = pystray.Icon("akp02", make_icon(64), "Écran AKP02", menu)
        threading.Thread(target=self.tray.run, daemon=True).start()

    def _listen(self) -> None:
        srv = self._server
        while True:
            try:
                c, _ = srv.accept()
                if c.recv(16).strip() == b"show":
                    self.events.put("show")
                c.close()
            except OSError:
                return


def main() -> None:
    show = "--config" in sys.argv
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        srv.bind(("127.0.0.1", PORT))
        srv.listen(2)
    except OSError:  # déjà lancée : on lui demande d'ouvrir sa fenêtre
        try:
            with socket.create_connection(("127.0.0.1", PORT), timeout=2) as c:
                c.sendall(b"show")
        except OSError:
            pass
        return
    log.info("démarrage (%s)", " ".join(sys.argv[1:]) or "sans argument")
    App._server = srv
    app = App(show)
    app.root.mainloop()


if __name__ == "__main__":
    main()
