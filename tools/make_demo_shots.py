"""用虚构的演示数据生成 README 截图（地图1 / 地图2 / 地图3）。

演示世界和备份仓库全部现场造在临时目录里，配置也指向临时文件，
**不会读、也不会改你的真实存档和仓库**。

跑法：.venv\\Scripts\\python.exe tools\\make_demo_shots.py
输出：docs/screenshots/{main,backup-library,export,health-check,delete-world}.png
"""
import datetime as dt
import json
import os
import random
import shutil
import sys
import tempfile

os.environ.pop("QT_QPA_PLATFORM", None)
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

WORK = tempfile.mkdtemp(prefix="cv_demo_")
# 把「用户目录」也搬到临时目录：界面会拿 %APPDATA% 判断这是不是游戏真正读取的目录，
# 不搬过去的话每个世界都会挂一句「不在游戏读取的目录」的提示，截图很难看
_DEMO_HOME = os.path.join(WORK, "User")
os.environ["USERPROFILE"] = _DEMO_HOME
os.environ["APPDATA"] = os.path.join(_DEMO_HOME, "AppData", "Roaming")
os.environ["LOCALAPPDATA"] = os.path.join(_DEMO_HOME, "AppData", "Local")
SAVES = os.path.join(os.environ["APPDATA"], "MinecraftPC_Netease_PB", "minecraftWorlds")

from app import store  # noqa: E402

OUT_DIR = os.path.join(ROOT, "docs", "screenshots")


def pick_repo_dir() -> str:
    """挑一个截图里看起来自然的仓库路径：优先 D:\\Minecraft备份（不存在才用）。"""
    for cand in ("D:\\Minecraft备份", "E:\\Minecraft备份"):
        if not os.path.exists(cand):
            try:
                os.makedirs(cand)
                return cand
            except OSError:
                continue
    return os.path.join(WORK, "Minecraft备份")


def _nbt_str(s: str) -> bytes:
    b = s.encode("utf-8")
    return len(b).to_bytes(2, "little") + b


def make_level_dat(name: str, storage: int = 10, opened=(1, 21, 0, 3)) -> bytes:
    """和真存档同一个结构：Bedrock 的 level.dat = [版本][NBT 长度][NBT]，体检要能过关。"""
    body = bytearray()
    body += b"\x0a" + (0).to_bytes(2, "little")
    body += b"\x08" + _nbt_str("LevelName") + _nbt_str(name)
    body += b"\x03" + _nbt_str("StorageVersion") + storage.to_bytes(4, "little", signed=True)
    body += b"\x09" + _nbt_str("lastOpenedWithVersion") + bytes([3])
    body += len(opened).to_bytes(4, "little", signed=True)
    for x in opened:
        body += int(x).to_bytes(4, "little", signed=True)
    body += b"\x00"
    return (10).to_bytes(4, "little", signed=True) + len(body).to_bytes(4, "little", signed=True) + bytes(body)


def make_world(path: str, name: str, uid: str, mb: float, seed: int = 1) -> str:
    rnd = random.Random(seed)
    os.makedirs(path, exist_ok=True)
    with open(os.path.join(path, "level.dat"), "wb") as f:
        f.write(make_level_dat(name))
    with open(os.path.join(path, "levelname.txt"), "w", encoding="utf-8") as f:
        f.write(name)
    cfg = {
        "archive_id": "1234567890" + "".join(str(rnd.randint(0, 9)) for _ in range(10)),
        "uid": "1234567890",
        "world_record": {"level_id": uid, "path": uid, "name": name, "is_local": True},
    }
    with open(os.path.join(path, "config"), "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False)

    db = os.path.join(path, "db")
    os.makedirs(db, exist_ok=True)
    with open(os.path.join(db, "CURRENT"), "w", encoding="ascii") as f:
        f.write("MANIFEST-000002\n")
    with open(os.path.join(db, "MANIFEST-000002"), "wb") as f:
        f.write(b"manifest-" + os.urandom(64))
    open(os.path.join(db, "000003.log"), "wb").close()

    # 地图数据：随机字节，压缩后仍有体积，看起来像真的
    chunks = max(1, int(mb * 1024 * 1024 // 400_000))
    for i in range(chunks):
        with open(os.path.join(db, f"00{i + 4:04d}.ldb"), "wb") as f:
            f.write(bytes(rnd.getrandbits(8) for _ in range(400_000)))
    for i in range(4):
        d = os.path.join(path, "resource_packs", f"rp{i}")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "pack.json"), "w", encoding="utf-8") as f:
            json.dump({"n": i, "pad": "x" * 400}, f)
    return path


class FakeDT(dt.datetime):
    """让 create_snapshot 以为「现在」是我们指定的时间，时间轴才像真的。"""
    current = dt.datetime(2026, 11, 29, 1, 0)

    @classmethod
    def now(cls, tz=None):
        return cls.current


store.datetime = FakeDT

# ---------------------------------------------------------------- 造数据
REPO = pick_repo_dir()
WORLDS = [
    # 名字、uid（11 位 base64 + =，客户端认这个格式）、体积
    ("地图1", "Ab3dEf7hIj9=", 5.2),
    ("地图2", "Kl2mNo4pQr6=", 2.6),
    ("地图3", "St5uVw8xYz1=", 1.1),
]
PLAN = {
    "地图1": [
        (dt.datetime(2026, 11, 23, 14, 12, 8), "manual", ""),
        (dt.datetime(2026, 11, 25, 21, 40, 31), "exit", ""),
        (dt.datetime(2026, 11, 27, 20, 48, 2), "auto", ""),
        (dt.datetime(2026, 11, 28, 15, 13, 47), "exit", ""),
        (dt.datetime(2026, 11, 28, 23, 52, 19), "pre-restore", "回退之前的存档"),
        (dt.datetime(2026, 11, 29, 0, 41, 5), "auto", ""),
    ],
    "地图2": [
        (dt.datetime(2026, 11, 26, 19, 22, 44), "manual", ""),
        (dt.datetime(2026, 11, 28, 22, 5, 12), "auto", ""),
        (dt.datetime(2026, 11, 29, 0, 12, 38), "exit", ""),
    ],
    "地图3": [
        (dt.datetime(2026, 11, 24, 16, 30, 51), "manual", ""),
    ],
}

for i, (name, uid, mb) in enumerate(WORLDS):
    path = make_world(os.path.join(SAVES, uid), name, uid, mb, seed=i + 1)
    for j, (when, kind, note) in enumerate(PLAN[name]):
        # 每份快照前动一点内容，体积和指纹才会不一样
        with open(os.path.join(path, "db", "000009.ldb"), "wb") as f:
            f.write(os.urandom(60_000 + j * 90_000))
        FakeDT.current = when
        store.create_snapshot(path, uid, name, REPO, kind=kind, note=note, compress_level=1)

print("演示数据就绪：", REPO)

# ---------------------------------------------------------------- 截图
cfg = {
    "save_roots": [SAVES],
    "repo": REPO,
    "auto_enabled": False,
    "auto_worlds": [],
    "auto_world_names": [],
    "auto_interval_min": 15,
    "backup_on_exit": False,
    "only_if_changed": True,
    "keep_auto": 5,
    "cleanup_enabled": False,
    "window": {"w": 1180, "h": 740},
    "last_backup_at": "11-29 00:41",
}
cfg_path = os.path.join(WORK, "config.json")
with open(cfg_path, "w", encoding="utf-8") as f:
    json.dump(cfg, f, ensure_ascii=False)
os.environ["CUBEVAULT_CONFIG"] = cfg_path

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QColor, QPainter, QPixmap  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from app import assets  # noqa: E402
from app.main_window import CheckDialog, ExportDialog, MainWindow, delete_world_text  # noqa: E402
from app.theme import P, build_qss  # noqa: E402

app = QApplication(sys.argv)
app.setStyleSheet(build_qss(P, assets.ensure()))
os.makedirs(OUT_DIR, exist_ok=True)

win = MainWindow()
win.resize(1180, 740)
win.show()
app.processEvents()

by_name = {w.name: w for w in win.worlds}
main_world = by_name.get("地图1") or win.worlds[0]
win.select_world(main_world)
app.processEvents()


def grab(widget, name: str):
    path = os.path.join(OUT_DIR, name)
    widget.grab().save(path)
    print("  saved", name, widget.width(), "x", widget.height())
    return path


print("主界面…")
grab(win, "main.png")

print("备份库视图…")
win._switch_view("lib")
app.processEvents()
grp = win.lib_groups.get(main_world.uid)
if grp is not None:
    if not grp.expanded:
        win._on_group_clicked(grp)
    app.processEvents()
win.select_world(main_world)
app.processEvents()
grab(win, "backup-library.png")

print("导出面板…")
win._switch_view("save")
app.processEvents()
snaps = store.list_snapshots(REPO)
by_world: dict[str, list] = {}
for s in snaps:
    by_world.setdefault(s.uid, []).append(s)
dlg = ExportDialog(by_world, "E:\\U盘备份\\我的世界")
for g in dlg.groups:
    if g.name == "地图2":                 # 只留最新一份，演示「手挑」
        for r in g.rows[1:]:
            r.set_checked(False)
    elif g.name == "地图3":               # 整组不勾，并收起
        g.set_all(False)
        g.toggle()
dlg._update_stat()
dlg.show()
app.processEvents()
dlg.adjustSize()
app.processEvents()
grab(dlg, "export.png")

print("体检窗口…")
rep = store.check_world_dir(main_world.path)
cd = CheckDialog(rep)
cd.show()
app.processEvents()
grab(cd, "health-check.png")

print("删除世界确认…")
# 前面切视图会重置选中项，抓图前必须重新选回同一个世界，否则底图和弹窗对不上
win.select_world(main_world)
app.processEvents()
shot_main = os.path.join(WORK, "m.png")
win.grab().save(shot_main)
count = {}
for s in snaps:
    count[s.uid] = count.get(s.uid, 0) + 1
box = QMessageBox(win)
box.setIcon(QMessageBox.Question)
box.setWindowTitle("删除这个世界")
box.setText(delete_world_text(main_world, count.get(main_world.uid, 0)))
box.addButton("删除", QMessageBox.DestructiveRole)
b_no = box.addButton("取消", QMessageBox.RejectRole)
box.setDefaultButton(b_no)
box.show()
app.processEvents()
shot_box = os.path.join(WORK, "b.png")
box.grab().save(shot_box)

m_pm, b_pm = QPixmap(shot_main), QPixmap(shot_box)
gap = 18
w = max(m_pm.width(), b_pm.width()) + gap * 2
h = m_pm.height() + b_pm.height() + gap * 3
canvas = QPixmap(w, h)
canvas.fill(QColor(P.bg))
pt = QPainter(canvas)
pt.drawPixmap((w - m_pm.width()) // 2, gap, m_pm)
pt.drawPixmap((w - b_pm.width()) // 2, gap * 2 + m_pm.height(), b_pm)
pt.end()
canvas.save(os.path.join(OUT_DIR, "delete-world.png"))
print("  saved delete-world.png", w, "x", h)

# ---------------------------------------------------------------- 收尾
box.hide()
cd.hide()
dlg.hide()
try:
    win.tray.hide()
except Exception:
    pass
win.close()
app.processEvents()

shutil.rmtree(WORK, ignore_errors=True)
if REPO.startswith(("D:\\", "E:\\")):
    shutil.rmtree(REPO, ignore_errors=True)
print("完成，演示数据已清理")
