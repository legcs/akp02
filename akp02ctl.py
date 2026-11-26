"""Ligne de commande de l'écran Ajazz AKP02 (l'application akp02_app.pyw fait la même chose avec une fenêtre).

    python akp02ctl.py version
    python akp02ctl.py luminosite 70
    python akp02ctl.py image photo.jpg [--ajuster Recadrer|Ajuster|Étirer]
    python akp02ctl.py animation anim.gif     python akp02ctl.py tableau
    python akp02ctl.py discord                python akp02ctl.py demo

Les commandes ponctuelles (version, luminosite, image) ne réveillent pas l'écran : l'image reste affichée après
la fin du programme. Les autres tournent jusqu'à Ctrl+C ; l'appareil revient ensuite sur son écran d'origine
au bout d'une quinzaine de secondes.
"""
from __future__ import annotations

import argparse
import threading
import time

from PIL import Image

from akp02 import AKP02, ScreenError
from modes import FIT, MODES


def run_mode(name: str, settings: dict, brightness: int) -> None:
    stop = threading.Event()
    while True:  # si l'écran redémarre ou se débranche, on le rouvre
        try:
            with AKP02(wait_s=60) as e:
                e.brightness(brightness)
                e.clear_base()
                time.sleep(0.2)
                MODES[name][1](e, stop, settings, lambda s: print(s, flush=True))
                return
        except KeyboardInterrupt:
            return
        except ScreenError as err:
            print(f"{err}, réouverture…", flush=True)
            time.sleep(3)


def main() -> None:
    p = argparse.ArgumentParser(description="Contrôle de l'écran Ajazz AKP02")
    s = p.add_subparsers(dest="cmd", required=True)
    s.add_parser("version")
    q = s.add_parser("luminosite"); q.add_argument("valeur", type=int)
    q = s.add_parser("image"); q.add_argument("fichier"); q.add_argument("--ajuster", choices=FIT, default="Recadrer")
    for name in ("widgets", "animation", "tableau", "discord", "demo"):
        q = s.add_parser(name)
        if name == "animation":
            q.add_argument("fichier"); q.add_argument("--ajuster", choices=FIT, default="Recadrer")
        q.add_argument("--luminosite", type=int, default=80)
    a = p.parse_args()

    if a.cmd == "version":
        with AKP02(keepalive=False) as e:
            print(e.version())
    elif a.cmd == "luminosite":
        with AKP02(keepalive=False) as e:
            e.brightness(a.valeur)
    elif a.cmd == "image":
        with AKP02(keepalive=False) as e:
            print(f"affichée ({e.show(Image.open(a.fichier), fit=FIT[a.ajuster]) // 1024} Ko)")
    else:
        settings = {"animation": getattr(a, "fichier", ""), "fit": getattr(a, "ajuster", "Recadrer")}
        run_mode(a.cmd, settings, a.luminosite)


if __name__ == "__main__":
    main()
