r"""给「方块云匣」建一个能被固定到任务栏的快捷方式。

为什么需要这个脚本：
    程序是 `.venv\Scripts\pythonw.exe main.py` 拉起来的。任务栏按钮属于
    pythonw.exe，而 main.py 又调了 SetCurrentProcessExplicitAppUserModelID
    （AUMID = CubeVault.MCSave.1）。两件事叠加的结果：
      · 右键任务栏按钮「固定到任务栏」→ 系统只会记下 pythonw.exe，**不带参数**，
        固定出来点一下什么都不会发生；
      · 桌面那个 .lnk 没写 AUMID → 和运行中的窗口是两套身份，固定后图标会分成两个。
    所以这里做三件事：
      1. 快捷方式指向 pythonw.exe + **绝对路径的 main.py**，工作目录也写死；
      2. 图标用带哈希的 ico（绕开系统图标缓存）；
      3. 用 IPropertyStore 把 System.AppUserModel.ID 写成与 main.py 一致的
         CubeVault.MCSave.1，并在**开始菜单**也放一份 —— Windows 11 固定任务栏时
         就是按 AUMID 去开始菜单里找「这条 App 该用什么命令启动」。

用法（在 MCVault 目录下）：
    .venv\Scripts\python.exe tools\make_shortcut.py
    .venv\Scripts\python.exe tools\make_shortcut.py --print    # 只看当前状态
"""
from __future__ import annotations

import ctypes
import hashlib
import os
import sys
from ctypes import wintypes

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from set_shortcut_icon import GUID, ICO, ROOT, SHELL_DIR, com_call, release  # noqa: E402

APP_NAME = "方块云匣 · MC 存档管家"
LNK_NAME = APP_NAME + ".lnk"
DESKTOP = os.path.join(os.environ["USERPROFILE"], "Desktop")
START_MENU = os.path.join(os.environ["APPDATA"], "Microsoft", "Windows",
                          "Start Menu", "Programs")
# 必须与 main.py 里 SetCurrentProcessExplicitAppUserModelID 的值一致
AUMID = "CubeVault.MCSave.1"

ole32 = ctypes.WinDLL("ole32")
shell32 = ctypes.WinDLL("shell32")
user32 = ctypes.WinDLL("user32")

CLSID_ShellLink = "{00021401-0000-0000-C000-000000000046}"
IID_IShellLinkW = "{000214F9-0000-0000-C000-000000000046}"
IID_IPersistFile = "{0000010B-0000-0000-C000-000000000046}"
IID_IPropertyStore = "{886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99}"
GPS_READWRITE = 2

# PKEY_AppUserModel_ID = {9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3}, 5
PKEY_AUMID = "{9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3}"


class PROPERTYKEY(ctypes.Structure):
    _fields_ = [("fmtid", GUID), ("pid", ctypes.c_uint32)]


class PROPVARIANT(ctypes.Structure):
    """只用到 VT_LPWSTR：8 字节头 + 两个指针宽度的 union。"""

    _fields_ = [
        ("vt", ctypes.c_ushort),
        ("r1", ctypes.c_ushort),
        ("r2", ctypes.c_ushort),
        ("r3", ctypes.c_ushort),
        ("v", ctypes.c_void_p * 2),
    ]


VT_LPWSTR = 31
SHCNE_ASSOCCHANGED = 0x08000000
SHCNF_IDLIST = 0x0000


def _hr(hr: int, what: str) -> None:
    if hr != 0:
        raise OSError(f"{what} 失败 hr=0x{hr & 0xFFFFFFFF:08X}")


def icon_path() -> str:
    """把 ico 复制成 app_icon_<hash8>.ico，返回路径（图标缓存按路径做键）。"""
    os.makedirs(SHELL_DIR, exist_ok=True)
    data = open(ICO, "rb").read()
    target = os.path.join(SHELL_DIR, f"app_icon_{hashlib.sha1(data).hexdigest()[:8]}.ico")
    if not os.path.exists(target):
        with open(target, "wb") as f:
            f.write(data)
    for name in os.listdir(SHELL_DIR):
        if name.startswith("app_icon_") and name.endswith(".ico") \
                and name != os.path.basename(target):
            try:
                os.remove(os.path.join(SHELL_DIR, name))
            except OSError:
                pass
    return target


def _new_shell_link():
    clsid, iid_sl, iid_pf = (GUID.parse(CLSID_ShellLink),
                             GUID.parse(IID_IShellLinkW),
                             GUID.parse(IID_IPersistFile))
    psl = ctypes.c_void_p()
    hr = ole32.CoCreateInstance(ctypes.byref(clsid), None, 1,
                                ctypes.byref(iid_sl), ctypes.byref(psl))
    _hr(hr, "CoCreateInstance(ShellLink)")
    ppf = ctypes.c_void_p()
    hr = com_call(psl, 0, (ctypes.c_void_p, ctypes.c_void_p),
                  ctypes.byref(iid_pf), ctypes.byref(ppf))
    _hr(hr, "QueryInterface(IPersistFile)")
    return psl, ppf


def write_lnk(path: str) -> str:
    """写一份指向本程序的新快捷方式（覆盖旧的），返回图标路径。"""
    exe = os.path.join(ROOT, ".venv", "Scripts", "pythonw.exe")
    if not os.path.isfile(exe):
        raise OSError(f"找不到 {exe}，先跑 install.bat")
    ico = icon_path()
    psl, ppf = _new_shell_link()
    try:
        _hr(com_call(psl, 20, (ctypes.c_wchar_p,), exe), "SetPath")
        _hr(com_call(psl, 11, (ctypes.c_wchar_p,), f'"{os.path.join(ROOT, "main.py")}"'),
            "SetArguments")
        _hr(com_call(psl, 9, (ctypes.c_wchar_p,), ROOT), "SetWorkingDirectory")
        _hr(com_call(psl, 17, (ctypes.c_wchar_p, ctypes.c_int), ico, 0), "SetIconLocation")
        _hr(com_call(psl, 7, (ctypes.c_wchar_p,), "方块云匣 · Minecraft 存档备份与恢复"),
            "SetDescription")
        _hr(com_call(ppf, 6, (ctypes.c_wchar_p, ctypes.c_int), path, 1), "IPersistFile.Save")
    finally:
        release(ppf)
        release(psl)
    return ico


def set_aumid(path: str, aumid: str = AUMID) -> None:
    """给 .lnk 写 System.AppUserModel.ID（没有这一步，固定到任务栏会变成两条身份）。"""
    pk = PROPERTYKEY(GUID.parse(PKEY_AUMID), 5)
    pv = PROPVARIANT()
    pv.vt = VT_LPWSTR
    buf = ctypes.create_unicode_buffer(aumid)
    pv.v[0] = ctypes.cast(buf, ctypes.c_void_p)

    store = ctypes.c_void_p()
    hr = shell32.SHGetPropertyStoreFromParsingName(
        ctypes.c_wchar_p(path), None, GPS_READWRITE,
        ctypes.byref(GUID.parse(IID_IPropertyStore)), ctypes.byref(store))
    _hr(hr, "SHGetPropertyStoreFromParsingName")
    try:
        _hr(com_call(store, 6, (ctypes.POINTER(PROPERTYKEY), ctypes.POINTER(PROPVARIANT)),
                     ctypes.byref(pk), ctypes.byref(pv)), "IPropertyStore.SetValue")
        _hr(com_call(store, 7, ()), "IPropertyStore.Commit")
    finally:
        release(store)


def get_aumid(path: str) -> str:
    pk = PROPERTYKEY(GUID.parse(PKEY_AUMID), 5)
    store = ctypes.c_void_p()
    hr = shell32.SHGetPropertyStoreFromParsingName(
        ctypes.c_wchar_p(path), None, 0,
        ctypes.byref(GUID.parse(IID_IPropertyStore)), ctypes.byref(store))
    if hr != 0:
        return ""
    try:
        pv = PROPVARIANT()
        hr = com_call(store, 5, (ctypes.POINTER(PROPERTYKEY), ctypes.POINTER(PROPVARIANT)),
                      ctypes.byref(pk), ctypes.byref(pv))
        if hr != 0 or pv.vt != VT_LPWSTR:
            return ""
        try:
            return ctypes.cast(pv.v[0], ctypes.c_wchar_p).value or ""
        finally:
            ole32.PropVariantClear(ctypes.byref(pv))
    finally:
        release(store)


def main() -> int:
    ole32.CoInitialize(None)
    try:
        if "--print" in sys.argv:
            for p in (os.path.join(DESKTOP, LNK_NAME), os.path.join(START_MENU, LNK_NAME)):
                if os.path.isfile(p):
                    print(f"{p}\n    AUMID = {get_aumid(p) or '(未设置)'}")
                else:
                    print(f"{p}\n    (不存在)")
            return 0

        for d in (DESKTOP, START_MENU):
            os.makedirs(d, exist_ok=True)
            p = os.path.join(d, LNK_NAME)
            ico = write_lnk(p)
            set_aumid(p)
            got = get_aumid(p)
            if got != AUMID:
                raise OSError(f"{p} 的 AUMID 写不进去（读到 {got!r}）")
            print(f"已写入 {p}")

        # 让外壳立刻认到新图标 / 新 App 身份
        shell32.SHChangeNotify(SHCNE_ASSOCCHANGED, SHCNF_IDLIST, None, None)
        user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, 0, 0, 2000, None)
        print(f"\n图标：{ico}")
        print(f"AUMID：{AUMID}（与 main.py 一致）")
        print("现在可以：右键桌面/开始菜单里的「方块云匣 · MC 存档管家」→ 固定到任务栏")
        return 0
    finally:
        ole32.CoUninitialize()


if __name__ == "__main__":
    raise SystemExit(main())
