"""打 Windows 免安装版压缩包（Release 资产用）。

做的事：
  1. PyInstaller 打成 onedir 目录（exe + _internal）
  2. 把 app_icon.ico 放到 exe 旁边（paths.app_dir() 打包后指向 exe 目录）
  3. 删掉运行时产物（config.json / _assets / error.log），保证包是干净的
  4. 附带文档 + 一份给普通用户看的 使用说明.txt
  5. 压缩成 MCVault-v<版本>-win64.zip

用法：
    .venv\\Scripts\\python.exe tools\\make_release.py
    .venv\\Scripts\\python.exe tools\\make_release.py --skip-build   # 只重新打包压缩

注意：_assets 里的小图标是运行时画的，不需要随包分发，所以不带。
"""
from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import time
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP_NAME = "方块云匣"
VERSION = "1.0.12"
DIST = os.path.join(ROOT, "dist")
BUILD = os.path.join(ROOT, "build")
OUT_ZIP = os.path.join(ROOT, f"MCVault-v{VERSION}-win64.zip")
OUT_SETUP = os.path.join(DIST, f"{APP_NAME}-{VERSION}-安装版.exe")
# Release 正文模板：功能 / 兼容 / 说明 / 已知限制 这几段固定写在模板里，
# 每版只换版本号、体积和「本版改了什么」（从 CHANGELOG 自动截取）。
TEMPLATE = os.path.join(ROOT, "tools", "release_body.md")
CHANGELOG_MD = os.path.join(ROOT, "CHANGELOG.md")

DOCS = ["使用说明.md", "README.md", "LICENSE", "CHANGELOG.md"]

README_TXT = """方块云匣 v{ver}
给《我的世界》存档做多版本快照的桌面工具
=============================================

【怎么用】
1. 把整个文件夹放到一个能长期保留的位置（桌面、D 盘都行）。
   请不要放在 C:\\Program Files 这类受保护目录，程序要在自己旁边写配置。
2. 双击「方块云匣.exe」。
3. 第一次启动会自动找你的存档目录；找不到就在右上角「设置」里手动选。
4. 想留一份底：点「立即备份」。之后退出游戏它会自动补一张。

【第一次打开可能遇到的两个提示】
· Windows 蓝框「已保护你的电脑」
  → 点「更多信息」→「仍要运行」。这是因为 exe 没有花钱买数字签名，
    不是病毒。程序完全本地运行，不联网。
· 杀毒软件拦了一下
  → 打包工具生成的 exe 常被误判。加信任或白名单即可。

【它不会做什么】
不联网、不上传、不需要账号。备份全部在你自己的硬盘上。

【备份存在哪】
默认：C:\\Users\\<你的用户名>\\Documents\\方块云匣存档
可以在「设置」里改到 D 盘或网盘同步目录，这样换电脑也能带走。

【卸载】
直接删掉这个文件夹。
注意：你的存档和备份都不在这个文件夹里，删程序不会动它们。
想连备份一起清掉，去「设置」里看仓库路径，手动删那个目录。

【要求】
Windows 10 / 11 64 位。不需要安装 Python、不需要联网装依赖。

【更多】
详细用法见「使用说明.md」，版本记录见「CHANGELOG.md」。
开源地址：https://github.com/X14nYuuu/MCVault
"""


def run(cmd: list[str]) -> None:
    print("$", " ".join(cmd))
    r = subprocess.run(cmd, cwd=ROOT)
    if r.returncode != 0:
        raise SystemExit(f"命令失败，返回码 {r.returncode}")


def build() -> str:
    pyi = os.path.join(os.path.dirname(sys.executable), "pyinstaller.exe")
    if not os.path.isfile(pyi):
        raise SystemExit(f"没找到 pyinstaller：{pyi}（先 pip install pyinstaller）")

    # 全程不做「批量删除」。PyInstaller 碰到已存在的输出目录会先把里面上百个文件
    # 删干净，这一步会被安全策略当成批量删除拦下来，整条命令直接返回 1（踩过）。
    # 所以每次构建都用一个全新的时间戳目录，构建完只做 rename 搬家。
    stamp = time.strftime("%m%d-%H%M%S")
    work = os.path.join(BUILD, f"work_{stamp}")
    stage = os.path.join(BUILD, f"stage_{stamp}")
    run([
        pyi, "--noconfirm", "--windowed",
        "--name", APP_NAME,
        "--icon", os.path.join(ROOT, "app_icon.ico"),
        "--distpath", stage, "--workpath", work, "--specpath", work,
        os.path.join(ROOT, "main.py"),
    ])
    produced = os.path.join(stage, APP_NAME)
    if not os.path.isdir(produced):
        raise SystemExit(f"PyInstaller 没产出目录：{produced}")
    out = os.path.join(DIST, APP_NAME)
    if os.path.isdir(out):
        # 旧目录挪进 build（不进 git），只是改名，不删除
        os.rename(out, os.path.join(BUILD, f"prev_{stamp}"))
    os.rename(produced, out)
    return out


def tidy(app_dir: str) -> None:
    """图标搬到 exe 旁边，清掉运行时产物。"""
    ico = os.path.join(ROOT, "app_icon.ico")
    if os.path.isfile(ico):
        shutil.copy2(ico, os.path.join(app_dir, "app_icon.ico"))
    for junk in ("config.json", "error.log"):
        p = os.path.join(app_dir, junk)
        if os.path.isfile(p):
            os.remove(p)
    shutil.rmtree(os.path.join(app_dir, "_assets"), ignore_errors=True)
    for name in DOCS:
        src = os.path.join(ROOT, name)
        if os.path.isfile(src):
            shutil.copy2(src, os.path.join(app_dir, name))
    txt = os.path.join(app_dir, "使用说明.txt")
    with open(txt, "w", encoding="utf-8-sig", newline="\r\n") as f:
        f.write(README_TXT.format(ver=VERSION))


def zip_up(app_dir: str) -> str:
    """顶层放一层文件夹，解压出来不会撒一地文件。

    这里**不动磁盘上的目录**：早先的做法是「删掉旧的 `方块云匣_v<版本>_Win64`
    再把新构建 move 成这个名字」，一旦旧目录删不掉（被占用、被安全策略拦），
    move 就会把新构建整个塞进旧目录里，结果 zip 和安装包打出来的还是上一版 ——
    而且外面看起来一切正常。现在只在 zip 内部套一层虚拟路径。
    """
    inner = f"{APP_NAME}_v{VERSION}_Win64"
    if os.path.exists(OUT_ZIP):
        os.remove(OUT_ZIP)
    n = 0
    with zipfile.ZipFile(OUT_ZIP, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for base, _dirs, files in os.walk(app_dir):
            for fn in files:
                full = os.path.join(base, fn)
                arc = os.path.join(inner, os.path.relpath(full, app_dir))
                z.write(full, arc)
                n += 1
    return OUT_ZIP


def find_iscc() -> str | None:
    """找 Inno Setup 编译器。找不到就只出免安装 zip，不影响发布。"""
    cands = [
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Inno Setup 6", "ISCC.exe"),
        r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
        r"C:\Program Files\Inno Setup 6\ISCC.exe",
    ]
    for c in cands:
        if os.path.isfile(c):
            return c
    return shutil.which("ISCC")


def build_installer() -> str | None:
    """用 dist 里刚整理好的目录编译 Inno Setup 安装包。

    iss 里的版本号和源目录都走命令行 /D 覆盖，避免脚本改了一处忘了另一处。
    """
    iscc = find_iscc()
    if not iscc:
        print("没找到 Inno Setup，跳过安装包（只出免安装 zip）")
        return None
    # 向导侧边图是生成物，不进 git，编译前现画
    run([sys.executable, os.path.join(ROOT, "tools", "make_wizard_art.py")])
    # 直接用 PyInstaller 的原始输出目录（dist\方块云匣），不做改名搬运
    run([
        iscc,
        f"/DAppVer={VERSION}",
        f"/DSrcDir=..\\dist\\{APP_NAME}",
        os.path.join(ROOT, "tools", "installer.iss"),
    ])
    out = os.path.join(DIST, f"{APP_NAME}-{VERSION}-安装版.exe")
    return out if os.path.isfile(out) else None


def changelog_section() -> str:
    """从 CHANGELOG 里截出 `## v<当前版本>` 这一节（不含标题行）。

    约定：每个版本在 CHANGELOG 里只追加一节，Release 正文里的「改了什么」
    直接取这一段，保证 CHANGELOG 和 Release 页永远是同一份说法。
    """
    with open(CHANGELOG_MD, encoding="utf-8") as f:
        lines = f.read().splitlines()
    out: list[str] = []
    inside = False
    for ln in lines:
        if ln.startswith("## v"):
            if inside:
                break
            inside = ln.startswith(f"## v{VERSION}")
            continue
        if inside:
            out.append(ln)
    while out and not out[0].strip():
        out.pop(0)
    while out and not out[-1].strip():
        out.pop()
    if not out:
        raise SystemExit(f"CHANGELOG.md 里没找到 `## v{VERSION}` 这一节，先补上再出正文")
    return "\n".join(out)


def mb(path: str) -> str:
    return f"{os.path.getsize(path) / 1024 / 1024:.0f}" if os.path.isfile(path) else "?"


def sha256(path: str) -> str:
    """安装包指纹，写进 Release 正文，让用户能自己核对下载到的文件。"""
    if not os.path.isfile(path):
        return "（本次未生成）"
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def write_notes() -> str:
    """套模板生成 Release 正文，输出 dist/RELEASE_BODY-v<版本>.md。"""
    if not os.path.isfile(TEMPLATE):
        raise SystemExit(f"缺模板：{TEMPLATE}")
    with open(TEMPLATE, encoding="utf-8") as f:
        body = f.read()
    for k, v in (
        ("{{VERSION}}", VERSION),
        ("{{SETUP_MB}}", mb(OUT_SETUP)),
        ("{{ZIP_MB}}", mb(OUT_ZIP)),
        ("{{SETUP_SHA256}}", sha256(OUT_SETUP)),
        ("{{ZIP_SHA256}}", sha256(OUT_ZIP)),
        ("{{CHANGES}}", changelog_section()),
    ):
        body = body.replace(k, v)
    os.makedirs(DIST, exist_ok=True)
    path = os.path.join(DIST, f"RELEASE_BODY-v{VERSION}.md")
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(body)
    return path


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-build", action="store_true", help="跳过 PyInstaller，只用现有 dist")
    ap.add_argument("--no-installer", action="store_true", help="只出 zip，不编 Inno Setup 安装包")
    ap.add_argument("--notes-only", action="store_true", help="只按模板重新生成 Release 正文")
    a = ap.parse_args()

    if a.notes_only:
        p = write_notes()
        print(f"Release 正文：{p}")
        print(f"体积按现有产物填：安装包 {mb(OUT_SETUP)} MB / zip {mb(OUT_ZIP)} MB")
        print("贴到 Release 时用 ASCII 附件名，GitHub 会剥掉中文文件名")
        return 0

    if a.skip_build:
        cand = os.path.join(DIST, f"{APP_NAME}_v{VERSION}_Win64")
        app_dir = cand if os.path.isdir(cand) else os.path.join(DIST, APP_NAME)
        if not os.path.isdir(app_dir):
            raise SystemExit("dist 里没有可用的目录，去掉 --skip-build 重跑")
    else:
        app_dir = build()

    tidy(app_dir)
    out = zip_up(app_dir)

    size = os.path.getsize(out) / 1024 / 1024
    print(f"\n完成：{out}")
    print(f"体积：{size:.1f} MB")
    with zipfile.ZipFile(out) as z:
        tops = sorted({n.filename.split("/")[1] for n in z.infolist()
                       if n.filename.count("/") >= 1})
        print(f"内含 {len(z.infolist())} 个文件，顶层：{tops}")

    if not a.no_installer:
        inst = build_installer()
        if inst:
            print(f"安装包：{inst}（{os.path.getsize(inst) / 1024 / 1024:.1f} MB）")

    notes = write_notes()
    print(f"Release 正文：{notes}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
