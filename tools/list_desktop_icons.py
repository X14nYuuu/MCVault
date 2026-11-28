"""枚举桌面（Shell 列表视图）全部图标：序号 / 名称 / 屏幕矩形。

用法: python tools/list_desktop_icons.py [关键字]
"""
from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

LVM_GETITEMCOUNT = 0x1000 + 4
LVM_GETITEMRECT = 0x1000 + 14
LVM_GETITEMTEXTW = 0x1000 + 115
LVIF_TEXT = 0x0001

PROCESS_ALL_ACCESS = 0x1F0FFF
MEM_COMMIT = 0x1000
MEM_RESERVE = 0x2000
PAGE_READWRITE = 0x04
MEM_RELEASE = 0x8000


class LVITEMW(ctypes.Structure):
    _fields_ = [
        ("mask", wintypes.UINT),
        ("iItem", ctypes.c_int),
        ("iSubItem", ctypes.c_int),
        ("state", wintypes.UINT),
        ("stateMask", wintypes.UINT),
        ("pszText", wintypes.LPWSTR),
        ("cchTextMax", ctypes.c_int),
        ("iImage", ctypes.c_int),
        ("lParam", wintypes.LPARAM),
        ("iIndent", ctypes.c_int),
        ("iGroupId", ctypes.c_int),
        ("cColumns", wintypes.UINT),
        ("puColumns", ctypes.c_void_p),
        ("piColFmt", ctypes.c_void_p),
        ("iGroup", ctypes.c_int),
    ]


def find_listview() -> int:
    hwnd = user32.FindWindowW("Progman", None)
    view = user32.FindWindowExW(hwnd, None, "SHELLDLL_DefView", None)
    if not view:
        found = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def _cb(h, _l):
            v = user32.FindWindowExW(h, None, "SHELLDLL_DefView", None)
            if v:
                found.append(v)
                return False
            return True

        user32.EnumWindows(_cb, 0)
        view = found[0] if found else 0
    if not view:
        raise RuntimeError("找不到桌面 DefView")
    lv = user32.FindWindowExW(view, None, "SysListView32", None)
    if not lv:
        raise RuntimeError("找不到桌面 SysListView32")
    return lv


def main() -> int:
    keyword = sys.argv[1] if len(sys.argv) > 1 else ""
    lv = find_listview()
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(lv, ctypes.byref(pid))
    hp = kernel32.OpenProcess(PROCESS_ALL_ACCESS, False, pid.value)
    remote = kernel32.VirtualAllocEx(hp, None, 8192, MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE)
    item_addr = remote + 0x100
    text_addr = remote + 0x800
    rect_addr = remote + 0x1000
    written = ctypes.c_size_t()
    total = user32.SendMessageW(lv, LVM_GETITEMCOUNT, 0, 0)

    out = []
    for i in range(total):
        lvi = LVITEMW()
        lvi.mask = LVIF_TEXT
        lvi.iItem = i
        lvi.iSubItem = 0
        lvi.pszText = ctypes.cast(text_addr, wintypes.LPWSTR)
        lvi.cchTextMax = 260
        kernel32.WriteProcessMemory(hp, item_addr, ctypes.byref(lvi), ctypes.sizeof(lvi), ctypes.byref(written))
        user32.SendMessageW(lv, LVM_GETITEMTEXTW, wintypes.WPARAM(i), wintypes.LPARAM(item_addr))
        nbuf = ctypes.create_unicode_buffer(260)
        kernel32.ReadProcessMemory(hp, text_addr, nbuf, ctypes.sizeof(nbuf), ctypes.byref(written))
        name = nbuf.value

        rect = wintypes.RECT()
        kernel32.WriteProcessMemory(hp, rect_addr, ctypes.byref(rect), ctypes.sizeof(rect), ctypes.byref(written))
        user32.SendMessageW(lv, LVM_GETITEMRECT, wintypes.WPARAM(i), wintypes.LPARAM(rect_addr))
        kernel32.ReadProcessMemory(hp, rect_addr, ctypes.byref(rect), ctypes.sizeof(rect), ctypes.byref(written))
        out.append((i, name, rect.left, rect.top, rect.right, rect.bottom))

    kernel32.VirtualFreeEx(hp, remote, 0, MEM_RELEASE)
    kernel32.CloseHandle(hp)

    hit = [r for r in out if keyword and keyword in r[1]] if keyword else out
    for r in hit:
        print(f"[{r[0]:3d}] {r[1]}  ->  ({r[2]},{r[3]})-({r[4]},{r[5]})")
    if keyword:
        print(f"--- 共 {len(hit)} 条匹配 / 全部 {len(out)} 个图标")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
