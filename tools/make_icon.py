"""导出 app_icon.png（512）和 app_icon.ico（多尺寸）。

跑法（项目根目录下）：
    .venv\\Scripts\\python.exe tools\\make_icon.py

ICO 是自己拼的：Windows 支持条目里直接放 PNG，省得再引 Pillow。
"""

from __future__ import annotations

import os
import struct
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QBuffer, QByteArray, Qt  # noqa: E402
from PySide6.QtGui import QGuiApplication, QImage  # noqa: E402

from app import icon_art  # noqa: E402

SIZES = [256, 128, 64, 48, 40, 32, 24, 20, 16]
MASTER = 1024      # 先画大的再缩小，边缘比直接画小图干净
PNG_SIZE = 512


def _render(size: int) -> QImage:
    big = icon_art.render(MASTER, detail=size >= 64, zoom=icon_art.zoom_for(size))
    return big.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)


def _png_bytes(img: QImage) -> bytes:
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QBuffer.WriteOnly)
    img.save(buf, "PNG")
    buf.close()
    return bytes(ba)


def build_ico(path: str, sizes: list[int]) -> None:
    blobs = [(s, _png_bytes(_render(s))) for s in sizes]
    header = struct.pack("<HHH", 0, 1, len(blobs))
    offset = 6 + 16 * len(blobs)
    entries, body = b"", b""
    for size, data in blobs:
        dim = 0 if size >= 256 else size          # 256 在目录里记作 0
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(data), offset)
        body += data
        offset += len(data)
    with open(path, "wb") as f:
        f.write(header + entries + body)


def main() -> int:
    _app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])

    png_path = os.path.join(ROOT, "app_icon.png")
    _render(PNG_SIZE).save(png_path, "PNG")
    print(f"写出 {os.path.basename(png_path)}  {PNG_SIZE}x{PNG_SIZE}")

    ico_path = os.path.join(ROOT, "app_icon.ico")
    build_ico(ico_path, SIZES)
    print(f"写出 {os.path.basename(ico_path)}  {len(SIZES)} 个尺寸："
          f"{', '.join(str(s) for s in SIZES)}")
    print(f"文件大小：{os.path.getsize(ico_path) / 1024:.0f} KB")

    # 同步桌面快捷方式：换成带内容哈希的副本路径，绕开系统图标缓存
    import set_shortcut_icon
    set_shortcut_icon.sync_quiet()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
