"""方块云匣 - 存档位置探测与路径工具"""
from __future__ import annotations

import glob
import os
import sys

APP_NAME = "方块云匣"
APP_SUB = "MC 存档管家"
APP_VERSION = "1.0.12"

_GAME_HINTS = [
    ("网易版 PC", r"%APPDATA%\MinecraftPC_Netease_PB\minecraftWorlds"),
    ("网易版 PE", r"%APPDATA%\MinecraftPE_Netease\minecraftWorlds"),
    ("国际基岩版", r"%LOCALAPPDATA%\Packages\Microsoft.MinecraftUWP_8wekyb3d8bbwe\LocalState\games\com.mojang\minecraftWorlds"),
    ("国际 Java 版", r"%APPDATA%\.minecraft\saves"),
    ("网易 Java 版", r"%MCLDownload%\Game\.minecraft\saves"),
]


def _expand(tpl: str) -> str:
    out = tpl
    for var in ("APPDATA", "LOCALAPPDATA", "USERPROFILE", "MCLDownload"):
        token = "%" + var + "%"
        if token in out:
            val = os.environ.get(var, "")
            if not val:
                return ""
            out = out.replace(token, val)
    return os.path.normpath(out)


def detect_save_roots() -> list[tuple[str, str]]:
    """返回存在的存档根目录 [(标签, 路径)]，网易版排在最前。"""
    found: list[tuple[str, str]] = []
    seen: set[str] = set()

    for label, tpl in _GAME_HINTS:
        p = _expand(tpl)
        if p and os.path.isdir(p):
            key = os.path.normcase(p)
            if key not in seen:
                seen.add(key)
                found.append((label, p))

    # 网易版基岩存档有时落在本机其他用户 / 启动器目录，做一次兜底扫描
    appdata = os.environ.get("APPDATA", "")
    if appdata:
        for p in glob.glob(os.path.join(appdata, "*Minecraft*", "minecraftWorlds")):
            key = os.path.normcase(p)
            if os.path.isdir(p) and key not in seen:
                seen.add(key)
                low = p.lower()
                if "minecraftpc_netease" in low:
                    label = "网易版 PC"
                elif "minecraftpe_netease" in low:
                    label = "网易版 PE"
                else:
                    label = "网易版"
                found.append((label, p))

    # 国际版 Bedrock 启动器的多用户目录
    bedrock_users = os.path.join(os.environ.get("APPDATA", ""), "Minecraft Bedrock", "Users")
    if os.path.isdir(bedrock_users):
        for p in glob.glob(os.path.join(bedrock_users, "*", "games", "com.mojang", "minecraftWorlds")):
            key = os.path.normcase(p)
            if os.path.isdir(p) and key not in seen:
                seen.add(key)
                found.append(("国际基岩版", p))

    return found


def detect_cloud_dirs() -> list[tuple[str, str]]:
    """找本机常见的云同步目录，用来放备份仓库（实现"外置云存档"）。"""
    home = os.environ.get("USERPROFILE", "")
    cands = [
        ("OneDrive", os.path.join(home, "OneDrive")),
        ("OneDrive", os.path.join(home, "OneDrive - Personal")),
        ("坚果云", os.path.join(home, "Nutstore", "我的坚果云")),
        ("坚果云", os.path.join(home, "Nutstore Files")),
        ("Dropbox", os.path.join(home, "Dropbox")),
        ("百度网盘", os.path.join(home, "BaiduNetdiskDownload")),
        ("iCloud", os.path.join(home, "iCloudDrive")),
    ]
    out = []
    for label, p in cands:
        if os.path.isdir(p):
            out.append((label, p))
    return out


def default_repo_dir() -> str:
    """默认备份仓库：放本机文档目录。

    云盘目录不设为默认 —— 备份包可能有几百 MB，不该悄悄占用用户的云盘配额。
    想放云盘时在设置里一键选择（会把仓库指到 <云盘>/方块云匣存档）。
    """
    home = os.environ.get("USERPROFILE", "")
    return os.path.join(home, "Documents", "方块云匣存档")


def cloud_repo_candidates() -> list[tuple[str, str]]:
    """[(云盘名, 建议的仓库路径)]"""
    return [(label, os.path.join(p, "方块云匣存档")) for label, p in detect_cloud_dirs()]


def app_dir() -> str:
    """程序目录：源码运行时是项目目录，打包成 exe 后是 exe 所在目录。

    打包后 __file__ 指向解包内部路径，配置写在那里存不上，必须区分。
    """
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def preferred_save_root() -> str:
    """选一个最该用的存档目录。

    优先挑**真的有世界**（子目录里有 db）的那一个；都没有（新电脑/新号）就返回
    网易 PC 版的标准路径 —— 返回的目录可能还不存在，导入时按需创建。
    """
    found = [p for _l, p in detect_save_roots()]
    for p in found:
        try:
            for n in os.listdir(p):
                full = os.path.join(p, n)
                # 基岩版看 db/，Java 版看 region/ —— 只认 db 会跳过只有 Java 的机器
                if os.path.isdir(os.path.join(full, "db")) or os.path.isdir(os.path.join(full, "region")):
                    return p
        except OSError:
            continue
    if found:
        return found[0]
    for tpl in (r"%APPDATA%\MinecraftPC_Netease_PB\minecraftWorlds",
                r"%APPDATA%\MinecraftPE_Netease\minecraftWorlds"):
        p = _expand(tpl)
        if p:
            return p
    home = os.environ.get("USERPROFILE", "")
    return os.path.join(home, "Documents", "minecraftWorlds")


def standard_save_roots() -> list[tuple[str, str]]:
    """标准存档目录（不管存不存在都返回），用于导入时给选项。"""
    out = []
    for label, tpl in (("网易版 PC", r"%APPDATA%\MinecraftPC_Netease_PB\minecraftWorlds"),
                       ("网易版 PE", r"%APPDATA%\MinecraftPE_Netease\minecraftWorlds"),
                       ("国际 Java 版", r"%APPDATA%\.minecraft\saves"),
                       ("网易 Java 版", r"%MCLDownload%\Game\.minecraft\saves")):
        p = _expand(tpl)
        if p:
            out.append((label, p))
    return out


def config_path() -> str:
    override = os.environ.get("CUBEVAULT_CONFIG")
    if override:
        return override
    return os.path.join(app_dir(), "config.json")
