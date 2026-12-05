"""方块云匣 - 主窗口"""
from __future__ import annotations

import os
import time
from datetime import datetime

from PySide6.QtCore import QSize, Qt, QTimer, Signal, QUrl
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap, QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
    QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QProgressDialog,
    QProgressBar, QPushButton, QScrollArea, QSizePolicy, QSpinBox, QSystemTrayIcon,
    QVBoxLayout, QWidget,
)

from . import assets
from . import config as cfgmod
from . import drives, feedback, icon_art, paths, popup_guard, proc, store, updater
from .theme import P, build_qss, current_theme, set_theme, SPIN_H
from .workers import (BackupWorker, CheckWorker, CleanupWorker, ExportWorker,
                      ImportWorker, RestoreWorker, UpdateCheckWorker, UpdateDownloadWorker,
                      FetchNotesWorker)

WM_WAKE = 0x8000 + 1  # WM_APP + 1


def kind_style(kind: str) -> tuple[str, str]:
    """快照类型 → (字色, 底色)。做成函数而不是常量表：切主题时颜色要跟着变，
    模块加载时就固定下来的 dict 会一直停在旧配色上。"""
    return {
        "manual": (P.accent, P.accent_soft),
        "auto": (P.blue, P.blue_soft),
        "exit": (P.purple, P.purple_soft),
        "startup": (P.blue, P.blue_soft),
        "pre-restore": (P.amber, P.amber_soft),
    }.get(kind, (P.text_dim, P.chip_bg))


def _rel_time(ts: str) -> str:
    try:
        dt = datetime.strptime(ts, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return ts
    now = datetime.now()
    if dt.date() == now.date():
        return dt.strftime("今天 %H:%M")
    if (now.date() - dt.date()).days == 1:
        return dt.strftime("昨天 %H:%M")
    if dt.year == now.year:
        return dt.strftime("%m-%d %H:%M")
    return dt.strftime("%Y-%m-%d %H:%M")


def delete_world_text(w: store.WorldInfo, backups: int) -> str:
    """「删除这个世界」确认框的正文。

    抽成函数是为了预览图、测试和真弹窗说的是同一段话（改文案只改一处）。
    """
    lines = [f"占 {store.human_size(w.size)} · {w.files} 个文件"]
    if backups:
        lines.append(f"仓库里还有 {backups} 份备份，一份都不动（删完也能从备份恢复）")
    else:
        lines.append("仓库里还没有这个世界的备份 —— 删掉就只剩回收站里这一份了")
    lines.append("会先移进仓库的 .trash，在「回收站」里能放回来")
    lines.append("游戏里这个世界的进度会消失，需要重新来过")
    return f"把「{w.name}」从存档目录里删掉？\n\n" + "\n".join("· " + x for x in lines)


def make_icon(size: int = 256) -> QIcon:
    """兜底图标：app_icon.ico 缺失时现场画一个（和 ico 同一套画法）。"""
    return QIcon(QPixmap.fromImage(icon_art.render(size)))


def hide_combo_popups(widget) -> None:
    """关窗前把还开着的下拉收掉。

    下拉的弹层是一个独立的顶层窗口；窗口在「弹层还开着」的时候销毁，Qt 有可能
    留下一个空白的置顶窗口（还能吃点击）。关窗时先收掉最省事。
    """
    for cb in widget.findChildren(QComboBox):
        try:
            cb.hidePopup()
        except RuntimeError:      # 控件已经没了
            continue


# ------------------------------------------------------------------ 行控件
class WorldRow(QFrame):
    clicked = Signal(object)

    def __init__(self, world: store.WorldInfo, snaps: int, orphan: bool = False,
                 meta_text: str = "", auto: bool = False, parent=None):
        super().__init__(parent)
        self.world = world
        self.orphan = orphan
        self.setObjectName("WorldRow")
        self.setProperty("selected", False)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(58)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 8, 12, 8)
        lay.setSpacing(10)

        badge = QLabel("匣" if not orphan else "亡")
        badge.setAlignment(Qt.AlignCenter)
        badge.setFixedSize(26, 26)
        dim = orphan or world.empty
        color = P.text_faint if dim else P.accent
        bgc = P.chip_bg if dim else P.accent_soft
        badge.setStyleSheet(
            f"background:{bgc}; color:{color}; border-radius:8px; font-size:12px; font-weight:700;"
        )
        lay.addWidget(badge, 0, Qt.AlignTop)

        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(2)
        name = QLabel(world.name)
        name.setObjectName("WorldRowName")
        name.setMaximumWidth(190)
        fm_ok = len(world.name) <= 13
        name.setText(world.name if fm_ok else world.name[:12] + "…")
        name.setToolTip(world.name)
        if dim:
            name.setStyleSheet(f"color:{P.text_dim}; font-size:13px; font-weight:600;")
        col.addWidget(name)
        if not meta_text:
            if orphan:
                meta_text = f"已不在本地 · {snaps} 份备份"
            elif world.empty:
                meta_text = "云端存档 · 未下载到本地"
            else:
                meta_text = f"{store.human_size(world.size)} · {snaps} 份备份"
        if world.edition == store.EDITION_JAVA:
            meta_text = "Java 版 · " + meta_text
        if auto:
            meta_text = "自动 · " + meta_text
        meta = QLabel(meta_text)
        meta.setObjectName("WorldRowMeta")
        col.addWidget(meta)
        lay.addLayout(col, 1)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit(self.world)
        super().mousePressEvent(event)

    def set_selected(self, on: bool):
        self.setProperty("selected", on)
        self.style().unpolish(self)
        self.style().polish(self)


class SnapRow(QFrame):
    """备份库里的一行 = 一份快照。

    grouped=True 表示它挂在「世界文件夹」下面：世界名已经在头行上了，
    这一行就只显示时间，行高压扁一点，像文件夹里的一份文件。
    """

    clicked = Signal(object)
    delete_req = Signal(object)
    check_toggled = Signal(object, bool)

    def __init__(self, snap: store.Snapshot, local: bool, parent=None,
                 grouped: bool = False):
        super().__init__(parent)
        self.snap = snap
        self.local = local
        self.grouped = grouped
        self.checkable = False
        self.setObjectName("SnapRow")
        self.setProperty("selected", False)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(46 if grouped else 58)
        self.setToolTip(
            f"{snap.world_name} · {snap.time_text}\n"
            f"{snap.files} 个文件 · {store.human_size(snap.bytes_)}\n"
            f"{'本地有这个世界' if local else '本地已没有这个世界，恢复会新建'}"
        )

        lay = QHBoxLayout(self)
        if grouped:
            lay.setContentsMargins(10, 4, 6, 4)
        else:
            lay.setContentsMargins(12, 7, 8, 7)
        lay.setSpacing(9)

        self.check = QCheckBox()
        self.check.setCursor(Qt.PointingHandCursor)
        self.check.setVisible(False)
        self.check.toggled.connect(lambda on: self.check_toggled.emit(self.snap, on))
        lay.addWidget(self.check, 0, Qt.AlignVCenter)

        self.badge = QLabel("匣")
        self.badge.setAlignment(Qt.AlignCenter)
        self.badge.setFixedSize(24, 24)
        self.badge.setStyleSheet(
            f"background:{P.accent_soft}; color:{P.accent}; border-radius:7px;"
            "font-size:11px; font-weight:700;"
        )
        self.badge.setVisible(not grouped)     # 文件夹里不必每份都盖个章
        lay.addWidget(self.badge, 0, Qt.AlignVCenter)

        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(1)
        if grouped:
            title = _rel_time(snap.time_text)
            bits = [snap.kind_label, store.human_size(snap.bytes_)]
            if snap.note:
                bits.append(snap.note)
        else:
            title = snap.world_name or snap.uid
            bits = [_rel_time(snap.time_text), snap.kind_label,
                    store.human_size(snap.bytes_)]
        if not local:
            bits.append("本地已无")
        name = QLabel(title)
        name.setObjectName("SnapRowName")
        name.setText(name.fontMetrics().elidedText(title, Qt.ElideRight, 150))
        col.addWidget(name)
        meta_text = " · ".join(bits)
        meta = QLabel(meta_text)
        meta.setObjectName("SnapRowMeta")
        meta.setText(meta.fontMetrics().elidedText(meta_text, Qt.ElideRight,
                                                   200 if grouped else 240))
        meta.setToolTip(meta_text)
        col.addWidget(meta)
        lay.addLayout(col, 1)

        self.btn_del = QPushButton("删除")
        self.btn_del.setObjectName("RowDel")
        self.btn_del.setCursor(Qt.PointingHandCursor)
        self.btn_del.setToolTip("把这份快照移进仓库的 .trash（不会立刻销毁）")
        self.btn_del.clicked.connect(lambda _=False, s=snap: self.delete_req.emit(s))
        lay.addWidget(self.btn_del, 0, Qt.AlignVCenter)

    def set_checkable(self, on: bool):
        self.checkable = on
        self.check.blockSignals(True)
        self.check.setChecked(False)
        self.check.blockSignals(False)
        self.check.setVisible(on)
        self.badge.setVisible(not on and not self.grouped)
        self.btn_del.setVisible(not on)

    def set_checked(self, on: bool):
        self.check.blockSignals(True)
        self.check.setChecked(on)
        self.check.blockSignals(False)

    def is_checked(self) -> bool:
        return self.check.isChecked()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            if self.checkable:
                self.set_checked(not self.check.isChecked())
                self.check_toggled.emit(self.snap, self.check.isChecked())
            else:
                self.clicked.emit(self.snap)
        super().mousePressEvent(event)

    def set_selected(self, on: bool):
        self.setProperty("selected", on)
        self.style().unpolish(self)
        self.style().polish(self)


class LibHeader(QFrame):
    """备份库里的「世界文件夹」头行：左边一个三角，点一下展开/收起。"""

    clicked = Signal(object)

    def __init__(self, world: store.WorldInfo, count: int, total: int,
                 local: bool, expanded: bool, parent=None):
        super().__init__(parent)
        self.world = world
        self.setObjectName("WorldRow")      # 复用世界行的 hover / 选中观感
        self.setProperty("selected", False)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(56)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(6, 8, 12, 8)
        lay.setSpacing(8)

        self.arrow = QLabel("▾" if expanded else "▸")
        self.arrow.setObjectName("LibArrow")
        self.arrow.setFixedWidth(12)
        self.arrow.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.arrow, 0, Qt.AlignVCenter)

        badge = QLabel("匣" if local else "亡")
        badge.setAlignment(Qt.AlignCenter)
        badge.setFixedSize(26, 26)
        color = P.accent if local else P.text_faint
        bgc = P.accent_soft if local else P.chip_bg
        badge.setStyleSheet(
            f"background:{bgc}; color:{color}; border-radius:8px;"
            "font-size:12px; font-weight:700;"
        )
        lay.addWidget(badge, 0, Qt.AlignTop)

        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(2)
        name = QLabel(world.name)
        name.setObjectName("WorldRowName")
        name.setText(name.fontMetrics().elidedText(world.name, Qt.ElideRight, 180))
        name.setToolTip(world.name)
        col.addWidget(name)
        meta = f"{count} 份快照 · {store.human_size(total)}"
        if not local:
            meta += " · 本地已无"
        lb = QLabel(meta)
        lb.setObjectName("WorldRowMeta")
        col.addWidget(lb)
        lay.addLayout(col, 1)

    def set_arrow(self, expanded: bool):
        self.arrow.setText("▾" if expanded else "▸")

    def set_selected(self, on: bool):
        self.setProperty("selected", on)
        self.style().unpolish(self)
        self.style().polish(self)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit(self)
        super().mousePressEvent(event)


class LibGroup(QWidget):
    """备份库里的一个世界 = 一个可折叠的文件夹，里面是这个世界的每份快照。"""

    header_clicked = Signal(object)

    def __init__(self, world: store.WorldInfo, snaps: list, expanded: bool,
                 local: bool, parent=None):
        super().__init__(parent)
        self.world = world
        self.expanded = bool(expanded)
        self.rows: list[SnapRow] = []

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)

        self.head = LibHeader(world, len(snaps), sum(s.bytes_ for s in snaps),
                              local, self.expanded)
        # LibHeader 发的是它自己，对外要转发成 LibGroup（外面只认 group）
        self.head.clicked.connect(lambda *_: self.header_clicked.emit(self))
        lay.addWidget(self.head)

        self.body = QWidget()
        hb = QHBoxLayout(self.body)
        hb.setContentsMargins(10, 0, 0, 6)
        hb.setSpacing(0)
        rail = QFrame()                 # 一条竖线，像文件夹外面的树枝
        rail.setFixedWidth(1)
        rail.setStyleSheet(f"background:{P.line};")
        hb.addWidget(rail)
        inner = QWidget()
        bl = QVBoxLayout(inner)
        bl.setContentsMargins(12, 0, 0, 0)
        bl.setSpacing(2)
        hb.addWidget(inner, 1)
        self._inner = inner
        self.body.setVisible(self.expanded)
        lay.addWidget(self.body)

    def add_row(self, row: SnapRow):
        self._inner.layout().addWidget(row)
        self.rows.append(row)

    def toggle(self) -> bool:
        self.set_expanded(not self.expanded)
        return self.expanded

    def set_expanded(self, on: bool):
        self.expanded = bool(on)
        self.body.setVisible(self.expanded)
        self.head.set_arrow(self.expanded)

    def set_selected(self, on: bool):
        self.head.set_selected(on)


class SnapCard(QFrame):
    restore_req = Signal(object)
    delete_req = Signal(object)
    verify_req = Signal(object)
    check_req = Signal(object)
    export_req = Signal(object)
    reveal_req = Signal(object)
    note_req = Signal(object)

    def __init__(self, snap: store.Snapshot, parent=None):
        super().__init__(parent)
        self.snap = snap
        self.setObjectName("SnapCard")

        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 11, 12, 11)
        lay.setSpacing(6)

        top = QHBoxLayout()
        top.setSpacing(8)
        fg, bg = kind_style(snap.kind)
        chip = QLabel(snap.kind_label)
        chip.setObjectName("KindChip")
        chip.setStyleSheet(f"color:{fg}; background:{bg}; border-radius:8px; padding:2px 8px;")
        top.addWidget(chip, 0, Qt.AlignVCenter)

        t = QLabel(_rel_time(snap.time_text))
        t.setObjectName("SnapTime")
        top.addWidget(t, 0, Qt.AlignVCenter)

        meta_txt = f"{store.human_size(snap.bytes_)} · {snap.files} 个文件"
        if not snap.complete:
            meta_txt += " · ⚠ 不完整"
        meta = QLabel(meta_txt)
        if not snap.complete:
            meta.setToolTip("拍这份快照时游戏正在写存档，有文件没进包。\n"
                            "包本身校验是好的，能恢复能进游戏，但可能少刚发生的变化 —— 优先用相邻时间的快照。")
        meta.setObjectName("SnapMeta")
        top.addWidget(meta, 0, Qt.AlignVCenter)
        top.addStretch(1)

        btn_restore = QPushButton("恢复")
        btn_restore.setObjectName("Tiny")
        btn_restore.setCursor(Qt.PointingHandCursor)
        btn_restore.setToolTip("用这份快照覆盖当前存档")
        btn_restore.clicked.connect(lambda: self.restore_req.emit(snap))
        top.addWidget(btn_restore)

        btn_more = QPushButton("更多")
        btn_more.setObjectName("Tiny")
        btn_more.setCursor(Qt.PointingHandCursor)
        btn_more.clicked.connect(lambda: self._menu(btn_more))
        top.addWidget(btn_more)
        lay.addLayout(top)

        note = QLabel(snap.note or "—")
        note.setObjectName("SnapNote")
        note.setWordWrap(True)
        lay.addWidget(note)

    def _menu(self, anchor: QPushButton):
        m = QMenu(self)
        a1 = QAction("体检（能不能进游戏）", m)
        a1.triggered.connect(lambda: self.check_req.emit(self.snap))
        a2 = QAction("导出快照…", m)
        a2.triggered.connect(lambda: self.export_req.emit(self.snap))
        a3 = QAction("在文件夹中显示", m)
        a3.triggered.connect(lambda: self.reveal_req.emit(self.snap))
        a4 = QAction("改备注…", m)
        a4.triggered.connect(lambda: self.note_req.emit(self.snap))
        a5 = QAction("删除这份快照", m)
        a5.triggered.connect(lambda: self.delete_req.emit(self.snap))
        a0 = QAction("快速校验（只查 zip 校验和）", m)
        a0.triggered.connect(lambda: self.verify_req.emit(self.snap))
        m.addAction(a1)
        m.addAction(a0)
        m.addSeparator()
        m.addAction(a2)
        m.addAction(a3)
        m.addSeparator()
        m.addAction(a4)
        m.addAction(a5)
        m.exec(anchor.mapToGlobal(anchor.rect().bottomLeft()))


# ------------------------------------------------------------------ 自动备份选世界
class AutoWorldsDialog(QDialog):
    """挑哪些世界参与自动备份（定时 + 游戏退出）。

    `selected` 是「实际会被自动备份的 uid」——它可能来自世界名兜底（换设备后
    uid 变了），所以这些行会标一句「按世界名认回」，让人知道为什么它自己勾上了。
    `ambiguous` 是重名、没法按名字兜底的名字表，只用来提示。
    """

    def __init__(self, worlds, selected: set, parent=None, ambiguous: dict | None = None,
                 name_only: set | None = None):
        super().__init__(parent)
        self.setWindowTitle("自动备份哪些世界")
        self.setMinimumSize(560, 460)
        self.name_only = set(name_only or ())
        self.ambiguous = ambiguous or {}
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 22, 16)
        lay.setSpacing(10)

        t = QLabel("勾选的世界会参与自动备份")
        t.setObjectName("WorldName")
        lay.addWidget(t)
        sub = QLabel("自动备份 = 定时任务 + 游戏退出时拍快照。没勾的世界只有你手动点"
                     "「立即备份」才会被备份。")
        sub.setObjectName("Faint")
        sub.setWordWrap(True)
        lay.addWidget(sub)
        sub2 = QLabel("选择按世界目录名记，同时记住世界名 —— 换设备后目录名对不上，"
                      "只要名字没改就还能自动认回来。")
        sub2.setObjectName("Faint")
        sub2.setWordWrap(True)
        lay.addWidget(sub2)

        self.lb = QListWidget()
        for w in worlds:
            when = (datetime.fromtimestamp(w.mtime).strftime("%m-%d %H:%M")
                    if w.mtime else "—")
            text = f"{w.name}　{store.human_size(w.size)}　最后改动 {when}"
            if w.uid in self.name_only:
                text += "　· 按世界名认回"
            item = QListWidgetItem(text)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if w.uid in selected else Qt.Unchecked)
            item.setData(Qt.UserRole, w.uid)
            self.lb.addItem(item)
        lay.addWidget(self.lb, 1)

        if self.ambiguous:
            names = "、".join(sorted(v[0].name for v in self.ambiguous.values()))
            warn = QLabel(f"有重名世界（{names}），按名字分不清是哪一个，这些没自动勾上，"
                          "需要的话请手动勾选。")
            warn.setObjectName("Faint")
            warn.setWordWrap(True)
            warn.setStyleSheet(f"color:{P.amber};")
            lay.addWidget(warn)
            self.lb.setToolTip("重名时按名字兜底会勾错世界，所以留给你手动决定")

        row = QHBoxLayout()
        b_all = QPushButton("全选")
        b_all.setObjectName("Tiny")
        b_all.clicked.connect(lambda: self._check_all(True))
        row.addWidget(b_all)
        b_none = QPushButton("全不选")
        b_none.setObjectName("Tiny")
        b_none.clicked.connect(lambda: self._check_all(False))
        row.addWidget(b_none)
        row.addStretch(1)
        lay.addLayout(row)

        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("保存")
        bb.button(QDialogButtonBox.Ok).setObjectName("Primary")
        bb.button(QDialogButtonBox.Cancel).setText("取消")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _check_all(self, on: bool):
        state = Qt.Checked if on else Qt.Unchecked
        for i in range(self.lb.count()):
            self.lb.item(i).setCheckState(state)

    def picked(self) -> list[str]:
        return [self.lb.item(i).data(Qt.UserRole) for i in range(self.lb.count())
                if self.lb.item(i).checkState() == Qt.Checked]


# ------------------------------------------------------------------ 回收站
class TrashDialog(QDialog):
    """把删掉的快照放回去（多选），或者整体清空回收站。"""

    def __init__(self, items: list[dict], report: dict | None = None, parent=None,
                 worlds: list[dict] | None = None):
        super().__init__(parent)
        self.setWindowTitle("回收站 · 已删除的快照与世界")
        self.setMinimumSize(620, 460)
        self.items = items
        self.worlds = list(worlds or [])
        self.report = report or {}
        self.purge_requested = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 22, 16)
        lay.setSpacing(10)

        kinds = []
        if items:
            kinds.append(f"{len(items)} 份快照")
        if self.worlds:
            kinds.append(f"{len(self.worlds)} 个世界文件夹")
        t = QLabel("回收站里有 " + "、".join(kinds) if kinds else "回收站里没有可还原的东西")
        t.setObjectName("WorldName")
        lay.addWidget(t)
        sub_text = "删除只是移到仓库的 .trash，随时可以放回去。勾选要还原的，点「恢复选中」。"
        if self.worlds:
            sub_text += "\n世界文件夹会放回原来的存档目录（目录名保持原样，游戏才认得出）。"
        extra = []
        if self.report.get("strays"):
            extra.append(f"{len(self.report['strays'])} 个早期版本留下的散件")
        if extra:
            sub_text += ("\n另外还有 " + "、".join(extra) + "：只能整体删除，不能单独还原。")
        sub = QLabel(sub_text)
        sub.setObjectName("Faint")
        sub.setWordWrap(True)
        lay.addWidget(sub)

        self.lb = QListWidget()
        self.lb.setSelectionMode(QListWidget.NoSelection)
        self.lb.setAlternatingRowColors(False)
        for it in items:
            name = it["world_name"] or it["uid"]
            stamp = it["stamp"]
            if len(stamp) >= 13:
                stamp = f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:8]} {stamp[9:11]}:{stamp[11:13]}"
            node = QListWidgetItem(
                f"{name}　{stamp}　{store.KIND_LABEL.get(it['kind'], it['kind'])}"
                f"　{store.human_size(it['bytes'])}"
            )
            node.setFlags(node.flags() | Qt.ItemIsUserCheckable)
            node.setCheckState(Qt.Unchecked)
            node.setData(Qt.UserRole, {**it, "type": "snap"})
            self.lb.addItem(node)
        for it in self.worlds:
            stamp = it.get("stamp") or ""
            if len(stamp) >= 13:
                stamp = f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:8]} {stamp[9:11]}:{stamp[11:13]}"
            node = QListWidgetItem(
                f"{it['world_name'] or it['uid']}　{stamp}　整个世界（{it.get('files', 0)} 个文件）"
                f"　{store.human_size(it['bytes'])}"
            )
            node.setFlags(node.flags() | Qt.ItemIsUserCheckable)
            node.setCheckState(Qt.Unchecked)
            node.setData(Qt.UserRole, {**it, "type": "world"})
            self.lb.addItem(node)
        lay.addWidget(self.lb, 1)

        row = QHBoxLayout()
        b_all = QPushButton("全选")
        b_all.setObjectName("Tiny")
        b_all.clicked.connect(lambda: self._check_all(True))
        row.addWidget(b_all)
        b_none = QPushButton("全不选")
        b_none.setObjectName("Tiny")
        b_none.clicked.connect(lambda: self._check_all(False))
        row.addWidget(b_none)
        row.addStretch(1)
        lay.addLayout(row)

        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.btn_ok = bb.button(QDialogButtonBox.Ok)
        self.btn_ok.setText("恢复选中")
        self.btn_ok.setObjectName("Primary")
        self.btn_ok.setEnabled(False)
        bb.button(QDialogButtonBox.Cancel).setText("关闭")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)

        row2 = QHBoxLayout()
        total = self.report.get("bytes", 0)
        self.btn_purge = QPushButton(f"清空回收站（{store.human_size(total)}）")
        self.btn_purge.setObjectName("Ghost")
        self.btn_purge.setStyleSheet(f"color:{P.red};")
        self.btn_purge.setToolTip("把 .trash 里的快照和世界文件夹全部删掉，不可恢复")
        self.btn_purge.setEnabled(total > 0)
        self.btn_purge.clicked.connect(self._ask_purge)
        row2.addWidget(self.btn_purge)
        row2.addStretch(1)
        row2.addWidget(bb)
        lay.addLayout(row2)
        self.lb.itemChanged.connect(self._update)

    def _ask_purge(self):
        rep = self.report
        parts = []
        if rep.get("snapshots"):
            parts.append(f"{rep['snapshots']} 份快照")
        if rep.get("worlds"):
            parts.append(f"{rep['worlds']} 个世界文件夹")
        if rep.get("strays"):
            parts.append(f"{len(rep['strays'])} 个散件")
        what = "、".join(parts) or "回收站里的内容"
        r = QMessageBox.question(
            self, "清空回收站",
            f"把 {what}（共 {store.human_size(rep.get('bytes', 0))}）彻底删除？\n\n"
            "这一步不可撤销，也不会进系统回收站。\n"
            "仓库里正常的快照不受影响。\n\n"
            "只是想腾点空间的话，建议先确认最近的存档能正常恢复。",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if r == QMessageBox.Yes:
            self.purge_requested = True
            self.accept()

    def _update(self):
        self.btn_ok.setEnabled(any(
            self.lb.item(i).checkState() == Qt.Checked for i in range(self.lb.count())
        ))

    def _check_all(self, on: bool):
        state = Qt.Checked if on else Qt.Unchecked
        for i in range(self.lb.count()):
            self.lb.item(i).setCheckState(state)

    def picked(self) -> list[dict]:
        return [self.lb.item(i).data(Qt.UserRole) for i in range(self.lb.count())
                if self.lb.item(i).checkState() == Qt.Checked]


# ------------------------------------------------------------------ 恢复方式
class RestoreDialog(QDialog):
    """每次恢复都问一句：覆盖原来的世界，还是覆盖你刚新建的空世界。"""

    OVERWRITE = "overwrite"
    FILL = "fill"

    def __init__(self, snap: store.Snapshot, target: str, parent=None, copy_name: str = ""):
        super().__init__(parent)
        self.setWindowTitle("恢复这份快照")
        self.setMinimumWidth(560)
        self.mode = ""
        self.target = target
        self.copy_name = copy_name
        self.exists = bool(target) and os.path.isdir(target)
        # 覆盖目标必须从「这份快照所在的存档目录」里挑：用户可能同时有 PC / PE 两个根，
        # 只按全局 preferred_save_root() 猜，会列到另一个目录的世界上去。
        self.choices = self._world_choices(os.path.dirname(target.rstrip("\\/")) if target else "")
        self.cb_target = QComboBox()
        self.cb_target.setMinimumWidth(360)
        self.cb_target.setToolTip("选一个世界来装这份快照（保留它的身份）")
        for path, name, size, when, _mt in self.choices:
            tag = "（这份快照的来源）" if path and target and store.same_path(path, target) else ""
            self.cb_target.addItem(f"{name}　{store.human_size(size)}　{when}{tag}", path)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 20, 22, 18)
        lay.setSpacing(10)

        t = QLabel(f"恢复「{snap.world_name}」")
        t.setObjectName("WorldName")
        lay.addWidget(t)
        info = QLabel(f"{snap.time_text}　·　{snap.files} 个文件　·　{store.human_size(snap.bytes_)}")
        info.setObjectName("Dim")
        lay.addWidget(info)

        sep = QFrame()
        sep.setFixedHeight(1)
        sep.setStyleSheet(f"background:{P.line};")
        lay.addWidget(sep)

        ask = QLabel("你想怎么用这份快照？")
        ask.setObjectName("SectionTitle")
        lay.addWidget(ask)

        lay.addLayout(self._option(
            "覆盖现有世界",
            "用这份快照替换「" + (snap.world_name or "") + "」现在的进度，游戏列表里不会多出一条。"
            "恢复前会自动留底，随时能切回来。",
            self.OVERWRITE,
            enabled=self.exists,
            disabled_hint="目标位置现在没有这个世界，没有东西可以覆盖。",
            primary=True,
        ))
        lay.addLayout(self._option(
            "覆盖指定世界",
            "把快照灌进下面选中的那个世界（一般是你刚在游戏里新建的空世界）。"
            "文件夹名和客户端登记信息都保留，所以游戏里能直接看到。",
            self.FILL,
            enabled=bool(self.choices),
            disabled_hint="存档目录里没有世界可以覆盖。先在游戏里新建一个空世界，退出游戏再来。",
            primary=not self.exists,
        ))

        pick = QHBoxLayout()
        pick.setSpacing(8)
        pl = QLabel("覆盖哪个世界：")
        pl.setObjectName("Dim")
        pick.addWidget(pl, 0)
        pick.addWidget(self.cb_target, 1)
        lay.addLayout(pick)

        tip = QLabel("「覆盖指定世界」的用法：游戏里先「创建世界」建一个空世界 → 完全退出客户端 → "
                     "回来在这里选中它 → 点上面的按钮。原有的内容会自动留底。")
        tip.setObjectName("Faint")
        tip.setWordWrap(True)
        lay.addWidget(tip)

        lay.addSpacing(2)
        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(cancel)
        lay.addLayout(row)

        # 「覆盖指定世界」的下拉是个 417×310 的独立弹层，别让它带出对话框
        self.finished.connect(lambda _r: hide_combo_popups(self))

    def _option(self, title: str, desc: str, mode: str, enabled: bool,
                disabled_hint: str, primary: bool) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(12)
        btn = QPushButton(title)
        btn.setFixedWidth(128)
        btn.setMinimumHeight(36)
        if primary and enabled:
            btn.setObjectName("Primary")
        btn.setEnabled(enabled)
        btn.setToolTip("" if enabled else disabled_hint)
        btn.clicked.connect(lambda _=False, m=mode: self._pick(m))
        row.addWidget(btn, 0, Qt.AlignTop)
        d = QLabel(desc if enabled else disabled_hint)
        d.setWordWrap(True)
        d.setObjectName("Faint" if not enabled else "Dim")
        d.setMinimumHeight(36)
        row.addWidget(d, 1)
        return row

    def _pick(self, mode: str):
        self.mode = mode
        self.accept()

    @staticmethod
    def _world_choices(root: str = "") -> list[tuple[str, str, int, str]]:
        """某个存档目录里所有能当目标的世界，按最近改动倒序。

        `root` 为空时才退回全局偏好目录；有值时只用它，避免跨目录列世界。
        """
        root = root or paths.preferred_save_root()
        if not root or not os.path.isdir(root):
            return []
        out = []
        for d in os.listdir(root):
            p = os.path.join(root, d)
            if not os.path.isdir(p) or not os.path.isfile(os.path.join(p, "level.dat")):
                continue
            try:
                mt = os.path.getmtime(p)
            except OSError:
                continue
            size = sum(os.path.getsize(os.path.join(dp, f))
                       for dp, _dn, fs in os.walk(p) for f in fs)
            out.append((p, store.read_world_name(p), size,
                        datetime.fromtimestamp(mt).strftime("%m-%d %H:%M"), mt))
        out.sort(key=lambda x: x[4], reverse=True)
        return out

    def target_dir(self) -> str:
        if self.mode == self.OVERWRITE:
            return self.target
        if self.mode == self.FILL and self.cb_target.currentIndex() >= 0:
            return self.cb_target.currentData() or ""
        return ""


# ------------------------------------------------------------------ 体检报告
class CheckDialog(QDialog):
    VERDICT = {
        "ok":   ("√", "可以放心进游戏", P.accent, P.accent_soft),
        "warn": ("!", "能打开，但有几处要留意", P.amber, P.amber_soft),
        "fail": ("×", "这份存档大概率打不开", P.red, P.red_soft),
    }
    ITEM_COLOR = {"ok": P.accent, "warn": P.amber, "fail": P.red}
    ITEM_GLYPH = {"ok": "√", "warn": "!", "fail": "×"}

    def __init__(self, rep: store.CheckReport, parent=None):
        super().__init__(parent)
        self.setWindowTitle("存档体检")
        self.setMinimumSize(620, 420)
        self.resize(660, 520)

        glyph, text, fg, bg = self.VERDICT.get(rep.verdict, self.VERDICT["warn"])
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 22, 16)
        lay.setSpacing(10)

        head = QHBoxLayout()
        head.setSpacing(10)
        pill = QLabel(f"{glyph}  {text}")
        pill.setStyleSheet(
            f"background:{bg}; color:{fg}; border-radius:10px;"
            "padding:5px 14px; font-size:13px; font-weight:700;"
        )
        head.addWidget(pill)
        ok_n, warn_n, fail_n = rep.counts
        cnt = QLabel(f"{ok_n} 项通过 · {warn_n} 项提醒 · {fail_n} 项问题")
        cnt.setObjectName("Faint")
        head.addWidget(cnt)
        head.addStretch(1)
        lay.addLayout(head)

        sub_bits = [b for b in (rep.world_name, rep.version_tag) if b]
        if sub_bits:
            sub = QLabel("　·　".join(sub_bits))
            sub.setObjectName("Dim")
            lay.addWidget(sub)

        sep = QFrame()
        sep.setFixedHeight(1)
        sep.setStyleSheet(f"background:{P.line};")
        lay.addWidget(sep)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        host = QWidget()
        box = QVBoxLayout(host)
        box.setContentsMargins(0, 2, 6, 2)
        box.setSpacing(9)
        for it in rep.items:
            row = QWidget()
            h = QHBoxLayout(row)
            h.setContentsMargins(0, 0, 0, 0)
            h.setSpacing(9)
            ic = QLabel(self.ITEM_GLYPH.get(it.level, "·"))
            ic.setFixedWidth(14)
            ic.setAlignment(Qt.AlignTop | Qt.AlignHCenter)
            ic.setStyleSheet(
                f"color:{self.ITEM_COLOR.get(it.level, P.text_dim)};"
                "font-size:13px; font-weight:800;"
            )
            h.addWidget(ic, 0, Qt.AlignTop)
            col = QVBoxLayout()
            col.setContentsMargins(0, 0, 0, 0)
            col.setSpacing(1)
            t = QLabel(it.title)
            t.setWordWrap(True)
            t.setStyleSheet("font-size:13px;")
            col.addWidget(t)
            if it.detail:
                d = QLabel(it.detail)
                d.setWordWrap(True)
                d.setObjectName("Faint")
                col.addWidget(d)
            h.addLayout(col, 1)
            box.addWidget(row)
        box.addStretch(1)
        scroll.setWidget(host)
        lay.addWidget(scroll, 1)

        note = QLabel(
            "体检能查：zip 是否损坏、level.dat 能否解析、地形文件是否齐全"
            "（基岩版查 leveldb 的 db/，Java 版查 region/ 的 .mca）、文件数是否为 0。\n"
            "体检查不出：游戏版本不兼容、行为包/模组缺失导致的世界异常 —— 这类问题只能进游戏看。"
        )
        note.setObjectName("Faint")
        note.setWordWrap(True)
        lay.addWidget(note)

        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.button(QDialogButtonBox.Close).setText("关闭")
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)


# ------------------------------------------------------------------ 导入存档
class ImportDialog(QDialog):
    """把 U 盘里的 zip 装进（可能是空的）存档目录。"""

    def __init__(self, zips: list[str], default_root: str, parent=None):
        super().__init__(parent)
        self.raw = [store.peek_world_zip(z) for z in zips]
        self.setWindowTitle("从 zip 导入存档")
        self.setMinimumSize(660, 460)
        self.resize(700, 520)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 22, 16)
        lay.setSpacing(10)

        title = QLabel("把这些存档装进游戏")
        title.setObjectName("WorldName")
        lay.addWidget(title)
        sub = QLabel(
            "支持网易客户端导出的包，也支持本工具导出的 zip。"
            "导入时会给每个世界生成客户端认得的目录名，世界名保留包里的那个。"
        )
        sub.setObjectName("Faint")
        sub.setWordWrap(True)
        lay.addWidget(sub)

        bad = [r for r in self.raw if r["error"] or not r["has_level"]]
        if bad:
            warn = QLabel(f"有 {len(bad)} 个文件不是有效的世界包，会被跳过。")
            warn.setStyleSheet(f"color:{P.amber}; font-size:12px;")
            lay.addWidget(warn)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        host = QWidget()
        box = QVBoxLayout(host)
        box.setContentsMargins(0, 2, 6, 2)
        box.setSpacing(8)
        ok_count = 0
        for r in self.raw:
            good = not r["error"] and r["has_level"]
            ok_count += 1 if good else 0
            row = QWidget()
            h = QHBoxLayout(row)
            h.setContentsMargins(0, 0, 0, 0)
            h.setSpacing(9)
            ic = QLabel("√" if good else "×")
            ic.setFixedWidth(14)
            ic.setAlignment(Qt.AlignTop | Qt.AlignHCenter)
            ic.setStyleSheet(
                f"color:{P.accent if good else P.red}; font-size:13px; font-weight:800;"
            )
            h.addWidget(ic, 0, Qt.AlignTop)
            col = QVBoxLayout()
            col.setContentsMargins(0, 0, 0, 0)
            col.setSpacing(1)
            name = QLabel(r["world_name"] or os.path.basename(r["path"]))
            name.setStyleSheet("font-size:13px;")
            col.addWidget(name)
            if good:
                shown = r["world_name"] or os.path.splitext(os.path.basename(r["path"]))[0]
                detail = (f"{r['files']} 个文件 · {store.human_size(r['bytes'])}"
                          f"　→　游戏里显示为「{shown}」")
            elif r["error"]:
                detail = r["error"]
            else:
                detail = "没有 level.dat，不是世界包（可能选错了文件）"
            d = QLabel(detail)
            d.setObjectName("Faint")
            d.setWordWrap(True)
            col.addWidget(d)
            h.addLayout(col, 1)
            box.addWidget(row)
        box.addStretch(1)
        scroll.setWidget(host)
        lay.addWidget(scroll, 1)

        row = QHBoxLayout()
        row.addWidget(QLabel("装到"))
        self.ed_root = QLineEdit(default_root)
        row.addWidget(self.ed_root, 1)
        b = QPushButton("浏览…")
        b.clicked.connect(self._pick)
        row.addWidget(b)
        lay.addLayout(row)

        self.lb_target = QLabel("")
        self.lb_target.setObjectName("Faint")
        self.lb_target.setWordWrap(True)
        lay.addWidget(self.lb_target)

        tip = QLabel("导入前请完全退出游戏。目录不存在会自动创建。")
        tip.setObjectName("Faint")
        lay.addWidget(tip)

        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.btn_ok = bb.button(QDialogButtonBox.Ok)
        self.btn_ok.setText(f"导入 {ok_count} 个世界")
        self.btn_ok.setObjectName("Primary")
        self.btn_ok.setEnabled(ok_count > 0)
        bb.button(QDialogButtonBox.Cancel).setText("取消")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

        self.ed_root.textChanged.connect(self._update_target)
        self._update_target()

    def _pick(self):
        d = QFileDialog.getExistingDirectory(self, "选择存档目录（minecraftWorlds 这一层）",
                                             self.ed_root.text())
        if d:
            self.ed_root.setText(os.path.normpath(d))

    def _update_target(self):
        root = self.ed_root.text().strip()
        exists = os.path.isdir(root)
        self.lb_target.setText(
            ("将创建目录：" if not exists else "目标目录：") + root
        )

    def target_root(self) -> str:
        return self.ed_root.text().strip()

    def items(self) -> list[dict]:
        return [r for r in self.raw if not r["error"] and r["has_level"]]


# ------------------------------------------------------------------ 导出到 U 盘
_BAD_CHARS = '\\/:*?"<>|'


def _safe_name(s: str, limit: int = 48) -> str:
    out = "".join("_" if c in _BAD_CHARS or ord(c) < 32 else c for c in (s or ""))
    out = out.strip(" .")
    return (out or "世界")[:limit]


class ExportRow(QFrame):
    """导出面板里的一份快照。整行可点，勾选框只管这一份。"""

    toggled = Signal(object, bool)

    def __init__(self, snap: store.Snapshot, parent=None):
        super().__init__(parent)
        self.snap = snap
        self.setObjectName("SnapRow")
        self.setFixedHeight(40)
        self.setCursor(Qt.PointingHandCursor)
        tip = (f"{snap.world_name} · {snap.time_text}\n"
               f"{snap.kind_label} · {snap.files} 个文件 · {store.human_size(snap.bytes_)}")
        if snap.note:
            tip += f"\n备注：{snap.note}"
        self.setToolTip(tip)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 4, 10, 4)
        lay.setSpacing(8)

        self.check = QCheckBox()
        self.check.setCursor(Qt.PointingHandCursor)
        self.check.toggled.connect(lambda on: self.toggled.emit(self.snap, on))
        lay.addWidget(self.check, 0, Qt.AlignVCenter)

        fg, bg = kind_style(snap.kind)
        chip = QLabel(snap.kind_label)
        chip.setStyleSheet(
            f"color:{fg}; background:{bg}; border-radius:7px; padding:1px 7px;"
            "font-size:10px; font-weight:600;"
        )
        lay.addWidget(chip, 0, Qt.AlignVCenter)

        t = QLabel(_rel_time(snap.time_text))
        t.setObjectName("SnapRowName")
        t.setFixedWidth(106)
        t.setToolTip(snap.time_text)
        lay.addWidget(t, 0, Qt.AlignVCenter)

        meta = QLabel(f"{store.human_size(snap.bytes_)} · {snap.files} 个")
        meta.setObjectName("SnapRowMeta")
        meta.setFixedWidth(108)
        lay.addWidget(meta, 0, Qt.AlignVCenter)

        note = QLabel()
        note.setObjectName("SnapRowMeta")
        full = snap.note or "—"
        note.setText(note.fontMetrics().elidedText(full, Qt.ElideRight, 220))
        note.setToolTip(snap.note or "")
        lay.addWidget(note, 1, Qt.AlignVCenter)

    def set_checked(self, on: bool):
        self.check.blockSignals(True)
        self.check.setChecked(bool(on))
        self.check.blockSignals(False)

    def is_checked(self) -> bool:
        return self.check.isChecked()

    def mousePressEvent(self, event):
        # 点行里任意空白处都能勾，不用非得命中那个小方块
        if event.button() == Qt.LeftButton:
            self.check.toggle()
        super().mousePressEvent(event)


class _TriCheck(QCheckBox):
    """组头用的三态框：半选只由代码设置，点一下就在全选 / 全不选之间切。

    Qt 默认三态是「未选 → 半选 → 全选」轮着转，点两下才回到空，很难用。
    """

    def nextCheckState(self):  # noqa: N802 (Qt 命名)
        if self.checkState() == Qt.Checked:
            self.setCheckState(Qt.Unchecked)
        else:
            self.setCheckState(Qt.Checked)


class _ExportHead(QFrame):
    """世界分组头：点一下整组收起/展开。"""

    collapse_req = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("WorldRow")
        self.setCursor(Qt.PointingHandCursor)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.collapse_req.emit()
        super().mousePressEvent(event)


class ExportWorldGroup(QWidget):
    """导出面板里的一个世界 = 一组可折叠的快照，组头能一键全选/全不选。"""

    changed = Signal()

    def __init__(self, name: str, snaps: list[store.Snapshot], parent=None):
        super().__init__(parent)
        self.name = name
        self.rows: list[ExportRow] = []
        self.expanded = True
        self._syncing = False

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(1)

        self.head = _ExportHead()
        self.head.collapse_req.connect(self.toggle)
        self.head.setToolTip("点一下收起 / 展开这个世界的快照；左边的勾选框是全选")
        hl = QHBoxLayout(self.head)
        hl.setContentsMargins(8, 5, 10, 5)
        hl.setSpacing(8)

        self.check = _TriCheck()
        self.check.setTristate(True)
        self.check.setCursor(Qt.PointingHandCursor)
        self.check.setToolTip("全选 / 全不选这个世界")
        self.check.stateChanged.connect(self._on_head_state)
        hl.addWidget(self.check, 0, Qt.AlignVCenter)

        self.arrow = QLabel("▾")
        self.arrow.setObjectName("LibArrow")
        self.arrow.setFixedWidth(12)
        hl.addWidget(self.arrow, 0, Qt.AlignVCenter)

        nm = QLabel(name)
        nm.setObjectName("WorldRowName")
        nm.setText(nm.fontMetrics().elidedText(name, Qt.ElideRight, 210))
        nm.setToolTip(name)
        hl.addWidget(nm, 0, Qt.AlignVCenter)

        self.lb_meta = QLabel("")
        self.lb_meta.setObjectName("WorldRowMeta")
        hl.addWidget(self.lb_meta, 0, Qt.AlignVCenter)
        hl.addStretch(1)
        lay.addWidget(self.head)

        self.body = QWidget()
        bl = QVBoxLayout(self.body)
        bl.setContentsMargins(28, 0, 4, 4)
        bl.setSpacing(1)
        for s in snaps:
            row = ExportRow(s)
            row.toggled.connect(self._on_row)
            bl.addWidget(row)
            self.rows.append(row)
        lay.addWidget(self.body)

        self.refresh()

    def toggle(self):
        self.expanded = not self.expanded
        self.body.setVisible(self.expanded)
        self.arrow.setText("▾" if self.expanded else "▸")
        self.changed.emit()

    def set_all(self, on: bool):
        self._syncing = True
        for r in self.rows:
            r.set_checked(on)
        self._syncing = False
        self.refresh()

    def checked(self) -> list[store.Snapshot]:
        return [r.snap for r in self.rows if r.is_checked()]

    def refresh(self):
        """按每行实际勾选情况回填组头（全选 / 半选 / 空）和组内合计。"""
        n = sum(1 for r in self.rows if r.is_checked())
        total = len(self.rows)
        got = sum(r.snap.bytes_ for r in self.rows if r.is_checked())
        state = (Qt.Checked if n == total and total
                 else Qt.Unchecked if n == 0 else Qt.PartiallyChecked)
        self.check.blockSignals(True)
        self.check.setCheckState(state)
        self.check.blockSignals(False)
        self.lb_meta.setText(
            f"已选 {n}/{total} · {store.human_size(got)}" if n else f"未选 · 共 {total} 份"
        )

    def _on_head_state(self, _state):
        if self._syncing:
            return
        want = self.check.checkState() == Qt.Checked
        self.set_all(want)
        self.changed.emit()

    def _on_row(self, _snap, _on):
        if self._syncing:
            return
        self.refresh()
        self.changed.emit()


class ExportDialog(QDialog):
    """挑快照（可逐份勾选）+ 选目标目录。

    进入时默认勾「每个世界最新一份」，然后随便加减 —— 顶部三个按钮是快捷方式，
    勾选框才是唯一的事实来源，plan() 只认勾上的。
    """

    def __init__(self, by_world: dict[str, list[store.Snapshot]], default_dest: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("导出存档到 U 盘")
        self.setMinimumWidth(700)
        self._folder = "方块云匣存档_" + datetime.now().strftime("%Y%m%d_%H%M")

        # 按世界名归组：换设备后目录名（uid）会变，名字不变；同名世界合并成一组
        buckets: dict[str, list[store.Snapshot]] = {}
        titles: dict[str, str] = {}
        seen: set[str] = set()
        for snaps in by_world.values():
            for s in snaps:
                if s.archive in seen:
                    continue
                seen.add(s.archive)
                nm = (s.world_name or s.uid or "未命名世界").strip() or "未命名世界"
                k = store.name_key(nm) or nm
                buckets.setdefault(k, []).append(s)
                titles.setdefault(k, nm)
        order = sorted(buckets, key=lambda k: max(s.stamp for s in buckets[k]), reverse=True)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 20, 22, 18)
        lay.setSpacing(10)

        t = QLabel("把这些世界打包带走")
        t.setObjectName("WorldName")
        lay.addWidget(t)
        sub = QLabel("导出的是普通 zip，解压出来就是一个完整世界，换电脑/换手机都不依赖这个工具。"
                     "下面可以逐个勾选要带走的快照。")
        sub.setObjectName("Faint")
        sub.setWordWrap(True)
        lay.addWidget(sub)

        # ---- 快捷选择
        q = QHBoxLayout()
        q.setSpacing(6)
        tip = QLabel("快捷选择")
        tip.setObjectName("Faint")
        q.addWidget(tip)
        for text, hint, fn in (
            ("每个世界最新一份", "每个世界只勾最新那一次备份（推荐）", self.select_latest),
            ("全部快照", "把仓库里所有快照都勾上", self.select_all),
            ("全不选", "清空勾选，自己一份份挑", self.select_none),
        ):
            b = QPushButton(text)
            b.setObjectName("Tiny")
            b.setCursor(Qt.PointingHandCursor)
            b.setToolTip(hint)
            b.clicked.connect(fn)
            q.addWidget(b)
        q.addStretch(1)
        self.lb_pick = QLabel("")
        self.lb_pick.setObjectName("Faint")
        q.addWidget(self.lb_pick)
        lay.addLayout(q)

        # ---- 快照列表（按世界分组）
        card = QFrame()
        card.setObjectName("Card")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(6, 6, 6, 6)
        cl.setSpacing(0)
        self.scroll = QScrollArea(card)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body = QWidget()
        self._body_lay = QVBoxLayout(body)
        self._body_lay.setContentsMargins(2, 2, 2, 2)
        self._body_lay.setSpacing(2)
        self._body_lay.addStretch(1)
        self.scroll.setWidget(body)
        cl.addWidget(self.scroll)
        lay.addWidget(card)

        self.groups: list[ExportWorldGroup] = []
        for k in order:
            g = ExportWorldGroup(titles[k], buckets[k])
            g.changed.connect(self._on_group_changed)
            self._body_lay.insertWidget(self._body_lay.count() - 1, g)
            self.groups.append(g)
        if not self.groups:
            empty = QLabel("仓库里还没有快照，先回主界面点「立即备份」")
            empty.setObjectName("Faint")
            empty.setAlignment(Qt.AlignCenter)
            self._body_lay.insertWidget(0, empty)
        self._fit_list()

        # ---- 打包方式 / 目标位置
        self.cb_prefix = QCheckBox("自带一层文件夹（推荐：解压后直接得到一个能用的世界文件夹）")
        self.cb_prefix.setChecked(True)
        self.cb_prefix.setToolTip(
            "勾上：zip 里是 <世界名_日期>/level.dat…，解压到 minecraftWorlds 就直接是一层世界目录。\n"
            "不勾：zip 里直接是 level.dat…，需要在外面自己建一层文件夹（打包更快）。"
        )
        self.cb_prefix.toggled.connect(self._update_stat)
        lay.addWidget(self.cb_prefix)

        row2 = QHBoxLayout()
        row2.addWidget(QLabel("到"))
        self.ed_dest = QLineEdit(default_dest)
        self.ed_dest.textChanged.connect(self._update_stat)
        row2.addWidget(self.ed_dest, 1)
        b = QPushButton("浏览…")
        b.clicked.connect(self._pick)
        row2.addWidget(b)
        lay.addLayout(row2)

        self.lb_target = QLabel("")
        self.lb_target.setObjectName("Faint")
        self.lb_target.setWordWrap(True)
        lay.addWidget(self.lb_target)

        self.lb_stat = QLabel("")
        lay.addWidget(self.lb_stat)

        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.btn_ok = bb.button(QDialogButtonBox.Ok)
        self.btn_ok.setText("开始导出")
        self.btn_ok.setObjectName("Primary")
        bb.button(QDialogButtonBox.Cancel).setText("取消")
        bb.accepted.connect(self._on_ok)
        bb.rejected.connect(self.reject)
        lay.addSpacing(2)
        lay.addWidget(bb)

        self.select_latest()      # 默认勾每个世界最新一份（此后一切以勾选为准）
        self._update_stat()

    def _fit_list(self):
        """列表高度跟着内容走：一份快照就矮一点，几十份封顶 340 出滚动条。"""
        total = sum(g.sizeHint().height() for g in self.groups) + 10
        self.scroll.setFixedHeight(max(120, min(340, total)))
        if self.isVisible():
            self.adjustSize()

    def _on_group_changed(self):
        self._fit_list()
        self._update_stat()

    def _pick(self):
        d = QFileDialog.getExistingDirectory(self, "选择导出到哪个文件夹", self.ed_dest.text())
        if d:
            self.ed_dest.setText(os.path.normpath(d))

    def target_dir(self) -> str:
        base = self.ed_dest.text().strip() or os.path.expanduser("~")
        return os.path.join(base, self._folder)

    # ---- 勾选
    def select_latest(self):
        for g in self.groups:
            newest = max(g.rows, key=lambda r: r.snap.stamp)
            g._syncing = True
            for r in g.rows:
                r.set_checked(r is newest)
            g._syncing = False
            g.refresh()
        self._update_stat()

    def select_all(self):
        for g in self.groups:
            g.set_all(True)
        self._update_stat()

    def select_none(self):
        for g in self.groups:
            g.set_all(False)
        self._update_stat()

    def selected_snaps(self) -> list[store.Snapshot]:
        out: list[store.Snapshot] = []
        for g in self.groups:
            out.extend(g.checked())
        return out

    def all_snaps(self) -> list[store.Snapshot]:
        return [r.snap for g in self.groups for r in g.rows]

    def plan(self) -> list[dict]:
        plan: list[dict] = []
        used: set[str] = set()
        for s in self.selected_snaps():
            stamp = s.stamp[:8] + "-" + s.stamp[9:13]
            name = _safe_name(s.world_name or s.uid)
            fn = f"{name}_{stamp}.zip"
            n = 2
            while fn.lower() in used:
                fn = f"{name}_{stamp}({n}).zip"
                n += 1
            used.add(fn.lower())
            try:
                zbytes = os.path.getsize(s.archive)
            except OSError:
                zbytes = s.bytes_
            item = {
                "src": s.archive,
                "dest_name": fn,
                "world": s.world_name,
                "time": s.time_text,
                "kind": s.kind_label,
                "files": s.files,
                "bytes": zbytes,        # zip 实际大小 = 要写到 U 盘的量
                "raw_bytes": s.bytes_,  # 解压后大小，仅供参考
                "note": s.note,
            }
            if getattr(self, "cb_prefix", None) is None or self.cb_prefix.isChecked():
                # 手机端/直接解压进存档目录都要求"一个文件夹里放 level.dat"。
                # 用去重后的文件名当文件夹名：同一世界同一分钟的两份快照
                # 否则会得到同一个文件夹名，解压到同一目录就互相覆盖了。
                item["folder"] = _safe_name(os.path.splitext(fn)[0], 40)
            plan.append(item)
        return plan

    def _update_stat(self):
        plan = self.plan()
        all_n = sum(len(g.rows) for g in self.groups)
        total = sum(p["bytes"] for p in plan)
        worlds = sum(1 for g in self.groups if g.checked())
        self.lb_target.setText("将创建：" + self.target_dir())
        self.lb_pick.setText(f"已勾选 {len(plan)} / {all_n} 份")
        if not all_n:
            msg, color = "仓库里还没有快照 —— 先回主界面点「立即备份」", P.red
        elif not plan:
            msg, color = "还没勾选任何快照 —— 点列表里任意一行，或用上面的快捷选择", P.red
        else:
            msg, color = (f"已选 {len(plan)} 份（共 {all_n} 份） · {worlds} 个世界 · "
                          f"{store.human_size(total)}"), P.accent
        self.lb_stat.setText(f"<span style='color:{color}'>{msg}</span>")
        if hasattr(self, "btn_ok"):     # 初始化早期（还没建按钮）会先跑一次
            self.btn_ok.setEnabled(bool(plan))
            self.btn_ok.setToolTip(
                "把这些快照打成 zip 放到目标目录" if plan else "先勾选至少一份快照"
            )

    def _on_ok(self):
        if not self.plan():
            QMessageBox.information(self, "还没选快照", "在列表里勾上要带走的快照，再点「开始导出」。")
            return
        self.accept()


# ------------------------------------------------------------------ 更新提示
class UpdateNotesDialog(QDialog):
    """更新装好之后，把这一版改了什么摆给用户看。

    只弹一次：主窗口读完 update_state.json 就删掉它，避免每次启动都蹦出来。
    """

    def __init__(self, version: str, notes: str, page: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle("更新完成 · 方块云匣")
        self.setMinimumWidth(600)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 22, 16)
        lay.setSpacing(10)

        head = QLabel(f"已更新到 v{version}")
        head.setObjectName("WorldName")
        lay.addWidget(head)
        sub = QLabel(f"当前版本 v{paths.APP_VERSION}。下面是这一版改了什么；存档、备份和设置都没动。")
        sub.setObjectName("Faint")
        sub.setWordWrap(True)
        lay.addWidget(sub)

        body = QPlainTextEdit()
        body.setReadOnly(True)
        body.setPlainText(notes or "（这一版没有附带更新说明）")
        body.setMinimumHeight(260)
        lay.addWidget(body, 1)
        self.body = body

        row = QHBoxLayout()
        if page:
            b_page = QPushButton("打开发布页")
            b_page.clicked.connect(lambda: _open_url(page))
            row.addWidget(b_page)
        row.addStretch(1)
        b_ok = QPushButton("知道了")
        b_ok.setObjectName("Primary")
        b_ok.clicked.connect(self.accept)
        row.addWidget(b_ok)
        lay.addLayout(row)

    def set_notes(self, md: str):
        """后台拉到 Release 正文后回填（手动覆盖安装场景先弹窗、后填内容）。"""
        from app import updater
        self.body.setPlainText(
            updater.notes_plain(md) or "（暂时拿不到更新说明，可到发布页看看）")


def _open_url(url: str) -> bool:
    try:
        import webbrowser
        return bool(webbrowser.open(url))
    except Exception:                                    # noqa: BLE001
        return False


# ------------------------------------------------------------------ 问题反馈
class FeedbackDialog(QDialog):
    """把问题写给作者看。

    没有后端、也不自动上传：它只负责把「你写的 + 程序版本/日志」整理好，
    再由你决定是打开网页提交、复制走，还是存成 zip 发出去。
    """

    def __init__(self, cfg: dict, worlds=None, log_path: str = "", parent=None,
                 prefill: str = ""):
        super().__init__(parent)
        self.cfg = cfg
        self.worlds = list(worlds or [])
        self.log_path = log_path or feedback.find_error_log()
        self._diag = feedback.collect(cfg, self.worlds, self.log_path)
        # 反馈地址：默认腾讯问卷；配置指向 github.com 时走 issue，其他按"打开表单"处理
        self._form_url = feedback.form_url(cfg)
        self._form = feedback.is_form_url(self._form_url)
        self.setWindowTitle("反馈问题 · 方块云匣")
        self.setMinimumWidth(640)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 22, 16)
        lay.setSpacing(10)

        title = QLabel("遇到了什么问题？")
        title.setObjectName("WorldName")
        lay.addWidget(title)
        sub = QLabel("写得具体一点更好定位：你做了什么 → 以为会怎样 → 实际怎样。\n"
                     "例如「点了恢复，进度条停在 0% 两分钟，最后报『存档正被占用』」。")
        sub.setObjectName("Faint")
        sub.setWordWrap(True)
        lay.addWidget(sub)

        self.ed_text = QPlainTextEdit()
        self.ed_text.setPlaceholderText("在这里描述……（Ctrl+Enter 直接打开提交页）")
        self.ed_text.setMinimumHeight(130)
        if prefill:
            # 崩溃时自动带上 traceback：用户不用抄，也抄不全
            self.ed_text.setPlainText(prefill[:3000])
        lay.addWidget(self.ed_text, 1)

        row = QHBoxLayout()
        self.cb_diag = QCheckBox("附带诊断信息（版本、系统、设置、错误日志）")
        self.cb_diag.setChecked(True)
        self.cb_diag.toggled.connect(self._sync_diag)
        row.addWidget(self.cb_diag)
        row.addStretch(1)
        self.btn_preview = QPushButton("看看要发什么")
        self.btn_preview.setObjectName("Tiny")
        self.btn_preview.setCheckable(True)
        self.btn_preview.toggled.connect(self._toggle_preview)
        row.addWidget(self.btn_preview)
        lay.addLayout(row)

        self.ed_diag = QPlainTextEdit()
        self.ed_diag.setReadOnly(True)
        self.ed_diag.setMinimumHeight(140)
        self.ed_diag.setMaximumHeight(210)
        self.ed_diag.setVisible(False)
        lay.addWidget(self.ed_diag)
        self._sync_diag()

        privacy = QLabel(
            "诊断信息里没有存档内容；路径中的用户名会替换成 <用户>。"
            + ("程序不上传任何东西 —— 点「打开反馈表并复制」只是打开浏览器、把内容放进剪贴板，"
               "提交由你在表单里完成。" if self._form else
               "程序不上传任何东西 —— 你点「打开网页提交」后，还要在浏览器里点一下提交，才会真正发出去。"))
        privacy.setObjectName("Faint")
        privacy.setWordWrap(True)
        lay.addWidget(privacy)

        self._contact = feedback.contact_line(self.cfg)
        if self._contact:
            lb_contact = QLabel(f"也可以直接发给作者：{self._contact}")
            lb_contact.setWordWrap(True)
            lb_contact.setStyleSheet(f"color:{P.accent}; font-size:12px; font-weight:600;")
            lay.addWidget(lb_contact)

        btns = QHBoxLayout()
        self.btn_web = QPushButton("打开反馈表并复制" if self._form else "打开网页提交")
        self.btn_web.setObjectName("Primary")
        self.btn_web.setToolTip(
            "打开问卷/收集表，并自动复制填写的内容（粘贴到表单里即可）" if self._form
            else "打开预填好的 GitHub 反馈页；没有 GitHub 账号就用「复制反馈内容」发给作者")
        self.btn_web.clicked.connect(self._open_web)
        btns.addWidget(self.btn_web)
        self.btn_copy = QPushButton("复制反馈内容")
        self.btn_copy.setToolTip("把描述和诊断信息一起复制走，粘到 QQ / 邮箱 / 问卷里"
                                 + (f"（可以先发到 {self._contact}）" if self._contact else ""))
        self.btn_copy.clicked.connect(self._copy_all)
        btns.addWidget(self.btn_copy)
        self.btn_bundle = QPushButton("保存诊断包…")
        self.btn_bundle.setToolTip("存成 zip（含描述、诊断信息和 error.log），方便当附件发")
        self.btn_bundle.clicked.connect(self._save_bundle)
        btns.addWidget(self.btn_bundle)
        btns.addStretch(1)
        b_close = QPushButton("关闭")
        b_close.clicked.connect(self.reject)
        btns.addWidget(b_close)
        lay.addLayout(btns)

        self.finished.connect(lambda _r: hide_combo_popups(self))

    # ---- 内容
    def _sync_diag(self):
        self.ed_diag.setPlainText(self._diag if self.cb_diag.isChecked() else "（已关闭附带诊断信息）")

    def _toggle_preview(self, on: bool):
        self.ed_diag.setVisible(bool(on))
        if on:
            self._sync_diag()

    def _body(self) -> str:
        diag = self._diag if self.cb_diag.isChecked() else ""
        return feedback.build_body(self.ed_text.toPlainText(), diag)

    def _plain(self) -> str:
        diag = self._diag if self.cb_diag.isChecked() else ""
        return feedback.build_plain(self.ed_text.toPlainText(), diag)

    def _title(self) -> str:
        return feedback.default_title(self.ed_text.toPlainText())

    def _require_text(self) -> bool:
        if self.ed_text.toPlainText().strip():
            return True
        QMessageBox.information(self, "还差一句", "先用一句话说说你遇到的情况，再发出去。")
        self.ed_text.setFocus()
        return False

    # ---- 三个出口
    def _open_web(self):
        if not self._require_text():
            return
        if self._form:
            self._open_form()
            return
        title, body = self._title(), self._body()
        base = str(self.cfg.get("feedback_url") or "")
        # URL 太长有些浏览器会拒；这种情况把完整正文放剪贴板，网页只留一句提示
        long_body = len(body) > feedback.MAX_URL_BODY
        if long_body:
            QApplication.clipboard().setText(f"{title}\n\n{body}")
            body = "（反馈内容较长，已复制到剪贴板，请在下方按 Ctrl+V 粘贴）\n"
        url = feedback.issue_url(title, body, base)
        opened = self._browse(url)
        if not opened:
            QApplication.clipboard().setText(f"{title}\n\n{self._body()}")
            QMessageBox.information(
                self, "浏览器没打开",
                "内容已经复制到剪贴板。\n\n"
                f"手动打开这个地址，把内容粘进去发给作者：\n{base or feedback.GITHUB_NEW_ISSUE}",
            )
            return
        extra = "完整内容已复制，页面打开后按 Ctrl+V 粘贴。" if long_body else ""
        QMessageBox.information(
            self, "已在浏览器打开",
            "在打开的页面里确认内容，点「Submit new issue」才会真正发到我这里。\n" + extra,
        )

    def _open_form(self):
        """外部表单（问卷/收集表）：先把内容复制好，再打开页面，用户粘贴即可。"""
        text = self._plain()
        QApplication.clipboard().setText(text)
        opened = self._browse(self._form_url)
        if not opened:
            QMessageBox.information(
                self, "浏览器没打开",
                "内容已经复制到剪贴板。\n\n"
                f"手动打开这个地址，粘贴进去提交即可：\n{self._form_url}",
            )
            return
        QMessageBox.information(
            self, "表单已打开，内容已复制",
            "把复制的内容粘贴到表单的问题描述里（Ctrl+V），再点提交。\n\n"
            "诊断信息和联系方式都在里面了，不用另发。",
        )

    def _browse(self, url: str) -> bool:
        try:
            import webbrowser
            return bool(webbrowser.open(url))
        except Exception:                                # noqa: BLE001
            return False

    def _copy_all(self):
        if not self._require_text():
            return
        QApplication.clipboard().setText(f"{self._title()}\n\n{self._plain()}")
        self.btn_copy.setText("已复制 ✓")
        QTimer.singleShot(1800, lambda: self.btn_copy.setText("复制反馈内容"))

    def _save_bundle(self):
        if not self._require_text():
            return
        default = os.path.join(feedback.desktop_dir(), feedback.bundle_name())
        path, _f = QFileDialog.getSaveFileName(self, "保存反馈包", default, "Zip 压缩包 (*.zip)")
        if not path:
            return
        if not path.lower().endswith(".zip"):
            path += ".zip"
        try:
            feedback.write_bundle(path, self.ed_text.toPlainText(),
                                  self._diag if self.cb_diag.isChecked() else "（未附带诊断信息）",
                                  self.log_path, contact=self._contact)
        except OSError as exc:
            QMessageBox.warning(self, "保存失败", f"{exc}\n\n换个位置（比如桌面）再试。")
            return
        box = QMessageBox(self)
        box.setWindowTitle("已保存")
        box.setText("反馈包已经存好，可以直接发给作者。")
        box.setInformativeText(path)
        b_open = box.addButton("打开所在文件夹", QMessageBox.ActionRole)
        box.addButton("好", QMessageBox.AcceptRole)
        box.exec()
        if box.clickedButton() is b_open:
            self._reveal(path)

    def _reveal(self, path: str):
        try:
            import subprocess
            subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
        except OSError:
            pass

    def keyPressEvent(self, event):
        if (event.key() in (Qt.Key_Return, Qt.Key_Enter)
                and event.modifiers() & Qt.ControlModifier):
            self._open_web()
            return
        super().keyPressEvent(event)


# ------------------------------------------------------------------ 设置
class SettingsDialog(QDialog):
    def __init__(self, cfg: dict, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.cleanup_now = False    # 「现在清理一次」按下后，由主窗口在关面板后执行
        self.setWindowTitle("设置 · 方块云匣")
        self.setMinimumWidth(560)
        # 设置项越来越多（多了「定时清理」一段），小屏 768 高会放不下 →
        # 正文放进滚动区，底部「退出/保存」永远钉在最下面
        outer = QVBoxLayout(self)
        outer.setContentsMargins(22, 20, 22, 18)
        outer.setSpacing(10)
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(0, 0, 6, 0)
        lay.setSpacing(14)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)
        avail = QApplication.primaryScreen().availableGeometry().height() if QApplication.primaryScreen() else 800
        self.setMaximumHeight(max(560, avail - 40))

        def section(text):
            lb = QLabel(text)
            lb.setObjectName("SectionTitle")
            lay.addWidget(lb)

        section("备份仓库（放云盘同步目录就能多重备份）")
        row = QHBoxLayout()
        self.ed_repo = QLineEdit(cfg["repo"])
        row.addWidget(self.ed_repo, 1)
        b = QPushButton("浏览…")
        b.clicked.connect(self._pick_repo)
        row.addWidget(b)
        lay.addLayout(row)
        quick: list[tuple[str, str, str]] = [
            (label, target, "云同步目录，换电脑也能看到历史")
            for label, target in paths.cloud_repo_candidates()
        ]
        for d in drives.removable_drives():
            quick.append((
                f"U 盘 {d.letter}",
                os.path.join(d.root, "方块云匣存档"),
                f"{d.kind_label} · {d.fstype or '未知格式'} · 剩余 {store.human_size(d.free)}"
                "（拔盘时程序会自动暂停备份）",
            ))
        if quick:
            crow = QHBoxLayout()
            crow.setSpacing(6)
            tip = QLabel("一键放到：")
            tip.setObjectName("Faint")
            crow.addWidget(tip)
            for label, target, tip_text in quick:
                btn = QPushButton(label)
                btn.setObjectName("Tiny")
                btn.setCursor(Qt.PointingHandCursor)
                btn.setToolTip(f"{target}\n{tip_text}")
                btn.clicked.connect(lambda _=False, t=target: self.ed_repo.setText(t))
                crow.addWidget(btn)
            crow.addStretch(1)
            lay.addLayout(crow)

        section("自动备份")
        self.cb_auto = QCheckBox("定时自动备份")
        self.cb_auto.setChecked(cfg["auto_enabled"])
        lay.addWidget(self.cb_auto)

        r2 = QHBoxLayout()
        r2.addWidget(QLabel("每隔"))
        self.sp_interval = QSpinBox()
        self.sp_interval.setRange(1, 720)
        self.sp_interval.setValue(cfg["auto_interval_min"])
        self.sp_interval.setSuffix(" 分钟")
        self.sp_interval.setFixedWidth(110)
        self.sp_interval.setFixedHeight(SPIN_H)   # 与样式表里的按钮高度配对
        r2.addWidget(self.sp_interval)
        r2.addStretch(1)
        lay.addLayout(r2)

        self.cb_exit = QCheckBox("游戏退出后自动备份一次（检测到游戏进程结束）")
        self.cb_exit.setChecked(cfg["backup_on_exit"])
        lay.addWidget(self.cb_exit)
        self.cb_changed = QCheckBox("只在存档有变化时备份（避免重复占空间）")
        self.cb_changed.setChecked(cfg["only_if_changed"])
        lay.addWidget(self.cb_changed)

        self._auto_worlds = list(cfg.get("auto_worlds") or [])
        self._auto_names = list(cfg.get("auto_world_names") or [])
        self._auto_repicked = False          # 用户在面板里重新选过才改写名字列表
        self._auto_pool = list(getattr(self.parent(), "all_worlds", None) or [])
        _picked, self._auto_amb = store.auto_matches(self._auto_pool, self._auto_worlds,
                                                     self._auto_names)
        _n_show = len(_picked) if self._auto_pool else len(self._auto_worlds)
        r4 = QHBoxLayout()
        r4.addWidget(QLabel("自动备份哪些世界"))
        b_pick = QPushButton("选择世界…")
        b_pick.setObjectName("Tiny")
        b_pick.clicked.connect(self._pick_auto_worlds)
        r4.addWidget(b_pick)
        self.lb_auto_n = QLabel(f"已选 {_n_show} 个")
        self.lb_auto_n.setObjectName("Faint")
        r4.addWidget(self.lb_auto_n)
        r4.addStretch(1)
        lay.addLayout(r4)
        tip2 = QLabel("没勾的世界只在手动点「立即备份」时才存（也可以回主界面勾右边的「自动备份」）。"
                      "选择会连同世界名一起记住 —— 换设备 / 重装后世界目录名会变，只要名字没改就还能认回来。")
        tip2.setObjectName("Faint")
        tip2.setWordWrap(True)
        lay.addWidget(tip2)

        section("定时清理（只删最老的自动存档）")
        self.cb_cleanup = QCheckBox("定时清理旧的自动存档")
        self.cb_cleanup.setChecked(bool(cfg.get("cleanup_enabled", True)))
        lay.addWidget(self.cb_cleanup)

        r5 = QHBoxLayout()
        r5.addWidget(QLabel("每"))
        self.sp_cleanup_h = QSpinBox()
        self.sp_cleanup_h.setRange(1, 720)
        self.sp_cleanup_h.setValue(int(cfg.get("cleanup_interval_h") or 24))
        self.sp_cleanup_h.setSuffix(" 小时清理一次")
        self.sp_cleanup_h.setFixedWidth(160)
        self.sp_cleanup_h.setFixedHeight(SPIN_H)
        r5.addWidget(self.sp_cleanup_h)
        r5.addStretch(1)
        lay.addLayout(r5)

        # 份数和"按天保底"拆两行：三个步进框挤一行会把设置窗口撑宽，右边被裁掉
        r5b = QHBoxLayout()
        r5b.addWidget(QLabel("每世界最多留"))
        self.sp_keep = QSpinBox()
        self.sp_keep.setRange(1, 200)
        self.sp_keep.setValue(cfg["keep_auto"])
        self.sp_keep.setSuffix(" 份自动存档")
        self.sp_keep.setFixedWidth(150)
        self.sp_keep.setFixedHeight(SPIN_H)
        r5b.addWidget(self.sp_keep)
        r5b.addSpacing(10)
        r5b.addWidget(QLabel("并保留"))
        self.sp_keep_days = QSpinBox()
        self.sp_keep_days.setRange(0, 365)
        self.sp_keep_days.setValue(int(cfg.get("keep_days") or 0))
        self.sp_keep_days.setSuffix(" 天内每天 1 份")
        self.sp_keep_days.setFixedWidth(170)
        self.sp_keep_days.setFixedHeight(SPIN_H)
        r5b.addWidget(self.sp_keep_days)
        r5b.addStretch(1)
        lay.addLayout(r5b)

        r6 = QHBoxLayout()
        self.btn_cleanup_now = QPushButton("现在清理一次")
        self.btn_cleanup_now.setObjectName("Tiny")
        self.btn_cleanup_now.setToolTip("按上面的份数立刻清一遍，结果在状态栏显示")
        self.btn_cleanup_now.clicked.connect(self._cleanup_now_clicked)
        r6.addWidget(self.btn_cleanup_now)
        last_clean = cfg.get("cleanup_last_at") or ""
        if last_clean:
            try:
                last_txt = datetime.fromisoformat(last_clean).strftime("%m-%d %H:%M")
            except ValueError:
                last_txt = last_clean
        else:
            every = int(cfg.get("cleanup_interval_h") or 24)
            last_txt = f"还没清理过（满 {every} 小时后自动清第一次，也可以点左边按钮）"
        lb_last = QLabel(f"上次清理：{last_txt}")
        lb_last.setObjectName("Faint")
        r6.addWidget(lb_last)
        r6.addStretch(1)
        lay.addLayout(r6)

        tip3 = QLabel("只删最老的自动 / 退出 / 启动快照；手动备份和「恢复前」快照永远不动，"
                      "每个世界至少留 1 份（删掉的进回收站，能捞回来）。\n"
                      "只按份数留的话，历史长度 = 份数 × 间隔（10 分钟一拍、留 8 份只有 80 分钟）。"
                      "「每天 1 份」是给远处兜底的：哪怕份数用完，半个月内每一天都还留得一份。"
                      "填 0 关闭。")
        tip3.setObjectName("Faint")
        tip3.setWordWrap(True)
        lay.addWidget(tip3)

        section("压缩")
        r3 = QHBoxLayout()
        r3.addWidget(QLabel("压缩级别"))
        self.cb_level = QComboBox()
        self.cb_level.addItems(["不压缩（最快）", "快速（推荐）", "标准（更小）"])
        self.cb_level.setCurrentIndex({0: 0, 1: 1, 6: 2}.get(cfg["compress_level"], 1))
        r3.addWidget(self.cb_level, 1)
        lay.addLayout(r3)

        section("游戏进程名（用于判断游戏是否在运行）")
        self.ed_proc = QLineEdit(", ".join(cfg["process_names"]))
        self.ed_proc.setCursorPosition(0)   # 从左边显示，别一进来就看到尾巴
        lay.addWidget(self.ed_proc)
        tip = QLabel("默认已包含网易版 Minecraft.Windows.exe 和 Java 版 javaw.exe，一般不用改。"
                     "多个用英文逗号分隔。注意：任何叫 javaw.exe 的程序都会被当成游戏在运行。")
        tip.setObjectName("Faint")
        tip.setWordWrap(True)
        lay.addWidget(tip)

        section("更新")
        ur = QHBoxLayout()
        self.lb_version = QLabel(f"当前版本 v{paths.APP_VERSION}")
        ur.addWidget(self.lb_version)
        self.btn_check_update = QPushButton("检查更新")
        self.btn_check_update.setToolTip("连一次 GitHub 看有没有新版本；查不到不影响使用")
        self.btn_check_update.clicked.connect(self._check_update_clicked)
        ur.addWidget(self.btn_check_update)
        ur.addStretch(1)
        lay.addLayout(ur)
        self.cb_auto_update = QCheckBox("每天自动检查一次新版本")
        self.cb_auto_update.setChecked(bool(cfg.get("auto_update", True)))
        lay.addWidget(self.cb_auto_update)
        up_tip = QLabel("只访问 GitHub 查版本号，不上传任何东西；查到新版会先问你，再下载安装。\n"
                        "安装版：自动下载、静默装好，程序关闭一次，重新打开就是新版。\n"
                        "免安装版（zip）：不支持自动更新，会提示你去发布页下载。")
        up_tip.setObjectName("Faint")
        up_tip.setWordWrap(True)
        lay.addWidget(up_tip)

        section("反馈")
        fr = QHBoxLayout()
        self.btn_feedback = QPushButton("反馈问题…")
        self.btn_feedback.setToolTip("把遇到的问题和诊断信息整理好，由你决定发不发")
        self.btn_feedback.clicked.connect(self._open_feedback)
        fr.addWidget(self.btn_feedback)
        fr.addWidget(QLabel("程序不会自动上传；内容先给你过目，再自己发。"))
        fr.addStretch(1)
        lay.addLayout(fr)

        # 版本信息：判断"看到的是不是旧窗口"用
        try:
            build = datetime.fromtimestamp(os.path.getmtime(__file__)).strftime("%Y-%m-%d %H:%M")
        except OSError:
            build = "未知"
        app_dir = paths.app_dir()
        norm = os.path.normpath(app_dir)
        parts = norm.split(os.sep)
        # 长路径会把设置面板撑宽、右边被裁；只留最后两级，完整路径放 tooltip
        shown = os.path.join("…", *parts[-2:]) if len(parts) > 3 else norm
        ver = QLabel(f"界面版本 {build}　·　程序目录 {shown}")
        ver.setObjectName("Faint")
        ver.setWordWrap(True)
        ver.setToolTip(f"程序目录：{app_dir}\n"
                       "如果界面和说明不一致，多半是还开着旧版本窗口：右键托盘图标退出，再重新打开。")
        lay.addWidget(ver)

        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("保存")
        bb.button(QDialogButtonBox.Ok).setObjectName("Primary")
        bb.button(QDialogButtonBox.Cancel).setText("取消")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        self.finished.connect(lambda _r: hide_combo_popups(self))
        outer.addSpacing(4)

        # 托盘图标被 Windows 收进溢出区（或干脆没显示）时，这是唯一看得见的退出口
        row = QHBoxLayout()
        self.btn_quit = QPushButton("退出程序")
        self.btn_quit.setObjectName("Ghost")
        self.btn_quit.setStyleSheet(f"color:{P.red};")
        self.btn_quit.setToolTip("不通过托盘图标退出（找不到托盘图标时用这个）")
        self.btn_quit.clicked.connect(self._quit_app)
        row.addWidget(self.btn_quit)
        row.addStretch(1)
        row.addWidget(bb)
        outer.addLayout(row)

        # 按内容撑开：屏幕装得下就整块显示，装不下就滑动（正文在 scroll 里）
        need = body.sizeHint().height() + 86
        self.resize(620, min(self.maximumHeight(), max(520, need)))

    def _quit_app(self):
        r = QMessageBox.question(
            self, "退出程序",
            "现在退出「方块云匣」？\n\n"
            "退出后就不再定时备份，游戏退出时也不会自动存档。\n"
            "（托盘图标还在的话，右键它 →「退出」是一样的）",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if r != QMessageBox.Yes:
            return
        w = self.parent()
        self.reject()
        if hasattr(w, "_quit_app"):
            QTimer.singleShot(0, w._quit_app)

    def _pick_repo(self):
        d = QFileDialog.getExistingDirectory(self, "选择备份仓库目录", self.ed_repo.text())
        if d:
            self.ed_repo.setText(os.path.normpath(d))

    def _pick_auto_worlds(self):
        worlds = self._auto_pool or getattr(self.parent(), "all_worlds", None)
        if not worlds:
            worlds = store.scan_worlds([p for _l, p in paths.detect_save_roots()])
        self._auto_pool = list(worlds)
        picked, amb = store.auto_matches(worlds, self._auto_worlds, self._auto_names)
        sel = {w.uid for w in picked}
        fixed = {str(u) for u in self._auto_worlds}
        name_only = {w.uid for w in picked if w.uid not in fixed}
        dlg = AutoWorldsDialog(worlds, sel, self, ambiguous=amb, name_only=name_only)
        if dlg.exec() == QDialog.Accepted:
            self._auto_worlds = dlg.picked()
            hit, self._auto_amb = store.auto_matches(worlds, self._auto_worlds, [])
            # 保存时把「新设备的世界名 → 新 uid」写实：老 uid 可以退休了，
            # 名字留着，下次再换设备还能认。
            self._auto_names = sorted({" ".join(w.name.split()) for w in hit if w.name})
            self._auto_repicked = True
            self.lb_auto_n.setText(f"已选 {len(hit)} 个")

    def _open_feedback(self):
        """从设置里报问题：用当前这份配置（不是面板里没保存的改法）做诊断。"""
        parent = self.parent()
        worlds = getattr(parent, "all_worlds", None) or []
        FeedbackDialog(self.cfg, worlds, parent=self).exec()

    def _check_update_clicked(self):
        """先把勾选落盘，关掉设置面板再查更新。

        设置是应用级模态窗口，在线程里弹的提示框会被压在它下面，用户以为卡住；
        先关面板（等于保存）再查，提示框就落在主窗口前面。
        """
        self.cfg["auto_update"] = self.cb_auto_update.isChecked()
        try:
            cfgmod.save(self.cfg)
        except OSError:
            pass
        parent = self.parent()
        self.accept()
        if hasattr(parent, "_check_updates"):
            QTimer.singleShot(0, lambda: parent._check_updates(manual=True))

    def _cleanup_now_clicked(self):
        """「现在清理一次」：先把设置存下来（份数可能改了），关掉面板后立刻执行。"""
        self.cleanup_now = True
        self.accept()

    def result_cfg(self) -> dict:
        c = dict(self.cfg)
        c["repo"] = self.ed_repo.text().strip() or self.cfg["repo"]
        c["auto_enabled"] = self.cb_auto.isChecked()
        c["auto_interval_min"] = self.sp_interval.value()
        c["keep_auto"] = self.sp_keep.value()
        c["keep_days"] = self.sp_keep_days.value()
        c["cleanup_enabled"] = self.cb_cleanup.isChecked()
        c["cleanup_interval_h"] = self.sp_cleanup_h.value()
        c["backup_on_exit"] = self.cb_exit.isChecked()
        c["only_if_changed"] = self.cb_changed.isChecked()
        c["compress_level"] = [0, 1, 6][self.cb_level.currentIndex()]
        c["auto_worlds"] = list(self._auto_worlds)
        if self._auto_repicked:
            c["auto_world_names"] = list(self._auto_names)
        names = [n.strip() for n in self.ed_proc.text().replace("，", ",").split(",")]
        c["process_names"] = [n for n in names if n] or list(proc.DEFAULT_PROCESS_NAMES)
        c["auto_update"] = self.cb_auto_update.isChecked()
        return c


# ------------------------------------------------------------------ 主窗口
class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.cfg = cfgmod.load()
        # 第一次启动：默认锁定"游戏真正读取的那个目录"，避免 PE/PC 两个目录
        # 混在一起显示同名世界（用户分不清哪个能进游戏）
        if not self.cfg.get("save_roots"):
            root = paths.preferred_save_root()
            if root:
                self.cfg["save_roots"] = [root]
                try:
                    cfgmod.save(self.cfg)   # 解压到只读目录（如 Program Files）时不能因此打不开
                except OSError:
                    pass
        self.worlds: list[store.WorldInfo] = []
        self.all_worlds: list[store.WorldInfo] = []
        self.lib_entries: dict[str, store.BackupEntry] = {}
        self.flat_snaps: list[store.Snapshot] = []
        self.selected_snap = None
        self.manage_mode = False
        self.checked_snaps: set[tuple[str, str]] = set()
        self.view_mode = "save"
        self.orphans: list[store.WorldInfo] = []
        self.current: store.WorldInfo | None = None
        self.snap_index: dict[str, list[store.Snapshot]] = {}
        self._rows: list[WorldRow] = []
        self.lib_groups: dict[str, LibGroup] = {}    # 备份库：一个世界一个文件夹
        self.snap_rows: list[SnapRow] = []           # 备份库：所有快照行（折叠的也算）
        self.lib_open: dict[str, bool] = {}          # 记住每个文件夹是展开还是收起
        self._queue: list[dict] = []
        self._worker = None
        self._really_quit = False
        self._tray_hinted = False
        self._game_was_running = False
        self._last_progress = 0
        self._busy_label = ""
        self._active_kind = ""
        self._cleanup_manual = False
        self._last_restore_target = ""
        self._last_restore_new = False
        self._last_copy_name = ""

        self.repo_ok = self._ensure_repo_dir()
        if self.repo_ok:
            try:
                store.consolidate_repo(self.cfg["repo"])   # 幂等：整理历史遗留目录名
            except OSError:
                pass
        try:
            cfgmod.save(self.cfg)  # 首次启动就把仓库位置落盘，下次不用重猜
        except OSError:
            pass
        self.setWindowTitle(f"{paths.APP_NAME} · {paths.APP_SUB}")
        self.setMinimumSize(1000, 620)
        w = self.cfg["window"]
        self.resize(int(w.get("w", 1180)), int(w.get("h", 740)))
        icon_path = os.path.join(paths.app_dir(), "app_icon.ico")
        if os.path.isfile(icon_path):
            self.setWindowIcon(QIcon(icon_path))
        else:
            self.setWindowIcon(make_icon(128))

        self._build_ui()
        self._build_tray()
        self._refresh_worlds(keep_selection=True)

        self.auto_timer = QTimer(self)
        self.auto_timer.timeout.connect(self._on_auto_tick)
        self._apply_auto_timer()

        # 定时清理：每分钟看一眼是否到点了（真正的清理在后台线程里做）
        self.cleanup_timer = QTimer(self)
        self.cleanup_timer.timeout.connect(self._on_cleanup_tick)
        self.cleanup_timer.start(60 * 1000)

        self.proc_timer = QTimer(self)
        self.proc_timer.timeout.connect(self._watch_game)
        self.proc_timer.start(12000)

        self.status_timer = QTimer(self)
        self.status_timer.timeout.connect(self._refresh_status)
        self.status_timer.start(5000)

        # 孤儿弹层清理：Qt 的菜单 / 下拉偶尔会在父窗口销毁途中「脱管」，留下一个
        # 空白的置顶窗口浮在界面上、还把鼠标点击吃掉（见 项目交接 第十七节）。
        self.tip_guard = popup_guard.TipWatchdog()
        self.popup_timer = QTimer(self)
        self.popup_timer.timeout.connect(self._sweep_popups)
        self.popup_timer.start(3000)

        # 自动更新：查版本 → 问用户 → 下载校验 → 静默装；下次启动弹"更新完成"
        self._update_worker = None
        self._update_dl = None
        self._update_dlg = None
        self._update_info = None
        self._update_cancelled = False
        QTimer.singleShot(1500, self._maybe_show_update_done)
        QTimer.singleShot(8000, self._maybe_auto_check_update)

        self._refresh_status()

    # ------------------------------------------------------------ 孤儿弹层
    def _sweep_popups(self):
        """清掉脱管的弹层窗口 + 收掉卡住的提示框。宁可多看一眼，也别留死区。"""
        try:
            owned = popup_guard.owned_windows()
        except Exception:
            return
        try:
            popup_guard.sweep(self._log_popup, owned)
        except Exception:
            pass
        try:
            # Qt 已经把它标记为隐藏、系统却还显示着的弹层（淡出动画被打断）
            popup_guard.hide_desynced(self._log_popup)
        except Exception:
            pass
        try:
            self.tip_guard.tick(owned=owned)
        except Exception:
            pass

    def _log_popup(self, text: str):
        """记一行操作日志（不弹窗，用户不需要知道这种细节）。

        单独写 activity.log：以前混进 error.log，结果反馈功能把「删除世界」这类
        流水账当成报错一起贴出去，几十行全是噪音。
        """
        try:
            path = os.path.join(paths.app_dir(), "activity.log")
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"\n[{datetime.now():%Y-%m-%d %H:%M:%S}] {text}\n")
        except OSError:
            pass

    # ------------------------------------------------------------ 仓库可用性
    def _ensure_repo_dir(self) -> bool:
        """仓库可能在一支没插上的 U 盘上 —— 这种情况下不能崩，要能降级运行。"""
        repo = self.cfg["repo"]
        if drives.available(repo):
            return True
        if drives.drive_root(repo) and not os.path.isdir(drives.drive_root(repo)):
            return False
        try:
            os.makedirs(repo, exist_ok=True)
            return True
        except OSError:
            return False

    def _check_repo(self) -> bool:
        before = self.repo_ok
        self.repo_ok = self._ensure_repo_dir()
        if hasattr(self, "banner"):
            self.banner.setVisible(not self.repo_ok)
            if not self.repo_ok:
                self.lb_banner.setText(
                    f"备份仓库当前不可用：{self._short(self.cfg['repo'], 50)}"
                    "（U 盘没插上？插好后会自动恢复）"
                )
                self.lb_banner.setToolTip(self.cfg["repo"])
        if hasattr(self, "btn_backup_all"):
            self.btn_backup_all.setEnabled(self.repo_ok)
            self.btn_export.setEnabled(self.repo_ok)
            if self.current is not None:
                self.btn_backup.setEnabled(
                    self.repo_ok and bool(self.current.path) and not self.current.empty
                )
        if not before and self.repo_ok:
            QTimer.singleShot(60, lambda: self._refresh_worlds(keep_selection=True))
        return self.repo_ok

    # ------------------------------------------------------------ 构建界面
    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # 顶栏
        header = QFrame()
        header.setObjectName("Header")
        header.setFixedHeight(74)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(20, 12, 20, 12)
        hl.setSpacing(12)

        logo = QLabel("匣")
        logo.setAlignment(Qt.AlignCenter)
        logo.setFixedSize(40, 40)
        logo.setStyleSheet(
            f"background:{P.accent}; color:{P.on_accent}; border-radius:12px;"
            "font-size:19px; font-weight:800;"
        )
        hl.addWidget(logo)

        tcol = QVBoxLayout()
        tcol.setSpacing(1)
        title = QLabel(paths.APP_NAME)
        title.setObjectName("BrandTitle")
        sub = QLabel(f"{paths.APP_SUB} · 本地多版本快照，存档永不丢")
        sub.setObjectName("BrandSub")
        tcol.addWidget(title)
        tcol.addWidget(sub)
        hl.addLayout(tcol)
        hl.addStretch(1)

        self.lb_repo = QLabel()
        self.lb_repo.setObjectName("Faint")
        self.lb_repo.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.lb_repo.setMaximumWidth(320)
        hl.addWidget(self.lb_repo)

        b_open = QPushButton("打开仓库")
        b_open.setObjectName("Ghost")
        b_open.clicked.connect(self._open_repo)
        hl.addWidget(b_open)

        self.btn_export = QPushButton("导出到 U 盘")
        self.btn_export.setObjectName("Ghost")
        self.btn_export.setToolTip("把所有世界的存档复制到 U 盘或任意文件夹，不带工具也能恢复")
        self.btn_export.clicked.connect(self._export_all)
        hl.addWidget(self.btn_export)

        self.btn_theme = QPushButton()
        self.btn_theme.setObjectName("Ghost")
        self.btn_theme.setCursor(Qt.PointingHandCursor)
        self.btn_theme.clicked.connect(self._toggle_theme)
        self._sync_theme_button()
        hl.addWidget(self.btn_theme)

        b_set = QPushButton("设置")
        b_set.setObjectName("Ghost")
        b_set.clicked.connect(self._open_settings)
        hl.addWidget(b_set)
        root.addWidget(header)

        # 仓库不可用时的提示条（U 盘没插）
        self.banner = QFrame()
        self.banner.setObjectName("Banner")
        self.banner.setFixedHeight(40)
        bl2 = QHBoxLayout(self.banner)
        bl2.setContentsMargins(18, 0, 14, 0)
        bl2.setSpacing(10)
        warn = QLabel("!")
        warn.setAlignment(Qt.AlignCenter)
        warn.setFixedSize(18, 18)
        warn.setStyleSheet(
            f"background:{P.amber}; color:{P.on_amber}; border-radius:9px;"
            "font-size:12px; font-weight:800;"
        )
        bl2.addWidget(warn)
        self.lb_banner = QLabel("")
        self.lb_banner.setStyleSheet(f"color:{P.amber}; font-size:12px;")
        bl2.addWidget(self.lb_banner, 1)
        b_recheck = QPushButton("重新检测")
        b_recheck.setObjectName("Tiny")
        b_recheck.clicked.connect(self._on_recheck_repo)
        bl2.addWidget(b_recheck)
        b_relocate = QPushButton("换个位置")
        b_relocate.setObjectName("Tiny")
        b_relocate.clicked.connect(self._open_settings)
        bl2.addWidget(b_relocate)
        self.banner.setVisible(False)
        root.addWidget(self.banner)

        # 主体
        body = QWidget()
        bl = QHBoxLayout(body)
        bl.setContentsMargins(16, 14, 16, 12)
        bl.setSpacing(14)

        # 左：世界列表
        left = QFrame()
        left.setObjectName("Card")
        left.setFixedWidth(320)
        ll = QVBoxLayout(left)
        ll.setContentsMargins(12, 12, 12, 12)
        ll.setSpacing(9)

        lh = QHBoxLayout()
        self.btn_view_save = QPushButton("存档库")
        self.btn_view_save.setObjectName("Seg")
        self.btn_view_save.setCheckable(True)
        self.btn_view_save.setChecked(True)
        self.btn_view_save.setCursor(Qt.PointingHandCursor)
        self.btn_view_save.setToolTip("这台电脑上游戏能看到的存档")
        self.btn_view_save.clicked.connect(lambda: self._switch_view("save"))
        lh.addWidget(self.btn_view_save)

        self.btn_view_lib = QPushButton("备份库")
        self.btn_view_lib.setObjectName("Seg")
        self.btn_view_lib.setCheckable(True)
        self.btn_view_lib.setCursor(Qt.PointingHandCursor)
        self.btn_view_lib.setToolTip("所有备份过的世界，包括本地已经删掉的")
        self.btn_view_lib.clicked.connect(lambda: self._switch_view("lib"))
        lh.addWidget(self.btn_view_lib)

        self.lb_count = QLabel("")
        self.lb_count.setObjectName("Faint")
        lh.addStretch(1)
        b_refresh = QPushButton("刷新")
        b_refresh.setObjectName("Ghost")
        b_refresh.clicked.connect(lambda: self._refresh_worlds(keep_selection=True))
        lh.addWidget(b_refresh)
        ll.addLayout(lh)

        # 第二行：统计 + 低频按钮。
        # 左栏固定 320px，六个控件挤一行时「存档库/回收站/刷新」的文字会被压掉，
        # 所以把它们分到两行，「回收站/多选」各自需要时才出现。
        lh2 = QHBoxLayout()
        lh2.setSpacing(9)
        lh2.addWidget(self.lb_count)
        lh2.addStretch(1)
        self.btn_trash = QPushButton("回收站")
        self.btn_trash.setObjectName("Ghost")
        self.btn_trash.setVisible(False)
        self.btn_trash.setToolTip("把删掉的快照放回来，或整体清空回收站")
        self.btn_trash.clicked.connect(self._open_trash)
        lh2.addWidget(self.btn_trash)
        self.btn_manage = QPushButton("多选")
        self.btn_manage.setObjectName("Ghost")
        self.btn_manage.setCheckable(True)
        self.btn_manage.setVisible(False)
        self.btn_manage.setToolTip("勾选多份快照，一次删掉")
        self.btn_manage.clicked.connect(self._toggle_manage)
        lh2.addWidget(self.btn_manage)
        ll.addLayout(lh2)

        self.cb_root = QComboBox()
        self.cb_root.setToolTip("存档根目录")
        self.cb_root.currentIndexChanged.connect(self._on_root_changed)
        ll.addWidget(self.cb_root)

        self.scroll_worlds = QScrollArea()
        self.scroll_worlds.setWidgetResizable(True)
        self.scroll_worlds.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.world_host = QWidget()
        self.world_box = QVBoxLayout(self.world_host)
        self.world_box.setContentsMargins(0, 0, 0, 0)
        self.world_box.setSpacing(4)
        self.world_box.addStretch(1)
        self.scroll_worlds.setWidget(self.world_host)
        ll.addWidget(self.scroll_worlds, 1)

        # 多选管理条（只在备份库、且开了多选时出现）
        self.manage_bar = QWidget()
        mb = QHBoxLayout(self.manage_bar)
        mb.setContentsMargins(6, 2, 6, 2)
        mb.setSpacing(6)
        self.lb_sel = QLabel("已选 0 份")
        self.lb_sel.setObjectName("Faint")
        mb.addWidget(self.lb_sel)
        mb.addStretch(1)
        b_all = QPushButton("全选")
        b_all.setObjectName("Tiny")
        b_all.clicked.connect(lambda: self._check_all(True))
        mb.addWidget(b_all)
        b_none = QPushButton("清空")
        b_none.setObjectName("Tiny")
        b_none.clicked.connect(lambda: self._check_all(False))
        mb.addWidget(b_none)
        self.btn_del_sel = QPushButton("删除选中")
        self.btn_del_sel.setObjectName("Tiny")
        self.btn_del_sel.setEnabled(False)
        self.btn_del_sel.clicked.connect(self._delete_selected)
        mb.addWidget(self.btn_del_sel)
        self.manage_bar.setVisible(False)
        ll.addWidget(self.manage_bar)

        footrow = QHBoxLayout()
        footrow.setSpacing(6)
        self.btn_backup_all = QPushButton("全部备份一遍")
        self.btn_backup_all.clicked.connect(self._backup_all)
        footrow.addWidget(self.btn_backup_all, 1)
        self.btn_import = QPushButton("导入存档")
        self.btn_import.setToolTip("把 U 盘或别处的 zip 装进存档目录（新电脑、新号用这个）")
        self.btn_import.clicked.connect(self._import_zips)
        footrow.addWidget(self.btn_import)
        ll.addLayout(footrow)
        bl.addWidget(left)

        # 右：快照
        right = QFrame()
        right.setObjectName("Card")
        rl = QVBoxLayout(right)
        rl.setContentsMargins(18, 14, 18, 14)
        rl.setSpacing(10)

        # 一个世界都没有时的引导面板（新电脑 / 新号）
        self.empty_panel = QWidget()
        ep = QVBoxLayout(self.empty_panel)
        ep.setContentsMargins(0, 0, 0, 0)
        ep.setSpacing(12)
        ep.addStretch(1)
        big = QLabel("一个世界都还没有")
        big.setAlignment(Qt.AlignCenter)
        big.setStyleSheet(f"font-size:19px; font-weight:700; color:{P.text};")
        self.lb_empty_title = big
        ep.addWidget(big)
        tip2 = QLabel(
            "如果这是新电脑或新账号，存档还没装进来。\n"
            "把 U 盘里导出的 zip（或本工具的备份）导入，就能接着玩。"
        )
        tip2.setAlignment(Qt.AlignCenter)
        tip2.setObjectName("Dim")
        tip2.setWordWrap(True)
        ep.addWidget(tip2)
        erow = QHBoxLayout()
        erow.addStretch(1)
        b_imp = QPushButton("从 zip 导入存档")
        b_imp.setObjectName("Primary")
        b_imp.clicked.connect(self._import_zips)
        erow.addWidget(b_imp)
        b_root = QPushButton("指定存档目录")
        b_root.clicked.connect(self._choose_save_root)
        erow.addWidget(b_root)
        b_op = QPushButton("打开存档目录")
        b_op.setObjectName("Ghost")
        b_op.clicked.connect(self._open_save_root)
        erow.addWidget(b_op)
        erow.addStretch(1)
        ep.addLayout(erow)
        hint2 = QLabel("")
        self.lb_empty_hint = hint2
        hint2.setAlignment(Qt.AlignCenter)
        hint2.setObjectName("Faint")
        hint2.setWordWrap(True)
        ep.addWidget(hint2)
        ep.addStretch(1)
        rl.addWidget(self.empty_panel, 1)

        self.detail_area = QWidget()
        dl = QVBoxLayout(self.detail_area)
        dl.setContentsMargins(0, 0, 0, 0)
        dl.setSpacing(10)

        self.detail_head = QWidget()
        dh = QVBoxLayout(self.detail_head)
        dh.setContentsMargins(0, 0, 0, 0)
        dh.setSpacing(3)

        top_row = QHBoxLayout()
        top_row.setSpacing(10)
        self.lb_world = QLabel("选择一个世界")
        self.lb_world.setObjectName("WorldName")
        top_row.addWidget(self.lb_world)
        top_row.addStretch(1)
        self.btn_backup = QPushButton("立即备份")
        self.btn_backup.setObjectName("Primary")
        self.btn_backup.clicked.connect(self._backup_current)
        top_row.addWidget(self.btn_backup)
        self.cb_auto = QCheckBox("自动备份")
        self.cb_auto.setToolTip("勾上后，这个世界会在定时任务和游戏退出时自动备份；"
                                "不勾的就只在你手动点「立即备份」时备份")
        self.cb_auto.toggled.connect(self._toggle_auto_current)
        top_row.addWidget(self.cb_auto)
        self.btn_open_world = QPushButton("打开目录")
        self.btn_open_world.setObjectName("Ghost")
        self.btn_open_world.clicked.connect(self._open_world_dir)
        top_row.addWidget(self.btn_open_world)
        self.btn_check_world = QPushButton("体检当前存档")
        self.btn_check_world.setObjectName("Ghost")
        self.btn_check_world.setToolTip("检查本地这个世界现在是否结构完整")
        self.btn_check_world.clicked.connect(self._check_current)
        top_row.addWidget(self.btn_check_world)
        self.btn_del_world = QPushButton("删除")
        self.btn_del_world.setObjectName("Ghost")
        self.btn_del_world.setCursor(Qt.PointingHandCursor)
        self.btn_del_world.setStyleSheet(f"color:{P.red};")
        self.btn_del_world.setToolTip("把这个世界从存档目录删掉（先移进仓库的 .trash，"
                                      "备份一份不动，删错了能放回来）")
        self.btn_del_world.clicked.connect(self._delete_current_world)
        top_row.addWidget(self.btn_del_world)
        dh.addLayout(top_row)

        self.lb_meta = QLabel("")
        self.lb_meta.setObjectName("MetaLine")
        dh.addWidget(self.lb_meta)
        dl.addWidget(self.detail_head)

        sep = QFrame()
        sep.setFixedHeight(1)
        sep.setStyleSheet(f"background:{P.line};")
        dl.addWidget(sep)

        sh = QHBoxLayout()
        st = QLabel("快照时间线")
        self.lb_snap_title = st
        st.setObjectName("SectionTitle")
        sh.addWidget(st)
        sh.addSpacing(10)
        self.lb_snapinfo = QLabel("")
        self.lb_snapinfo.setObjectName("Faint")
        sh.addWidget(self.lb_snapinfo)
        sh.addStretch(1)
        dl.addLayout(sh)

        self.scroll_snaps = QScrollArea()
        self.scroll_snaps.setWidgetResizable(True)
        self.scroll_snaps.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.snap_host = QWidget()
        self.snap_box = QVBoxLayout(self.snap_host)
        self.snap_box.setContentsMargins(0, 0, 4, 0)
        self.snap_box.setSpacing(8)
        self.snap_box.addStretch(1)
        self.scroll_snaps.setWidget(self.snap_host)
        dl.addWidget(self.scroll_snaps, 1)

        foot = QWidget()
        fl = QHBoxLayout(foot)
        fl.setContentsMargins(2, 0, 2, 0)
        fl.setSpacing(8)
        hint = QLabel("恢复前会自动留底 · 删除的快照进 .trash，不会直接销毁")
        hint.setObjectName("Faint")
        fl.addWidget(hint)
        fl.addStretch(1)
        self.lb_foot_stat = QLabel("")
        self.lb_foot_stat.setObjectName("Faint")
        fl.addWidget(self.lb_foot_stat)
        dl.addWidget(foot)

        self.detail_area.setVisible(False)
        rl.addWidget(self.detail_area, 1)
        bl.addWidget(right, 1)
        root.addWidget(body, 1)

        # 状态栏
        bar = QFrame()
        bar.setObjectName("StatusBar")
        bar.setFixedHeight(42)
        sl = QHBoxLayout(bar)
        sl.setContentsMargins(18, 2, 18, 4)
        sl.setSpacing(10)
        self.lb_status = QLabel("")
        self.lb_status.setObjectName("StatusText")
        sl.addWidget(self.lb_status)
        self.progress = QProgressBar()
        self.progress.setFixedWidth(180)
        self.progress.setFixedHeight(6)
        self.progress.setRange(0, 1000)
        self.progress.setValue(0)
        self.progress.setVisible(False)
        sl.addWidget(self.progress)
        sl.addStretch(1)
        self.lb_right = QLabel("")
        self.lb_right.setObjectName("StatusText")
        sl.addWidget(self.lb_right)
        root.addWidget(bar)

        self._refresh_roots()

    def _build_tray(self):
        self.tray = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray = QSystemTrayIcon(self.windowIcon(), self)
        self.tray.setToolTip(f"{paths.APP_NAME} · 正在守护你的存档")
        # 必须挂 parent 并留住引用：setContextMenu 不接管所有权，
        # 只留个裸指针的话，Python 一回收菜单就变成野指针（右键托盘会出怪窗口）。
        m = QMenu(self)
        self.tray_menu = m
        a1 = QAction("打开主界面", m)
        a1.triggered.connect(self._show_main)
        a2 = QAction("立即备份全部", m)
        a2.triggered.connect(self._backup_all)
        a3 = QAction("打开备份仓库", m)
        a3.triggered.connect(self._open_repo)
        m.addAction(a1)
        m.addAction(a2)
        m.addAction(a3)
        m.addSeparator()
        a5 = QAction("反馈问题…", m)
        a5.triggered.connect(self._open_feedback)
        m.addAction(a5)
        m.addSeparator()
        a4 = QAction("退出", m)
        a4.triggered.connect(self._quit_app)
        m.addAction(a4)
        self.tray.setContextMenu(m)
        self.tray.activated.connect(
            lambda r: self._show_main() if r == QSystemTrayIcon.Trigger else None
        )
        self.tray.show()

    # ------------------------------------------------------------ 数据刷新
    def _roots(self) -> list[str]:
        roots = [r for r in self.cfg.get("save_roots", []) if os.path.isdir(r)]
        if not roots:
            roots = [p for _l, p in paths.detect_save_roots()]
        return roots

    def _refresh_roots(self):
        detected = paths.detect_save_roots()
        cfg_roots = [r for r in self.cfg.get("save_roots", []) if os.path.isdir(r)]
        self.cb_root.blockSignals(True)
        self.cb_root.clear()

        self.cb_root.addItem(f"全部目录（{len(detected)} 个，含游戏不读取的）" if len(detected) > 1
                             else "默认存档目录")
        self.cb_root.setItemData(0, "", Qt.ToolTipRole)
        self.cb_root.setToolTip("同时显示所有检测到的存档目录（PE 兼容目录里的世界，PC 客户端通常不读）")

        for label, p in detected:
            self.cb_root.addItem(f"{label} · {os.path.basename(os.path.dirname(p))}")
            idx = self.cb_root.count() - 1
            self.cb_root.setItemData(idx, p, Qt.ToolTipRole)
        for p in cfg_roots:
            if all(p != self.cb_root.itemData(i, Qt.ToolTipRole) for i in range(self.cb_root.count())):
                self.cb_root.addItem(f"自定义 · {os.path.basename(p)}")
                idx = self.cb_root.count() - 1
                self.cb_root.setItemData(idx, p, Qt.ToolTipRole)

        want = cfg_roots[0] if len(cfg_roots) == 1 else ""
        for i in range(self.cb_root.count()):
            if self.cb_root.itemData(i, Qt.ToolTipRole) == want:
                self.cb_root.setCurrentIndex(i)
                break
        self.cb_root.blockSignals(False)
        self.lb_repo.setText("仓库：" + self._short(self.cfg["repo"]))
        self.lb_repo.setToolTip(self.cfg["repo"])
        if hasattr(self, "lb_empty_hint"):
            self.lb_empty_hint.setText(self._expected_root_text())

    def _expected_root_text(self) -> str:
        root = self._preferred_root()
        if not root:
            return ""
        if os.path.isdir(root):
            return f"当前存档目录：{root}"
        return f"将使用存档目录：{root}（还不存在，导入时自动创建）"

    @staticmethod
    def _short(p: str, n: int = 42) -> str:
        p = p.rstrip("\\/")
        if len(p) <= n:
            return p
        parts = p.replace("/", "\\").split("\\")
        tail = "\\".join(parts[-2:])
        if len(tail) + 2 <= n:
            return "…\\" + tail
        return "…" + p[-n:]

    def _update_repo_footer(self):
        snaps = [s for lst in self.snap_index.values() for s in lst]
        total = sum(s.bytes_ for s in snaps)
        self.lb_foot_stat.setText(
            f"仓库共 {len(snaps)} 份快照 · {store.human_size(total)}"
        )

    def _on_root_changed(self, idx: int):
        if idx < 0:
            return
        p = self.cb_root.itemData(idx, Qt.ToolTipRole)
        # 选「全部」时清空限制，回到扫描所有目录
        self.cfg["save_roots"] = [p] if p else []
        cfgmod.save(self.cfg)
        self._refresh_worlds(keep_selection=False)

    def _all_snapshots_by_world(self) -> dict[str, list[store.Snapshot]]:
        idx: dict[str, list[store.Snapshot]] = {}
        for s in store.list_snapshots(self.cfg["repo"]):
            idx.setdefault(s.uid, []).append(s)
        return idx

    def _toggle_manage(self):
        self.manage_mode = self.btn_manage.isChecked()
        self.checked_snaps.clear()
        self._refresh_worlds(keep_selection=True)

    def _open_trash(self):
        rep = store.trash_report(self.cfg["repo"])
        if rep["empty"]:
            QMessageBox.information(
                self, "回收站是空的",
                "没有可还原的快照，也没有世界文件夹。",
            )
            return
        items = store.trashed_snapshots(self.cfg["repo"])
        worlds = store.trashed_worlds(self.cfg["repo"])
        dlg = TrashDialog(items, rep, self, worlds=worlds)
        if dlg.exec() != QDialog.Accepted:
            return
        if dlg.purge_requested:
            self._purge_trash()
            return
        picked = dlg.picked()
        if not picked:
            return
        picked_snaps = [it for it in picked if it.get("type") != "world"]
        picked_worlds = [it for it in picked if it.get("type") == "world"]
        ok = 0
        miss: list[str] = []
        for it in picked_snaps:
            if store.restore_trashed(self.cfg["repo"], it):
                ok += 1
            else:
                miss.append(f"{it.get('world_name') or it.get('uid')} 的快照（仓库里有同名）")
        roots = self._roots()
        for it in picked_worlds:
            if store.restore_trashed_world(self.cfg["repo"], it, roots):
                ok += 1
            else:
                miss.append(f"{it.get('world_name') or it.get('uid')} 的世界文件夹"
                            "（存档目录里已有同名，或没有可写的存档目录）")
        self._refresh_worlds(keep_selection=True)
        self.lb_right.setText(f"从回收站放回 {ok} 项")
        QTimer.singleShot(5000, self._set_idle)
        if miss:
            QMessageBox.information(
                self, "部分没放回",
                f"成功 {ok} 项，{len(miss)} 项跳过：\n\n" + "\n".join(miss[:8]),
            )

    def _purge_trash(self):
        """清空回收站。只动 .trash，仓库里正常的快照不受影响。"""
        if self._worker or self._queue:
            QMessageBox.information(self, "正在忙", "等当前任务完成再清空回收站。")
            return
        res = store.purge_trash(self.cfg["repo"])
        self._refresh_worlds(keep_selection=True)
        if res["failed"]:
            QMessageBox.warning(
                self, "部分没删掉",
                f"释放了 {store.human_size(res['bytes'])}，"
                f"但有 {len(res['failed'])} 项没删掉（可能正被别的程序占用）：\n\n"
                + "\n".join(res["failed"][:8]),
            )
            return
        self.lb_right.setText(f"已清空回收站，释放 {store.human_size(res['bytes'])}")
        QTimer.singleShot(5000, self._set_idle)

    def _apply_manage_ui(self):
        lib = self.view_mode == "lib"
        self.btn_manage.setVisible(lib)
        self.btn_trash.setVisible(lib)
        self.manage_bar.setVisible(lib and self.manage_mode)
        self.btn_manage.setText("完成" if self.manage_mode else "多选")
        # 备份库看的是仓库里的快照，不在这里删本地世界（容易误伤，也没意义）
        self.btn_del_world.setVisible(not lib)
        self.lb_count.setVisible(not self.manage_mode)   # 别和按钮抢位置
        self.btn_del_sel.setStyleSheet(f"color:{P.red};" if self.manage_mode else "")
        self._update_sel_label()

    def _update_sel_label(self):
        n = len(self.checked_snaps)
        total = sum(s.bytes_ for s in self.flat_snaps
                    if (s.uid, s.stamp) in self.checked_snaps)
        self.lb_sel.setText(f"已选 {n} 份" + (f" · {store.human_size(total)}" if n else ""))
        self.btn_del_sel.setEnabled(n > 0)

    def _on_row_checked(self, snap: store.Snapshot, on: bool):
        key = (snap.uid, snap.stamp)
        if on:
            self.checked_snaps.add(key)
        else:
            self.checked_snaps.discard(key)
        self._update_sel_label()

    def _check_all(self, on: bool):
        for row in self.snap_rows:
            row.set_checked(on)
        self.checked_snaps = ({(s.uid, s.stamp) for s in self.flat_snaps}
                              if on else set())
        self._update_sel_label()

    def _delete_selected(self):
        items = [s for s in self.flat_snaps if (s.uid, s.stamp) in self.checked_snaps]
        if not items:
            return
        total = sum(s.bytes_ for s in items)
        r = QMessageBox.question(
            self, "批量删除快照",
            f"删除选中的 {len(items)} 份快照（{store.human_size(total)}）？\n\n"
            "它们会被移进仓库的 .trash 文件夹，不会立刻销毁，但列表里不再显示。",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if r != QMessageBox.Yes:
            return
        ok = 0
        fails: list[str] = []
        for s in items:
            try:
                store.delete_snapshot(s, self.cfg["repo"])
                ok += 1
            except OSError as exc:
                fails.append(f"{s.world_name} {s.time_text}：{exc}")
        self.manage_mode = False
        self.btn_manage.setChecked(False)
        self.checked_snaps.clear()
        self.selected_snap = None
        self._refresh_worlds(keep_selection=False)
        self.lb_right.setText(
            f"已删除 {ok} 份快照" + (f"，{len(fails)} 份失败" if fails else "")
        )
        QTimer.singleShot(5000, self._set_idle)
        if fails:
            QMessageBox.warning(self, "部分快照没删掉", "\n".join(fails[:8]))

    def _switch_view(self, mode: str):
        if mode == self.view_mode:
            return
        self.view_mode = mode
        self.selected_snap = None
        self.manage_mode = False
        self.btn_manage.setChecked(False)
        self.checked_snaps.clear()
        self.btn_view_save.setChecked(mode == "save")
        self.btn_view_lib.setChecked(mode == "lib")
        self.cb_root.setVisible(mode == "save")   # 备份库跟存档目录无关
        self._refresh_worlds(keep_selection=False)

    def _on_group_clicked(self, group: "LibGroup"):
        """备份库：点世界这一行 = 展开/收起，同时把右边切到这个世界。"""
        self.lib_open[group.world.uid] = group.toggle()
        self.select_world(group.world)

    def _clean_hint(self, junk: list) -> QWidget:
        total = sum(w.size for w in junk)
        hint = QFrame()
        hint.setStyleSheet(
            f"QFrame {{ background:{P.red_soft}; border:1px solid {P.red_line};"
            f" border-radius:9px; }}"
        )
        h = QHBoxLayout(hint)
        h.setContentsMargins(10, 5, 6, 5)
        h.setSpacing(8)
        lb = QLabel(f"{len(junk)} 个多余副本 · {store.human_size(total)}")
        lb.setStyleSheet(f"color:{P.red}; font-size:11px; border:none; background:transparent;")
        lb.setToolTip("这些世界的内容和别的世界一模一样，清掉不影响任何存档")
        h.addWidget(lb, 1)
        btn = QPushButton("清理")
        btn.setObjectName("Tiny")
        btn.setCursor(Qt.PointingHandCursor)
        btn.setToolTip("移到仓库的 .trash/worlds，删错了能在「回收站」里放回来")
        btn.clicked.connect(self._clean_copies)
        h.addWidget(btn, 0)
        return hint

    def _clean_copies(self):
        junk = store.find_redundant_copies(self.all_worlds)
        if not junk:
            QMessageBox.information(self, "没有多余副本", "现在没有内容重复的世界。")
            return
        total = sum(w.size for w in junk)
        lines = "\n".join(f"　{w.name}　{store.human_size(w.size)}" for w in junk[:10])
        if len(junk) > 10:
            lines += f"\n　…还有 {len(junk) - 10} 个"
        running = proc.running_game(self.cfg["process_names"])
        extra = ("\n\n游戏正在运行，建议先退出，否则客户端可能把文件再写回来。"
                 if running else "")
        r = QMessageBox.question(
            self, "清理多余副本",
            f"这 {len(junk)} 个世界的内容和别的世界完全一致（{store.human_size(total)}）：\n\n"
            f"{lines}\n\n会把它们移到仓库的 .trash/worlds，不直接删除，随时能拿回来。"
            + extra,
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if r != QMessageBox.Yes:
            return
        ok = 0
        freed = 0
        fails: list[str] = []
        for w in junk:
            try:
                store.trash_world(w.path, self.cfg["repo"])
                ok += 1
                freed += w.size
            except OSError as exc:
                fails.append(f"{w.name}：{exc}")
        self._refresh_worlds(keep_selection=False)
        self.lb_right.setText(f"已清理 {ok} 个副本，腾出 {store.human_size(freed)}")
        QTimer.singleShot(6000, self._set_idle)
        if fails:
            QMessageBox.warning(self, "有些没清掉", "\n".join(fails[:8]))

    def _dup_hint(self, dup: dict) -> QWidget:
        """列表顶部的重名提示条。"""
        n = sum(len(v) - 1 for v in dup.values())
        hint = QFrame()
        hint.setStyleSheet(
            f"QFrame {{ background:{P.amber_soft}; border:1px solid {P.amber_line};"
            f" border-radius:9px; }}"
        )
        h = QHBoxLayout(hint)
        h.setContentsMargins(10, 5, 6, 5)
        h.setSpacing(8)
        lb = QLabel(f"{n} 个世界重名，游戏列表里分不清")
        lb.setStyleSheet(f"color:{P.amber}; font-size:11px; border:none; background:transparent;")
        lb.setWordWrap(True)
        h.addWidget(lb, 1)
        btn = QPushButton("加后缀")
        btn.setObjectName("Tiny")
        btn.setCursor(Qt.PointingHandCursor)
        btn.setToolTip("保留最早的那个原名，其余改成「名字（云端1）」这样的")
        btn.clicked.connect(self._dedupe_names)
        h.addWidget(btn, 0)
        return hint

    def _dedupe_names(self):
        dup = store.duplicate_names(self.all_worlds)
        plan = store.suggest_copy_names(dup, "云端")
        if not plan:
            QMessageBox.information(self, "没有重名", "现在没有重名的世界。")
            return
        lines = "\n".join(f"　{w.name}　→　{new}" for w, new in plan)
        running = proc.running_game(self.cfg["process_names"])
        extra = "\n\n游戏正在运行：先退出游戏再改，否则客户端退出时可能把名字写回去。" if running else ""
        r = QMessageBox.question(
            self, "重名加后缀",
            f"发现 {len(plan)} 个重名世界，准备这样改：\n\n{lines}\n\n"
            "最早的那个保持原名不动。" + extra,
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if r != QMessageBox.Yes:
            return
        ok = 0
        fails: list[str] = []
        for w, new in plan:
            try:
                if store.rename_world(w.path, new):
                    ok += 1
                else:
                    fails.append(w.name)
            except OSError as exc:
                fails.append(f"{w.name}：{exc}")
        self._refresh_worlds(keep_selection=False)
        self.lb_right.setText(f"已给 {ok} 个世界加上后缀（原名那个没动）")
        QTimer.singleShot(5000, self._set_idle)
        if fails:
            QMessageBox.warning(self, "有些没改成", "\n".join(fails[:8]))

    def _refresh_worlds(self, keep_selection: bool = True):
        prev_uid = self.current.uid if (keep_selection and self.current) else ""
        self.snap_index = self._all_snapshots_by_world()
        self._update_repo_footer()
        self.all_worlds = store.scan_worlds(self._roots())

        # 自动备份命中（uid 优先 + 世界名兜底）。老配置里只有 uid，第一次跑
        # 到这里把名字补上，这样下次换设备才有的兜。
        auto_picked, self._auto_ambiguous = self._auto_pick()
        auto_uids = {w.uid for w in auto_picked}
        if auto_picked and not (self.cfg.get("auto_world_names") or []):
            self._remember_auto_names(auto_picked)
            self._save_cfg_quiet()

        built_groups: list[LibGroup] = []
        built_snaps: list[SnapRow] = []
        if self.view_mode == "lib":
            # 备份库 = 按世界分组：一个世界一个「文件夹」，里面是它的每份快照
            self.lib_entries = {}
            self.worlds = []
            self.orphans = []
            self.flat_snaps = sorted(
                (s for lst in self.snap_index.values() for s in lst),
                key=lambda s: s.stamp, reverse=True,
            )
            local = {w.uid: w for w in self.all_worlds}
            sel_uid = self.selected_snap.uid if self.selected_snap else ""
            buckets: dict[str, list] = {}
            for s in self.flat_snaps:      # 已按时间倒序，组内顺序天然是新→旧
                buckets.setdefault(s.uid, []).append(s)
            for uid, snaps in buckets.items():
                world = local.get(uid) or store.WorldInfo(
                    uid=uid, path="", name=(snaps[0].world_name or uid),
                    size=sum(s.bytes_ for s in snaps), files=0,
                    mtime=0, has_db=False,
                )
                # 默认只展开「当前选中的那一组」，其余收着，列表才不糊
                default_open = (uid == sel_uid) or (not sel_uid and not built_groups)
                expanded = True if self.manage_mode else self.lib_open.get(uid, default_open)
                group = LibGroup(world, snaps, expanded, uid in local)
                group.header_clicked.connect(self._on_group_clicked)
                for s in snaps:
                    row = SnapRow(s, uid in local, grouped=True)
                    row.clicked.connect(self._select_snap)
                    row.delete_req.connect(self._delete_snap)
                    row.check_toggled.connect(self._on_row_checked)
                    row.set_checkable(self.manage_mode)
                    if self.manage_mode and (s.uid, s.stamp) in self.checked_snaps:
                        row.set_checked(True)
                    group.add_row(row)
                    built_snaps.append(row)
                built_groups.append(group)
        else:
            self.flat_snaps = []
            self.lib_entries = {}
            self.worlds = list(self.all_worlds)
            game_root = paths.preferred_save_root()
            known = {w.uid for w in self.all_worlds}
            self.orphans = [
                store.WorldInfo(uid=uid, path="", name=(snaps[0].world_name or uid),
                                size=sum(s.bytes_ for s in snaps), files=0,
                                mtime=0, has_db=False)
                for uid, snaps in self.snap_index.items() if uid not in known
            ]

        self._clear_world_rows()

        if self.view_mode == "lib":
            self.lib_groups = {}
            for group in built_groups:
                self.world_box.insertWidget(self.world_box.count() - 1, group)
                self._rows.append(group)
                self.lib_groups[group.world.uid] = group
            self.snap_rows = built_snaps
        else:
            self.lib_groups = {}
            self.snap_rows = []
            dup = store.duplicate_names(self.worlds)
            junk = store.find_redundant_copies(self.worlds)
            idx = 0
            if dup:
                self.world_box.insertWidget(idx, self._dup_hint(dup))
                idx += 1
            if junk:
                self.world_box.insertWidget(idx, self._clean_hint(junk))
            for w in self.worlds:
                n = len(self.snap_index.get(w.uid, []))
                meta = ""
                if (w.root and game_root and not store.same_path(w.root, game_root)
                        and not w.empty):
                    meta = f"{store.human_size(w.size)} · {n} 份 · 非游戏目录"
                row = WorldRow(w, n, meta_text=meta, auto=w.uid in auto_uids)
                row.clicked.connect(self.select_world)
                self.world_box.insertWidget(self.world_box.count() - 1, row)
                self._rows.append(row)

            if self.orphans:
                t = QLabel("已不在存档目录（备份还在）")
                t.setObjectName("Faint")
                t.setContentsMargins(6, 10, 0, 2)
                self.world_box.insertWidget(self.world_box.count() - 1, t)
                for w in self.orphans:
                    row = WorldRow(w, len(self.snap_index.get(w.uid, [])), orphan=True)
                    row.clicked.connect(self.select_world)
                    self.world_box.insertWidget(self.world_box.count() - 1, row)
                    self._rows.append(row)

        if self.view_mode == "lib":
            total = sum(s.bytes_ for s in self.flat_snaps)
            self.lb_count.setText(f"{len(self.flat_snaps)} 份 · {store.human_size(total)}")
            target = None
            if self.selected_snap is not None:
                target = next((s for s in self.flat_snaps
                               if s.stamp == self.selected_snap.stamp
                               and s.uid == self.selected_snap.uid), None)
            self.selected_snap = target or (self.flat_snaps[0] if self.flat_snaps else None)
            has_any = bool(self.flat_snaps)
            self.empty_panel.setVisible(not has_any)
            self.detail_area.setVisible(has_any)
            if not has_any:
                self.lb_empty_title.setText("备份库里还没有东西")
                self.lb_empty_hint.setText(
                    "切到「存档库」选一个世界，点右上角「立即备份」；"
                    "或者用「导入存档」把 U 盘里的 zip 装进来。"
                )
            if self.selected_snap is not None:
                self._select_snap(self.selected_snap, keep=True, expand=False)
            self._apply_manage_ui()
            return

        total = sum(w.size for w in self.worlds)
        self.lb_count.setText(f"{len(self.worlds)} 个 · {store.human_size(total)}")
        self._apply_manage_ui()

        target = None
        if prev_uid:
            target = next((w for w in self.worlds + self.orphans if w.uid == prev_uid), None)
        if target is None:
            saved = (self.cfg.get("selected_uid") or "").strip()
            if saved:
                target = next((w for w in self.worlds + self.orphans if w.uid == saved), None)
        if target is None and self.worlds:
            target = self.worlds[0]
        if target is None and self.orphans:
            target = self.orphans[0]
        has_any = bool(self.worlds or self.orphans)
        self.empty_panel.setVisible(not has_any)
        self.detail_area.setVisible(has_any)
        if not has_any:
            if self.view_mode == "lib":
                self.lb_empty_title.setText("备份库里还没有东西")
                self.lb_empty_hint.setText(
                    "切到「存档库」选一个世界，点右上角「立即备份」；"
                    "或者用「导入存档」把 U 盘里的 zip 装进来。"
                )
            else:
                self.lb_empty_title.setText("一个世界都还没有")
                self.lb_empty_hint.setText(self._expected_root_text())

        if target:
            self.select_world(target)
        else:
            self.current = None
            self.lb_world.setText("没有找到存档")
            self.lb_meta.setText("请确认游戏已创建过世界，或在左栏上方切换存档目录")
            self.lb_snapinfo.setText("")
            self._clear_snaps()
        self._refresh_status()

    def select_world(self, world: store.WorldInfo):
        self.current = world
        self.selected_snap = None
        self.lb_snap_title.setText("快照时间线")
        self._sync_auto_checkbox()
        for row in self.snap_rows:
            row.set_selected(False)
        for row in self._rows:
            if isinstance(row, LibGroup):
                row.set_selected(row.world.uid == world.uid)
            elif row.world.path and world.path:
                # 用路径判断：两个目录里可能有同名同 uid 的世界
                row.set_selected(store.same_path(row.world.path, world.path))
            else:
                row.set_selected(row.world.uid == world.uid)
        fmw = self.lb_world.fontMetrics()
        self.lb_world.setText(fmw.elidedText(world.name, Qt.ElideRight, 560))
        self.lb_world.setToolTip(world.name)
        entry = self.lib_entries.get(world.uid)
        if world.path and world.empty:
            meta = (f"云端存档占位（本地只有 level.dat 等 {world.files} 个文件，没有 db 数据）"
                    f" · 先在游戏里进入一次这个世界，它才会落到本地 · 目录 {world.uid}")
        elif world.path:
            last = datetime.fromtimestamp(world.mtime).strftime("%Y-%m-%d %H:%M") if world.mtime else "—"
            meta = (f"{store.human_size(world.size)} · {world.files} 个文件 · 最后变动 {last}"
                    f" · 目录 {world.uid}")
        else:
            meta = f"备份还在仓库里，本地已找不到这个世界 · 目录 {world.uid}"
        # 有些世界的文件夹在"游戏不会读取"的那个目录里（PE/PC 两个目录并存时很常见）
        game_root = paths.preferred_save_root()
        if world.path and game_root:
            parent = os.path.dirname(world.path.rstrip("\\/"))
            if not store.same_path(parent, game_root):
                meta = "【不在游戏读取的目录，游戏里可能看不到这个世界】" + meta
        fm = self.lb_meta.fontMetrics()
        self.lb_meta.setText(fm.elidedText(meta, Qt.ElideRight, 720))
        self.lb_meta.setToolTip(meta)
        can_backup = bool(world.path) and not world.empty and self.repo_ok
        self.btn_backup.setEnabled(can_backup)
        self.btn_backup.setToolTip(
            "备份仓库当前不可用（U 盘没插？）" if not self.repo_ok
            else ("" if can_backup else "这个存档还没下载到本地，先在游戏里进入一次再备份")
        )
        self.btn_open_world.setEnabled(bool(world.path))
        self.btn_check_world.setEnabled(bool(world.path))
        can_del = bool(world.path) and self.repo_ok
        self.btn_del_world.setEnabled(can_del)
        self.btn_del_world.setToolTip(
            "备份仓库当前不可用（U 盘没插？），删除会先把世界弄丢，所以先禁用"
            if (world.path and not self.repo_ok)
            else ("这个世界本地已经没有了，没有可删的" if not world.path
                  else "把这个世界从存档目录删掉（先移进仓库的 .trash，"
                       "备份一份不动，删错了能放回来）")
        )
        self._refresh_snaps()

    def _clear_snaps(self):
        while self.snap_box.count() > 1:
            it = self.snap_box.takeAt(0)
            w = it.widget()
            if w is not None:
                w.setParent(None)   # 立刻脱离父控件，别让旧卡片留在 findChildren 里
                w.deleteLater()

    def _select_snap(self, snap: store.Snapshot, keep: bool = False,
                     expand: bool = True):
        """备份库视图：选中一份快照，右侧只显示这一份。

        expand=False 用于刷新后恢复选中：这时该收着的文件夹就让它收着，
        不要因为「有一份被选中」又把用户刚折叠的组顶开来。
        """
        self.selected_snap = snap
        self.lb_snap_title.setText("这份快照")
        if expand:
            group = self.lib_groups.get(snap.uid)
            if group is not None and not group.expanded:   # 选中的那份得看得见
                group.set_expanded(True)
                self.lib_open[snap.uid] = True
        for row in self.snap_rows:
            row.set_selected(row.snap.stamp == snap.stamp and row.snap.uid == snap.uid)
        for group in self.lib_groups.values():
            group.set_selected(False)

        local = next((w for w in self.all_worlds if w.uid == snap.uid), None)
        self.current = local or store.WorldInfo(
            uid=snap.uid, path="", name=snap.world_name or snap.uid,
            size=snap.bytes_, files=0, mtime=0, has_db=False,
        )
        self._sync_auto_checkbox()
        title = snap.world_name or snap.uid
        self.lb_world.setText(self.lb_world.fontMetrics().elidedText(title, Qt.ElideRight, 560))
        self.lb_world.setToolTip(title)
        bits = [snap.time_text, snap.kind_label,
                f"{snap.files} 个文件", store.human_size(snap.bytes_)]
        if snap.note:
            bits.append(snap.note)
        bits.append("本地有这个世界" if local else "本地已没有（恢复会新建）")
        meta = " · ".join(bits)
        self.lb_meta.setText(self.lb_meta.fontMetrics().elidedText(meta, Qt.ElideRight, 720))
        self.lb_meta.setToolTip(meta)
        self.btn_backup.setEnabled(bool(local) and self.repo_ok and not (local and local.empty))
        self.btn_open_world.setEnabled(True)
        self.btn_check_world.setEnabled(True)
        self._refresh_snaps()

    def _refresh_snaps(self):
        self._clear_snaps()
        if not self.current:
            self.lb_snapinfo.setText("")
            return
        if self.view_mode == "lib" and self.selected_snap is not None:
            snaps = [self.selected_snap]
        else:
            snaps = store.snapshots_for(self.cfg["repo"], self.current.uid, self.current.path)
            self.snap_index[self.current.uid] = snaps
        size = sum(s.bytes_ for s in snaps)
        self.lb_snapinfo.setText(f"共 {len(snaps)} 份 · 占用 {store.human_size(size)}" if snaps else "")

        if not snaps:
            empty = QLabel("还没有快照。\n点右上角「立即备份」，或让自动备份跑一次。")
            empty.setAlignment(Qt.AlignCenter)
            empty.setStyleSheet(f"color:{P.text_faint}; font-size:13px; padding:60px 0;")
            self.snap_box.insertWidget(0, empty)
            return

        for s in snaps:
            card = SnapCard(s)
            card.restore_req.connect(self._restore)
            card.delete_req.connect(self._delete_snap)
            card.verify_req.connect(self._verify_snap)
            card.check_req.connect(self._check_snap)
            card.export_req.connect(self._export_snap)
            card.reveal_req.connect(lambda sn: self._reveal(sn.archive))
            card.note_req.connect(self._edit_note)
            self.snap_box.insertWidget(self.snap_box.count() - 1, card)

    # ------------------------------------------------------------ 状态栏
    def _refresh_status(self):
        self._check_repo()
        running = proc.running_game(self.cfg["process_names"])
        picked, amb = self._auto_pick()
        # 世界还没扫到（启动瞬间）时退回配置里的条数，别显示成「没勾选世界」
        n_auto = len(picked) if self.all_worlds else len(self.cfg.get("auto_worlds") or [])
        if self.cfg["auto_enabled"]:
            auto = (f"自动备份 开 · {n_auto} 个世界 · 每 {self.cfg['auto_interval_min']} 分钟"
                    if n_auto else "自动备份 开 · 没勾选世界（只手动备份）")
        else:
            auto = "自动备份 关"
        last = self.cfg.get("last_backup_at") or "还没有备份过"
        if self.cfg.get("cleanup_enabled"):
            clean = (f"清理 开 · 每 {self.cfg.get('cleanup_interval_h', 24)} 小时"
                     f" · 留 {self.cfg.get('keep_auto', 8)} 份 + {self.cfg.get('keep_days', 0)} 天内每天 1 份")
        else:
            clean = "清理 关"
        game = f"游戏运行中（{running}），此时备份的是当前落盘进度" if running else "游戏未运行"
        self.lb_status.setText(f"● {auto}　|　{clean}　|　{game}　|　上次备份：{last}")
        tip = ("定时清理只删最老的自动 / 退出 / 启动快照，手动备份永不清理。"
               "自动备份按世界目录名记，同时记住世界名：换设备后目录名对不上也能认回来。")
        if amb:
            tip += "\n有重名世界没法按名字兜底，请在「自动备份哪些世界」里手动勾选。"
        self.lb_status.setToolTip(tip)
        self.lb_status.setStyleSheet(f"color:{P.text_dim}; font-size:11px;")

    def _set_busy(self, label: str, done: int = 0, total: int = 1):
        self._busy_label = label
        if total <= 0:
            total = 1
        self.progress.setVisible(True)
        self.progress.setValue(int(done * 1000 / total))
        pct = int(done * 100 / total)
        self.lb_right.setText(f"{label} {pct}%")

    def _set_idle(self):
        if self._worker is not None:
            return  # 还有任务在跑，别把进度条关了
        self.progress.setVisible(False)
        self.lb_right.setText("")

    def _clear_world_rows(self):
        """清掉左栏所有行（保留末尾的 stretch），避免刷新时控件堆积。"""
        while self.world_box.count() > 1:
            it = self.world_box.takeAt(0)
            w = it.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        self._rows = []
        # 文件夹和子行也跟着没了，别留着悬空引用
        self.lib_groups = {}
        self.snap_rows = []

    # ------------------------------------------------------------ 备份流程
    def _backup_current(self):
        if not self.current or not self.current.path:
            return
        if not self._check_repo():
            QMessageBox.warning(self, "仓库不可用",
                                f"找不到备份仓库：\n{self.cfg['repo']}\n\n"
                                "如果它在 U 盘上，请插好 U 盘后再备份。")
            return
        self._enqueue({"type": "backup", "world": self.current, "kind": "manual", "note": "手动备份"})

    def _backup_all(self):
        if not self.all_worlds:
            return
        if not self._check_repo():
            QMessageBox.warning(self, "仓库不可用",
                                f"找不到备份仓库：\n{self.cfg['repo']}\n\n"
                                "如果它在 U 盘上，请插好 U 盘后再备份。")
            return
        for w in self.all_worlds:
            if not w.path or w.empty:
                continue
            if self.cfg["only_if_changed"] and not self._needs_backup(w):
                continue
            self._enqueue({"type": "backup", "world": w, "kind": "manual", "note": "全部备份"})
        if not self._queue and not self._worker:
            self.lb_right.setText("所有世界都没有变化")
            QTimer.singleShot(2500, self._set_idle)

    def _needs_backup(self, world: store.WorldInfo) -> bool:
        try:
            fp, _total, _n = store.fingerprint(world.path)
        except OSError:
            return True
        mine = store.snapshots_for(self.cfg["repo"], world.uid, world.path)
        return not mine or mine[0].fingerprint != fp

    # ------------------------------------------------------------ 自动备份目标
    def _auto_pick(self) -> tuple[list[store.WorldInfo], dict]:
        """参与自动备份的世界，以及「重名没法兜底」的名单。

        uid 是主要的键；换设备 / 重装后世界目录名会变，这时按**显示名**认回来
        （规则都在 `store.auto_matches`，别在这里另写一套）。
        """
        return store.auto_matches(self.all_worlds,
                                  self.cfg.get("auto_worlds"),
                                  self.cfg.get("auto_world_names"))

    def _auto_selected_uids(self) -> set[str]:
        return {w.uid for w in self._auto_pick()[0]}

    def _auto_name_only(self, picked: list[store.WorldInfo]) -> set[str]:
        """哪些世界是靠世界名（而不是 uid）认回来的 —— 界面上标一下。"""
        uids = {str(u) for u in (self.cfg.get("auto_worlds") or [])}
        return {w.uid for w in picked if w.uid not in uids}

    def _remember_auto_names(self, picked: list[store.WorldInfo]):
        """把命中的世界名记进配置，顺便丢掉已经代表不了任何世界的名字。

        名字只是给「uid 变了」准备的，所以只留真能落地的；存档目录整个不可用时
        （U 盘没插、根目录没探测到）不动它，免得白删一遍选择。
        """
        if not self.all_worlds:
            return
        names: list[str] = []
        seen: set[str] = set()
        for w in picked:
            key = store.name_key(w.name)
            if key and key not in seen:
                seen.add(key)
                names.append(" ".join(w.name.split()))
        self.cfg["auto_world_names"] = sorted(names)

    def _commit_auto(self, uids):
        """写入自动备份的世界选择：uid 列表 + 世界名列表一起维护。"""
        self.cfg["auto_worlds"] = sorted({str(u) for u in uids if str(u)})
        picked, _amb = self._auto_pick()
        self._remember_auto_names(picked)
        self._save_cfg_quiet()
        self._refresh_status()

    def _auto_targets(self) -> list[store.WorldInfo]:
        """参与自动备份的世界（uid 优先，换设备后按世界名认回来）。"""
        picked, _amb = self._auto_pick()
        return [w for w in picked if w.path]

    def _toggle_auto_current(self, on: bool):
        if not self.current:
            self.cb_auto.blockSignals(True)
            self.cb_auto.setChecked(False)
            self.cb_auto.blockSignals(False)
            return
        uids = set(self.cfg.get("auto_worlds") or [])
        if on:
            uids.add(self.current.uid)
        else:
            uids.discard(self.current.uid)
            # 这台设备上的世界是「按名字认回来」的，uid 本来就不在列表里，
            # 光删 uid 关不掉它 —— 得把名字也去掉（同名世界还有在备份的，
            # _commit_auto 会从命中结果里把它加回来）。
            key = store.name_key(self.current.name)
            self.cfg["auto_world_names"] = [
                n for n in (self.cfg.get("auto_world_names") or [])
                if store.name_key(n) != key
            ]
        self._commit_auto(uids)

    def _open_auto_chooser(self):
        picked, amb = self._auto_pick()
        dlg = AutoWorldsDialog(self.all_worlds, {w.uid for w in picked}, self,
                               ambiguous=amb, name_only=self._auto_name_only(picked))
        if dlg.exec() != QDialog.Accepted:
            return
        self._commit_auto(dlg.picked())
        self._sync_auto_checkbox()
        self._refresh_worlds(keep_selection=True)

    def _sync_auto_checkbox(self):
        self.cb_auto.blockSignals(True)
        on = bool(self.current and self.current.uid in self._auto_selected_uids())
        self.cb_auto.setChecked(on)
        self.cb_auto.setEnabled(bool(self.current))
        self.cb_auto.blockSignals(False)

    def _on_auto_tick(self):
        if not self.cfg["auto_enabled"] or self._worker or self._queue:
            return
        if not self._check_repo():
            self.lb_right.setText("仓库不在（U 盘没插？），本次自动备份已跳过")
            QTimer.singleShot(5000, self._set_idle)
            return
        for w in self._auto_targets():
            if not w.path or w.empty:
                continue
            if self.cfg["only_if_changed"] and not self._needs_backup(w):
                continue
            self._enqueue({"type": "backup", "world": w, "kind": "auto", "note": ""})

    # ------------------------------------------------------------ 定时清理
    def _save_cfg_quiet(self):
        try:
            cfgmod.save(self.cfg)
        except OSError:
            pass

    def _cleanup_due(self) -> bool:
        """到点没有？

        计时起点单独记在 `cleanup_baseline`（只在第一次写一次），`cleanup_last_at`
        只记**真正清理过**的时间 —— 这样面板上不会出现"没清过却显示清过"的假时间，
        而且每天开关程序也不会把计时重置掉（否则永远等不到 24 小时）。
        """
        if not self.cfg.get("cleanup_enabled"):
            return False
        now = datetime.now()
        base = (self.cfg.get("cleanup_last_at") or
                self.cfg.get("cleanup_baseline") or "")
        if not base:
            self.cfg["cleanup_baseline"] = now.isoformat(timespec="seconds")
            self._save_cfg_quiet()
            return False
        try:
            base_dt = datetime.fromisoformat(base)
        except ValueError:
            self.cfg["cleanup_baseline"] = now.isoformat(timespec="seconds")
            self._save_cfg_quiet()
            return False
        every = max(1, int(self.cfg.get("cleanup_interval_h") or 24)) * 3600
        return (now - base_dt).total_seconds() >= every

    def _mark_cleanup_done(self, when=None):
        self.cfg["cleanup_last_at"] = (when or datetime.now()).isoformat(timespec="seconds")
        self._save_cfg_quiet()

    def _on_cleanup_tick(self):
        if self._worker or self._queue:
            return                      # 正在备份/恢复，别去动仓库
        if not self._cleanup_due():
            return
        if not self._check_repo():
            return
        self._enqueue({"type": "cleanup", "manual": False})

    def _start_cleanup(self, manual: bool = False):
        if self._worker or self._queue:
            if manual:
                self.lb_right.setText("正在备份/恢复，等它做完再清理")
                QTimer.singleShot(4000, self._set_idle)
            return
        if not self._check_repo():
            if manual:
                QMessageBox.warning(
                    self, "仓库不可用",
                    f"找不到备份仓库：\n{self.cfg['repo']}\n\n"
                    "插好 U 盘（或换回本地目录）再清理。",
                )
            return
        self._enqueue({"type": "cleanup", "manual": manual})

    def _watch_game(self):
        running = proc.is_game_running(self.cfg["process_names"])
        if self._game_was_running and not running and self.cfg["backup_on_exit"]:
            QTimer.singleShot(6000, self._on_game_exit)
        self._game_was_running = running

    def _on_game_exit(self):
        if self._worker or self._queue:
            return
        if not self._check_repo():
            return
        targets = self._auto_targets()
        if not targets:
            return
        for w in targets:
            if not w.path or w.empty:
                continue
            if self.cfg["only_if_changed"] and not self._needs_backup(w):
                continue
            self._enqueue({"type": "backup", "world": w, "kind": "exit", "note": "游戏退出后自动备份"})
        if self.tray and self._queue:
            self.tray.showMessage(paths.APP_NAME, "游戏已退出，正在保存存档快照…",
                                  QSystemTrayIcon.Information, 3000)

    def _enqueue(self, job: dict):
        self._queue.append(job)
        self._pump()

    def _pump(self):
        if self._worker is not None:
            return
        while self._queue:
            job = self._queue.pop(0)
            if job["type"] == "backup":
                if not job["world"].path or not os.path.isdir(job["world"].path):
                    continue
                w = BackupWorker(job["world"], self.cfg["repo"], job["kind"], job["note"],
                                 self.cfg["compress_level"], self)
                w.progress.connect(self._on_progress)
                w.done.connect(self._on_backup_done)
                w.failed.connect(self._on_backup_failed)
                self._worker = w
                self._active_kind = job["kind"]
                self._set_busy(f"备份「{job['world'].name}」", 0, 1)
                w.start()
                return
            if job["type"] == "restore":
                w = RestoreWorker(job["snap"], job["target"], self.cfg["repo"], self,
                                  make_pre=job.get("make_pre", True),
                                  as_copy=False,
                                  copy_name=job.get("copy_name", ""),
                                  fill=job.get("fill", False))
                w.progress.connect(self._on_progress)
                w.done.connect(self._on_restore_done)
                w.failed.connect(self._on_restore_failed)
                self._worker = w
                self._active_kind = "restore"
                self._last_restore_target = job["target"]
                self._set_busy(f"恢复「{job['snap'].world_name}」", 0, 1)
                w.start()
                return
            if job["type"] == "cleanup":
                w = CleanupWorker(self.cfg["repo"], int(self.cfg["keep_auto"]), self,
                                  keep_days=int(self.cfg.get("keep_days") or 0))
                w.done.connect(self._on_cleanup_done)
                w.failed.connect(self._on_cleanup_failed)
                self._worker = w
                self._active_kind = "cleanup"
                self._cleanup_manual = bool(job.get("manual"))
                self._set_busy("清理旧自动存档", 0, 1)
                w.start()
                return
            if job["type"] == "check":
                w = CheckWorker(job.get("snap"), job.get("world_path", ""), True, self)
                w.progress.connect(lambda d, t: self._set_busy("体检中", d, t))
                w.done.connect(self._on_check_done)
                w.failed.connect(self._on_check_failed)
                self._worker = w
                self._active_kind = "check"
                self._set_busy("体检中", 0, 1)
                w.start()
                return
            if job["type"] == "import":
                w = ImportWorker(job["items"], job["root"], self)
                w.progress.connect(
                    lambda d, t, name: self._set_busy(f"导入「{name}」", d, t)
                )
                w.done.connect(self._on_import_done)
                w.failed.connect(self._on_import_failed)
                self._worker = w
                self._active_kind = "import"
                self._set_busy("导入存档", 0, 1)
                w.start()
                return
            if job["type"] == "export":
                w = ExportWorker(job["plan"], job["dest"], self)
                w.progress.connect(
                    lambda d, t, name: self._set_busy(f"导出「{name}」", d, t)
                )
                w.done.connect(self._on_export_done)
                w.failed.connect(self._on_export_failed)
                self._worker = w
                self._active_kind = "export"
                self._set_busy("导出存档", 0, 1)
                w.start()
                return
        self._set_idle()

    def _on_progress(self, done: int, total: int):
        self._set_busy(self._busy_label, done, total)

    def _finish_worker(self):
        if self._worker:
            self._worker.deleteLater()
        self._worker = None

    def _on_backup_done(self, snap):
        self._finish_worker()
        self.cfg["last_backup_at"] = datetime.now().strftime("%m-%d %H:%M")
        cfgmod.save(self.cfg)
        store.prune_snapshots(self.cfg["repo"], snap.uid, self.cfg["keep_auto"],
                              int(self.cfg.get("keep_days") or 0))
        self._refresh_worlds(keep_selection=True)
        flag = "" if snap.complete else "（不完整：拍的时候游戏在写存档，已重试仍对不上，优先用相邻的快照）"
        self.lb_right.setText(f"已备份「{snap.world_name}」 {store.human_size(snap.bytes_)}{flag}")
        if self.tray and not self.isVisible():
            self.tray.showMessage(
                paths.APP_NAME,
                f"已为「{snap.world_name}」保存快照（{store.human_size(snap.bytes_)}）"
                + ("" if snap.complete else "　注意：这份不完整"),
                QSystemTrayIcon.Information, 3000,
            )
        QTimer.singleShot(3500, self._set_idle)
        self._pump()

    # ------------------------------------------------------------ 清理结果
    def _on_cleanup_done(self, plan):
        self._finish_worker()
        self._mark_cleanup_done()
        if plan.count:
            # 被清掉的快照可能正被选中/勾着，先摘干净引用再刷列表，
            # 否则详情页和「批量删除」会拿着已经不存在的文件路径去点
            gone_stamp = {(s.uid, s.stamp) for s in plan.removed}
            gone_archive = {s.archive for s in plan.removed}
            if self.selected_snap and self.selected_snap.archive in gone_archive:
                self.selected_snap = None
            self.checked_snaps = {k for k in self.checked_snaps if k not in gone_stamp}
            self._refresh_worlds(keep_selection=True)
            msg = (f"已清理 {plan.count} 份最老的自动存档"
                   f"（{plan.worlds} 个世界），腾出 {store.human_size(plan.freed)}")
            self.lb_right.setText(msg)
            if self.tray and not self.isVisible():
                self.tray.showMessage(paths.APP_NAME, msg,
                                      QSystemTrayIcon.Information, 3000)
        elif self._cleanup_manual:
            self.lb_right.setText("自动存档都在保留份数内，没有需要清理的")
        QTimer.singleShot(4000, self._set_idle)
        self._pump()

    def _on_cleanup_failed(self, msg: str):
        self._finish_worker()
        self._set_idle()
        if self._cleanup_manual:
            QMessageBox.warning(
                self, "清理失败",
                f"{msg}\n\n仓库里的存档一份没动。如果是 U 盘，插好后可以再点「现在清理一次」。",
            )
        else:
            self.lb_right.setText(f"定时清理跳过：{msg}")
            QTimer.singleShot(6000, self._set_idle)
        self._pump()

    def _on_backup_failed(self, msg: str):
        self._finish_worker()
        self._set_idle()
        if msg == "已取消":
            self._pump()
            return
        # 自动备份失败不打断用户，只写状态栏；手动备份才弹窗
        if self._active_kind == "manual":
            QMessageBox.warning(self, "备份失败", msg)
        else:
            self.lb_right.setText(f"自动备份跳过：{msg}")
            QTimer.singleShot(6000, self._set_idle)
        self._pump()

    # ------------------------------------------------------------ 恢复流程
    def _preferred_root(self) -> str:
        roots = self._roots()
        if roots:
            return roots[0]
        return paths.preferred_save_root()

    def _restore_target(self, snap: store.Snapshot) -> str:
        """决定把快照写回哪里。**绝不能落到仓库目录里**（游戏看不到）。"""
        # 1) 同一个路径上的世界（最准）
        for w in self.all_worlds:
            if w.path and store.same_path(w.path, snap.source):
                return w.path
        # 2) 快照里记录的原路径
        man = store.read_manifest(snap)
        src = man.get("source") or snap.source
        if src:
            parent = os.path.dirname(src)
            if os.path.isdir(parent):
                return src
            # 换了电脑/新账号：父目录不在了，就用标准存档目录 + 原来的文件夹名
            base = self._preferred_root()
            name = os.path.basename(src.rstrip("\\/")) or snap.uid
            if base:
                return os.path.join(base, name)
        # 3) 目录名相同
        for w in self.all_worlds:
            if w.uid == snap.uid and w.path:
                return w.path
        # 4) 兜底：标准存档目录 + 目录名
        base = self._preferred_root()
        return os.path.join(base, snap.uid) if base else ""

    def _ask_restore_target(self, snap: store.Snapshot) -> str:
        """自动算不出目标时，让用户选一个存档目录。"""
        start = self._preferred_root()
        d = QFileDialog.getExistingDirectory(
            self, "选择存档目录（选到 minecraftWorlds 这一层）", start
        )
        if not d:
            return ""
        return os.path.join(os.path.normpath(d), snap.uid)

    def _restore(self, snap: store.Snapshot):
        if self._worker or self._queue:
            QMessageBox.information(self, "正在忙", "等当前任务完成再恢复，避免两个操作打架。")
            return
        if not self._check_repo():
            QMessageBox.warning(
                self, "仓库不可用",
                f"找不到备份仓库：\n{self.cfg['repo']}\n\n"
                "恢复前需要先把当前存档留底，所以仓库必须在。请插好 U 盘再试。",
            )
            return
        running = proc.running_game(self.cfg["process_names"])
        if running:
            QMessageBox.warning(
                self, "游戏正在运行",
                f"检测到 {running} 正在运行。\n\n"
                "游戏会持续写存档文件，此时恢复可能失败甚至损坏存档。\n"
                "请先完全退出游戏（包括启动器）再回来恢复。",
            )
            return
        target = self._restore_target(snap)
        if not target:
            target = self._ask_restore_target(snap)
            if not target:
                return
        copy_name = store.next_copy_name(
            {w.name for w in self.all_worlds}, snap.world_name or snap.uid
        )
        dlg = RestoreDialog(snap, target, self, copy_name=copy_name)
        if dlg.exec() != QDialog.Accepted or not dlg.mode:
            return
        dest = dlg.target_dir()
        if not dest:
            return
        is_fill = dlg.mode == RestoreDialog.FILL
        self._last_restore_new = is_fill
        self._last_copy_name = copy_name
        self._enqueue({
            "type": "restore",
            "snap": snap,
            "target": dest,
            "fill": is_fill,          # 灌进一个已登记的世界（保留它的身份）
            "make_pre": not is_fill,  # 灌入时由 fill 自己留底
            "copy_name": copy_name if is_fill else "",
        })

    def _on_restore_done(self, res: dict):
        self._finish_worker()
        self._set_idle()
        target = getattr(self, "_last_restore_target", "")
        # 恢复完立刻按"游戏加载存档"的标准复查一遍磁盘上的实际结果
        rep = store.check_world_dir(target) if target and os.path.isdir(target) else None
        self._refresh_worlds(keep_selection=True)

        pre = res.get("pre_snapshot")
        head = ("已经在游戏里新增了这个世界。"
                if getattr(self, "_last_restore_new", False) else
                "存档已经回到快照状态。")
        if rep is not None:
            head += {"ok": "　体检：√ 结构完整，可以启动游戏。",
                     "warn": f"　体检：! {rep.counts[1]} 处提醒，建议看一眼详情。",
                     "fail": f"　体检：× {rep.counts[2]} 处问题，建议回滚。"}[rep.verdict]
        lines = [head]
        if getattr(self, "_last_restore_new", False):
            nm = getattr(self, "_last_copy_name", "")
            lines.append(f"快照已经灌进：{os.path.basename(target)}")
            if nm:
                lines.append(f"游戏里会显示为「{nm}」。重启客户端就能看到。")
        if pre is not None:
            lines.append("恢复前的存档已留底（时间线里标记为「恢复前」），随时可以切回去。")
        if res.get("trash_note"):
            lines.append(res["trash_note"])
        if res.get("trash_dir"):
            lines.append(f"旧存档另存了一份在：{res['trash_dir']}（确认没问题后可手动删）")
        lines.append("进游戏前请确认游戏已完全退出过，否则它会把旧进度再写回来。")

        box = QMessageBox(self)
        box.setWindowTitle("恢复完成")
        box.setIcon(QMessageBox.Information if (rep is None or rep.verdict == "ok")
                    else QMessageBox.Warning)
        box.setText(head.split("　")[0])
        box.setInformativeText("\n".join(lines[1:]) if len(lines) > 1 else "")

        b_rollback = None
        b_detail = None
        if pre is not None and rep is not None and rep.verdict != "ok":
            b_rollback = box.addButton("回滚到恢复前", QMessageBox.DestructiveRole)
        if rep is not None:
            b_detail = box.addButton("看体检详情", QMessageBox.ActionRole)
        box.addButton("好", QMessageBox.AcceptRole)
        box.exec()

        clicked = box.clickedButton()
        if b_detail is not None and clicked is b_detail:
            CheckDialog(rep, self).exec()
        elif b_rollback is not None and clicked is b_rollback:
            pre_snap = pre
            self._enqueue({
                "type": "restore",
                "snap": pre_snap,
                "target": target,
                "make_pre": False,   # 回滚不再产生新的留底，避免刷屏
            })
            return
        self._pump()

    def _on_restore_failed(self, msg: str):
        self._finish_worker()
        self._set_idle()
        if msg != "已取消":
            QMessageBox.warning(self, "恢复失败", msg + "\n\n你的存档没有被改动。")
        self._pump()

    # ------------------------------------------------------------ 快照操作
    def _delete_snap(self, snap: store.Snapshot):
        r = QMessageBox.question(
            self, "删除快照",
            f"删除「{snap.world_name}」{snap.time_text} 的这份快照？\n\n"
            "快照会移入仓库的 .trash 文件夹，不直接销毁，但列表里不再显示。",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if r != QMessageBox.Yes:
            return
        was_selected = (self.selected_snap is not None
                        and self.selected_snap.stamp == snap.stamp
                        and self.selected_snap.uid == snap.uid)
        try:
            store.delete_snapshot(snap, self.cfg["repo"])
        except OSError as exc:
            QMessageBox.warning(self, "删除失败", str(exc))
            return
        if was_selected:
            self.selected_snap = None
        self._refresh_worlds(keep_selection=True)
        self.lb_right.setText("已删除 1 份快照（进了 .trash，可从仓库目录找回）")
        QTimer.singleShot(4000, self._set_idle)

    def _verify_snap(self, snap: store.Snapshot):
        ok, msg = store.verify_snapshot(snap)
        (QMessageBox.information if ok else QMessageBox.warning)(
            self, "校验结果", f"{snap.time_text} 的快照：{msg}"
        )

    def _check_snap(self, snap: store.Snapshot):
        if self._worker or self._queue:
            QMessageBox.information(self, "正在忙", "等当前任务完成再体检。")
            return
        self._enqueue({"type": "check", "snap": snap})

    def _check_current(self):
        if not self.current or not self.current.path:
            return
        if self._worker or self._queue:
            QMessageBox.information(self, "正在忙", "等当前任务完成再体检。")
            return
        self._enqueue({"type": "check", "world_path": self.current.path})

    def _on_check_done(self, rep):
        self._finish_worker()
        self._set_idle()
        CheckDialog(rep, self).exec()
        self._pump()

    def _on_check_failed(self, msg: str):
        self._finish_worker()
        self._set_idle()
        QMessageBox.warning(self, "体检失败", msg)
        self._pump()

    def _export_snap(self, snap: store.Snapshot):
        default = os.path.join(
            os.path.expanduser("~"), "Desktop",
            f"{snap.world_name}_{snap.stamp}.zip",
        )
        dest, _ = QFileDialog.getSaveFileName(self, "导出快照", default, "压缩包 (*.zip)")
        if not dest:
            return
        try:
            import shutil
            shutil.copy2(snap.archive, dest)
        except OSError as exc:
            QMessageBox.warning(self, "导出失败", str(exc))
            return
        QMessageBox.information(self, "已导出", f"已保存到：\n{dest}\n\n"
                                               "这个 zip 解压到存档目录就是一份完整世界。")

    def _edit_note(self, snap: store.Snapshot):
        dlg = QDialog(self)
        dlg.setWindowTitle("改备注")
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.addWidget(QLabel("给这份快照写个备注（比如「打完末影龙」）"))
        ed = QLineEdit(snap.note)
        lay.addWidget(ed)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("保存")
        bb.button(QDialogButtonBox.Ok).setObjectName("Primary")
        bb.button(QDialogButtonBox.Cancel).setText("取消")
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        lay.addWidget(bb)
        if dlg.exec() != QDialog.Accepted:
            return
        mp = os.path.splitext(snap.archive)[0] + ".json"
        try:
            import json
            with open(mp, "r", encoding="utf-8") as f:
                man = json.load(f)
            man["note"] = ed.text().strip()
            with open(mp, "w", encoding="utf-8") as f:
                json.dump(man, f, ensure_ascii=False, indent=2)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "保存失败", str(exc))
            return
        self._refresh_snaps()

    # ------------------------------------------------------------ 杂项
    def _open_save_root(self):
        root = self._preferred_root()
        if not root:
            QMessageBox.warning(self, "找不到存档目录", "先在设置里指定一个存档目录。")
            return
        try:
            os.makedirs(root, exist_ok=True)
            os.startfile(root)  # noqa: S606
        except OSError as exc:
            QMessageBox.warning(self, "打不开", f"{root}\n\n{exc}")

    def _choose_save_root(self):
        start = self._preferred_root()
        d = QFileDialog.getExistingDirectory(
            self, "选择存档目录（选到 minecraftWorlds 这一层）",
            os.path.dirname(start) if start else "",
        )
        if not d:
            return
        cand = os.path.join(d, "minecraftWorlds")
        root = cand if os.path.isdir(cand) else d
        try:
            os.makedirs(root, exist_ok=True)
        except OSError as exc:
            QMessageBox.warning(self, "目录不可用", f"{root}\n\n{exc}")
            return
        self.cfg["save_roots"] = [root]
        cfgmod.save(self.cfg)
        self._refresh_roots()
        self._refresh_worlds(keep_selection=False)

    def _import_zips(self):
        """新电脑/新号：把 U 盘里的 zip 装进一个（可能是空的）存档目录。"""
        if self._worker or self._queue:
            QMessageBox.information(self, "正在忙", "等当前任务完成再导入。")
            return
        rem = drives.removable_drives()
        start = rem[0].root if rem else (
            self.cfg["repo"] if os.path.isdir(self.cfg["repo"]) else os.path.expanduser("~")
        )
        files, _ = QFileDialog.getOpenFileNames(
            self, "选择要导入的存档包（可多选）", start,
            "存档包 (*.zip *.mcworld);;所有文件 (*.*)",
        )
        if not files:
            return
        dlg = ImportDialog(files, self._preferred_root(), self)
        if dlg.exec() != QDialog.Accepted:
            return
        root = dlg.target_root()
        if not root:
            QMessageBox.warning(self, "没填目录", "请选择一个存档目录。")
            return
        running = proc.running_game(self.cfg["process_names"])
        if running:
            QMessageBox.warning(
                self, "游戏正在运行",
                f"检测到 {running} 正在运行。\n\n"
                "游戏运行时会持续写存档目录，导入的文件夹可能被它当成临时世界或直接忽略。\n"
                "请先完全退出游戏再导入。",
            )
            return
        self._enqueue({"type": "import", "items": dlg.items(), "root": root})

    def _on_import_done(self, created: list):
        self._finish_worker()
        self._set_idle()
        self._refresh_roots()
        if self.view_mode != "save":
            self._switch_view("save")
        self._refresh_worlds(keep_selection=False)
        if created:
            w = next((x for x in self.all_worlds if store.same_path(x.path, created[0])), None)
            if w is not None:
                self.select_world(w)

        box = QMessageBox(self)
        box.setWindowTitle("导入完成")
        box.setIcon(QMessageBox.Information)
        box.setText(f"已装进 {len(created)} 个世界")
        lines = []
        for p in created[:6]:
            rep = store.check_world_dir(p)
            mark = {"ok": "√", "warn": "!", "fail": "×"}[rep.verdict]
            lines.append(f"{mark} {rep.world_name or os.path.basename(p)}")
        if len(created) > 6:
            lines.append(f"…… 还有 {len(created) - 6} 个")
        lines.append("")
        lines.append("启动游戏看世界列表（游戏要先完全退出过）。")
        lines.append("要是没出现：游戏里新建一个空世界 → 完全退出 → 用「恢复 → 覆盖指定世界」灌进去。")
        box.setInformativeText("\n".join(lines))
        b_open = box.addButton("打开存档目录", QMessageBox.ActionRole)
        box.addButton("好", QMessageBox.AcceptRole)
        box.exec()
        if box.clickedButton() is b_open:
            self._open_save_root()
        self._pump()

    def _on_import_failed(self, msg: str):
        self._finish_worker()
        self._set_idle()
        if msg != "已取消":
            QMessageBox.warning(self, "导入失败", msg)
        self._pump()

    def _on_recheck_repo(self):
        if self._check_repo():
            self._refresh_worlds(keep_selection=True)
            self.lb_right.setText("仓库已恢复可用")
        else:
            self.lb_right.setText("还是找不到仓库，确认 U 盘插好或换回本地目录")
        QTimer.singleShot(3500, self._set_idle)

    def _export_all(self):
        if not self._check_repo():
            QMessageBox.warning(
                self, "仓库不可用",
                f"找不到备份仓库：\n{self.cfg['repo']}\n\n"
                "如果它在 U 盘上，请先插好 U 盘再导出。",
            )
            return
        snaps = store.list_snapshots(self.cfg["repo"])
        if not snaps:
            QMessageBox.information(
                self, "还没有快照",
                "仓库里一份快照都没有，先在主界面点「立即备份」，然后再导出。",
            )
            return
        by_world: dict[str, list[store.Snapshot]] = {}
        for s in snaps:
            by_world.setdefault(s.uid, []).append(s)

        rem = drives.removable_drives()
        default = rem[0].root if rem else os.path.join(os.path.expanduser("~"), "Desktop")
        dlg = ExportDialog(by_world, default, self)
        if dlg.exec() != QDialog.Accepted:
            return

        plan = dlg.plan()
        if not plan:
            return
        dest = dlg.target_dir()
        need = sum(int(p["bytes"]) for p in plan)
        free = drives.free_bytes(dest)
        if free and need > free * 0.98:
            QMessageBox.warning(
                self, "空间不够",
                f"要导出 {store.human_size(need)}，目标位置只剩 {store.human_size(free)}。\n"
                "换个盘，或者选「每个世界最新一份」。",
            )
            return
        fat_warn = drives.warn_fat32(dest, max(int(p["bytes"]) for p in plan))
        if fat_warn:
            r = QMessageBox.warning(self, "U 盘格式提醒", fat_warn + "\n\n仍然继续导出？",
                                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if r != QMessageBox.Yes:
                return
        self._enqueue({"type": "export", "plan": plan, "dest": dest})

    def _on_export_done(self, dest: str, count: int, total: int):
        self._finish_worker()
        self._set_idle()
        box = QMessageBox(self)
        box.setWindowTitle("导出完成")
        box.setIcon(QMessageBox.Information)
        box.setText(f"已导出 {count} 份快照（{store.human_size(total)}）")
        box.setInformativeText(
            f"位置：\n{dest}\n\n"
            "同目录下有一份《存档清单与恢复说明.txt》，写了每个 zip 对应的世界和时间。\n"
            "现在可以安全弹出 U 盘了。"
        )
        b_open = box.addButton("打开文件夹", QMessageBox.ActionRole)
        box.addButton("好", QMessageBox.AcceptRole)
        box.exec()
        if box.clickedButton() is b_open:
            try:
                os.startfile(dest)  # noqa: S606
            except OSError:
                pass
        self._pump()

    def _on_export_failed(self, msg: str):
        self._finish_worker()
        self._set_idle()
        if msg != "已取消":
            QMessageBox.warning(
                self, "导出失败",
                f"{msg}\n\nU 盘是否被拔掉了？已经复制过去的文件不会自动删除，可以手动清理。",
            )
        self._pump()

    def _open_repo(self):
        if not self._ensure_repo_dir():
            QMessageBox.warning(
                self, "仓库不可用",
                f"找不到备份仓库：\n{self.cfg['repo']}\n\n"
                "如果它在 U 盘上，请先插好 U 盘；也可以在设置里换回本地目录。",
            )
            return
        os.startfile(self.cfg["repo"])  # noqa: S606

    def _open_feedback(self):
        """报问题。带上当前扫到的世界和最新日志，用户自己决定发不发。"""
        FeedbackDialog(self.cfg, self.all_worlds, parent=self).exec()

    # ------------------------------------------------------------ 自动更新
    def _maybe_show_update_done(self):
        """更新装好后的第一次启动，弹「已更新到 vX」+ 改动内容。

        两条路都能到这一步：
        - 自动更新：下载完写了 update_state.json，这里读出说明直接弹
        - 手动覆盖安装：没有本地记录，但 config.last_run_version 比当前旧
          → 同样弹窗，说明从 GitHub 异步拉，拉到后回填
        弹过或没有更新就把 last_run_version 刷成当前版本，保证只弹一次。
        """
        target = None
        notes = None
        page = ""

        st = updater.read_pending()
        if st:
            updater.clear_pending()
            t = str(st.get("target") or "")
            if t and updater.parse_version(paths.APP_VERSION) >= updater.parse_version(t):
                target = t
                notes = str(st.get("notes") or "")
                page = str(st.get("page") or "")
            elif t:
                QMessageBox.information(
                    self, "上次更新没有装完",
                    f"现在还是 v{paths.APP_VERSION}，目标版本 v{t} 没装上。\n\n"
                    "通常是安装包被拦了（杀毒软件）或装到一半取消。可以再检查一次更新，"
                    f"或者到发布页手动下载：\n{updater.RELEASES_PAGE}",
                )
                self._touch_last_run_version()
                return

        if target is None:
            last = str(self.cfg.get("last_run_version") or "")
            if not last:
                # 首次带此功能运行：config 里没有历史。安装版看安装器留下的
                # 旧版本号（覆盖安装前抢出来的），能判断出"这是一次升级"
                last = updater.prev_installed_version()
            if last and updater.is_newer(paths.APP_VERSION, last):
                target = paths.APP_VERSION          # 手动装的新版，说明待拉取
                page = updater.RELEASES_PAGE

        self._touch_last_run_version()
        updater.clear_prev_version()                # 用完即弃，弹窗只弹一次
        if target is None:
            return

        if notes is not None:
            UpdateNotesDialog(target, updater.notes_plain(notes), page, self).exec()
            return

        dlg = UpdateNotesDialog(target, "正在获取更新说明…", page, self)
        self._notes_fetch = FetchNotesWorker(target, self)
        self._notes_fetch.done.connect(dlg.set_notes)   # 对话框关掉自动断连，不会调到已删对象
        self._notes_fetch.start()
        dlg.exec()

    def _touch_last_run_version(self):
        if self.cfg.get("last_run_version") != paths.APP_VERSION:
            self.cfg["last_run_version"] = paths.APP_VERSION
            try:
                cfgmod.save(self.cfg)
            except OSError:
                pass

    def _maybe_auto_check_update(self):
        if not updater.can_self_update():
            return
        if not updater.should_check(self.cfg):
            return
        self._check_updates(manual=False)

    def _check_updates(self, manual: bool = False):
        if self._update_worker is not None:
            if manual:
                self.lb_right.setText("正在检查更新，稍等…")
            return
        if not updater.can_self_update():
            if manual:
                QMessageBox.information(
                    self, "这个版本不支持自动更新",
                    "免安装版（zip）请到发布页下载新版压缩包，解压覆盖即可。\n\n"
                    f"{updater.RELEASES_PAGE}",
                )
            return
        self._update_worker = UpdateCheckWorker(self)
        self._update_worker.done.connect(
            lambda info: self._on_update_checked(info, manual))
        self._update_worker.failed.connect(
            lambda msg: self._on_update_failed(msg, manual))
        self._update_worker.finished.connect(self._on_update_worker_done)
        self._update_worker.start()
        if manual:
            self.lb_right.setText(f"正在检查更新（当前 v{paths.APP_VERSION}）…")

    def _on_update_worker_done(self):
        self._update_worker = None

    def _on_update_failed(self, msg: str, manual: bool):
        if manual:
            QMessageBox.information(
                self, "检查更新失败",
                f"{msg}\n\n不影响备份和恢复，过一会儿再试就行。",
            )
        self._set_idle()

    def _on_update_checked(self, info, manual: bool):
        updater.mark_checked(self.cfg)
        try:
            cfgmod.save(self.cfg)
        except OSError:
            pass
        if info is None:
            if manual:
                QMessageBox.information(
                    self, "已是最新版本", f"当前 v{paths.APP_VERSION}，没有更新的版本。")
            self._set_idle()
            return
        if not manual and updater.skipped_today(self.cfg, info.version):
            return
        self._prompt_update(info)

    def _prompt_update(self, info):
        box = QMessageBox(self)
        box.setWindowTitle("发现新版本")
        box.setIcon(QMessageBox.Information)
        box.setText(f"v{info.version} 已发布（当前 v{paths.APP_VERSION}）")
        size = f"{info.size / 1048576:.1f} MB" if info.size else "约 27 MB"
        box.setInformativeText(
            f"更新包 {size}。点「立即更新」会自动下载并安装，程序会关闭一次，"
            "装完重新打开就能看到新版本。存档和备份不受影响。")
        b_now = box.addButton("立即更新", QMessageBox.AcceptRole)
        b_later = box.addButton("稍后", QMessageBox.RejectRole)
        b_note = box.addButton("看看改了什么", QMessageBox.ActionRole)
        box.exec()
        hit = box.clickedButton()
        if hit is b_note:
            UpdateNotesDialog(info.version, updater.notes_plain(info.notes),
                              info.page, self).exec()
            return
        if hit is b_now:
            self._start_update(info)
            return
        updater.mark_skipped(self.cfg, info.version)
        try:
            cfgmod.save(self.cfg)
        except OSError:
            pass
        self._set_idle()

    def _start_update(self, info):
        if self._worker or self._queue:
            QMessageBox.information(self, "正在忙", "等当前备份 / 恢复结束再更新，别中途换文件。")
            return
        self._update_info = info
        self._update_cancelled = False
        dlg = QProgressDialog("正在下载更新…", "取消", 0, 100, self)
        dlg.setWindowTitle("更新 · 方块云匣")
        dlg.setWindowModality(Qt.WindowModal)
        dlg.setMinimumDuration(0)
        dlg.setValue(0)
        dlg.canceled.connect(self._cancel_update_download)
        self._update_dlg = dlg

        import tempfile
        self._update_dl = UpdateDownloadWorker(info, tempfile.gettempdir(), self)
        self._update_dl.progress.connect(self._on_update_progress)
        self._update_dl.done.connect(self._on_update_downloaded)
        self._update_dl.failed.connect(self._on_update_download_failed)
        self._update_dl.finished.connect(self._on_update_download_done)
        self._update_dl.start()

    def _on_update_progress(self, done: int, total: int):
        if self._update_dlg is None:
            return
        pct = int(done * 100 / max(1, total))
        self._update_dlg.setValue(min(99, pct))
        self._update_dlg.setLabelText(
            f"正在下载更新… {done / 1048576:.1f} / {total / 1048576:.1f} MB")

    def _cancel_update_download(self):
        self._update_cancelled = True
        if self._update_dl is not None:
            self._update_dl.cancel()
            if self._update_dlg is not None:
                self._update_dlg.setLabelText("正在取消…")

    def _on_update_download_done(self):
        self._update_dl = None

    def _on_update_download_failed(self, msg: str):
        if self._update_dlg is not None:
            self._update_dlg.close()
            self._update_dlg = None
        if self._update_cancelled:
            self._update_cancelled = False
            self.lb_right.setText("已取消更新")
            QTimer.singleShot(4000, self._set_idle)
            return
        box = QMessageBox(QMessageBox.Warning, "更新没有下完",
                          f"{msg}\n\n也可以现在打开发布页手动下载。", parent=self)
        btn_retry = box.addButton("再试一次", QMessageBox.ActionRole)
        btn_page = box.addButton("打开发布页", QMessageBox.ActionRole)
        box.addButton("先不更新", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is btn_retry:
            self._check_updates(manual=True)
        elif box.clickedButton() is btn_page:
            QDesktopServices.openUrl(QUrl(updater.RELEASES_PAGE))

    def _on_update_downloaded(self, path: str):
        if self._update_dlg is not None:
            self._update_dlg.setValue(100)
            self._update_dlg.close()
            self._update_dlg = None
        info = self._update_info
        if info is None:
            return
        updater.write_pending(info)
        try:
            updater.spawn_installer(path)
        except updater.UpdateError as exc:
            updater.clear_pending()
            QMessageBox.warning(
                self, "更新没能启动",
                f"{exc}\n\n可以到发布页手动下载：\n{info.page}")
            return
        # 安装包要替换正在运行的 exe：先放出单实例锁再退出，安装器延迟 3 秒启动
        self._release_mutex()
        os._exit(0)

    def _release_mutex(self):
        try:
            import sys
            mod = sys.modules.get("__main__")
            fn = getattr(mod, "release_single_instance", None)
            if fn:
                fn()
        except Exception:                                # noqa: BLE001
            pass

    def _delete_current_world(self):
        """存档库：把选中的这个世界从存档目录删掉（先移进仓库回收站）。

        只动本地那一份，仓库里的快照一份不碰 —— 删完这个世界在存档库里会变成
        「已不在存档目录（备份还在）」，想回来随时能恢复。
        """
        w = self.current
        if w is None or not w.path:
            return
        if self._worker or self._queue:
            QMessageBox.information(self, "正在忙", "等当前任务（备份/恢复）完成再删。")
            return
        if not os.path.isdir(w.path):
            QMessageBox.information(
                self, "找不到这个世界",
                f"目录已经不在了：\n{w.path}\n\n点「刷新」重新扫一遍。",
            )
            return
        if not self.repo_ok:
            QMessageBox.warning(
                self, "仓库不可用，先不删",
                "删除是先把这个世界移进仓库的 .trash，现在仓库读不到，"
                "移过去就等于直接丢了。\n\n"
                f"仓库：{self.cfg['repo']}\n"
                "如果它在 U 盘上，先插好 U 盘再删；只想彻底删掉的话，"
                "也可以点「打开目录」自己删文件夹。",
            )
            return

        backups = len(self.snap_index.get(w.uid, []))
        running = proc.running_game(self.cfg["process_names"])
        if running:
            # 游戏开着删世界：客户端可能当场把目录写回来，或者干脆崩在写盘上
            QMessageBox.warning(
                self, "游戏还开着",
                f"检测到 {running} 正在运行。\n\n"
                "游戏开着的时候删世界，客户端有可能立刻把它写回来，也可能报错崩掉。\n"
                "先把游戏完全退出，再回来删。",
            )
            return
        text = delete_world_text(w, backups)
        if not self._confirm_delete_world(w, backups, text):
            return

        try:
            dest = store.trash_world(w.path, self.cfg["repo"])
        except OSError as exc:
            QMessageBox.warning(
                self, "没删掉",
                f"「{w.name}」移不进回收站：\n{exc}\n\n"
                "常见原因：游戏正开着、文件被杀毒软件锁住、仓库所在磁盘写满。\n"
                "关掉游戏后重试一次即可。",
            )
            return

        self.cfg["selected_uid"] = ""
        cfgmod.save(self.cfg)
        self._refresh_worlds(keep_selection=False)
        self.lb_right.setText(
            f"已删除「{w.name}」，移进回收站（备份还在，可还原）"
        )
        QTimer.singleShot(6000, self._set_idle)
        log_text = f"删除世界「{w.name}」 {w.path} -> {dest}"
        self._log_popup(log_text)

    def _confirm_delete_world(self, w: store.WorldInfo, backups: int, text: str) -> bool:
        """删世界的最后一道确认。

        按钮写死中文「删除 / 取消」而不是标准 Yes/No：一是这个操作不可轻点，
        二是标准按钮的文字要靠 Qt 翻译包，缺翻译时会显示成英文。
        默认焦点和 Esc 都落在「取消」上。
        """
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Question if backups else QMessageBox.Warning)
        box.setWindowTitle("删除这个世界")
        box.setText(text)
        b_del = box.addButton("删除", QMessageBox.DestructiveRole)
        b_no = box.addButton("取消", QMessageBox.RejectRole)
        box.setDefaultButton(b_no)
        box.setEscapeButton(b_no)
        box.exec()
        return box.clickedButton() is b_del

    def _open_world_dir(self):
        if self.current and self.current.path and os.path.isdir(self.current.path):
            os.startfile(self.current.path)  # noqa: S606

    def _reveal(self, path: str):
        try:
            import subprocess
            subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
        except OSError:
            pass

    # ------------------------------------------------------------ 主题
    def _sync_theme_button(self):
        light = current_theme() == "light"
        self.btn_theme.setText("深色" if light else "浅色")
        self.btn_theme.setToolTip(
            "现在是浅色配色，点一下换成深色" if light
            else "现在是深色配色，点一下换成浅色（白底黑字，白天看着更清楚）"
        )

    def _toggle_theme(self):
        self._apply_theme("light" if current_theme() == "dark" else "dark")

    def _apply_theme(self, name: str) -> None:
        """换配色：改全局调色板 → 重上样式表 → 重建界面。

        为什么非得重建：各控件的内联样式（徽标底色、红字按钮、提示条描边）是
        构造时把 P 里的颜色拼成字符串设进去的，事后调色板变了它们不会自己刷新。
        重建 central widget 是最省事、也最不会漏的做法；窗口本身和定时器、
        托盘图标都原地保留，所以后台备份不受影响。
        """
        name = set_theme(name)
        self.cfg["theme"] = name
        self._save_cfg_quiet()
        inst = QApplication.instance()
        if inst is not None:
            inst.setStyleSheet(build_qss(P, assets.ensure(name)))
        self._rebuild_ui()
        self._sync_theme_button()

    def _rebuild_ui(self) -> None:
        # 旧控件马上要销毁，先把它带出来的弹层收掉，别留下不会消失的空框
        try:
            popup_guard.hide_all_popups()
        except Exception:
            pass
        old = self.centralWidget()
        if old is not None:
            # 先摘掉父级：setCentralWidget 会连带删掉旧的 central widget，
            # 那时局部变量就成了野指针，再 deleteLater 会崩。
            old.setParent(None)
        self.setCentralWidget(None)
        self._build_ui()
        if old is not None:
            old.deleteLater()
        # 重建后控件都是默认态，把用户当前的视图和勾选状态放回去
        self.btn_view_save.setChecked(self.view_mode == "save")
        self.btn_view_lib.setChecked(self.view_mode == "lib")
        self.cb_root.setVisible(self.view_mode == "save")
        self.btn_manage.setChecked(self.manage_mode)
        self._check_repo()
        self._refresh_worlds(keep_selection=True)
        self._refresh_status()

    def _open_settings(self):
        dlg = SettingsDialog(self.cfg, self)
        if dlg.exec() != QDialog.Accepted:
            return
        new = dlg.result_cfg()
        old_keep = int(self.cfg.get("keep_auto") or 0)
        try:
            os.makedirs(new["repo"], exist_ok=True)
        except OSError as exc:
            QMessageBox.warning(self, "仓库不可用", f"无法创建仓库目录：\n{exc}")
            return
        self.cfg = new
        cfgmod.save(self.cfg)
        self._apply_auto_timer()
        self._check_repo()
        self._refresh_roots()
        self._refresh_worlds(keep_selection=True)
        self._refresh_status()
        # 点了「现在清理一次」，或者把保留份数调小了 → 立刻按新规矩清一遍
        if dlg.cleanup_now or new["keep_auto"] < old_keep:
            self._start_cleanup(manual=dlg.cleanup_now)

    def _apply_auto_timer(self):
        if self.cfg["auto_enabled"]:
            self.auto_timer.start(int(self.cfg["auto_interval_min"]) * 60 * 1000)
        else:
            self.auto_timer.stop()

    def _show_main(self):
        if self.isMinimized():
            self.showNormal()
        else:
            self.show()
        self.raise_()
        self.activateWindow()
        try:
            import ctypes
            ctypes.windll.user32.SetForegroundWindow(int(self.winId()))
        except Exception:
            pass

    def _quit_app(self):
        self._really_quit = True
        
        try:
            cfgmod.save(self.cfg)
        except OSError:
            pass
        if self._worker:
            self._worker.cancel()
            self._worker.wait(3000)
        if self.tray:
            self.tray.hide()
            self.tray.setContextMenu(None)
            self.tray = None
        QApplication.quit()

    def nativeEvent(self, event_type, message):
        try:
            import ctypes
            from ctypes import wintypes
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == WM_WAKE:
                self._show_main()
                return True, 0
        except Exception:
            pass
        return super().nativeEvent(event_type, message)

    def closeEvent(self, event):
        self.cfg["window"] = {"w": self.width(), "h": self.height()}
        if self.current:
            self.cfg["selected_uid"] = self.current.uid
        try:
            cfgmod.save(self.cfg)
        except OSError:
            pass
        if self._really_quit or not self.tray:
            event.accept()
            return
        event.ignore()
        # 弹层（菜单 / 下拉 / 提示）都是独立顶层窗口，不会跟着主窗口一起藏起来。
        # 先主动收一遍再藏，否则屏幕上会留一块点得动的空框。
        try:
            popup_guard.hide_all_popups()
        except Exception:
            pass
        self.hide()
        try:
            popup_guard.hide_desynced(self._log_popup)
        except Exception:
            pass
        if not self._tray_hinted:
            self._tray_hinted = True
            self.tray.showMessage(
                paths.APP_NAME,
                "已缩到托盘，继续在后台自动备份。右键托盘图标可以退出。",
                QSystemTrayIcon.Information, 4000,
            )
