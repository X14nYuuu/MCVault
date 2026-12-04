"""方块云匣 - 问题反馈

原则：**程序自己不上传任何东西**。这个模块只做三件事：
  1. 把"反馈时该带的信息"整理成一段可读文本（版本/系统/日志尾巴，路径里的用户名已隐去）
  2. 拼一个预填好的 GitHub issue 链接（用户自己点、自己在浏览器里确认后提交）
  3. 把反馈文本 + 日志打包成 zip，方便通过 QQ / 邮件发出去

为什么不做"点一下就自动发到服务器"：本程序对外承诺不联网、不上传、没有遥测。
想要真正的一键收集，只能搭后端或接第三方表单，那会破坏这个承诺，还要长期维护。
GitHub issue + 可复制的诊断信息，是零后端、可审计、用户看得见自己发了什么的做法。
"""
from __future__ import annotations

import json
import os
import platform
import re
import time
import zipfile
from datetime import datetime

GITHUB_NEW_ISSUE = "https://github.com/X14nYuuu/MCVault/issues/new"

# 作者的联系方式。配置里留空就用这里的默认值 —— 这是"程序发出去找谁"的固定信息，
# 不该因为老配置没这个键就消失（v1.0.5 之前生成的 config.json 就没有这一项）。
DEFAULT_QQ_GROUP = "657877170"
DEFAULT_EMAIL = "3541264318@qq.com"
# 反馈问卷（腾讯问卷）。配置里留空就用这个 —— 老配置没有这一项也照样能打开表单
DEFAULT_FORM_URL = "https://wj.qq.com/s2/28948356/kdk0/"

# issue 的 URL 不能无限长（浏览器/服务器大约 8KB 封顶），正文按这个上限截
MAX_BODY = 5500
# 超过这个长度就不再塞进 URL（中文转义后体积 ×9），改成"复制走 + 网页里粘贴"
MAX_URL_BODY = 2200


# ---------------------------------------------------------------- 隐私
_USER_IN_PATH = re.compile(r"(?i)([a-z]:\\users\\)[^\\\r\n\"']+")
# 有些地方（JSON 手改、日志里的 URL）会出现正斜杠写法，也要盖住
_USER_IN_PATH_FWD = re.compile(r"(?i)([a-z]:/users/)[^/\r\n\"']+")


def redact(text: str) -> str:
    """把路径里的用户名换掉：`C:\\Users\\小明\\...` → `C:\\Users\\<用户>\\...`。

    反馈是要发到公开 issue 上的，用户名、真实姓名目录不该跟着出去。
    """
    if not text:
        return ""
    home = os.environ.get("USERPROFILE") or ""
    if home:
        text = re.sub(re.escape(home), "%USERPROFILE%", text, flags=re.I)
    text = _USER_IN_PATH.sub(r"\1<用户>", text)
    text = _USER_IN_PATH_FWD.sub(r"\1<用户>", text)
    return text


# ---------------------------------------------------------------- 诊断信息
def _win_version() -> str:
    try:
        return platform.platform(terse=True)
    except Exception:                                    # noqa: BLE001
        return platform.system() or "Windows"


def _world_summary(worlds) -> str:
    if worlds is None:
        return ""
    java = sum(1 for w in worlds if getattr(w, "edition", "") == "java")
    bedrock = sum(1 for w in worlds if getattr(w, "edition", "") == "bedrock")
    unknown = len(worlds) - java - bedrock
    parts = []
    if java:
        parts.append(f"Java 版 {java} 个")
    if bedrock:
        parts.append(f"基岩版 {bedrock} 个")
    if unknown:
        parts.append(f"未识别 {unknown} 个")
    return "、".join(parts) if parts else "没有扫到世界"


def _snapshot_count(repo: str) -> int:
    """数一下仓库里有多少份快照（只看清单文件，不读内容，U 盘上也很快）。"""
    n = 0
    try:
        for name in os.listdir(repo):
            if name.startswith("."):
                continue
            d = os.path.join(repo, name)
            if not os.path.isdir(d):
                continue
            try:
                for fn in os.listdir(d):
                    if fn.endswith(".json"):
                        n += 1
            except OSError:
                continue
    except OSError:
        return -1
    return n


_ERROR_BLOCK = re.compile(r"(?m)^=+ .*? =+$")
_ERROR_KEYS = ("Traceback (most recent call last)", "Error", "Exception", "错误", "失败")


def _error_excerpt(path: str, max_blocks: int = 2, max_lines: int = 24) -> str:
    """只捞真正的异常段，不要把整本日志倒出来。

    error.log 早期被当成操作日志用过（「删除世界」之类），整段贴给作者就是流水账；
    现在只认 main.py 写的 `===== 时间 =====` 块，且块里得有报错关键字。
    实在没有异常就返回空串，由调用方写「无」。
    """
    if not path or not os.path.isfile(path):
        return ""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            data = f.read()
    except OSError:
        return ""
    if not data.strip():
        return ""
    chunks = _ERROR_BLOCK.split(data)[1:]          # 第 0 段是文件头/操作日志
    picked = [c.strip("\n") for c in chunks
              if c.strip("\n") and any(k in c for k in _ERROR_KEYS)]
    if not picked:
        return ""
    lines = "\n\n".join(picked[-max_blocks:]).splitlines()
    return "\n".join(lines[-max_lines:]).strip()


def collect(cfg: dict, worlds=None, log_path: str = "") -> str:
    """整理成一段人能看懂、也方便贴进表单的诊断文本。

    原则：只留排障真正用得上的，每多一行都是在让别人多读一行。
    """
    lines = [
        f"程序版本：{_APP_VERSION}（{'打包版' if _frozen() else '源码运行'}）",
        f"系统：{_win_version()}",
    ]

    roots = [r for r in (cfg.get("save_roots") or []) if r]
    summary = _world_summary(worlds)
    if roots and summary:
        lines.append(f"存档目录：{len(roots)} 个 · {summary}")
    elif roots:
        lines.append(f"存档目录：{len(roots)} 个")
    elif summary:
        lines.append(f"扫到的世界：{summary}")

    repo = cfg.get("repo") or ""
    if repo:
        count = _snapshot_count(repo)
        state = "读不了，盘可能没插" if count < 0 else f"{count} 份快照"
        lines.append(f"备份仓库：{repo} · {state}")

    auto = "开" if cfg.get("auto_enabled") else "关"
    auto += (f"（每 {cfg.get('auto_interval_min', '?')} 分钟 / 留 "
             f"{cfg.get('keep_auto', '?')} 份 + {cfg.get('keep_days', 0)} 天）")
    lines.append(f"自动备份：{auto} · 退出后备份："
                 + ("开" if cfg.get("backup_on_exit") else "关"))

    # 进程名单只在用户改过的时候才提 —— 默认名单带上去纯占地方
    names = [str(n).strip() for n in (cfg.get("process_names") or []) if str(n).strip()]
    try:
        from .proc import DEFAULT_PROCESS_NAMES as _default_procs
    except Exception:                                    # noqa: BLE001
        _default_procs = []
    if names and [n.lower() for n in names] != [n.lower() for n in _default_procs]:
        lines.append("自定义进程名单：" + ", ".join(names))

    err = _error_excerpt(log_path)
    if err:
        lines.append("")
        lines.append("最近报错：")
        lines.append(err)
    else:
        lines.append("最近报错：无")

    return redact("\n".join(lines))


def _frozen() -> bool:
    import sys
    return bool(getattr(sys, "frozen", False))


def _app_version() -> str:
    try:
        from . import paths
        return paths.APP_VERSION
    except Exception:                                    # noqa: BLE001
        return "?"


_APP_VERSION = _app_version()


# ---------------------------------------------------------------- 联系方式
def contact_line(cfg: dict) -> str:
    """「QQ 群 657877170 · 邮箱 a@b.c」——配置里留空就用默认联系方式。"""
    group = str(cfg.get("feedback_qq_group") or "").strip() or DEFAULT_QQ_GROUP
    email = str(cfg.get("feedback_email") or "").strip() or DEFAULT_EMAIL
    parts: list[str] = []
    if group:
        parts.append(f"QQ 群 {group}")
    if email:
        parts.append(f"邮箱 {email}")
    return " · ".join(parts)


# ---------------------------------------------------------------- 拼反馈正文
def default_title(user_text: str) -> str:
    first = ""
    for line in (user_text or "").splitlines():
        if line.strip():
            first = line.strip()
            break
    first = first[:40] or "使用问题"
    return f"[反馈] {first}"


def build_body(user_text: str, diag: str = "") -> str:
    """用户写的话 + 诊断信息，拼成 Markdown。没有诊断信息就只放用户的话。"""
    text = (user_text or "").strip() or "（没有填写描述）"
    body = f"### 我遇到了什么\n\n{text}\n"
    if diag.strip():
        body += (
            "\n### 诊断信息\n\n"
            "<details><summary>点开看（已隐去用户名）</summary>\n\n"
            f"```\n{diag.strip()}\n```\n\n</details>\n"
        )
    if len(body) > MAX_BODY:
        body = body[:MAX_BODY].rstrip() + "\n\n…（内容过长已截断，完整信息见附件）\n"
    return body


def build_plain(user_text: str, diag: str = "") -> str:
    """纯文本版：给问卷/收集表、QQ、邮件用。

    GitHub 用 Markdown（带 <details> 折叠），但贴进表单输入框会变成一堆符号，
    所以另出一份"方括号小标题"的纯文本。
    """
    text = (user_text or "").strip() or "（没有填写描述）"
    out = f"【我遇到了什么】\n{text}\n"
    if diag.strip():
        out += f"\n【诊断信息】\n{diag.strip()}\n"
    return out


def is_form_url(url: str) -> bool:
    """配置里的反馈地址是不是"外部表单"。

    空 → 用默认问卷；指向 github.com 的新建 issue 按 GitHub 流程走；
    其他（腾讯问卷、收集表、自家页面）都按"打开表单 + 复制内容"处理。
    """
    u = (url or "").strip().lower()
    if not u:
        u = DEFAULT_FORM_URL.lower()
    return "github.com" not in u


def form_url(cfg: dict) -> str:
    """真正要打开的地址：配置优先，留空回落到默认问卷。"""
    return (str(cfg.get("feedback_url") or "").strip() or DEFAULT_FORM_URL)


def issue_url(title: str, body: str, base: str = "") -> str:
    """拼一个预填标题和正文的新建 issue 链接（不联网，只是字符串）。"""
    from urllib.parse import quote

    base = (base or GITHUB_NEW_ISSUE).strip()
    sep = "&" if "?" in base else "?"
    return f"{base}{sep}title={quote(title)}&body={quote(body)}"


# ---------------------------------------------------------------- 导出诊断包
def bundle_name(when: datetime | None = None) -> str:
    stamp = (when or datetime.now()).strftime("%Y%m%d-%H%M%S")
    return f"方块云匣反馈_{stamp}.zip"


def write_bundle(path: str, user_text: str, diag: str, log_path: str = "",
                 contact: str = "") -> str:
    """把反馈写成一个 zip：反馈.txt / 诊断信息.txt / error.log（有就带）。

    用 zip 而不是文件夹：QQ、邮件、issue 附件都能直接拖，不会漏文件。
    """
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    readme = (
        "方块云匣 · 问题反馈\n"
        "=" * 30 + "\n\n"
        "【我遇到了什么】\n"
        f"{(user_text or '').strip() or '（没有填写）'}\n\n"
        "【诊断信息】\n"
        f"{diag.strip()}\n"
    )
    how = ("把这个 zip 发给作者"
           + (f"：{contact}" if contact else "")
           + "，或在 GitHub issue 里当附件拖进去。\n"
           "里面只有你写的文字、程序版本/系统信息和错误日志，没有存档内容。\n")
    tmp = path + ".part"
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("反馈.txt", readme)
        z.writestr("诊断信息.txt", diag.strip() + "\n")
        if log_path and os.path.isfile(log_path):
            try:
                z.write(log_path, "error.log")
            except OSError:
                pass
        z.writestr("怎么用.txt", how)
    os.replace(tmp, path)
    return path


# ---------------------------------------------------------------- 给界面用的小工具
def desktop_dir() -> str:
    home = os.environ.get("USERPROFILE") or os.path.expanduser("~")
    for name in ("Desktop", "桌面"):
        p = os.path.join(home, name)
        if os.path.isdir(p):
            return p
    return home


def config_digest(cfg: dict) -> str:
    """配置摘要（只留排障有用的键，且隐去路径）。"""
    keys = ("auto_enabled", "auto_interval_min", "keep_auto", "keep_days",
            "cleanup_enabled", "cleanup_interval_h", "backup_on_exit",
            "only_if_changed", "compress_level", "theme")
    data = {k: cfg.get(k) for k in keys if k in cfg}
    return redact(json.dumps(data, ensure_ascii=False, indent=2))


def find_error_log() -> str:
    """找最新的一份 error.log（程序目录或 LOCALAPPDATA\\CubeVault）。"""
    cands: list[str] = []
    try:
        from . import paths
        cands.append(os.path.join(paths.app_dir(), "error.log"))
    except Exception:                                    # noqa: BLE001
        pass
    local = os.environ.get("LOCALAPPDATA") or ""
    if local:
        cands.append(os.path.join(local, "CubeVault", "error.log"))
    best, newest = "", -1.0
    for p in cands:
        try:
            m = os.path.getmtime(p)
        except OSError:
            continue
        if m > newest:
            best, newest = p, m
    return best


def now_text() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")
