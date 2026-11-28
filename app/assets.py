"""方块云匣 - 运行时生成 QSS 需要的小图标（对勾 / 箭头）

QSS 的 ::indicator 只能引用图片文件，所以启动时用 QPainter 画好几个小 png，
放到应用目录的 _assets 下，再把绝对路径拼进样式表。
"""
from __future__ import annotations

import os

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen

_CACHE: dict[str, dict[str, str]] = {}   # 主题名 → {名称: 路径}
_VER = 2          # 箭头画法版本，改图就 +1（文件名带版本，强制重建）


def _dir() -> str:
    from . import paths
    d = os.path.join(paths.app_dir(), "_assets")
    os.makedirs(d, exist_ok=True)
    return d


def _check(path: str, color: str = "#07130C", size: int = 40):
    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    pen = QPen(QColor(color))
    pen.setWidthF(size * 0.15)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    path_ = QPainterPath()
    path_.moveTo(size * 0.22, size * 0.52)
    path_.lineTo(size * 0.42, size * 0.72)
    path_.lineTo(size * 0.80, size * 0.28)
    p.drawPath(path_)
    p.end()
    img.save(path, "PNG")


def _dash(path: str, color: str = "#4ADE80", size: int = 40):
    """半选状态的小横杠（三态勾选框用），和 check.png 一样的出图尺寸。"""
    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    pen = QPen(QColor(color))
    pen.setWidthF(size * 0.15)
    pen.setCapStyle(Qt.RoundCap)
    p.setPen(pen)
    p.drawLine(QPointF(size * 0.26, size * 0.50), QPointF(size * 0.74, size * 0.50))
    p.end()
    img.save(path, "PNG")


def _triangle(path: str, up: bool, color: str = "#9FB0C4", size: int = 20):
    """画步进框用的上下箭头。size 是出图像素，实际显示尺寸由 QSS 决定。"""
    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(color))
    hw = size * 0.35          # 半宽
    hh = size * 0.20          # 半高
    cx, cy = size / 2, size / 2
    if up:
        pts = [QPointF(cx, cy - hh), QPointF(cx - hw, cy + hh),
               QPointF(cx + hw, cy + hh)]
    else:
        pts = [QPointF(cx, cy + hh), QPointF(cx - hw, cy - hh),
               QPointF(cx + hw, cy - hh)]
    p.drawPolygon(pts)
    p.end()
    img.save(path, "PNG")


def _chevron(path: str, color: str = "#9FB0C4", size: int = 28):
    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    pen = QPen(QColor(color))
    pen.setWidthF(size * 0.10)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)
    q = QPainterPath()
    q.moveTo(size * 0.26, size * 0.40)
    q.lineTo(size * 0.50, size * 0.62)
    q.lineTo(size * 0.74, size * 0.40)
    p.drawPath(q)
    p.end()
    img.save(path, "PNG")


def ensure(theme: str = "") -> dict[str, str]:
    """返回 {名称: 正斜杠绝对路径}。失败时返回空字典（样式会退化为无色块）。

    图是按主题出的：勾是「压在绿底上的那个颜色」，深色主题用深勾、浅色用白勾。
    不同主题的文件名必须不同 —— 同名覆盖时磁盘上换了图，Qt 侧仍会拿着
    已经加载过的旧 pixmap，切完主题勾还是旧颜色。
    """
    from . import theme as th

    name = (theme or th.current_theme()).lower()
    if name not in th.THEMES:
        name = th.DEFAULT_THEME
    if _CACHE.get(name):
        return _CACHE[name]
    pal = th.THEMES[name]
    suf = "" if name == th.DEFAULT_THEME else f"_{name}"
    colors = {"check": pal.on_accent, "dash": pal.accent, "arrow": pal.text_dim}
    try:
        d = _dir()
        # 文件名带版本号：改了画法就得换名字，否则磁盘上的旧图会被一直沿用。
        files = {
            "check": (os.path.join(d, f"check{suf}.png"),
                      lambda f: _check(f, color=colors["check"])),
            "dash": (os.path.join(d, f"dash1{suf}.png"),
                     lambda f: _dash(f, color=colors["dash"])),
            "up": (os.path.join(d, f"arrow_up{_VER}{suf}.png"),
                   lambda f: _triangle(f, True, color=colors["arrow"])),
            "down": (os.path.join(d, f"arrow_down{_VER}{suf}.png"),
                     lambda f: _triangle(f, False, color=colors["arrow"])),
            "chevron": (os.path.join(d, f"chevron{suf}.png"),
                        lambda f: _chevron(f, color=colors["arrow"])),
        }
        out: dict[str, str] = {}
        for key, (path, maker) in files.items():
            if not os.path.isfile(path):
                maker(path)
            out[key] = path.replace("\\", "/")
        _CACHE[name] = out
        for stale in ("arrow_up.png", "arrow_down.png"):
            f = os.path.join(d, stale)
            if os.path.isfile(f):
                try:
                    os.remove(f)
                except OSError:
                    pass
    except Exception:
        return {}
    return _CACHE.get(name, {})
