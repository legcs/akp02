"""Dessin de texte avec emojis en couleur et lettres décorées.

Segoe UI n'a ni les emojis ni les lettres « décorées » d'Unicode (𝐋𝐔𝐗) : sans ce module ils sortent en carrés
vides. Les lettres décorées sont ramenées à leur lettre ordinaire. Draw(img) remplace ImageDraw.Draw(img)
et dessine chaque emoji avec la police emoji de Windows (Segoe UI Emoji, en couleur), le reste avec la police
demandée. Les ancres de Pillow (« la », « mm », « ra »…) restent valables sur une ligne.
"""
from __future__ import annotations

from PIL import ImageDraw, ImageFont

_emoji_fonts: dict[int, ImageFont.FreeTypeFont | None] = {}
JOINERS = {0x200D, 0xFE0E, 0xFE0F, 0x20E3}


def is_emoji(ch: str) -> bool:
    o = ord(ch)
    return (o >= 0x1F000 or 0x2600 <= o <= 0x27BF or 0x2B00 <= o <= 0x2BFF or 0x2300 <= o <= 0x23FF
            or o in JOINERS or 0x1F3FB <= o <= 0x1F3FF or o in (0x00A9, 0x00AE, 0x2122, 0x3030, 0x303D))


def emoji_font(size: int):
    if size not in _emoji_fonts:
        try:
            _emoji_fonts[size] = ImageFont.truetype("seguiemj.ttf", max(8, int(size * 0.92)))
        except OSError:
            _emoji_fonts[size] = None
    return _emoji_fonts[size]


def _styled(o: int) -> bool:
    """Lettres « décorées » d'Unicode que Segoe UI n'a pas : 𝐋𝐔𝐗, 𝓛𝓤𝓧, ＬＵＸ, ⓛⓤⓧ…"""
    return 0x1D400 <= o <= 0x1D7FF or 0xFF01 <= o <= 0xFF5E or 0x2460 <= o <= 0x24FF or 0x2100 <= o <= 0x214F


def normalize(text: str) -> str:
    """Ramène les lettres décorées à leur lettre ordinaire (𝐋𝐔𝐗 -> LUX) ; le reste ne bouge pas."""
    import unicodedata

    if not isinstance(text, str) or not any(_styled(ord(c)) for c in text):
        return text
    return "".join(unicodedata.normalize("NFKC", c) if _styled(ord(c)) else c for c in text)


def strip_emoji(text: str) -> str:
    """Retire emojis et pictogrammes (décoration des noms de serveur et de salon)."""
    return " ".join("".join(c for c in normalize(text or "") if not is_emoji(c)).split())


def runs(text: str) -> list[tuple[str, bool]]:
    out: list[tuple[str, bool]] = []
    for ch in text:
        e = is_emoji(ch)
        if out and out[-1][1] == e:
            out[-1] = (out[-1][0] + ch, e)
        else:
            out.append((ch, e))
    return out


class Draw(ImageDraw.ImageDraw):
    def _has_emoji(self, text) -> bool:
        return isinstance(text, str) and any(is_emoji(c) for c in text)

    def _efont(self, font):
        return emoji_font(getattr(font, "size", 20)) if font is not None else None

    def textlength(self, text, font=None, *args, **kw):
        text = normalize(text)
        if not self._has_emoji(text) or self._efont(font) is None:
            return super().textlength(text, font, *args, **kw)
        ef = self._efont(font)
        return sum(super(Draw, self).textlength(t.replace("‍", "").replace("️", ""), ef if e else font)
                   if t.strip("‍️") else 0 for t, e in runs(text))

    def text(self, xy, text, fill=None, font=None, anchor=None, *args, **kw):
        text = normalize(text)
        if not self._has_emoji(text) or "\n" in text or self._efont(font) is None:
            return super().text(xy, text, fill, font, anchor, *args, **kw)
        ef = self._efont(font)
        anchor = anchor or "la"
        h, v = anchor[0], anchor[1]
        total = self.textlength(text, font)
        x = xy[0] - {"l": 0, "m": total / 2, "r": total}.get(h, 0)
        # tous les morceaux sur la ligne de base de la police principale
        asc, desc = font.getmetrics()
        base = xy[1] + {"a": asc, "t": asc, "m": (asc - desc) / 2, "s": 0, "b": -desc, "d": -desc}.get(v, asc)
        for t, e in runs(text):
            t = t.replace("‍", "").replace("️", "") if e else t
            if not t:
                continue
            f = ef if e else font
            if e:
                # les emojis descendent un peu sous la ligne de base : on les remonte d'autant
                super().text((x, base + ef.getmetrics()[1] * 0.35), t, None, f, "ls", embedded_color=True)
            else:
                super().text((x, base), t, fill, f, "ls", *args, **kw)
            x += super().textlength(t, f)
