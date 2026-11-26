# -*- mode: python ; coding: utf-8 -*-
# Construction de AKP02.exe : .venv\Scripts\pyinstaller AKP02.spec --noconfirm --clean
# Un seul fichier, sans console. Config, cache et journaux vont à côté de l'exe (voir paths.py).
from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules

# Les définitions Star Citizen ne sont pas livrées : l'exe les extrait du jeu installé (sc_telemetry/__init__.py).
datas = [("assets/akp02.ico", "assets")]
binaries = []
hiddenimports = ["pystray._win32", "win32timezone", "modes", "widgets", "sources", "voice_panel", "discord_rpc",
                 "sc_telemetry", "wincapture", "textdraw", "akp02", "paths"]
hiddenimports += collect_submodules("winrt")
datas += collect_data_files("sv_ttk")
for pkg in ("uiautomation", "winrt"):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hiddenimports += h

a = Analysis(
    ["akp02_app.pyw"],
    pathex=["."],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["matplotlib", "numpy", "pandas", "scipy", "IPython", "pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="AKP02",
    icon="assets/akp02.ico",
    console=False,
    upx=False,
    version=None,
)
