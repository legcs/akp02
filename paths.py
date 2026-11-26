"""Emplacements des fichiers, en développement comme dans AKP02.exe.

- RES : fichiers livrés avec le programme (icône, définitions de la télémétrie Star Citizen). Dans l'exécutable
  PyInstaller, ils sont décompressés dans sys._MEIPASS.
- DATA : fichiers écrits par le programme (config, cache, logs). Dans l'exécutable, à côté de AKP02.exe : le
  dossier reste portable et la configuration survit aux mises à jour de l'exécutable.
"""
from __future__ import annotations

import sys
from pathlib import Path

FROZEN = bool(getattr(sys, "frozen", False))
HERE = Path(__file__).resolve().parent
RES = Path(getattr(sys, "_MEIPASS", HERE))
DATA = Path(sys.executable).resolve().parent if FROZEN else HERE

CONFIG = DATA / "config"
CACHE = DATA / "cache"
LOGS = DATA / "logs"


def launch_command() -> str:
    """Commande à inscrire au démarrage de Windows."""
    if FROZEN:
        return f'"{Path(sys.executable).resolve()}"'
    pyw = HERE / ".venv" / "Scripts" / "pythonw.exe"
    exe = pyw if pyw.exists() else Path(sys.executable).with_name("pythonw.exe")
    return f'"{exe}" "{HERE / "akp02_app.pyw"}"'
