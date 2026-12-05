"""方块云匣 - 配置读写（老配置缺字段也能读，不会崩）"""
from __future__ import annotations

import json
import os

from . import paths, proc

DEFAULTS = {
    "save_roots": [],            # 空 = 每次启动自动探测
    "repo": "",                  # 空 = 首次启动时给默认值
    "auto_enabled": True,        # 自动备份总开关
    "auto_worlds": [],           # 哪些世界参与自动/退出备份（记 uid，空 = 只手动）
    "auto_world_names": [],      # 同上，记世界名：换设备后 uid 变了靠它认回来
    "auto_interval_min": 10,
    "backup_on_exit": True,
    "only_if_changed": True,
    # 自动快照保留：最近 24 份按份数留（10 分钟一拍 ≈ 4 小时），
    # 另外最近 14 天每天保底留一份 —— 只按份数留的话历史只有"份数 × 间隔"那么长
    "keep_auto": 24,
    "keep_days": 14,
    "cleanup_enabled": True,     # 定时清理旧自动存档
    "cleanup_interval_h": 24,    # 每 N 小时检查一次
    "cleanup_last_at": "",       # 上次真正清理完的时间（ISO）
    "cleanup_baseline": "",      # 计时起点：装上第一天记一次，之后不再改
    "compress_level": 1,         # 1=快速 6=标准 0=不压缩
    "process_names": list(proc.DEFAULT_PROCESS_NAMES),
    "proc_preset": proc.PRESET_VERSION,   # process_names 是按第几版默认名单补过的
    "selected_uid": "",
    "window": {"w": 1180, "h": 740},
    "last_backup_at": "",
    "theme": "dark",             # 界面配色：dark / light
    "feedback_url": "https://wj.qq.com/s2/28948356/kdk0/",   # 反馈问卷；留空也回落到这个
    "feedback_email": "3541264318@qq.com",   # 反馈窗口里显示的联系邮箱
    "feedback_qq_group": "657877170",        # 反馈 QQ 群号
    "auto_update": True,         # 每天查一次新版本（可在设置里关）
    "update_checked_at": "",
    "update_skip_version": "",
    "update_skip_at": "",
    "last_run_version": "",      # 上次运行的版本号：变了就弹「更新完成」（load 白名单必须含它）
}


def load() -> dict:
    path = paths.config_path()
    cfg = dict(DEFAULTS)
    cfg["window"] = dict(DEFAULTS["window"])
    try:
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw, dict):
            cfg.update({k: v for k, v in raw.items() if k in DEFAULTS})
    except (OSError, ValueError):
        raw = {}

    if not isinstance(raw, dict):
        raw = {}

    # 老配置升级（只动"还是旧默认值"的字段，用户自己改过的不碰）
    if "keep_days" not in raw and raw.get("keep_auto") == 8:
        cfg["keep_auto"] = DEFAULTS["keep_auto"]      # 旧默认 8 份 → 24 份
        cfg["keep_days"] = DEFAULTS["keep_days"]
    try:
        preset = int(raw.get("proc_preset", 0) or 0)
    except (TypeError, ValueError):
        preset = 0
    if "process_names" in raw and preset < proc.PRESET_VERSION:
        # 把新加进默认名单的进程名补进用户自己的名单，保留用户加的那些
        have = {str(n).strip().lower() for n in cfg["process_names"]} if isinstance(cfg["process_names"], list) else set()
        cfg["process_names"] = list(cfg["process_names"]) + [
            n for n in proc.DEFAULT_PROCESS_NAMES if n.lower() not in have
        ]
        cfg["proc_preset"] = proc.PRESET_VERSION

    if not isinstance(cfg.get("save_roots"), list):
        cfg["save_roots"] = []
    cfg["save_roots"] = [p for p in cfg["save_roots"] if isinstance(p, str) and p]
    if not isinstance(cfg.get("auto_worlds"), list):
        cfg["auto_worlds"] = []
    cfg["auto_worlds"] = [str(p) for p in cfg["auto_worlds"] if str(p)]
    if not isinstance(cfg.get("auto_world_names"), list):
        cfg["auto_world_names"] = []
    names: list[str] = []
    seen_names: set[str] = set()
    for n in cfg["auto_world_names"]:
        if not isinstance(n, str):        # null / 数字之类的手改脏数据直接丢
            continue
        n = " ".join(n.split())           # 和 store.name_key 的压空白保持一致
        key = n.casefold()
        if n and key not in seen_names:
            seen_names.add(key)
            names.append(n)
    cfg["auto_world_names"] = names
    if not isinstance(cfg.get("process_names"), list) or not cfg["process_names"]:
        cfg["process_names"] = list(proc.DEFAULT_PROCESS_NAMES)
    cfg["process_names"] = [str(n) for n in cfg["process_names"] if str(n).strip()]
    if not isinstance(cfg.get("window"), dict):
        cfg["window"] = dict(DEFAULTS["window"])
    for k in ("w", "h"):
        try:
            cfg["window"][k] = int(cfg["window"].get(k, DEFAULTS["window"][k]))
        except (TypeError, ValueError):
            cfg["window"][k] = DEFAULTS["window"][k]
    for k, lo, hi in (("auto_interval_min", 1, 720), ("keep_auto", 1, 200),
                      ("keep_days", 0, 365),
                      ("cleanup_interval_h", 1, 720), ("compress_level", 0, 9)):
        try:
            cfg[k] = max(lo, min(hi, int(cfg[k])))
        except (TypeError, ValueError):
            cfg[k] = DEFAULTS[k]
    for k in ("auto_enabled", "backup_on_exit", "only_if_changed", "cleanup_enabled"):
        cfg[k] = bool(cfg[k])
    if not isinstance(cfg.get("cleanup_last_at"), str):
        cfg["cleanup_last_at"] = ""
    if not isinstance(cfg.get("cleanup_baseline"), str):
        cfg["cleanup_baseline"] = ""
    if not isinstance(cfg.get("repo"), str):
        cfg["repo"] = ""          # 类型写错（写过 12345 之类）时不能让它带病往下走
    if not cfg.get("repo"):
        cfg["repo"] = paths.default_repo_dir()
    if cfg.get("theme") not in ("dark", "light"):
        cfg["theme"] = "dark"     # 老配置没有这一项 / 手改坏了，一律回深色
    if not isinstance(cfg.get("feedback_url"), str):
        cfg["feedback_url"] = ""
    else:
        cfg["feedback_url"] = cfg["feedback_url"].strip()
    for k in ("feedback_email", "feedback_qq_group"):
        if not isinstance(cfg.get(k), str):
            cfg[k] = DEFAULTS[k]
        else:
            cfg[k] = cfg[k].strip()
    if not isinstance(cfg.get("auto_update"), bool):
        cfg["auto_update"] = True
    for k in ("update_checked_at", "update_skip_version", "update_skip_at"):
        if not isinstance(cfg.get(k), str):
            cfg[k] = ""
    return cfg


def save(cfg: dict) -> None:
    path = paths.config_path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
