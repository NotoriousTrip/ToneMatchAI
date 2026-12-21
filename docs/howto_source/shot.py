"""Capture one window's own pixels (PrintWindow), never the desktop around it. shot(hwnd, png)"""
import ctypes
import sys

import win32gui
import win32ui

ctypes.windll.user32.SetProcessDPIAware()


def shot(hwnd, png):
    l, t, r, b = win32gui.GetWindowRect(hwnd)
    w, h = r - l, b - t
    dc = win32gui.GetWindowDC(hwnd)
    src = win32ui.CreateDCFromHandle(dc)
    mem = src.CreateCompatibleDC()
    bmp = win32ui.CreateBitmap()
    bmp.CreateCompatibleBitmap(src, w, h)
    mem.SelectObject(bmp)
    ctypes.windll.user32.PrintWindow(hwnd, mem.GetSafeHdc(), 2)
    bits = bmp.GetBitmapBits(True)
    from PySide6.QtGui import QImage
    img = QImage(bits, w, h, w * 4, QImage.Format_RGB32).copy()
    # trim the invisible resize border
    rect = (ctypes.c_long * 4)()
    ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(rect), 16)
    x, y = rect[0] - l, rect[1] - t
    img.copy(x, y, rect[2] - rect[0], rect[3] - rect[1]).save(png)
    win32gui.DeleteObject(bmp.GetHandle())
    mem.DeleteDC()
    src.DeleteDC()
    win32gui.ReleaseDC(hwnd, dc)
    return rect[0], rect[1]


if __name__ == "__main__":
    shot(int(sys.argv[1]), sys.argv[2])
