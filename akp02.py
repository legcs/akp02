"""Pilote de l'Ajazz AKP02, écran USB de 9,2 pouces 1920x462 (USB 0300:3017, firmware V25.AKP02.02.011).

Protocole vérifié sur l'appareil le 23/11/2026, voir PROTOCOLE.md.
Format plein écran (DRA) d'après le relevé libre de deonspengler/akp02 (MPL-2.0).

Utilisation :
    from akp02 import AKP02
    with AKP02() as ecran:
        ecran.brightness(80)
        ecran.show(image_pil_1920x462)
        ecran.update(image_pil_morceau, x=100, y=50)   # colle un morceau et renvoie l'écran entier
"""
from __future__ import annotations

import io
import struct
import threading
import time

import hid
from PIL import Image

VID, PID = 0x0300, 0x3017
W, H = 1920, 462          # paysage, tel qu'on le regarde
OUT_LEN = 1024            # rapport de sortie (sans identifiant de rapport, on préfixe 0x00 pour hidapi)
IN_LEN = 512
ALIGN = 8                 # x d'une zone, dans le tampon portrait, doit être multiple de 8
KEEPALIVE_S = 4           # après DIS, l'appareil redémarre au bout de ~14 s sans CONNECT


class ScreenError(OSError):
    """L'écran a disparu (redémarrage, câble) : rouvrir AKP02()."""


class AKP02:
    W, H = W, H

    def __init__(self, path: bytes | None = None, wait_s: float = 15, keepalive: bool = True,
                 quality: int = 85):
        """Ouvre l'écran (réessaie wait_s secondes s'il redémarre), le réveille et lance le maintien."""
        self.quality = quality
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._ka: threading.Thread | None = None
        self.fb = Image.new("RGB", (W, H), "black")   # copie de ce qui est affiché
        end = time.time() + wait_s
        while True:
            self.dev = hid.device()
            try:
                self.dev.open_path(path) if path else self.dev.open(VID, PID)
                break
            except OSError:
                if time.time() >= end:
                    raise
                time.sleep(0.5)
        if keepalive:
            self.wake()
            self._ka = threading.Thread(target=self._keepalive_loop, daemon=True)
            self._ka.start()

    # ---- transport ---------------------------------------------------------
    def _write(self, payload: bytes) -> None:
        buf = b"\x00" + payload + b"\x00" * (OUT_LEN - len(payload))
        try:
            n = self.dev.write(buf)
        except (OSError, ValueError) as e:
            raise ScreenError(f"écran injoignable : {e}") from None
        if n < 0:
            raise ScreenError(f"écriture refusée : {self.dev.error()}")

    def _stream(self, data: bytes) -> None:
        with self._lock:
            for i in range(0, len(data), OUT_LEN):
                self._write(data[i:i + OUT_LEN])
            self._write(b"CRT\x00\x00STP")

    def cmd(self, name: bytes, params: bytes = b"") -> None:
        """Commande courte : "CRT" 00 00 <nom> 00 00 <paramètres>."""
        with self._lock:
            self._write(b"CRT\x00\x00" + name + b"\x00\x00" + params)

    def _keepalive_loop(self) -> None:
        while not self._stop.wait(KEEPALIVE_S):
            try:
                with self._lock:
                    self._write(b"CRT\x00\x00CONNECT")
            except (OSError, ValueError):
                return

    # ---- commandes ---------------------------------------------------------
    def wake(self) -> None:
        """Allume l'écran (DIS). Le rétroéclairage revient à 80 : réappliquer brightness()."""
        self.cmd(b"DIS")

    def clear_base(self) -> None:
        """Efface l'écran d'origine de l'appareil (sa couche du dessous), qui sinon reste visible sous nos images."""
        with self._lock:
            self._write(b"CRT\x00\x00CLE\x00\x00\x00\xff")
            self._write(b"CRT\x00\x00STP")

    def screen_off(self) -> None:
        self.cmd(b"HAN")

    def brightness(self, pct: int) -> None:
        self.cmd(b"LIG", bytes([max(0, min(100, int(pct)))]))

    def version(self) -> str:
        with self._lock:
            self._write(b"CRT\x00\x00VER")
            time.sleep(0.05)
            r = self.dev.get_input_report(0x00, IN_LEN + 1)
        return bytes(r).strip(b"\x00").decode("ascii", "replace")

    # ---- images ------------------------------------------------------------
    @staticmethod
    def dra_header(jpeg_len: int, w: int = 0, h: int = 0, x: int = 0, y: int = 0) -> bytes:
        """En-tête 32 octets. Géométrie en coordonnées du tampon portrait 462x1920 ; tout à 0 = plein écran."""
        hdr = bytearray(32)
        hdr[0:8] = b"CRT\x00\x00DRA"
        hdr[8:12] = struct.pack(">I", jpeg_len + 0x20)
        hdr[12] = 0xB1
        hdr[13:21] = struct.pack(">HHHH", w, h, x, y)
        return bytes(hdr)

    def _jpeg(self, im: Image.Image) -> bytes:
        b = io.BytesIO()
        im.save(b, "JPEG", quality=self.quality, subsampling=0)
        return b.getvalue()

    def show(self, img: Image.Image, fit: str = "stretch") -> int:
        """Affiche une image sur tout l'écran. fit : stretch, cover (recadre) ou contain (bandes noires)."""
        img = _fit(img.convert("RGB"), fit)
        self.fb = img.copy()
        jpeg = self._jpeg(img.transpose(Image.ROTATE_270))
        self._stream(self.dra_header(len(jpeg)) + jpeg)
        return len(jpeg)

    def update(self, img: Image.Image, x: int, y: int, partial: bool = False) -> int:
        """Remplace la zone (x, y, largeur, hauteur de img) de l'image affichée.

        Par défaut l'image entière est renvoyée : une zone partielle (partial=True) ne renvoie que la zone,
        mais l'appareil réaffiche alors son menu d'origine tout autour (constaté le 23/11/2026).
        """
        img = img.convert("RGB")
        self.fb.paste(img, (x, y))
        if not partial:
            return self.show(self.fb)
        w, h = img.size
        # paysage (x, y, w, h) -> tampon portrait (H - y - h, x, h, w) ; x du tampon aligné sur 8
        # en agrandissant la zone vers le bas de l'écran.
        bottom = min(H, y + h)
        bx = H - bottom
        pad = bx % ALIGN
        bottom = min(H, bottom + pad)
        x0, x1 = max(0, x), min(W, x + w)
        crop = self.fb.crop((x0, y, x1, bottom))
        cw, ch = crop.size
        jpeg = self._jpeg(crop.transpose(Image.ROTATE_270))
        time.sleep(0.01)  # l'appareil veut un court répit avant une zone
        self._stream(self.dra_header(len(jpeg), w=ch, h=cw, x=H - bottom, y=x0) + jpeg)
        return len(jpeg)

    def clear(self, color: str = "black") -> None:
        self.show(Image.new("RGB", (W, H), color))

    # ---- fin ---------------------------------------------------------------
    def close(self) -> None:
        self._stop.set()
        if self._ka:
            self._ka.join(timeout=1)
        self.dev.close()

    def __enter__(self) -> "AKP02":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def _fit(img: Image.Image, fit: str) -> Image.Image:
    if img.size == (W, H) or fit == "stretch":
        return img.resize((W, H), Image.LANCZOS) if img.size != (W, H) else img
    sw, sh = img.size
    if fit == "cover":
        s = max(W / sw, H / sh)
        r = img.resize((round(sw * s), round(sh * s)), Image.LANCZOS)
        l, t = (r.width - W) // 2, (r.height - H) // 2
        return r.crop((l, t, l + W, t + H))
    s = min(W / sw, H / sh)  # contain
    r = img.resize((round(sw * s), round(sh * s)), Image.LANCZOS)
    out = Image.new("RGB", (W, H), "black")
    out.paste(r, ((W - r.width) // 2, (H - r.height) // 2))
    return out
