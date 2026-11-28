r"""方块云匣 E2E 自检（临时目录，不碰真实仓库/存档）

跑法（在 MCVault 目录下）：
    .venv\Scripts\python.exe tests\e2e_check.py
"""
import json
import os
import shutil
import struct
import sys
import tempfile
import time
import zipfile

MCV = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, MCV)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication([])

from app import store  # noqa: E402
from app.workers import ExportWorker, ImportWorker  # noqa: E402

RESULTS = []


def check(title, fn):
    try:
        detail = fn()
        RESULTS.append((True, title, detail or ""))
        print(f"  PASS  {title}" + (f"  — {detail}" if detail else ""))
    except AssertionError as exc:
        RESULTS.append((False, title, str(exc)))
        print(f"  FAIL  {title}  — {exc}")
    except Exception as exc:  # noqa: BLE001
        import traceback
        RESULTS.append((False, title, f"{type(exc).__name__}: {exc}"))
        print(f"  ERR   {title}  — {type(exc).__name__}: {exc}")
        traceback.print_exc()


# ---------------------------------------------------------------- 造数据
def nbt_str(s):
    b = s.encode("utf-8")
    return struct.pack("<H", len(b)) + b


def make_level_dat(name, storage=10, opened=(1, 21, 0, 3)):
    body = bytearray()
    body += b"\x0a" + struct.pack("<H", 0)
    body += b"\x08" + nbt_str("LevelName") + nbt_str(name)
    body += b"\x03" + nbt_str("StorageVersion") + struct.pack("<i", storage)
    body += b"\x09" + nbt_str("lastOpenedWithVersion") + bytes([3]) + struct.pack("<i", len(opened))
    for x in opened:
        body += struct.pack("<i", x)
    body += b"\x00"
    return struct.pack("<ii", 10, len(body)) + bytes(body)


def make_world(path, name, uid=None, with_config=True, with_db=True, extra=6, seed=1):
    uid = uid or os.path.basename(path)
    os.makedirs(path, exist_ok=True)
    rnd = __import__("random").Random(seed)
    with open(os.path.join(path, "level.dat"), "wb") as f:
        f.write(make_level_dat(name))
    with open(os.path.join(path, "levelname.txt"), "w", encoding="utf-8") as f:
        f.write(name)
    if with_config:
        cfg = {
            "archive_id": "1234567890" + "".join(str(rnd.randint(0, 9)) for _ in range(10)),
            "uid": "1234567890",
            "world_record": {
                "level_id": uid, "path": uid, "name": name,
                "is_local": True, "is_copy": False,
            },
        }
        with open(os.path.join(path, "config"), "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False)
    if with_db:
        db = os.path.join(path, "db")
        os.makedirs(db, exist_ok=True)
        with open(os.path.join(db, "CURRENT"), "w", encoding="ascii") as f:
            f.write("MANIFEST-000002\n")
        with open(os.path.join(db, "MANIFEST-000002"), "wb") as f:
            f.write(b"manifest-" + os.urandom(64))
        with open(os.path.join(db, "000001.ldb"), "wb") as f:
            f.write(bytes(rnd.getrandbits(8) for _ in range(20000)))
        open(os.path.join(db, "000003.log"), "wb").close()      # 0 字节 log 是正常的
    for i in range(extra):
        d = os.path.join(path, "resource_packs", f"rp{i}")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "pack.json"), "w", encoding="utf-8") as f:
            json.dump({"n": i, "pad": "x" * 300}, f)
    return path


def dir_state(root):
    """{相对路径: (大小, 内容 sha1)}，用来比较"恢复出来的内容"和"快照里的内容"。"""
    import hashlib
    out = {}
    for dp, _dn, fns in os.walk(root):
        for fn in fns:
            ap = os.path.join(dp, fn)
            rel = os.path.relpath(ap, root).replace("\\", "/")
            with open(ap, "rb") as f:
                data = f.read()
            out[rel] = (len(data), hashlib.sha1(data).hexdigest())
    return out


def zip_state(path):
    import hashlib
    out = {}
    with zipfile.ZipFile(path) as z:
        for i in z.infolist():
            if i.is_dir():
                continue
            data = z.read(i)
            out[i.filename.replace("\\", "/")] = (len(data), hashlib.sha1(data).hexdigest())
    return out


def trash_pairs(repo):
    """回收站里成对的 (json 路径, zip 路径)。"""
    d = os.path.join(repo, ".trash", "snapshots")
    out = []
    if not os.path.isdir(d):
        return out
    for fn in sorted(os.listdir(d)):
        if fn.endswith(".json"):
            jp = os.path.join(d, fn)
            zp = os.path.join(d, fn[:-5] + ".zip")
            if os.path.isfile(zp):
                out.append((jp, zp))
    return out


# ---------------------------------------------------------------- 场景
BASE = tempfile.mkdtemp(prefix="cv_e2e_")
SAVE = os.path.join(BASE, "minecraftWorlds")
REPO = os.path.join(BASE, "repo")
UID_A = "AAAABBBBCC0="
UID_B = "164da2dd-cdb3-448a-95bb-42161580614f"
WA = os.path.join(SAVE, UID_A)
WB = os.path.join(SAVE, UID_B)

print(f"\n临时目录：{BASE}\n")

print("[1] 扫描 + 备份 + 清单配对")
os.makedirs(SAVE, exist_ok=True)
make_world(WA, "养老", UID_A, extra=8, seed=1)
make_world(WB, "桃源备份", UID_B, extra=3, seed=2)
make_world(os.path.join(SAVE, "我的世界7"), "我的世界7", "我的世界7", with_config=False, with_db=False, extra=0)

worlds = []
snap_a = snap_b = None


def t_scan():
    global worlds
    worlds = store.scan_worlds([SAVE])
    assert len(worlds) == 3, f"应扫到 3 个世界，实得 {len(worlds)}"
    a = [w for w in worlds if w.uid == UID_A][0]
    assert a.name == "养老", a.name
    assert a.has_db and not a.empty, "养老应被判定为非空世界"
    e = [w for w in worlds if w.uid == "我的世界7"][0]
    assert e.empty, "空世界应被判定为 empty"
    return f"{len(worlds)} 个世界，空世界判定正常"


def t_backup():
    global snap_a, snap_b
    snap_a = store.create_snapshot(WA, UID_A, "养老", REPO, kind="manual", note="e2e")
    snap_b = store.create_snapshot(WB, UID_B, "桃源备份", REPO, kind="manual")
    assert os.path.isfile(snap_a.archive) and os.path.isfile(
        os.path.splitext(snap_a.archive)[0] + ".json"), "zip/json 没成对落盘"
    man = store.read_manifest(snap_a)
    assert man["world_uid"] == UID_A, man.get("world_uid")
    assert man["files"] == snap_a.files, "清单文件数与返回值不一致"
    assert man["source"] == WA, man.get("source")
    fs, _n, cnt = store.fingerprint(WA)
    assert fs == snap_a.fingerprint, "指纹与磁盘不一致（mtime 量化有问题？）"
    assert cnt == snap_a.files, f"文件数 {cnt} vs {snap_a.files}"
    rep = store.check_snapshot(snap_a, deep=True)
    assert rep.verdict == "ok", f"快照体检不通过：{[(i.level, i.title) for i in rep.items if i.level != 'ok']}"
    return f"{snap_a.files} 个文件 / {store.human_size(snap_a.bytes_)}，体检 ok"


def t_same_second():
    """同一秒给两个世界拍快照 → 删除时 json/zip 必须成对改名。"""
    s1 = store.create_snapshot(WA, UID_A, "养老", REPO, kind="auto")
    s2 = store.create_snapshot(WB, UID_B, "桃源备份", REPO, kind="auto")
    store.delete_snapshot(s2, REPO)
    store.delete_snapshot(s1, REPO)
    pairs = trash_pairs(REPO)
    assert len(pairs) >= 2, f"回收站里成对快照只有 {len(pairs)} 组"
    bad = []
    for jp, zp in pairs:
        with open(jp, "r", encoding="utf-8") as f:
            m = json.load(f)
        with zipfile.ZipFile(zp) as z:
            names = [i.filename for i in z.infolist() if not i.is_dir()]
            if "levelname.txt" not in names:
                bad.append((os.path.basename(jp), "zip 里没有 levelname.txt"))
                continue
            inner = z.read("levelname.txt").decode("utf-8").strip()
        if inner != m.get("world_name"):
            bad.append((os.path.basename(jp), f"清单 {m.get('world_name')} ↔ 包内 {inner}"))
        if len(names) != int(m.get("files", 0)):
            bad.append((os.path.basename(jp), f"文件数 {len(names)} vs 清单 {m.get('files')}"))
    assert not bad, f"清单和包错配：{bad}"
    return f"{len(pairs)} 组配对全部一致"


check("扫描存档目录", t_scan)
check("手动备份 + 清单 + 体检", t_backup)
check("同秒快照删除后 json/zip 仍成对", t_same_second)

print("\n[2] 覆盖恢复")
MUT = None


def t_restore_overwrite():
    global MUT
    # 改一改当前存档，模拟"游戏里又玩了几个钟头"
    MUT = os.path.join(WA, "db", "000001.ldb")
    with open(MUT, "ab") as f:
        f.write(b"NEW_PROGRESS" * 100)
    with open(os.path.join(WA, "levelname.txt"), "w", encoding="utf-8") as f:
        f.write("养老-改过")
    before = store.fingerprint(WA)[0]
    assert before != snap_a.fingerprint, "改动后指纹应该变了"

    res = store.restore_snapshot(snap_a, WA, REPO)
    after = store.fingerprint(WA)[0]
    assert after == snap_a.fingerprint, "恢复后指纹与快照不一致（多/少文件或 mtime 不对）"
    assert dir_state(WA) == zip_state(snap_a.archive), "恢复出来的内容和快照包内容不一致"
    assert res.get("pre_snapshot") is not None, "恢复前没留底"
    left = [n for n in os.listdir(SAVE) if n.startswith(".cv_") or n.startswith("." + UID_A)]
    assert not left, f"存档目录里残留临时目录：{left}"
    rep = store.check_world_dir(WA)
    assert rep.verdict == "ok", f"恢复后体检不通过：{[(i.level, i.title) for i in rep.items if i.level != 'ok']}"
    return f"指纹一致 · 留底 1 份 · 体检 ok · {rep.counts}"


def t_restore_cancel():
    before = store.fingerprint(WA)[0]
    raised = False
    try:
        store.restore_snapshot(snap_a, WA, REPO, cancel=lambda: True)
    except store.Cancelled:
        raised = True
    assert raised, "取消恢复没有抛 Cancelled"
    assert store.fingerprint(WA)[0] == before, "取消恢复却改动了存档"
    left = [n for n in os.listdir(SAVE) if n.startswith(".cv_")]
    assert not left, f"取消后残留临时目录：{left}"
    return "取消后存档原样不动、无残留"


def t_restore_foreign_target():
    """目标目录不存在（新机器）时也必须能恢复。"""
    target = os.path.join(SAVE, "FQiJT5W2Edc=")
    store.restore_snapshot(snap_b, target, REPO, make_pre_snapshot=False)
    assert store.fingerprint(target)[0] == snap_b.fingerprint, "新目录恢复内容不一致"
    assert store.check_world_dir(target).verdict == "ok"
    shutil.rmtree(target)
    return "新目录（原目标不存在）恢复成功"


check("覆盖恢复：内容/留底/回收/体检", t_restore_overwrite)
check("恢复中途取消：不留半成品", t_restore_cancel)
check("目标目录不存在时的恢复", t_restore_foreign_target)

print("\n[3] 灌进已登记的空世界（fill）")


def t_fill_with_config():
    e = os.path.join(SAVE, "48HqXOTMXlE=")
    make_world(e, "我的世界7", "48HqXOTMXlE=", with_config=True, with_db=False, extra=0)
    with open(os.path.join(e, "config"), "r", encoding="utf-8") as f:
        before = json.load(f)
    res = store.fill_existing_world(snap_a, e, REPO, "养老（云端1）")
    with open(os.path.join(e, "config"), "r", encoding="utf-8") as f:
        after = json.load(f)
    assert after["archive_id"] == before["archive_id"], "目标世界自己的 archive_id 被改掉了"
    assert after["world_record"]["level_id"] == "48HqXOTMXlE=", after["world_record"]["level_id"]
    assert after["world_record"]["path"] == "48HqXOTMXlE=", after["world_record"]["path"]
    assert after["world_record"]["name"] == "养老（云端1）", after["world_record"]["name"]
    assert after.get("cv_registered") is True, "没打 cv_registered 标记（会被清理功能误伤）"
    assert store.read_world_name(e) == "养老（云端1）"
    assert res["name"] == "养老（云端1）"
    st = dir_state(e)
    zs = zip_state(snap_a.archive)
    diff = set(st) ^ set(zs)
    assert not diff, f"文件集合与快照不一致：{sorted(diff)[:4]}"
    # config 保留目标世界的身份、levelname.txt 改成新名字，这两个本来就该不同
    expect_diff = {"config", "levelname.txt"}
    same = sum(1 for k in zs if k not in expect_diff and st[k] == zs[k])
    assert same == len(zs) - len(expect_diff), \
        f"除 {expect_diff} 外应逐字节一致，实际一致 {same}/{len(zs) - len(expect_diff)}"
    assert store.check_world_dir(e).verdict == "ok"
    return f"{len(zs)} 个文件，身份保留，其余 {same} 个文件逐字节一致"


def t_fill_without_config():
    e = os.path.join(SAVE, "2JCMLxIRVX8=")
    make_world(e, "我的世界8", "2JCMLxIRVX8=", with_config=False, with_db=False, extra=0)
    store.fill_existing_world(snap_a, e, REPO, "养老（云端2）")
    cfg_path = os.path.join(e, "config")
    assert os.path.isfile(cfg_path), "沿用快照 config 时没写出来"
    with open(cfg_path, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    with zipfile.ZipFile(snap_a.archive) as z:
        orig = json.loads(z.read("config").decode("utf-8"))
    assert cfg["archive_id"] != orig["archive_id"], "archive_id 和快照原件撞了（客户端会去重）"
    assert len(cfg["archive_id"]) == len(orig["archive_id"]), "archive_id 长度变了"
    assert cfg["archive_id"][:10] == orig["archive_id"][:10], "archive_id 账号前缀没保留"
    assert cfg["world_record"]["level_id"] == "2JCMLxIRVX8="
    assert cfg["world_record"]["name"] == "养老（云端2）"
    return "无 config 时沿用快照身份并换新 archive_id"


check("fill：目标有 config（保留身份）", t_fill_with_config)
check("fill：目标无 config（沿用+换 ID）", t_fill_without_config)

print("\n[4] 导出 → 导入（换机链路）")
EXPORT = os.path.join(BASE, "usb")


def t_export():
    plan = [{
        "src": snap_a.archive,
        "dest_name": "养老_20261125-2350.zip",
        "world": "养老", "time": snap_a.time_text, "kind": snap_a.kind_label,
        "files": snap_a.files, "bytes": os.path.getsize(snap_a.archive),
        "note": "e2e", "folder": "养老_20261125-2350",
    }]
    w = ExportWorker(plan, EXPORT)
    got = {}
    w.done.connect(lambda dest, n, b: got.update(dest=dest, n=n, b=b))
    w.failed.connect(lambda m: got.update(err=m))
    w.run()
    assert not got.get("err"), got.get("err")
    z = os.path.join(EXPORT, plan[0]["dest_name"])
    assert os.path.isfile(z), "导出 zip 没生成"
    names = set(zip_state(z))
    tops = {n.split("/")[0] for n in names}
    assert tops == {"养老_20261125-2350"}, f"导出的包不是一层文件夹结构：{tops}"
    assert "养老_20261125-2350/level.dat" in names
    inner = {n.split("/", 1)[1]: v for n, v in zip_state(z).items()}
    assert inner == zip_state(snap_a.archive), "重新打包后内容与源快照不一致"
    note = os.path.join(EXPORT, "存档清单与恢复说明.txt")
    assert os.path.isfile(note), "没生成说明单"
    return f"{len(names)} 个条目，重打包内容一致"


def t_peek():
    z = os.path.join(EXPORT, "养老_20261125-2350.zip")
    info = store.peek_world_zip(z)
    assert not info["error"], info["error"]
    assert info["has_level"], "没认出 level.dat"
    assert info["prefix"] == "养老_20261125-2350/", info["prefix"]
    assert info["folder"] == "养老_20261125-2350", info["folder"]
    assert info["world_name"] == "养老", info["world_name"]
    return f"prefix={info['prefix']!r} 世界名={info['world_name']}"


def t_peek_native():
    """网易客户端自己导出的包：<uid>/level.dat…"""
    p = os.path.join(BASE, "netease_export.zip")
    with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as z:
        for rel in zip_state(snap_b.archive):
            src = os.path.join(WB, rel)
            if os.path.isfile(src):
                z.write(src, f"{UID_B}/{rel}")
    info = store.peek_world_zip(p)
    assert info["prefix"] == UID_B + "/", info["prefix"]
    assert info["has_level"], "网易包里没认出 level.dat"
    return f"prefix={info['prefix']!r}"


def t_import():
    z = os.path.join(EXPORT, "养老_20261125-2350.zip")
    info = store.peek_world_zip(z)
    info["path"] = z
    newroot = os.path.join(BASE, "newmachine", "minecraftWorlds")
    w = ImportWorker([info], newroot)
    got = {}
    w.done.connect(lambda created: got.update(created=created))
    w.failed.connect(lambda m: got.update(err=m))
    w.run()
    assert not got.get("err"), got.get("err")
    created = got.get("created") or []
    assert len(created) == 1, f"没导入成功：{created}"
    d = created[0]
    assert os.path.isfile(os.path.join(d, "level.dat")), "导入后的目录里没有 level.dat"
    assert store.check_world_dir(d).verdict == "ok", "导入后体检不通过"
    name = os.path.basename(d)
    # 关键：客户端只认 UUID / 11 字符 base64 + "=" 的目录名
    assert store.is_valid_world_dirname(name), (
        f"导入出来的目录名 {name!r} 不符合客户端认的格式（UUID 或 11 字符 base64+=），"
        "游戏世界列表里不会出现"
    )
    with open(os.path.join(d, "config"), "r", encoding="utf-8") as f:
        cfg = json.load(f)
    assert cfg["world_record"]["level_id"] == name, (
        f"config.level_id 还是旧目录名 {cfg['world_record']['level_id']!r}，"
        "与目录名不一致，客户端可能按 ID 去重"
    )
    assert cfg["world_record"]["name"] == "养老", f"显示名被改成了 {cfg['world_record']['name']!r}"
    assert store.read_world_name(d) == "养老", "levelname.txt 被覆盖了"

    # 再导入一次同一份：目录名必须不同，archive_id 也不能和上一份撞
    w2 = ImportWorker([info], newroot)
    got2 = {}
    w2.done.connect(lambda created: got2.update(created=created))
    w2.failed.connect(lambda m: got2.update(err=m))
    w2.run()
    assert not got2.get("err"), got2.get("err")
    d2 = got2["created"][0]
    assert d2 != d, "第二次导入用了同一个目录"
    assert store.is_valid_world_dirname(os.path.basename(d2))
    with open(os.path.join(d2, "config"), "r", encoding="utf-8") as f:
        cfg2 = json.load(f)
    assert cfg2["archive_id"] != cfg["archive_id"], \
        "两次导入的 archive_id 相同，客户端会按 ID 去重只显示一条"
    return f"目录名 {name!r} 合法，显示名保留，重复导入不撞 ID"


check("导出：带一层文件夹的 zip", t_export)
check("peek：认出导出包", t_peek)
check("peek：认出网易原生包", t_peek_native)
check("导入：落到新存档目录", t_import)

print("\n[5] 仓库维护 / 边界")
LEGACY = None


def t_consolidate():
    """历史遗留的非法目录名（去掉 =）不应该让快照消失。"""
    legacy_uid = "LEGACY1234"          # 11 字符、无 =
    good = os.path.join(SAVE, legacy_uid)
    make_world(good, "老世界", legacy_uid, extra=1, seed=7)
    snap = store.create_snapshot(good, legacy_uid, "老世界", REPO, kind="manual")
    d = os.path.join(REPO, legacy_uid)
    # 手动制造"目录名和清单 uid 不一致"的历史状态
    moved = os.path.join(REPO, "LEGACYOLDDIR")
    os.rename(d, moved)
    found = store.list_snapshots(REPO, legacy_uid)
    assert any(s.archive.endswith(os.path.basename(snap.archive)) for s in found), \
        "清单在、包在，但按 uid 查不到（旧 bug 复发）"
    changed = store.consolidate_repo(REPO)
    assert os.path.isdir(os.path.join(REPO, legacy_uid)), f"整理后没回到规范目录：{changed}"
    assert not os.path.isdir(moved), "旧目录没清掉"
    shutil.rmtree(good)
    return f"整理 {len(changed)} 个目录，快照仍可见"


def t_prune():
    keep_uid = UID_B
    kinds = []
    for _ in range(4):
        s = store.create_snapshot(WB, keep_uid, "桃源备份", REPO, kind="auto")
        kinds.append(s.stamp)
        time.sleep(1.05)   # 避免同秒撞名
    manual = store.create_snapshot(WB, keep_uid, "桃源备份", REPO, kind="manual")
    removed = store.prune_snapshots(REPO, keep_uid, 2)
    left = store.list_snapshots(REPO, keep_uid)
    autos = [s for s in left if s.kind in store.AUTO_KINDS]
    manuals = [s for s in left if s.kind == "manual"]
    assert len(autos) == 2, f"保留策略后自动快照应剩 2 份，实得 {len(autos)}"
    assert any(s.stamp == manual.stamp for s in manuals), "手动快照被自动清理误删"
    assert len(removed) >= 2
    return f"删 {len(removed)} 份自动，手动快照保留"


def t_verify_and_trash():
    s = store.list_snapshots(REPO, UID_B)[0]
    ok, msg = store.verify_snapshot(s)
    assert ok, msg
    trash = store.trashed_snapshots(REPO)
    assert trash, "回收站是空的"
    item = trash[0]
    assert store.restore_trashed(REPO, item), "从回收站放回失败"
    back = [x for x in store.list_snapshots(REPO) if os.path.basename(x.archive) == os.path.basename(item["zip"])]
    assert back, "放回后在时间线里看不到"
    return f"CRC 通过，回收站 {len(trash)} 份可还原"


def t_redundant():
    base = WA                        # 养老（有 config，已登记）
    orphan = os.path.join(SAVE, "JBGoaHRKAgA=")
    shutil.rmtree(orphan, ignore_errors=True)
    shutil.copytree(base, orphan)
    with open(os.path.join(orphan, "config"), "r", encoding="utf-8") as f:
        cfg = json.load(f)
    cfg["cv_orphan"] = True
    cfg.pop("cv_registered", None)
    with open(os.path.join(orphan, "config"), "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False)
    with open(os.path.join(orphan, "levelname.txt"), "w", encoding="utf-8") as f:
        f.write("养老（云端9）")
    ws = store.scan_worlds([SAVE])
    junk = store.find_redundant_copies(ws)
    names = {w.uid for w in junk}
    assert "JBGoaHRKAgA=" in names, "孤儿副本没被识别出来"
    assert UID_A not in names, "原件被误判成垃圾"
    assert "48HqXOTMXlE=" not in names, "登记过的世界被误判成垃圾"
    return f"识别 {len(junk)} 个可清理副本，未误伤 cv_registered"


def t_dup_names():
    ws = [store.WorldInfo(uid="A", path="A", name="养老", size=1, files=1, mtime=1, has_db=True),
          store.WorldInfo(uid="B", path="B", name="养老", size=1, files=1, mtime=2, has_db=True),
          store.WorldInfo(uid="C", path="C", name="养老（云端1）", size=1, files=1, mtime=3, has_db=True)]
    dup = store.duplicate_names(ws)
    assert "养老" in dup, dup
    n = store.next_copy_name({"养老", "养老（云端1）"}, "养老")
    assert n == "养老（云端2）", n
    n2 = store.next_copy_name(set(), "养老（云端1）")
    assert n2 == "养老（云端1）", n2
    return f"重名 {len(dup)} 组，下一个名字 {n}"


def t_bad_zip():
    p = os.path.join(BASE, "broken.zip")
    with open(p, "wb") as f:
        f.write(b"not a zip at all")
    info = store.peek_world_zip(p)
    assert info["error"], "坏包没被识别"
    snap = store.Snapshot(uid="X", world_name="坏包", stamp="20260101-000000", kind="manual",
                          note="", bytes_=0, files=0, fingerprint="", archive=p, created_at="")
    rep = store.check_snapshot(snap)
    assert rep.verdict == "fail", "坏包体检居然不是 fail"
    return "坏包被正确拒绝"


def t_illegal_dirname():
    assert store.is_valid_world_dirname("164da2dd-cdb3-448a-95bb-42161580614f")
    assert store.is_valid_world_dirname("ETpUxHdzNso=")
    # PE/手机客户端建的世界用带前缀的 uuid（本机 PE 目录实测形态）
    assert store.is_valid_world_dirname("MCGame-b04aa180-d194-4a79-b628-ca8f59facfb5")
    assert store.is_valid_world_dirname("LanGame-ce615f51-4db3-4906-b4c3-f980fe2405a8")
    assert not store.is_valid_world_dirname("rE9TOcjAxCU"), "11 字符无 = 竟被当成合法"
    assert not store.is_valid_world_dirname("养老"), "中文目录名竟被当成合法"
    assert not store.is_valid_world_dirname("养老_20261125-2350"), "导出文件夹名竟被当成合法"
    for _ in range(50):
        assert store.is_valid_world_dirname(store.new_world_id())
    return "PC/PE 两类合法名都认，坏名仍然拒绝"


check("仓库整理：旧目录名不丢快照", t_consolidate)
check("保留策略：只清自动快照", t_prune)
check("CRC 校验 + 回收站还原", t_verify_and_trash)
check("多余副本识别不误伤", t_redundant)
check("重名与副本命名", t_dup_names)
check("坏包拒绝", t_bad_zip)
check("目录名格式校验", t_illegal_dirname)

print("\n" + "=" * 60)
ok = sum(1 for r in RESULTS if r[0])
bad = [r for r in RESULTS if not r[0]]
print(f"通过 {ok}/{len(RESULTS)}")
for _f, title, detail in bad:
    print(f"  × {title}\n      {detail}")
print(f"临时目录保留在：{BASE}")
