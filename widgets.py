"""Widgets de l'écran AKP02 : chaque widget dessine une carte dans la bande 1920×462.

Une disposition est une liste de dictionnaires : {"type": "horloge", "largeur": 2, ...options}.
Les largeurs sont relatives : [2, 1, 1] donne une carte de moitié puis deux quarts.
"""
from __future__ import annotations

import calendar
import math
import time
from dataclasses import dataclass, field

from PIL import Image, ImageDraw, ImageFont

from textdraw import Draw

from akp02 import H, W

# ---- style ---------------------------------------------------------------------------
BG, CARD, CARD_HI = "#0b0d10", "#16191f", "#1d2129"
FG, SUB, DIM, LINE = "#f2f4f8", "#aab1bd", "#6b7380", "#262b33"
BLUE, GREEN, PURPLE, ORANGE, RED, CYAN, YELLOW = "#4c8dff", "#2fbf71", "#a274ff", "#ff9f43", "#ff5c5c", "#38c6e8", "#ffd166"
MARGIN, GAP, RADIUS, PAD = 14, 14, 24, 26

_fonts: dict = {}


def font(size: int, weight: str = "regular") -> ImageFont.FreeTypeFont:
    key = (size, weight)
    if key not in _fonts:
        names = {"regular": ("segoeui.ttf", "arial.ttf"), "semi": ("seguisb.ttf", "segoeuib.ttf", "arialbd.ttf"),
                 "bold": ("segoeuib.ttf", "arialbd.ttf"), "light": ("segoeuil.ttf", "segoeui.ttf", "arial.ttf")}[weight]
        for n in names:
            try:
                _fonts[key] = ImageFont.truetype(n, size)
                break
            except OSError:
                continue
        else:
            _fonts[key] = ImageFont.load_default(size)
    return _fonts[key]


def clean(text: str) -> str:
    """Espaces normalisés ; les emojis sont gardés, textdraw.Draw les dessine en couleur."""
    return " ".join((text or "").split())


def fit_text(d: ImageDraw.ImageDraw, text: str, f, max_w: float) -> str:
    text = clean(text)
    if d.textlength(text, font=f) <= max_w:
        return text
    while text and d.textlength(text + "…", font=f) > max_w:
        text = text[:-1]
    return text + "…"


def fit_font(d, text: str, max_w: float, start: int, weight: str = "semi", minimum: int = 14):
    size = start
    while size > minimum and d.textlength(text, font=font(size, weight)) > max_w:
        size -= 2
    return font(size, weight)


def human_rate(n: float) -> str:
    for u in ("o/s", "Ko/s", "Mo/s", "Go/s"):
        if n < 1000:
            return f"{n:.0f} {u}" if u == "o/s" or n >= 100 else f"{n:.1f} {u}"
        n /= 1024
    return f"{n:.1f} To/s"


def gib(n: float) -> str:
    return f"{n / 2**30:.1f}".replace(".", ",")


@dataclass
class Box:
    x: int
    y: int
    w: int
    h: int

    @property
    def r(self) -> int:
        return self.x + self.w

    @property
    def b(self) -> int:
        return self.y + self.h


@dataclass
class Ctx:
    """Ce qu'un widget reçoit pour dessiner."""
    img: Image.Image
    d: ImageDraw.ImageDraw
    box: Box
    opts: dict = field(default_factory=dict)

    @property
    def inner(self) -> Box:
        b = self.box
        return Box(b.x + PAD, b.y + PAD - 4, b.w - 2 * PAD, b.h - 2 * PAD + 4)

    @property
    def compact(self) -> bool:
        """Carte d'une seule rangée (demi-hauteur) : les widgets passent en présentation resserrée."""
        return self.box.h < 300


def title(c: Ctx, text: str, color: str = DIM, right: str = "") -> None:
    i = c.inner
    tf = font(22, "semi")
    t = fit_text(c.d, text.upper(), tf, i.w)
    c.d.text((i.x, i.y), t, font=tf, fill=color)
    room = i.w - c.d.textlength(t, font=tf) - 16
    if right and room > 50:  # le texte de droite n'est affiché que s'il reste de la place
        f = font(22)
        c.d.text((i.r, i.y), fit_text(c.d, right, f, room), font=f, fill=DIM, anchor="ra")


def bar(d, x, y, w, h, frac, color, track=LINE):
    d.rounded_rectangle([x, y, x + w, y + h], radius=h / 2, fill=track)
    if frac > 0.002:
        d.rounded_rectangle([x, y, x + max(h, w * min(1.0, frac)), y + h], radius=h / 2, fill=color)


def _mix(c1: str, c2: str, t: float) -> tuple:
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return tuple(round(a[k] + (b[k] - a[k]) * t) for k in range(3))


def sparkline(c: Ctx, box: Box, values, color: str, vmax: float | None = None) -> None:
    vals = list(values)
    if len(vals) < 2:
        return
    top = vmax or max(max(vals), 1e-9)
    n = len(vals)
    pts = [(box.x + box.w * i / (n - 1), box.b - box.h * min(1.0, v / top)) for i, v in enumerate(vals)]
    # dégradé sous la courbe : bandes de plus en plus sombres vers le bas
    layer = Image.new("RGB", (box.w + 1, box.h + 1), CARD)
    mask = Image.new("L", layer.size, 0)
    ImageDraw.Draw(mask).polygon([(x - box.x, y - box.y) for x, y in pts] + [(box.w, box.h), (0, box.h)], fill=255)
    ld = ImageDraw.Draw(layer)
    for yy in range(box.h + 1):
        ld.line([(0, yy), (box.w, yy)], fill=_mix(color, CARD, 0.55 + 0.45 * yy / max(1, box.h)))
    c.img.paste(layer, (box.x, box.y), mask)
    c.d.line(pts, fill=color, width=3, joint="curve")


# ---- widgets -----------------------------------------------------------------------------
JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre",
        "novembre", "décembre"]


def w_horloge(c: Ctx, src) -> None:
    now = time.localtime()
    i = c.inner
    hm = time.strftime("%H:%M", now)
    secs = c.opts.get("secondes", True)
    f = fit_font(c.d, hm + (":00" if secs else ""), i.w, min(190, int(i.h * 0.6)), "semi", 30)
    tw = c.d.textlength(hm, font=f)
    sf = font(max(18, int(f.size * 0.42)), "light")
    sw = c.d.textlength(f":{now.tm_sec:02d}", font=sf) if secs else 0
    x0 = i.x + (i.w - tw - sw) / 2
    cy = i.y + i.h * (0.36 if c.compact else 0.44)
    c.d.text((x0, cy), hm, font=f, fill=FG, anchor="lm")
    if secs:
        c.d.text((x0 + tw + 4, cy + f.size * 0.22), f":{now.tm_sec:02d}", font=sf, fill=DIM, anchor="ls")
    date = f"{JOURS[now.tm_wday].capitalize()} {now.tm_mday} {MOIS[now.tm_mon - 1]}"
    df = fit_font(c.d, date, i.w, 28 if c.compact else 38, "regular", 16)
    c.d.text((i.x + i.w / 2, cy + f.size * 0.62 + (6 if c.compact else 0)), date, font=df, fill=SUB, anchor="mm")
    if not c.compact:  # semaine et jour de l'année
        sub = f"semaine {time.strftime('%V', now)} · jour {now.tm_yday}"
        c.d.text((i.x + i.w / 2, i.b - 8), sub, font=font(22), fill=DIM, anchor="mb")


def _gauge_card(c: Ctx, label: str, pct: float, color: str, hist, detail: str, right: str = "") -> None:
    i = c.inner
    title(c, label, right=right)
    if c.compact:  # chiffre, détail, petite courbe ou barre
        big = font(58, "semi")
        c.d.text((i.x, i.y + 26), f"{pct:.0f}", font=big, fill=FG)
        pw = c.d.textlength(f"{pct:.0f}", font=big)
        c.d.text((i.x + pw + 4, i.y + 26 + big.size * 0.24), "%", font=font(28, "semi"), fill=color)
        df = fit_font(c.d, detail, i.w, 20, "regular", 14)
        c.d.text((i.x, i.y + 98), fit_text(c.d, detail, df, i.w), font=df, fill=SUB)
        if hist is not None:
            sparkline(c, Box(i.x, i.y + 126, i.w, max(16, i.b - i.y - 128)), hist, color, 100)
        else:
            bar(c.d, i.x, i.b - 14, i.w, 12, pct / 100, color)
        return
    big = font(96 if i.w > 300 else 76, "semi")
    c.d.text((i.x, i.y + 40), f"{pct:.0f}", font=big, fill=FG)
    pw = c.d.textlength(f"{pct:.0f}", font=big)
    c.d.text((i.x + pw + 6, i.y + 40 + big.size * 0.28), "%", font=font(40, "semi"), fill=color)
    df = fit_font(c.d, detail, i.w, 26, "regular", 18)
    c.d.text((i.x, i.y + 40 + big.size * 1.12), fit_text(c.d, detail, df, i.w), font=df, fill=SUB)
    gy = i.y + 40 + int(big.size * 1.12) + 44
    if hist is not None:
        sparkline(c, Box(i.x, gy, i.w, max(30, i.b - gy - 4)), hist, color, 100)
    else:
        bar(c.d, i.x, i.b - 18, i.w, 16, pct / 100, color)


def w_processeur(c: Ctx, src) -> None:
    s = src["systeme"]
    d = s.data
    if not d:
        return title(c, "Processeur")
    color = BLUE if d["cpu"] < 80 else RED
    _gauge_card(c, "Processeur", d["cpu"], color, s.cpu_hist,
                f"{d['freq'] / 1000:.2f} GHz · {d['cores']} cœurs".replace(".", ","))


def w_memoire(c: Ctx, src) -> None:
    d = src["systeme"].data
    if not d:
        return title(c, "Mémoire")
    _gauge_card(c, "Mémoire", d["mem_pct"], PURPLE, None, f"{gib(d['mem_used'])} / {gib(d['mem_total'])} Go")


def w_gpu(c: Ctx, src) -> None:
    g = src["gpu"]
    d = g.data
    name = (g.name or "Carte graphique").replace("AMD Radeon ", "").replace("NVIDIA GeForce ", "")
    label = "Carte graphique" if c.inner.w > 420 else "GPU"
    if not d:
        title(c, label, right=name)
        if g.error:
            c.d.text((c.inner.x, c.inner.y + 60), fit_text(c.d, g.error, font(24), c.inner.w), font=font(24), fill=DIM)
        return
    vram = f"{gib(d['vram_used'])} / {gib(d['vram_total'])} Go" if d["vram_total"] else f"{gib(d['vram_used'])} Go"
    _gauge_card(c, label, d["load"], GREEN, g.hist, f"mémoire {vram}", right=name)


def w_reseau(c: Ctx, src) -> None:
    s = src["systeme"]
    d = s.data
    i = c.inner
    title(c, "Réseau")
    if not d:
        return
    vals = (("↓", d["down"], GREEN), ("↑", d["up"], ORANGE))
    if c.compact:  # les deux débits côte à côte
        half = i.w / 2
        for k, (arrow, val, color) in enumerate(vals):
            x = i.x + k * half
            f = fit_font(c.d, human_rate(val), half - 40, 32, "semi", 16)
            c.d.text((x, i.y + 32), arrow, font=font(32, "bold"), fill=color)
            c.d.text((x + 28, i.y + 34), human_rate(val), font=f, fill=FG)
        gy = i.y + 86
    else:
        for k, (arrow, val, color) in enumerate(vals):
            y = i.y + 44 + k * 62
            c.d.text((i.x, y), arrow, font=font(46, "bold"), fill=color)
            c.d.text((i.x + 44, y + 2), human_rate(val), font=font(44, "semi"), fill=FG)
        gy = i.y + 44 + 2 * 62 + 16
    top = max(max(s.down_hist), max(s.up_hist), 1024)
    gb = Box(i.x, gy, i.w, max(30, i.b - gy - 4))
    sparkline(c, gb, s.down_hist, GREEN, top)
    pts = [(gb.x + gb.w * j / 59, gb.b - gb.h * min(1, v / top)) for j, v in enumerate(s.up_hist)]
    c.d.line(pts, fill=ORANGE, width=2)


def w_disques(c: Ctx, src) -> None:
    d = src["systeme"].data
    i = c.inner
    title(c, "Disques")
    if not d:
        return
    row = 46 if c.compact else 70
    disks = d["disks"][: max(1, (i.h - 36) // row)]
    step = (i.h - 38) / max(1, len(disks))
    for k, (dev, used, total) in enumerate(disks):
        y = i.y + 38 + k * step
        pct = used / total if total else 0
        c.d.text((i.x, y), dev, font=font(22 if c.compact else 28, "semi"), fill=FG)
        c.d.text((i.r, y + 2), f"{(total - used) / 2**30:.0f} Go libres", font=font(18 if c.compact else 22), fill=SUB,
                 anchor="ra")
        bar(c.d, i.x, y + (30 if c.compact else 40), i.w, 8 if c.compact else 12, pct, RED if pct > 0.9 else CYAN)


def w_media(c: Ctx, src) -> None:
    m = src["media"]
    d = m.data
    i = c.inner
    if not d or not d.get("title"):
        title(c, "Média")
        c.d.text((i.x + i.w / 2, i.y + i.h / 2), "Rien en lecture", font=font(32), fill=DIM, anchor="mm")
        return
    if c.opts.get("pochette", False):
        cs = min(i.h, int(i.w * 0.42))
        cover = m.cover
        cx, cy = i.x, i.y + (i.h - cs) // 2
        if cover is not None:
            im = cover.resize((cs, cs), Image.LANCZOS)
            mask = Image.new("L", (cs, cs), 0)
            ImageDraw.Draw(mask).rounded_rectangle([0, 0, cs - 1, cs - 1], radius=18, fill=255)
            c.img.paste(im, (cx, cy), mask)
        else:
            c.d.rounded_rectangle([cx, cy, cx + cs, cy + cs], radius=18, fill=CARD_HI)
            c.d.text((cx + cs / 2, cy + cs / 2), "♪", font=font(cs // 2), fill=DIM, anchor="mm")
        tx = cx + cs + 28
    else:
        tx = i.x
    tw = i.r - tx
    if tw < 80:
        return
    app = d.get("app", "")
    col = GREEN if d["playing"] else DIM
    if d["playing"]:  # lecture / pause dessinés, la police n'a pas ces symboles
        c.d.polygon([(tx, i.y + 4), (tx + 14, i.y + 12), (tx, i.y + 20)], fill=col)
    else:
        c.d.rectangle([tx, i.y + 4, tx + 4, i.y + 20], fill=col)
        c.d.rectangle([tx + 9, i.y + 4, tx + 13, i.y + 20], fill=col)
    c.d.text((tx + 24, i.y), fit_text(c.d, app.upper(), font(20, "semi"), tw - 24), font=font(20, "semi"), fill=col)
    fmt = lambda s: f"{s // 60}:{s % 60:02d}"
    if c.compact:  # titre, artiste, barre de progression
        tf = fit_font(c.d, d["title"], tw, 36, "semi", 22)
        c.d.text((tx, i.y + 30), fit_text(c.d, d["title"], tf, tw), font=tf, fill=FG)
        c.d.text((tx, i.y + 30 + tf.size + 8), fit_text(c.d, d["artist"] or "", font(24), tw), font=font(24), fill=SUB)
        if d.get("end"):
            y = i.b - 26
            times = f"{fmt(d['pos'])} / {fmt(d['end'])}"
            twid = c.d.textlength(times, font=font(18))
            bar(c.d, tx, y + 6, tw - twid - 14, 8, d["pos"] / d["end"], col)
            c.d.text((tx + tw, y + 10), times, font=font(18), fill=SUB, anchor="rm")
        return
    tf = fit_font(c.d, d["title"], tw, 48, "semi", 30)
    c.d.text((tx, i.y + 42), fit_text(c.d, d["title"], tf, tw), font=tf, fill=FG)
    c.d.text((tx, i.y + 42 + tf.size + 14), fit_text(c.d, d["artist"] or "", font(32), tw), font=font(32), fill=SUB)
    if d.get("album") and d["album"] != d["title"]:
        c.d.text((tx, i.y + 42 + tf.size + 58), fit_text(c.d, d["album"], font(24), tw), font=font(24), fill=DIM)
    if d.get("end"):
        y = i.b - 46
        bar(c.d, tx, y, tw, 10, d["pos"] / d["end"], GREEN if d["playing"] else DIM)
        c.d.text((tx, y + 20), fmt(d["pos"]), font=font(22), fill=SUB)
        c.d.text((tx + tw, y + 20), fmt(d["end"]), font=font(22), fill=SUB, anchor="ra")


WMO = {0: ("Ciel dégagé", "soleil"), 1: ("Peu nuageux", "soleil-nuage"), 2: ("Partiellement nuageux", "soleil-nuage"),
       3: ("Couvert", "nuage"), 45: ("Brouillard", "brouillard"), 48: ("Brouillard givrant", "brouillard"),
       51: ("Bruine légère", "pluie"), 53: ("Bruine", "pluie"), 55: ("Bruine forte", "pluie"),
       56: ("Bruine verglaçante", "pluie"), 57: ("Bruine verglaçante", "pluie"),
       61: ("Pluie faible", "pluie"), 63: ("Pluie", "pluie"), 65: ("Forte pluie", "pluie"),
       66: ("Pluie verglaçante", "pluie"), 67: ("Pluie verglaçante", "pluie"),
       71: ("Neige faible", "neige"), 73: ("Neige", "neige"), 75: ("Forte neige", "neige"), 77: ("Grains de neige", "neige"),
       80: ("Averses", "pluie"), 81: ("Averses", "pluie"), 82: ("Fortes averses", "pluie"),
       85: ("Averses de neige", "neige"), 86: ("Averses de neige", "neige"),
       95: ("Orage", "orage"), 96: ("Orage et grêle", "orage"), 99: ("Orage et grêle", "orage")}


def weather_icon(d: ImageDraw.ImageDraw, cx: float, cy: float, s: float, kind: str, day: bool = True) -> None:
    def sun(x, y, r):
        if day:
            for k in range(8):
                a = k * math.pi / 4
                d.line([x + math.cos(a) * r * 1.35, y + math.sin(a) * r * 1.35, x + math.cos(a) * r * 1.75,
                        y + math.sin(a) * r * 1.75], fill=YELLOW, width=max(2, int(r / 5)))
            d.ellipse([x - r, y - r, x + r, y + r], fill=YELLOW)
        else:  # lune
            d.ellipse([x - r, y - r, x + r, y + r], fill="#d9dde6")
            d.ellipse([x - r * 0.35, y - r * 1.15, x + r * 1.45, y + r * 0.65], fill=CARD)

    def cloud(x, y, w, col="#c9d1dd"):
        h = w * 0.5
        d.ellipse([x - w * 0.5, y - h * 0.25, x - w * 0.05, y + h * 0.5], fill=col)
        d.ellipse([x - w * 0.25, y - h * 0.75, x + w * 0.3, y + h * 0.4], fill=col)
        d.ellipse([x + w * 0.05, y - h * 0.35, x + w * 0.5, y + h * 0.5], fill=col)
        d.rectangle([x - w * 0.28, y + h * 0.05, x + w * 0.28, y + h * 0.5], fill=col)

    if kind == "soleil":
        sun(cx, cy, s * 0.32)
    elif kind == "soleil-nuage":
        sun(cx - s * 0.18, cy - s * 0.15, s * 0.24)
        cloud(cx + s * 0.08, cy + s * 0.12, s * 0.75)
    elif kind == "nuage":
        cloud(cx, cy, s * 0.9)
    elif kind == "brouillard":
        for k in range(4):
            y = cy - s * 0.3 + k * s * 0.2
            d.rounded_rectangle([cx - s * 0.42 + (k % 2) * s * 0.08, y, cx + s * 0.42, y + s * 0.07], radius=s * 0.035,
                                fill="#aab1bd")
    else:
        cloud(cx, cy - s * 0.12, s * 0.85, "#aeb8c6")
        for k in range(3):
            x = cx - s * 0.25 + k * s * 0.25
            y = cy + s * 0.25
            if kind == "pluie":
                d.line([x, y, x - s * 0.07, y + s * 0.2], fill=CYAN, width=max(2, int(s / 22)))
            elif kind == "neige":
                d.ellipse([x - s * 0.04, y + s * 0.05, x + s * 0.04, y + s * 0.13], fill="white")
        if kind == "orage":
            d.polygon([(cx + s * 0.02, cy + s * 0.12), (cx - s * 0.12, cy + s * 0.34), (cx, cy + s * 0.34),
                       (cx - s * 0.08, cy + s * 0.52), (cx + s * 0.16, cy + s * 0.26), (cx + s * 0.04, cy + s * 0.26)],
                      fill=YELLOW)


def w_meteo(c: Ctx, src) -> None:
    m = src["meteo"]
    d = m.data
    i = c.inner
    if not d or "erreur" in d:
        title(c, "Météo")
        msg = (d or {}).get("erreur") or (m.error and "Météo injoignable") or "Chargement…"
        c.d.text((i.x + i.w / 2, i.y + i.h / 2), fit_text(c.d, msg, font(26), i.w), font=font(26), fill=DIM, anchor="mm")
        return
    title(c, "Météo", right=d["lieu"])
    desc, kind = WMO.get(d["code"], ("", "nuage"))
    wide = i.w > 560
    s = min(170, i.h * (0.62 if c.compact else 0.55), i.w * 0.42)
    top = i.y + (34 if c.compact else 50)
    weather_icon(c.d, i.x + s / 2, top + s / 2, s, kind, d["jour"])
    tx = i.x + s + 20
    temp = f"{d['temp']:.0f}°"
    tf = fit_font(c.d, temp, (i.r if not wide else i.x + i.w * 0.45) - tx, 64 if c.compact else 96, "semi", 30)
    c.d.text((tx, top - 10), temp, font=tf, fill=FG)
    left_w = (i.w * 0.5 if wide else i.w)
    df = font(22 if c.compact else 28)
    c.d.text((tx, top + tf.size * 1.05), fit_text(c.d, desc, df, i.x + left_w - tx), font=df, fill=SUB)
    if not c.compact:
        extra = f"Ressenti {d['ressenti']:.0f}° · vent {d['vent']:.0f} km/h · {d['humidite']} %"
        ef = fit_font(c.d, extra, left_w, 22, "regular", 16)
        c.d.text((i.x, i.y + 60 + s), fit_text(c.d, extra, ef, left_w), font=ef, fill=DIM)
    days = d["jours"][1:]
    if wide and days and c.compact:  # prévisions resserrées : jour, icône, max / min
        col = min(120, (i.w * 0.5) / len(days))
        x0 = i.r - col * len(days)
        for k, (date, code, tmax, tmin) in enumerate(days):
            x = x0 + k * col + col / 2
            wd = JOURS[time.strptime(date, "%Y-%m-%d").tm_wday][:3]
            c.d.text((x, i.y + 30), wd.capitalize() + ".", font=font(20, "semi"), fill=SUB, anchor="ma")
            weather_icon(c.d, x, i.y + 88, 52, WMO.get(code, ("", "nuage"))[1])
            c.d.text((x, i.y + 124), f"{tmax:.0f}° / {tmin:.0f}°", font=font(20), fill=FG, anchor="ma")
    elif wide and days:  # prévisions à droite si la carte est large
        col = 120
        x0 = i.r - col * len(days)
        for k, (date, code, tmax, tmin) in enumerate(days):
            x = x0 + k * col + col / 2
            wd = JOURS[time.strptime(date, "%Y-%m-%d").tm_wday][:3]
            c.d.text((x, i.y + 50), wd.capitalize() + ".", font=font(24, "semi"), fill=SUB, anchor="ma")
            weather_icon(c.d, x, i.y + 140, 74, WMO.get(code, ("", "nuage"))[1])
            c.d.text((x, i.y + 200), f"{tmax:.0f}°", font=font(30, "semi"), fill=FG, anchor="ma")
            c.d.text((x, i.y + 238), f"{tmin:.0f}°", font=font(24), fill=DIM, anchor="ma")


def w_discord(c: Ctx, src) -> None:
    from voice_panel import load_avatar

    s = src["discord"]
    i = c.inner
    try:
        order, members, ch = list(s.order), dict(s.members), s.channel
    except RuntimeError:
        return
    if not ch:
        title(c, "Discord", color="#7289da")
        c.d.text((i.x + i.w / 2, i.y + i.h / 2), s.status.capitalize(), font=font(28), fill=DIM, anchor="mm")
        return
    title(c, ch[0], color="#8ea1e1", right=ch[1])
    n = len(order)
    if not n:
        c.d.text((i.x + i.w / 2, i.y + i.h / 2), "Personne", font=font(28), fill=DIM, anchor="mm")
        return
    area = Box(i.x, i.y + 40, i.w, i.h - 40)
    best = (1, 1, 20)
    for rows in (1, 2, 3):
        cols = math.ceil(n / rows)
        a = min(area.w / cols * 0.78, area.h / rows - 44, 150)
        if a > best[2]:
            best = (rows, cols, a)
    rows, cols, a = best
    a = int(a)
    cw, rh = area.w / cols, area.h / rows
    for k, uid in enumerate(order[: rows * cols]):
        m = members.get(uid)
        if not m:
            continue
        r, col = divmod(k, cols)
        in_row = min(cols, n - r * cols)
        x = area.x + (area.w - in_row * cw) / 2 + col * cw + cw / 2
        y = area.y + r * rh + (rh - a - 36) / 2 + a / 2
        ring = max(3, a // 22)
        if m.speaking:
            c.d.ellipse([x - a / 2 - 2 * ring, y - a / 2 - 2 * ring, x + a / 2 + 2 * ring, y + a / 2 + 2 * ring], fill=GREEN)
            c.d.ellipse([x - a / 2 - ring, y - a / 2 - ring, x + a / 2 + ring, y + a / 2 + ring], fill=CARD)
        av = load_avatar(m.avatar_url).resize((a * 2, a * 2), Image.LANCZOS)
        mask = Image.new("L", (a * 2, a * 2), 0)
        ImageDraw.Draw(mask).ellipse([0, 0, a * 2 - 1, a * 2 - 1], fill=255)
        av, mask = av.resize((a, a), Image.LANCZOS), mask.resize((a, a), Image.LANCZOS)
        if m.muted or m.deaf:
            av = Image.blend(av, Image.new("RGB", av.size, CARD), 0.4)
        c.img.paste(av, (int(x - a / 2), int(y - a / 2)), mask)
        if m.muted or m.deaf:
            br = max(9, a // 8)
            bx, by = x + a * 0.36, y + a * 0.36
            c.d.ellipse([bx - br - 3, by - br - 3, bx + br + 3, by + br + 3], fill=CARD)
            c.d.ellipse([bx - br, by - br, bx + br, by + br], fill=RED)
            c.d.line([bx - br * 0.5, by - br * 0.5, bx + br * 0.5, by + br * 0.5], fill="white", width=max(2, br // 4))
        f = font(max(16, min(26, a // 5)), "semi" if m.speaking else "regular")
        c.d.text((x, y + a / 2 + 2 * ring + 6), fit_text(c.d, m.name, f, cw - 10), font=f,
                 fill=FG if m.speaking else SUB, anchor="ma")


def w_discord_stream(c: Ctx, src) -> None:
    """Le partage d'écran regardé dans Discord, en direct."""
    s = src.get("discord_stream")
    i = c.inner
    if s is None or not s.available:
        title(c, "Partage d'écran", color="#8ea1e1")
        c.d.text((i.x + i.w / 2, i.y + i.h / 2), "Aucun partage en cours", font=font(26), fill=DIM, anchor="mm")
        return
    if not s.active:  # partage en cours mais pas ouvert : Discord n'envoie pas la vidéo
        title(c, "Partage d'écran", color="#8ea1e1")
        msg = f"{s.streamer} partage son écran"
        mf = fit_font(c.d, msg, i.w, 36 if not c.compact else 26, "semi", 16)
        c.d.text((i.x + i.w / 2, i.y + i.h * 0.45), fit_text(c.d, msg, mf, i.w), font=mf, fill=FG, anchor="mm")
        hint = "Ouverture automatique…" if s.auto_open else "Clique sur « Regarder » dans Discord pour l'afficher ici"
        hf = fit_font(c.d, hint, i.w, 22 if not c.compact else 17, "regular", 13)
        c.d.text((i.x + i.w / 2, i.y + i.h * 0.45 + mf.size + 4), fit_text(c.d, hint, hf, i.w), font=hf, fill=DIM,
                 anchor="mm")
        return
    # en-tête : diffuseur + pastille EN DIRECT
    f = font(20, "semi")
    pill = "EN DIRECT"
    pw = c.d.textlength(pill, font=f) + 20
    c.d.rounded_rectangle([i.r - pw, i.y - 2, i.r, i.y + 24], radius=6, fill="#d83c3e")
    c.d.text((i.r - pw / 2, i.y + 11), pill, font=f, fill="white", anchor="mm")
    c.d.text((i.x, i.y), fit_text(c.d, f"Écran de {s.streamer}".upper(), font(22, "semi"), i.w - pw - 16),
             font=font(22, "semi"), fill="#8ea1e1")
    area = Box(c.box.x + 10, i.y + 34, c.box.w - 20, c.box.b - 10 - (i.y + 34))
    fr = s.frame
    if fr is None:
        msg = "Fenêtre de Discord réduite" if s.note == "réduite" else "Capture en cours…"
        c.d.text((area.x + area.w / 2, area.y + area.h / 2), msg, font=font(24), fill=DIM, anchor="mm")
        return
    k = min(area.w / fr.width, area.h / fr.height)
    w, h = max(1, int(fr.width * k)), max(1, int(fr.height * k))
    im = fr.resize((w, h), Image.BILINEAR)
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, w - 1, h - 1], radius=14, fill=255)
    c.img.paste(im, (int(area.x + (area.w - w) / 2), int(area.y + (area.h - h) / 2)), mask)


def w_calendrier(c: Ctx, src) -> None:
    now = time.localtime()
    i = c.inner
    title(c, f"{MOIS[now.tm_mon - 1]} {now.tm_year}")
    weeks = calendar.Calendar(0).monthdayscalendar(now.tm_year, now.tm_mon)
    if c.compact:  # demi-hauteur : la semaine en cours seulement
        week = next(wk for wk in weeks if now.tm_mday in wk)
        cw = i.w / 7
        for k, day in enumerate(week):
            x = i.x + cw * k + cw / 2
            c.d.text((x, i.y + 52), "LMMJVSD"[k], font=font(20, "semi"), fill=DIM if k < 5 else "#8a6f6f", anchor="mm")
            if not day:
                continue
            y = i.y + 110
            if day == now.tm_mday:
                rr = min(cw * 0.46, 30)
                c.d.ellipse([x - rr, y - rr, x + rr, y + rr], fill=BLUE)
            c.d.text((x, y), str(day), font=font(int(min(30, cw * 0.5)), "semi" if day == now.tm_mday else "regular"),
                     fill=FG if day == now.tm_mday or k < 5 else "#b79a9a", anchor="mm")
        return
    top = i.y + 44
    cw = i.w / 7
    rh = (i.b - top) / (len(weeks) + 1)
    f = font(int(min(30, rh * 0.62, cw * 0.5)))
    for k, n in enumerate("LMMJVSD"):
        c.d.text((i.x + cw * k + cw / 2, top + rh / 2), n, font=font(f.size - 4, "semi"),
                 fill=DIM if k < 5 else "#8a6f6f", anchor="mm")
    for r, wk in enumerate(weeks):
        for k, day in enumerate(wk):
            if not day:
                continue
            x, y = i.x + cw * k + cw / 2, top + rh * (r + 1) + rh / 2
            if day == now.tm_mday:
                rr = min(cw, rh) * 0.46
                c.d.ellipse([x - rr, y - rr, x + rr, y + rr], fill=BLUE)
            c.d.text((x, y), str(day), font=f, fill=FG if day == now.tm_mday or k < 5 else "#b79a9a", anchor="mm")


def w_texte(c: Ctx, src) -> None:
    i = c.inner
    text = c.opts.get("texte") or "Ton texte ici"
    lines = text.split("\\n") if "\\n" in text else text.split("\n")
    size = 120
    while size > 18:
        f = font(size, "semi")
        if max(c.d.textlength(l, font=f) for l in lines) <= i.w and len(lines) * size * 1.2 <= i.h:
            break
        size -= 4
    f = font(size, "semi")
    y0 = i.y + (i.h - len(lines) * size * 1.2) / 2 + size * 0.6
    for k, l in enumerate(lines):
        c.d.text((i.x + i.w / 2, y0 + k * size * 1.2), l, font=f, fill=FG, anchor="mm")


# ---- Star Citizen ----------------------------------------------------------------------------------------
SC_ORANGE = "#f0a830"


def _fmt(n: float, dec: int = 0) -> str:
    s = f"{n:,.{dec}f}".replace(",", " ").replace(".", ",")
    return s.replace("-", "−")


def _sc_wait(c: Ctx, s, need: str) -> bool:
    """Carte d'attente quand le jeu n'envoie rien ; renvoie True si le widget peut dessiner."""
    i = c.inner
    if s is not None and s.connected and (getattr(s, need) is not None):
        return True
    title(c, "Star Citizen", color=SC_ORANGE)
    if s is None or not s.game_running:
        msg, sub = "En attente du jeu", "La télémétrie s'affichera au lancement de Star Citizen"
    elif not s.connected and s.error.startswith("Star Citizen introuvable"):
        msg, sub = "Définitions introuvables", "Impossible de lire StarCitizen.exe pour décoder la télémétrie"
    elif not s.connected:
        msg, sub = "Télémétrie injoignable", f"Le jeu n'écoute pas sur {s.address} : voir README, Star Citizen"
    elif need == "vehicle":
        loco = {1: "À pied", 2: "En EVA", 3: "Assis"}.get(s.actor.state.locomotion if s.actor else 0, "Hors vaisseau")
        msg, sub = loco, "Aucun vaisseau"
    else:
        msg, sub = "Connecté", "En attente des données"
    mf = fit_font(c.d, msg, i.w, 40 if not c.compact else 30, "semi", 18)
    c.d.text((i.x + i.w / 2, i.y + i.h * 0.48), msg, font=mf, fill=SUB, anchor="mm")
    sf = fit_font(c.d, sub, i.w, 20, "regular", 13)
    c.d.text((i.x + i.w / 2, i.y + i.h * 0.48 + mf.size * 0.9), fit_text(c.d, sub, sf, i.w), font=sf, fill=DIM, anchor="mm")
    return False


def _frac(v: float) -> float | None:
    """Les carburants arrivent en fraction (0 à 1). 0 exact = non envoyé par le jeu (moteurs coupés…) : inconnu."""
    if v == 0.0 or v > 1.0001:
        return None
    return max(0.0, min(1.0, v))


SC_MAKERS = {"AEGS": "Aegis Dynamics", "ANVL": "Anvil Aerospace", "AOPO": "Aopoa", "ARGO": "Argo Astronautics",
             "BANU": "Banu", "CNOU": "Consolidated Outland", "CRUS": "Crusader Industries", "DRAK": "Drake Interplanetary",
             "ESPR": "Esperia", "GAMA": "Gatac Manufacture", "GLSN": "Gallenson Tactical", "GRIN": "Greycat Industrial",
             "KRIG": "Kruger Intergalactic", "MISC": "MISC", "MRAI": "Mirai", "ORIG": "Origin Jumpworks",
             "RSI": "Roberts Space Industries", "TMBL": "Tumbril", "VNCL": "Vanduul", "XIAN": "Aopoa", "XNAA": "Aopoa",
             "CHCO": "Crusader Industries", "BEHR": "Behring", "KLWE": "Klaus & Werner"}


def sc_vehicle_names(v) -> tuple[str, str]:
    """(modèle, constructeur) lisibles : ARGO_MPUV_Transport -> (« MPUV Transport », « Argo Astronautics »)."""
    cls = v.class_name or v.name
    parts = cls.split("_")
    maker = v.manufacturer or SC_MAKERS.get(parts[0].upper(), "")
    model_parts = parts[1:] if parts[0].upper() in SC_MAKERS and len(parts) > 1 else parts
    model = " ".join(p for p in model_parts if not p.isdigit())
    if v.name and v.name != cls and not v.name.startswith(cls):
        model = v.name  # un vrai nom donné par le jeu
    return model or "Vaisseau", maker


def _dist(m: float) -> str:
    return f"{_fmt(m / 1000, 1)} km" if abs(m) >= 10000 else f"{_fmt(m)} m"


def _labeled_bar(c: Ctx, x, y, w, label, value, color, text=None, h=10):
    f = font(18 if c.compact else 20, "semi")
    c.d.text((x, y), label, font=f, fill=DIM)
    frac = value if isinstance(value, float) else None
    c.d.text((x + w, y), text if text is not None else (f"{frac * 100:.0f} %" if frac is not None else "—"),
             font=font(18 if c.compact else 20), fill=SUB, anchor="ra")
    bar(c.d, x, y + f.size + 6, w, h, frac or 0.0, RED if frac is not None and frac < 0.15 else color)


ANN_LABELS = ("pwr", "wpn", "thr", "shld", "cool", "qdrv", "radr", "prox", "hit", "misl")


def _annunciators(c: Ctx, a, x, y, w, h) -> None:
    blink = int(time.time() * 2) % 2 == 0
    n = len(ANN_LABELS)
    cw = (w - (n - 1) * 6) / n
    f = fit_font(c.d, "SHLD", cw - 6, 18, "semi", 10)
    for k, name in enumerate(ANN_LABELS):
        st = getattr(a, name) if a is not None else 0
        fill, fg = {1: ("#123322", GREEN), 2: (LINE, DIM), 3: ("#4a3510" if blink else LINE, SC_ORANGE),
                    4: ("#4a3510", SC_ORANGE), 5: ("#4a1616" if blink else LINE, RED),
                    6: ("#4a1616", RED)}.get(st, (LINE, "#3a404a"))
        bx = x + k * (cw + 6)
        c.d.rounded_rectangle([bx, y, bx + cw, y + h], radius=6, fill=fill)
        c.d.text((bx + cw / 2, y + h / 2), name.upper(), font=f, fill=fg, anchor="mm")


def w_sc_vaisseau(c: Ctx, src) -> None:
    s = src.get("starcitizen")
    if not _sc_wait(c, s, "vehicle"):
        return
    v, i = s.vehicle, c.inner
    model, maker = sc_vehicle_names(v)
    title(c, model, color=SC_ORANGE, right=maker)
    ins = v.flight.instruments
    fl = v.flight
    ann_h = 30 if not c.compact else 24
    # vitesse
    sp = f"{ins.speed:.0f}"
    big = font(84 if not c.compact else 56, "semi")
    y0 = i.y + 30
    c.d.text((i.x, y0), sp, font=big, fill=FG)
    c.d.text((i.x + c.d.textlength(sp, font=big) + 8, y0 + big.size * 0.55), "m/s", font=font(24 if not c.compact else 18),
             fill=DIM)
    left_w = min(i.w * 0.45, 360) if i.w > 420 else i.w
    if c.compact:
        # carburants à droite de la vitesse, voyants en bas
        if i.w > 420:
            bx, bw = i.x + left_w + 20, i.w - left_w - 20
            _labeled_bar(c, bx, i.y + 32, bw, "HYDROGÈNE", _frac(ins.hydrogen_fuel), CYAN)
            _labeled_bar(c, bx, i.y + 78, bw, "QUANTIQUE", _frac(ins.quantum_fuel), PURPLE)
        _annunciators(c, v.annunciators if v.HasField("annunciators") else None, i.x, i.b - ann_h, i.w, ann_h)
        return
    alt = f"Alt. {_dist(ins.altitude)} · sol {_dist(ins.radar_altitude)}"
    c.d.text((i.x, y0 + big.size + 18), fit_text(c.d, alt, font(22), left_w), font=font(22), fill=SUB)
    vsi = f"Cap {ins.heading:.0f}° · vario {'+' if ins.vertical_speed_indicator >= 0 else ''}{_fmt(ins.vertical_speed_indicator)} m/s"
    c.d.text((i.x, y0 + big.size + 50), fit_text(c.d, vsi, font(22), left_w), font=font(22), fill=SUB)
    # état du vol
    flags = []
    st = fl.settings
    for label, av in (("Couplé", st.ifcs_coupled), ("G-Safe", st.ifcs_g_safe), ("ESP", st.ifcs_esp),
                      ("Limiteur", st.ifcs_speed_limiter), ("Croisière", st.ifcs_cruise_mode)):
        if av.enabled:
            flags.append((label, av.active))
    if fl.state.HasField("gear"):
        import sc_telemetry
        gear = sc_telemetry.enum_name(fl.state, "gear")
        flags.append(("Train " + {"DEPLOYED": "sorti", "RETRACTED": "rentré", "DEPLOYING": "sort",
                                  "RETRACTING": "rentre"}.get(gear, "?"), gear in ("DEPLOYED", "DEPLOYING")))
    if fl.state.HasField("vtol"):
        import sc_telemetry
        vt = sc_telemetry.enum_name(fl.state, "vtol")
        flags.append(("VTOL", vt in ("DEPLOYED", "DEPLOYING")))
    if fl.state.is_landed:
        flags.append(("Posé", True))
    if v.HasField("power") and not v.power.engines:
        flags.append(("Moteurs coupés", False))
    fx, fy = i.x, y0 + big.size + 88
    for label, on in flags:
        f = font(18, "semi")
        tw = c.d.textlength(label, font=f) + 20
        if fx + tw > i.x + left_w:
            fx, fy = i.x, fy + 32
        if fy + 26 > i.b - ann_h - 10:
            break
        c.d.rounded_rectangle([fx, fy, fx + tw, fy + 26], radius=13, fill="#1f3a2a" if on else LINE)
        c.d.text((fx + tw / 2, fy + 13), label, font=f, fill=GREEN if on else DIM, anchor="mm")
        fx += tw + 8
    # jauges à droite
    if i.w > 420:
        bx, bw = i.x + left_w + 24, i.w - left_w - 24
        gy = i.y + 34
        _labeled_bar(c, bx, gy, bw, "HYDROGÈNE", _frac(ins.hydrogen_fuel), CYAN)
        _labeled_bar(c, bx, gy + 50, bw, "QUANTIQUE", _frac(ins.quantum_fuel), PURPLE)
        boost = ins.boost
        _labeled_bar(c, bx, gy + 100, bw, "BOOST" + (" ●" if boost.engaged else ""), _frac(boost.reserves),
                     RED if boost.critical else ORANGE)
        if ins.HasField("g_meter") and ins.g_meter.max:
            g = ins.g_meter
            _labeled_bar(c, bx, gy + 150, bw, "FACTEUR G", min(1.0, g.current / g.max), YELLOW,
                         text=f"{_fmt(g.current, 1)} / {_fmt(g.max, 0)} G")
        w = s.weapons
        if w is not None and gy + 214 < i.b - ann_h - 8:
            parts = []
            if w.weapons:
                parts.append(f"Armes {sum(1 for x in w.weapons if x.ready_to_fire)}/{len(w.weapons)} prêtes")
            parts += [f"{'Leurres' if cm.type == 1 else 'Bruit'} {cm.amount}" for cm in w.countermeasures if cm.amount]
            if parts:
                c.d.text((bx, gy + 204), fit_text(c.d, " · ".join(parts), font(20), bw), font=font(20), fill=SUB)
    _annunciators(c, v.annunciators if v.HasField("annunciators") else None, i.x, i.b - ann_h, i.w, ann_h)


def w_sc_auto(c: Ctx, src) -> None:
    """Vaisseau quand on est aux commandes, personnage sinon ; bascule toute seule selon ce que le jeu envoie."""
    s = src.get("starcitizen")
    if s is not None and s.in_vehicle():
        w_sc_vaisseau(c, src)
    else:
        w_sc_perso(c, src)


def w_sc_perso(c: Ctx, src) -> None:
    s = src.get("starcitizen")
    if not _sc_wait(c, s, "actor"):
        return
    a, i = s.actor, c.inner
    vit, stt, env = a.vitals, a.state, a.environment
    loco = {1: "À pied", 2: "EVA", 3: "Assis"}.get(stt.locomotion, "")
    role = {1: "pilote", 2: "artilleur", 3: "équipage"}.get(stt.crew_role, "")
    title(c, "Personnage", color=SC_ORANGE, right=loco + (f" · {role}" if role and stt.locomotion == 3 else ""))
    recent = [e for t, e in s.events if time.time() - t < 8]
    hp = vit.health.current / vit.health.max if vit.health.max else 0
    big = font(84 if not c.compact else 54, "semi")
    y0 = i.y + 30
    col = GREEN if hp > 0.5 else (SC_ORANGE if hp > 0.25 else RED)
    c.d.text((i.x, y0), f"{hp * 100:.0f}", font=big, fill=FG)
    pw = c.d.textlength(f"{hp * 100:.0f}", font=big)
    lf = font(24 if not c.compact else 18, "semi")
    c.d.text((i.x + pw + 6, y0 + big.size * 0.3), "% santé", font=lf, fill=col)
    if recent:  # dernier événement, sous « % santé »
        ev = recent[-1]
        f = font(18 if c.compact else 20, "semi")
        tw = c.d.textlength(ev, font=f) + 24
        bx, by = i.x + pw + 6, y0 + big.size * 0.3 + lf.size + 10
        c.d.rounded_rectangle([bx, by, bx + tw, by + 28], radius=14, fill="#4a1616" if ev in ("Mort", "À terre") else LINE)
        c.d.text((bx + tw / 2, by + 14), ev, font=f, fill=FG, anchor="mm")
    pct = lambda g: (g.current / g.max) if g.max else 0.0
    gauges = [("OXYGÈNE", pct(vit.oxygen), CYAN), ("NOURRITURE", pct(vit.hunger), ORANGE), ("EAU", pct(vit.thirst), BLUE)]
    if c.compact:
        bx = i.x + (pw + 150 if i.w > 420 else 0)
        if i.w > 420:
            bw = (i.r - bx - 20) / 3
            short = {"OXYGÈNE": "O2", "NOURRITURE": "FAIM", "EAU": "EAU"}
            for k, (lab, v, colr) in enumerate(gauges):
                _labeled_bar(c, bx + k * (bw + 10), i.y + 40, bw, short[lab] if bw < 170 else lab, float(v), colr)
        info = f"{_fmt(stt.uec_balance)} aUEC · ♥ {vit.heart_rate:.0f} bpm"
        c.d.text((i.x, i.b - 24), fit_text(c.d, info, font(20), i.w), font=font(20), fill=SUB)
        bar(c.d, i.x, y0 + big.size + 14, min(i.w, pw + 140), 8, hp, col)
        return
    bar(c.d, i.x, y0 + big.size + 16, i.w * (0.45 if i.w > 420 else 1), 12, hp, col)
    left_w = i.w * 0.45 if i.w > 420 else i.w
    lines = [f"♥ {vit.heart_rate:.0f} bpm · {_fmt(vit.body_temperature.current, 1)} °C",
             f"Extérieur {_fmt(env.external_temperature, 1)} °C · {'air respirable' if env.breathable_atmosphere else 'air non respirable'}",
             f"Gravité {_fmt(vit.gravity, 2)} G · radiations {_fmt(env.ambient_radiation_rate, 2)}"]
    for k, ln in enumerate(lines):
        c.d.text((i.x, y0 + big.size + 44 + k * 32), fit_text(c.d, ln, font(22), left_w), font=font(22), fill=SUB)
    if i.w > 420:
        bx, bw = i.x + left_w + 24, i.w - left_w - 24
        for k, (lab, v, colr) in enumerate(gauges):
            _labeled_bar(c, bx, i.y + 34 + k * 50, bw, lab, float(v), colr)
        c.d.text((bx, i.y + 34 + 3 * 50 + 6), "SOLDE", font=font(20, "semi"), fill=DIM)
        c.d.text((bx, i.y + 34 + 3 * 50 + 30), f"{_fmt(stt.uec_balance)} aUEC", font=font(36, "semi"), fill=YELLOW)
    else:
        c.d.text((i.x, i.b - 30), f"{_fmt(stt.uec_balance)} aUEC", font=font(26, "semi"), fill=YELLOW)


# ---- catalogue -----------------------------------------------------------------------------------------
# type : (nom affiché, fonction, sources, option -> (libellé, défaut), largeur conseillée, hauteur conseillée)
CATALOG = {
    "horloge": ("Horloge", w_horloge, (), {"secondes": ("Afficher les secondes", True)}, 2, 2),
    "processeur": ("Processeur", w_processeur, ("systeme",), {}, 1, 1),
    "memoire": ("Mémoire", w_memoire, ("systeme",), {}, 1, 1),
    "gpu": ("Carte graphique", w_gpu, ("gpu",), {}, 1, 1),
    "reseau": ("Réseau", w_reseau, ("systeme",), {}, 1, 1),
    "disques": ("Disques", w_disques, ("systeme",), {}, 1, 2),
    "media": ("Média en cours", w_media, ("media",), {"pochette": ("Afficher la pochette", False)}, 2, 1),
    "meteo": ("Météo", w_meteo, ("meteo",), {"ville": ("Ville", "")}, 2, 1),
    "discord": ("Salon vocal Discord", w_discord, ("discord",), {}, 2, 2),
    "discord_stream": ("Partage d'écran Discord", w_discord_stream, ("discord_stream",),
                       {"auto_ouvrir": ("Ouvrir les partages tout seul (les autres te verront spectateur)", False)}, 2, 2),
    "calendrier": ("Calendrier", w_calendrier, (), {}, 1, 2),
    "texte": ("Texte", w_texte, (), {"texte": ("Texte", "")}, 1, 1),
    "sc_auto": ("Star Citizen · auto", w_sc_auto, ("starcitizen",),
                {"adresse": ("Adresse du jeu (vide = 127.0.0.1:2942)", "")}, 3, 2),
    "sc_vaisseau": ("Star Citizen · vaisseau", w_sc_vaisseau, ("starcitizen",),
                    {"adresse": ("Adresse du jeu (vide = 127.0.0.1:2942)", "")}, 3, 2),
    "sc_perso": ("Star Citizen · personnage", w_sc_perso, ("starcitizen",),
                 {"adresse": ("Adresse du jeu (vide = 127.0.0.1:2942)", "")}, 2, 2),
}

# widgets liés à une application : masqués à l'écran tant qu'elle n'est pas ouverte
DISCORD_EXES = ("discord.exe", "discordptb.exe", "discordcanary.exe")
APP_EXES = {"discord": DISCORD_EXES, "sc_auto": ("starcitizen.exe",), "sc_vaisseau": ("starcitizen.exe",),
            "sc_perso": ("starcitizen.exe",)}
APP_LABEL = {"discord": "Discord", "sc_auto": "Star Citizen", "sc_vaisseau": "Star Citizen",
             "sc_perso": "Star Citizen", "media": "un lecteur (Spotify, navigateur…)",
             "discord_stream": "un partage d'écran regardé dans Discord"}


def app_open(w: dict, src: dict) -> bool:
    """Vrai si l'application dont dépend le widget est ouverte (toujours vrai pour les autres widgets)."""
    t = w.get("type")
    if t in APP_EXES:
        p = src.get("processus")
        return p is None or p.any_running(APP_EXES[t])
    if t == "media":
        m = src.get("media")
        return m is None or bool(m.data and m.data.get("title"))
    if t == "discord_stream":  # seulement pendant un partage (regardé ou simplement en cours)
        s = src.get(source_key("discord_stream", w))
        return s is not None and s.available
    return True


# sources réglables par widget : le nom de l'option qui les distingue
SOURCE_OPTION = {"meteo": "ville", "starcitizen": "adresse", "discord_stream": "auto_ouvrir"}


def source_key(name: str, w: dict) -> str:
    opt = SOURCE_OPTION.get(name)
    return f"{name}:{w.get(opt, '')}" if opt else name

DEFAULT_LAYOUT = [
    {"type": "horloge", "largeur": 2, "hauteur": 2, "secondes": True},
    {"type": "processeur", "largeur": 1, "hauteur": 1},
    {"type": "gpu", "largeur": 1, "hauteur": 1},
    {"type": "memoire", "largeur": 1, "hauteur": 1},
    {"type": "reseau", "largeur": 1, "hauteur": 1},
    {"type": "media", "largeur": 2, "hauteur": 1},
    {"type": "calendrier", "largeur": 2, "hauteur": 1},
]

DEFAULT_SC_LAYOUT = [
    {"type": "sc_auto", "largeur": 4, "hauteur": 2},
    {"type": "horloge", "largeur": 1, "hauteur": 1, "secondes": False},
    {"type": "discord", "largeur": 1, "hauteur": 1},
]

ROWS = 2


def size_of(w: dict) -> tuple[int, int]:
    """(largeur en colonnes, hauteur en rangées). Sans hauteur, un widget prend toute la hauteur (anciens réglages)."""
    return max(1, int(w.get("largeur", 1))), max(1, min(ROWS, int(w.get("hauteur", ROWS))))


def grid(layout: list[dict]) -> tuple[list[tuple[int, int, int, int]], int]:
    """Place chaque widget sur la grille de deux rangées : de gauche à droite, au premier endroit libre
    (colonne par colonne, rangée du haut d'abord), ce qui comble les trous. Renvoie les cases et le nombre de colonnes."""
    occ: set[tuple[int, int]] = set()
    cells = []
    for w in layout:
        ww, hh = size_of(w)
        x = 0
        while True:
            spot = next((y for y in range(ROWS - hh + 1)
                         if all((x + dx, y + dy) not in occ for dx in range(ww) for dy in range(hh))), None)
            if spot is not None:
                break
            x += 1
        occ.update((x + dx, spot + dy) for dx in range(ww) for dy in range(hh))
        cells.append((x, spot, ww, hh))
    return cells, max((x + ww for x, _, ww, _ in cells), default=1)


def boxes(layout: list[dict]) -> list[Box]:
    if not layout:
        return []
    cells, cols = grid(layout)
    unit = (W - 2 * MARGIN - GAP * (cols - 1)) / cols
    row = (H - 2 * MARGIN - GAP * (ROWS - 1)) / ROWS
    return [Box(round(MARGIN + x * (unit + GAP)), round(MARGIN + y * (row + GAP)),
                round(ww * unit + (ww - 1) * GAP), round(hh * row + (hh - 1) * GAP)) for x, y, ww, hh in cells]


def sources_for(layout: list[dict]) -> dict:
    from sources import get_source

    src = {}
    if any(w.get("type") in APP_EXES for w in layout):
        src["processus"] = get_source("processus")
    for w in layout:
        for name in CATALOG.get(w.get("type"), ("", None, ()))[2]:
            key = source_key(name, w)
            if key not in src:
                opt = SOURCE_OPTION.get(name)
                src[key] = get_source(name, **({opt: w.get(opt, "")} if opt else {}))
    return src


def render(layout: list[dict], src: dict, hide_closed_apps: bool = True) -> Image.Image:
    """hide_closed_apps : à l'écran, les widgets d'une application fermée disparaissent et la grille se resserre ;
    l'aperçu de l'éditeur passe False pour tout montrer."""
    img = Image.new("RGB", (W, H), BG)
    d = Draw(img)
    if hide_closed_apps:
        shown = [w for w in layout if app_open(w, src)]
        if layout and not shown:
            d.text((W / 2, H / 2), time.strftime("%H:%M"), font=font(160, "semi"), fill=SUB, anchor="mm")
            return img  # toutes les applications liées sont fermées : une simple heure plutôt qu'un écran vide
        layout = shown
    if not layout:
        d.text((W / 2, H / 2), "Aucun widget : ajoute-en dans la configuration", font=font(40), fill=DIM, anchor="mm")
        return img
    for w, b in zip(layout, boxes(layout)):
        d.rounded_rectangle([b.x, b.y, b.r, b.b], radius=RADIUS, fill=CARD)
        entry = CATALOG.get(w.get("type"))
        if not entry:
            continue
        local = {name: src.get(source_key(name, w)) for name in entry[2]}
        try:
            entry[1](Ctx(img, d, b, w), local)
        except Exception as e:  # un widget en erreur ne casse pas les autres
            d.text((b.x + PAD, b.b - PAD), fit_text(d, f"erreur : {e}", font(20), b.w - 2 * PAD), font=font(20),
                   fill=RED, anchor="ld")
    return img


def state_key(layout: list[dict], src: dict) -> tuple:
    """Change quand l'écran doit être redessiné."""
    t = time.localtime()
    secs = any(w.get("type") == "horloge" and w.get("secondes", True) for w in layout)
    clock = (t.tm_hour, t.tm_min, t.tm_sec if secs else 0, t.tm_mday)
    return clock, tuple((k, s.version) for k, s in sorted(src.items()))
