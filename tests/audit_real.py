"""真实数据只读巡检：只看不改（不备份、不恢复、不整理、不删除）"""
import json
import os
import sys
import time

MCV = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, MCV)

from app import paths, store  # noqa: E402

REPO = json.load(open(os.path.join(MCV, "config.json"), encoding="utf-8"))["repo"]
ROOTS = [p for _l, p in paths.detect_save_roots()]

print(f"仓库：{REPO}")
print(f"存档目录：")
for label, p in paths.detect_save_roots():
    print(f"  - {label}: {p}")
print()

print("== 快照 ==")
snaps = store.list_snapshots(REPO)
print(f"共 {len(snaps)} 份 · {store.human_size(sum(s.bytes_ for s in snaps))}（清单记录）")
bad = []
t0 = time.time()
for s in snaps:
    ok, msg = store.verify_snapshot(s)
    if not ok:
        bad.append((s.world_name, s.stamp, msg))
print(f"CRC 校验 {len(snaps)} 份，耗时 {time.time() - t0:.1f}s，异常 {len(bad)} 份")
for b in bad:
    print("  ×", b)

orphan_json = []
for d in os.listdir(REPO):
    p = os.path.join(REPO, d)
    if not os.path.isdir(p) or d.startswith("."):
        continue
    zips = {f[:-4] for f in os.listdir(p) if f.endswith(".zip")}
    jsons = {f[:-5] for f in os.listdir(p) if f.endswith(".json")}
    for only_json in jsons - zips:
        orphan_json.append(f"{d}/{only_json}.json（只有清单没有包）")
    for only_zip in zips - jsons:
        orphan_json.append(f"{d}/{only_zip}.zip（只有包没有清单）")
print(f"清单/包不成对：{len(orphan_json)} 个")
for o in orphan_json[:10]:
    print("  !", o)

trash = store.trashed_snapshots(REPO)
print(f"回收站可还原：{len(trash)} 份")

print("\n== 存档目录 ==")
worlds = store.scan_worlds(ROOTS)
print(f"共 {len(worlds)} 个世界")
from collections import Counter  # noqa: E402
illegal = [w for w in worlds if not store.is_valid_world_dirname(w.uid)]
print(f"目录名不合客户端格式：{len(illegal)} 个")
for w in illegal:
    print("  !", w.uid, w.name)
dups = store.duplicate_names(worlds)
print(f"重名世界：{len(dups)} 组")
for name, ws in dups.items():
    print(f"  ! {name} × {len(ws)}", [w.uid for w in ws])
junk = store.find_redundant_copies(worlds)
if junk:
    print(f"可清理的多余副本：{len(junk)} 个 · {store.human_size(sum(w.size for w in junk))}")
    for w in junk:
        print("  !", w.uid, w.name, store.human_size(w.size))

fails = 0
for w in worlds:
    rep = store.check_world_dir(w.path)
    if rep.verdict == "fail":
        fails += 1
        print(f"  × 体检不通过：{w.name}（{w.uid}）")
        for it in rep.items:
            if it.level == "fail":
                print("     -", it.title, it.detail)
print(f"世界体检：{len(worlds)} 个，fail {fails} 个")

print("\n== 设置 ==")
cfg = json.load(open(os.path.join(MCV, "config.json"), encoding="utf-8"))
print(f"save_roots={cfg.get('save_roots')}  auto_enabled={cfg.get('auto_enabled')}  "
      f"auto_worlds={len(cfg.get('auto_worlds') or [])} 个")
print(f"仓库存在：{os.path.isdir(REPO)}")
