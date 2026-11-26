"""Capture du contenu d'une fenêtre, même recouverte, par PrintWindow (PW_RENDERFULLCONTENT).

Discord est une fenêtre Chromium : ce mode de PrintWindow rend aussi son contenu accéléré par la carte graphique.
La fenêtre ne doit pas être réduite dans la barre des tâches (Windows ne la dessine plus).
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes

from PIL import Image

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
PW_RENDERFULLCONTENT = 0x2

# poignées en 64 bits : sans ces déclarations, ctypes les tronque en entiers 32 bits (OverflowError, fuites)
_H = wintypes.HANDLE
user32.GetDC.restype = _H
user32.GetDC.argtypes = [wintypes.HWND]
user32.ReleaseDC.argtypes = [wintypes.HWND, _H]
user32.IsIconic.argtypes = [wintypes.HWND]
user32.IsWindow.argtypes = [wintypes.HWND]
user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.PrintWindow.argtypes = [wintypes.HWND, _H, wintypes.UINT]
gdi32.CreateCompatibleDC.restype = _H
gdi32.CreateCompatibleDC.argtypes = [_H]
gdi32.CreateCompatibleBitmap.restype = _H
gdi32.CreateCompatibleBitmap.argtypes = [_H, ctypes.c_int, ctypes.c_int]
gdi32.SelectObject.restype = _H
gdi32.SelectObject.argtypes = [_H, _H]
gdi32.DeleteObject.argtypes = [_H]
gdi32.DeleteDC.argtypes = [_H]
gdi32.GetDIBits.argtypes = [_H, _H, wintypes.UINT, wintypes.UINT, ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
                ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


def capture(hwnd: int) -> Image.Image | None:
    if user32.IsIconic(hwnd) or not user32.IsWindow(hwnd):
        return None
    r = wintypes.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(r))
    w, h = r.right - r.left, r.bottom - r.top
    if w <= 0 or h <= 0:
        return None
    hdc = user32.GetDC(hwnd)
    mdc = gdi32.CreateCompatibleDC(hdc)
    bmp = gdi32.CreateCompatibleBitmap(hdc, w, h)
    old = gdi32.SelectObject(mdc, bmp)
    try:
        # PW_CLIENTONLY (1) | PW_RENDERFULLCONTENT (2)
        if not user32.PrintWindow(hwnd, mdc, 1 | PW_RENDERFULLCONTENT):
            return None
        bi = BITMAPINFOHEADER()
        bi.biSize, bi.biWidth, bi.biHeight = ctypes.sizeof(BITMAPINFOHEADER), w, -h
        bi.biPlanes, bi.biBitCount = 1, 32
        buf = ctypes.create_string_buffer(w * h * 4)
        gdi32.GetDIBits(mdc, bmp, 0, h, buf, ctypes.byref(bi), 0)
        return Image.frombuffer("RGB", (w, h), buf, "raw", "BGRX", 0, 1)
    finally:
        gdi32.SelectObject(mdc, old)
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(mdc)
        user32.ReleaseDC(hwnd, hdc)


def discord_windows() -> list[tuple[int, str, int, int]]:
    """Fenêtres visibles de Discord : (hwnd, titre, largeur, hauteur)."""
    import psutil
    import win32gui
    import win32process

    out = []

    def cb(h, _):
        if not win32gui.IsWindowVisible(h):
            return
        _, pid = win32process.GetWindowThreadProcessId(h)
        try:
            name = psutil.Process(pid).name().lower()
        except Exception:
            return
        if name.startswith("discord") and win32gui.GetClassName(h) == "Chrome_WidgetWin_1":
            title = win32gui.GetWindowText(h)
            if title:
                l, t, r_, b = win32gui.GetWindowRect(h)
                out.append((h, title, r_ - l, b - t))
    win32gui.EnumWindows(cb, None)
    return out
