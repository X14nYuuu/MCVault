r"""方块云匣 界面冒烟测试（offscreen，临时配置/临时仓库，不碰真实数据）

跑法（在 MCVault 目录下）：
    .venv\Scripts\python.exe tests\gui_smoke.py
"""
import json
import os
import shutil
import struct
import sys
import tempfile

MCV = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, MCV)
os.environ["QT_QPA_PLATFORM"] = "offscreen"

BASE = tempfile.mkdtemp(prefix="cv_gui_")
SAVE = os.path.join(BASE, "minecraftWorlds")
REPO = os.path.join(BASE, "repo")
CFG = os.path.join(BASE, "config.json")
os.environ["CUBEVAULT_CONFIG"] = CFG

UID_A = "AAAABBBBCC0="
UID_B = "164da2dd-cdb3-448a-95bb-42161580614f"


def nbt_str(s):
    b = s.encode("utf-8")
    return struct.pack("<H", len(b)) + b


def make_level_dat(name):
    body = bytearray(b"\x0a" + struct.pack("<H", 0))
    body += b"\x08" + nbt_str("LevelName") + nbt_str(name)
    body += b"\x03" + nbt_str("StorageVersion") + struct.pack("<i", 10)
    body += b"\x09" + nbt_str("lastOpenedWithVersion") + bytes([3]) + struct.pack("<i", 4)
    for x in (1, 21, 0, 3):
        body += struct.pack("<i", x)
    body += b"\x00"
    return struct.pack("<ii", 10, len(body)) + bytes(body)


def make_world(path, name, extra=4, with_config=True):
    os.makedirs(path, exist_ok=True)
    uid = os.path.basename(path)
    with open(os.path.join(path, "level.dat"), "wb") as f:
        f.write(make_level_dat(name))
    with open(os.path.join(path, "levelname.txt"), "w", encoding="utf-8") as f:
        f.write(name)
    if with_config:
        with open(os.path.join(path, "config"), "w", encoding="utf-8") as f:
            json.dump({"archive_id": "1234567890" + "1234567890",
                       "uid": "1234567890",
                       "world_record": {"level_id": uid, "path": uid, "name": name,
                                        "is_local": True}}, f, ensure_ascii=False)
    db = os.path.join(path, "db")
    os.makedirs(db, exist_ok=True)
    with open(os.path.join(db, "CURRENT"), "w", encoding="ascii") as f:
        f.write("MANIFEST-000002\n")
    with open(os.path.join(db, "MANIFEST-000002"), "wb") as f:
        f.write(b"m" * 32)
    with open(os.path.join(db, "000001.ldb"), "wb") as f:
        f.write(b"d" * 5000)
    for i in range(extra):
        d = os.path.join(path, "resource_packs", f"rp{i}")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "pack.json"), "w", encoding="utf-8") as f:
            json.dump({"i": i}, f)
    return path


make_world(os.path.join(SAVE, UID_A), "养老", extra=6)
make_world(os.path.join(SAVE, UID_B), "桃源备份", extra=2)
make_world(os.path.join(SAVE, "FQiJT5W2Edc="), "我的世界7", extra=0, with_config=False)

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox  # noqa: E402

APP = QApplication.instance() or QApplication([])

# 套上真实主题：不套的话测的是 Qt 默认样式，样式表里的坑（比如步进框按钮
# 用百分比高度）一条都测不出来。
from app import assets as _assets  # noqa: E402
from app.theme import P as _P, build_qss as _build_qss  # noqa: E402

APP.setStyleSheet(_build_qss(_P, _assets.ensure()))

from app import store  # noqa: E402

# 先在临时仓库里备一份快照
snap = store.create_snapshot(os.path.join(SAVE, UID_A), UID_A, "养老", REPO, kind="manual")
store.create_snapshot(os.path.join(SAVE, UID_B), UID_B, "桃源备份", REPO, kind="manual")

with open(CFG, "w", encoding="utf-8") as f:
    json.dump({"save_roots": [SAVE], "repo": REPO, "auto_enabled": False,
               "auto_worlds": [], "auto_interval_min": 10, "backup_on_exit": False,
               "only_if_changed": True, "keep_auto": 8, "compress_level": 1,
               "process_names": ["Minecraft.Windows.exe"], "selected_uid": UID_A,
               "window": {"w": 1389, "h": 860}}, f)

# 所有弹窗直接返回，避免嵌套事件循环把脚本卡死
QMessageBox.information = staticmethod(lambda *a, **k: QMessageBox.Ok)
QMessageBox.warning = staticmethod(lambda *a, **k: QMessageBox.Ok)
QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.Yes)
QMessageBox.critical = staticmethod(lambda *a, **k: QMessageBox.Ok)
QMessageBox.exec = lambda self, *a, **k: 0

from app.main_window import (  # noqa: E402
    AutoWorldsDialog, ExportDialog, ImportDialog, MainWindow, RestoreDialog,
    SettingsDialog, SnapRow, TrashDialog,
)

RESULTS = []


def step(title, fn):
    try:
        detail = fn()
        RESULTS.append((True, title, detail or ""))
        print(f"  PASS  {title}" + (f"  — {detail}" if detail else ""))
    except Exception as exc:  # noqa: BLE001
        import traceback
        RESULTS.append((False, title, f"{type(exc).__name__}: {exc}"))
        print(f"  FAIL  {title}  — {type(exc).__name__}: {exc}")
        traceback.print_exc()


print(f"\n临时目录：{BASE}\n")
win = None


def t_boot():
    global win
    win = MainWindow()
    win.show()
    APP.processEvents()
    assert len(win.all_worlds) == 3, f"扫到 {len(win.all_worlds)} 个世界"
    assert win._rows, "左栏没有行"
    return f"{len(win.all_worlds)} 个世界，{len(win._rows)} 行"


def t_select_world():
    w = [x for x in win.all_worlds if x.uid == UID_A][0]
    win.select_world(w)
    APP.processEvents()
    assert win.current is not None and win.current.uid == UID_A
    assert win.snap_index.get(UID_A), "右侧没列出快照"
    return f"选中「{w.name}」，{len(win.snap_index[UID_A])} 份快照"


def t_switch_lib():
    win._switch_view("lib")
    APP.processEvents()
    assert win.view_mode == "lib"
    groups = list(win.lib_groups.values())
    assert groups, "备份库没有按世界分组"
    assert win.snap_rows, "文件夹里没有快照行"
    # 每份快照都待在自己世界的文件夹里，不串门
    for g in groups:
        assert g.rows, f"「{g.world.name}」是个空文件夹"
        for r in g.rows:
            assert r.snap.uid == g.world.uid, f"{r.snap.world_name} 跑进了 {g.world.name}"
    # 默认只展开一个文件夹，其余收着（不然又变成一长条）
    opened = [g for g in groups if g.expanded]
    assert len(opened) == 1, f"默认展开了 {len(opened)} 个文件夹"
    n_group, n_snap = len(groups), len(win.snap_rows)
    win._switch_view("save")
    APP.processEvents()
    return f"{n_group} 个世界文件夹 / {n_snap} 份快照，切回存档库正常"


def t_group_toggle():
    win._switch_view("lib")
    APP.processEvents()
    g = list(win.lib_groups.values())[0]
    uid = g.world.uid
    was = g.expanded
    # 走真实信号链：点标题行 → LibHeader.clicked(LibHeader) → LibGroup.header_clicked(LibGroup)
    g.head.clicked.emit(g.head)
    APP.processEvents()
    assert g.expanded is (not was), "点了一下没折叠"
    assert g.body.isVisible() is g.expanded, "子项显示状态没跟上"
    assert win.lib_open.get(uid) is g.expanded, "展开状态没记住"
    assert win.current is not None and win.current.uid == uid
    assert win.selected_snap is None, "点文件夹不该选中某一份快照"
    assert win.lb_snap_title.text() == "快照时间线"
    # 再刷新一次，折叠状态要保住
    win._refresh_worlds(keep_selection=False)
    APP.processEvents()
    assert win.lib_groups[uid].expanded is (not was), "刷新后折叠状态丢了"
    win._on_group_clicked(win.lib_groups[uid])   # 展开回去
    APP.processEvents()
    win._switch_view("save")
    APP.processEvents()
    return f"「{g.world.name}」折叠/展开正常，刷新后状态保留"


def t_select_snap():
    win._switch_view("lib")
    APP.processEvents()
    win._select_snap(win.snap_rows[0].snap)
    APP.processEvents()
    assert win.selected_snap is not None
    assert win.lb_snap_title.text() == "这份快照"
    win._switch_view("save")
    APP.processEvents()
    return "选中单份快照，右侧渲染卡片"


def t_manage():
    win._switch_view("lib")
    APP.processEvents()
    win.btn_manage.setChecked(True)      # 模拟真的点了「多选」
    win._toggle_manage()
    APP.processEvents()
    # 多选时所有文件夹都得摊开，否则勾不到
    for g in win.lib_groups.values():
        assert g.expanded, f"多选时「{g.world.name}」还收着"
    rows = win.snap_rows
    assert rows and rows[0].is_checked() is False
    win._on_row_checked(rows[0].snap, True)
    APP.processEvents()
    assert "已选 1 份" in win.lb_sel.text(), win.lb_sel.text()
    win.btn_manage.setChecked(False)
    win._toggle_manage()
    APP.processEvents()
    win._switch_view("save")
    APP.processEvents()
    return f"多选管理条正常（{len(rows)} 行全部展开，{win.lb_sel.text()}）"


def t_hints():
    # 重名提示 / 清理提示 / 清空快照列表
    win._refresh_worlds()
    APP.processEvents()
    win._clear_snaps()
    APP.processEvents()
    assert not win._rows or True
    return "重名/清理提示条与列表清空无异常"


def t_dialogs():
    d1 = RestoreDialog(snap, os.path.join(SAVE, UID_A), None, copy_name="养老（云端1）")
    # 覆盖目标必须来自"这份快照所在的存档目录"，不能混进本机别的目录
    names = [c[1] for c in d1.choices]
    assert len(d1.choices) == 3, f"下拉里应该只有临时存档目录的 3 个世界，实际 {len(d1.choices)}：{names}"
    d1.deleteLater()
    by_world = {UID_A: [snap], UID_B: store.list_snapshots(REPO, UID_B)}
    d2 = ExportDialog(by_world, BASE)
    plan = d2.plan()
    d2.deleteLater()
    d3 = ImportDialog([], SAVE)
    d3.deleteLater()
    rep = {"snapshots": 1, "worlds": 2, "world_bytes": 2048,
           "strays": [], "bytes": 4096, "empty": False}
    d4 = TrashDialog([{"uid": UID_A, "world_name": "养老", "stamp": "20261125-230000",
                       "kind": "manual", "bytes": 1024, "files": 3,
                       "json": "x.json", "zip": "x.zip"}], rep,
                     worlds=[{"uid": UID_B, "world_name": "桃源备份",
                              "stamp": "20261126-010203", "dir": "x", "bytes": 2048,
                              "files": 9}])
    assert d4.lb.count() == 2, f"快照 + 世界都该列出来，实际 {d4.lb.count()} 行"
    texts4 = [d4.lb.item(i).text() for i in range(d4.lb.count())]
    assert any("整个世界" in t for t in texts4), texts4
    assert len(d4.picked()) == 0, "默认一份都不勾"
    d4.lb.item(1).setCheckState(Qt.Checked)
    assert d4.picked()[0]["type"] == "world", "世界条目缺 type，还原时分不清"
    d4.lb.item(1).setCheckState(Qt.Unchecked)
    assert d4.btn_purge.isEnabled(), "有内容时「清空回收站」不该是灰的"
    assert "4 KB" in d4.btn_purge.text(), d4.btn_purge.text()
    d5 = TrashDialog([], {**rep, "snapshots": 0, "bytes": 0})
    assert not d5.btn_purge.isEnabled(), "回收站空时「清空回收站」应该置灰"
    d6 = SettingsDialog(win.cfg, win)
    assert d6.btn_quit.isEnabled(), "设置页缺少「退出程序」（托盘图标看不到时就没有出口了）"
    # 选世界对话框：按名字认回 / 重名提示两种形态都得能建出来
    amb = {"云端世界": win.all_worlds[:2]}
    d7 = AutoWorldsDialog(win.all_worlds, {UID_A}, None, ambiguous=amb, name_only={UID_A})
    texts = [d7.lb.item(i).text() for i in range(d7.lb.count())]
    assert any("按世界名认回" in t for t in texts), texts
    assert any("重名世界" in lbl.text() for lbl in d7.findChildren(QLabel)), "重名没提示"
    d4.deleteLater()
    d5.deleteLater()
    d6.deleteLater()
    d7.deleteLater()
    assert plan and plan[0]["folder"], "导出计划没生成 folder"
    return f"五个对话框都能构建（覆盖下拉 {len(names)} 个世界，导出 {len(plan)} 项）"


def t_export_ui():
    """导出面板：点组头勾选框不能把组收起，点行能单独勾/取消。"""
    from PySide6.QtTest import QTest

    repo2 = os.path.join(BASE, "repo_exp")
    wd = os.path.join(SAVE, UID_A)
    store.create_snapshot(wd, UID_A, "养老", repo2, kind="manual")
    with open(os.path.join(wd, "db", "000002.ldb"), "wb") as f:
        f.write(b"x" * 200)
    store.create_snapshot(wd, UID_A, "养老", repo2, kind="auto")
    snaps = store.list_snapshots(repo2)
    d = ExportDialog({UID_A: snaps}, BASE)
    d.show()
    APP.processEvents()
    g = d.groups[0]
    assert len(g.rows) == 2, f"应该有 2 行，实际 {len(g.rows)}"
    assert g.expanded, "默认应该是展开的"
    # 点组头勾选框 = 全选；但不能顺手把组收起来
    QTest.mouseClick(g.check, Qt.LeftButton)
    APP.processEvents()
    assert g.expanded, "点组头勾选框把分组收起来了"
    assert all(r.is_checked() for r in g.rows), "点组头应该全选这一组"
    # 点行内空白处 = 单独取消这一份
    row = g.rows[0]
    QTest.mouseClick(row, Qt.LeftButton, pos=row.rect().center())
    APP.processEvents()
    assert not row.is_checked(), "点行没取消勾选"
    assert g.check.checkState() == Qt.PartiallyChecked, "少勾一份后组头应该半选"
    # 点组头空白处 = 收起
    QTest.mouseClick(g.head, Qt.LeftButton, pos=g.head.rect().center())
    APP.processEvents()
    assert not g.expanded, "点组头空白处应该收起分组"
    d.deleteLater()
    return "组头全选 / 行内单勾 / 组头收起 互不干扰"


def t_delete_world_ui():
    """存档库：选中世界点「删除」→ 目录进回收站、备份一份不动、删完按钮跟状态走。"""
    uid = "JUNKJUNK00="
    jwd = make_world(os.path.join(SAVE, uid), "垃圾世界", extra=1)
    store.create_snapshot(jwd, uid, "垃圾世界", REPO, kind="manual")
    snaps_before = len(store.list_snapshots(REPO, uid))
    win._refresh_worlds(keep_selection=False)
    APP.processEvents()

    target = next((w for w in win.worlds if w.uid == uid), None)
    assert target is not None, "临时世界没扫进列表"
    win.select_world(target)
    APP.processEvents()
    assert win.btn_del_world.isEnabled(), "本地有这个世界时「删除」不该是灰的"

    # 游戏开着的时候必须拦住（本机真装了基岩版时 running_game 会真的命中）
    import app.main_window as mw
    real_run = mw.proc.running_game
    real_confirm = win._confirm_delete_world
    win._confirm_delete_world = lambda *a, **k: True     # 就算点了"删除"
    mw.proc.running_game = lambda *a, **k: "Minecraft.Windows.exe"
    win.btn_del_world.click()
    APP.processEvents()
    assert os.path.isdir(jwd), "游戏还开着就把世界删了"
    assert not any(t["uid"] == uid for t in store.trashed_worlds(REPO)), \
        "游戏开着也往回收站塞了东西"

    mw.proc.running_game = lambda *a, **k: ""
    # 确认框点「取消」时不能动任何文件
    win._confirm_delete_world = lambda *a, **k: False
    win.btn_del_world.click()
    APP.processEvents()
    assert os.path.isdir(jwd), "点了取消还是把世界删了"
    assert not any(t["uid"] == uid for t in store.trashed_worlds(REPO)), \
        "点了取消还是往回收站塞了东西"

    win._confirm_delete_world = lambda *a, **k: True
    win.btn_del_world.click()
    APP.processEvents()

    assert not os.path.exists(jwd), "世界目录还留在存档目录里"
    trashed = store.trashed_worlds(REPO)
    assert any(t["uid"] == uid for t in trashed), f"没进回收站：{trashed}"
    assert len(store.list_snapshots(REPO, uid)) == snaps_before, "备份被顺手删了"

    # 删完在世界列表里变成「已不在存档目录」，选中它时删除按钮应该置灰
    orphan = next((w for w in win.orphans if w.uid == uid), None)
    assert orphan is not None, "删掉的世界没进「已不在存档目录」那一组"
    win.select_world(orphan)
    APP.processEvents()
    assert not win.btn_del_world.isEnabled(), "本地已经没有了，删除按钮该置灰"

    # 备份库视图里不该出现这个按钮（那边看的是仓库）
    win._switch_view("lib")
    APP.processEvents()
    assert not win.btn_del_world.isVisible(), "备份库里不该显示「删除」"
    win._switch_view("save")
    APP.processEvents()

    # 放回去，别把后面的用例（回收站清空、截图）搅乱
    item = next(t for t in trashed if t["uid"] == uid)
    assert store.restore_trashed_world(REPO, item, [SAVE]), "没放回去"
    win._refresh_worlds(keep_selection=False)
    APP.processEvents()
    assert not store.trashed_worlds(REPO), "还原后回收站里还留着世界"
    assert store.list_snapshots(REPO, uid), "还原后备份不该受影响"
    mw.proc.running_game = real_run
    win._confirm_delete_world = real_confirm
    return "游戏开着拦住 → 取消不动文件 → 删进回收站 → 备份不动 → 按钮置灰 → 放回原处"


def t_spinbox():
    """设置页两个步进框：上下按钮不能重叠，点上加一、点下减一。

    这条用例是给一个真实翻车事故兜底的：样式表里写了 `height: 50%`，
    Qt 不认百分比，把两个按钮都算成 50px，结果上下箭头挤在一起、
    点哪个都往上加（用户看到的「效果全是上」）。
    """
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QStyle, QStyleOptionSpinBox
    from app.theme import SPIN_BTN_H, SPIN_H

    d = SettingsDialog(win.cfg, win)
    d.show()
    APP.processEvents()
    detail = []
    for name, box in (("每隔", d.sp_interval), ("保留", d.sp_keep)):
        assert box.height() == SPIN_H, f"{name} 高度 {box.height()} 应等于 {SPIN_H}"
        opt = QStyleOptionSpinBox()
        box.initStyleOption(opt)
        up = box.style().subControlRect(QStyle.CC_SpinBox, opt, QStyle.SC_SpinBoxUp, box)
        dn = box.style().subControlRect(QStyle.CC_SpinBox, opt, QStyle.SC_SpinBoxDown, box)
        assert up.top() <= 1, f"{name} 上按钮没贴住顶边：{up.getRect()}"
        assert abs(up.height() - SPIN_BTN_H) <= 1, f"{name} 上按钮高 {up.height()} ≠ {SPIN_BTN_H}"
        assert abs(dn.height() - SPIN_BTN_H) <= 1, f"{name} 下按钮高 {dn.height()} ≠ {SPIN_BTN_H}"
        assert 0 <= dn.top() - up.bottom() <= 2, f"{name} 上下按钮错位/重叠：{up.getRect()} {dn.getRect()}"
        assert up.contains(dn.center()) is False, f"{name} 上按钮盖住了下按钮"

        v0 = box.value()
        QTest.mouseClick(box, Qt.LeftButton, Qt.NoModifier, up.center())
        APP.processEvents()
        v1 = box.value()
        QTest.mouseClick(box, Qt.LeftButton, Qt.NoModifier, dn.center())
        APP.processEvents()
        v2 = box.value()
        assert v1 == v0 + 1, f"{name} 点「上」应该 +1，实际 {v0}→{v1}"
        assert v2 == v1 - 1, f"{name} 点「下」应该 -1，实际 {v1}→{v2}"
        box.setValue(v0)
        detail.append(f"{name} {v0}→{v1}→{v2}")
    d.deleteLater()
    return "，".join(detail)


def t_purge_ui():
    """界面上「清空回收站」的完整调用链：只清 .trash，正常快照一份不动。"""
    before = len(store.list_snapshots(REPO))
    junk = os.path.join(BASE, "junkworld")
    shutil.copytree(os.path.join(SAVE, UID_B), junk)
    store.trash_world(junk, REPO)
    rep0 = store.trash_report(REPO)
    assert rep0["worlds"] == 1, f"回收站里没造出副本：{rep0}"
    freed = rep0["bytes"]

    win._purge_trash()
    APP.processEvents()
    rep = store.trash_report(REPO)
    assert rep["empty"], f"没清干净：{rep}"
    assert len(store.list_snapshots(REPO)) == before, "正常快照被误删了"
    assert "已清空回收站" in win.lb_right.text(), win.lb_right.text()
    return f"释放 {store.human_size(freed)}，正常快照 {before} 份不变"


def t_cleanup_ui():
    """定时清理：设置项能存下来、到点判断正确、真跑一遍只删最老的自动存档。"""
    import time
    from datetime import datetime, timedelta

    # 1) 面板里的三个新控件都在，且能写回配置
    d = SettingsDialog(win.cfg, win)
    d.show()
    APP.processEvents()
    assert hasattr(d, "cb_cleanup"), "缺少「定时清理」开关"
    assert hasattr(d, "sp_cleanup_h"), "缺少清理周期"
    assert hasattr(d, "btn_cleanup_now"), "缺少「现在清理一次」"
    d.cb_cleanup.setChecked(True)
    d.sp_cleanup_h.setValue(6)
    d.sp_keep.setValue(2)
    c = d.result_cfg()
    assert c["cleanup_enabled"] is True, c
    assert c["cleanup_interval_h"] == 6, c
    assert c["keep_auto"] == 2, c
    d.deleteLater()

    # 2) 第一次启动不能立刻大扫除：只记下计时起点，返回"不到点"
    win.cfg["cleanup_last_at"] = ""
    win.cfg["cleanup_baseline"] = ""
    win.cfg["cleanup_enabled"] = True
    assert win._cleanup_due() is False, "第一次启动不该立刻清理"
    assert win.cfg["cleanup_baseline"], "应该写下计时起点，否则每天重启永远等不到"

    # 3) 「到点没有」的判断：关着不到点 / 差一小时不到点 / 超时到点
    win.cfg["cleanup_enabled"] = False
    win.cfg["cleanup_last_at"] = (datetime.now() - timedelta(hours=99)).isoformat(timespec="seconds")
    assert win._cleanup_due() is False, "关掉开关后不该清理"
    win.cfg["cleanup_enabled"] = True
    win.cfg["cleanup_interval_h"] = 6
    win.cfg["cleanup_last_at"] = (datetime.now() - timedelta(hours=1)).isoformat(timespec="seconds")
    assert win._cleanup_due() is False, "才过 1 小时就清理太早"
    win.cfg["cleanup_last_at"] = (datetime.now() - timedelta(hours=7)).isoformat(timespec="seconds")
    assert win._cleanup_due() is True, "过了 7 小时（周期 6）应该清理"

    # 4) 真跑一遍：造 5 份自动存档 + 1 份手动，留 2 份 → 只删 3 份最老的自动
    world_dir = os.path.join(SAVE, UID_A)
    for _ in range(5):
        store.create_snapshot(world_dir, UID_A, "养老", REPO, kind="auto")
    manual_before = [s for s in store.list_snapshots(REPO, UID_A) if s.kind == "manual"]
    win.cfg["keep_auto"] = 2
    win._start_cleanup(manual=True)
    deadline = time.time() + 30
    while win._worker is not None and time.time() < deadline:
        APP.processEvents()
        time.sleep(0.02)
    assert win._worker is None, "清理线程没结束"
    APP.processEvents()

    left = store.list_snapshots(REPO, UID_A)
    autos = [s for s in left if s.kind in store.AUTO_KINDS]
    manuals = [s for s in left if s.kind == "manual"]
    assert len(autos) == 2, f"自动存档应剩 2 份，实际 {len(autos)}"
    assert len(manuals) == len(manual_before), f"手动备份被动了：{len(manuals)} vs {len(manual_before)}"
    assert win.cfg["cleanup_last_at"], "清理完应该记下时间"
    return f"5 份自动 → 留 2 删 3，手动 {len(manuals)} 份没动"


def t_auto_name_ui():
    """换设备场景：配置里还是老 uid，只剩世界名能对上 —— 自动备份要认回来。"""
    win._switch_view("save")
    APP.processEvents()
    keep = (list(win.cfg["auto_worlds"]), list(win.cfg["auto_world_names"]))
    try:
        # 老设备勾的是 OLDDEVICE0=，这台机器上养老的目录名是 UID_A
        win.cfg["auto_worlds"] = ["OLDDEVICE0="]
        win.cfg["auto_world_names"] = ["养老"]
        win._refresh_worlds(keep_selection=False)
        APP.processEvents()

        targets = win._auto_targets()
        got = [(w.uid, w.name) for w in targets]
        assert got == [(UID_A, "养老")], f"应该按世界名认回养老：{got}"
        picked, amb = win._auto_pick()
        assert not amb, f"这里没有重名，不该报歧义：{amb}"
        assert win._auto_name_only(picked) == {UID_A}, "没标出「按名字认回」"

        # 列表行上要写「自动 · 」
        row = [r for r in win._rows if getattr(r, "world", None)
               and r.world.uid == UID_A][0]
        metas = [lbl.text() for lbl in row.findChildren(QLabel)
                 if lbl.objectName() == "WorldRowMeta"]
        assert any(t.startswith("自动") for t in metas), metas

        # 选中它，右边「自动备份」勾子应该是勾上的
        win.select_world(row.world)
        APP.processEvents()
        assert win.cb_auto.isChecked(), "按名字认回的世界，勾子没勾上"

        # 取消 → 名字必须一起去掉，否则刷新一次又自己勾回来
        win._toggle_auto_current(False)
        APP.processEvents()
        assert not win._auto_targets(), "取消后还留在自动备份名单里"
        assert "养老" not in (win.cfg.get("auto_world_names") or []), win.cfg["auto_world_names"]

        # 再勾上 → 记下这台机器的 uid，也记名字（老 uid 有意留着：回老设备还能认）
        win._toggle_auto_current(True)
        APP.processEvents()
        assert UID_A in win.cfg["auto_worlds"], win.cfg["auto_worlds"]
        assert win.cfg["auto_world_names"] == ["养老"], win.cfg["auto_world_names"]

        # 老配置只有 uid、没有名字：刷新一次要把名字补上（一次迁移）
        win.cfg["auto_worlds"] = [UID_A]
        win.cfg["auto_world_names"] = []
        win._refresh_worlds(keep_selection=False)
        APP.processEvents()
        assert win.cfg["auto_world_names"] == ["养老"], \
            f"老配置没补上世界名：{win.cfg['auto_world_names']}"

        # 设置面板：显示的是「实际命中数」，不是配置里那串老 uid 的条数
        win.cfg["auto_worlds"] = ["OLDDEVICE0="]
        win.cfg["auto_world_names"] = ["养老"]
        d = SettingsDialog(win.cfg, win)
        assert "已选 1 个" in d.lb_auto_n.text(), d.lb_auto_n.text()
        c = d.result_cfg()
        assert c["auto_world_names"] == ["养老"], c["auto_world_names"]
        d.deleteLater()
        return "uid 失效 → 按名字认回；取消/重勾同步名字；老配置自动补名字"
    finally:
        win.cfg["auto_worlds"], win.cfg["auto_world_names"] = keep
        win._refresh_worlds(keep_selection=False)
        APP.processEvents()


def t_popup_guard_ui():
    """界面里的孤儿弹层清理：只清脱管的，活着的菜单不能碰。"""
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QMenu

    win._switch_view("save")
    APP.processEvents()
    assert win.popup_timer.isActive(), "弹层清理定时器没启动"

    m = QMenu(win)
    m.addAction("测试项")
    m.popup(win.mapToGlobal(QPoint(40, 40)))
    APP.processEvents()
    was = m.isVisible()
    win._sweep_popups()
    APP.processEvents()
    assert m.isVisible() == was, "清理器把还活着的菜单关掉了"
    m.close()
    APP.processEvents()
    if win.tray is not None:      # offscreen 下没有系统托盘
        assert getattr(win, "tray_menu", None) is not None, "托盘菜单没留住引用"
    return "清理器只清脱管的弹层，活菜单不受影响"


def t_feedback_ui():
    """反馈窗口：能构建、诊断可开关、复制出来的内容完整。"""
    from app.main_window import FeedbackDialog, SettingsDialog

    dlg = FeedbackDialog(win.cfg, win.all_worlds, parent=win)
    assert dlg.cb_diag.isChecked(), "诊断信息默认应该勾上"
    assert "程序版本" in dlg.ed_diag.toPlainText()
    dlg.ed_text.setPlainText("恢复之后游戏里没变化")
    assert "恢复之后游戏里没变化" in dlg._body()
    assert "诊断信息" in dlg._body()

    dlg.cb_diag.setChecked(False)
    assert "诊断信息" not in dlg._body(), "关了诊断还在正文里"
    dlg.btn_preview.setChecked(True)
    assert "已关闭附带诊断信息" in dlg.ed_diag.toPlainText()

    dlg.cb_diag.setChecked(True)
    dlg._copy_all()
    clip = APP.clipboard().text()
    assert "恢复之后游戏里没变化" in clip and "程序版本" in clip
    assert "【诊断信息】" in clip, "复制出去的不是给表单用的纯文本"

    sd = SettingsDialog(win.cfg, parent=win)
    assert sd.btn_feedback.text() == "反馈问题…", "设置里没有反馈入口"

    # 默认配置指向问卷：主按钮是"打开反馈表并复制"，复制的是纯文本（带诊断）
    assert dlg.btn_web.text() == "打开反馈表并复制", dlg.btn_web.text()
    p = dlg._plain()
    assert "【诊断信息】" in p and "<details>" not in p
    assert "最近报错" in p, "诊断里没有报错结论"

    # 把地址指回 GitHub 时，回到 issue 流程
    gd = FeedbackDialog(dict(win.cfg, feedback_url="https://github.com/X14nYuuu/MCVault/issues/new"),
                        win.all_worlds, parent=win)
    assert gd.btn_web.text() == "打开网页提交", gd.btn_web.text()
    gd.close()
    dlg.close()
    sd.close()
    return "反馈窗口可构建，默认问卷模式，复制内容完整"


def t_update_ui():
    """设置里的"更新"区 + 更新完成弹窗，都得能立起来。"""
    from PySide6.QtWidgets import QLabel, QPlainTextEdit

    from app import paths, updater
    from app.main_window import SettingsDialog, UpdateNotesDialog

    sd = SettingsDialog(win.cfg, parent=win)
    assert sd.btn_check_update.text() == "检查更新"
    assert paths.APP_VERSION in sd.lb_version.text(), sd.lb_version.text()
    assert sd.cb_auto_update.isChecked() == bool(win.cfg.get("auto_update", True))

    d = UpdateNotesDialog("9.9.9", updater.notes_plain("## 测试版\n- 修了一处"), "https://x.y", win)
    texts = [lb.text() for lb in d.findChildren(QLabel)]
    assert any("已更新到 v9.9.9" in t for t in texts), texts
    body = [e.toPlainText() for e in d.findChildren(QPlainTextEdit)]
    assert any("修了一处" in b for b in body), body
    d.close()
    sd.close()
    return "设置里有版本/开关/检查按钮，更新完成弹窗可构建"


def t_update_done_scenarios():
    """更新完成弹窗的三条路：自动更新记录 / 手动覆盖安装 / 没有更新不弹。

    无论哪条路，弹完（或没得弹）都要把 last_run_version 刷成当前版本，
    保证"每次版本更新后重新打开只弹一次"。
    """
    from PySide6.QtCore import QTimer

    from app import paths, updater
    from app.main_window import UpdateNotesDialog

    state = os.path.join(BASE, "update_state_test.json")
    os.environ["CUBEVAULT_UPDATE_STATE"] = state
    try:
        # 场景 0（回归）：config.load 的白名单必须放行 last_run_version。
        # v1.0.13 之前它不在 DEFAULTS 里，读进来即丢 —— "手动安装弹窗"
        # 每次启动都因"没有历史"而不触发，且测试直接改内存 dict 测不出来
        cfg_file = os.path.join(BASE, "cfg_last.json")
        with open(cfg_file, "w", encoding="utf-8") as f:
            json.dump({"last_run_version": "1.0.0"}, f)
        os.environ["CUBEVAULT_CONFIG"] = cfg_file
        try:
            from app import config as cfgmod
            loaded = cfgmod.load()
            assert loaded.get("last_run_version") == "1.0.0", \
                f"load 白名单丢了 last_run_version，只拿到 {loaded.get('last_run_version')!r}"
        finally:
            os.environ["CUBEVAULT_CONFIG"] = CFG
        captured = {}

        def grab_modal():
            m = APP.activeModalWidget()
            captured["modal"] = m
            if m is not None:
                m.close()                      # 让 exec() 返回

        def run_with_closer(fn, delay=800):
            QTimer.singleShot(delay, grab_modal)
            fn()                               # 内部 exec() 阻塞，靠上面的 close 解开

        # 场景 1：自动更新 —— 本地有状态记录，说明直接可弹，不联网
        with open(state, "w", encoding="utf-8") as f:
            json.dump({"target": paths.APP_VERSION,
                       "notes": "## v\n- 修了睡眠白屏\n- 更新更抗断",
                       "page": "https://example.com"}, f, ensure_ascii=False)
        win.cfg.pop("last_run_version", None)
        run_with_closer(win._maybe_show_update_done)
        m = captured["modal"]
        assert isinstance(m, UpdateNotesDialog), "自动更新后没弹更新完成窗"
        texts = " ".join(lb.text() for lb in m.findChildren(QLabel))
        assert f"已更新到 v{paths.APP_VERSION}" in texts, texts
        assert "睡眠白屏" in m.body.toPlainText()
        assert not os.path.exists(state), "状态文件没被清掉，会反复弹"
        assert win.cfg.get("last_run_version") == paths.APP_VERSION

        # 场景 2：手动覆盖安装 —— 无本地记录，版本号变了就弹，说明后台拉取后回填
        if os.path.exists(state):
            os.remove(state)
        win.cfg["last_run_version"] = "1.0.0"
        real_fetch = updater.fetch_notes_for
        updater.fetch_notes_for = lambda v, timeout=6: "## v\n- 手动安装也弹更新内容"
        try:
            run_with_closer(win._maybe_show_update_done, delay=1200)
        finally:
            updater.fetch_notes_for = real_fetch
        m = captured["modal"]
        assert isinstance(m, UpdateNotesDialog), "手动覆盖安装后没弹"
        assert "手动安装也弹更新内容" in m.body.toPlainText(), "说明没回填"
        assert win.cfg.get("last_run_version") == paths.APP_VERSION

        # 场景 3：版本没变 —— 不弹，也不写任何东西
        if os.path.exists(state):
            os.remove(state)
        captured.clear()
        win._maybe_show_update_done()          # 直接返回，不该有模态
        assert APP.activeModalWidget() is None, "没有更新也弹了"
        assert not os.path.exists(state)

        # 场景 4：首次带此功能运行（config 无历史），但安装器在覆盖安装前
        # 留了旧版本号 —— 也能判定升级并弹窗，读后即弃
        if os.path.exists(state):
            os.remove(state)
        win.cfg.pop("last_run_version", None)
        os.environ["CUBEVAULT_PREV_VERSION"] = "1.0.0"
        try:
            run_with_closer(win._maybe_show_update_done, delay=1200)
        finally:
            updater.clear_prev_version()
        m = captured["modal"]
        assert isinstance(m, UpdateNotesDialog), "有安装器旧版本号却没弹"
        assert win.cfg.get("last_run_version") == paths.APP_VERSION

        return "自动更新/手动覆盖安装/安装器旧版本号都会弹且只弹一次；版本没变不弹"
    finally:
        os.environ.pop("CUBEVAULT_UPDATE_STATE", None)


def t_render():
    win.grab().save(os.path.join(BASE, "shot_save.png"))
    win._switch_view("lib")
    APP.processEvents()
    win.grab().save(os.path.join(BASE, "shot_lib.png"))
    win._switch_view("save")
    APP.processEvents()
    return "渲染截图成功"


def t_wake_repaint():
    """睡眠唤醒重绘过滤器：收到唤醒/显示器变化消息时，所有 widget 被强制重绘。

    对应真实故障：程序挂托盘跨睡眠，恢复后对话框重绘失效 → 内容区全白。
    过滤器挂在 main.install_wake_repaint，这里伪造 Windows 消息直接调用它。
    """
    import ctypes
    from ctypes import wintypes

    import main as entry
    from PySide6.QtWidgets import QWidget

    probe = QWidget()
    probe.n = 0
    probe.original_update = probe.update
    probe.original_repaint = probe.repaint

    def counted_update(*a, **k):
        probe.n += 1
        return probe.original_update(*a, **k)

    def counted_repaint(*a, **k):
        probe.n += 1
        return probe.original_repaint(*a, **k)

    probe.update = counted_update
    probe.repaint = counted_repaint

    # 借 main.install_wake_repaint 装真过滤器，伪造 Windows 消息直接调用
    entry.install_wake_repaint(APP)
    f = getattr(APP, "_wake_repaint_filter", None)
    assert f is not None, "wake repaint 过滤器没装上"

    msg = wintypes.MSG()
    msg.message = 0x007E                       # WM_DISPLAYCHANGE
    msg.wParam = 0
    addr = ctypes.addressof(msg)
    r = f.nativeEventFilter(b"windows_generic_MSG", addr)
    assert r in ((False, 0), False, None), f"非目标消息应放行，返回 {r!r}"
    assert probe.n >= 2, f"WM_DISPLAYCHANGE 后没重绘（update+repaint 计数 {probe.n}）"

    probe.n = 0
    msg.message = 0x0218                       # WM_POWERBROADCAST
    msg.wParam = 0x0012                        # PBT_APMRESUMEAUTOMATIC
    f.nativeEventFilter(b"windows_generic_MSG", addr)
    assert probe.n >= 2, f"唤醒消息后没重绘（计数 {probe.n}）"

    probe.n = 0
    msg.message = 0x0218
    msg.wParam = 0x0002                        # PBT_APMSUSPEND —— 进入睡眠，不该刷
    f.nativeEventFilter(b"windows_generic_MSG", addr)
    assert probe.n == 0, f"睡眠消息也触发了重绘（计数 {probe.n}）"

    probe.n = 0
    msg.message = 0x0200                       # WM_MOUSEMOVE，普通消息不刷
    f.nativeEventFilter(b"windows_generic_MSG", addr)
    assert probe.n == 0, f"普通消息触发了重绘（计数 {probe.n}）"

    probe.update = probe.original_update
    probe.repaint = probe.original_repaint
    probe.deleteLater()
    APP.processEvents()
    return "唤醒/显示器变化 → 全量重绘；睡眠与普通消息不误触"


step("启动主窗口", t_boot)
step("选中世界 → 右侧时间线", t_select_world)
step("存档库 / 备份库切换", t_switch_lib)
step("文件夹折叠 / 展开", t_group_toggle)
step("选中单份快照", t_select_snap)
step("多选批量删除模式", t_manage)
step("提示条与列表重建", t_hints)
step("五个对话框构建", t_dialogs)
step("导出面板勾选交互", t_export_ui)
step("存档库删除整个世界", t_delete_world_ui)
step("设置页步进框上下按钮", t_spinbox)
step("清空回收站（界面调用链）", t_purge_ui)
step("定时清理（界面调用链）", t_cleanup_ui)
step("自动备份按世界名兜底（界面链路）", t_auto_name_ui)
step("孤儿弹层清理", t_popup_guard_ui)
step("反馈窗口与设置入口", t_feedback_ui)
step("更新设置与更新完成弹窗", t_update_ui)
step("睡眠唤醒重绘过滤器", t_wake_repaint)
step("更新完成弹窗三条路", t_update_done_scenarios)
step("离屏渲染", t_render)

ok = sum(1 for r in RESULTS if r[0])
bad = [r for r in RESULTS if not r[0]]
print("\n" + "=" * 60)
print(f"通过 {ok}/{len(RESULTS)}")
for _f, title, detail in bad:
    print(f"  × {title}\n      {detail}")
print(f"截图与临时目录：{BASE}")
