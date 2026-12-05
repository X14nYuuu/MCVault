r"""方块云匣 · 边界自查（专挑"看着没事、实际会坏"的情况）

跑法（在 MCVault 目录下）：
    .venv\Scripts\python.exe tests\bug_hunt.py

全部在临时目录里造假世界，不碰真实仓库和存档。
"""
import json
import gzip
import os
import shutil
import stat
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

from app import config as cfgmod  # noqa: E402
from app import store  # noqa: E402
from app.workers import ImportWorker  # noqa: E402

RESULTS = []


def check(title, fn):
    import traceback
    try:
        detail = fn()
        RESULTS.append((True, title, detail or ""))
        print(f"  PASS  {title}" + (f"  — {detail}" if detail else ""))
    except AssertionError as exc:
        RESULTS.append((False, title, str(exc)))
        print(f"  FAIL  {title}  — {exc}")
        traceback.print_exc()
    except Exception as exc:  # noqa: BLE001
        RESULTS.append((False, title, f"{type(exc).__name__}: {exc}"))
        print(f"  ERR   {title}  — {type(exc).__name__}: {exc}")
        traceback.print_exc()


# ---------------------------------------------------------------- 造数据
def nbt_str(s):
    b = s.encode("utf-8")
    return struct.pack("<H", len(b)) + b


def make_level_dat(name, storage=10):
    body = bytearray()
    body += b"\x0a" + struct.pack("<H", 0)
    body += b"\x08" + nbt_str("LevelName") + nbt_str(name)
    body += b"\x03" + nbt_str("StorageVersion") + struct.pack("<i", storage)
    body += b"\x00"
    return struct.pack("<ii", 10, len(body)) + bytes(body)


def make_world(path, name, with_config=True, with_db=True, pad=4000):
    os.makedirs(path, exist_ok=True)
    with open(os.path.join(path, "level.dat"), "wb") as f:
        f.write(make_level_dat(name))
    with open(os.path.join(path, "levelname.txt"), "w", encoding="utf-8") as f:
        f.write(name)
    if with_config:
        uid = os.path.basename(path.rstrip("\\/"))
        with open(os.path.join(path, "config"), "w", encoding="utf-8") as f:
            json.dump({"archive_id": "1234567890" + "0" * 10, "uid": "1234567890",
                       "world_record": {"level_id": uid, "path": uid, "name": name,
                                        "is_local": True, "is_copy": False}},
                      f, ensure_ascii=False)
    if with_db:
        db = os.path.join(path, "db")
        os.makedirs(db, exist_ok=True)
        with open(os.path.join(db, "CURRENT"), "w", encoding="ascii") as f:
            f.write("MANIFEST-000002\n")
        with open(os.path.join(db, "MANIFEST-000002"), "wb") as f:
            f.write(b"manifest-" + os.urandom(64))
        with open(os.path.join(db, "000001.ldb"), "wb") as f:
            f.write(os.urandom(pad))
    return path


def dir_state(root):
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


BASE = tempfile.mkdtemp(prefix="cv_bug_")
print(f"\n临时目录：{BASE}\n")


def fresh(tag):
    d = os.path.join(BASE, tag)
    shutil.rmtree(d, ignore_errors=True)
    os.makedirs(d, exist_ok=True)
    return d


# ---------------------------------------------------------------- 1. 备份中途文件消失
def t_vanish_during_backup():
    """游戏正在写存档时，某个文件在遍历后被删 —— 生成的快照必须仍能恢复。

    如果清单里记的 files 比 zip 里实际多，恢复时的"文件数校验"会永久性拒绝恢复。
    另外这份快照必须被标记成「不完整」：以前只是悄悄跳过，清单只记实际写进
    zip 的数量，表面看不出任何异常，用户拿去恢复会丢掉刚发生的进度。
    """
    base = fresh("vanish")
    save, repo = os.path.join(base, "save"), os.path.join(base, "repo")
    wd = make_world(os.path.join(save, "VANISHAAAA="), "会消失的世界")

    orig = store._walk_files

    def patched(root):
        out = orig(root)
        out.append((os.path.join(root, "gone.bin"), "gone.bin", 999, time.time()))
        return out

    store._walk_files = patched
    try:
        snap = store.create_snapshot(wd, "VANISHAAAA=", "会消失的世界", repo)
    finally:
        store._walk_files = orig

    with zipfile.ZipFile(snap.archive) as z:
        in_zip = len([i for i in z.infolist() if not i.is_dir()])
    assert snap.files == in_zip, (
        f"清单记 {snap.files} 个文件，zip 里只有 {in_zip} 个 —— 恢复时的数量校验会失败"
    )
    assert snap.complete is False, "文件在备份途中消失了，这份快照必须标记成不完整"
    ok, msg = store.verify_snapshot(snap)
    assert not ok and "不完整" in msg, f"快速校验必须提示不完整：{ok} {msg}"
    rep = store.check_snapshot(snap, deep=True)
    assert rep.verdict == "warn", f"体检应是 warn 不是 {rep.verdict}"
    assert any("不完整" in it.title for it in rep.items), "体检里没有不完整提示"

    target = os.path.join(save, "TARGETAAAA=")
    store.restore_snapshot(snap, target, repo, make_pre_snapshot=False)
    assert store.check_world_dir(target).verdict != "fail", "恢复出来的世界体检没过"
    return f"{in_zip} 个文件，标记不完整且可正常恢复"


# ---------------------------------------------------------------- 2. 回收站同名冲突
def t_trash_same_name():
    """两个存档目录里各有一个同名世界（同名目录名），先后清进回收站不能互相盖掉。"""
    base = fresh("trashname")
    repo = os.path.join(base, "repo")
    r1, r2 = os.path.join(base, "root1"), os.path.join(base, "root2")
    w1 = make_world(os.path.join(r1, "SAMENAMEAA="), "重名世界", pad=1000)
    w2 = make_world(os.path.join(r2, "SAMENAMEAA="), "重名世界", pad=9000)

    store.trash_world(w1, repo)
    store.trash_world(w2, repo)

    worlds = os.path.join(repo, ".trash", "worlds")
    tops = [n for n in os.listdir(worlds)]
    nested = [n for n in tops if os.path.isdir(os.path.join(worlds, n, os.path.basename(w2)))]
    assert not nested, f"第二个世界被塞进了第一个里面：{nested}"
    assert len(tops) == 2, f"回收站里应该是 2 个世界，实际 {len(tops)} 个：{tops}"
    return f"两个同名世界都独立保留：{sorted(tops)}"


# ---------------------------------------------------------------- 3. 反复恢复不留隐形垃圾
def t_restore_trash_location():
    """每次恢复都会把旧存档丢进"回收区"。反复恢复不能堆一堆界面上看不到、也永不清理的目录。"""
    base = fresh("restoretrash")
    save, repo = os.path.join(base, "save"), os.path.join(base, "repo")
    uid = "REPEATAAAA="
    wd = make_world(os.path.join(save, uid), "反复恢复", pad=3000)
    snap = store.create_snapshot(wd, uid, "反复恢复", repo)

    for _ in range(3):
        store.restore_snapshot(snap, wd, repo, make_pre_snapshot=False)
        time.sleep(0.05)

    trash = os.path.join(repo, ".trash")
    known = {"snapshots", "worlds"}
    stray = [n for n in os.listdir(trash) if n not in known and os.path.isdir(os.path.join(trash, n))]
    assert not stray, f"回收站里出现 {len(stray)} 个界面看不到、也不会被清理的目录：{stray}"
    return "旧存档统一进 .trash/worlds"


# ---------------------------------------------------------------- 4. BOM 的世界名
def t_bom_name():
    """levelname.txt 带 UTF-8 BOM（用记事本改过名就会这样），名字里不能混进 \\ufeff。"""
    base = fresh("bom")
    wd = make_world(os.path.join(base, "BOMWORLDAA="), "养老")
    with open(os.path.join(wd, "levelname.txt"), "wb") as f:
        f.write(b"\xef\xbb\xbf" + "养老".encode("utf-8"))
    name = store.read_world_name(wd)
    assert name == "养老", f"读出来的名字是 {name!r}（混进了 BOM）"
    return "BOM 被正确剥掉"


# ---------------------------------------------------------------- 5. 包里多一个说明文件
def t_zip_extra_toplevel():
    """导出包 = 一层文件夹 + 旁边多了个 说明.txt / __MACOSX → 仍要能认出来。"""
    base = fresh("extrazip")
    src = make_world(os.path.join(base, "SRCWORLDAA="), "带说明文件的包", pad=2000)
    zp = os.path.join(base, "pkg.zip")
    with zipfile.ZipFile(zp, "w") as z:
        for dp, _dn, fns in os.walk(src):
            for fn in fns:
                ap = os.path.join(dp, fn)
                rel = os.path.relpath(ap, src).replace("\\", "/")
                z.write(ap, f"我的世界_20261125/{rel}")
        z.writestr("说明.txt", "从别的电脑导出的")
        z.writestr("__MACOSX/._junk", "x")

    info = store.peek_world_zip(zp)
    assert not info["error"], info["error"]
    assert info["has_level"], f"没认出 level.dat（prefix={info['prefix']!r} folder={info['folder']!r}）"
    return f"识别到世界「{info['world_name'] or info['folder']}」"


# ---------------------------------------------------------------- 6. 坏包不留垃圾
def t_bad_zip_no_junk():
    """导入一个根本不是 zip 的文件，不能在存档目录里留下 .cv_import_* 垃圾。"""
    base = fresh("badzip")
    root = os.path.join(base, "save")
    os.makedirs(root, exist_ok=True)
    make_world(os.path.join(root, "EXISTAAAAA="), "原有世界", pad=800)
    bad = os.path.join(base, "bad.zip")
    with open(bad, "wb") as f:
        f.write(b"this is not a zip at all")

    failed = []
    w = ImportWorker([{"path": bad, "bytes": 100}], root)
    w.failed.connect(lambda m: failed.append(m))
    w.run()

    assert failed, "坏包居然没报错"
    junk = [n for n in os.listdir(root) if n.startswith(".cv_import")]
    assert not junk, f"存档目录里留下了垃圾：{junk}"
    return f"失败信息：{failed[0][:40]}"


# ---------------------------------------------------------------- 7. 回收站还原半途而废
def t_restore_trashed_partial():
    """回收站还原时，目标里已经有一份同名 zip —— 不能把 json 搬走后留下孤儿。"""
    base = fresh("trashpartial")
    repo = os.path.join(base, "repo")
    uid = "TRASHPARTAA="
    d = store.repo_world_dir(repo, uid)
    os.makedirs(d, exist_ok=True)
    trash = os.path.join(repo, ".trash", "snapshots")
    os.makedirs(trash, exist_ok=True)

    mp = os.path.join(trash, "20260101-000000_manual.json")
    zp = os.path.join(trash, "20260101-000000_manual.zip")
    with open(mp, "w", encoding="utf-8") as f:
        json.dump({"world_uid": uid, "world_name": "x", "stamp": "20260101-000000",
                   "files": 1, "bytes": 10}, f)
    with open(zp, "wb") as f:
        f.write(b"PK\x03\x04fake")
    # 目标里已经有同名 zip（但没有 json）
    with open(os.path.join(d, os.path.basename(zp)), "wb") as f:
        f.write(b"PK\x03\x04other")

    items = store.trashed_snapshots(repo)
    assert items, "回收站里应有 1 项"
    ok = store.restore_trashed(repo, items[0])
    assert not ok, "同名冲突时应返回 False"
    left = store.trashed_snapshots(repo)
    assert left, "还原失败后这一项从回收站里消失了（json 被搬走、zip 留下）"
    return "失败时完全不动，回收站条目仍然完整"


# ---------------------------------------------------------------- 8. 配置文件被写坏
def t_config_tolerance():
    """config.json 里字段类型写错（repo 变成数字、auto_worlds 变成字符串）不能崩。"""
    base = fresh("cfg")
    p = os.path.join(base, "config.json")
    with open(p, "w", encoding="utf-8") as f:
        json.dump({"repo": 12345, "auto_worlds": "abc", "auto_interval_min": 99999,
                   "keep_auto": -3, "save_roots": "notalist", "window": "oops"}, f)
    old = os.environ.get("CUBEVAULT_CONFIG")
    os.environ["CUBEVAULT_CONFIG"] = p
    try:
        cfg = cfgmod.load()
    finally:
        if old is None:
            os.environ.pop("CUBEVAULT_CONFIG", None)
        else:
            os.environ["CUBEVAULT_CONFIG"] = old
    assert isinstance(cfg["repo"], str), f"repo 还是 {type(cfg['repo']).__name__}：{cfg['repo']!r}"
    assert isinstance(cfg["auto_worlds"], list), "auto_worlds 没被纠正成列表"
    assert isinstance(cfg["save_roots"], list), "save_roots 没被纠正成列表"
    assert cfg["auto_interval_min"] == 720, cfg["auto_interval_min"]
    assert cfg["keep_auto"] == 1, cfg["keep_auto"]
    return "类型全部纠正，repo 回落到默认值"


# ---------------------------------------------------------------- 9. 恢复后不该重复备份
def t_restore_fingerprint():
    """恢复出来的存档，指纹要跟快照一模一样 —— 否则每次恢复完就立刻又备份一次。"""
    base = fresh("fp")
    save, repo = os.path.join(base, "save"), os.path.join(base, "repo")
    uid = "FINGERPRTAA="
    wd = make_world(os.path.join(save, uid), "指纹世界", pad=5000)
    snap = store.create_snapshot(wd, uid, "指纹世界", repo)
    store.restore_snapshot(snap, wd, repo, make_pre_snapshot=False)
    fp, _t, _n = store.fingerprint(wd)
    assert fp == snap.fingerprint, "恢复后指纹变了，会被判定为「有变化」、白备份一次"
    return "指纹一致，不会重复备份"


# ---------------------------------------------------------------- 10. 仓库盘不在
def t_repo_missing_drive():
    """仓库在拔掉的 U 盘上 → 要报一句人话，不能抛裸异常或假装成功。"""
    base = fresh("nodisk")
    wd = make_world(os.path.join(base, "save", "NODISKAAAA="), "没盘世界", pad=500)
    try:
        store.create_snapshot(wd, "NODISKAAAA=", "没盘世界", "Z:\\definitely_not_here")
    except (store.BackupError, OSError) as exc:
        return f"抛出 {type(exc).__name__}：{str(exc)[:40]}"
    raise AssertionError("仓库盘不存在，备份居然成功了")


# ---------------------------------------------------------------- 11. 目标被占用
def t_restore_occupied():
    """游戏正在跑、存档被锁 → 要明确告诉用户"先退出游戏"。"""
    base = fresh("occupied")
    save, repo = os.path.join(base, "save"), os.path.join(base, "repo")
    uid = "LOCKEDAAAA="
    wd = make_world(os.path.join(save, uid), "被占用", pad=1000)
    snap = store.create_snapshot(wd, uid, "被占用", repo)

    orig = os.rename
    target_norm = os.path.normcase(os.path.abspath(wd))

    def fake_rename(a, b):
        if os.path.normcase(os.path.abspath(a)) == target_norm:
            raise PermissionError(32, "另一个程序正在使用此文件")
        return orig(a, b)

    os.rename = fake_rename
    try:
        try:
            store.restore_snapshot(snap, wd, repo, make_pre_snapshot=False)
        except store.Occupied as exc:
            return f"正确提示：{exc}"
        raise AssertionError("目标被占用时没有给出 Occupied 提示")
    finally:
        os.rename = orig


# ---------------------------------------------------------------- 12. 多余副本判定不能误伤
def t_redundant_safe():
    """两个内容完全相同的"正常世界"（客户端认得）不能被当成垃圾；只有孤儿副本才算。"""
    base = fresh("redundant")
    root = os.path.join(base, "save")

    a = make_world(os.path.join(root, "NORMALAAAA="), "养老", pad=2048)
    b = make_world(os.path.join(root, "NORMALBBBB="), "养老", pad=2048)
    shutil.copyfile(os.path.join(a, "level.dat"), os.path.join(b, "level.dat"))
    shutil.copyfile(os.path.join(a, "db", "000001.ldb"), os.path.join(b, "db", "000001.ldb"))

    worlds = store.scan_worlds([root])
    junk = store.find_redundant_copies(worlds)
    assert not junk, f"误判了 {len(junk)} 个正常世界：{[w.name for w in junk]}"

    # 真正的孤儿副本（带 cv_orphan 标记 + （云端N）后缀）应该被认出来
    c = make_world(os.path.join(root, "ORPHANAAAA="), "养老（云端1）", pad=2048)
    shutil.copyfile(os.path.join(a, "level.dat"), os.path.join(c, "level.dat"))
    shutil.copyfile(os.path.join(a, "db", "000001.ldb"), os.path.join(c, "db", "000001.ldb"))
    with open(os.path.join(c, "config"), "r", encoding="utf-8") as f:
        data = json.load(f)
    data["cv_orphan"] = True
    with open(os.path.join(c, "config"), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)

    junk2 = store.find_redundant_copies(store.scan_worlds([root]))
    assert [w.uid for w in junk2] == ["ORPHANAAAA="], f"孤儿副本没被认出来：{[w.name for w in junk2]}"
    return "正常世界不误伤，孤儿副本能认出"


# ---------------------------------------------------------------- 13. 同秒连拍
def t_same_second_twice():
    """同一秒给同一个世界拍两次 → 两份快照、清单不错配、各自都能恢复。"""
    base = fresh("samesec")
    save, repo = os.path.join(base, "save"), os.path.join(base, "repo")
    uid = "SAMESECAAA="
    wd = make_world(os.path.join(save, uid), "连拍", pad=4000)
    s1 = store.create_snapshot(wd, uid, "连拍", repo)
    with open(os.path.join(wd, "db", "000001.ldb"), "ab") as f:
        f.write(b"more")
    s2 = store.create_snapshot(wd, uid, "连拍", repo)

    assert s1.archive != s2.archive, "两次快照落到了同一个文件上"
    snaps = store.list_snapshots(repo, uid)
    assert len(snaps) == 2, f"应该 2 份，实际 {len(snaps)}"
    for s in snaps:
        m = store.read_manifest(s)
        assert m.get("fingerprint") == s.fingerprint, f"{s.stamp} 的清单和快照对象对不上"

    store.restore_snapshot(s1, wd, repo, make_pre_snapshot=False)
    fp, _t, _n = store.fingerprint(wd)
    assert fp == s1.fingerprint, "恢复第 1 份后内容不是第 1 份的样子（清单错配）"
    return "2 份快照各自独立、恢复内容正确"


# ---------------------------------------------------------------- 14. 坏 config 也能灌
def t_fill_with_broken_config():
    """目标世界的 config 是坏的 JSON → 灌入不能崩，且要写成合法 JSON。"""
    base = fresh("fillbroken")
    save, repo = os.path.join(base, "save"), os.path.join(base, "repo")
    src_uid, dst_uid = "FILLSRCAAA=", "FILLDSTAAA="
    src = make_world(os.path.join(save, src_uid), "来源世界", pad=3000)
    snap = store.create_snapshot(src, src_uid, "来源世界", repo)
    dst = make_world(os.path.join(save, dst_uid), "空世界", pad=100)
    with open(os.path.join(dst, "config"), "w", encoding="utf-8") as f:
        f.write("{ 这不是 json")

    res = store.fill_existing_world(snap, dst, repo, "灌进去的世界")
    with open(os.path.join(dst, "config"), "r", encoding="utf-8") as f:
        data = json.load(f)
    rec = data.get("world_record") or {}
    assert rec.get("level_id") == dst_uid, f"level_id 没对齐目录名：{rec.get('level_id')!r}"
    assert (rec.get("name") or "") == "灌进去的世界", rec.get("name")
    assert store.check_world_dir(dst).verdict != "fail"
    return f"config 被重写成合法 JSON，名字={res['name']}"


def t_fill_no_config():
    """两边都没有 config（国际基岩版存档）→ 灌入后不该凭空造一份网易格式的 config。"""
    base = fresh("fillnocfg")
    save, repo = os.path.join(base, "save"), os.path.join(base, "repo")
    src_u, dst_u = "PLAINSRCAA=", "PLAINDSTAA="
    src = make_world(os.path.join(save, src_u), "纯基岩版", pad=2500, with_config=False)
    snap = store.create_snapshot(src, src_u, "纯基岩版", repo)
    dst = make_world(os.path.join(save, dst_u), "目标", pad=100, with_config=False)
    store.fill_existing_world(snap, dst, repo, "")
    assert not os.path.isfile(os.path.join(dst, "config")), "凭空给纯基岩版世界造了 config"
    assert store.check_world_dir(dst).verdict != "fail"
    return "没有 config 的世界不会被硬塞 config"


# ---------------------------------------------------------------- 15. 世界名里的非法字符
def t_safe_export_name():
    """世界名带 Windows 非法字符（: * ? |）时，导出文件名必须合法。"""
    from app.main_window import _safe_name
    for bad in ('生存:第一季', 'a*b?c', 'x|y', '带"引号"', "斜杠/名字"):
        out = _safe_name(bad)
        assert not any(c in out for c in '\\/:*?"<>|'), f"{bad!r} → {out!r} 仍含非法字符"
    assert _safe_name("x" * 200, 48) and len(_safe_name("x" * 200, 48)) <= 48
    return "非法字符全部替换，长度受限"


def t_export_folder_unique():
    """同一世界、同一分钟的两份快照导出时，内层文件夹名必须不同，否则解压会互相覆盖。"""
    from app.main_window import ExportDialog
    base = fresh("expfolder")
    save, repo = os.path.join(base, "save"), os.path.join(base, "repo")
    uid = "EXPWORLDAA="
    wd = make_world(os.path.join(save, uid), "同时导出", pad=3000)
    store.create_snapshot(wd, uid, "同时导出", repo)
    with open(os.path.join(wd, "db", "000001.ldb"), "ab") as f:
        f.write(b"v2")
    store.create_snapshot(wd, uid, "同时导出", repo)
    snaps = store.list_snapshots(repo, uid)
    assert len(snaps) == 2

    dlg = ExportDialog({uid: snaps}, base)
    dlg.select_all()                     # 两份都要（默认只勾最新一份）
    plan = dlg.plan()
    dlg.deleteLater()
    folders = [p.get("folder") for p in plan if p.get("folder")]
    names = [p["dest_name"] for p in plan]
    assert len(plan) == 2, f"应该导出 2 份，实际 {len(plan)}"
    assert len(names) == len(set(names)), f"导出文件名重复：{names}"
    assert len(folders) == len(set(folders)), f"内层文件夹重名，解压会合并：{folders}"
    return f"2 份 → {names}"


def t_export_pick_multi():
    """导出面板：能逐份勾、组头全选/半选/清空，plan 只认勾上的。"""
    from PySide6.QtCore import Qt

    from app.main_window import ExportDialog
    base = fresh("exppick")
    save, repo = os.path.join(base, "save"), os.path.join(base, "repo")
    w1, w2 = "EXPPICKA==", "EXPPICKB=="
    d1 = make_world(os.path.join(save, w1), "生存", pad=2000)
    d2 = make_world(os.path.join(save, w2), "养老", pad=2000)
    s1 = store.create_snapshot(d1, w1, "生存", repo)
    _set_stamp(s1, "20261127-100000")
    with open(os.path.join(d1, "db", "000001.ldb"), "ab") as f:
        f.write(b"v2")
    s2 = store.create_snapshot(d1, w1, "生存", repo)
    _set_stamp(s2, "20261128-100000")
    s3 = store.create_snapshot(d2, w2, "养老", repo)
    _set_stamp(s3, "20261126-090000")

    dlg = ExportDialog({w1: store.list_snapshots(repo, w1),
                        w2: store.list_snapshots(repo, w2)}, base)
    g1 = next(g for g in dlg.groups if g.name == "生存")
    g2 = next(g for g in dlg.groups if g.name == "养老")
    assert len(g1.rows) == 2, f"生存应该 2 份，实际 {len(g1.rows)}"
    # 默认：每个世界只勾最新一份
    assert len(dlg.plan()) == 2, f"默认应导出 2 份，实际 {len(dlg.plan())}"
    assert g1.check.checkState() == Qt.PartiallyChecked, "只勾了最新一份，组头应该显示半选"
    # 再勾一份老快照 → 组头变全选，plan 多一份
    g1.rows[1].check.setChecked(True)
    assert g1.check.checkState() == Qt.Checked, "两份都勾上后组头应该全选"
    assert len(dlg.plan()) == 3, f"手挑后应导出 3 份，实际 {len(dlg.plan())}"
    # 取消其中一份 → 组头半选，plan 少一份
    g1.rows[0].check.setChecked(False)
    assert g1.check.checkState() == Qt.PartiallyChecked, "少勾一份后组头应该是半选"
    plan = dlg.plan()
    assert len(plan) == 2, f"手挑后应导出 2 份，实际 {len(plan)}"
    assert sum(1 for p in plan if p["world"] == "生存") == 1
    # 组头点一下取消整组（Qt 会把半选切到全选，先手动清空再点）
    g1.check.setChecked(False)
    assert all(not r.is_checked() for r in g1.rows), "组头取消后组内应该一份都不勾"
    assert dlg.btn_ok.isEnabled(), "别的世界还勾着，导出按钮不该灰"
    assert len(dlg.plan()) == 1
    # 组头再点回来 = 全选
    g1.check.setChecked(True)
    assert all(r.is_checked() for r in g1.rows), "组头全选没生效"
    assert len(dlg.plan()) == 3
    # 全不选 → 导出按钮置灰，plan 为空
    dlg.select_none()
    assert dlg.plan() == [], "全不选后不该还有导出内容"
    assert not dlg.btn_ok.isEnabled(), "没勾任何快照时「开始导出」应该置灰"
    dlg.deleteLater()
    return "逐份勾选 / 半选 / 组头全选 / 空选置灰都正常"


def t_export_merge_same_name():
    """换设备后同一个世界有两个 uid：导出面板按世界名并成一组，不能拆成两个同名世界。"""
    from app.main_window import ExportDialog
    base = fresh("expmerge")
    save, repo = os.path.join(base, "save"), os.path.join(base, "repo")
    a, b = "EXPMERGEA==", "EXPMERGEB=="          # 目录名变了，名字没变
    da = make_world(os.path.join(save, a), "生存", pad=1800)
    db = make_world(os.path.join(save, b), "生存", pad=1900)
    sa = store.create_snapshot(da, a, "生存", repo)
    _set_stamp(sa, "20261124-100000")
    sb = store.create_snapshot(db, b, "生存", repo)
    _set_stamp(sb, "20261128-100000")

    dlg = ExportDialog({a: store.list_snapshots(repo, a),
                        b: store.list_snapshots(repo, b)}, base)
    assert len(dlg.groups) == 1, f"同名世界应该并成 1 组，实际 {len(dlg.groups)} 组"
    rows = dlg.groups[0].rows
    assert len(rows) == 2, f"合并后应有 2 份快照，实际 {len(rows)}"
    # 默认只勾最新那份（来自新 uid 的那份）
    plan = dlg.plan()
    assert len(plan) == 1 and plan[0]["time"].startswith("2026-11-28"), plan
    dlg.deleteLater()
    return "两个 uid 同名世界并成一组，默认勾最新"


# ---------------------------------------------------------------- 16. 空目录与残留文件
def t_junk_not_backed_up():
    """世界目录里的 .part / .cv_ 残留、隐藏目录不能被备份进去。"""
    base = fresh("junk")
    save, repo = os.path.join(base, "save"), os.path.join(base, "repo")
    uid = "JUNKWORLDAA="
    wd = make_world(os.path.join(save, uid), "带垃圾的世界", pad=2000)
    with open(os.path.join(wd, "leftover.part"), "wb") as f:
        f.write(b"half written")
    os.makedirs(os.path.join(wd, ".cv_import_1"), exist_ok=True)
    with open(os.path.join(wd, ".cv_import_1", "x"), "wb") as f:
        f.write(b"junk")

    snap = store.create_snapshot(wd, uid, "带垃圾的世界", repo)
    with zipfile.ZipFile(snap.archive) as z:
        names = z.namelist()
    bad = [n for n in names if n.endswith(".part") or n.startswith(".cv_")]
    assert not bad, f"垃圾被备份进去了：{bad}"
    return f"{len(names)} 个文件，无残留"


# ---------------------------------------------------------------- 17. 清单在包没了
def t_manifest_without_zip():
    """清单还在、zip 被手动删了 → 列表要忽略它，不能崩、不能显示成可用快照。"""
    base = fresh("nozip")
    save, repo = os.path.join(base, "save"), os.path.join(base, "repo")
    uid = "NOZIPAAAAA="
    wd = make_world(os.path.join(save, uid), "包没了", pad=1500)
    snap = store.create_snapshot(wd, uid, "包没了", repo)
    os.remove(snap.archive)

    snaps = store.list_snapshots(repo, uid)
    assert not snaps, f"包已经不在了，列表里还有 {len(snaps)} 项"
    lib = store.backup_library(repo)
    assert all(e.count for e in lib), "备份库统计错误"
    return "孤儿清单被正确忽略"


# ---------------------------------------------------------------- 18. 世界体检
def t_check_empty_world():
    """刚在游戏里建好、还没进去过的世界：db 里只有 CURRENT + MANIFEST。

    这是正常形态（地形还没生成），体检不能判 fail —— 否则用户第一次建世界
    就被吓一跳，以为存档坏了。
    """
    base = fresh("empty")
    wd = make_world(os.path.join(base, "EMPTYAAAAA="), "新建的空世界", pad=0, with_db=True)
    db = os.path.join(wd, "db")
    try:
        os.remove(os.path.join(db, "000001.ldb"))
    except OSError:
        pass
    rep = store.check_world_dir(wd)
    assert rep.verdict != "fail", (
        f"空世界被判 fail：{[(i.level, i.title) for i in rep.items if i.level == 'fail']}"
    )

    # 反过来：db 目录里连 CURRENT 都没有 → 那才是真坏了，必须 fail
    broken = make_world(os.path.join(base, "BROKENAAAA="), "坏掉的世界", pad=0, with_db=True)
    for fn in os.listdir(os.path.join(broken, "db")):
        os.remove(os.path.join(broken, "db", fn))
    assert store.check_world_dir(broken).verdict == "fail", "db 空壳居然没被判 fail"
    return f"空世界 verdict={rep.verdict}，真空壳仍判 fail"


# ---------------------------------------------------------------- 21. 清空回收站
def t_purge_trash():
    """清空回收站：只清 .trash，仓库里正常的快照一份都不能少；只读文件也要删得掉。"""
    base = fresh("purge")
    save, repo = os.path.join(base, "save"), os.path.join(base, "repo")
    keep_wd = make_world(os.path.join(save, "KEEPAAAAAA="), "留着", pad=2000)
    keep = store.create_snapshot(keep_wd, "KEEPAAAAAA=", "留着", repo)

    gone_wd = make_world(os.path.join(save, "GONEAAAAAA="), "要清的", pad=2500)
    gone = store.create_snapshot(gone_wd, "GONEAAAAAA=", "要清的", repo)
    store.delete_snapshot(gone, repo)
    store.trash_world(gone_wd, repo)

    # 早期版本把旧存档丢在 .trash 根下，而且可能是只读的
    legacy = os.path.join(repo, ".trash", "20260101-000000-LEGACY")
    os.makedirs(legacy, exist_ok=True)
    ro = os.path.join(legacy, "level.dat")
    with open(ro, "wb") as f:
        f.write(b"x" * 128)
    os.chmod(ro, stat.S_IREAD)

    rep = store.trash_report(repo)
    assert rep["snapshots"] == 1, f"回收站快照数不对：{rep}"
    assert rep["worlds"] == 1, f"旧存档副本数不对：{rep}"
    assert len(rep["strays"]) == 1, f"散件没统计到：{rep}"
    assert rep["bytes"] > 0

    res = store.purge_trash(repo)
    assert not res["failed"], f"有删不掉的：{res['failed']}"
    assert res["bytes"] >= 128, f"释放量不对：{res}"

    after = store.trash_report(repo)
    assert after["empty"], f"清完还有东西：{after}"
    assert os.path.isdir(os.path.join(repo, ".trash", "snapshots")), "snapshots 目录没留"
    assert os.path.isdir(os.path.join(repo, ".trash", "worlds")), "worlds 目录没留"

    left = store.list_snapshots(repo)
    assert [s.archive for s in left] == [keep.archive], f"正常快照被误删：{left}"
    assert os.path.isfile(keep.archive)
    return f"清掉 {store.human_size(res['bytes'])}，正常快照仍在"


def _set_stamp(snap, stamp):
    """把清单里的 stamp 改成指定值（同一秒拍的多份快照时间戳一样，测试没法比先后）。"""
    mp = os.path.splitext(snap.archive)[0] + ".json"
    with open(mp, "r", encoding="utf-8") as f:
        m = json.load(f)
    m["stamp"] = stamp
    m["created_at"] = stamp
    with open(mp, "w", encoding="utf-8") as f:
        json.dump(m, f, ensure_ascii=False)


def t_trashed_world_roundtrip():
    """存档库删掉的世界要能认回来：目录名（uid）原样、内容一致、目标重名不覆盖。"""
    base = fresh("trashround")
    save, repo = os.path.join(base, "save"), os.path.join(base, "repo")
    uid = "DELWORLDAA="
    wd = make_world(os.path.join(save, uid), "要删掉的世界", pad=6000)
    src_state = dir_state(wd)

    dest = store.trash_world(wd, repo)
    assert not os.path.exists(wd), "世界目录还留在存档目录里"
    assert os.path.isdir(dest), "没进 .trash/worlds"

    items = store.trashed_worlds(repo)
    assert len(items) == 1, f"回收站里应该有 1 个世界，实际 {len(items)}"
    it = items[0]
    assert it["uid"] == uid, f"uid 解析错了：{it['uid']!r}（应该 {uid!r}）"
    assert it["world_name"] == "要删掉的世界", f"显示名读错了：{it['world_name']!r}"
    assert it["bytes"] > 0 and it["files"] >= 3, f"统计不对：{it['files']} 文件"

    # 目标里已经有同名文件夹：不能覆盖（覆盖等于把现有世界删了）
    busy = os.path.join(base, "busy")
    os.makedirs(os.path.join(busy, uid))
    assert store.restore_trashed_world(repo, it, [busy]) == "", \
        "存档目录里已有同名时不该还原成功"
    assert os.path.isdir(it["dir"]), "还原失败却把回收站里那份弄没了"

    # 换一个空的存档目录才放回去
    empty = os.path.join(base, "empty")
    os.makedirs(empty)
    got = store.restore_trashed_world(repo, it, [busy, empty])
    assert got, "有空目录却没还原成功"
    assert os.path.basename(got) == uid, f"放回去的目录名不是原 uid：{got}"
    assert dir_state(got) == src_state, "放回来的内容和删之前不一致"
    assert store.trashed_worlds(repo) == [], "还原后回收站里还留着条目"
    return f"{uid} 原样放回，{len(src_state)} 个文件逐个校验一致"


def t_trashed_world_uid_parse():
    """同一秒删两个同名世界，第二个目录名带 -2，uid 仍要认对（否则放回归错位置）。"""
    base = fresh("trashuid")
    repo = os.path.join(base, "repo")
    r1, r2 = os.path.join(base, "root1"), os.path.join(base, "root2")
    uid = "SAMENAMEAA="
    store.trash_world(make_world(os.path.join(r1, uid), "重名", pad=800), repo)
    store.trash_world(make_world(os.path.join(r2, uid), "重名", pad=900), repo)

    items = store.trashed_worlds(repo)
    assert len(items) == 2, f"应该认出 2 个世界，实际 {len(items)}"
    uids = sorted(it["uid"] for it in items)
    assert uids == [uid, uid], f"uid 解析错了：{uids}"
    assert len({it["dir"] for it in items}) == 2, "两个世界指向了同一个目录"
    return f"两个 {uid} 都认对，目录各自独立"


def t_cleanup_oldest_only():
    """定时清理：只删超出保留份数的最老自动存档，新的一份都不能少。"""
    base = fresh("cleanup1")
    save, repo = os.path.join(base, "save"), os.path.join(base, "repo")
    uid = "CLEANAAAAA="
    wd = make_world(os.path.join(save, uid), "清理测试", pad=3000)

    # 手动备份做成**最老**的一份：它最该被"按时间清掉"，但绝对不能动
    manual = store.create_snapshot(wd, uid, "清理测试", repo, kind="manual", note="手动")
    _set_stamp(manual, "20260101-000000")
    autos = [store.create_snapshot(wd, uid, "清理测试", repo, kind="auto")
             for _ in range(7)]
    for i, s in enumerate(autos, 1):
        _set_stamp(s, f"20260102-00000{i}")

    before = store.list_snapshots(repo, uid)
    assert len(before) == 8, f"准备数据不对：{len(before)}"

    plan = store.cleanup_old_autos(repo, keep=3)
    assert plan.count == 4, f"应该删 4 份最老的自动存档，实际 {plan.count}"
    assert plan.worlds == 1, f"涉及世界数不对：{plan.worlds}"
    assert plan.freed > 0, "腾出空间应该 > 0"

    left = store.list_snapshots(repo, uid)
    left_auto = [s for s in left if s.kind in store.AUTO_KINDS]
    assert len(left_auto) == 3, f"应该留 3 份自动存档，实际 {len(left_auto)}"
    newest = sorted(s.stamp for s in left_auto)
    assert newest == ["20260102-000005", "20260102-000006", "20260102-000007"], \
        f"留下的不是最新的 3 份：{newest}"

    trash = os.path.join(repo, ".trash", "snapshots")
    trashed = [f for f in os.listdir(trash) if f.endswith(".zip")]
    assert len(trashed) == 4, f"回收站里应该有 4 个包：{trashed}"
    for s in plan.removed:
        stem = os.path.splitext(os.path.basename(s.archive))[0]
        assert os.path.isfile(os.path.join(trash, stem + ".zip")), f"{stem}.zip 没进回收站"
    return f"7 份自动 → 留 3 删 4，腾出 {store.human_size(plan.freed)}"


def t_cleanup_never_manual():
    """手动备份 / 「恢复前」快照永远不进清理名单，哪怕它是最老的一份。"""
    base = fresh("cleanup2")
    save, repo = os.path.join(base, "save"), os.path.join(base, "repo")
    uid = "MANUALAAAA="
    wd = make_world(os.path.join(save, uid), "只手动", pad=1500)

    manual = store.create_snapshot(wd, uid, "只手动", repo, kind="manual")
    _set_stamp(manual, "20250101-000000")            # 最老
    pre = store.create_snapshot(wd, uid, "只手动", repo, kind="pre-restore")
    _set_stamp(pre, "20250102-000000")

    plan = store.cleanup_old_autos(repo, keep=1)
    assert plan.count == 0, f"没有自动存档时不该删任何东西，实际删了 {plan.count}"
    left = sorted(s.kind for s in store.list_snapshots(repo, uid))
    assert left == ["manual", "pre-restore"], f"手动/恢复前快照被动了：{left}"
    assert os.path.isfile(manual.archive) and os.path.isfile(pre.archive)
    return "manual + pre-restore 一份没动"


def t_cleanup_floor_and_cancel():
    """保留份数填 0 也只能删到剩 1 份；中途取消立刻收手。"""
    base = fresh("cleanup3")
    save, repo = os.path.join(base, "save"), os.path.join(base, "repo")
    uid = "FLOORAAAAA="
    wd = make_world(os.path.join(save, uid), "地板", pad=1200)
    autos = [store.create_snapshot(wd, uid, "地板", repo, kind="auto") for _ in range(4)]
    for i, s in enumerate(autos, 1):
        _set_stamp(s, f"20260103-00000{i}")

    plan = store.cleanup_old_autos(repo, keep=0)     # 0 份 = 非法，按 1 份处理
    left = [s for s in store.list_snapshots(repo, uid) if s.kind in store.AUTO_KINDS]
    assert len(left) == 1, f"keep=0 时应该只删到剩 1 份，实际剩 {len(left)}"
    assert left[0].stamp == "20260103-000004", f"剩的不是最新那份：{left[0].stamp}"

    fresh_id = "FLOORBBBBB="
    wd2 = make_world(os.path.join(save, fresh_id), "取消", pad=1200)
    autos2 = [store.create_snapshot(wd2, fresh_id, "取消", repo, kind="auto") for _ in range(3)]
    for i, s in enumerate(autos2, 1):
        _set_stamp(s, f"20260104-00000{i}")
    plan2 = store.cleanup_old_autos(repo, keep=1, should_stop=lambda: True)
    assert plan2.count == 0 and plan2.skipped > 0, f"取消后不该再删：{plan2.count}/{plan2.skipped}"
    return f"keep=0 → 留 1；取消时跳过 {plan2.skipped} 份"


def t_prune_still_works():
    """备份后的自动清理（prune_snapshots）和定时清理共用一套规则，返回值没变。"""
    base = fresh("cleanup4")
    save, repo = os.path.join(base, "save"), os.path.join(base, "repo")
    uid = "PRUNEAAAAA="
    wd = make_world(os.path.join(save, uid), "兼容", pad=1000)
    autos = [store.create_snapshot(wd, uid, "兼容", repo, kind="exit") for _ in range(3)]
    for i, s in enumerate(autos, 1):
        _set_stamp(s, f"20260105-00000{i}")
    removed = store.prune_snapshots(repo, uid, 2)
    assert isinstance(removed, list) and len(removed) == 1, f"返回值不对：{removed}"
    left = [s for s in store.list_snapshots(repo, uid) if s.kind in store.AUTO_KINDS]
    assert len(left) == 2
    return f"删了 {removed[0]}"


def t_auto_name_fallback():
    """换设备后 uid 变了：自动备份要按世界名认回来，但不能认错同名副本。"""
    base = fresh("autoname")
    save = os.path.join(base, "save")
    # 老设备上勾过的世界：uid 是 GONE，名字「桃源备份」；这台新设备上同一世界
    # 已经被游戏改了目录名，而且还有一个同名的云端副本。
    new_uid = "NEWDEVICE0="
    make_world(os.path.join(save, new_uid), "桃源备份")
    make_world(os.path.join(save, "DUPAAAAAA1="), "桃源备份")
    # 另一个世界，只有它自己被勾，名字不能撞
    make_world(os.path.join(save, "OTHERAAAAA="), "生存")
    # 同名副本（云端拷回来的），用来测歧义
    make_world(os.path.join(save, "DUPBAAAAA1="), "云端世界")
    make_world(os.path.join(save, "DUPBAAAAA2="), "云端世界")

    worlds = store.scan_worlds([save])
    gone_uid = "GONEOLD00="          # 老设备上的 uid，这台机器上没有

    # 1) uid 对不上、名字又撞了两个 —— 不该猜着勾
    picked, amb = store.auto_matches(worlds, [gone_uid], ["桃源备份"])
    assert not picked, f"同名的两个都不该被猜着勾上：{[w.uid for w in picked]}"
    assert amb, "重名应该记进歧义表"

    # 2) 只有一个同名世界时正常兜底
    only_uid = "LONELYAAA0="
    save2 = os.path.join(base, "save2")
    make_world(os.path.join(save2, only_uid), "独一份")
    picked, amb = store.auto_matches(store.scan_worlds([save2]), ["GONEOLD00="], ["独一份"])
    assert [w.uid for w in picked] == [only_uid], f"应该按名字认回 {only_uid}：{picked}"
    assert not amb

    # 3) uid 还能对上时优先用 uid，不因为同名把另一个世界也勾上
    picked, amb = store.auto_matches(worlds, [new_uid], ["桃源备份"])
    assert [w.uid for w in picked] == [new_uid], f"uid 命中就够了：{[w.uid for w in picked]}"
    assert not amb, "已经按 uid 认出来，就不该再报歧义"

    # 4) 名字的大小写 / 多余空格 / 首尾空白不能影响判断
    for raw in ("  桃源备份 ", "桃源备份\t", "桃源备份"):
        picked, _ = store.auto_matches(worlds, [], [raw])
        assert not picked or all(w.name == "桃源备份" for w in picked), raw
    one = store.auto_matches(store.scan_worlds([save2]), [], ["  独一份 "])[0]
    assert [w.uid for w in one] == [only_uid], "压空白后应该还是同一个名字"
    # 大小写不同也算同一个名字（英文世界名很常见）
    save3 = os.path.join(base, "save3")
    make_world(os.path.join(save3, "CASEWORLD0="), "My World")
    picked, _ = store.auto_matches(store.scan_worlds([save3]), [], ["my world"])
    assert [w.uid for w in picked] == ["CASEWORLD0="], "大小写不同也该认出来"

    # 5) 空 uid / 空名字不能误命中所有人
    picked, _ = store.auto_matches(worlds, [""], [""])
    assert not picked, f"空条件不该命中任何世界：{len(picked)}"

    # 6) 不在本地（path 为空，只在仓库里）的世界不参与
    ghost = store.WorldInfo(uid="GHOSTAAAAA=", path="", name="桃源备份", size=0, files=0,
                            mtime=0, has_db=False)
    picked, _ = store.auto_matches([ghost] + worlds, [], ["桃源备份"])
    assert all(w.path for w in picked), "本地已删的世界不该进自动备份名单"
    return "uid 优先 / 名字兜底 / 重名不猜 / 空白与大小写归一"


def t_auto_cfg_names_roundtrip():
    """配置里的 auto_world_names：老配置能读、脏数据不炸、大小写重名去重。"""
    base = fresh("autocfg")
    cfg_path = os.path.join(base, "config.json")
    with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump({"auto_worlds": ["AAA=", 123], "auto_world_names":
                   [" 桃源备份 ", "桃源备份", "TAO", "tao", "", None, 7]}, f, ensure_ascii=False)
    old = os.environ.get("CUBEVAULT_CONFIG")
    os.environ["CUBEVAULT_CONFIG"] = cfg_path
    try:
        cfg = cfgmod.load()
    finally:
        if old is None:
            os.environ.pop("CUBEVAULT_CONFIG", None)
        else:
            os.environ["CUBEVAULT_CONFIG"] = old
    assert cfg["auto_worlds"] == ["AAA=", "123"], cfg["auto_worlds"]
    assert cfg["auto_world_names"] == ["桃源备份", "TAO"], cfg["auto_world_names"]
    return f"老配置兼容：{cfg['auto_world_names']}"


# ---------------------------------------------------------------- 孤儿弹层
class _FakeWin:
    """造一个「类名像 Qt 弹层」的真 Windows 窗口，用来测清理器。"""

    def __init__(self, cls_name: str, w: int = 417, h: int = 310, visible: bool = True):
        import ctypes
        from ctypes import wintypes

        self._u = ctypes.windll.user32
        self._k = ctypes.windll.kernel32
        WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_longlong, wintypes.HWND, wintypes.UINT,
                                     wintypes.WPARAM, wintypes.LPARAM)
        # 直接把 Python int 塞给 DefWindowProcW 会在 64 位上报 OverflowError，
        # 用 ctypes 包装过的参数传，避免刷一堆“Exception ignored”。
        self._proc = WNDPROC(lambda hw, msg, wp, lp: self._u.DefWindowProcW(
            ctypes.c_void_p(int(hw)), ctypes.c_uint(msg),
            ctypes.c_size_t(wp), ctypes.c_ssize_t(lp)))
        self._cls_buf = ctypes.create_unicode_buffer(cls_name)
        cls = ctypes.cast(self._cls_buf, wintypes.LPCWSTR)

        class WNDCLASSW(ctypes.Structure):
            _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", WNDPROC),
                        ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                        ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
                        ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                        ("lpszMenuName", wintypes.LPCWSTR),
                        ("lpszClassName", wintypes.LPCWSTR)]

        hinst = self._k.GetModuleHandleW(None)
        self._wc = WNDCLASSW(0, self._proc, 0, 0, hinst, None, None, None, None, cls)
        if not self._u.RegisterClassW(ctypes.byref(self._wc)):
            err = self._k.GetLastError()
            assert err == 1410, f"RegisterClass 失败：{err}"     # 1410 = 已经注册过
        WS_POPUP, WS_VISIBLE = 0x80000000, 0x10000000
        self.hwnd = self._u.CreateWindowExW(
            0, cls, "fake qt popup", WS_POPUP | (WS_VISIBLE if visible else 0),
            100, 100, w, h, None, None, hinst, None,
        )
        assert self.hwnd, "造窗口失败"

    def alive(self) -> bool:
        return bool(self._u.IsWindow(self.hwnd))

    def close(self):
        if self.alive():
            self._u.DestroyWindow(self.hwnd)


def t_popup_guard_stray():
    """Qt 脱管的弹层窗口（空白、置顶、吃点击）必须能被找出来销毁，活着的不能碰。"""
    from app import popup_guard

    fake = _FakeWin("QWindowPopupDropShadowSaveBitsFake")
    try:
        hwnd = int(fake.hwnd)
        seen = [x for x in popup_guard.popup_windows() if x[0] == hwnd]
        assert seen, "自己造的假弹层窗口都没枚举到"
        assert seen[0][2] is True, "应该是可见的"

        # Qt 还认得的窗口不能算脱管
        live = [x for x in popup_guard.stray_windows(owned={hwnd}) if x[0] == hwnd]
        assert not live, "Qt 认得的窗口被当成脱管了"
        # 没人认，就是脱管
        stray = [x for x in popup_guard.stray_windows(owned=set()) if x[0] == hwnd]
        assert stray, "脱管窗口没被找出来"

        killed = popup_guard.sweep()
        assert killed >= 1, f"没清掉：killed={killed}"
        assert not fake.alive(), "窗口应该被销毁"
    finally:
        fake.close()
    return "脱管的弹层被清掉，Qt 认得的保留"


def t_popup_guard_tip():
    """提示窗口正常 10 秒内自己消失；挂着超过 20 秒就算卡住，要收掉。"""
    from app import popup_guard

    fake = _FakeWin("QWindowToolTipSaveBitsFake", w=417, h=40)
    try:
        hwnd = int(fake.hwnd)
        dog = popup_guard.TipWatchdog(limit=20)
        assert dog.tick(now=100.0, owned={hwnd}) == 0, "刚出现就当成卡住了"
        assert dog.tick(now=115.0, owned={hwnd}) == 0, "才 15 秒，正常范围"
        assert dog.tick(now=125.0, owned={hwnd}) == 1, "超过 20 秒应该收掉"
        # 不在 Qt 名单里的（脱管）不归它管，交给 sweep
        dog2 = popup_guard.TipWatchdog(limit=0)
        assert dog2.tick(now=200.0, owned=set()) == 0, "脱管的窗口不该由提示看门狗处理"
    finally:
        fake.close()
    return "提示窗口超时收掉，脱管的交给 sweep"


def t_popup_guard_desync():
    """Qt 说已隐藏、系统还在显示着的弹层要按下去；Qt 认为可见的一个都不能动。

    这是「屏幕上那块点得动的空框」真正的成因：QWindow 还在（sweep 会当成活弹层
    跳过），但 isVisible() 早已是 False，只剩 HWND 的 WS_VISIBLE 没清掉。
    """
    from app import popup_guard

    broken = _FakeWin("Qt6120QWindowPopupDropShadowSaveBitsBroken")
    fine = _FakeWin("Qt6120QWindowPopupDropShadowSaveBitsFine")
    u = popup_guard._user32()
    try:
        hb, hf = int(broken.hwnd), int(fine.hwnd)
        state = {hb: False, hf: True}       # Qt 侧：坏的已隐藏，好的还在显示

        got = [x[0] for x in popup_guard.desynced_shadows(state) if x[0] in (hb, hf)]
        assert got == [hb], f"错位窗口找错了：{got}"

        n = popup_guard.hide_desynced(qt_vis=state)
        assert n == 1, f"应该按掉 1 个，实际 {n}"
        assert not u.IsWindowVisible(hb), "错位的弹层没被按住"
        assert u.IsWindowVisible(hf), "Qt 认为可见的弹层被误伤了"
        assert broken.alive(), "只该隐藏，不该销毁窗口（Qt 还要复用）"

        assert popup_guard.hide_desynced(qt_vis=state) == 0, "已经藏好的不该重复计数"
        # Qt 完全不认得的窗口不归它管，交给 sweep
        assert not [x for x in popup_guard.desynced_shadows({}) if x[0] == hb], \
            "Qt 不认得的窗口不该算成错位"
    finally:
        broken.close()
        fine.close()
    return "错位弹层按住，可见的不动，窗口保留给 Qt 复用"


# ---------------------------------------------------------------- Java 版
def jnbt_str(s):
    b = s.encode("utf-8")
    return struct.pack(">H", len(b)) + b


def make_java_level_dat(name, dataver=3953):
    """Java 的 level.dat：gzip 压缩的**大端** NBT，Data 里才有 LevelName。"""
    out = bytearray()
    out += b"\x0a" + jnbt_str("")                  # 根 compound（无名）
    out += b"\x0a" + jnbt_str("Data")
    out += b"\x08" + jnbt_str("LevelName") + jnbt_str(name)
    out += b"\x03" + jnbt_str("DataVersion") + struct.pack(">i", dataver)
    out += b"\x0a" + jnbt_str("Version")
    out += b"\x08" + jnbt_str("Name") + jnbt_str("1.20.4")
    out += b"\x00"                                  # Version 结束
    out += b"\x00"                                  # Data 结束
    out += b"\x00"                                  # 根结束
    return gzip.compress(bytes(out))


def make_java_world(path, name, with_region=True, bad_mca=False):
    """一个完好的 Java 存档：没有 db/、没有 levelname.txt，地形在 region/。"""
    os.makedirs(path, exist_ok=True)
    with open(os.path.join(path, "level.dat"), "wb") as f:
        f.write(make_java_level_dat(name))
    with open(os.path.join(path, "session.lock"), "wb") as f:
        f.write(b"lock")
    if with_region:
        os.makedirs(os.path.join(path, "region"), exist_ok=True)
        with open(os.path.join(path, "region", "r.0.0.mca"), "wb") as f:
            f.write(os.urandom(8192 + 4096 * 3))
        if bad_mca:
            with open(os.path.join(path, "region", "r.1.1.mca"), "wb") as f:
                f.write(os.urandom(5000))            # 不是 4096 的倍数
    return path


def t_java_health_check():
    """完好的 Java 存档曾被判成"没有 db 目录、结构损坏"，还会建议回滚。

    体检必须按版本分开做：Java 看的是 region/ 的 .mca，不是 leveldb 的 db/。
    """
    base = fresh("java")
    wd = make_java_world(os.path.join(base, "saves", "养老世界"), "养老世界")
    assert store.detect_edition(wd) == store.EDITION_JAVA, "没认出 Java 版"
    rep = store.check_world_dir(wd)
    assert rep.verdict == "ok", (
        f"完好 Java 存档被判 {rep.verdict}：{[(i.level, i.title) for i in rep.items]}"
    )
    assert rep.world_name == "养老世界"
    assert rep.version_tag == "1.20.4", rep.version_tag

    # WorldInfo 不能把 Java 世界标成"云端存档 · 未下载到本地"
    wi = store.WorldInfo(uid="j", path=wd, name="养老世界", size=1, files=5,
                         mtime=1, has_db=False, edition="java")
    assert not wi.empty, "Java 世界被当成空壳，备份按钮会点不动"

    # 新世界没 region/、区块文件长度不对 → warn，不是 fail
    rep2 = store.check_world_dir(
        make_java_world(os.path.join(base, "saves", "新世界"), "新世界", with_region=False))
    assert rep2.verdict == "warn", rep2.verdict
    rep3 = store.check_world_dir(
        make_java_world(os.path.join(base, "saves", "坏区块"), "坏区块", bad_mca=True))
    assert rep3.verdict == "warn", rep3.verdict
    return "Java 存档体检 ok / warn 层级正确，不再误报坏档"


def t_java_snapshot_roundtrip():
    """Java 世界的备份 → 恢复 → 体检 → 快照体检，整条链路要通。"""
    base = fresh("javart")
    save, repo = os.path.join(base, "save"), os.path.join(base, "repo")
    wd = make_java_world(os.path.join(save, "养老世界"), "养老世界")
    snap = store.create_snapshot(wd, "养老世界", "养老世界", repo)
    assert snap.complete

    target = os.path.join(save, "恢复出来")
    store.restore_snapshot(snap, target, repo, make_pre_snapshot=False)
    rep = store.check_world_dir(target)
    assert rep.verdict == "ok" and rep.edition == "java", (
        f"恢复后体检 {rep.verdict}：{[(i.level, i.title) for i in rep.items]}"
    )

    srep = store.check_snapshot(snap, deep=True)
    assert srep.verdict == "ok", (
        f"快照体检 {srep.verdict}：{[(i.level, i.title) for i in srep.items if i.level != 'ok']}"
    )
    ok, msg = store.verify_snapshot(snap)
    assert ok, msg
    return "Java 快照备份/恢复/体检全链路通过"


def t_java_zip_import():
    """导入 Java 存档包：目录名 = 世界名本身，不能换成 UUID、不许塞 levelname.txt。"""
    base = fresh("javaimport")
    root = os.path.join(base, "saves")
    src = make_java_world(os.path.join(base, "src", "原目录"), "山顶洞府")
    zp = os.path.join(base, "pkg.zip")
    with zipfile.ZipFile(zp, "w") as z:
        for dp, _dn, fns in os.walk(src):
            for fn in fns:
                ap = os.path.join(dp, fn)
                z.write(ap, os.path.relpath(ap, src).replace("\\", "/"))
    info = store.peek_world_zip(zp)
    assert info["world_name"] == "山顶洞府" and info["edition"] == "java", info

    failed, created = [], []
    w = ImportWorker([{"path": zp, "bytes": info["bytes"]}], root)
    w.failed.connect(lambda m: failed.append(m))
    w.done.connect(lambda lst: created.extend(lst))
    w.run()
    assert not failed, failed
    assert len(created) == 1, created
    name = os.path.basename(created[0])
    assert name == "山顶洞府", f"Java 导入目录名是 {name!r}，世界列表会显示一串乱码"
    assert not os.path.isfile(os.path.join(created[0], "levelname.txt")), \
        "Java 世界不该被塞 levelname.txt（它没有这个文件）"
    assert store.check_world_dir(created[0]).verdict == "ok"
    return f"目录名保持「{name}」，体检通过"


def t_keep_days_floor():
    """只按份数清，历史只有"份数 × 间隔"长 —— 最近 N 天每天最后一份必须保住。"""
    from datetime import datetime, timedelta
    base = fresh("keepdays")
    repo = os.path.join(base, "repo")
    uid = "KD1"
    now = datetime.now()
    os.makedirs(store.repo_world_dir(repo, uid), exist_ok=True)
    for i in range(30):                     # 每天隔 3 份，共 10 天
        dt = now - timedelta(days=i // 3, minutes=i)
        wd = make_world(os.path.join(base, f"g{i}"), "按天", pad=800)
        s = store.create_snapshot(wd, uid, "按天", repo, kind="auto")
        mp = store._manifest_path(s.archive)
        m = json.load(open(mp, encoding="utf-8"))
        m["stamp"] = dt.strftime("%Y%m%d-%H%M%S")
        m["created_at"] = dt.isoformat(timespec="seconds")
        json.dump(m, open(mp, "w", encoding="utf-8"), ensure_ascii=False)
        new_zip = os.path.join(os.path.dirname(s.archive), f"{m['stamp']}_auto.zip")
        os.rename(s.archive, new_zip)
        os.rename(mp, store._manifest_path(new_zip))

    snaps = store.list_snapshots(repo, uid)
    plan = store.cleanup_old_autos(repo, 6, keep_days=14)
    left = [s.stamp for s in store.list_snapshots(repo, uid)]
    days = sorted({s.stamp[:8] for s in snaps}, reverse=True)[:14]
    expected = {s.stamp for s in snaps[:6]}
    for d in days:
        expected.add(max(s.stamp for s in snaps if s.stamp[:8] == d))
    assert set(left) == expected, (expected - set(left), set(left) - expected)
    assert len(left) >= 14, f"按天兜底没生效，只剩 {len(left)} 份"
    assert plan.count == 30 - len(expected)
    return f"留 {len(left)} 份、覆盖 {len({x[:8] for x in left})} 天（只按份数只会剩 6 份）"


def t_javaw_merges_into_old_config():
    """老配置里存着没有 javaw.exe 的进程名单 → 补进去，用户自己加的不许动。"""
    base = fresh("procmerge")
    p = os.path.join(base, "config.json")
    with open(p, "w", encoding="utf-8") as f:
        json.dump({"process_names": ["Minecraft.Windows.exe", "自家的.exe"],
                   "keep_auto": 8}, f)
    old = os.environ.get("CUBEVAULT_CONFIG")
    os.environ["CUBEVAULT_CONFIG"] = p
    try:
        cfg = cfgmod.load()
        names = cfg["process_names"]
        assert "javaw.exe" in names, f"javaw.exe 没补进老配置：{names}"
        assert "自家的.exe" in names, "用户自己加的进程名被弄丢了"
        assert names.count("javaw.exe") == 1, "不该重复补"
        assert cfg["keep_auto"] == 24 and cfg["keep_days"] == 14, \
            f"旧默认 8 份该升到 24 + 按天 14：{cfg['keep_auto']}/{cfg['keep_days']}"
        # 用户已经自己加过 javaw.exe 的，不要重复
        with open(p, "w", encoding="utf-8") as f:
            json.dump({"process_names": ["javaw.exe"]}, f)
        cfg2 = cfgmod.load()
        assert cfg2["process_names"].count("javaw.exe") == 1, cfg2["process_names"]
        assert "Minecraft.Windows.exe" in cfg2["process_names"]
    finally:
        if old is None:
            os.environ.pop("CUBEVAULT_CONFIG", None)
        else:
            os.environ["CUBEVAULT_CONFIG"] = old
    return "javaw.exe 补进老名单，用户自留项原样保留"


# ---------------------------------------------------------------- 问题反馈
def t_feedback_privacy():
    """反馈必须先把隐私处理干净、先给用户看，而且拼链接不能联网。

    重点三件事：路径里的用户名要换成 <用户>；关掉诊断时正文里不能混进诊断；
    拼出来的 URL 要能被解析回原文（中文不能变成乱码）。
    """
    from urllib.parse import parse_qs, urlsplit

    from app import feedback as fb

    B = chr(92)
    raw = ("存档在 C:" + B + "Users" + B + "小明" + B + "saves，"
           "另一个在 D:" + B + "Users" + B + "Alex" + B + "x")
    out = fb.redact(raw)
    assert "小明" not in out and "Alex" not in out, out
    assert "<用户>" in out, out
    # 日志/JSON 里可能出现正斜杠写法，也不能漏
    assert "Alice" not in fb.redact("C:/Users/Alice/Documents"), "正斜杠路径没脱敏"

    diag = fb.collect({"repo": "", "save_roots": [], "process_names": ["javaw.exe"]}, None, "")
    assert "程序版本" in diag and "系统：" in diag
    body = fb.build_body("恢复没反应", diag)
    assert "恢复没反应" in body and "<details>" in body

    url = fb.issue_url("[反馈] 恢复没反应", body)
    assert url.startswith(fb.GITHUB_NEW_ISSUE + "?title="), url[:80]
    q = parse_qs(urlsplit(url).query)
    assert q["title"][0] == "[反馈] 恢复没反应"
    assert "恢复没反应" in q["body"][0]
    assert "<details>" not in fb.build_body("只有描述", ""), "没勾诊断却混进了诊断"

    # 纯文本版：给问卷/QQ/邮件用，不能混进 Markdown 的 <details>
    plain = fb.build_plain("恢复没反应", diag)
    assert "【我遇到了什么】" in plain and "【诊断信息】" in plain, plain[:80]
    assert "<details>" not in plain
    # 表单地址判断：留空回落到默认问卷；GitHub 仍走 issue；问卷按"打开表单"处理
    assert fb.is_form_url(""), "留空应该回落到默认问卷"
    assert fb.form_url({}) == fb.DEFAULT_FORM_URL
    assert not fb.is_form_url(fb.GITHUB_NEW_ISSUE)
    assert fb.is_form_url("https://wj.qq.com/s2/123456/abcdef")

    dest = os.path.join(fresh("fbbundle"), "反馈.zip")
    fb.write_bundle(dest, "我的描述", diag, "", contact="邮箱 test@example.com")
    with zipfile.ZipFile(dest) as z:
        names = set(z.namelist())
        assert {"反馈.txt", "诊断信息.txt", "怎么用.txt"} <= names, names
        assert "我的描述" in z.read("反馈.txt").decode("utf-8")
        assert "test@example.com" in z.read("怎么用.txt").decode("utf-8")

    # 联系方式：配置留空也要回落到默认的群号/邮箱（老配置没有这两项）
    line = fb.contact_line({})
    assert "QQ 群 657877170" in line and "3541264318@qq.com" in line, line
    assert fb.contact_line({"feedback_email": "a@b.c"}) == "QQ 群 657877170 · 邮箱 a@b.c"
    assert fb.contact_line({"feedback_qq_group": "123"}) == "QQ 群 123 · 邮箱 3541264318@qq.com"
    return "用户名已脱敏，链接可还原，诊断包带群号与邮箱"


def t_feedback_noise():
    """诊断信息只带真报错，不能把「删除世界」这类操作流水账贴给作者。

    起因：_log_popup 把操作记录写进 error.log，诊断又整段 tail 了 40 行，
    用户看到的反馈后面跟着十几条「删除世界 …」，全是噪音。
    """
    from app import feedback as fb
    base = fresh("fbnoise")
    log = os.path.join(base, "error.log")
    with open(log, "w", encoding="utf-8") as f:
        f.write("\n[2026-11-28 17:54:28] 删除世界「万城纪元」 C:\\a -> C:\\trash\\b\n")
        f.write("\n[2026-11-29 01:37:24] 删除世界「垃圾世界」 C:\\c -> C:\\trash\\d\n")
        f.write("\n===== 2026-12-05 00:00:00 =====\n"
                "Traceback (most recent call last):\n"
                '  File "app/store.py", line 42, in boom\n'
                "RuntimeError: 磁盘满了\n")
    from app.proc import DEFAULT_PROCESS_NAMES
    diag = fb.collect({"repo": "", "save_roots": [],
                       "process_names": list(DEFAULT_PROCESS_NAMES)}, None, log)
    assert "删除世界" not in diag, "操作流水账被当成报错贴出去了"
    assert "RuntimeError: 磁盘满了" in diag, diag
    assert "进程名单" not in diag, "默认进程名单不该占位置"
    assert len(diag.splitlines()) <= 12, f"诊断太长：{len(diag.splitlines())} 行"

    # 只有操作记录、没有异常时，结论应该是「最近报错：无」
    log2 = os.path.join(base, "only_ops.log")
    with open(log2, "w", encoding="utf-8") as f:
        f.write("\n[2026-11-28 17:54:28] 删除世界「X」 C:\\a -> C:\\b\n")
    d2 = fb.collect({"repo": "", "save_roots": []}, None, log2)
    assert "最近报错：无" in d2 and "删除世界" not in d2, d2
    return "只带异常段，操作日志不再混进反馈"


# ---------------------------------------------------------------- 自动更新
def t_update_logic():
    """自动更新的离线部分：版本比较、校验值、待安装状态、说明文本。

    真正的下载/安装要连网和跑安装包，这里只钉住"错了会伤到用户"的逻辑：
    版本号不能比错、checksum 不符必须丢弃、装完的状态只读一次。
    """
    import hashlib

    from app import updater as up

    assert up.parse_version("v1.10.2") == (1, 10, 2)
    assert up.parse_version("1.0") == (1, 0)
    assert up.is_newer("1.0.10", "1.0.9"), "1.0.10 应该比 1.0.9 新"
    assert up.is_newer("1.1", "1.0.9")
    assert not up.is_newer("1.0.8", "1.0.8")
    assert not up.is_newer("1.0.8", "1.0.9")

    md = ("## v1.0.9\n\n- **反馈**：不再夹带流水账\n- 修了 `a` 的小问题\n"
          "[发布页](https://example.com) 看看")
    plain = up.notes_plain(md)
    assert "##" not in plain and "**" not in plain and "`" not in plain
    assert "v1.0.9" in plain and "反馈：不再夹带流水账" in plain
    assert "https://example.com" not in plain, "弹窗里不该露出裸链接"

    # 真实 Release 正文前面是安装说明，弹窗只该显示"改了什么"那一段
    full = ("方块云匣 v1.0.9。**怎么装**：双击安装包……\n\n"
            "## 功能\n- 时间线\n\n"
            "## v1.0.9 改了什么\n\n- 自动更新\n- 反馈去噪\n\n"
            "## 说明\n- 不联网\n")
    pick = up.notes_plain(full)
    assert "自动更新" in pick and "反馈去噪" in pick, pick
    assert "怎么装" not in pick and "时间线" not in pick and "不联网" not in pick, pick

    base = fresh("update")
    state = os.path.join(base, "update_state.json")
    os.environ["CUBEVAULT_UPDATE_STATE"] = state
    try:
        info = up.UpdateInfo("1.0.9", md, 123, "sha256:" + "0" * 64,
                             "https://example.com/x.exe", "https://example.com")
        up.write_pending(info)
        got = up.read_pending()
        assert got["target"] == "1.0.9" and "反馈" in got["notes"], got
        up.clear_pending()
        assert up.read_pending() == {}
    finally:
        os.environ.pop("CUBEVAULT_UPDATE_STATE", None)

    # 下载校验：sha256 对不上必须拒绝，且不留半成品
    src = os.path.join(base, "payload.bin")
    data = os.urandom(300 * 1024)
    with open(src, "wb") as f:
        f.write(data)
    good = "sha256:" + hashlib.sha256(data).hexdigest()
    ok_info = up.UpdateInfo("1.0.9", "", len(data), good, "file:///" + src.replace("\\", "/"),
                            "https://example.com")
    out = up.download(ok_info, os.path.join(base, "dl"))
    assert os.path.getsize(out) == len(data)
    bad_info = up.UpdateInfo("1.0.9", "", len(data), "sha256:" + "f" * 64,
                             "file:///" + src.replace("\\", "/"), "https://example.com")
    try:
        up.download(bad_info, os.path.join(base, "dl2"))
        raise AssertionError("校验值不对却装上了")
    except up.UpdateError as exc:
        assert "校验" in str(exc)
    left = [f for f in os.listdir(os.path.join(base, "dl2")) if f.endswith(".part")]
    assert not left, "失败后留下了 .part 半成品"

    # 每天最多查一次；"稍后"的版本当天不再追问
    cfg = {}
    assert up.should_check(cfg)
    up.mark_checked(cfg)
    assert not up.should_check(cfg)
    assert not up.skipped_today(cfg, "1.0.9")
    up.mark_skipped(cfg, "1.0.9")
    assert up.skipped_today(cfg, "1.0.9")
    assert not up.skipped_today(cfg, "1.1.0")
    return "版本比较/校验丢弃/状态单读/每日一次都对"


# ---------------------------------------------------------------- 下载韧性
def t_download_resilience():
    """下载韧性：断点续传、镜像兜底、取消清理。

    起本地 HTTP 服务器模拟国内真实网络：第一次连接传输一半被掐断，
    靠 .part 续传续回来；官方线路全挂时镜像线路接住。
    """
    import hashlib
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from app import updater as up

    data = os.urandom(400 * 1024)
    digest = "sha256:" + hashlib.sha256(data).hexdigest()
    hits = {"drop": 0, "range": 0}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):      # 静音
            pass

        def _send_full(self, rng=None):
            if rng:
                start = int(rng.split("=")[-1].split("-")[0])
                hits["range"] += 1
                self.send_response(206)
                body = data[start:]
                self.send_header("Content-Range", f"bytes {start}-{len(data)-1}/{len(data)}")
            else:
                self.send_response(200)
                body = data
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            rng = self.headers.get("Range")
            if self.path == "/drop":
                hits["drop"] += 1
                if hits["drop"] == 1:                 # 第一次传 1/4 就硬掐
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data[:100 * 1024])
                    self.wfile.flush()
                    self.connection.close()
                else:                                 # 之后网络恢复，支持续传
                    self._send_full(rng)
            elif self.path.startswith("/mirror"):
                self._send_full(rng)
            else:
                self._send_full(rng)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base_dir = fresh("dlres")
    try:
        # 1) 正常完整下载
        info = up.UpdateInfo("1.0.10", "", len(data), digest,
                             f"http://127.0.0.1:{port}/file", "https://example.com")
        out = up.download(info, os.path.join(base_dir, "a"))
        assert open(out, "rb").read() == data, "完整下载内容不符"
        assert not any(f.endswith(".part") for f in os.listdir(os.path.join(base_dir, "a")))

        # 2) 传输一半被掐 → 断点保留 → 续传补完
        drop_url = f"http://127.0.0.1:{port}/drop"
        info2 = up.UpdateInfo("1.0.10", "", len(data), digest, drop_url, "https://example.com")
        before = hits["range"]
        out2 = up.download(info2, os.path.join(base_dir, "b"))
        assert open(out2, "rb").read() == data, "掐断后续传的内容不符"
        assert hits["range"] > before, f"没有发生续传（Range 请求 {hits['range'] - before} 次）"

        # 3) 官方线路全挂 → 镜像接住
        real_mirrors = up.MIRRORS
        try:
            up.MIRRORS = (f"http://127.0.0.1:{port}/mirror",)
            bad_url = "http://127.0.0.1:1/dead"          # 连不上的端口
            info3 = up.UpdateInfo("1.0.10", "", len(data), digest, bad_url, "https://example.com")
            out3 = up.download(info3, os.path.join(base_dir, "c"))
            assert open(out3, "rb").read() == data, "镜像兜底内容不符"
        finally:
            up.MIRRORS = real_mirrors

        # 4) 用户取消：不留半成品
        info4 = up.UpdateInfo("1.0.10", "", len(data), digest,
                              f"http://127.0.0.1:{port}/file", "https://example.com")
        try:
            up.download(info4, os.path.join(base_dir, "d"), cancel=lambda: True)
            raise AssertionError("取消却没有抛错")
        except up.UpdateError as exc:
            assert "取消" in str(exc)
        left = os.listdir(os.path.join(base_dir, "d"))
        assert not any(f.endswith(".part") for f in left), f"取消后留了 .part: {left}"

        # 5) 断点比文件还大 → 作废重来而不是续传出垃圾
        d2 = os.path.join(base_dir, "e")
        os.makedirs(d2, exist_ok=True)
        junk = os.path.join(d2, "方块云匣-1.0.10-setup.exe.part")
        with open(junk, "wb") as f:
            f.write(os.urandom(len(data) + 100))
        out5 = up.download(info4, d2)
        assert open(out5, "rb").read() == data, "超大断点没被作废"
    finally:
        srv.shutdown()

    # 6) file:/// 直读（老用例路径）在新多线路逻辑下依然可用
    src = os.path.join(base_dir, "payload.bin")
    with open(src, "wb") as f:
        f.write(data)
    info6 = up.UpdateInfo("1.0.10", "", len(data), digest,
                          "file:///" + src.replace("\\", "/"), "https://example.com")
    out6 = up.download(info6, os.path.join(base_dir, "f"))
    assert open(out6, "rb").read() == data
    return "续传/镜像兜底/取消清理/坏断点作废 全过"


# ---------------------------------------------------------------- 主流程
print("=" * 60)
for title, fn in [
    ("备份中途文件消失 → 标记不完整且可恢复", t_vanish_during_backup),
    ("回收站同名世界不互相覆盖", t_trash_same_name),
    ("反复恢复不留隐形垃圾", t_restore_trash_location),
    ("levelname.txt 带 BOM", t_bom_name),
    ("导入包多一个顶层说明文件", t_zip_extra_toplevel),
    ("坏包导入不留垃圾", t_bad_zip_no_junk),
    ("回收站还原失败不丢条目", t_restore_trashed_partial),
    ("配置文件类型写错仍能读", t_config_tolerance),
    ("恢复后指纹不变", t_restore_fingerprint),
    ("仓库盘不存在时报人话", t_repo_missing_drive),
    ("目标被占用时提示退出游戏", t_restore_occupied),
    ("多余副本判定不误伤", t_redundant_safe),
    ("同一秒连拍两份快照", t_same_second_twice),
    ("坏 config 的世界也能灌入", t_fill_with_broken_config),
    ("没有 config 的世界不硬塞 config", t_fill_no_config),
    ("导出文件名清洗", t_safe_export_name),
    ("导出内层文件夹不重名", t_export_folder_unique),
    ("导出面板逐份勾选与多选", t_export_pick_multi),
    ("导出面板同名世界并组", t_export_merge_same_name),
    ("残留文件不进备份", t_junk_not_backed_up),
    ("包被删后忽略孤儿清单", t_manifest_without_zip),
    ("空世界体检等级", t_check_empty_world),
    ("清空回收站不动正常快照", t_purge_trash),
    ("删掉的世界能原样认回来", t_trashed_world_roundtrip),
    ("回收站里的世界名带撞名序号也能认回", t_trashed_world_uid_parse),
    ("定时清理只删最老的自动存档", t_cleanup_oldest_only),
    ("定时清理永不碰手动备份", t_cleanup_never_manual),
    ("保留份数兜底与中途取消", t_cleanup_floor_and_cancel),
    ("备份后清理与定时清理同规则", t_prune_still_works),
    ("自动备份按世界名兜底", t_auto_name_fallback),
    ("配置里的世界名兼容脏数据", t_auto_cfg_names_roundtrip),
    ("完好 Java 存档不再被判坏档", t_java_health_check),
    ("Java 快照备份恢复体检全链路", t_java_snapshot_roundtrip),
    ("Java 存档包导入不改成 UUID 目录", t_java_zip_import),
    ("按天保底，历史不再只有 80 分钟", t_keep_days_floor),
    ("javaw.exe 补进老配置的进程名单", t_javaw_merges_into_old_config),
    ("反馈内容先脱敏、可复核、不联网", t_feedback_privacy),
    ("反馈诊断不夹带操作日志", t_feedback_noise),
    ("自动更新的版本比较与校验", t_update_logic),
    ("下载韧性：掐断续传、镜像兜底、取消清理", t_download_resilience),
    ("脱管弹层窗口能被清掉", t_popup_guard_stray),
    ("卡住的提示窗口会被收掉", t_popup_guard_tip),
    ("没跟着收起的弹层会被按住", t_popup_guard_desync),
]:
    check(title, fn)

ok = sum(1 for r in RESULTS if r[0])
print("\n" + "=" * 60)
print(f"通过 {ok}/{len(RESULTS)}")
if ok != len(RESULTS):
    print("\n失败项：")
    for good, title, detail in RESULTS:
        if not good:
            print(f"  · {title} — {detail}")
print(f"临时目录保留在：{BASE}")
