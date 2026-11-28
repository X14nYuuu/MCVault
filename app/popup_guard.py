"""方块云匣 - 孤儿弹层清理

Qt 的菜单 / 下拉 / 提示在 Windows 上都是独立的顶层窗口，类名带 `SaveBits`
（`QWindowPopupDropShadowSaveBits` / `QWindowToolTipSaveBits`…）。这些窗口有个共同点：
**置顶、不抢焦点、而且会吃掉落在它上面的鼠标点击**。

一旦某次弹层在「父窗口正在销毁」的途中被打断，就会留下一个 Qt 已经不管、但 Windows
还挂着的窗口：透明的空框，浮在最上层，点它没反应，也不肯消失 —— 用户看到的是一块
点不动的死区（本项目里真实出现过：`恢复这份快照` 里「覆盖指定世界」的下拉，417×310，
正好是下拉弹层的尺寸）。

这里做的事很小：定期把「本进程内、类名像 Qt 弹层、但已经找不到对应 QWindow」的窗口
销毁掉。Qt 自己都不认它了，销毁是安全的；活着的弹层（菜单、下拉、正在显示的提示）
都有 QWindow，一律不碰。

另外：提示窗口正常 10 秒内会自己消失，超过 20 秒还挂着就是卡住了，这时用
`QToolTip.hideText()` 收掉（不销毁窗口，Qt 下次还能复用）。
"""
from __future__ import annotations

import ctypes
import os
import time
from ctypes import wintypes

# Qt 弹层窗口的类名特征。别写成完整类名 —— 里面带 Qt 版本号（Qt6120…），升级就变。
_POPUP_HINTS = ("SaveBits",)
_TIP_HINT = "ToolTip"

# 提示窗口挂多久算卡住（正常 ≤10 秒）
TIP_STUCK_SECONDS = 20.0


def _user32():
    return ctypes.windll.user32


def popup_windows() -> list[tuple[int, str, bool]]:
    """本进程里所有「类名像 Qt 弹层」的顶层窗口：[(hwnd, 类名, 是否可见)]。"""
    if os.name != "nt":
        return []
    u = _user32()
    me = os.getpid()
    out: list[tuple[int, str, bool]] = []
    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd, _lparam):
        pid = wintypes.DWORD()
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value != me:                 # 只碰自己的窗口
            return True
        buf = ctypes.create_unicode_buffer(256)
        u.GetClassNameW(hwnd, buf, 256)
        cls = buf.value
        if any(h in cls for h in _POPUP_HINTS):
            out.append((int(hwnd), cls, bool(u.IsWindowVisible(hwnd))))
        return True

    u.EnumWindows(WNDENUMPROC(_cb), 0)
    return out


def owned_windows() -> set[int]:
    """Qt 还认得的窗口句柄（QWindow 存在）。"""
    try:
        from PySide6.QtGui import QGuiApplication
    except Exception:
        return set()
    app = QGuiApplication.instance()
    if app is None:
        return set()
    out: set[int] = set()
    for w in app.allWindows():
        try:
            out.add(int(w.winId()))
        except RuntimeError:                # 正在销毁的 QWindow
            continue
    return out


def qt_visibility() -> dict[int, bool]:
    """{句柄: Qt 认为它是否可见}。

    只收「Qt 还认得」的窗口；不认得的走 `sweep()` 销毁。
    """
    try:
        from PySide6.QtGui import QGuiApplication
    except Exception:
        return {}
    app = QGuiApplication.instance()
    if app is None:
        return {}
    out: dict[int, bool] = {}
    for w in app.allWindows():
        try:
            out[int(w.winId())] = w.isVisible()
        except RuntimeError:
            continue
    return out


def desynced_shadows(qt_vis: dict[int, bool] | None = None) -> list[tuple[int, str]]:
    """Qt 说「已隐藏」、系统却还显示着的弹层窗口。

    比 `stray_windows()` 更细一层：那种窗口 Qt 的 QWindow 还在（所以 sweep 会
    把它当成活弹层跳过），但 `isVisible()` 已经是 False —— 只是底层 HWND 的
    `WS_VISIBLE` 没被清掉。

    成因：Qt 的弹层影子窗口（`QWindowPopupDropShadowSaveBits`）收起时会先跑一段
    淡出动画，动画没跑完窗口就被连带隐藏 / 父窗口进了托盘，`hide` 那一步就丢了。
    结果是屏幕上留一块点得动、但不该存在的空框 —— 本项目两次都是它。

    `qt_vis` 可以外部传进来（测试用）；不传就自己问 Qt。
    """
    qt = qt_visibility() if qt_vis is None else qt_vis
    if not qt:
        return []
    return [(hwnd, cls) for hwnd, cls, vis in popup_windows()
            if vis and hwnd in qt and not qt[hwnd]]


def hide_desynced(log=None, qt_vis: dict[int, bool] | None = None) -> int:
    """把「Qt 已隐藏、系统还在显示」的弹层窗口按下去，返回按掉几个。

    只动可见性，不销毁窗口：Qt 那边还要复用它，销毁反而会让下次展开出问题。
    """
    if os.name != "nt":
        return 0
    u = _user32()
    fixed = 0
    for hwnd, cls in desynced_shadows(qt_vis):
        try:
            u.ShowWindow(hwnd, 0)          # SW_HIDE
            if u.IsWindowVisible(hwnd):    # 没按下去就别记账
                continue
        except Exception:
            continue
        fixed += 1
        if log:
            try:
                log(f"按掉一个没跟着收起的弹层：hwnd={hwnd} class={cls}")
            except Exception:
                pass
    return fixed


def hide_all_popups() -> int:
    """主动收掉当前所有可见的弹层（菜单 / 下拉 / 提示），返回收了几个。

    用在「主窗口要藏起来」的时机：弹层是独立顶层窗口，不会跟着父窗口一起藏，
    留在屏幕上就是那块白框。
    """
    try:
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QGuiApplication
    except Exception:
        return 0
    app = QGuiApplication.instance()
    if app is None:
        return 0
    n = 0
    for w in list(app.allWindows()):
        try:
            if w.type() in (Qt.Popup, Qt.ToolTip) and w.isVisible():
                w.setVisible(False)
                n += 1
        except RuntimeError:
            continue
    return n



def stray_windows(owned: set[int] | None = None) -> list[tuple[int, str, bool]]:
    """Qt 已经不管、但 Windows 还挂着的弹层窗口。

    `owned` 可以外部传进来（测试用）；不传就自己问 Qt。
    """
    live = owned_windows() if owned is None else owned
    return [w for w in popup_windows() if w[0] not in live]


def sweep(log=None, owned: set[int] | None = None) -> int:
    """销毁孤儿弹层窗口，返回清掉几个。`log` 是可选的回调，用来记日志。"""
    killed = 0
    for hwnd, cls, vis in stray_windows(owned):
        try:
            if not _user32().DestroyWindow(hwnd):
                continue
        except Exception:
            continue
        killed += 1
        if log:
            try:
                log(f"清掉一个脱管的弹层窗口：hwnd={hwnd} class={cls} visible={vis}")
            except Exception:
                pass
    return killed


class TipWatchdog:
    """盯住「显示超过 20 秒的提示窗口」，那说明它卡住了。

    每次 `tick()` 调一次就行（主窗口的定时器里）。
    """

    def __init__(self, limit: float = TIP_STUCK_SECONDS):
        self.limit = limit
        self._seen: dict[int, float] = {}

    def tick(self, now: float | None = None, owned: set[int] | None = None) -> int:
        ts = time.monotonic() if now is None else now
        live = owned_windows() if owned is None else owned
        stuck = 0
        alive: set[int] = set()
        for hwnd, cls, vis in popup_windows():
            if _TIP_HINT not in cls or not vis or hwnd not in live:
                continue
            alive.add(hwnd)
            first = self._seen.setdefault(hwnd, ts)
            if ts - first >= self.limit:
                stuck += 1
        self._seen = {h: t for h, t in self._seen.items() if h in alive}
        if stuck:
            try:
                from PySide6.QtWidgets import QToolTip
                QToolTip.hideText()
            except Exception:
                pass
        return stuck
