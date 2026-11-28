"""把桌面快捷方式指向当前 app_icon.ico（带内容哈希的文件名，绕过系统图标缓存）。

Windows 的图标缓存以「图标文件路径」为键，同名文件内容更新后桌面常常不刷新。
这里把 ico 复制成 app_icon_<hash8>.ico 再改快捷方式指向它，路径一变缓存条目必然重建。

用法:
    python tools/set_shortcut_icon.py                # 更新桌面快捷方式
    python tools/set_shortcut_icon.py --print        # 只打印当前快捷方式属性
"""
from __future__ import annotations

import ctypes
import hashlib
import os
import sys
from ctypes import wintypes

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ICO = os.path.join(ROOT, "app_icon.ico")
SHELL_DIR = os.path.join(ROOT, "_assets", "shell")
DESKTOP = os.path.join(os.environ["USERPROFILE"], "Desktop")
LNK_NAME = "方块云匣 · MC 存档管家.lnk"
LNK = os.path.join(DESKTOP, LNK_NAME)

ole32 = ctypes.WinDLL("ole32")
shell32 = ctypes.WinDLL("shell32")
user32 = ctypes.WinDLL("user32")

CLSID_ShellLink = "{00021401-0000-0000-C000-000000000046}"
IID_IShellLinkW = "{000214F9-0000-0000-C000-000000000046}"
IID_IPersistFile = "{0000010B-0000-0000-C000-000000000046}"

STGM_READWRITE = 0
SHCNE_ASSOCCHANGED = 0x08000000
SHCNF_IDLIST = 0x0000


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def parse(cls, s: str) -> "GUID":
        s = s.strip("{}")
        p = s.split("-")
        g = cls()
        g.Data1 = int(p[0], 16)
        g.Data2 = int(p[1], 16)
        g.Data3 = int(p[2], 16)
        tail = bytes.fromhex(p[3] + p[4])
        for i in range(8):
            g.Data4[i] = tail[i]
        return g


def com_call(ptr, index, argtypes, *args, restype=ctypes.c_long):
    """按 vtable 下标调用 COM 方法。argtypes 不含 this 指针。"""
    vtbl = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    proto = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
    fn = proto(vtbl[index])
    return fn(ptr, *args)


def open_shell_link(lnk: str, write: bool):
    """返回 (IShellLinkW 指针, IPersistFile 指针)。"""
    clsid, iid_sl, iid_pf = GUID.parse(CLSID_ShellLink), GUID.parse(IID_IShellLinkW), GUID.parse(IID_IPersistFile)
    psl = ctypes.c_void_p()
    hr = ole32.CoCreateInstance(
        ctypes.byref(clsid), None, 1, ctypes.byref(iid_sl), ctypes.byref(psl)
    )
    if hr != 0 or not psl:
        raise OSError(f"CoCreateInstance 失败 hr=0x{hr & 0xFFFFFFFF:08X}")
    ppf = ctypes.c_void_p()
    hr = com_call(psl, 0, (ctypes.c_void_p, ctypes.c_void_p), ctypes.byref(iid_pf), ctypes.byref(ppf))
    if hr != 0 or not ppf:
        raise OSError(f"QueryInterface(IPersistFile) 失败 hr=0x{hr & 0xFFFFFFFF:08X}")
    hr = com_call(ppf, 5, (ctypes.c_wchar_p, ctypes.c_uint32), lnk, STGM_READWRITE if write else 0)
    if hr != 0:
        raise OSError(f"IPersistFile::Load 失败 hr=0x{hr & 0xFFFFFFFF:08X}")
    return psl, ppf


def release(ptr):
    if ptr:
        com_call(ptr, 2, ())


def get_path(psl) -> str:
    buf = ctypes.create_unicode_buffer(1024)
    fd = ctypes.create_string_buffer(592)  # WIN32_FIND_DATAW 占位
    com_call(psl, 3, (ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32), buf, 1024, fd, 0)
    return buf.value


def get_icon(psl) -> str:
    buf = ctypes.create_unicode_buffer(1024)
    idx = ctypes.c_int()
    com_call(psl, 16, (ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p), buf, 1024, ctypes.byref(idx))
    return f"{buf.value},{idx.value}"


def get_args(psl) -> str:
    buf = ctypes.create_unicode_buffer(1024)
    com_call(psl, 10, (ctypes.c_void_p, ctypes.c_int), buf, 1024)
    return buf.value


def get_workdir(psl) -> str:
    buf = ctypes.create_unicode_buffer(1024)
    com_call(psl, 8, (ctypes.c_void_p, ctypes.c_int), buf, 1024)
    return buf.value


def main() -> int:
    ole32.CoInitialize(None)
    try:
        if not os.path.exists(LNK):
            print(f"找不到快捷方式: {LNK}")
            return 1

        if "--print" in sys.argv:
            psl, ppf = open_shell_link(LNK, write=False)
            print("Target :", get_path(psl))
            print("Args   :", get_args(psl))
            print("WorkDir:", get_workdir(psl))
            print("Icon   :", get_icon(psl))
            release(ppf)
            release(psl)
            return 0

        data = open(ICO, "rb").read()
        h8 = hashlib.sha1(data).hexdigest()[:8]
        os.makedirs(SHELL_DIR, exist_ok=True)
        target = os.path.join(SHELL_DIR, f"app_icon_{h8}.ico")
        if not os.path.exists(target):
            with open(target, "wb") as f:
                f.write(data)
            print(f"写入 {target}")
        # 清理旧哈希副本
        for name in os.listdir(SHELL_DIR):
            if name.startswith("app_icon_") and name.endswith(".ico") and name != os.path.basename(target):
                try:
                    os.remove(os.path.join(SHELL_DIR, name))
                except OSError:
                    pass

        psl, ppf = open_shell_link(LNK, write=True)
        old = get_icon(psl)
        hr = com_call(psl, 17, (ctypes.c_wchar_p, ctypes.c_int), target, 0)
        if hr != 0:
            raise OSError(f"SetIconLocation 失败 hr=0x{hr & 0xFFFFFFFF:08X}")
        hr = com_call(ppf, 6, (ctypes.c_wchar_p, ctypes.c_int), LNK, 1)
        if hr != 0:
            raise OSError(f"IPersistFile::Save 失败 hr=0x{hr & 0xFFFFFFFF:08X}")
        release(ppf)
        release(psl)
        print(f"IconLocation: {old}  ->  {target},0")

        shell32.SHChangeNotify(SHCNE_ASSOCCHANGED, SHCNF_IDLIST, None, None)
        user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, 0, 0, 2000, None)  # WM_SETTINGCHANGE 广播
        # 让桌面立刻重画这一格
        shell32.SHChangeNotify(0x00002000, 0x0005, ctypes.c_wchar_p(LNK), None)
        print("已刷新外壳通知")
        return 0
    finally:
        ole32.CoUninitialize()


def sync_quiet() -> None:
    """供 make_icon.py 调用：失败只提示，不中断。"""
    try:
        main()
    except Exception as exc:  # noqa: BLE001
        print(f"（桌面快捷方式图标未更新：{exc}）")


if __name__ == "__main__":
    raise SystemExit(main())
