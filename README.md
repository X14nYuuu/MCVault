# 方块云匣 · MCVault

给你的《我的世界》存档做**版本化快照**的 Windows 小工具：想回到「昨天下午三点」那个状态，选中那一张，点一下就行。

备份完全在你自己的硬盘上，不上传、不要账号。放在移动硬盘或同步盘里，就是一个自建的云存档。

![平台](https://img.shields.io/badge/platform-Windows%2010%2F11-0078D4)
![Python](https://img.shields.io/badge/python-3.9%2B-3776AB)
![界面](https://img.shields.io/badge/UI-PySide6%20%2F%20Qt-41CD52)
![协议](https://img.shields.io/badge/license-MIT-green)

> **[下载安装版 →](https://github.com/X14nYuuu/MCVault/releases/latest)**　Windows 10 / 11 · 双击安装，**不需要装 Python**

![主界面](docs/screenshots/main.png)

---

## 它解决什么问题

云存档只保留「最新一份」。你在游戏里误拆了红石装置、被苦力怕炸了房子、或者不小心覆盖了别人的世界，等你发现的时候，云端那份已经是坏的了——没有地方可以退回去。

方块云匣做的事很简单：**每次存档变化，就悄悄留一份 zip**。每隔一段时间、每次退出游戏、每次你手动点一下，都会多一个时间点。想回去，就从时间线上挑一张。

---

## 功能

| 能力 | 说明 |
|---|---|
| **时间线** | 每个世界的所有快照按时间排列，卡片上直接写清来路、文件数、体积 |
| **自动备份** | 退出游戏后自动拍一张；开着游戏也能按间隔定时拍。只备份真正变化过的存档 |
| **恢复** | 「覆盖现有世界」或「覆盖指定世界」（下拉选目标）。**恢复前自动留一张底**，反悔了能回滚 |
| **体检** | 进游戏前先验一遍：`level.dat` 能否解析、`db` 是否完整、版本字段对不对。结论直接告诉你 `√ 可以放心进游戏` |
| **导出 / 导入** | 打包成普通 zip（带一份存档清单），换电脑或给朋友；导入时自动生成客户端认的目录名 |
| **回收站** | 删掉的快照和整个世界都进 `<仓库>\.trash`，随时能放回来 |
| **多选与清理** | 批量勾选删除；一键清理重复副本；自动快照只留最近 N 份，手动备份永不清理 |
| **双视图** | 「存档库」按世界看（游戏里能看到的那些），「备份库」按世界分组折叠，翻历史用 |
| **配色切换** | 深色 / 浅色两套，点顶栏右上角那个按钮即时切换，选择记在配置里，下次打开还是它 |

### 界面

| 深色（默认） | 浅色 |
|---|---|
| ![深色](docs/screenshots/main.png) | ![浅色](docs/screenshots/light-theme.png) |

| 备份库：按世界分组折叠 | 导出：逐份勾选 + 实时统计 |
|---|---|
| ![备份库](docs/screenshots/backup-library.png) | ![导出](docs/screenshots/export.png) |

| 体检：进游戏前先验一遍 | 删除：整世界进回收站 |
|---|---|
| ![体检](docs/screenshots/health-check.png) | ![删除世界](docs/screenshots/delete-world.png) |

---

## 安装

### 先看这个：第一次下载会被拦一下

Chrome / Edge 对新发布、下载量少、又没有数字签名的 exe 会拦一次，意思是「我没见过这个文件，你自己确认」，**不是查出了病毒**。

- **浏览器里**：下载栏那条记录右侧点 `⋯` →「保留」（Edge 是 `⋯` →「保留」→「仍然保留」）
- **双击安装时**：出现蓝色「Windows 已保护你的电脑」→「**更多信息**」→「**仍要运行**」

这两下点完就正常了，同一个文件不会再拦。想确认文件没被中途改过，可以核对指纹（Windows 自带 PowerShell，不用装东西）：

```powershell
cd $env:USERPROFILE\Downloads
Get-FileHash "MCVault-v1.0.2-win64-setup.exe" -Algorithm SHA256
```

每版的两个包的 SHA-256 写在对应 Release 正文里，对得上就是原封的文件。

> 想彻底没有这两个提示，只能给安装包买代码签名证书（一年一千多元），暂时没买。另外，从朋友那里直接拿到的文件（QQ / 微信 / U 盘传的）不经过浏览器，就没有第一个提示。

### 方式一：安装版（最省事）

到 **[Releases](https://github.com/X14nYuuu/MCVault/releases/latest)** 下载 `MCVault-v1.0.2-win64-setup.exe`（约 26 MB），双击，一路「下一步」。

- 装到 `%LOCALAPPDATA%\Programs\方块云匣`，**不需要管理员权限**，不弹 UAC
- 自动创建桌面和开始菜单快捷方式，在「设置 → 应用」里能正常卸载
- 不需要安装 Python，不需要联网装依赖
- 第一次运行若弹出蓝色「Windows 已保护你的电脑」，点「**更多信息**」→「**仍要运行**」。安装包没有买数字签名，不是病毒；程序全程本地运行

### 方式二：免安装版（绿色版，不想装东西就用这个）

下载 `MCVault-v1.0.2-win64.zip`（约 36 MB），解压到任意**有写权限**的位置（桌面、D 盘、U 盘都行），双击里面的 **`方块云匣.exe`**。

- 卸载就是删掉那个文件夹；存档和备份都不在里面，不会被误删
- **不要放在 `C:\Program Files`** 这类受保护目录——程序要在自己旁边写配置

### 方式三：一键安装（从源码，需要 Python）

需要 Windows 10 / 11 和 [Python 3.9+](https://www.python.org/downloads/)（安装时勾选 **Add Python to PATH**）。

```bat
:: 下载本仓库后，双击 install.bat
:: 它会建虚拟环境、装 PySide6（约 80MB）、生成桌面和开始菜单快捷方式
```

装好后双击桌面上的「**方块云匣 · MC 存档管家**」即可。想固定到任务栏，右键快捷方式选「固定到任务栏」。

### 方式四：手动

```bat
git clone https://github.com/X14nYuuu/MCVault.git
cd MCVault
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\pythonw.exe main.py
```

只依赖 **PySide6** 一个第三方库，其余全是标准库（`zipfile`、`ctypes`、`hashlib`…）。

---

## 三步用起来

1. **打开程序**。它会自动探测存档目录（见下表），一般不用设置。
2. **选一个世界 → 点「立即备份」**。左边每个世界下面开始显示「N 份备份」。
3. **以后不用管了**。退出游戏后它会自己补一张；想回退时，在右边时间线上选一张 → 「恢复」。

恢复完进游戏看一眼，如果地形或进度不对劲，回到同一界面选「恢复前」那张底，一键回滚。

### 备份仓库长什么样

```
D:\MinecraftBackup\
├─ 地图1\
│  ├─ 20261125-204806_manual.zip      ← 快照本体（zip）
│  ├─ 20261125-204806_manual.json     ← 清单：世界 uid、文件数、大小、来源
│  ├─ 20261125-231500_exit.zip
│  └─ 20261125-231500_exit.json
├─ 地图2\
└─ .trash\                            ← 回收站，删掉的东西都在这
```

每个快照是 **zip + json 一对**。清单里记着这份快照是谁、从哪来、多大，所以就算哪天不用这个工具了，直接把 zip 解压覆盖回去也能用——数据不绑定在本程序上。

### 支持的存档目录

| 平台 | 路径 |
|---|---|
| 网易版 MC（PC 客户端） | `%APPDATA%\MinecraftPC_Netease_PB\minecraftWorlds` |
| 网易版 MC（PE 兼容目录） | `%APPDATA%\MinecraftPE_Netease\minecraftWorlds` |
| 国际基岩版（UWP） | `%LOCALAPPDATA%\Packages\Microsoft.MinecraftUWP_8wekyb3d8bbwe\LocalState\games\com.mojang\minecraftWorlds` |
| 国际 Java 版 | `%APPDATA%\.minecraft\saves` |
| 网易 Java 版 | `%MCLDownload%\Game\.minecraft\saves` |

程序启动时全部扫一遍，有哪些就列哪些。只想备份某一个目录，用「设置 → 存档目录」勾选即可。

Java 版和基岩版存档结构完全不同（地形一个在 `region/`、一个在 `db/`），体检、备份、恢复、导入都按版本分别处理；程序按文件自己认，不用你设置。「退出后自动备份」同时认网易版进程和 Java 版的 `javaw.exe`。

---

## 它不会做的事

- **不主动上传数据**。没有账号、没有遥测；只有「自动更新」每天去 GitHub 查一次版本号（可在设置里关），查到新版会先问你、同意后才下载安装包。
- **不碰云端**。它只读写本地目录，网易云存档的档位和容量完全不参与。
- **不改你的存档内容**。备份是只读打包；恢复是覆盖写入，而且写之前先留底。
- **不保证「导入后游戏里一定能看到」**。网易客户端只列它自己登记过的世界——合法目录名是必要条件，不一定充分。所以导入完如果列表里没有，用「游戏里建个空世界 → 完全退出 → 覆盖指定世界」这个流程，见 [使用说明](使用说明.md)。

---

## 出问题了怎么反馈

设置里点「**反馈问题…**」（托盘右键也有）。窗口里写清楚发生了什么，程序会自动附上一段诊断信息：版本、系统、设置摘要、最近一次报错的日志。**路径里的用户名会替换成 `<用户>`，不含存档内容。**

然后三个出口，你选一个：

- **打开反馈表并复制** —— 打开问卷，你写的描述和诊断信息已经复制好，粘贴进表单点提交；
- **复制反馈内容** —— 粘到 QQ 群 / 邮件里发给作者；
- **保存诊断包…** —— 存成 zip，当附件发，日志一起带上。

**也可以直接发给作者：QQ 群 657877170，或邮箱 3541264318@qq.com**（截图、诊断包都能当附件）。

程序不会自动上传任何东西：点按钮只是打开浏览器、把内容放进剪贴板，提交由你完成。崩溃弹窗里也有「反馈这个问题…」，traceback 会自动填好。

---

## 常见问题

**恢复之后游戏里没变化 / 变成了旧进度？**
先确认没搞反方向：快照越新，内容越新。「恢复」是把快照**写回**存档目录，所以选一张很老的快照，得到的就是很老的进度。恢复前程序会自动留一张「恢复前」快照，选它就能回去。

**怎么确认备份是好的？**
选中快照点「更多 → 体检」，或者对当前存档点「体检当前存档」。检查全过，结论会是 `√ 可以放心进游戏`。

**能不能同时开两个？**
不能，程序有单实例锁，第二次双击会把已经开着的窗口叫到前面来。

**怎么更新到新版本？**
安装版：设置 →「更新」→「检查更新」（默认每天自动查一次）。发现新版会先问你要不要更新，同意后自动下载、静默安装，程序关闭一次；重新打开会弹出「已更新到 vX」和这一版改了什么。免安装版（zip）不支持自更新，下载新压缩包解压覆盖即可。下载支持断点续传与国内镜像中转（SHA-256 校验不变），网络不稳也能装得上。

**备份占多少空间？**
zip 只压缩存档里真正变化的部分，一般一个世界一份快照几 MB 到几十 MB。自动快照默认每个世界留最近 24 份 + 最近 14 天每天保底 1 份（都能改），手动备份永不清理。

更多问题见 **[使用说明.md](使用说明.md)**。各版本改了什么见 **[CHANGELOG.md](CHANGELOG.md)**。

---

## 开发

```
main.py              入口：单实例锁、异常兜底、托盘
app/main_window.py   界面（单文件）
app/store.py         核心：扫描世界、打包、恢复、体检、清理、导出
app/workers.py       备份/恢复的后台线程
app/theme.py         配色与 QSS
app/icon_art.py      图标（纯 QPainter 画的等距草方块）
app/paths.py         存档目录探测
tests/               自检脚本
tools/               辅助脚本（生成图标、快捷方式、README 用的演示截图）
```

README 里的界面截图由 `tools/make_demo_shots.py` 生成：它现场造三个虚构世界（地图1/地图2/地图3）和一批快照，截图完就删掉，不会读也不会改任何真实存档。

自检脚本都在**临时目录里造假世界**跑，不碰真实存档：

```bat
.venv\Scripts\python.exe tests\e2e_check.py    :: 引擎层 19 项
.venv\Scripts\python.exe tests\bug_hunt.py     :: 边界层 33 项
.venv\Scripts\python.exe tests\gui_smoke.py    :: 界面层 16 项
.venv\Scripts\python.exe tests\icon_check.py   :: 图标结构
```

自己出安装包（改完代码想发给别人用）：

```bat
.venv\Scripts\python.exe tools\make_release.py
:: 一条命令出两个产物：
::   dist\方块云匣-<版本>-安装版.exe   Inno Setup 安装程序（需要装 Inno Setup 6）
::   MCVault-v<版本>-win64.zip          免安装绿色版
:: 版本号在 make_release.py 顶部的 VERSION 里改，iss 会跟着走
:: 传到 Release 时安装包改用 ASCII 名 MCVault-v<版本>-win64-setup.exe
:: （GitHub 接口会剥掉附件名里的中文，中文名会变成 -1.0.1-.exe 这种）
```

打包用的是 PyInstaller onedir 模式（`--windowed`）。`_assets` 里的小图标是运行时用 QPainter 画的，不随包分发，所以包里只有一个 `app_icon.ico`。安装程序脚本是 `tools/installer.iss`，默认 per-user 安装到 `%LOCALAPPDATA%\Programs`——程序要在自己旁边写配置，装进 `Program Files` 会丢配置。

### 发布 Release 的正文

正文**不要手写**，套模板生成：

```bat
.venv\Scripts\python.exe tools\make_release.py --notes-only
:: 产出 dist\RELEASE_BODY-v<版本>.md，复制到 Release 页面即可
```

模板在 `tools/release_body.md`，规则是：

- **「功能」「兼容」「说明」「已知限制」四段固定**，每个版本原样保留，不因为出了新版就把旧能力省掉——看 Release 的人应该是看一眼就知道这软件全部能干什么，而不是只看到这版改了什么
- 「怎么装」跟着版本变（第几版开始有安装包、包多大、链接名）
- 「本版改了什么」从 `CHANGELOG.md` 同版本那一节自动截取，所以 CHANGELOG 和 Release 页永远同一份说法
- 只有**功能真的增删**时才动模板里的固定段，改完记得同步 `CHANGELOG.md` 的历史结论

改代码前值得先读的两份文档：[项目交接.md](项目交接.md) 里有踩过的坑（网易客户端的目录名规则、`config` 身份文件、同名快照撞名等），[使用说明.md](使用说明.md) 是完整的用户手册。

---

## 许可

[MIT](LICENSE)。随意使用、修改、分发，包括商用，保留版权声明即可。

「Minecraft」「我的世界」是 Mojang / 网易的商标，本项目与它们没有隶属关系，也不包含任何游戏资源文件。
