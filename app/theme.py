"""方块云匣 - 配色与样式表

两套主题：深色（默认，原来的观感）和浅色。
切换时不能换掉 `P` 这个对象本身 —— 各模块是用 `from .theme import P` 拿的引用，
只有就地改字段，已经拿到引用的地方才看得到新颜色。
"""
from __future__ import annotations

from dataclasses import dataclass, fields


@dataclass(frozen=True)
class Palette:
    # 底板
    bg: str = "#0D1117"
    bg2: str = "#111823"
    card: str = "#161E28"
    card_hover: str = "#1C2632"
    card_sel: str = "#1B2A22"
    line: str = "#243040"
    # 文字
    text: str = "#E9F0F8"
    text_dim: str = "#8FA2B7"
    text_faint: str = "#5B6B7E"
    # 语义色
    accent: str = "#4ADE80"
    accent_dark: str = "#22A55B"
    accent_soft: str = "#16301F"
    blue: str = "#60A5FA"
    blue_soft: str = "#152438"
    amber: str = "#FBBF24"
    amber_soft: str = "#2C2413"
    purple: str = "#A78BFA"
    purple_soft: str = "#221D33"
    red: str = "#F87171"
    red_soft: str = "#2E1A1A"

    # ---- 派生色：QSS 与内联样式里那些需要单独一档的颜色 ----
    # 深色主题下这些值就是原先写死在样式表里的那几串，所以观感与旧版一致
    on_accent: str = "#07130C"        # 主按钮 / logo 上的字色
    on_amber: str = "#231A05"         # 琥珀色圆标上的字色
    accent_hover: str = "#5CEA8E"
    accent_dis_bg: str = "#1E3A28"    # 主按钮禁用态
    accent_dis_fg: str = "#4C6B57"
    accent_soft_line: str = "#1E4A33"  # 选中态描边
    chip_bg: str = "#1A2029"          # 类型小标签 / 灰态徽标底
    hover_line: str = "#33445B"
    sunken: str = "#0F151D"           # 按钮按下时的凹陷底
    disabled_bg: str = "#131A23"
    disabled_line: str = "#1C2531"
    red_line: str = "#5A2A2A"
    amber_line: str = "#5A4420"       # 琥珀色提示框的描边
    banner_line: str = "#4A3C18"      # 顶部提示条的下边框
    snap_hover_bg: str = "#141C27"
    scroll: str = "#2A3646"
    scroll_hover: str = "#3A4A5E"


DARK = Palette()

# 浅色不是简单地把深色反相：纯白底 + 纯黑字看久了刺眼，
# 所以底用带一点蓝的灰，字用近黑；绿色加深到 #15803D，
# 是为了白字压在绿底上时对比度够（4.6:1），亮绿配白字会糊成一片。
LIGHT = Palette(
    bg="#F4F6F9",
    bg2="#FFFFFF",
    card="#FFFFFF",
    card_hover="#F1F5FA",
    card_sel="#E9F7EF",
    line="#E0E6EE",
    text="#1C2531",
    text_dim="#556376",
    text_faint="#7A8798",
    accent="#15803D",
    accent_dark="#166534",
    accent_soft="#E6F6EC",
    blue="#2563EB",
    blue_soft="#E8EFFE",
    amber="#B45309",
    amber_soft="#FDF3DC",
    purple="#7C3AED",
    purple_soft="#F1EBFE",
    red="#DC2626",
    red_soft="#FDECEC",
    on_accent="#FFFFFF",
    on_amber="#FFFFFF",
    accent_hover="#16A34A",
    accent_dis_bg="#DDEDE3",
    accent_dis_fg="#93AFA0",
    accent_soft_line="#B9E6CC",
    chip_bg="#EEF2F7",
    hover_line="#C8D3E2",
    sunken="#EAEFF6",
    disabled_bg="#F3F6FA",
    disabled_line="#E5EAF1",
    red_line="#F2C9C9",
    amber_line="#EFD9A8",
    banner_line="#EADFC0",
    snap_hover_bg="#F8FBFF",
    scroll="#C9D3E0",
    scroll_hover="#AFBCCD",
)

THEMES: dict[str, Palette] = {"dark": DARK, "light": LIGHT}
DEFAULT_THEME = "dark"


class _Current:
    """跟随主题变化的调色板单例（字段名与 Palette 一一对应）。"""

    def __init__(self, pal: Palette):
        self._name = DEFAULT_THEME
        self.load(pal, DEFAULT_THEME)

    def load(self, pal: Palette, name: str) -> None:
        for f in fields(Palette):
            setattr(self, f.name, getattr(pal, f.name))
        self._name = name

    @property
    def name(self) -> str:
        return self._name


P = _Current(DARK)


def set_theme(name: str) -> str:
    """切换全局调色板，返回真正生效的主题名。未知名字退回深色，不抛异常。"""
    key = (name or "").strip().lower()
    if key not in THEMES:
        key = DEFAULT_THEME
    P.load(THEMES[key], key)
    return key


def current_theme() -> str:
    return P.name


# 步进框（QSpinBox）尺寸：上下按钮必须用**像素**高度，不能用 50%。
# Qt 的样式表不认百分比，`height: 50%` 会被解析成 50px，两个按钮就会互相
# 重叠错位——结果是上下箭头挤在一起、而且点哪个都往上加。
SPIN_H = 34               # 整个步进框高度，必须恰好 = 2 * SPIN_BTN_H
SPIN_BTN_H = 17           # 上/下按钮各自的高度
SPIN_BTN_W = 23           # 上/下按钮宽度
SPIN_ARROW = 10           # 箭头图片显示尺寸


def build_qss(p=None, assets: dict | None = None) -> str:
    p = p or P
    a = assets or {}
    check = a.get("check", "")
    dash = a.get("dash", "")
    up = a.get("up", "")
    down = a.get("down", "")
    chev = a.get("chevron", "")
    img_check = f'image: url("{check}");' if check else ""
    img_dash = f'image: url("{dash}");' if dash else ""
    img_up = f'image: url("{up}");' if up else ""
    img_down = f'image: url("{down}");' if down else ""
    img_chev = f'image: url("{chev}");' if chev else ""
    return f"""
* {{
    font-family: "Microsoft YaHei UI", "Segoe UI Symbol", "Segoe UI Emoji",
                 "Microsoft YaHei", "PingFang SC", sans-serif;
    outline: none;
}}
QWidget {{
    color: {p.text};
    background: transparent;
    font-size: 13px;
}}
QMainWindow, QDialog {{ background: {p.bg}; }}

/* ---------- 顶栏 ---------- */
QFrame#Header {{
    background: {p.bg2};
    border-bottom: 1px solid {p.line};
}}
QLabel#BrandTitle {{ font-size: 19px; font-weight: 700; letter-spacing: 0.5px; }}
QLabel#BrandSub   {{ font-size: 11px; color: {p.text_faint}; }}

/* ---------- 卡片 ---------- */
QFrame#Card {{
    background: {p.card};
    border: 1px solid {p.line};
    border-radius: 14px;
}}
QFrame#Banner {{
    background: {p.amber_soft};
    border-bottom: 1px solid {p.banner_line};
}}
QLabel#SectionTitle {{ font-size: 12px; color: {p.text_dim}; font-weight: 600; }}
QLabel#WorldName {{ font-size: 21px; font-weight: 700; }}
QLabel#MetaLine  {{ font-size: 11px; color: {p.text_dim}; }}
QLabel#Dim       {{ color: {p.text_dim}; }}
QLabel#Faint     {{ color: {p.text_faint}; font-size: 11px; }}

/* ---------- 世界行 ---------- */
QFrame#WorldRow {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 10px;
}}
QFrame#WorldRow:hover {{ background: {p.card_hover}; }}
QFrame#WorldRow[selected="true"] {{
    background: {p.card_sel};
    border: 1px solid {p.accent_dark};
}}
QLabel#WorldRowName {{ font-size: 13px; font-weight: 600; }}
QLabel#WorldRowMeta {{ font-size: 11px; color: {p.text_faint}; }}
QLabel#LibArrow {{ color: {p.text_faint}; font-size: 11px; }}

/* 备份库里的单条快照行：复用世界行的观感 */
QFrame#SnapRow {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 10px;
}}
QFrame#SnapRow:hover {{ background: {p.card_hover}; }}
QFrame#SnapRow[selected="true"] {{
    background: {p.card_sel};
    border: 1px solid {p.accent_dark};
}}
QLabel#SnapRowName {{ font-size: 13px; font-weight: 600; }}
QLabel#SnapRowMeta {{ font-size: 11px; color: {p.text_faint}; }}
QPushButton#RowDel {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 7px;
    padding: 3px 9px;
    font-size: 11px;
    color: {p.text_faint};
}}
QPushButton#RowDel:hover {{
    color: {p.red};
    background: {p.red_soft};
    border-color: {p.red_line};
}}

/* ---------- 快照卡片 ---------- */
QFrame#SnapCard {{
    background: {p.bg2};
    border: 1px solid {p.line};
    border-radius: 12px;
}}
QFrame#SnapCard:hover {{ border: 1px solid {p.hover_line}; background: {p.snap_hover_bg}; }}
QLabel#SnapTime {{ font-size: 13px; font-weight: 600; }}
QLabel#SnapMeta {{ font-size: 11px; color: {p.text_faint}; }}
QLabel#SnapNote {{ font-size: 11px; color: {p.text_dim}; }}
QLabel#KindChip {{
    font-size: 10px; font-weight: 600; padding: 2px 8px;
    border-radius: 8px;
}}

/* ---------- 按钮 ---------- */
QPushButton {{
    background: {p.card};
    border: 1px solid {p.line};
    border-radius: 9px;
    padding: 7px 14px;
    color: {p.text};
    font-size: 12px;
}}
QPushButton:hover {{ background: {p.card_hover}; border-color: {p.hover_line}; }}
QPushButton:pressed {{ background: {p.sunken}; }}
QPushButton:disabled {{ color: {p.text_faint}; border-color: {p.disabled_line}; background: {p.disabled_bg}; }}

QPushButton#Primary {{
    background: {p.accent}; border: 1px solid {p.accent};
    color: {p.on_accent}; font-weight: 700;
}}
QPushButton#Primary:hover {{ background: {p.accent_hover}; border-color: {p.accent_hover}; }}
QPushButton#Primary:pressed {{ background: {p.accent_dark}; }}
QPushButton#Primary:disabled {{ background: {p.accent_dis_bg}; border-color: {p.accent_dis_bg}; color: {p.accent_dis_fg}; }}

QPushButton#Ghost {{
    background: transparent; border: 1px solid transparent; color: {p.text_dim};
    padding: 5px 9px;
}}
QPushButton#Ghost:hover {{ color: {p.text}; background: {p.card_hover}; }}

QPushButton#Danger {{ color: {p.red}; }}
QPushButton#Danger:hover {{ background: {p.red_soft}; border-color: {p.red_line}; }}

QPushButton#Tiny {{
    padding: 4px 10px; font-size: 11px; border-radius: 8px;
}}

/* 存档库 / 备份库 切换 */
QPushButton#Seg {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 7px;
    padding: 3px 10px;
    font-size: 12px;
    font-weight: 500;
    color: {p.text_dim};
}}
QPushButton#Seg:hover {{ background: {p.card_hover}; color: {p.text}; }}
QPushButton#Seg:checked {{
    background: {p.accent_soft};
    color: {p.accent};
    border-color: {p.accent_soft_line};
}}

/* ---------- 输入控件 ---------- */
QLineEdit, QSpinBox, QComboBox, QPlainTextEdit, QTextEdit {{
    background: {p.bg};
    border: 1px solid {p.line};
    border-radius: 8px;
    padding: 6px 10px;
    color: {p.text};
    selection-background-color: {p.accent_dark};
}}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus,
QPlainTextEdit:focus, QTextEdit:focus {{ border-color: {p.accent_dark}; }}

QSpinBox {{ padding-right: {SPIN_BTN_W + 3}px; }}
QSpinBox::up-button {{
    subcontrol-origin: border; subcontrol-position: top right;
    width: {SPIN_BTN_W}px; height: {SPIN_BTN_H}px;
    background: transparent; border: none;
    border-left: 1px solid {p.line};
    border-bottom: 1px solid {p.line};
    border-top-right-radius: 8px;
}}
QSpinBox::down-button {{
    subcontrol-origin: border; subcontrol-position: bottom right;
    width: {SPIN_BTN_W}px; height: {SPIN_BTN_H}px;
    background: transparent; border: none;
    border-left: 1px solid {p.line}; border-bottom-right-radius: 8px;
}}
QSpinBox::up-button:hover, QSpinBox::down-button:hover {{ background: {p.card_hover}; }}
QSpinBox::up-arrow {{ {img_up} width: {SPIN_ARROW}px; height: {SPIN_ARROW}px; }}
QSpinBox::down-arrow {{ {img_down} width: {SPIN_ARROW}px; height: {SPIN_ARROW}px; }}

QComboBox {{ padding-right: 26px; }}
QComboBox::drop-down {{
    subcontrol-origin: padding; subcontrol-position: center right;
    width: 24px; border: none; background: transparent;
}}
QComboBox::down-arrow {{ {img_chev} width: 12px; height: 12px; }}
QComboBox QAbstractItemView {{
    background: {p.card}; border: 1px solid {p.line}; border-radius: 8px;
    selection-background-color: {p.card_hover}; color: {p.text}; padding: 4px;
    outline: none;
}}

QCheckBox {{ spacing: 8px; }}
QCheckBox::indicator {{
    width: 16px; height: 16px; border-radius: 5px;
    border: 1px solid {p.line}; background: {p.bg};
}}
QCheckBox::indicator:hover {{ border-color: {p.accent_dark}; }}
QCheckBox::indicator:checked {{
    background: {p.accent}; border-color: {p.accent}; {img_check}
}}
/* 半选（比如一个世界里只勾了其中几份）：浅绿底 + 一道横杠，和「全选」区分开 */
QCheckBox::indicator:indeterminate {{
    background: {p.accent_soft}; border: 1px solid {p.accent}; {img_dash}
}}

/* ---------- 滚动条 ---------- */
QScrollArea {{ border: none; background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{
    background: {p.scroll}; border-radius: 5px; min-height: 32px;
}}
QScrollBar::handle:vertical:hover {{ background: {p.scroll_hover}; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{
    background: none; border: none; height: 0;
}}

/* ---------- 进度条 ---------- */
QProgressBar {{
    background: {p.disabled_bg}; border: none; border-radius: 4px;
    height: 6px; text-align: center; color: transparent;
}}
QProgressBar::chunk {{ background: {p.accent}; border-radius: 4px; }}

/* ---------- 状态栏 ---------- */
QFrame#StatusBar {{
    background: {p.bg2}; border-top: 1px solid {p.line};
}}
QLabel#StatusText {{ font-size: 11px; color: {p.text_dim}; }}

QToolTip {{
    background: {p.card}; color: {p.text};
    border: 1px solid {p.line}; padding: 5px 8px; border-radius: 6px;
}}

QMenu {{
    background: {p.card}; border: 1px solid {p.line};
    border-radius: 10px; padding: 6px;
}}
QMenu::item {{ padding: 7px 22px 7px 14px; border-radius: 6px; font-size: 12px; }}
QMenu::item:selected {{ background: {p.card_hover}; }}
QMenu::separator {{ height: 1px; background: {p.line}; margin: 5px 8px; }}

QMessageBox {{ background: {p.bg2}; }}
QMessageBox QLabel {{ font-size: 13px; }}
"""
