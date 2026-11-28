"""验证「已经在跑的实例被叫醒」这条路是否真能把窗口亮出来。

背景：用户遇到过一次「托盘里没有图标、双击启动没反应」，程序缩在后台既打不开也退不掉。
只 PostMessage(0x8001) 要目标程序配合，旧版本没实现 nativeEvent 时完全无效；
现在 main.wake_existing() 额外调 ShowWindow 直接还原窗口，这个脚本验证那条兜底真的有效。

注意：.venv 的 python.exe 是重定向器，会再起一个子进程，所以**不能按 Popen 的 pid 找窗口**，
要按窗口标题找（这也是当初排查时踩过的坑）。

跑法（在 MCVault 目录下，窗口被放到屏幕外，不打扰使用）：
    .venv\\Scripts\\python.exe tests\\wake_test.py
"""
import ctypes
import os
import subprocess
import sys
import time
from ctypes import wintypes

MCV = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, MCV)

TITLE = "方块云匣 · MC 存档管家"
user32 = ctypes.windll.user32
_ENUM = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)


def find_windows(sub: str) -> list[tuple[int, bool]]:
    """按标题子串找顶层窗口，返回 [(hwnd, 是否可见)]。隐藏窗口同样能枚举到。"""
    out: list[tuple[int, bool]] = []

    def cb(hwnd, _l):
        n = user32.GetWindowTextLengthW(hwnd)
        if n:
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            if sub in buf.value:
                out.append((int(hwnd), bool(user32.IsWindowVisible(hwnd))))
        return True

    user32.EnumWindows(_ENUM(cb), 0)
    return out


def _run_dummy():
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QMainWindow

    app = QApplication([])
    w = QMainWindow()
    w.setWindowTitle(TITLE)
    w.move(-6000, -6000)          # 屏幕外，不打扰用户
    w.show()
    QTimer.singleShot(700, w.hide)    # 模拟"缩到托盘"
    QTimer.singleShot(20000, app.quit)
    app.exec()
    return 0


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == "dummy":
        return _run_dummy()

    import main as entry

    p = subprocess.Popen([sys.executable, os.path.abspath(__file__), "dummy"])
    try:
        wins: list[tuple[int, bool]] = []
        for _ in range(60):               # 等 Qt 起来（冷启动可能几秒）
            time.sleep(0.25)
            wins = find_windows("方块云匣 · MC 存档管家")
            if wins:
                break
        assert wins, f"假窗口没建出来（exit={p.poll()}）"
        time.sleep(1.2)                   # 等它自己 hide 完
        wins = find_windows("方块云匣 · MC 存档管家")
        before = [v for _h, v in wins]
        print(f"  叫醒前：HWND {[h for h, _v in wins]} 可见 {before}")
        assert before and not any(before), "前置条件不成立：窗口没藏起来"

        entry.wake_existing()
        time.sleep(0.8)
        after = [v for _h, v in find_windows("方块云匣 · MC 存档管家")]
        print(f"  叫醒后：可见 {after}")
        assert any(after), "叫醒失败：窗口仍是隐藏的（用户会以为程序卡死）"
        print("\n  通过：隐藏的实例被重新显示出来")
        return 0
    finally:
        p.terminate()
        try:
            hidden = os.path.join(MCV, "tests", "_dummy_win.py")
            if os.path.isfile(hidden):
                os.remove(hidden)
        except OSError:
            pass


if __name__ == "__main__":
    sys.exit(main())
