"""方块云匣 - 备份引擎

仓库结构::

    <repo>/
      <world_uid>/
        20261125-174012_manual.zip     # 世界目录的完整压缩快照
        20261125-174012_manual.json    # 清单（世界名/时间/文件数/指纹…）
      .trash/                          # 删除的快照进这里，不直接销毁

设计要点:
  * 快照是全量 zip，但"指纹相同就跳过"，避免自动备份堆垃圾
  * 恢复走 解压到临时目录 -> 校验文件数 -> 重命名换入，任何一步失败都能回滚
  * 恢复前自动给当前存档拍一张 pre-restore 快照，误恢复也能救回来
"""
from __future__ import annotations

import base64
import gzip
import hashlib
import json
import os
import random
import re
import shutil
import stat
import struct
import tempfile
import time
import zipfile
from dataclasses import dataclass, field
from datetime import datetime

SCHEMA = 1

# 存档版本。地形数据的放法和 level.dat 的编码完全不同，体检必须分开做：
#   bedrock —— 网易版 / 国际基岩版：db/ 里是 leveldb，level.dat 是「小端 NBT + 8 字节头」
#   java    —— Java 版：region/ 里是 r.X.Z.mca，level.dat 是「gzip 压缩的大端 NBT」
# 搞混了就会把完好的 Java 存档判成"没有 db 目录、结构损坏"。
EDITION_BEDROCK = "bedrock"
EDITION_JAVA = "java"

EDITION_LABEL = {
    EDITION_BEDROCK: "基岩版",
    EDITION_JAVA: "Java 版",
}

KIND_LABEL = {
    "manual": "手动备份",
    "auto": "自动备份",
    "exit": "退出存档",
    "startup": "启动备份",
    "pre-restore": "恢复前",
}
AUTO_KINDS = ("auto", "exit", "startup")


class Cancelled(Exception):
    pass


class Occupied(Exception):
    """目标目录被占用（游戏正在写存档）。"""


class BackupError(Exception):
    pass


class _Restart(Exception):
    """写 zip 写到一半源文件被游戏动了 —— 整份重来，别留下半截条目。"""


# ---------------------------------------------------------------- 数据结构
@dataclass
class WorldInfo:
    uid: str
    path: str
    name: str
    size: int
    files: int
    mtime: float
    has_db: bool
    root: str = ""
    edition: str = ""          # java / bedrock / ""（认不出来）

    @property
    def empty(self) -> bool:
        """这个目录是不是"还没下载到本地"的空壳。

        Java 版存档没有 db/，地形在 region/ 里 —— 只看 has_db 会把每一个正常
        的 Java 世界都标成"云端存档 · 未下载到本地"，然后连备份按钮都不给点。
        """
        if self.files <= 2:
            return True
        if self.edition == EDITION_JAVA:
            return False
        return not self.has_db

    @property
    def edition_label(self) -> str:
        return EDITION_LABEL.get(self.edition, "")


@dataclass
class Snapshot:
    uid: str
    world_name: str
    stamp: str                 # 20261125-174012
    kind: str
    note: str
    bytes_: int
    files: int
    fingerprint: str
    archive: str
    created_at: str
    source: str = ""
    complete: bool = True      # 拍摄时源目录是否"拍完没变"（False = 边玩边备份漏了文件）

    @property
    def time_text(self) -> str:
        try:
            dt = datetime.strptime(self.stamp[:15], "%Y%m%d-%H%M%S")
        except ValueError:
            return self.stamp
        return dt.strftime("%Y-%m-%d %H:%M:%S")

    @property
    def kind_label(self) -> str:
        return KIND_LABEL.get(self.kind, self.kind)


# ---------------------------------------------------------------- 小工具
def human_size(n: float) -> str:
    n = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


def _safe_uid(uid: str) -> str:
    keep = "".join(c for c in uid if c.isalnum() or c in "-_.")
    return keep or "world"


def detect_edition(path: str) -> str:
    """判断一个世界目录是 Java 版还是基岩版（认不出来返回空串）。

    依据的是**文件本身**，不是目录名或用户设置：
      1. 有 db/            → 基岩版（leveldb）
      2. 有 region/ 或 playerdata/ → Java 版
      3. level.dat 以 1F 8B 开头（gzip）→ Java 版
      4. level.dat 前 8 字节是「小端版本号 + 长度」→ 基岩版
      5. 有 levelname.txt  → 网易版/基岩版（Java 版没有这个文件）
    """
    if not path or not os.path.isdir(path):
        return ""
    if os.path.isdir(os.path.join(path, "db")):
        return EDITION_BEDROCK
    if os.path.isdir(os.path.join(path, "region")):
        return EDITION_JAVA
    if os.path.isdir(os.path.join(path, "playerdata")):
        return EDITION_JAVA
    try:
        with open(os.path.join(path, "level.dat"), "rb") as f:
            head = f.read(8)
    except OSError:
        head = b""
    if head[:2] == b"\x1f\x8b":
        return EDITION_JAVA
    if len(head) == 8:
        try:
            ver, length = struct.unpack("<ii", head)
        except struct.error:
            ver, length = 0, 0
        if 0 < ver <= 64 and 8 < length < 64 * 1024 * 1024:
            return EDITION_BEDROCK
    if os.path.isfile(os.path.join(path, "levelname.txt")):
        return EDITION_BEDROCK
    return ""


def edition_of_names(names) -> str:
    """按 zip 里的条目名判断版本（导入 / 体检包时用）。"""
    db = region = False
    for n in names:
        n = n.replace("\\", "/")
        if n.startswith("db/"):
            db = True
        elif n.startswith("region/") or n.startswith("playerdata/"):
            region = True
    if region:
        return EDITION_JAVA
    if db:
        return EDITION_BEDROCK
    return ""


_UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_B64_RE = re.compile(r"^[A-Za-z0-9_-]{11}=$")
# PE / 手机客户端建的世界用 `<前缀>-<uuid>`（本机 PE 目录里实测是 MCGame- / LanGame-）
_PREFIXED_RE = re.compile(
    r"^[A-Za-z][A-Za-z0-9]{1,15}-[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}"
    r"-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
_DIGITS_RE = re.compile(r"^\d{1,20}$")


def new_world_id(existing: set[str] | None = None) -> str:
    """生成一个客户端认得的、没被占用的世界目录名。

    网易**PC** 客户端建的世界，目录名是两种形态之一：
      - UUID：`164da2dd-cdb3-448a-95bb-42161580614f`
      - base64(8 字节) 带填充：11 个字符 + `=`，共 12 字符，例如 `ETpUxHdzNso=`
    不在这两种里的目录，客户端**直接忽略**（"新增了但游戏里没有"就是这个原因，
    曾经生成过 `rE9TOcjAxCU` 这种少了末尾 `=` 的目录，游戏里全是隐形的）。

    所以这里统一按 12 字符带 `=` 的形态生成 —— 本机 15 个 PC 世界全是这个形态。
    """
    taken = {x.lower() for x in (existing or set())}
    while True:
        cand = base64.urlsafe_b64encode(os.urandom(8)).decode("ascii")
        if cand.lower() not in taken:
            return cand


def is_valid_world_dirname(name: str) -> bool:
    """目录名是不是客户端认得的形态。

    PC 客户端：UUID / 11 字符 base64 + `=`
    PE（手机）客户端：`MCGame-<uuid>`、`LanGame-<uuid>`；老版本还有纯数字
    其余（`rE9TOcjAxCU` 这种少一个 `=` 的、中文名）会被客户端无视。
    """
    if not name:
        return False
    if _UUID_RE.match(name) or _B64_RE.match(name):
        return True
    return bool(_PREFIXED_RE.match(name) or _DIGITS_RE.match(name))


def _walk_files(root: str) -> list[tuple[str, str, int, float]]:
    """[(绝对路径, 相对路径(正斜杠), 大小, mtime)]，按相对路径排序保证稳定。"""
    out: list[tuple[str, str, int, float]] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
        for fn in sorted(filenames):
            if fn.endswith(".part") or fn.startswith(".cv_"):
                continue
            ap = os.path.join(dirpath, fn)
            try:
                st = os.stat(ap)
            except OSError:
                continue
            rel = os.path.relpath(ap, root).replace("\\", "/")
            out.append((ap, rel, st.st_size, st.st_mtime))
    return out


def _mt_bucket(mtime: float) -> int:
    """mtime 量化到 2 秒 —— 与 zip 条目时间戳精度对齐，
    这样"恢复出来的存档"和"快照里记录的存档"指纹相同，不会白备份一次。"""
    return int(mtime // 2)


def fingerprint(root: str) -> tuple[str, int, int]:
    h = hashlib.sha1()
    total = 0
    count = 0
    for _ap, rel, size, mtime in _walk_files(root):
        h.update(rel.encode("utf-8", "surrogateescape"))
        h.update(b"\x00")
        h.update(str(size).encode())
        h.update(b"\x00")
        h.update(str(_mt_bucket(mtime)).encode())
        h.update(b"\n")
        total += size
        count += 1
    return h.hexdigest(), total, count


# ---------------------------------------------------------------- 扫描
def read_world_name(world_path: str) -> str:
    p = os.path.join(world_path, "levelname.txt")
    try:
        # utf-8-sig：用记事本改过名会带上 BOM，不加这个会读出 "\ufeff养老"
        with open(p, "r", encoding="utf-8-sig", errors="replace") as f:
            name = f.read().strip().strip("\r\n").strip("\ufeff")
        if name:
            return name
    except OSError:
        pass
    return os.path.basename(world_path)


def rename_world(world_dir: str, new_name: str) -> bool:
    """改世界在列表里显示的名字。

    要动两处：`levelname.txt`（工具和客户端都会读）和 `config` 里的
    `world_record.name`（客户端世界卡片上的标题）。`level.dat` 里的 LevelName
    没法安全改写（要重写整个 NBT），所以保持原样 —— 不影响进游戏。
    """
    new_name = (new_name or "").strip()
    if not new_name:
        return False
    ok = False
    try:
        with open(os.path.join(world_dir, "levelname.txt"), "w", encoding="utf-8") as f:
            f.write(new_name)
        ok = True
    except OSError:
        pass
    cfg_path = os.path.join(world_dir, "config")
    if os.path.isfile(cfg_path):
        try:
            with open(cfg_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and isinstance(data.get("world_record"), dict):
                data["world_record"]["name"] = new_name
                with open(cfg_path, "w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False)
                ok = True
        except (OSError, ValueError):
            pass
    return ok


def fill_existing_world(snap: Snapshot, world_dir: str, repo: str,
                        display_name: str = "") -> dict:
    """把快照内容灌进一个**已经存在**的世界（通常是你刚在游戏里新建的空世界）。

    为什么不直接复制文件夹：客户端的世界是"创建世界"时登记的，光有文件夹不会被列出。
    覆盖一个已登记的世界就绕开了这一步。关键是**保留它自己的身份**：
    文件夹名、`config` 里的 level_id / path / archive_id 都必须沿用，
    否则要么被当成同一个世界去重，要么登记对不上。
    """
    if not os.path.isdir(world_dir):
        raise BackupError("目标世界不存在")
    if not os.path.isfile(snap.archive):
        raise BackupError("快照文件不见了")

    uid = os.path.basename(world_dir.rstrip("\\/"))
    old_name = read_world_name(world_dir)
    pre = None
    try:
        pre = create_snapshot(world_dir, uid, old_name, repo,
                              kind="pre-restore",
                              note=f"被 {snap.time_text} 覆盖前的留底")
    except Exception:
        pre = None

    ident = None
    cfg_path = os.path.join(world_dir, "config")
    had_config = os.path.isfile(cfg_path)
    if had_config:
        try:
            with open(cfg_path, "r", encoding="utf-8") as f:
                ident = json.load(f)
        except (OSError, ValueError):
            ident = None

    tmp = tempfile.mkdtemp(prefix="cvfill_", dir=os.path.dirname(world_dir.rstrip("\\/")) or None)
    try:
        with zipfile.ZipFile(snap.archive) as z:
            z.extractall(tmp)
        for item in list(os.listdir(world_dir)):
            if item == "config" and had_config:
                continue
            p = os.path.join(world_dir, item)
            if os.path.isdir(p):
                shutil.rmtree(p, ignore_errors=True)
            else:
                try:
                    os.remove(p)
                except OSError:
                    pass
        for item in os.listdir(tmp):
            # 空世界自己没有 config 时，沿用快照里的那份，下面再把身份改过来
            if item == "config" and had_config:
                continue
            shutil.move(os.path.join(tmp, item), os.path.join(world_dir, item))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    name = display_name or old_name or snap.world_name or uid
    if not isinstance(ident, dict):
        # 没身份（或刚沿用了快照的 config）→ 读回来改写成自己的
        try:
            with open(cfg_path, "r", encoding="utf-8") as f:
                ident = json.load(f)
        except (OSError, ValueError):
            ident = None
    if not isinstance(ident, dict):
        # 目标的 config 是坏的 JSON（手动改废、或半截写入）→ 造一份最小的，
        # 不能放着不管：里面的 level_id 还是旧的，客户端会当成别的世界。
        # 但"本来就没有 config"（国际基岩版存档）不硬塞一份网易格式的进去。
        ident = {} if had_config else None
    if isinstance(ident, dict):
        ident["cv_registered"] = True   # 这个世界客户端认得，别当成垃圾清掉
        ident.pop("cv_orphan", None)
        if not had_config or not ident.get("archive_id"):
            # 沿用了快照的 config（archive_id 跟原件一样）或原本就坏 → 换新的，别再撞 ID
            prefix = str(ident.get("archive_id") or ident.get("uid") or "2")[:10].ljust(10, "0")
            new_id = prefix + "".join(str(random.randint(0, 9)) for _ in range(10))
            root = os.path.dirname(world_dir.rstrip("\\/"))
            for _ in range(8):
                if not _archive_id_taken(root, new_id, uid):
                    break
                new_id = prefix + "".join(str(random.randint(0, 9)) for _ in range(10))
            ident["archive_id"] = new_id
            ident["uid"] = ident.get("uid") or prefix
        rec = ident.get("world_record")
        if not isinstance(rec, dict):
            rec = {}
            ident["world_record"] = rec
        rec["name"] = name
        rec["level_id"] = uid
        rec["path"] = uid
        ident["world_record"] = rec
        try:
            with open(cfg_path, "w", encoding="utf-8") as f:
                json.dump(ident, f, ensure_ascii=False)
        except OSError:
            pass
    try:
        with open(os.path.join(world_dir, "levelname.txt"), "w", encoding="utf-8") as f:
            f.write(name)
    except OSError:
        pass

    return {"pre_snapshot": pre, "name": name, "dir": world_dir}


def next_copy_name(taken: set[str], base: str, word: str = "云端") -> str:
    """给"新增出来的副本"起一个不撞车的显示名：原名（云端1）／（云端2）…"""
    base = (base or "世界").strip()
    stem = re.sub(rf"（{re.escape(word)}\d+）$", "", base) or base
    n = 1
    while f"{stem}（{word}{n}）" in taken:
        n += 1
    return f"{stem}（{word}{n}）"


def _is_orphan_copy(world_dir: str) -> bool:
    """这个副本是不是"我们造出来、客户端不认"的孤儿。

    - `cv_registered`：灌进游戏建好的世界（客户端认得）→ 不算
    - `cv_orphan`：我们直接复制出来的（客户端常常不认）→ 算
    - 都没标记时，退回按名字判断（有（云端N）/（副本N）后缀的才算）
    """
    cfg_path = os.path.join(world_dir, "config")
    if os.path.isfile(cfg_path):
        try:
            with open(cfg_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = {}
        if isinstance(data, dict):
            if data.get("cv_registered"):
                return False
            if data.get("cv_orphan"):
                return True
    return bool(re.search(r"（(云端|副本)\d+）$", read_world_name(world_dir)))


def find_redundant_copies(worlds: list[WorldInfo]) -> list[WorldInfo]:
    """找出"内容跟另一个世界一模一样"的多余副本。

    判断依据是内容而不是名字：`level.dat` 的 sha1 + db 目录的文件数/总字节数。
    一组里保留一个（优先保留名字不带（云端N）/（副本N）后缀的那个，其次留最旧的）。
    已经登记给客户端的世界（cv_registered）不会被当成垃圾。
    """
    groups: dict[tuple, list[WorldInfo]] = {}
    for w in worlds:
        if not w.path or not os.path.isfile(os.path.join(w.path, "level.dat")):
            continue
        try:
            with open(os.path.join(w.path, "level.dat"), "rb") as f:
                head = hashlib.sha1(f.read(1 << 20)).hexdigest()
        except OSError:
            continue
        db = os.path.join(w.path, "db")
        if not os.path.isdir(db):                       # Java 版：地形在 region/
            db = os.path.join(w.path, "region")
        n = size = 0
        if os.path.isdir(db):
            for dp, _dn, fs in os.walk(db):
                for fn in fs:
                    try:
                        size += os.path.getsize(os.path.join(dp, fn))
                        n += 1
                    except OSError:
                        pass
        groups.setdefault((head, n, size), []).append(w)

    out: list[WorldInfo] = []
    for members in groups.values():
        if len(members) < 2:
            continue
        members.sort(key=lambda w: (
            1 if re.search(r"（(云端|副本)\d+）$", w.name) else 0,
            w.mtime or 0,
        ))
        keep = members[0]
        for w in members[1:]:
            # 原件保留；副本里只有"孤儿副本"才可清理
            if w is keep:
                continue
            if _is_orphan_copy(w.path):
                out.append(w)
    return out


def trash_world(world_dir: str, repo: str) -> str:
    """把一个世界文件夹移进仓库的 .trash/worlds（可还原，不直接删）。"""
    dest_dir = os.path.join(repo, ".trash", "worlds")
    os.makedirs(dest_dir, exist_ok=True)
    name = os.path.basename(world_dir.rstrip("\\/"))
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dest = os.path.join(dest_dir, f"{stamp}-{name}")
    # 两个存档目录里可能有同名世界，同一秒清两个会撞名；撞了就加序号，
    # 否则 shutil.move 会把第二个塞进第一个目录里面（变成巢状，等于丢了）
    n = 2
    while os.path.exists(dest):
        dest = os.path.join(dest_dir, f"{stamp}-{name}-{n}")
        n += 1
    shutil.move(world_dir, dest)
    return dest


def duplicate_names(worlds: list[WorldInfo]) -> dict[str, list[WorldInfo]]:
    """找出列表里重名的世界（按显示名分组，只保留真正重复的）。"""
    groups: dict[str, list[WorldInfo]] = {}
    for w in worlds:
        if not w.path:
            continue
        groups.setdefault(w.name, []).append(w)
    return {k: v for k, v in groups.items() if len(v) > 1}


def suggest_copy_names(dup: dict[str, list[WorldInfo]], word: str = "云端") -> list[tuple[WorldInfo, str]]:
    """给重名的世界起新名字：最早的那个保持不动，其余加（云端1/2…）。

    返回 [(world, 新名字)]，已经和现有名字冲突的会自动跳号。
    """
    taken = {w.name for v in dup.values() for w in v}
    out: list[tuple[WorldInfo, str]] = []
    for name, group in dup.items():
        base = re.sub(rf"（{re.escape(word)}\d+）$", "", name) or name
        ordered = sorted(group, key=lambda w: (w.mtime or 0, w.uid))
        n = 1
        for w in ordered[1:]:
            while True:
                cand = f"{base}（{word}{n}）"
                n += 1
                if cand not in taken:
                    break
            taken.add(cand)
            out.append((w, cand))
    return out


def scan_worlds(roots: list[str]) -> list[WorldInfo]:
    """扫描所有存档根目录下的世界，按最后修改时间倒序。"""
    worlds: list[WorldInfo] = []
    seen: set[str] = set()
    for root in roots:
        if not os.path.isdir(root):
            continue
        try:
            entries = sorted(os.scandir(root), key=lambda e: e.name)
        except OSError:
            continue
        for ent in entries:
            if not ent.is_dir(follow_symlinks=False):
                continue
            if ent.name.startswith(".") or ent.name.startswith("cv_"):
                continue
            path = ent.path
            if not os.path.exists(os.path.join(path, "level.dat")) and not os.path.exists(
                os.path.join(path, "levelname.txt")
            ):
                continue
            key = os.path.normcase(os.path.abspath(path))
            if key in seen:
                continue
            seen.add(key)
            size = 0
            files = 0
            mtime = 0.0
            try:
                for dirpath, dirnames, filenames in os.walk(path):
                    dirnames[:] = [d for d in dirnames if not d.startswith(".")]
                    for fn in filenames:
                        try:
                            st = os.stat(os.path.join(dirpath, fn))
                        except OSError:
                            continue
                        size += st.st_size
                        files += 1
                        mtime = max(mtime, st.st_mtime)
            except OSError:
                pass
            worlds.append(
                WorldInfo(
                    uid=ent.name,
                    path=path,
                    name=read_world_name(path),
                    size=size,
                    files=files,
                    mtime=mtime or ent.stat().st_mtime,
                    has_db=os.path.isdir(os.path.join(path, "db")),
                    root=root,
                    edition=detect_edition(path),
                )
            )
    worlds.sort(key=lambda w: w.mtime, reverse=True)
    return worlds


def name_key(name: str) -> str:
    """世界名的比较键：忽略大小写、首尾空白、连续空白。

    换设备 / 重装后世界目录名（uid）会变，只剩「显示名」认得出来；
    客户端改写名字时偶尔会多带空格，所以比较前统一压成单空格。
    """
    return " ".join(str(name or "").split()).casefold()


def auto_matches(worlds: list[WorldInfo], uids, names) -> tuple[list[WorldInfo], dict[str, list[WorldInfo]]]:
    """哪些世界参与自动备份：**uid 精确命中优先，世界名兜底**。

    返回 `(命中的世界, 名字歧义表)`，命中的按 `worlds` 原顺序。

    规则（改之前先想清楚，这里错了会偷偷备份你没勾的世界）：
      1. uid 在 `uids` 里 → 命中。换设备前勾过的老 uid 也留着，回老设备照样认。
      2. uid 没命中但**显示名**在 `names` 里 → 命中（这就是换设备后的兜底）。
      3. 同名世界有 2 个以上、且都没有 uid 命中 → **不兜底**，记进歧义表让用户自己勾。
         宁可少备份，也不猜着备份一个同名副本。
      4. `path` 为空的世界（只在仓库里、本地已删）不参与。
    """
    uid_set = {str(u) for u in (uids or []) if str(u)}
    keys = {name_key(n) for n in (names or []) if name_key(n)}

    hit: set[str] = {w.uid for w in worlds if w.path and w.uid in uid_set}
    ambiguous: dict[str, list[WorldInfo]] = {}
    if keys:
        groups: dict[str, list[WorldInfo]] = {}
        for w in worlds:
            if not w.path:
                continue
            k = name_key(w.name)
            if k in keys:
                groups.setdefault(k, []).append(w)
        for k, members in groups.items():
            if any(w.uid in hit for w in members):
                continue                    # 已经按 uid 认出来了，不用兜底
            if len(members) == 1:
                hit.add(members[0].uid)
            else:
                ambiguous[k] = members
    return [w for w in worlds if w.uid in hit], ambiguous


def folder_busy(path: str) -> bool:
    """能否对目录做重命名 —— 游戏正在写存档时不行。"""
    if not os.path.isdir(path):
        return False
    probe = path.rstrip("\\/") + f".cvprobe{os.getpid()}"
    try:
        os.rename(path, probe)
    except OSError:
        return True
    try:
        os.rename(probe, path)
    except OSError:
        pass
    return False


# ---------------------------------------------------------------- 快照读取
def _manifest_path(archive: str) -> str:
    return os.path.splitext(archive)[0] + ".json"


def repo_world_dir(repo: str, uid: str) -> str:
    return os.path.join(repo, _safe_uid(uid))


def consolidate_repo(repo: str) -> list[str]:
    """把历史上以"非规范化目录名"存放的快照搬进 repo_world_dir，一个世界只留一个目录。

    两个仓库合并、或早期版本写过 `ETpUxHdzNso=` 这类目录时会出现分裂；
    这里做一次幂等整理，只移动不删除，目标同名文件已存在就原地保留。
    返回改动过的目录说明（用于日志/提示）。
    """
    changed: list[str] = []
    if not os.path.isdir(repo):
        return changed
    for name in sorted(os.listdir(repo)):
        src_dir = os.path.join(repo, name)
        if name.startswith(".") or not os.path.isdir(src_dir):
            continue
        for fn in list(os.listdir(src_dir)):
            if not fn.endswith(".json"):
                continue
            mp = os.path.join(src_dir, fn)
            try:
                with open(mp, "r", encoding="utf-8") as f:
                    m = json.load(f)
            except (OSError, ValueError):
                continue
            uid = m.get("world_uid") or name
            target_dir = repo_world_dir(repo, uid)
            if os.path.normcase(target_dir) == os.path.normcase(src_dir):
                continue
            os.makedirs(target_dir, exist_ok=True)
            moved_all = True
            for f in (mp, os.path.splitext(mp)[0] + ".zip"):
                if not os.path.isfile(f):
                    continue
                dst = os.path.join(target_dir, os.path.basename(f))
                if os.path.exists(dst):
                    moved_all = False       # 已经有一份，留在原处不动
                    continue
                try:
                    os.replace(f, dst)
                except OSError:
                    moved_all = False
            if moved_all:
                try:
                    os.rmdir(src_dir)
                except OSError:
                    pass
                changed.append(f"{name} → {os.path.basename(target_dir)}")
    return changed


def list_snapshots(repo: str, uid: str | None = None) -> list[Snapshot]:
    """列出仓库里的快照。

    注意：目录名可能是 `_safe_uid()` 规范化过的（会去掉世界名里的 `=`），
    所以**不能只按目录名定位**，必须按清单里的 world_uid 过滤 —— 否则同一个
    世界的旧快照会"消失"在时间线里。
    """
    out: list[Snapshot] = []
    if not os.path.isdir(repo):
        return out
    if uid:
        # 历史遗留目录名和当前规范化规则不一致时，靠清单里的 world_uid 过滤
        dirs = [
            os.path.join(repo, d)
            for d in os.listdir(repo)
            if os.path.isdir(os.path.join(repo, d)) and not d.startswith(".")
        ]
    else:
        dirs = [
            os.path.join(repo, d)
            for d in os.listdir(repo)
            if os.path.isdir(os.path.join(repo, d)) and not d.startswith(".")
        ]
    for d in dirs:
        if not os.path.isdir(d):
            continue
        for fn in os.listdir(d):
            if not fn.endswith(".json"):
                continue
            mp = os.path.join(d, fn)
            archive = os.path.splitext(mp)[0] + ".zip"
            try:
                with open(mp, "r", encoding="utf-8") as f:
                    m = json.load(f)
            except (OSError, ValueError):
                continue
            if not os.path.isfile(archive):
                continue  # 清单在、包不在（被手动删了）→ 忽略
            snap_uid = m.get("world_uid") or os.path.basename(d)
            if uid and snap_uid != uid:
                continue
            out.append(
                Snapshot(
                    uid=m.get("world_uid", os.path.basename(d)),
                    world_name=m.get("world_name", ""),
                    stamp=m.get("stamp", fn[:15]),
                    kind=m.get("kind", "manual"),
                    note=m.get("note", ""),
                    bytes_=int(m.get("bytes", 0)),
                    files=int(m.get("files", 0)),
                    fingerprint=m.get("fingerprint", ""),
                    archive=archive,
                    created_at=m.get("created_at", ""),
                    source=m.get("source", ""),
                    complete=bool(m.get("complete", True)),
                )
            )
    out.sort(key=lambda s: s.stamp, reverse=True)
    return out


def latest_snapshot(repo: str, uid: str) -> Snapshot | None:
    snaps = list_snapshots(repo, uid)
    return snaps[0] if snaps else None


@dataclass
class BackupEntry:
    """备份库里的一个世界：见过多少次快照、从什么时候到什么时候。"""

    uid: str
    name: str
    count: int
    latest: Snapshot
    earliest: Snapshot
    bytes_: int
    local_path: str = ""

    @property
    def local(self) -> bool:
        return bool(self.local_path)


def backup_library(repo: str) -> list[BackupEntry]:
    """把仓库里所有"备份过的世界"列出来，按最近备份时间倒序。"""
    idx: dict[str, list[Snapshot]] = {}
    for s in list_snapshots(repo):
        idx.setdefault(s.uid, []).append(s)
    out: list[BackupEntry] = []
    for uid, snaps in idx.items():
        if not snaps:
            continue
        name = next((s.world_name for s in snaps if s.world_name), uid)
        out.append(BackupEntry(
            uid=uid,
            name=name,
            count=len(snaps),
            latest=snaps[0],
            earliest=snaps[-1],
            bytes_=sum(s.bytes_ for s in snaps),
        ))
    out.sort(key=lambda e: e.latest.stamp, reverse=True)
    return out


def same_path(a: str, b: str) -> bool:
    if not a or not b:
        return False
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def snapshots_for(repo: str, uid: str, world_path: str) -> list[Snapshot]:
    """只取属于「这个路径上的世界」的快照。

    两个不同目录下可能出现同名文件夹，仅靠目录名归类会把它们混在一条时间线上。
    """
    out: list[Snapshot] = []
    for s in list_snapshots(repo, uid):
        if not s.source or not world_path:
            out.append(s)          # 老快照没记源路径，按目录名归
        elif same_path(s.source, world_path):
            out.append(s)
    return out


# ---------------------------------------------------------------- 建快照
COPY_RETRIES = 2          # 源目录在备份途中变了，最多再重拍几次
COPY_RETRY_DELAY = 0.8    # 每次重试前等多久（秒，按次数递增）


def _unlink(path: str) -> None:
    try:
        if os.path.exists(path):
            os.remove(path)
    except OSError:
        pass


def _pause(seconds: float, cancel=None) -> None:
    """可打断的小睡：取消时立刻抛 Cancelled，别让用户等完重试。"""
    end = time.monotonic() + max(0.0, seconds)
    while time.monotonic() < end:
        if cancel and cancel():
            raise Cancelled()
        time.sleep(min(0.1, max(0.0, end - time.monotonic())))


def _zip_world_files(files, part: str, compress_level: int, progress, cancel):
    """把 files 写进 part。

    返回 (指纹, 实际写入数, 实际写入字节, 打开前就消失的文件, 写完发现大小变了的文件)。
    指纹只算**真正进了包**的条目 —— 以前把没写进去的文件也算进指纹，导致这份
    快照和源目录的指纹永远对不上，自动备份每次都会再拍一张。
    """
    fp = hashlib.sha1()
    written = 0
    written_bytes = 0
    skipped: list[str] = []
    changed: list[str] = []
    total = sum(f[2] for f in files) or 1
    done = 0

    with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED, compresslevel=compress_level) as z:
        for abs_p, rel, size, mtime in files:
            if cancel and cancel():
                raise Cancelled()
            try:
                zi = zipfile.ZipInfo(rel, date_time=time.localtime(mtime)[:6])
            except (ValueError, OverflowError):
                zi = zipfile.ZipInfo(rel, date_time=time.localtime()[:6])
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.external_attr = 0o600 << 16

            try:
                src = open(abs_p, "rb")
            except OSError as exc:
                if os.path.exists(abs_p):
                    # 文件在、但读不了（被杀软/游戏锁住）—— 不能悄悄漏掉
                    raise BackupError(f"读取失败：{rel}（{exc}）") from exc
                skipped.append(rel)       # 遍历之后被游戏删了
                continue

            got = 0
            try:
                with src, z.open(zi, "w") as dst:
                    while True:
                        chunk = src.read(512 * 1024)
                        if not chunk:
                            break
                        dst.write(chunk)
                        got += len(chunk)
            except OSError:
                # 写到一半源文件没了/被截断：这个条目已经脏了，整份重来
                raise _Restart()

            fp.update(rel.encode("utf-8", "surrogateescape"))
            fp.update(b"\x00")
            fp.update(str(size).encode())
            fp.update(b"\x00")
            fp.update(str(_mt_bucket(mtime)).encode())
            fp.update(b"\n")
            written += 1
            written_bytes += got
            done += got
            if got != size:
                changed.append(rel)
            if progress:
                progress(done, total)
    return fp, written, written_bytes, skipped, changed


def create_snapshot(
    world_path: str,
    uid: str,
    world_name: str,
    repo: str,
    kind: str = "manual",
    note: str = "",
    compress_level: int = 1,
    progress=None,
    cancel=None,
) -> Snapshot:
    """把整个世界目录压成 zip 快照。失败/取消时不留半成品。"""
    if not os.path.isdir(world_path):
        raise BackupError("世界目录不存在，可能已被删除")

    wdir = repo_world_dir(repo, uid)
    os.makedirs(wdir, exist_ok=True)

    now = datetime.now()
    stamp = now.strftime("%Y%m%d-%H%M%S")
    base = f"{stamp}_{kind}"
    archive = os.path.join(wdir, base + ".zip")
    n = 1
    while os.path.exists(archive) or os.path.exists(_manifest_path(archive)):
        stamp = now.strftime("%Y%m%d-%H%M%S")
        base = f"{stamp}_{kind}_{n}"
        archive = os.path.join(wdir, base + ".zip")
        n += 1

    if not _walk_files(world_path):
        raise BackupError("这个世界里没有任何文件（还没下载到本地？）")

    part = archive + ".part"
    # 进度条回退会让人以为卡住了：重试时把已完成的量钉在最大值
    shown = {"done": 0}

    def _report(done: int, total: int):
        total = max(1, total)
        done = min(max(done, shown["done"]), total)
        shown["done"] = done
        if progress:
            progress(done, total)

    attempt = 0
    try:
        while True:
            attempt += 1
            files = _walk_files(world_path)
            if not files:
                raise BackupError("这个世界里没有任何文件（还没下载到本地？）")
            try:
                fp, written, written_bytes, skipped, changed = _zip_world_files(
                    files, part, compress_level, _report, cancel
                )
            except _Restart:
                _unlink(part)
                if attempt > COPY_RETRIES:
                    raise BackupError("游戏一直在写存档，这个文件反复读不完；请退出游戏后再备份")
                _pause(0.6 * attempt, cancel)
                continue

            # 写完回读一遍目录：游戏在你眼皮底下删了文件 / 又生成新文件，
            # 都不能假装成功 —— 这份快照要么重来，要么老实标记成"不完整"。
            before = {f[1] for f in files}
            after = {f[1] for f in _walk_files(world_path)}
            missing = sorted(before - after)
            appeared = sorted(after - before)
            if (missing or appeared or changed or skipped) and attempt <= COPY_RETRIES:
                _unlink(part)
                _pause(0.8 * attempt, cancel)
                continue
            break
    except BaseException:
        # 取消 / 出错都不许留 .part 半成品
        _unlink(part)
        raise

    complete = not (missing or appeared or changed or skipped)
    os.replace(part, archive)

    manifest = {
        "schema": SCHEMA,
        "world_uid": uid,
        "world_name": world_name,
        "stamp": stamp,
        "kind": kind,
        "note": note,
        "bytes": written_bytes,
        "files": written,
        "fingerprint": fp.hexdigest(),
        "created_at": now.isoformat(timespec="seconds"),
        "source": world_path,
        # 边玩边备份的留痕：complete=False 的快照能用，但少了点什么，界面上要标出来
        "complete": complete,
        "retries": attempt - 1,
        "missing": missing[:20],
        "appeared": appeared[:20],
        "changed": changed[:20],
        "skipped": skipped[:20],
    }
    mp = _manifest_path(archive)
    tmp = mp + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    os.replace(tmp, mp)

    return Snapshot(
        uid=uid,
        world_name=world_name,
        stamp=stamp,
        kind=kind,
        note=note,
        bytes_=written_bytes,
        files=written,
        fingerprint=fp.hexdigest(),
        archive=archive,
        created_at=manifest["created_at"],
        source=world_path,
        complete=complete,
    )


# ---------------------------------------------------------------- 恢复
def read_manifest(snap: Snapshot) -> dict:
    try:
        with open(_manifest_path(snap.archive), "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def trashed_snapshots(repo: str) -> list[dict]:
    """列出仓库 .trash 里还能还原的快照（清单 + 包都在的那些）。"""
    trash = os.path.join(repo, ".trash", "snapshots")
    out: list[dict] = []
    if not os.path.isdir(trash):
        return out
    for fn in sorted(os.listdir(trash), reverse=True):
        if not fn.endswith(".json"):
            continue
        mp = os.path.join(trash, fn)
        zp = os.path.splitext(mp)[0] + ".zip"
        if not os.path.isfile(zp):
            continue
        try:
            with open(mp, "r", encoding="utf-8") as f:
                m = json.load(f)
        except (OSError, ValueError):
            continue
        out.append({
            "json": mp,
            "zip": zp,
            "uid": m.get("world_uid") or "",
            "world_name": m.get("world_name") or "",
            "stamp": m.get("stamp") or "",
            "kind": m.get("kind") or "",
            "bytes": os.path.getsize(zp),
            "files": m.get("files") or 0,
        })
    return out


def restore_trashed(repo: str, item: dict) -> bool:
    """把回收站里的一份快照放回仓库（同名已存在就跳过，不覆盖）。"""
    uid = item.get("uid") or ""
    if not uid:
        return False
    dest_dir = repo_world_dir(repo, uid)
    # 先把两个目标都检查一遍再动手：否则可能出现"json 搬走了、zip 还躺在回收站"，
    # 而回收站列表只认成对的文件 —— 这一份就再也找不回来了。
    moves: list[tuple[str, str]] = []
    for src in (item["json"], item["zip"]):
        dst = os.path.join(dest_dir, os.path.basename(src))
        if os.path.exists(dst):
            return False
        moves.append((src, dst))
    os.makedirs(dest_dir, exist_ok=True)
    done: list[str] = []
    try:
        for src, dst in moves:
            shutil.move(src, dst)
            done.append(dst)
    except OSError:
        for dst in done:      # 回滚，保证回收站条目仍然完整
            try:
                shutil.move(dst, os.path.join(repo, ".trash", "snapshots",
                                             os.path.basename(dst)))
            except OSError:
                pass
        return False
    return True


_TRASHED_WORLD_RE = re.compile(r"^(\d{8}-\d{6})-(.+)$")


def trashed_worlds(repo: str) -> list[dict]:
    """列出 `.trash/worlds` 里还能放回去的世界文件夹。

    目录名是 `trash_world()` 起的「时间戳-原目录名」，同一秒清两个同名世界时
    末尾还会带 `-2`。原目录名（uid）必须解析出来，放回去时目录名也得原样还原，
    否则客户端会把这个世界当成新世界。
    """
    root = os.path.join(repo, ".trash", "worlds")
    out: list[dict] = []
    if not os.path.isdir(root):
        return out
    try:
        names = sorted(os.listdir(root), reverse=True)
    except OSError:
        return out
    for name in names:
        p = os.path.join(root, name)
        if not os.path.isdir(p):
            continue
        m = _TRASHED_WORLD_RE.match(name)
        stamp = m.group(1) if m else ""
        rest = m.group(2) if m else name
        uid = re.sub(r"-\d+$", "", rest) or rest
        files, size = _dir_stats(p)
        lvl = os.path.join(p, "levelname.txt")
        out.append({
            "type": "world",
            "dir": p,
            "trashed_name": name,
            "uid": uid,
            "world_name": read_world_name(p) if os.path.isfile(lvl) else uid,
            "stamp": stamp,
            "files": files,
            "bytes": size,
        })
    return out


def restore_trashed_world(repo: str, item: dict, roots: list[str]) -> str:
    """把回收站里的世界文件夹放回存档目录，返回落点；放不回去返回空串。

    目标里已经有同名文件夹就换下一个存档目录，一个都空不出来就放弃 ——
    覆盖会把现在这个世界删掉，比不还原更糟。
    """
    src = item.get("dir") or ""
    if not src or not os.path.isdir(src):
        return ""
    name = item.get("uid") or os.path.basename(src)
    for root in roots:
        if not root or not os.path.isdir(root):
            continue
        dest = os.path.join(root, name)
        if os.path.exists(dest):
            continue
        try:
            shutil.move(src, dest)
        except OSError:
            continue
        return dest
    return ""


def _dir_stats(path: str) -> tuple[int, int]:
    """(文件数, 字节数)。读不到的按 0 算，不让统计把整个操作拖垮。"""
    files = 0
    size = 0
    for dp, _dn, fns in os.walk(path):
        for fn in fns:
            files += 1
            try:
                size += os.path.getsize(os.path.join(dp, fn))
            except OSError:
                pass
    return files, size


def trash_report(repo: str) -> dict:
    """回收站现状：能还原的快照、旧存档副本、早期版本留在 `.trash` 根下的散件。

    三者都要统计：只报「快照」会让人以为回收站很小，实际旧存档副本可能几百 MB。
    """
    root = os.path.join(repo, ".trash")
    snap_dir = os.path.join(root, "snapshots")
    world_dir = os.path.join(root, "worlds")
    snaps = trashed_snapshots(repo)
    snap_files, snap_bytes = _dir_stats(snap_dir)
    world_files, world_bytes = _dir_stats(world_dir)
    worlds = 0
    if os.path.isdir(world_dir):
        try:
            worlds = len(os.listdir(world_dir))
        except OSError:
            worlds = 0
    strays: list[str] = []
    stray_bytes = 0
    if os.path.isdir(root):
        try:
            names = os.listdir(root)
        except OSError:
            names = []
        for name in names:
            if name in ("snapshots", "worlds"):
                continue
            p = os.path.join(root, name)
            strays.append(p)
            if os.path.isdir(p):
                stray_bytes += _dir_stats(p)[1]
            else:
                try:
                    stray_bytes += os.path.getsize(p)
                except OSError:
                    pass
    total = snap_bytes + world_bytes + stray_bytes
    return {
        "snapshots": len(snaps),          # 能还原的（清单 + 包成对）
        "snap_files": snap_files,         # snapshots 目录里的文件数（含残缺）
        "snap_bytes": snap_bytes,
        "worlds": worlds,                 # 旧存档副本份数
        "world_files": world_files,
        "world_bytes": world_bytes,
        "strays": strays,
        "stray_bytes": stray_bytes,
        "bytes": total,
        "empty": total == 0 and not snaps,
    }


def _rm_tree(path: str) -> None:
    """删一棵目录树；只读文件先去掉只读位再删（从别处复制来的存档常见）。"""
    for dp, dns, fns in os.walk(path, topdown=False):
        for fn in fns:
            p = os.path.join(dp, fn)
            try:
                os.remove(p)
            except PermissionError:
                os.chmod(p, stat.S_IWRITE)
                os.remove(p)
        for dn in dns:
            p = os.path.join(dp, dn)
            try:
                os.rmdir(p)
            except PermissionError:
                os.chmod(p, stat.S_IWRITE)
                os.rmdir(p)
    os.rmdir(path)


def purge_trash(repo: str) -> dict:
    """彻底清空回收站：`.trash` 下的所有内容，保留下 `.trash/snapshots|worlds` 两个空目录。

    只动 `.trash`，仓库里正常的快照一份都不碰。删不掉的（被占用/没权限）记进
    `failed` 而不是抛异常 —— 清了一半也要把结果如实告诉用户。
    """
    root = os.path.join(repo, ".trash")
    res = {"files": 0, "bytes": 0, "failed": []}
    if not os.path.isdir(root):
        return res

    def one(p: str) -> None:
        is_dir = os.path.isdir(p) and not os.path.islink(p)
        if is_dir:
            files, size = _dir_stats(p)
        else:
            files, size = 1, 0
            try:
                size = os.path.getsize(p)
            except OSError:
                pass
        try:
            if is_dir:
                _rm_tree(p)
            else:
                os.remove(p)
        except OSError as exc:
            res["failed"].append(f"{os.path.basename(p)}（{exc.strerror or exc}）")
            return
        res["files"] += files
        res["bytes"] += size

    try:
        names = sorted(os.listdir(root))
    except OSError as exc:
        res["failed"].append(f".trash（{exc.strerror or exc}）")
        return res

    for name in names:
        if name in ("snapshots", "worlds"):
            sub = os.path.join(root, name)
            try:
                inner = sorted(os.listdir(sub))
            except OSError:
                continue
            for it in inner:
                one(os.path.join(sub, it))
        else:
            one(os.path.join(root, name))

    for name in ("snapshots", "worlds"):     # 目录留着，下次删除直接可用
        try:
            os.makedirs(os.path.join(root, name), exist_ok=True)
        except OSError:
            pass
    return res


def make_world_identity(world_dir: str, display_name: str = "") -> bool:
    """给"新增出来的世界"换一份自己的身份，否则客户端不会把它当成第二个世界。

    网易客户端每个世界目录里有 `config`（JSON），里面 `world_record.level_id`
    和 `world_record.path` 写的是**原世界**的目录名，`archive_id` 也是原世界的。
    原样复制出来的副本内部 ID 一模一样，客户端会按 ID 去重，只列出一条。

    这里把 level_id/path 改成新目录名、重新生成 archive_id、打上 is_copy 标记，
    并顺手更新 levelname.txt 的显示名。没有 config 的世界（纯基岩版存档）直接跳过。
    """
    cfg_path = os.path.join(world_dir, "config")
    if not os.path.isfile(cfg_path):
        return False
    uid = os.path.basename(world_dir.rstrip("\\/"))
    try:
        with open(cfg_path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return False
    if not isinstance(data, dict):
        return False

    rec = data.get("world_record")
    if not isinstance(rec, dict):
        rec = {}
        data["world_record"] = rec

    old_archive = str(data.get("archive_id") or "")
    prefix = (old_archive[:10] if old_archive[:10].isdigit() else "")
    if not prefix:
        prefix = str(data.get("uid") or "2")[:10].ljust(10, "0")
    data["archive_id"] = prefix + "".join(str(random.randint(0, 9)) for _ in range(10))
    rec["level_id"] = uid
    rec["path"] = uid
    rec["is_copy"] = True
    rec["is_local"] = True
    data["cv_orphan"] = True   # 标记：这是我们造的副本，客户端不一定认得
    if display_name:
        rec["name"] = display_name
    try:
        with open(cfg_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
    except OSError:
        return False

    if display_name:
        name_file = os.path.join(world_dir, "levelname.txt")
        try:
            with open(name_file, "w", encoding="utf-8") as f:
                f.write(display_name)
        except OSError:
            pass
    return True


def adopt_imported_world(world_dir: str, display_name: str = "") -> dict:
    """把"刚导入进来的世界"整理成客户端认得的形态。

    导出包里的文件夹名是给人看的中文名（`养老_20261125-2350`），直接解压进
    `minecraftWorlds` 会被客户端**完全无视** —— 它只列 UUID 或 11 字符
    base64 + `=` 形态的目录。所以导入时必须：

      1. 目录改名成合法 ID（`new_world_id()`），显示名留给 levelname.txt / config.name
      2. `config` 里的 `level_id` / `path` 跟新目录名对齐（否则按 ID 去重，只列一条）
      3. `archive_id` 和同目录下别的世界撞车时重新生成（保留账号前缀）

    没有 config 的世界（纯基岩版存档）只做改名，不凭空造身份。
    返回 {"dir": 最终路径, "name": 显示名, "renamed": 是否改过名}
    """
    cur = os.path.basename(world_dir.rstrip("\\/"))
    root = os.path.dirname(world_dir.rstrip("\\/"))
    final = world_dir
    renamed = False

    if not is_valid_world_dirname(cur):
        taken = {n.lower() for n in os.listdir(root) if n.lower() != cur.lower()}
        new_name = new_world_id(taken)
        target = os.path.join(root, new_name)
        os.rename(world_dir, target)
        final = target
        renamed = True

    uid = os.path.basename(final.rstrip("\\/"))
    # 显示名优先级：包里自带的 levelname.txt（玩家可能改过名）> 调用方给的名字 > 目录名
    name = ""
    try:
        with open(os.path.join(final, "levelname.txt"), "r", encoding="utf-8-sig",
                  errors="replace") as f:
            name = f.read().strip().strip("\ufeff")
    except OSError:
        name = ""
    name = name or (display_name or "").strip() or uid

    cfg_path = os.path.join(final, "config")
    if os.path.isfile(cfg_path):
        try:
            with open(cfg_path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = None
        if isinstance(data, dict):
            rec = data.get("world_record")
            if not isinstance(rec, dict):
                rec = {}
                data["world_record"] = rec
            rec["level_id"] = uid
            rec["path"] = uid
            rec["name"] = name
            # 同目录里已经有世界用了这个 archive_id → 客户端会按 ID 去重，只显示一条
            mine = str(data.get("archive_id") or "")
            if mine and _archive_id_taken(root, mine, uid):
                old = mine
                prefix = old[:10] if old[:10].isdigit() else ""
                if not prefix:
                    prefix = str(data.get("uid") or "2")[:10].ljust(10, "0")
                data["archive_id"] = prefix + "".join(
                    str(random.randint(0, 9)) for _ in range(10)
                )
            try:
                with open(cfg_path, "w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False)
            except OSError:
                pass

    try:
        with open(os.path.join(final, "levelname.txt"), "w", encoding="utf-8") as f:
            f.write(name)
    except OSError:
        pass

    return {"dir": final, "name": name, "renamed": renamed}


def java_folder_name(title: str) -> str:
    """Java 版的世界名**就是**文件夹名：去掉 Windows 不让用的字符，限个长度。"""
    keep = "".join(c for c in str(title or "")
                   if c not in '<>:"/\\|?*' and ord(c) >= 32)
    keep = keep.strip().rstrip(". ")
    return keep[:60] or "导入的世界"


def import_java_world(staging: str, root: str, fallback_name: str = "") -> dict:
    """Java 存档落地：目录名 = level.dat 里的世界名，不写 levelname.txt、不碰 config。

    网易那套"目录名换成 UUID + 写 levelname.txt"对 Java 版是错的 ——
    Java 直接拿文件夹名当世界名显示，换成 UUID 列表里就只剩一串看不懂的字符。
    """
    name = ""
    try:
        with open(os.path.join(staging, "level.dat"), "rb") as f:
            _ed, info, _notes = level_dat_info(f.read(), EDITION_JAVA)
        name = info["name"]
    except (OSError, ValueError, struct.error, EOFError):
        name = ""
    base = java_folder_name(name or fallback_name)
    try:
        taken = {n.lower() for n in os.listdir(root)}
    except OSError:
        taken = set()
    final = os.path.join(root, base)
    n = 2
    while os.path.basename(final).lower() in taken or os.path.exists(final):
        final = os.path.join(root, f"{base} ({n})")
        n += 1
    os.rename(staging, final)
    return {"dir": final, "name": os.path.basename(final), "renamed": True}


def _archive_id_taken(root: str, archive_id: str, skip_uid: str) -> bool:
    """存档根目录里别的世界是不是已经用了这个 archive_id。"""
    try:
        names = os.listdir(root)
    except OSError:
        return False
    for n in names:
        if n == skip_uid or n.startswith(".") or n.startswith("cv_"):
            continue
        cfg = os.path.join(root, n, "config")
        if not os.path.isfile(cfg):
            continue
        try:
            with open(cfg, "r", encoding="utf-8") as f:
                other = json.load(f)
        except (OSError, ValueError):
            continue
        if isinstance(other, dict) and str(other.get("archive_id") or "") == archive_id:
            return True
    return False


def restore_snapshot(
    snap: Snapshot,
    world_dir: str,
    repo: str,
    progress=None,
    cancel=None,
    make_pre_snapshot: bool = True,
) -> dict:
    """安全恢复。步骤：解压到临时目录 → 校验 → 换入 → 旧目录进回收区。

    任何一步失败都不会让目标存档处于半残状态。
    """
    if not os.path.isfile(snap.archive):
        raise BackupError("快照文件不见了")

    parent = os.path.dirname(world_dir.rstrip("\\/"))
    os.makedirs(parent, exist_ok=True)
    ts = time.strftime("%Y%m%d-%H%M%S")
    staging = os.path.join(parent, f".cv_restoring_{ts}_{os.getpid()}")
    if os.path.isdir(staging):
        shutil.rmtree(staging, ignore_errors=True)
    os.makedirs(staging, exist_ok=True)

    pre_snap = None
    moved_old = None
    try:
        # 1) 解压
        with zipfile.ZipFile(snap.archive) as z:
            infos = [i for i in z.infolist() if not i.is_dir()]
            total = sum(i.file_size for i in infos) or 1
            done = 0
            for info in infos:
                if cancel and cancel():
                    raise Cancelled()
                name = info.filename.replace("\\", "/")
                if name.startswith("/") or ".." in name.split("/") or ":" in name:
                    raise BackupError(f"快照里有非法路径：{name}")
                target = os.path.join(staging, *name.split("/"))
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with z.open(info) as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst, 512 * 1024)
                try:
                    t = time.mktime(info.date_time + (0, 0, -1))
                    os.utime(target, (t, t))
                except (ValueError, OverflowError, OSError):
                    pass
                done += info.file_size
                if progress:
                    progress(done, total)

        # 2) 校验文件数：以 zip 里实际条目为准（清单里的 files 可能是老版本记的，会偏大）
        got = sum(len(fs) for _dp, _dn, fs in os.walk(staging))
        if got != len(infos):
            raise BackupError(
                f"解压后文件数不一致（包里有 {len(infos)} 个，解出 {got} 个），已取消恢复"
            )

        # 3) 恢复前给当前存档留底
        if make_pre_snapshot and os.path.isdir(world_dir):
            try:
                has_content = any(True for _ in os.scandir(world_dir))
            except OSError:
                has_content = False
            if has_content:
                try:
                    pre_snap = create_snapshot(
                        world_dir,
                        snap.uid,
                        snap.world_name or os.path.basename(world_dir),
                        repo,
                        kind="pre-restore",
                        note=f"恢复 {snap.time_text} 之前的自动留底",
                        compress_level=1,
                    )
                except (BackupError, OSError, Cancelled):
                    pre_snap = None  # 留底失败不阻断恢复，但下面会告知

        # 4) 换入
        if os.path.isdir(world_dir):
            moved_old = os.path.join(parent, f".{os.path.basename(world_dir)}.old-{ts}")
            try:
                os.rename(world_dir, moved_old)
            except OSError as exc:
                raise Occupied("存档正被游戏占用，请先完全退出游戏再恢复") from exc
        try:
            os.rename(staging, world_dir)
        except OSError:
            if moved_old and os.path.isdir(moved_old):
                try:
                    os.rename(moved_old, world_dir)
                except OSError:
                    pass
            raise

        # 5) 旧目录进回收区（尽力而为，失败也不影响恢复结果）
        trash_note = ""
        trashed_to = ""
        if moved_old and os.path.isdir(moved_old):
            # 统一放 .trash/worlds（和"清理多余副本"同一个地方），
            # 否则会堆在 .trash 根下：界面看不到、也没有任何清理入口
            trash_dir = os.path.join(repo, ".trash", "worlds")
            try:
                os.makedirs(trash_dir, exist_ok=True)
                base = f"{ts}-{_safe_uid(snap.uid)}"
                dest = os.path.join(trash_dir, base)
                n = 2
                while os.path.exists(dest):
                    dest = os.path.join(trash_dir, f"{base}-{n}")
                    n += 1
                shutil.move(moved_old, dest)
                trashed_to = dest
            except OSError:
                trash_note = f"旧存档留在原处：{os.path.basename(moved_old)}，确认无误后可手动删除"

        return {
            "ok": True,
            "pre_snapshot": pre_snap,
            "trash_note": trash_note,
            "trash_dir": trashed_to,
        }
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise


# ---------------------------------------------------------------- 删除 / 清理 / 校验
def delete_snapshot(snap: Snapshot, repo: str) -> str:
    """删掉的快照进仓库 .trash，不直接销毁。返回回收区路径。

    json 和 zip **必须成对改名**：两个世界在同一秒拍的快照文件名相同，
    以前只给 zip 加 `_N` 后缀、json 却按原名移动，会把清单和包错配到别的世界上。
    """
    trash = os.path.join(repo, ".trash", "snapshots")
    os.makedirs(trash, exist_ok=True)
    base = os.path.splitext(os.path.basename(snap.archive))[0]
    mp = _manifest_path(snap.archive)
    n = 0
    while True:
        stem = base if n == 0 else f"{base}_{n}"
        dest = os.path.join(trash, stem + ".zip")
        jdest = os.path.join(trash, stem + ".json")
        if not os.path.exists(dest) and not os.path.exists(jdest):
            break
        n += 1
    shutil.move(snap.archive, dest)
    if os.path.exists(mp):
        try:
            shutil.move(mp, jdest)
        except OSError:
            pass
    return dest


def verify_snapshot(snap: Snapshot) -> tuple[bool, str]:
    """用 zip 自带 CRC 校验完整性。"""
    try:
        with zipfile.ZipFile(snap.archive) as z:
            bad = z.testzip()
            if bad:
                return False, f"文件校验失败：{bad}"
            count = len([i for i in z.infolist() if not i.is_dir()])
            if snap.files and count != snap.files:
                return False, f"文件数不符（清单 {snap.files}，实际 {count}）"
        if not snap.complete:
            # 包本身没问题，是拍的时候源目录还在被游戏改：少了几个文件
            return False, f"不完整 · {count} 个文件（拍摄时游戏正在写存档，建议用相邻时间的快照）"
        return True, f"完整 · {count} 个文件"
    except (OSError, zipfile.BadZipFile) as exc:
        return False, f"快照损坏：{exc}"


@dataclass
class CleanupPlan:
    """一次清理的结果：删了哪几份、腾出多少空间。

    `removed` 里只会出现自动类快照（自动 / 退出 / 启动）；手动备份和
    「恢复前」快照永远不会进这个列表 —— 这是硬规则，别在调用方再放宽。
    """

    removed: list[Snapshot] = field(default_factory=list)
    freed: int = 0
    worlds: int = 0
    skipped: int = 0        # 因为取消/占用没删成的份数

    @property
    def count(self) -> int:
        return len(self.removed)


def _auto_by_world(repo: str, uid: str | None = None) -> dict[str, list[Snapshot]]:
    """按世界分组，每组按时间**从新到旧**排好。只收自动类快照。"""
    groups: dict[str, list[Snapshot]] = {}
    for s in list_snapshots(repo, uid):
        if s.kind in AUTO_KINDS:
            groups.setdefault(s.uid, []).append(s)
    for lst in groups.values():
        lst.sort(key=lambda s: s.stamp, reverse=True)
    return groups


def cleanup_old_autos(repo: str, keep: int, uid: str | None = None,
                      should_stop=None, keep_days: int = 0) -> CleanupPlan:
    """定时清理：每个世界只留最新 `keep` 份自动存档，多出来的从**最老的**开始删。

    - `keep` 小于 1 会被当成 1：绝不把自动存档删干净（至少留一份能回滚）。
    - `keep_days` 大于 0 时再多留一层：最近 N 天里**每天最后一份**不删。
      只按份数删有个坑 —— 10 分钟一拍、留 8 份，历史就只有 80 分钟；
      昨天下午那次"进错洞把家炸了"根本找不到昨天的档回。按天保底之后，
      近期靠份数、远处靠天，历史一下子从"一个多小时"变成"半个月"。
    - 手动备份永不参与（`AUTO_KINDS` 不含 manual / pre-restore）。
    - 删除走 `delete_snapshot`，即移进仓库的 `.trash`，还能捞回来。
    - `should_stop` 是个无参函数，返回 True 表示用户在退出/取消，立刻收手。
    """
    keep = max(1, int(keep or 1))
    keep_days = max(0, int(keep_days or 0))
    plan = CleanupPlan()
    cutoff = time.time() - keep_days * 86400 if keep_days else 0
    for u, autos in _auto_by_world(repo, uid).items():
        protected = {id(s) for s in autos[:keep]}
        if keep_days:
            seen_days: set[str] = set()
            for s in autos:                       # 已经是从新到旧
                try:
                    ts = time.mktime(time.strptime(s.stamp[:15], "%Y%m%d-%H%M%S"))
                except (ValueError, OverflowError):
                    continue
                if ts < cutoff:
                    break                          # 再往前的都超出天数了
                day = s.stamp[:8]
                if day not in seen_days:
                    seen_days.add(day)             # 这一天最新的一份留着
                    protected.add(id(s))
        victims = [s for s in autos if id(s) not in protected]
        if not victims:
            continue
        hit = False
        for snap in victims:
            if should_stop is not None and should_stop():
                plan.skipped += 1
                continue
            try:
                delete_snapshot(snap, repo)
            except OSError:
                plan.skipped += 1
                continue
            plan.removed.append(snap)
            plan.freed += max(0, int(snap.bytes_ or 0))
            hit = True
        if hit:
            plan.worlds += 1
    return plan


def prune_snapshots(repo: str, uid: str, keep: int, keep_days: int = 0) -> list[str]:
    """只清理自动类快照，手动备份永不自动删除。返回被删的 stamp 列表。"""
    # 备份完成后顺手清一次，和「定时清理」共用同一套规则
    plan = cleanup_old_autos(repo, keep, uid=uid, keep_days=keep_days)
    return [s.stamp for s in plan.removed]



# ================================================================ 存档体检
# 光"zip 没坏"不等于"游戏能打开"。下面这套检查模拟游戏加载存档时真正在意的东西：
# 头部/长度、level.dat 能不能按 NBT 解析、levelname 是否对得上、
# leveldb 的 CURRENT 是否指向存在的 MANIFEST、有没有 0 字节文件。

@dataclass
class CheckItem:
    level: str      # ok | warn | fail
    title: str
    detail: str = ""


@dataclass
class CheckReport:
    items: list[CheckItem] = field(default_factory=list)
    source: str = ""
    world_name: str = ""
    version_tag: str = ""
    edition: str = ""        # java / bedrock / ""（认不出来）

    @property
    def verdict(self) -> str:
        if any(i.level == "fail" for i in self.items):
            return "fail"
        if any(i.level == "warn" for i in self.items):
            return "warn"
        return "ok"

    def add(self, level: str, title: str, detail: str = ""):
        self.items.append(CheckItem(level, title, detail))

    @property
    def counts(self) -> tuple[int, int, int]:
        return (
            sum(1 for i in self.items if i.level == "ok"),
            sum(1 for i in self.items if i.level == "warn"),
            sum(1 for i in self.items if i.level == "fail"),
        )


class _Nbt:
    """够用的 NBT 读取器：只取顶层标量，容器照常消费掉。

    `endian` 区分两版存档：基岩版是小端（`<`），Java 版是大端（`>`）。
    """

    def __init__(self, buf: bytes, endian: str = "<"):
        self.b = buf
        self.e = endian
        self.i = 0
        self.n = len(buf)

    def _take(self, k: int) -> bytes:
        if self.i + k > self.n:
            raise ValueError("数据提前结束")
        v = self.b[self.i:self.i + k]
        self.i += k
        return v

    def u8(self) -> int:
        return self._take(1)[0]

    def u16(self) -> int:
        return struct.unpack(self.e + "H", self._take(2))[0]

    def i32(self) -> int:
        return struct.unpack(self.e + "i", self._take(4))[0]

    def i64(self) -> int:
        return struct.unpack(self.e + "q", self._take(8))[0]

    def f32(self) -> float:
        return struct.unpack(self.e + "f", self._take(4))[0]

    def f64(self) -> float:
        return struct.unpack(self.e + "d", self._take(8))[0]

    def string(self) -> str:
        k = self.u16()
        return self._take(k).decode("utf-8", "replace")

    def payload(self, t: int):
        if t == 1:
            return struct.unpack(self.e + "b", self._take(1))[0]
        if t == 2:
            return struct.unpack(self.e + "h", self._take(2))[0]
        if t == 3:
            return self.i32()
        if t == 4:
            return self.i64()
        if t == 5:
            return self.f32()
        if t == 6:
            return self.f64()
        if t == 7:                      # byte array
            k = self.i32()
            self._take(k)
            return None
        if t == 8:                      # string
            return self.string()
        if t == 9:                      # list
            sub = self.u8()
            k = self.i32()
            out = []
            for _ in range(max(0, k)):
                out.append(self.payload(sub))
            return out
        if t == 10:                     # compound
            return self.compound()
        if t == 11:                     # int array
            k = self.i32()
            self._take(4 * k)
            return None
        if t == 12:                     # long array
            k = self.i32()
            self._take(8 * k)
            return None
        raise ValueError(f"未知的 NBT 类型 {t}")

    def compound(self) -> dict:
        out = {}
        while True:
            t = self.u8()
            if t == 0:
                break
            name = self.string()
            try:
                out[name] = self.payload(t)
            except ValueError:
                raise
        return out


def inspect_level_dat(data: bytes) -> tuple[dict, list[str]]:
    """Bedrock level.dat = [4B 版本][4B NBT 长度][NBT]。返回 (字段, 说明)。"""
    notes: list[str] = []
    if len(data) < 16:
        raise ValueError(f"level.dat 只有 {len(data)} 字节，不可能是正常存档")
    ver, length = struct.unpack_from("<ii", data, 0)
    if not (0 < ver <= 64):
        notes.append(f"头部版本号异常（{ver}）")
    body = data[8:8 + length]
    if len(body) != length:
        notes.append(f"声明长度 {length} 与实际内容 {len(body)} 不符（文件可能被截断）")
    if not body or body[0] != 0x0A:
        raise ValueError("NBT 不是以 TAG_Compound 开头，level.dat 结构损坏")
    r = _Nbt(body)
    r.i = 1
    try:
        name_len = r.u16()
        r._take(name_len)
    except ValueError:
        pass
    root = r.compound()
    if length + 8 != len(data):
        notes.append(f"文件尾部多出 {len(data) - 8 - length} 字节（通常无影响）")
    return root, notes


def inspect_java_level_dat(data: bytes) -> tuple[dict, list[str]]:
    """Java level.dat = gzip 压缩的**大端** NBT（没有 8 字节版本头）。

    里面是一棵 `{Data: {LevelName, DataVersion, ...}, Version: {Name}}`。
    """
    notes: list[str] = []
    if data[:2] == b"\x1f\x8b":
        try:
            body = gzip.decompress(data)
        except (OSError, EOFError) as exc:
            raise ValueError(f"gzip 解不开（{exc}），文件可能被截断") from exc
    else:
        body = data
        notes.append("没有 gzip 头，正常的 Java 存档是压缩的")
    if len(body) < 4:
        raise ValueError(f"解压后只有 {len(body)} 字节，不可能是正常存档")
    if body[0] != 0x0A:
        raise ValueError("NBT 不是以 TAG_Compound 开头，level.dat 结构损坏")
    r = _Nbt(body, ">")
    r.i = 1
    try:
        name_len = r.u16()
        r._take(name_len)
    except ValueError:
        pass
    return r.compound(), notes


def level_dat_info(data: bytes, edition: str = "") -> tuple[str, dict, list[str]]:
    """两版存档统一入口：返回 (版本, 体检关心的字段, 说明)。

    字段：`name`（世界名）、`version`（给人看的版本描述）、`last_opened`。
    """
    ed = edition or (EDITION_JAVA if data[:2] == b"\x1f\x8b" else EDITION_BEDROCK)
    if ed == EDITION_JAVA:
        root, notes = inspect_java_level_dat(data)
        data_c = root.get("Data") if isinstance(root.get("Data"), dict) else root
        name = data_c.get("LevelName")
        ver = ""
        for holder in (data_c.get("Version"), root.get("Version")):
            if isinstance(holder, dict) and isinstance(holder.get("Name"), str):
                ver = holder["Name"]
                break
        dv = data_c.get("DataVersion")
        info = {
            "name": name if isinstance(name, str) else "",
            "version": ver or (f"数据版本 {dv}" if isinstance(dv, int) else ""),
            "last_opened": "",
        }
        return ed, info, notes

    root, notes = inspect_level_dat(data)
    lname = root.get("LevelName")
    sv = root.get("StorageVersion")
    lov = root.get("lastOpenedWithVersion")
    info = {
        "name": lname if isinstance(lname, str) else "",
        "version": f"存储版本 {sv}" if isinstance(sv, int) else "",
        "last_opened": (".".join(str(x) for x in lov[:4])
                        if isinstance(lov, list) and lov else ""),
    }
    return ed, info, notes


def _check_db(db_dir: str, rep: CheckReport, prefix: str = ""):
    if not os.path.isdir(db_dir):
        rep.add("fail", f"{prefix}没有 db 目录", "没有地形数据，游戏会当成空世界重新生成")
        return
    try:
        entries = os.listdir(db_dir)
    except OSError as exc:
        rep.add("fail", f"{prefix}db 目录读不了", str(exc))
        return
    names = set(entries)
    ldb = [n for n in entries if n.endswith(".ldb")]
    log = [n for n in entries if n.endswith(".log")]
    if not ldb and not log:
        # leveldb 已经初始化过（有 CURRENT）但一个数据文件都没有 —— 这是
        # "世界里建好了、还没进去过"的正常形态，不是坏档；判 fail 会吓到用户
        if os.path.isfile(os.path.join(db_dir, "CURRENT")):
            rep.add("warn", f"{prefix}db 里还没有地形数据",
                    "新建但还没进去过的世界就是这样，进游戏后会自动生成")
        else:
            rep.add("fail", f"{prefix}db 里没有任何数据文件",
                    "存档可能是空的或没下载完整")
        return

    current = os.path.join(db_dir, "CURRENT")
    manifests = [n for n in entries if n.startswith("MANIFEST-")]
    if not os.path.isfile(current):
        rep.add("fail", f"{prefix}缺少 db/CURRENT", "leveldb 缺少元数据文件，游戏可能无法读取")
    else:
        try:
            with open(current, "rb") as f:
                raw = f.read(128)
        except OSError:
            raw = b""
        text = ""
        try:
            text = raw.decode("ascii").strip()
        except UnicodeDecodeError:
            text = ""
        is_pointer = bool(re.fullmatch(r"MANIFEST-\d+", text))
        if is_pointer:
            if text in names:
                rep.add("ok", f"{prefix}leveldb 清单指向正确", text)
            else:
                rep.add("fail", f"{prefix}CURRENT 指向的 {text} 不存在",
                        "地形数据文件缺失（备份时可能正被游戏写入）")
        elif manifests:
            # 网易版有一部分世界的 CURRENT 是私有编码的二进制，不是标准指针文本
            rep.add("ok", f"{prefix}db 元数据完整",
                    f"CURRENT 为网易版私有编码，已跳过指针校验；清单文件 {len(manifests)} 个")
        else:
            rep.add("warn", f"{prefix}CURRENT 不是标准格式，也没有 MANIFEST 清单文件",
                    "大概率能进游戏（由日志文件恢复），但建议换一份更早的快照对比")

    if ldb:
        rep.add("ok", f"{prefix}有 {len(ldb)} 个地形数据文件（.ldb）",
                f"另有 {len(log)} 个写入日志")
    zero_ldb = [n for n in ldb if os.path.getsize(os.path.join(db_dir, n)) == 0]
    if zero_ldb:
        rep.add("warn", f"{prefix}有 {len(zero_ldb)} 个 0 字节的 .ldb 数据文件",
                ", ".join(zero_ldb[:3]) + "（数据块可能是空的，建议对比其他快照）")
    # 0 字节的 .log 是 leveldb 正常的空写入日志，不报警


def _check_region(world_path: str, rep: CheckReport, prefix: str = ""):
    """Java 版的地形检查：region/r.X.Z.mca，每个文件是 4KB 扇区的整数倍。"""
    region = os.path.join(world_path, "region")
    if not os.path.isdir(region):
        # 新建、还没保存过的 Java 世界就没有 region/，判 fail 会误伤
        rep.add("warn", f"{prefix}没有 region 目录",
                "Java 版的地形都在这里；新建后还没保存过的世界会是空的")
        return
    try:
        entries = os.listdir(region)
    except OSError as exc:
        rep.add("fail", f"{prefix}region 目录读不了", str(exc))
        return
    mca = sorted(n for n in entries if re.fullmatch(r"r\.-?\d+\.-?\d+\.mca", n))
    if not mca:
        rep.add("warn", f"{prefix}region 里还没有地形文件（.mca）",
                "新建后还没进去过的世界就是这样，进游戏保存后会生成")
        return

    bad: list[tuple[str, str]] = []
    for n in mca:
        try:
            size = os.path.getsize(os.path.join(region, n))
        except OSError:
            bad.append((n, "读不了"))
            continue
        if size < 8192 or size % 4096:
            # 头部 8KB 是区块索引；整个文件必须是 4KB 的整数倍
            bad.append((n, f"{size} 字节"))
    if bad:
        rep.add("warn", f"{prefix}有 {len(bad)} 个地形文件长度不对",
                "、".join(f"{n}（{why}）" for n, why in bad[:3])
                + "　可能没复制完整，建议换相邻时间的快照对比")
    else:
        rep.add("ok", f"{prefix}有 {len(mca)} 个地形文件（.mca）", "长度与区块索引都正常")


def peek_world_zip(path: str) -> dict:
    """不开工先看一眼：这个 zip 是什么世界、要不要剥掉一层顶层文件夹。

    网易客户端自己导出的包是 `<世界uid>/level.dat...`；本工具的快照是
    `level.dat...` 直接在根上。两种都要能导入。
    """
    out = {
        "path": path, "folder": "", "world_name": "", "files": 0, "bytes": 0,
        "prefix": "", "has_level": False, "error": "", "edition": "",
    }
    try:
        with zipfile.ZipFile(path) as z:
            infos = [i for i in z.infolist() if not i.is_dir()]
            out["files"] = len(infos)
            out["bytes"] = sum(i.file_size for i in infos)
            names = [i.filename.replace("\\", "/") for i in infos]
            # 找 level.dat：可能在根上，也可能在一个顶层文件夹里。
            # 不能要求"包里只有一个顶层" —— 用户自己压包时常在旁边多一个
            # 说明.txt / __MACOSX / .DS_Store，那样会把好包判成坏包。
            if "level.dat" in names:
                prefix = ""
            else:
                cands = {
                    n.rsplit("/", 1)[0]
                    for n in names
                    if n.endswith("/level.dat")
                }
                cands = {c for c in cands if c and "/" not in c}   # 只认一层文件夹
                prefix = (next(iter(cands)) + "/") if len(cands) == 1 else ""
            out["prefix"] = prefix
            rel = {n[len(prefix):]: n for n in names}
            out["has_level"] = "level.dat" in rel
            out["edition"] = edition_of_names(rel)
            out["folder"] = (prefix.rstrip("/") if prefix
                             else os.path.splitext(os.path.basename(path))[0])
            if out["has_level"]:
                try:
                    data = z.read(rel["level.dat"])
                    ed, info, _notes = level_dat_info(data, out["edition"])
                    out["edition"] = ed
                    if info["name"]:
                        out["world_name"] = info["name"]
                except (ValueError, struct.error, OSError, EOFError):
                    pass
    except (OSError, zipfile.BadZipFile) as exc:
        out["error"] = f"打不开：{exc}"
    return out


def check_world_dir(world_path: str, edition: str = "") -> CheckReport:
    """体检一个磁盘上的世界目录（恢复后的实际状态）。

    Java 版和基岩版的地形放法完全不同，`edition` 不传就按文件自己认；
    绝不能拿基岩版的标准（db/ + leveldb）去量 Java 存档。
    """
    rep = CheckReport(source=world_path)
    if not os.path.isdir(world_path):
        rep.add("fail", "世界目录不存在", world_path)
        return rep

    ed = edition or detect_edition(world_path)
    rep.edition = ed

    level = os.path.join(world_path, "level.dat")
    if not os.path.isfile(level):
        rep.add("fail", "缺少 level.dat", "游戏不会把这个文件夹当成世界")
    else:
        try:
            with open(level, "rb") as f:
                data = f.read()
            ed, info, notes = level_dat_info(data, ed)
            rep.edition = ed
            for nt in notes:
                rep.add("warn", "level.dat 头部提醒", nt)
            if info["name"]:
                rep.world_name = info["name"]
                rep.add("ok", "level.dat 能正常解析", f"世界名：{info['name']}")
            else:
                rep.add("warn", "level.dat 里没读到世界名",
                        "可能能进游戏，但世界列表里会显示成文件夹名")
            if info["version"]:
                rep.version_tag = info["version"]
                rep.add("ok", "存档版本字段正常", info["version"])
            if info["last_opened"]:
                rep.add("ok", "记录了最后打开的游戏版本", info["last_opened"])
        except (OSError, ValueError, struct.error, EOFError) as exc:
            rep.add("fail", "level.dat 解析失败", f"{exc}（这个存档大概率打不开）")

    if rep.edition == EDITION_JAVA:
        _check_region(world_path, rep)
    else:
        name_txt = os.path.join(world_path, "levelname.txt")
        if os.path.isfile(name_txt):
            try:
                with open(name_txt, "r", encoding="utf-8-sig", errors="replace") as f:
                    txt = f.read().strip().strip("\ufeff")
                if rep.world_name and txt and txt != rep.world_name:
                    # 改名（工具里的"重名加后缀"）只会改 levelname.txt 和 config，
                    # level.dat 里的 LevelName 原样保留 —— 这是正常状态，不是问题
                    rep.add("ok", "显示名已改过",
                            f"{txt!r}（level.dat 里仍是 {rep.world_name!r}，不影响进游戏）")
                elif txt:
                    rep.add("ok", "levelname.txt 正常", txt)
            except OSError:
                rep.add("warn", "levelname.txt 读不出来", "")
        else:
            rep.add("warn", "没有 levelname.txt", "世界列表里可能显示成文件夹名")

        _check_db(os.path.join(world_path, "db"), rep)

    if os.path.isfile(os.path.join(world_path, "level.dat_old")):
        rep.add("ok", "有 level.dat_old 旧档", "游戏上次保存的上一版，属于正常现象")

    total = 0
    files = 0
    try:
        for dp, _dn, fns in os.walk(world_path):
            for fn in fns:
                try:
                    total += os.path.getsize(os.path.join(dp, fn))
                except OSError:
                    pass
                files += 1
    except OSError:
        pass
    rep.add("ok", f"共 {files} 个文件 · {human_size(total)}")
    return rep


def check_snapshot(snap: Snapshot, deep: bool = True, progress=None,
                   cancel=None) -> CheckReport:
    """体检一个快照：先查 zip 本身，再解压出来按"世界"查一遍。"""
    rep = CheckReport(source=snap.archive, world_name=snap.world_name)
    if not os.path.isfile(snap.archive):
        rep.add("fail", "快照文件不存在", snap.archive)
        return rep

    try:
        zf = zipfile.ZipFile(snap.archive)
    except (OSError, zipfile.BadZipFile) as exc:
        rep.add("fail", "zip 打不开", f"{exc}（文件可能被截断或没复制完）")
        return rep

    with zf:
        bad = zf.testzip()
        if bad:
            rep.add("fail", "zip 内部校验失败", f"第一个坏文件：{bad}")
        else:
            rep.add("ok", "zip 结构与 CRC 校验通过")

        if not snap.complete:
            rep.add("warn", "这份快照拍摄时不完整",
                    "拍的时候游戏正在写存档，有文件没进包。能恢复、能进游戏，"
                    "但可能少一点刚发生的变化 —— 优先用相邻时间的那份")

        infos = [i for i in zf.infolist() if not i.is_dir()]
        if snap.files and len(infos) != snap.files:
            rep.add("warn", "文件数与清单不符", f"清单 {snap.files}，实际 {len(infos)}")
        else:
            rep.add("ok", f"文件数 {len(infos)} 与清单一致")

        illegal = [
            i.filename for i in infos
            if i.filename.startswith("/") or ".." in i.filename.split("/")
            or ":" in i.filename
        ]
        if illegal:
            rep.add("fail", "包里有非法路径", ", ".join(illegal[:3]))

        names = {i.filename.replace("\\", "/") for i in infos}
        if "level.dat" not in names:
            rep.add("fail", "包里没有 level.dat", "解压出来不是有效世界")
        ed = edition_of_names(names)
        if not ed and "level.dat" in names:
            # 新建的 Java 世界可能连 region/ 都还没有，只能靠 level.dat 的编码认
            try:
                ed = (EDITION_JAVA if zf.read("level.dat")[:2] == b"\x1f\x8b" else "")
            except (OSError, zipfile.BadZipFile):
                ed = ""
        rep.edition = ed

        if "level.dat" in names:
            try:
                data = zf.read("level.dat")
                ed2, info, notes = level_dat_info(data, ed)
                rep.edition = ed2
                ed = ed2
                for nt in notes:
                    rep.add("warn", "level.dat 头部提醒", nt)
                if info["name"]:
                    rep.world_name = info["name"]
                    rep.add("ok", "level.dat 能解析", f"世界名：{info['name']}")
                else:
                    rep.add("warn", "level.dat 里没读到世界名", "")
                if info["version"]:
                    rep.version_tag = info["version"]
                    rep.add("ok", "存档版本字段正常", info["version"])
                if info["last_opened"]:
                    rep.add("ok", "记录了最后打开的游戏版本", info["last_opened"])
            except (OSError, ValueError, struct.error, EOFError) as exc:
                rep.add("fail", "level.dat 解不开", f"{exc}")

        # 地形目录按版本各自把关，不能拿基岩版的 db/ 要求 Java 存档
        if not ed:
            rep.add("fail", "包里既没有 db/ 也没有 region/", "没有地形数据，不像一个完整的世界")
        elif ed == EDITION_BEDROCK and not any(n.startswith("db/") for n in names):
            rep.add("fail", "包里没有 db/ 目录", "没有地形数据")
        elif ed == EDITION_JAVA and not any(n.startswith("region/") for n in names):
            rep.add("warn", "包里没有 region/（Java 版）",
                    "新建后还没保存过的世界就是这样；如果这不是新世界，说明包可能不完整")

        if not deep:
            return rep

        # 解压到临时目录，按磁盘上的真实形态再查一次
        tmp = tempfile.mkdtemp(prefix="cvcheck_")
        try:
            total = sum(i.file_size for i in infos) or 1
            done = 0
            for info in infos:
                if cancel and cancel():
                    raise Cancelled()
                name = info.filename.replace("\\", "/")
                target = os.path.join(tmp, *name.split("/"))
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with zf.open(info) as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst, 512 * 1024)
                done += info.file_size
                if progress:
                    progress(done, total)
            deep_rep = check_world_dir(tmp, edition=rep.edition)
            # zip 里已经查过的项不重复报（level.dat 的字节和 CRC 都验过了）
            dup_prefix = ("level.dat", "levelname", "存档版本字段", "记录了最后打开",
                          "有 level.dat_old", "共 ")
            for it in deep_rep.items:
                if it.level == "ok" and it.title.startswith(dup_prefix):
                    continue
                rep.items.append(CheckItem(it.level, "解压后：" + it.title, it.detail))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    return rep
