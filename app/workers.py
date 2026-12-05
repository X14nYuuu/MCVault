"""方块云匣 - 后台线程（备份/恢复都在线程里做，界面不卡）"""
from __future__ import annotations

from PySide6.QtCore import QThread, Signal

from . import store


class BackupWorker(QThread):
    progress = Signal(int, int)
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, world: store.WorldInfo, repo: str, kind: str, note: str, level: int, parent=None):
        super().__init__(parent)
        self.world = world
        self.repo = repo
        self.kind = kind
        self.note = note
        self.level = level
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        try:
            snap = store.create_snapshot(
                self.world.path, self.world.uid, self.world.name, self.repo,
                kind=self.kind, note=self.note, compress_level=self.level,
                progress=lambda d, t: self.progress.emit(d, t),
                cancel=lambda: self._cancel,
            )
            self.done.emit(snap)
        except store.Cancelled:
            self.failed.emit("已取消")
        except (store.BackupError, OSError) as exc:
            self.failed.emit(str(exc))
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(f"未知错误：{exc}")


class RestoreWorker(QThread):
    progress = Signal(int, int)
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, snap: store.Snapshot, world_dir: str, repo: str, parent=None,
                 make_pre: bool = True, as_copy: bool = False, copy_name: str = "",
                 fill: bool = False):
        super().__init__(parent)
        self.snap = snap
        self.world_dir = world_dir
        self.repo = repo
        self.make_pre = make_pre
        self.as_copy = as_copy
        self.copy_name = copy_name
        self.fill = fill
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        try:
            if self.fill:
                res = store.fill_existing_world(
                    self.snap, self.world_dir, self.repo, self.copy_name
                )
                self.done.emit(res)
                return
            res = store.restore_snapshot(
                self.snap, self.world_dir, self.repo,
                progress=lambda d, t: self.progress.emit(d, t),
                cancel=lambda: self._cancel,
                make_pre_snapshot=self.make_pre,
            )
            if self.as_copy:
                # 副本要换一份内部身份，并顺手起个不撞车的名字
                res["identity_fixed"] = store.make_world_identity(
                    self.world_dir, self.copy_name
                )
                res["copy_name"] = self.copy_name
            self.done.emit(res)
        except store.Cancelled:
            self.failed.emit("已取消")
        except store.Occupied as exc:
            self.failed.emit(str(exc))
        except (store.BackupError, OSError) as exc:
            self.failed.emit(str(exc))
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(f"未知错误：{exc}")


class CleanupWorker(QThread):
    """定时清理：把每个世界超出保留份数的**最老**自动存档挪进回收站。

    只动自动类快照（自动/退出/启动），手动备份和「恢复前」快照一律不碰。
    放到线程里跑是因为仓库可能在 U 盘上：列目录 + 移动几千个包会卡界面。
    """

    done = Signal(object)   # store.CleanupPlan
    failed = Signal(str)

    def __init__(self, repo: str, keep: int, parent=None, keep_days: int = 0):
        super().__init__(parent)
        self.repo = repo
        self.keep = keep
        self.keep_days = keep_days
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        try:
            plan = store.cleanup_old_autos(
                self.repo, self.keep, should_stop=lambda: self._cancel,
                keep_days=self.keep_days,
            )
            self.done.emit(plan)
        except OSError as exc:
            self.failed.emit(str(exc))
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(f"清理出错：{exc}")


class CheckWorker(QThread):
    """体检：快照（含解压后深度检查）或磁盘上的世界目录。"""

    progress = Signal(int, int)
    done = Signal(object)   # store.CheckReport
    failed = Signal(str)

    def __init__(self, snap: store.Snapshot | None = None, world_path: str = "",
                 deep: bool = True, parent=None):
        super().__init__(parent)
        self.snap = snap
        self.world_path = world_path
        self.deep = deep
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        try:
            if self.snap is not None:
                rep = store.check_snapshot(
                    self.snap, deep=self.deep,
                    progress=lambda d, t: self.progress.emit(d, t),
                    cancel=lambda: self._cancel,
                )
            else:
                rep = store.check_world_dir(self.world_path)
            self.done.emit(rep)
        except store.Cancelled:
            self.failed.emit("已取消")
        except (OSError, store.BackupError) as exc:
            self.failed.emit(str(exc))
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(f"体检出错：{exc}")


class ImportWorker(QThread):
    """把外面的 zip（U 盘里的导出包 / 别的机器的快照）装进存档目录。"""

    progress = Signal(int, int, str)
    done = Signal(list)     # 新建的世界目录路径列表
    failed = Signal(str)

    def __init__(self, items: list[dict], root: str, parent=None):
        super().__init__(parent)
        self.items = items
        self.root = root
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        import os
        import shutil
        import zipfile

        total = sum(max(1, int(i.get("bytes", 0))) for i in self.items) or 1
        done_bytes = 0
        created: list[str] = []
        try:
            os.makedirs(self.root, exist_ok=True)
            used = {n.lower() for n in os.listdir(self.root)}
            for idx, item in enumerate(self.items, 1):
                if self._cancel:
                    raise store.Cancelled()
                src = item["path"]
                prefix = item.get("prefix", "")
                # 存档目录名必须是客户端认的格式（UUID / 11 字符 base64 + `=`）。
                # 包里的文件夹名是给人看的中文名，直接拿来当目录名，客户端会无视。
                name = store.new_world_id(used)
                used.add(name.lower())

                staging = os.path.join(self.root, f".cv_import_{idx}")
                shutil.rmtree(staging, ignore_errors=True)
                os.makedirs(staging, exist_ok=True)
                ok = False
                try:
                    with zipfile.ZipFile(src) as z:
                        infos = [i for i in z.infolist() if not i.is_dir()]
                        for info in infos:
                            rel = info.filename.replace("\\", "/")
                            if prefix:
                                if not rel.startswith(prefix):
                                    # 顶层文件夹旁边的 说明.txt / __MACOSX 之类，丢掉
                                    continue
                                rel = rel[len(prefix):]
                            if not rel:
                                continue
                            if rel.startswith("/") or ".." in rel.split("/") or ":" in rel:
                                raise store.BackupError(f"包里有非法路径：{info.filename}")
                            target = os.path.join(staging, *rel.split("/"))
                            os.makedirs(os.path.dirname(target), exist_ok=True)
                            with z.open(info) as s, open(target, "wb") as d:
                                shutil.copyfileobj(s, d, 512 * 1024)
                            done_bytes += info.file_size
                    if not os.path.isfile(os.path.join(staging, "level.dat")):
                        raise store.BackupError(
                            f"{os.path.basename(src)} 里没有 level.dat，不是有效的世界包"
                        )
                    if store.detect_edition(staging) == store.EDITION_JAVA:
                        # Java 版：文件夹名就是世界名，不走网易的 UUID + levelname.txt 那套
                        adopted = store.import_java_world(
                            staging, self.root,
                            item.get("world_name") or item.get("folder") or "",
                        )
                        created.append(adopted["dir"])
                        self.progress.emit(min(done_bytes, total), total, adopted["name"])
                        continue
                    final = os.path.join(self.root, name)
                    if os.path.exists(final):
                        shutil.rmtree(final, ignore_errors=True)
                    os.rename(staging, final)
                    ok = True
                finally:
                    # 任何一步失败（坏包、非法路径、磁盘满）都不能留下 .cv_import_N
                    if not ok:
                        shutil.rmtree(staging, ignore_errors=True)
                # 目录名换成合法 ID 后，config 里的 level_id/path 也得跟着改
                adopted = store.adopt_imported_world(
                    final, item.get("world_name") or item.get("folder") or ""
                )
                created.append(adopted["dir"])
                self.progress.emit(min(done_bytes, total), total, adopted["name"])
            self.done.emit(created)
        except store.Cancelled:
            self.failed.emit("已取消")
        except (OSError, zipfile.BadZipFile, store.BackupError) as exc:
            self.failed.emit(str(exc))
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(f"导入失败：{exc}")


class ExportWorker(QThread):
    """把快照批量复制到 U 盘/任意目录，按世界名重命名 + 附一张说明单。"""

    progress = Signal(int, int, str)
    done = Signal(str, int, int)   # 目标目录, 份数, 字节数
    failed = Signal(str)

    def __init__(self, plan: list[dict], dest: str, parent=None):
        super().__init__(parent)
        self.plan = plan
        self.dest = dest
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def _rezip(self, src: str, dst: str, folder: str, base: int, item_bytes: int,
               total: int, world: str):
        """把快照重打包成"自带一层文件夹"的 zip：解压出来就是 <folder>/level.dat…"""
        import os
        import shutil
        import zipfile

        part = dst + ".part"
        with zipfile.ZipFile(src) as zin:
            infos = [i for i in zin.infolist() if not i.is_dir()]
            inner_total = sum(i.file_size for i in infos) or 1
            got = 0
            try:
                with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as zout:
                    for info in infos:
                        if self._cancel:
                            raise store.Cancelled()
                        ni = zipfile.ZipInfo(f"{folder}/{info.filename}",
                                             date_time=info.date_time)
                        ni.compress_type = zipfile.ZIP_DEFLATED
                        ni.external_attr = 0o600 << 16
                        with zin.open(info) as s, zout.open(ni, "w") as d:
                            shutil.copyfileobj(s, d, 512 * 1024)
                        got += info.file_size
                        self.progress.emit(
                            min(total, base + int(item_bytes * got / inner_total)),
                            total, world,
                        )
                os.replace(part, dst)
            except BaseException:
                try:
                    if os.path.exists(part):
                        os.remove(part)
                except OSError:
                    pass
                raise

    def run(self):
        import os
        import shutil

        total = sum(int(p.get("bytes", 0)) for p in self.plan) or 1
        done = 0
        wrapped = any(p.get("folder") for p in self.plan)
        lines = [
            "方块云匣 · 导出的 Minecraft 存档",
            "=" * 40,
            "",
            "这批包长什么样：",
            ("  每个 zip 里是一层文件夹（<世界名_日期>/level.dat…），解压出来就是一个完整世界。" if wrapped
             else "  每个 zip 里直接是 level.dat…（没有外层文件夹），要自己建一层文件夹再放进去。"),
            "",
            "【电脑上怎么用】",
            "  最省事：在新机器上用本工具的「导入存档」选这些 zip ——",
            "  它会自动生成客户端认得的目录名，并同步 config 里的世界身份。",
            "",
            "  手动解压的话请注意：客户端只认特定形态的存档目录名，",
            "    · PC 客户端：UUID（164da2dd-cdb3-448a-95bb-42161580614f）",
            "      或 11 个字符 + 一个等号（ETpUxHdzNso=）",
            "    · 手机/PE 客户端：MCGame-<uuid>、LanGame-<uuid>",
            "  像 养老_20261125-2350 这种名字它直接无视 —— 不是名字不好看，是格式不对，改名也没用。",
            "  所以手动搬存档请走这两条路：",
            "    a) 游戏里「设置 → 存档 → 导入」（手机端把文件夹放进 importWorlds 再在游戏里导入）",
            "    b) 游戏里先建一个空世界 → 完全退出 → 用工具「恢复 → 覆盖指定世界」把它灌进去（最稳）",
            "",
            "【换电脑的正确顺序】",
            "  1. 新电脑先装好网易版客户端，并至少启动一次再退出（让它把 minecraftWorlds 建出来）",
            "  2. 用「方块云匣 → 导入存档」选这些 zip 装进去（比手动放文件夹靠谱）",
            "  3. 启动游戏看世界列表。新电脑装的是新版客户端，能打开旧存档；反过来不行。",
            "  4. 万一列表里还是没有：游戏里新建一个空世界 → 完全退出 → 用「恢复 → 覆盖指定世界」",
            "",
            "【顺带一句】手机端也能用同一批包：把文件夹放进",
            "  Android/data/com.netease.x19/files/importWorlds/ 后在游戏里「存档导入」。",
            "",
            "清单：",
        ]
        try:
            os.makedirs(self.dest, exist_ok=True)
            for i, p in enumerate(self.plan, 1):
                if self._cancel:
                    raise store.Cancelled()
                src = p["src"]
                dst = os.path.join(self.dest, p["dest_name"])
                if os.path.exists(dst):
                    stem, ext = os.path.splitext(dst)
                    dst = f"{stem}({i}){ext}"
                part = dst + ".part"
                try:
                    if p.get("folder"):
                        self._rezip(src, dst, p["folder"], done,
                                    int(p.get("bytes", 0)), total, p.get("world", ""))
                    else:
                        shutil.copyfile(src, part)
                        os.replace(part, dst)
                except store.Cancelled:
                    raise
                except OSError:
                    try:
                        if os.path.exists(part):
                            os.remove(part)
                    except OSError:
                        pass
                    raise
                done += int(p.get("bytes", 0))
                self.progress.emit(done, total, p.get("world", ""))
                lines.append(
                    f"  {os.path.basename(dst)}"
                    f"　—　{p.get('world','')}｜{p.get('time','')}｜{p.get('kind','')}"
                    f"｜{p.get('files',0)} 个文件"
                    + (f"｜{p['note']}" if p.get("note") else "")
                )

            note_path = os.path.join(self.dest, "存档清单与恢复说明.txt")
            with open(note_path, "w", encoding="utf-8-sig") as f:
                f.write("\n".join(lines) + "\n")
            self.done.emit(self.dest, len(self.plan), done)
        except store.Cancelled:
            self.failed.emit("已取消")
        except OSError as exc:
            self.failed.emit(f"写入失败：{exc}")
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(f"未知错误：{exc}")


# ------------------------------------------------------------------ 更新
class UpdateCheckWorker(QThread):
    """查一下 GitHub 上有没有新版本。网络问题只报一句，不打扰用户。"""
    done = Signal(object)        # updater.UpdateInfo | None
    failed = Signal(str)

    def run(self):
        from . import paths, updater
        try:
            self.done.emit(updater.fetch_latest(paths.APP_VERSION))
        except updater.UpdateError as exc:
            self.failed.emit(str(exc))
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(f"未知错误：{exc}")


class FetchNotesWorker(QThread):
    """手动覆盖安装后本地没有更新说明，去 GitHub 拉这一版的 Release 正文。

    失败返回空串（弹窗显示占位文案），不失败不报错 —— 拿不到就算了。
    """
    done = Signal(str)

    def __init__(self, version: str, parent=None):
        super().__init__(parent)
        self._version = version

    def run(self):
        from . import updater
        self.done.emit(updater.fetch_notes_for(self._version))


class UpdateDownloadWorker(QThread):
    progress = Signal(int, int)
    done = Signal(str)
    failed = Signal(str)

    def __init__(self, info, dest_dir: str, parent=None):
        super().__init__(parent)
        self.info = info
        self.dest_dir = dest_dir
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        from . import updater
        try:
            path = updater.download(
                self.info, self.dest_dir,
                progress=lambda d, t: self.progress.emit(d, t),
                cancel=lambda: self._cancel,
            )
            self.done.emit(path)
        except updater.UpdateError as exc:
            self.failed.emit(str(exc))
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(f"未知错误：{exc}")
