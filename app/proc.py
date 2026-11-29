"""方块云匣 - 游戏进程检测（判断现在能不能安全备份/恢复）"""
from __future__ import annotations

import ctypes
import os
from ctypes import wintypes

TH32CS_SNAPPROCESS = 0x00000002
MAX_PATH = 260
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

DEFAULT_PROCESS_NAMES = [
    "Minecraft.Windows.exe",   # 网易版 / 微软商店基岩版
    "Minecraft.Client.exe",
    "Minecraft.exe",
    "MinecraftLauncher.exe",
    "mcw.exe",
    "javaw.exe",               # Java 版：官方启动器和 PCL/HMCL 拉起来的都是它
]
# 默认名单改过几次。老配置里存着旧名单，没有 javaw.exe —— "游戏运行中"和
# "退出后自动备份"对 Java 版就一直不灵。靠这个版本号把新名字补进老配置。
PRESET_VERSION = 2


class PROCESSENTRY32(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.CHAR * MAX_PATH),
    ]


def list_process_names() -> set[str]:
    names: set[str] = set()
    if os.name != "nt":
        return names
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
        snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        if not snap or snap == INVALID_HANDLE_VALUE:
            return names
        try:
            entry = PROCESSENTRY32()
            entry.dwSize = ctypes.sizeof(PROCESSENTRY32)
            ok = k32.Process32First(snap, ctypes.byref(entry))
            while ok:
                try:
                    names.add(entry.szExeFile.decode("mbcs", "ignore").lower())
                except Exception:
                    pass
                ok = k32.Process32Next(snap, ctypes.byref(entry))
        finally:
            k32.CloseHandle(snap)
    except Exception:
        pass
    return names


def running_game(names: list[str] | None = None) -> str:
    """返回命中的进程名（空串表示游戏没开）。"""
    wanted = {n.strip().lower() for n in (names or DEFAULT_PROCESS_NAMES) if n.strip()}
    if not wanted:
        return ""
    running = list_process_names()
    for n in wanted:
        if n in running:
            return n
    return ""


def is_game_running(names: list[str] | None = None) -> bool:
    return bool(running_game(names))
