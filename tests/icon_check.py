"""检查 app_icon.ico / app_icon.png 是否可用。

跑法：.venv\\Scripts\\python.exe tests\\icon_check.py

查的东西：
  - ICO 头部合法、9 个尺寸齐全、每个条目都是能解出来的 PNG
  - 256 版中心是云的白色、四角透明、顶部偏绿（草）、下方偏棕（土）
  - PNG 版和 ICO 里的 256 版画面一致（同一套画法，不该有两份源）
"""

from __future__ import annotations

import os
import struct
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QBuffer, QByteArray, QRect, Qt  # noqa: E402
from PySide6.QtGui import QGuiApplication, QImage  # noqa: E402

from app import icon_art  # noqa: E402

WANT = [256, 128, 64, 48, 40, 32, 24, 20, 16]


def parse_ico(path: str) -> list[tuple[int, int, bytes]]:
    raw = open(path, "rb").read()
    reserved, kind, count = struct.unpack_from("<HHH", raw, 0)
    assert reserved == 0 and kind == 1, "ICO 头不对"
    out = []
    for i in range(count):
        w, h, _c, _r, planes, bits, size, off = struct.unpack_from("<BBBBHHII", raw, 6 + 16 * i)
        assert planes == 1 and bits == 32, f"第 {i} 条不是 32 位"
        blob = raw[off:off + size]
        assert blob[:8] == b"\x89PNG\r\n\x1a\n", f"第 {i} 条不是 PNG"
        out.append((w or 256, h or 256, blob))
    return out


def to_image(blob: bytes) -> QImage:
    img = QImage()
    buf = QBuffer(QByteArray(blob))
    buf.open(QBuffer.ReadOnly)
    assert img.loadFromData(bytes(blob), "PNG"), "PNG 解不出来"
    return img


def px(img: QImage, x: int, y: int) -> tuple[int, int, int, int]:
    c = img.pixelColor(x, y)
    return c.red(), c.green(), c.blue(), c.alpha()


def main() -> int:
    _app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])
    ico = os.path.join(ROOT, "app_icon.ico")
    png = os.path.join(ROOT, "app_icon.png")
    for p in (ico, png):
        assert os.path.isfile(p), f"缺文件：{p}"

    entries = parse_ico(ico)
    sizes = [w for w, _h, _b in entries]
    assert sizes == WANT, f"尺寸不对：{sizes}"
    print(f"IOC  {len(entries)} 个尺寸：{sizes}")

    for w, h, blob in entries:
        img = to_image(blob)
        assert (img.width(), img.height()) == (w, h), f"{w} 条目实际是 {img.size()}"
    print("每个条目都能解开，尺寸一致")

    big = to_image(entries[0][2])
    corner = [px(big, 4, 4), px(big, 251, 4), px(big, 4, 251), px(big, 251, 251)]
    assert all(a == 0 for *_rgb, a in corner), f"四角不透明：{corner}"
    print("四角透明 √")

    # 采样点全部由 icon_art.layout() 算出，几何一改自检不会失效
    L = icon_art.layout(256, zoom=1.0)
    cx, cy, ccy = L["cx"], L["cy"], L["ccy"]
    w, hh, dth, ch = L["w"], L["hh"], L["dth"], L["ch"]

    # 云的上半部分接近纯白，底部带一点冷色暗部（B 明显高于 R）
    mid = px(big, round(cx), round(ccy - ch * 0.40))
    assert min(mid[:3]) > 232, f"云朵上部不是白的：{mid}"
    belly = px(big, round(cx), round(ccy + ch * 0.30))
    assert belly[2] > belly[0] + 15, f"云底没有冷色暗部：{belly}"
    print(f"云上部 rgba{mid}　云底 rgba{belly}")

    top = px(big, round(cx), round(cy - hh * 0.55))
    assert top[1] > top[0] and top[1] > top[2] + 20, f"顶部不像草绿：{top}"
    side = px(big, round(cx - w * 0.45), round(cy + hh * 0.55 + dth * 0.55))
    assert side[0] > side[2], f"侧面不像土棕：{side}"
    print(f"草绿 rgba{top} / 土棕 rgba{side}")

    # 比例：竖高应略大于横宽（真等距约 1.16，别退回「扁」的 0.97）
    ys = [y for y in range(256) for x in range(256) if big.pixelColor(x, y).alpha() > 8]
    xs = [x for x in range(256) for y in range(256) if big.pixelColor(x, y).alpha() > 8]
    ratio = (max(ys) - min(ys) + 1) / (max(xs) - min(xs) + 1)
    assert 1.04 <= ratio <= 1.20, f"高宽比 {ratio:.2f} 不在合理区间"
    print(f"高/宽 = {ratio:.2f}")

    sheet = to_image(entries[0][2])
    pimg = QImage(png)
    assert pimg.size().width() == 512, f"png 不是 512：{pimg.size()}"
    a = pimg.scaled(256, 256, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    b = sheet.copy(QRect(0, 0, 256, 256))
    worst, bad = 0, 0
    for y in range(0, 256, 8):
        for x in range(0, 256, 8):
            ca, cb = a.pixelColor(x, y), b.pixelColor(x, y)
            d = max(abs(ca.red() - cb.red()), abs(ca.green() - cb.green()),
                    abs(ca.blue() - cb.blue()), abs(ca.alpha() - cb.alpha()))
            worst = max(worst, d)
            bad += d > 12
    assert bad == 0, f"png 与 ico 差太多（{bad} 个采样点偏差超过 12，最大 {worst}）"
    print(f"png 与 ico 一致（1024 个采样点最大色差 {worst}/255，重采样误差）")
    print("\n全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
