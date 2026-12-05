"""方块云匣 - 自动更新

只在两种时刻联网：每天一次的版本检查、用户同意后的安装包下载。其余时间仍然离线。
检查失败一律静默放弃 —— 备份是本职工作，不能被更新拖累。

为什么能自己装：安装包是 per-user 装到 %LOCALAPPDATA%\\Programs\\方块云匣，
不需要管理员权限；Inno Setup 支持 /VERYSILENT 静默覆盖安装。
下载完先核对 GitHub API 给的 SHA-256（digest 字段），对不上就不执行。

免安装版（zip）不支持自更新：那种目录里没有 unins000.exe，硬跑安装包会在
%LOCALAPPDATA% 里再装一份，用户会同时有两个"方块云匣"。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from dataclasses import dataclass
from datetime import datetime, timedelta

from . import paths

REPO = "X14nYuuu/MCVault"
API_LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES_PAGE = f"https://github.com/{REPO}/releases/latest"
UA = "CubeVault-Updater/1.0"
STATE_NAME = "update_state.json"
CHECK_EVERY = timedelta(days=1)
CHUNK = 256 * 1024


class UpdateError(Exception):
    pass


@dataclass
class UpdateInfo:
    version: str
    notes: str
    size: int
    digest: str          # sha256:<hex>
    url: str
    page: str


# ---------------------------------------------------------------- 版本号
def parse_version(text: str) -> tuple[int, ...]:
    """"v1.10.2" → (1, 10, 2)。看不懂的部分直接忽略。"""
    nums = re.findall(r"\d+", (text or "").lstrip("vV"))
    return tuple(int(n) for n in nums[:4]) or (0,)


def is_newer(latest: str, current: str) -> bool:
    a, b = parse_version(latest), parse_version(current)
    n = max(len(a), len(b))
    return a + (0,) * (n - len(a)) > b + (0,) * (n - len(b))


# ---------------------------------------------------------------- 检查
def fetch_latest(current: str, timeout: int = 8) -> UpdateInfo | None:
    """有新版返回 UpdateInfo，已是最新返回 None；网络问题抛 UpdateError。"""
    import urllib.request

    req = urllib.request.Request(API_LATEST, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": UA,
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read())
    except Exception as exc:                             # noqa: BLE001
        raise UpdateError(f"连不上 GitHub：{exc}") from exc

    if data.get("draft") or data.get("prerelease"):
        return None
    tag = str(data.get("tag_name") or "")
    version = tag.lstrip("vV")
    if not version or not is_newer(version, current):
        return None

    asset = next((a for a in data.get("assets") or []
                  if str(a.get("name", "")).lower().endswith("setup.exe")), None)
    if asset is None:
        raise UpdateError("这个版本没有安装包附件")
    digest = str(asset.get("digest") or "")
    if not digest.startswith("sha256:"):
        raise UpdateError("安装包缺少校验值，跳过自动更新")
    return UpdateInfo(
        version=version,
        notes=str(data.get("body") or ""),
        size=int(asset.get("size") or 0),
        digest=digest,
        url=str(asset.get("browser_download_url") or ""),
        page=str(data.get("html_url") or RELEASES_PAGE),
    )


# ---------------------------------------------------------------- 下载
def download(info: UpdateInfo, dest_dir: str, progress=None, cancel=None) -> str:
    import urllib.request

    os.makedirs(dest_dir, exist_ok=True)
    path = os.path.join(dest_dir, f"方块云匣-{info.version}-setup.exe")
    part = path + ".part"
    h = hashlib.sha256()
    done = 0
    try:
        req = urllib.request.Request(info.url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=20) as resp, open(part, "wb") as f:
            total = int(resp.headers.get("Content-Length") or info.size or 0)
            while True:
                if cancel and cancel():
                    raise UpdateError("已取消")
                chunk = resp.read(CHUNK)
                if not chunk:
                    break
                f.write(chunk)
                h.update(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total or done)
    except UpdateError:
        _unlink(part)
        raise
    except Exception as exc:                             # noqa: BLE001
        _unlink(part)
        raise UpdateError(f"下载失败：{exc}") from exc

    got = "sha256:" + h.hexdigest()
    if got != info.digest:
        _unlink(part)
        raise UpdateError("安装包校验不通过，已丢弃（可能下载被截断）")
    os.replace(part, path)
    return path


def _unlink(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


# ---------------------------------------------------------------- 待安装状态
def _state_path() -> str:
    override = os.environ.get("CUBEVAULT_UPDATE_STATE")
    if override:
        return override
    return os.path.join(paths.app_dir(), STATE_NAME)


def write_pending(info: UpdateInfo) -> None:
    """记下"准备装哪个版本、更新内容是什么"，装完下次启动好给用户看。"""
    data = {
        "target": info.version,
        "notes": info.notes,
        "page": info.page,
        "at": datetime.now().isoformat(timespec="seconds"),
    }
    path = _state_path()
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except OSError:
        pass


def read_pending() -> dict:
    try:
        with open(_state_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def clear_pending() -> None:
    _unlink(_state_path())


# ---------------------------------------------------------------- 安装
def can_self_update() -> bool:
    """只有安装版能自更新：安装目录里有 Inno 生成的卸载器。"""
    import sys
    if not getattr(sys, "frozen", False):
        return False
    return os.path.isfile(os.path.join(paths.app_dir(), "unins000.exe"))


def spawn_installer(path: str) -> subprocess.Popen:
    """延迟几秒再静默覆盖安装。

    不能直接启动：本进程还占着 exe 和单实例锁，Setup 的 AppMutex 检查会直接放弃。
    用 cmd 起一个分离进程，等 3 秒（本进程已经退出、锁也放了）再跑安装包。
    """
    flags = 0
    if os.name == "nt":
        flags = 0x00000008 | 0x00000200        # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        cmd = (f'ping -n 4 127.0.0.1 >nul & "{path}" '
               "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /NOCANCEL /CLOSEAPPLICATIONS")
        args = ["cmd.exe", "/c", cmd]
    else:
        args = [path, "/VERYSILENT"]
    try:
        return subprocess.Popen(args, close_fds=True, creationflags=flags)
    except OSError as exc:
        raise UpdateError(f"安装包启动失败：{exc}") from exc


# ---------------------------------------------------------------- 小工具
def _changes_section(md: str) -> str:
    """Release 正文前半段是安装说明，对已经装好的人没用 —— 只取"改了什么"那一段。"""
    lines = (md or "").splitlines()
    start = None
    for i, line in enumerate(lines):
        if line.startswith("## ") and "改了什么" in line:
            start = i + 1
            break
    if start is None:
        return md
    end = len(lines)
    for j in range(start, len(lines)):
        if lines[j].startswith("## "):
            end = j
            break
    return "\n".join(lines[start:end])


def notes_plain(md: str, limit: int = 4000) -> str:
    """把 Release 正文的 Markdown 收拾成能直接读的纯文本（弹窗用）。"""
    out = []
    for line in _changes_section(md).splitlines():
        s = line.rstrip()
        if not s.strip():
            out.append("")
            continue
        s = re.sub(r"^#{1,6}\s*", "", s)               # 标题井号
        s = re.sub(r"^\s*[-*]\s+", "· ", s)            # 列表
        s = re.sub(r"\*\*(.+?)\*\*", r"\1", s)         # 粗体
        s = re.sub(r"`([^`]+)`", r"\1", s)             # 行内代码
        s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s)  # 链接留字
        s = s.replace("&nbsp;", " ")
        out.append(s)
    text = "\n".join(out).strip()
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text[:limit] + ("…" if len(text) > limit else "")


def should_check(cfg: dict) -> bool:
    """每天最多查一次；用户点过"稍后"的版本当天不再问。"""
    if not cfg.get("auto_update", True):
        return False
    last = str(cfg.get("update_checked_at") or "")
    if not last:
        return True
    try:
        return datetime.now() - datetime.fromisoformat(last) >= CHECK_EVERY
    except ValueError:
        return True


def mark_checked(cfg: dict) -> None:
    cfg["update_checked_at"] = datetime.now().isoformat(timespec="seconds")


def skipped_today(cfg: dict, version: str) -> bool:
    if str(cfg.get("update_skip_version") or "") != version:
        return False
    try:
        at = datetime.fromisoformat(str(cfg.get("update_skip_at") or ""))
    except ValueError:
        return False
    return datetime.now() - at < CHECK_EVERY


def mark_skipped(cfg: dict, version: str) -> None:
    cfg["update_skip_version"] = version
    cfg["update_skip_at"] = datetime.now().isoformat(timespec="seconds")
