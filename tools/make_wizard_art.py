"""生成 Inno Setup 安装向导用的两张位图。

Inno 6 的 modern 风格要 164x314 的左侧竖图 + 55x55 的右上角小图，
只认位图（不支持透明），底色直接铺程序主题的深绿。

用 Qt 画而不是 Pillow：打包/发布环境只装了 PySide6，不该为了两张图多装一个库。
输出是 24 位 BMP —— Inno 对 32 位 BMP 的兼容性不好。
"""
from __future__ import annotations

import os
import sys

from PySide6.QtCore import QRect
from PySide6.QtGui import QColor, QGuiApplication, QImage, QLinearGradient, QPainter, QRadialGradient

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ICON = os.path.join(ROOT, "app_icon.png")
BG_TOP = QColor(15, 25, 19)
BG_BOTTOM = QColor(9, 14, 11)
LINE = QColor(52, 74, 60)


def _paint(w: int, h: int, icon: QImage, side: int, cy: int, rule_y: int | None) -> QImage:
    img = QImage(w, h, QImage.Format_RGB32)
    img.fill(BG_BOTTOM)

    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.SmoothPixmapTransform)

    g = QLinearGradient(0, 0, 0, h)
    g.setColorAt(0.0, BG_TOP)
    g.setColorAt(1.0, BG_BOTTOM)
    p.fillRect(0, 0, w, h, g)

    halo = QRadialGradient(w / 2, cy, side * 1.05)
    halo.setColorAt(0.0, QColor(74, 222, 128, 52))
    halo.setColorAt(1.0, QColor(74, 222, 128, 0))
    p.fillRect(0, 0, w, h, halo)

    p.drawImage(QRect(int(w / 2 - side / 2), int(cy - side / 2), side, side), icon)

    if rule_y is not None:
        p.setPen(LINE)
        p.drawLine(int(w / 2 - 30), rule_y, int(w / 2 + 30), rule_y)

    p.end()
    return img


def main() -> int:
    global _APP
    _APP = QGuiApplication.instance() or QGuiApplication(sys.argv)
    icon = QImage(ICON)
    if icon.isNull():
        raise SystemExit(f"读不出图标：{ICON}")
    out_dir = os.path.dirname(os.path.abspath(__file__))

    big = _paint(164, 314, icon, 106, 138, 222)
    small = _paint(55, 55, icon, 55, 27, None)

    for name, img in (("wizard.bmp", big), ("wizard_small.bmp", small)):
        path = os.path.join(out_dir, name)
        flat = img.convertToFormat(QImage.Format_RGB888)
        if not flat.save(path, "BMP"):
            raise SystemExit(f"保存失败：{path}")
        got = QImage(path)
        print(f"{name} {got.width()}x{got.height()} {os.path.getsize(path) // 1024} KB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
