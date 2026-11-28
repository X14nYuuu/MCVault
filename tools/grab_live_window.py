"""抓取正在运行的「方块云匣」窗口（PrintWindow，不抢焦点），并尝试强制重绘后对比。

用法：
    python tools/grab_live_window.py            抓一次
    python tools/grab_live_window.py --repaint  先 InvalidateRect + UpdateWindow 再抓
    python tools/grab_live_window.py --out x.png

用途：用户报「界面某处有奇怪的白块/残影」时，用它把运行中的窗口抓成图片，
不用去动用户的桌面，也不受全屏游戏遮挡影响。
"""
from __future__ import annotations

import ctypes
import os
import sys
from ctypes import wintypes

from PySide6.QtGui import QGuiApplication, QImage  # noqa: E402

u = ctypes.windll.user32
gdi = ctypes.windll.gdi32

PW_RENDERFULLCONTENT = 0x02


def find_window(keyword: str = "方块云匣"):
    found = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _):
        n = u.GetWindowTextLengthW(hwnd)
        if n == 0:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        u.GetWindowTextW(hwnd, buf, n + 1)
        if keyword in buf.value:
            found.append((hwnd, buf.value))
        return True

    u.EnumWindows(cb, 0)
    return found


def grab(hwnd, out: str):
    r = wintypes.RECT()
    u.GetWindowRect(hwnd, ctypes.byref(r))
    w, h = r.right - r.left, r.bottom - r.top
    hdc = u.GetWindowDC(hwnd)
    mdc = gdi.CreateCompatibleDC(hdc)
    bmp = gdi.CreateCompatibleBitmap(hdc, w, h)
    gdi.SelectObject(mdc, bmp)
    ok = u.PrintWindow(hwnd, mdc, PW_RENDERFULLCONTENT)
    img = QImage(w, h, QImage.Format_RGB32)
    # 从 HBITMAP 拷贝像素
    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG),
                    ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
                    ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                    ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                    ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
                    ("biClrImportant", wintypes.DWORD)]

    bi = BITMAPINFOHEADER()
    bi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bi.biWidth = w
    bi.biHeight = -h          # 自顶向下
    bi.biPlanes = 1
    bi.biBitCount = 32
    bi.biCompression = 0
    buf = (ctypes.c_char * (w * h * 4))()
    gdi.GetDIBits(mdc, bmp, 0, h, buf, ctypes.byref(bi), 0)
    img = QImage(bytes(buf), w, h, w * 4, QImage.Format_ARGB32)
    img = img.convertToFormat(QImage.Format_RGB32)
    img.save(out)
    gdi.DeleteObject(bmp)
    gdi.DeleteDC(mdc)
    u.ReleaseDC(hwnd, hdc)
    return img, ok, (r.left, r.top, w, h)


def scan(img, min_w=40):
    boxes = []
    for y in range(0, img.height()):
        x = 0
        while x < img.width():
            c = img.pixelColor(x, y)
            if c.red() > 245 and c.green() > 245 and c.blue() > 245:
                s = x
                while x < img.width() and img.pixelColor(x, y).red() > 245 \
                        and img.pixelColor(x, y).green() > 245 \
                        and img.pixelColor(x, y).blue() > 245:
                    x += 1
                if x - s >= min_w:
                    boxes.append((s, y, x - s))
            else:
                x += 1
    merged = []
    for bx, by, bw in boxes:
        for m in merged:
            if abs(m[0] - bx) < 10 and abs(m[1] + m[3] - by) <= 2:
                m[3] += 1
                m[2] = max(m[2], bw)
                break
        else:
            merged.append([bx, by, bw, 1])
    return [m for m in merged if m[3] >= 8]


def _out_path() -> str:
    if "--out" in sys.argv:
        return sys.argv[sys.argv.index("--out") + 1]
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "live.png")


def main():
    app = QGuiApplication([])
    wins = find_window()
    print("找到窗口：", wins)
    if not wins:
        return 1
    hwnd, title = wins[0]
    print("是否可见", bool(u.IsWindowVisible(hwnd)))

    if "--repaint" in sys.argv:
        u.InvalidateRect(hwnd, None, True)
        u.UpdateWindow(hwnd)
        app.processEvents()
        print("已强制重绘")

    img, ok, rect = grab(hwnd, _out_path())
    print("PrintWindow ok=", ok, "rect=", rect, "img=", img.width(), img.height())
    for b in scan(img):
        print("  白色条：", b)
    return 0


if __name__ == "__main__":
    sys.exit(main())
