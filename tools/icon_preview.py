"""把图标在深浅两种壁纸上、按桌面实际尺寸排出来看效果。

跑法：.venv\\Scripts\\python.exe tools\\icon_preview.py
输出：<临时目录>\\icon_preview.png
"""

from __future__ import annotations

import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QRectF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QPainter, QPen  # noqa: E402

from app import icon_art  # noqa: E402

SIZES = [256, 128, 64, 48, 32, 24, 16]
BG_LIGHT = QColor("#f2f4f7")
BG_DARK = QColor("#22272e")


def _img(size: int) -> QImage:
    big = icon_art.render(1024, detail=size >= 64, zoom=icon_art.zoom_for(size))
    return big.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)


def main() -> int:
    _app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])
    pad, cell = 24, 300
    height = (cell + 40) * 2 + pad
    out = QImage(1180, height, QImage.Format_ARGB32)
    p = QPainter(out)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.SmoothPixmapTransform)

    for row, bg in enumerate((BG_LIGHT, BG_DARK)):
        y = pad + row * (cell + 40)
        p.fillRect(QRectF(0, y - pad / 2, out.width(), cell + 40), bg)
        p.setPen(QPen(QColor(150, 150, 150, 90)))
        p.drawLine(0, int(y - pad / 2), out.width(), int(y - pad / 2))
        x = pad
        for size in SIZES:
            im = _img(size)
            # 大图标垂直居中，小图标按 32px 的行高对齐，模拟桌面观感
            top = y + (cell - max(size, 32)) / 2
            p.drawImage(QRectF(x, top, size, size), im)
            p.setPen(QColor("#888888") if bg == BG_LIGHT else QColor("#9aa4b2"))
            f = QFont("Segoe UI")
            f.setPixelSize(13)
            p.setFont(f)
            p.drawText(QRectF(x - 10, y + cell - 14, size + 60, 20),
                       Qt.AlignLeft | Qt.AlignVCenter, f"{size}px")
            x += size + 60 if size <= 64 else size + 70
    p.end()

    path = os.path.join(tempfile.gettempdir(), "icon_preview.png")
    out.save(path, "PNG")
    print(path)

    # 小尺寸放大对照：像素级放大才能看出 16/32 到底糊成什么样
    zoom_path = os.path.join(tempfile.gettempdir(), "icon_preview_zoom.png")
    z_out = QImage(760, 2 * 210 + 30, QImage.Format_ARGB32)
    z_out.fill(QColor("#f2f4f7"))
    zp = QPainter(z_out)
    for row, (f, sizes) in enumerate(((8, (16, 24, 32)), (4, (48, 64)))):
        x = 20
        y = 15 + row * 210
        for size in sizes:
            im = _img(size).scaled(size * f, size * f, Qt.KeepAspectRatio,
                                   Qt.FastTransformation)
            zp.drawImage(QRectF(x, y, im.width(), im.height()), im)
            x += im.width() + 14
    zp.end()
    z_out.save(zoom_path, "PNG")
    print(zoom_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
