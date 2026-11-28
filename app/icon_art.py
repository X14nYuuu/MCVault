"""方块云匣 · 图标绘制（等距草方块 + 中心白云）

只依赖 PySide6，不需要 Pillow。两处共用：
  - app/main_window.py 的 make_icon()（找不到 ico 时的兜底）
  - tools/make_icon.py（导出 app_icon.png / app_icon.ico）

几何：等距立方体。顶面菱形宽 2w、半高 HH_RATIO·w，两个侧面高 SIDE_RATIO·w，
比值接近真实等距投影（0.577 / 1.155），比如今常见的 2:1 压扁版更「立」。
整个方块占画布约 72%，留出边距给抗锯齿和阴影。
"""

from __future__ import annotations

import random

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QTransform,
)

# 几何比例（都以顶面菱形的半宽 w 为基准）
# 真实的等距立方体：菱形半高 = w*0.577，侧面高 = w*1.155。
# 之前用 0.5 / 0.94，两个值都偏小，方块显得矮胖「扁」。
W_RATIO = 0.356      # 半宽 w / 画布边长
HH_RATIO = 0.555     # 菱形半高 / w
SIDE_RATIO = 1.10    # 侧面高 / w


# 配色（取自经典草方块，略微提亮以适应小尺寸显示）
C_GRASS = QColor("#8cc55f")
C_GRASS_RIM = QColor("#a6d778")
C_DIRT = QColor("#8a6247")
C_DIRT_RIGHT = QColor("#6d4c36")
C_GRASS_SIDE = QColor("#7ab84f")


def _shift(color: QColor, f: float) -> QColor:
    """按比例调整明度，f>0 变亮，f<0 变暗。"""
    h, s, v, a = color.getHsv()
    v = max(0, min(255, int(v * (1.0 + f))))
    return QColor.fromHsv(h, s, v, a)


def _grass_top_tex(n: int, rng: random.Random) -> QImage:
    """顶面：像素块状的草绿噪声（16×16 网格，和 MC 的粗糙感一致）。"""
    img = QImage(n, n, QImage.Format_ARGB32)
    img.fill(C_GRASS)
    p = QPainter(img)
    p.setPen(Qt.NoPen)
    cell = max(3, n // 16)
    for gy in range(0, n, cell):
        for gx in range(0, n, cell):
            p.fillRect(gx, gy, cell, cell, _shift(C_GRASS, rng.uniform(-0.07, 0.07)))
    # 零星几撮更亮的草尖
    for _ in range(n // 6):
        x = rng.randrange(0, max(1, n - cell))
        y = rng.randrange(0, max(1, n - cell))
        p.fillRect(x, y, cell, cell, _shift(C_GRASS, rng.uniform(0.06, 0.14)))
    p.end()
    return img


def _side_tex(n: int, rng: random.Random, dirt: QColor, top_dark: bool) -> QImage:
    """侧面：泥土噪声 + 顶部一条像素状草皮（带参差的垂边）。"""
    img = QImage(n, n, QImage.Format_ARGB32)
    img.fill(dirt)
    p = QPainter(img)
    p.setPen(Qt.NoPen)
    cell = max(3, n // 16)
    for gy in range(0, n, cell):
        for gx in range(0, n, cell):
            p.fillRect(gx, gy, cell, cell, _shift(dirt, rng.uniform(-0.09, 0.09)))
    # 几块深色土疙瘩
    for _ in range(n // 10):
        x = rng.randrange(0, max(1, n - cell * 2))
        y = rng.randrange(cell * 3, max(cell * 4, n - cell * 2))
        p.fillRect(x, y, cell, cell, _shift(dirt, rng.uniform(-0.20, -0.12)))

    # 顶部草皮：每列随机垂下去 1~3 格，做出经典参差边
    grass = _shift(C_GRASS_SIDE, -0.10 if top_dark else 0.0)
    for gx in range(0, n, cell):
        depth = cell * rng.choice([1, 2, 2, 3, 3, 3])
        p.fillRect(gx, 0, cell, depth, _shift(grass, rng.uniform(-0.06, 0.06)))
    p.end()
    return img


def _face(p: QPainter, tex: QImage, origin: QPointF, u: QPointF, v: QPointF) -> None:
    """把 n×n 的贴图仿射映射到平行四边形面片上。"""
    n = tex.width()
    t = QTransform(
        u.x() / n, u.y() / n,
        v.x() / n, v.y() / n,
        origin.x(), origin.y(),
    )
    p.save()
    p.setTransform(t, True)
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)
    p.drawImage(0, 0, tex)
    p.restore()


def _cloud_path(cx: float, cy: float, cw: float, ch: float) -> QPainterPath:
    """三团 + 一条底边，合成的经典云朵轮廓（WindingFill 才不会抠出洞）。

    中间的团最高、右边次之、左边最矮，做出经典的「蓬松」不对称感。
    """
    path = QPainterPath()
    path.setFillRule(Qt.WindingFill)
    path.addEllipse(
        QPointF(cx - cw * 0.31, cy + ch * 0.02), ch * 0.33, ch * 0.33
    )
    path.addEllipse(
        QPointF(cx - cw * 0.03, cy - ch * 0.24), ch * 0.50, ch * 0.50
    )
    path.addEllipse(
        QPointF(cx + cw * 0.23, cy - ch * 0.07), ch * 0.37, ch * 0.37
    )
    base = QRectF(cx - cw * 0.41, cy + ch * 0.01, cw * 0.82, ch * 0.42)
    path.addRoundedRect(base, ch * 0.21, ch * 0.21)
    return path


def zoom_for(size: int) -> float:
    """小图标要多占点画布，否则 16px 下主体只有 11px，桌面上看不出是什么。

    方块的包围盒是「高 2.21w、宽 2w」，按高度算占比才不会顶到上下边。
    """
    if size >= 64:
        return 1.0
    if size >= 40:
        return 1.04
    if size >= 32:
        return 1.10
    return 1.14


def layout(size: int, zoom: float | None = None,
           geo: tuple[float, float, float] | None = None) -> dict[str, float]:
    """算出这张图里各个关键位置，绘图和自检共用一份几何。"""
    w_ratio, hh_ratio, side_ratio = geo or (W_RATIO, HH_RATIO, SIDE_RATIO)
    s = float(size)
    k = zoom if zoom is not None else zoom_for(size)
    w = s * w_ratio * k      # 顶面菱形半宽
    hh = w * hh_ratio        # 菱形半高
    dth = w * side_ratio     # 侧面高度
    cw = w * (0.98 if k <= 1.0 else 1.10)   # 云朵宽
    return {
        "s": s, "k": k, "w": w, "hh": hh, "dth": dth,
        "cx": s * 0.5,
        "cy": s * 0.5 - dth * 0.5,
        "cw": cw,
        "ch": cw * 0.56,
        "ccy": s * 0.5 - dth * 0.5 + dth * 0.22,
    }


def render(size: int, detail: bool | None = None, seed: int = 20261126,
           zoom: float | None = None, geo: tuple[float, float, float] | None = None) -> QImage:
    """画一张 size×size、背景透明的图标。

    zoom 用于「先画大图再缩小」的场合：传入目标尺寸对应的 zoom_for()，
    这样同一份大图缩小后会保留小尺寸该有的占比。

    geo 可覆盖 (W_RATIO, HH_RATIO, SIDE_RATIO)，只给调参/对比用。
    """
    if detail is None:
        detail = size >= 64
    rng = random.Random(seed)
    L = layout(size, zoom, geo)
    s, k = L["s"], L["k"]
    w, hh, dth = L["w"], L["hh"], L["dth"]
    cx, cy, ccy = L["cx"], L["cy"], L["ccy"]

    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)
    p.setPen(Qt.NoPen)

    tv = QPointF(cx, cy - hh)
    rv = QPointF(cx + w, cy)
    bv = QPointF(cx, cy + hh)
    lv = QPointF(cx - w, cy)
    bvd = QPointF(cx, cy + hh + dth)
    lvd = QPointF(cx - w, cy + dth)
    rvd = QPointF(cx + w, cy + dth)

    # 落地阴影：让方块不像浮在空中
    if detail and size >= 64:
        shadow = QPainterPath()
        shadow.moveTo(tv.x(), tv.y() + dth * 1.02)
        shadow.lineTo(rvd.x() * 0.995 + cx * 0.005, rvd.y())
        shadow.lineTo(rvd.x(), rvd.y() + s * 0.055)
        shadow.lineTo(lvd.x(), lvd.y() + s * 0.055)
        shadow.closeSubpath()
        p.setBrush(QColor(0, 0, 0, 26))
        p.drawPath(shadow)
        p.setBrush(Qt.NoBrush)

    # 底：整块填一次中间色，避免相邻面在抗锯齿处露白缝
    hexa = QPainterPath()
    hexa.moveTo(tv)
    hexa.lineTo(rv)
    hexa.lineTo(rvd)
    hexa.lineTo(bvd)
    hexa.lineTo(lvd)
    hexa.lineTo(lv)
    hexa.closeSubpath()
    p.fillPath(hexa, QColor("#7d6249"))

    n = 256 if detail else 16
    top_tex = _grass_top_tex(n, rng) if detail else None
    left_tex = _side_tex(n, rng, C_DIRT, False) if detail else None
    right_tex = _side_tex(n, rng, C_DIRT_RIGHT, True) if detail else None

    if detail:
        _face(p, top_tex, tv, rv - tv, lv - tv)
        _face(p, left_tex, lv, bv - lv, QPointF(0, dth))
        _face(p, right_tex, rv, bv - rv, QPointF(0, dth))
    else:
        p.fillPath(hexa, C_GRASS)
        left = QPainterPath()
        left.moveTo(lv)
        left.lineTo(bv)
        left.lineTo(bvd)
        left.lineTo(lvd)
        left.closeSubpath()
        p.fillPath(left, C_DIRT)
        right = QPainterPath()
        right.moveTo(rv)
        right.lineTo(bv)
        right.lineTo(bvd)
        right.lineTo(rvd)
        right.closeSubpath()
        p.fillPath(right, C_DIRT_RIGHT)
        # 小尺寸直接把草皮压成一条实色边，比残影清楚
        rim = max(1.0, dth * 0.13)
        for a, b in ((lv, bv), (rv, bv)):
            band = QPainterPath()
            band.moveTo(a)
            band.lineTo(b)
            band.lineTo(b.x(), b.y() + rim)
            band.lineTo(a.x(), a.y() + rim)
            band.closeSubpath()
            p.fillPath(band, C_GRASS_SIDE)

    # 内部棱线（顶面前两条 + 前垂边）：既交代结构，也盖住贴图接缝
    p.setBrush(Qt.NoBrush)
    edge = QPen(QColor(0, 0, 0, 44))
    edge.setWidthF(max(0.9, s * 0.005 * k))
    p.setPen(edge)
    for a, b in ((lv, bv), (rv, bv), (bv, bvd)):
        p.drawLine(a, b)

    # 外轮廓：亮一点的草色描边 + 极淡暗边，浅色壁纸上也立得住
    outline = QPen(QColor(0, 0, 0, 30))
    outline.setWidthF(max(1.0, s * 0.006 * k))
    p.setPen(outline)
    p.drawPath(hexa)

    # ---- 中心的云 ----
    cw, ch = L["cw"], L["ch"]
    ccx, ccy = cx, ccy
    path = _cloud_path(ccx, ccy, cw, ch)

    # 投影：两层由远到近，做出软一点的边缘
    p.save()
    p.translate(s * 0.006, s * 0.014)
    p.fillPath(path, QColor(38, 66, 42, 30))
    p.restore()
    p.save()
    p.translate(s * 0.002, s * 0.007)
    p.fillPath(path, QColor(38, 66, 42, 34))
    p.restore()

    grad = QLinearGradient(ccx, ccy - ch * 0.62, ccx, ccy + ch * 0.46)
    grad.setColorAt(0.0, QColor("#ffffff"))
    grad.setColorAt(0.55, QColor("#f6fbff"))
    grad.setColorAt(1.0, QColor("#d9e9f8"))

    # 先垫一层略大的同形轮廓当描边。直接 drawPath 会把每团圆的内部弧线也描出来
    p.save()
    p.translate(ccx, ccy)
    p.scale(1.035, 1.035)
    p.translate(-ccx, -ccy)
    p.fillPath(path, QColor(96, 128, 160, 60))
    p.restore()

    p.fillPath(path, grad)

    # 云底一点点冷色暗部，别让云看起来是贴上去的纸片
    p.save()
    p.setClipPath(path)
    shade = QLinearGradient(0, ccy + ch * 0.02, 0, ccy + ch * 0.46)
    shade.setColorAt(0.0, QColor(120, 155, 195, 0))
    shade.setColorAt(1.0, QColor(120, 155, 195, 70))
    p.fillRect(QRectF(0, ccy, s, ch), shade)
    p.restore()

    p.setBrush(Qt.NoBrush)
    p.setPen(Qt.NoPen)

    p.end()
    return img
