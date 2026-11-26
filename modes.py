"""Modes d'affichage de l'AKP02. Chacun tourne jusqu'à ce que `stop` soit levé.

Signature commune : mode(screen, stop, settings, status), où status(texte) décrit l'état courant.
"""
from __future__ import annotations

import threading
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageSequence

from akp02 import AKP02, H, W, _fit

FIT = {"Recadrer": "cover", "Ajuster": "contain", "Étirer": "stretch"}


def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    for name in (("segoeuib.ttf", "arialbd.ttf") if bold else ("segoeui.ttf", "arial.ttf")):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            pass
    return ImageFont.load_default(size)


def message(screen: AKP02, title: str, sub: str = "") -> None:
    im = Image.new("RGB", (W, H), "#111214")
    d = ImageDraw.Draw(im)
    d.text((W / 2, H / 2 - (30 if sub else 0)), title, font=font(64, True), fill="#f2f3f5", anchor="mm")
    if sub:
        d.text((W / 2, H / 2 + 50), sub, font=font(34), fill="#949ba4", anchor="mm")
    screen.show(im)


# ---- image fixe -----------------------------------------------------------------------
def run_image(screen: AKP02, stop: threading.Event, s: dict, status) -> None:
    path = s.get("image", "")
    if not path or not Path(path).exists():
        message(screen, "Aucune image choisie", "Choisis un fichier dans la configuration")
        status("image : aucun fichier")
    else:
        screen.show(Image.open(path), fit=FIT.get(s.get("fit"), "cover"))
        status(f"image : {Path(path).name}")
    stop.wait()


# ---- animation ---------------------------------------------------------------------------
def run_anim(screen: AKP02, stop: threading.Event, s: dict, status) -> None:
    path = s.get("animation", "")
    if not path or not Path(path).exists():
        message(screen, "Aucune animation choisie", "Choisis un GIF ou un WebP animé dans la configuration")
        status("animation : aucun fichier")
        stop.wait()
        return
    fit = FIT.get(s.get("fit"), "cover")
    frames, delays = [], []
    for f in ImageSequence.Iterator(Image.open(path)):
        frames.append(_fit(f.convert("RGB"), fit))
        delays.append(max(0.02, f.info.get("duration", 100) / 1000))
    status(f"animation : {Path(path).name}, {len(frames)} images")
    while not stop.is_set():
        for f, d in zip(frames, delays):
            t = time.time()
            screen.show(f)
            if stop.wait(max(0, d - (time.time() - t))):
                return


# ---- tableau de bord ------------------------------------------------------------------------
BG, FG, DIM, ACC = "#0d1117", "#e6edf3", "#7d8590", "#2f81f7"
JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
        "septembre", "octobre", "novembre", "décembre"]


def _bar(d, x, y, w, h, frac, color):
    d.rounded_rectangle([x, y, x + w, y + h], radius=h // 2, fill="#21262d")
    if frac > 0:
        d.rounded_rectangle([x, y, x + max(h, int(w * min(1, frac))), y + h], radius=h // 2, fill=color)


def _human(n: float) -> str:
    for u in ("o/s", "Ko/s", "Mo/s", "Go/s"):
        if n < 1024:
            return f"{n:.0f} {u}" if u == "o/s" else f"{n:.1f} {u}"
        n /= 1024
    return f"{n:.1f} To/s"


def run_dashboard(screen: AKP02, stop: threading.Event, s: dict, status) -> None:
    import psutil

    f_clock, f_date, f_big, f_lbl, f_net = font(150, True), font(40), font(64, True), font(30), font(44, True)
    PX = 760
    CW = (W - PX) // 3
    psutil.cpu_percent(None)
    net0, t_net = psutil.net_io_counters(), time.time()
    status("tableau de bord")
    while not stop.is_set():
        now = time.localtime()
        im = Image.new("RGB", (W, H), BG)
        d = ImageDraw.Draw(im)
        d.line([(PX - 30, 50), (PX - 30, H - 50)], fill="#30363d", width=2)
        d.text((PX // 2, 200), time.strftime("%H:%M:%S", now), font=f_clock, fill=FG, anchor="mm")
        d.text((PX // 2, 330), f"{JOURS[now.tm_wday]} {now.tm_mday} {MOIS[now.tm_mon - 1]} {now.tm_year}",
               font=f_date, fill=DIM, anchor="mm")
        cpu = psutil.cpu_percent(None)
        mem = psutil.virtual_memory()
        net, t = psutil.net_io_counters(), time.time()
        dt = max(1e-3, t - t_net)
        down, up = (net.bytes_recv - net0.bytes_recv) / dt, (net.bytes_sent - net0.bytes_sent) / dt
        net0, t_net = net, t
        bw = CW - 60
        for i, lbl in enumerate(("PROCESSEUR", "MÉMOIRE", "RÉSEAU")):
            d.text((PX + i * CW + 20, 70), lbl, font=f_lbl, fill=DIM)
        x = PX + 20
        d.text((x, 150), f"{cpu:.0f} %", font=f_big, fill=FG)
        _bar(d, x, 250, bw, 18, cpu / 100, ACC if cpu < 80 else "#f85149")
        freq = psutil.cpu_freq()
        if freq:
            d.text((x, 290), f"{freq.current / 1000:.2f} GHz", font=f_lbl, fill=DIM)
        x = PX + CW + 20
        d.text((x, 150), f"{mem.percent:.0f} %", font=f_big, fill=FG)
        _bar(d, x, 250, bw, 18, mem.percent / 100, "#a371f7")
        d.text((x, 290), f"{mem.used / 2**30:.1f} / {mem.total / 2**30:.0f} Go", font=f_lbl, fill=DIM)
        x = PX + 2 * CW + 20
        d.text((x, 150), f"↓ {_human(down)}", font=f_net, fill="#3fb950")
        d.text((x, 220), f"↑ {_human(up)}", font=f_net, fill="#d29922")
        screen.show(im)
        stop.wait(max(0.05, 1 - (time.time() % 1)))


# ---- écran éteint ---------------------------------------------------------------------------------
def run_off(screen: AKP02, stop: threading.Event, s: dict, status) -> None:
    screen.screen_off()
    status("écran éteint")
    stop.wait()


# ---- widgets ---------------------------------------------------------------------------------------
def run_starcitizen(screen: AKP02, stop: threading.Event, s: dict, status) -> None:
    """Disposition dédiée au jeu (réglage widgets_sc), affichée aussi automatiquement quand le jeu tourne."""
    import widgets

    run_widgets(screen, stop, {**s, "widgets": s.get("widgets_sc") or widgets.DEFAULT_SC_LAYOUT}, status)


def run_widgets(screen: AKP02, stop: threading.Event, s: dict, status) -> None:
    import widgets

    layout = s.get("widgets") or widgets.DEFAULT_LAYOUT
    src = widgets.sources_for(layout)
    names = ", ".join(widgets.CATALOG[w["type"]][0] for w in layout if w.get("type") in widgets.CATALOG)
    status(f"widgets : {names}")
    shown = None
    while not stop.is_set():
        key = widgets.state_key(layout, src)
        if key != shown:
            shown = key
            screen.show(widgets.render(layout, src))
        stop.wait(0.05)


# ---- Discord --------------------------------------------------------------------------------------
def run_discord(screen: AKP02, stop: threading.Event, s: dict, status) -> None:
    import voice_panel
    from sources import get_source

    src = get_source("discord")
    p = voice_panel.Panel(screen)
    seen = None
    while not stop.is_set():
        if src.version != seen:
            seen = src.version
            try:
                members = [src.members[u] for u in list(src.order) if u in src.members]
            except RuntimeError:  # modifié pendant la lecture : on réessaie au tour suivant
                seen = None
                continue
            ch = voice_panel.Channel(*src.channel) if src.channel else None
            # copie : Panel compare l'état affiché à celui-ci
            p.set_channel(ch, [voice_panel.Member(**vars(m)) for m in members])
            p.status = "" if src.status in ("connecté", "pas dans un salon") else f"Discord : {src.status}"
            p.refresh()
            status(f"Discord : {src.status}" + (f", salon « {src.channel[0]} »" if src.channel else ""))
        stop.wait(0.03)


def run_demo(screen: AKP02, stop: threading.Event, s: dict, status) -> None:
    import voice_panel

    status("démo du salon vocal")
    voice_panel.run_demo(screen, 6, stop)


MODES = {
    "widgets": ("Widgets", run_widgets),
    "starcitizen": ("Star Citizen", run_starcitizen),
    "discord": ("Salon vocal Discord", run_discord),
    "tableau": ("Tableau de bord", run_dashboard),
    "image": ("Image", run_image),
    "animation": ("Animation", run_anim),
    "demo": ("Démo du salon vocal", run_demo),
    "eteint": ("Écran éteint", run_off),
}
