"""方块云匣 - 磁盘/卷信息（判断 U 盘、剩余空间、文件系统）

用来支撑两件事：
  1. 备份仓库放在 U 盘时，盘没插要能优雅降级，而不是崩
  2. 导出存档前提醒 FAT32 的 4GB 单文件上限
"""
from __future__ import annotations

import ctypes
import os
from ctypes import wintypes
from dataclasses import dataclass

DRIVE_REMOVABLE = 2
DRIVE_FIXED = 3
DRIVE_REMOTE = 4
DRIVE_CDROM = 5

_TYPE_LABEL = {
    DRIVE_REMOVABLE: "可移动磁盘",
    DRIVE_FIXED: "本地磁盘",
    DRIVE_REMOTE: "网络驱动器",
    DRIVE_CDROM: "光驱",
}


@dataclass
class DriveInfo:
    letter: str          # "E:"
    root: str            # "E:\\"
    label: str           # 卷标
    fstype: str          # NTFS / exFAT / FAT32
    total: int
    free: int
    kind: int

    @property
    def is_removable(self) -> bool:
        return self.kind == DRIVE_REMOVABLE

    @property
    def kind_label(self) -> str:
        return _TYPE_LABEL.get(self.kind, "磁盘")

    @property
    def display(self) -> str:
        name = self.label or self.kind_label
        return f"{self.letter} {name}"


def drive_root(path: str) -> str:
    """返回路径所在卷的根，如 'E:\\'；UNC 路径返回空串。"""
    if not path:
        return ""
    p = os.path.abspath(path)
    drive, _ = os.path.splitdrive(p)
    if not drive or not drive.endswith(":"):
        return ""
    return drive + "\\"


def _volume_info(root: str) -> tuple[str, str]:
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        name_buf = ctypes.create_unicode_buffer(261)
        fs_buf = ctypes.create_unicode_buffer(261)
        serial = wintypes.DWORD()
        maxlen = wintypes.DWORD()
        flags = wintypes.DWORD()
        ok = k32.GetVolumeInformationW(
            ctypes.c_wchar_p(root), name_buf, 261,
            ctypes.byref(serial), ctypes.byref(maxlen),
            ctypes.byref(flags), fs_buf, 261,
        )
        if not ok:
            return "", ""
        return name_buf.value, fs_buf.value
    except Exception:
        return "", ""


def _free_space(root: str) -> tuple[int, int]:
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        free = ctypes.c_ulonglong()
        total = ctypes.c_ulonglong()
        total_free = ctypes.c_ulonglong()
        ok = k32.GetDiskFreeSpaceExW(
            ctypes.c_wchar_p(root),
            ctypes.byref(free), ctypes.byref(total), ctypes.byref(total_free),
        )
        if not ok:
            return 0, 0
        return int(total.value), int(free.value)
    except Exception:
        return 0, 0


def list_drives(include_cdrom: bool = False) -> list[DriveInfo]:
    out: list[DriveInfo] = []
    try:
        mask = ctypes.windll.kernel32.GetLogicalDrives()
    except Exception:
        return out
    for i in range(26):
        if not (mask >> i) & 1:
            continue
        root = f"{chr(65 + i)}:\\"
        try:
            kind = int(ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(root)))
        except Exception:
            kind = 0
        if kind == DRIVE_CDROM and not include_cdrom:
            continue
        if kind not in _TYPE_LABEL or not os.path.isdir(root):
            continue
        label, fstype = _volume_info(root)
        total, free = _free_space(root)
        if total == 0:
            continue
        out.append(DriveInfo(
            letter=f"{chr(65 + i)}:", root=root, label=label, fstype=fstype,
            total=total, free=free, kind=kind,
        ))
    out.sort(key=lambda d: (not d.is_removable, d.letter))
    return out


def removable_drives() -> list[DriveInfo]:
    return [d for d in list_drives() if d.is_removable]


def available(path: str) -> bool:
    """仓库/导出目标是否还在（U 盘被拔掉时为 False）。"""
    if not path:
        return False
    root = drive_root(path)
    if root and not os.path.isdir(root):
        return False
    return os.path.isdir(path)


def free_bytes(path: str) -> int:
    root = drive_root(path) or path
    _total, free = _free_space(root)
    return free


def warn_fat32(path: str, needed: int) -> str:
    """FAT32 单文件 4GB 上限提醒；返回空串表示没问题。"""
    root = drive_root(path)
    if not root:
        return ""
    _label, fstype = _volume_info(root)
    if fstype.upper().startswith("FAT32") and needed > 4 * 1024 ** 3:
        return "目标是 FAT32 格式，单个文件不能超过 4GB，建议格式化为 exFAT 或 NTFS"
    return ""
