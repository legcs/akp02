"""Panneau « salon vocal Discord » pour l'écran AKP02.

À gauche le salon et le serveur, à droite une vignette par membre : avatar, anneau vert quand il parle,
pastille rouge micro coupé / casque coupé. Seules les vignettes qui changent sont redessinées ; l'image
entière est renvoyée à chaque changement (voir Panel.refresh).
"""
from __future__ import annotations

import hashlib
import io
import math
import os
import random
import threading
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from textdraw import Draw

from akp02 import AKP02, H, ScreenError, W

BG, PANEL, FG, DIM, GREEN, RED, LINE = "#111214", "#1e1f22", "#f2f3f5", "#949ba4", "#23a55a", "#da373c", "#2b2d31"
LEFT_W = 380                  # colonne du salon
AREA_X, AREA_W = LEFT_W + 20, W - LEFT_W - 40
import paths  # noqa: E402

CACHE = paths.CACHE / "avatars"


def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    for name in (("segoeuib.ttf", "arialbd.ttf") if bold else ("segoeui.ttf", "arial.ttf")):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            pass
    return ImageFont.load_default(size)


@dataclass
class Member:
    uid: str
    name: str
    avatar_url: str
    muted: bool = False
    deaf: bool = False
    speaking: bool = False

    def visual(self) -> tuple:
        return self.name, self.avatar_url, self.muted, self.deaf, self.speaking


@dataclass
class Channel:
    name: str
    guild: str


# ---- avatars ---------------------------------------------------------------------
_avatars: dict[str, Image.Image] = {}


def avatar_url(user: dict) -> str:
    if user.get("avatar"):
        return f"https://cdn.discordapp.com/avatars/{user['id']}/{user['avatar']}.png?size=256"
    disc = user.get("discriminator") or "0"
    idx = (int(user["id"]) >> 22) % 6 if disc == "0" else int(disc) % 5
    return f"https://cdn.discordapp.com/embed/avatars/{idx}.png"


def load_avatar(url: str) -> Image.Image:
    if url in _avatars:
        return _avatars[url]
    if url.startswith("demo:"):
        im = _demo_avatar(url)
    else:
        path = CACHE / (hashlib.sha1(url.encode()).hexdigest() + ".png")
        try:
            if path.exists():
                im = Image.open(path).convert("RGB")
            else:
                req = urllib.request.Request(url, headers={"User-Agent": "akp02-voice-panel (local)"})
                with urllib.request.urlopen(req, timeout=5) as r:
                    data = r.read()
                im = Image.open(io.BytesIO(data)).convert("RGB")
                CACHE.mkdir(parents=True, exist_ok=True)
                im.save(path)
        except Exception:
            im = Image.new("RGB", (128, 128), "#5865f2")
    _avatars[url] = im
    return im


def _demo_avatar(url: str) -> Image.Image:
    rnd = random.Random(url)
    im = Image.new("RGB", (256, 256), tuple(rnd.randint(60, 200) for _ in range(3)))
    d = ImageDraw.Draw(im)
    d.text((128, 128), url[5:6].upper(), font=font(150, True), fill="white", anchor="mm")
    return im


# ---- dessin ------------------------------------------------------------------------
@dataclass
class Layout:
    cols: int
    rows: int
    tile_w: int
    tile_h: int
    avatar: int
    shown: int          # vignettes affichées (la dernière peut être « +N »)

    def pos(self, i: int) -> tuple[int, int]:
        r, c = divmod(i, self.cols)
        in_row = min(self.cols, self.shown - r * self.cols)
        x0 = AREA_X + (AREA_W - in_row * self.tile_w) // 2      # chaque rangée est centrée
        y0 = (H - self.rows * self.tile_h) // 2
        return x0 + c * self.tile_w, y0 + r * self.tile_h


def make_layout(n: int) -> Layout:
    best = None
    for rows in (1, 2, 3):
        cols = max(1, math.ceil(n / rows))
        tw = min(300, AREA_W // cols)
        th = (H - 20) // rows
        av = int(min(tw * 0.74, th - 64, 190))
        if best is None or av > best.avatar:
            best = Layout(cols, rows, tw, th, av, n)
    if best.avatar < 56:  # trop de monde : trois rangées de vignettes de 56 px et un « +N »
        rows, av = 3, 56
        th = (H - 20) // rows
        tw = int(av / 0.74)
        cols = AREA_W // tw
        best = Layout(cols, rows, tw, th, av, min(n, cols * rows))
    return best


def _icon_badge(d: ImageDraw.ImageDraw, cx: int, cy: int, r: int, kind: str) -> None:
    d.ellipse([cx - r - 4, cy - r - 4, cx + r + 4, cy + r + 4], fill=BG)
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=RED)
    s = r / 10
    if kind == "mic":
        d.rounded_rectangle([cx - 2.5 * s, cy - 6 * s, cx + 2.5 * s, cy + 2 * s], radius=2.5 * s, fill="white")
        d.arc([cx - 5 * s, cy - 4 * s, cx + 5 * s, cy + 5 * s], 0, 180, fill="white", width=max(2, int(1.4 * s)))
        d.line([cx, cy + 5 * s, cx, cy + 7 * s], fill="white", width=max(2, int(1.4 * s)))
    else:  # casque
        d.arc([cx - 6 * s, cy - 6 * s, cx + 6 * s, cy + 6 * s], 180, 360, fill="white", width=max(2, int(1.6 * s)))
        d.rounded_rectangle([cx - 7 * s, cy - 1 * s, cx - 3 * s, cy + 6 * s], radius=s, fill="white")
        d.rounded_rectangle([cx + 3 * s, cy - 1 * s, cx + 7 * s, cy + 6 * s], radius=s, fill="white")
    d.line([cx - 6.5 * s, cy - 6.5 * s, cx + 6.5 * s, cy + 6.5 * s], fill=RED, width=max(3, int(3 * s)))
    d.line([cx - 6.5 * s, cy - 6.5 * s, cx + 6.5 * s, cy + 6.5 * s], fill="white", width=max(2, int(1.4 * s)))


def _fit_text(d: ImageDraw.ImageDraw, text: str, f, max_w: int) -> str:
    if d.textlength(text, font=f) <= max_w:
        return text
    while text and d.textlength(text + "…", font=f) > max_w:
        text = text[:-1]
    return text + "…"


def render_tile(m: Member | None, lay: Layout, extra: int = 0) -> Image.Image:
    SS = 2  # dessin en double taille puis réduction, pour des bords lisses
    tw, th, a = lay.tile_w * SS, lay.tile_h * SS, lay.avatar * SS
    im = Image.new("RGB", (tw, th), BG)
    d = Draw(im)
    cx, cy = tw // 2, (th - 56 * SS) // 2 + 4 * SS
    box = [cx - a // 2, cy - a // 2, cx + a // 2, cy + a // 2]
    if m is None:  # « +N »
        d.ellipse(box, fill=PANEL)
        d.text((cx, cy), f"+{extra}", font=font(a // 3, True), fill=DIM, anchor="mm")
        return im.resize((lay.tile_w, lay.tile_h), Image.LANCZOS)
    ring = max(4, a // 24)
    if m.speaking:
        d.ellipse([box[0] - 2 * ring, box[1] - 2 * ring, box[2] + 2 * ring, box[3] + 2 * ring], fill=GREEN)
        d.ellipse([box[0] - ring, box[1] - ring, box[2] + ring, box[3] + ring], fill=BG)
    av = load_avatar(m.avatar_url).resize((a, a), Image.LANCZOS)
    mask = Image.new("L", (a, a), 0)
    ImageDraw.Draw(mask).ellipse([0, 0, a - 1, a - 1], fill=255)
    if m.deaf or m.muted:
        av = Image.blend(av, Image.new("RGB", av.size, BG), 0.35)
    im.paste(av, (box[0], box[1]), mask)
    badge_r = max(14, a // 8)
    bx, by = box[2] - badge_r // 2, box[3] - badge_r // 2
    if m.deaf:
        _icon_badge(d, bx, by, badge_r, "deaf")
    elif m.muted:
        _icon_badge(d, bx, by, badge_r, "mic")
    f = font(max(18, min(34, lay.avatar // 5)) * SS, m.speaking)
    name = _fit_text(d, m.name, f, tw - 16 * SS)
    d.text((cx, box[3] + 2 * ring + 26 * SS), name, font=f, fill=FG if m.speaking else "#dbdee1", anchor="mm")
    return im.resize((lay.tile_w, lay.tile_h), Image.LANCZOS)


def render_left(ch: Channel | None, count: int, status: str = "") -> Image.Image:
    im = Image.new("RGB", (LEFT_W, H), PANEL)
    d = Draw(im)
    x = 40
    if ch is None:
        d.text((x, 150), "Aucun salon", font=font(44, True), fill=FG)
        d.text((x, 215), status or "Rejoins un salon vocal", font=font(28), fill=DIM)
        return im
    # haut-parleur
    d.polygon([(x, 92), (x + 14, 92), (x + 32, 76), (x + 32, 128), (x + 14, 112), (x, 112)], fill=DIM)
    d.arc([x + 26, 84, x + 50, 120], -60, 60, fill=DIM, width=4)
    d.arc([x + 30, 72, x + 66, 132], -60, 60, fill=DIM, width=4)
    d.text((x + 82, 102), "SALON VOCAL", font=font(24, True), fill=DIM, anchor="lm")
    f = font(52, True)
    words, lines, cur = ch.name.split(), [], ""
    for w in words:  # retour à la ligne, deux lignes au plus
        t = (cur + " " + w).strip()
        if d.textlength(t, font=f) <= LEFT_W - 2 * x or not cur:
            cur = t
        else:
            lines.append(cur); cur = w
    lines.append(cur)
    if len(lines) > 2:
        lines = [lines[0], " ".join(lines[1:]) + "​"]  # force le « … » sur la 2e ligne
    lines[-1] = _fit_text(d, lines[-1], f, LEFT_W - 2 * x).replace("​", "")
    y = 150
    for ln in lines:
        d.text((x, y), ln, font=f, fill=FG); y += 64
    d.text((x, y + 6), _fit_text(d, ch.guild, font(30), LEFT_W - 2 * x), font=font(30), fill=DIM)
    d.text((x, H - 70), f"{count} membre{'s' if count > 1 else ''}", font=font(30, True), fill=GREEN if count else DIM)
    return im


class Panel:
    """Tient l'état affiché et n'envoie à l'écran que ce qui a changé."""

    def __init__(self, screen: AKP02):
        self.screen = screen
        self.channel: Channel | None = None
        self.members: dict[str, Member] = {}
        self.order: list[str] = []
        self.status = ""
        self._shown_order: list[str] | None = None
        self._shown_left = None
        self._shown_tiles: dict[str, tuple] = {}
        self._layout: Layout | None = None
        self._frame: Image.Image | None = None

    def set_channel(self, ch: Channel | None, members: list[Member]) -> None:
        self.channel = ch
        self.members = {m.uid: m for m in members}
        self.order = [m.uid for m in members]

    def upsert(self, m: Member) -> None:
        old = self.members.get(m.uid)
        if old:
            m.speaking = old.speaking
        else:
            self.order.append(m.uid)
        self.members[m.uid] = m

    def remove(self, uid: str) -> None:
        self.members.pop(uid, None)
        if uid in self.order:
            self.order.remove(uid)

    def speaking(self, uid: str, on: bool) -> None:
        if uid in self.members:
            self.members[uid].speaking = on

    def refresh(self) -> None:
        left_key = (self.channel, len(self.order), self.status)
        if self.order != self._shown_order or left_key != self._shown_left:
            self._full(); return
        # Les zones partielles (DRA avec géométrie) laissent réapparaître le menu d'origine de l'appareil
        # autour d'elles : on recolle la vignette dans l'image entière et on renvoie tout l'écran.
        dirty = False
        for i, uid in enumerate(self.order[: self._layout.shown]):
            m = self.members[uid]
            if self._layout.shown < len(self.order) and i == self._layout.shown - 1:
                continue  # vignette « +N »
            if self._shown_tiles.get(uid) != m.visual():
                self._frame.paste(render_tile(m, self._layout), self._layout.pos(i))
                self._shown_tiles[uid] = m.visual()
                dirty = True
        if dirty:
            self.screen.show(self._frame)

    def _full(self) -> None:
        img = Image.new("RGB", (W, H), BG)
        img.paste(render_left(self.channel, len(self.order), self.status), (0, 0))
        self._shown_tiles = {}
        if self.order:
            lay = self._layout = make_layout(len(self.order))
            overflow = len(self.order) - lay.shown
            for i, uid in enumerate(self.order[: lay.shown]):
                if overflow and i == lay.shown - 1:
                    img.paste(render_tile(None, lay, overflow + 1), lay.pos(i))
                    break
                m = self.members[uid]
                img.paste(render_tile(m, lay), lay.pos(i))
                self._shown_tiles[uid] = m.visual()
        else:
            self._layout = make_layout(1)
            if self.channel:
                ImageDraw.Draw(img).text((AREA_X + AREA_W // 2, H // 2), "Personne dans le salon",
                                         font=font(40), fill=DIM, anchor="mm")
        self._frame = img
        self.screen.show(img)
        self._shown_order = list(self.order)
        self._shown_left = (self.channel, len(self.order), self.status)


# ---- sources -------------------------------------------------------------------------
# ---- sources -------------------------------------------------------------------------
def _never() -> threading.Event:
    return threading.Event()


def run_demo(screen: AKP02, n: int = 6, stop: threading.Event | None = None) -> None:
    stop = stop or _never()
    names = ["Astrid", "Mireille", "Thorvald le Gris", "Zoé", "Kael", "Brynjolf",
             "Lysandre", "Nox", "Héloïse", "Ragnar", "Ysolde", "Fenrir", "Ombre", "Saga"]
    p = Panel(screen)
    members = [Member(str(i), names[i % len(names)], f"demo:{names[i % len(names)]}") for i in range(n)]
    if n > 2:
        members[2].muted = True
    if n > 4:
        members[4].deaf = members[4].muted = True
    p.set_channel(Channel("Taverne de la Jument", "L U X"), members)
    rnd = random.Random(1)
    while not stop.is_set():
        for m in p.members.values():
            if not m.muted and rnd.random() < 0.15:
                m.speaking = not m.speaking
        p.refresh()
        stop.wait(0.15)


def _member(v: dict) -> Member:
    u = v["user"]
    vs = v.get("voice_state") or {}
    return Member(
        uid=u["id"],
        name=v.get("nick") or u.get("global_name") or u.get("username", "?"),
        avatar_url=avatar_url(u),
        muted=bool(vs.get("mute") or vs.get("self_mute") or vs.get("suppress")),
        deaf=bool(vs.get("deaf") or vs.get("self_deaf")),
    )
