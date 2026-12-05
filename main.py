"""方块云匣 - 入口（单实例 + 异常兜底）"""
from __future__ import annotations

import ctypes
import os
import sys
import traceback
from ctypes import wintypes

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

MUTEX_NAME = r"Local\CubeVault.MC.Save.SingleInstance.v1"
WM_WAKE = 0x8000 + 1
_mutex_handle = None


def acquire_single_instance() -> bool:
    """拿不到锁就返回 False；任何异常一律放行（保护机制不能挡用户）。"""
    global _mutex_handle
    try:
        # 必须 use_last_error=True + get_last_error()：用 windll + GetLastError() 时，
        # 两次调用之间 Python 内部的分配可能把"最后一个错误"冲掉，
        # 结果第二个实例以为自己拿到了锁 —— 就会同时开两个窗口抢同一个仓库。
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateMutexW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
        k32.CreateMutexW.restype = wintypes.HANDLE
        h = k32.CreateMutexW(None, True, MUTEX_NAME)
        err = ctypes.get_last_error()
        if not h:
            return True
        if err == 183:  # ERROR_ALREADY_EXISTS
            k32.CloseHandle(h)
            return False
        _mutex_handle = h
        return True
    except Exception:
        return True


def release_single_instance():
    global _mutex_handle
    try:
        if _mutex_handle:
            ctypes.windll.kernel32.CloseHandle(_mutex_handle)
            _mutex_handle = None
    except Exception:
        pass


def _pids_of(names: set[str]) -> set[int]:
    TH32CS_SNAPPROCESS = 0x00000002
    MAX_PATH = 260
    INVALID = ctypes.c_void_p(-1).value

    class PE32(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
            ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.CHAR * MAX_PATH),
        ]

    out: set[int] = set()
    try:
        k32 = ctypes.windll.kernel32
        k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        if not snap or snap == INVALID:
            return out
        try:
            e = PE32()
            e.dwSize = ctypes.sizeof(PE32)
            ok = k32.Process32First(snap, ctypes.byref(e))
            while ok:
                try:
                    nm = e.szExeFile.decode("mbcs", "ignore").lower()
                except Exception:
                    nm = ""
                if nm in names:
                    out.add(int(e.th32ProcessID))
                ok = k32.Process32Next(snap, ctypes.byref(e))
        finally:
            k32.CloseHandle(snap)
    except Exception:
        pass
    return out


APP_TITLE_HINT = "方块云匣"


def wake_existing() -> None:
    """把已经在跑的实例叫醒：先发消息让 Qt 自己 show，再直接 ShowWindow 兜底。

    只发消息不够 —— 目标窗口一旦没处理这条消息（旧版本没实现 nativeEvent），
    用户看到的就是「双击启动没反应、托盘里也没有图标」，既打不开也退不掉。
    ShowWindow 不需要目标程序配合，只要找到 HWND 就一定能把窗口显示出来。
    """
    try:
        user32 = ctypes.windll.user32
        pids = _pids_of({"python.exe", "pythonw.exe", "方块云匣.exe"})
        pids.discard(os.getpid())
        if not pids:
            return
        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
        hits: list[int] = []

        def cb(hwnd, _lparam):
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value not in pids:
                return True
            user32.PostMessageW(hwnd, WM_WAKE, 0, 0)
            n = user32.GetWindowTextLengthW(hwnd)
            if n > 0:
                buf = ctypes.create_unicode_buffer(n + 1)
                user32.GetWindowTextW(hwnd, buf, n + 1)
                if APP_TITLE_HINT in buf.value:   # 只认主窗口，别去还原对话框
                    hits.append(int(hwnd))
            return True

        user32.EnumWindows(WNDENUMPROC(cb), 0)
        for h in hits:
            user32.ShowWindow(h, 9)        # SW_RESTORE：隐藏或最小化都能还原
            user32.SetForegroundWindow(h)
    except Exception:
        pass


def _write_error_log(text: str) -> str:
    """把完整 traceback 落盘，返回日志路径（失败返回空串）。"""
    import datetime

    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    block = f"\n===== {stamp} =====\n{text}\n"
    cands = []
    try:
        cands.append(os.path.join(_app_dir(), "error.log"))
    except Exception:
        pass
    local = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    cands.append(os.path.join(local, "CubeVault", "error.log"))
    for p in cands:
        try:
            d = os.path.dirname(p)
            if d:
                os.makedirs(d, exist_ok=True)
            with open(p, "a", encoding="utf-8") as f:
                f.write(block)
            return p
        except Exception:
            continue
    return ""


def _app_dir() -> str:
    return os.path.dirname(os.path.abspath(__file__))


_MAIN_WINDOW = None          # 主窗口，异常框要挂上去才跟随、才居中
_ERROR_COUNT = 0
_ERROR_LIMIT = 6             # 连环报错时不再弹窗，只写日志，免得刷屏


def install_excepthook() -> None:
    """未捕获异常 → 写日志 + 延迟弹一个可见的框。

    之前直接在 except 现场弹 QMessageBox.critical(None, ...)，有两个坑：
    1. 异常可能发生在绘制过程中，那时建窗口画不出背景和文字，
       留下的就是一个空心边框 —— 看起来像「透明的空窗口」；
    2. parent 传 None，对话框就浮在屏幕中间、不跟主窗口走，用户根本对不上号。
    """
    import threading

    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QMessageBox

    def show_error(body: str, detail: str):
        try:
            box = QMessageBox(_MAIN_WINDOW)
            box.setIcon(QMessageBox.Critical)
            box.setWindowTitle("出错了")
            box.setText(body)
            box.setDetailedText(detail)
            b_fb = box.addButton("反馈这个问题…", QMessageBox.ActionRole)
            box.addButton("好", QMessageBox.AcceptRole)
            box.exec()
            if box.clickedButton() is b_fb and _MAIN_WINDOW is not None:
                # 崩溃信息自动填进反馈框：用户不用手抄 traceback
                from app.main_window import FeedbackDialog
                FeedbackDialog(_MAIN_WINDOW.cfg,
                               getattr(_MAIN_WINDOW, "all_worlds", []),
                               parent=_MAIN_WINDOW,
                               prefill=f"{body}\n\n{detail}").exec()
        except Exception:
            pass

    def hook(exc_type, exc, tb):
        global _ERROR_COUNT
        text = "".join(traceback.format_exception(exc_type, exc, tb))
        path = _write_error_log(text)
        _ERROR_COUNT += 1
        head = f"{exc_type.__name__}: {exc}"
        if len(head) > 240:
            head = head[:240] + "…"
        if path:
            head += f"\n\n完整信息已写入：\n{path}"
        if _ERROR_COUNT <= _ERROR_LIMIT:
            # 延到事件循环下一轮：此刻绘画/布局多半已结束，窗口能正常画出来
            QTimer.singleShot(0, lambda: show_error(head, text[-3000:]))
        try:
            sys.__excepthook__(exc_type, exc, tb)
        except Exception:
            pass

    sys.excepthook = hook

    def thread_hook(args):
        # 后台线程炸了不弹窗（用户也没法处理），只留证据
        try:
            _write_error_log("".join(traceback.format_exception(
                args.exc_type, args.exc_value, args.exc_traceback)))
        except Exception:
            pass

    try:
        threading.excepthook = thread_hook
    except Exception:
        pass


def install_translator(app) -> bool:
    """装上 Qt 自带的中文翻译，不然消息框按钮是英文 Yes / No / OK。

    `qtbase_zh_CN.qm` 随 PySide6 一起装在本地的 translations 目录里，不需要联网。
    装不上也不影响使用（只是按钮回到英文），所以全程兜住异常。
    """
    try:
        from PySide6.QtCore import QLibraryInfo, QLocale, QTranslator

        tr = QTranslator(app)          # 挂到 app 上，别让它在函数返回时被回收
        path = QLibraryInfo.path(QLibraryInfo.TranslationsPath)
        if tr.load(QLocale(QLocale.Chinese, QLocale.China), "qtbase", "_", path):
            app.installTranslator(tr)
            return True
    except Exception:
        pass
    return False


def install_wake_repaint(app) -> None:
    """睡眠唤醒 / 显示器变化后强制重绘所有窗口。

    实测场景：程序长期挂托盘跨了一次睡眠，恢复后主窗口内容还在（DWM 保留
    旧帧），但对话框被点击置前需要真重绘时画不出来 —— 用户看到的就是
    「标题栏正常、内容区全白」。收到系统唤醒或显示模式变化的消息时把所有
    widget 强制刷一遍，从源头避免白屏。
    """
    try:
        from PySide6.QtCore import QAbstractNativeEventFilter

        WM_DISPLAYCHANGE = 0x007E      # 显示分辨率 / 显示器集合变了
        WM_POWERBROADCAST = 0x0218     # 电源事件（睡眠 / 唤醒）
        PBT_RESUMES = {0x0007, 0x0012} # APMRESUMESUSPEND / APMRESUMEAUTOMATIC

        class _WakeRepaint(QAbstractNativeEventFilter):
            def nativeEventFilter(self, etype, message):
                try:
                    if etype == b"windows_generic_MSG":
                        msg = wintypes.MSG.from_address(int(message))
                        hit = msg.message == WM_DISPLAYCHANGE or (
                            msg.message == WM_POWERBROADCAST
                            and int(msg.wParam) in PBT_RESUMES)
                        if hit:
                            for wgt in app.allWidgets():
                                wgt.update()
                                wgt.repaint()
                except Exception:
                    pass
                return False, 0

        f = _WakeRepaint()
        app.installNativeEventFilter(f)
        app._wake_repaint_filter = f          # 保住引用，别被 GC 掉
    except Exception:
        pass


def main() -> int:
    global _MAIN_WINDOW

    if not acquire_single_instance():
        wake_existing()
        # 硬退出：正常 return 偶尔会在解释器收尾时留下一个"没有窗口的壳子"进程
        os._exit(0)

    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("CubeVault.MCSave.1")
    except Exception:
        pass

    from PySide6.QtCore import Qt
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication

    from app import assets as assets_mod
    from app import config as cfgmod
    from app import paths
    from app.main_window import MainWindow
    from app.theme import P, build_qss, set_theme

    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setApplicationName(paths.APP_NAME)
    app.setOrganizationName("CubeVault")

    # 关掉弹层（下拉 / 菜单 / 提示）的淡出动画。Qt 收起弹层时会先跑一段动画，
    # 动画没跑完窗口就被连带隐藏，就会在屏幕上留下一块点得动、却不会消失的空框
    # —— 本项目两次都栽在这里。动画对体验没什么影响，关掉能从源头少一大半概率；
    # 已经错位的那种由 popup_guard.hide_desynced() 兜底按下去。
    for _eff in ("UI_AnimateCombo", "UI_AnimateMenu", "UI_FadeMenu", "UI_FadeTooltip"):
        try:
            QApplication.setEffectEnabled(getattr(Qt, _eff), False)
        except Exception:
            pass

    install_translator(app)
    install_wake_repaint(app)
    icon = os.path.join(paths.app_dir(), "app_icon.ico")
    if os.path.isfile(icon):
        app.setWindowIcon(QIcon(icon))
    # 先按用户上次选的配色上色，再建窗口 —— 否则会先闪一下深色再变浅色
    set_theme(cfgmod.load().get("theme", "dark"))
    app.setStyleSheet(build_qss(P, assets_mod.ensure()))

    install_excepthook()

    try:
        win = MainWindow()
        _MAIN_WINDOW = win          # 之后的异常框都以它作父窗口
        win.show()
        code = app.exec()
    finally:
        release_single_instance()
    return code


if __name__ == "__main__":
    sys.exit(main())
