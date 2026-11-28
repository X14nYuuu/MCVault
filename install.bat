@echo off
chcp 936 >nul
cd /d "%~dp0"
echo ============================================
echo   方块云匣 · 运行环境安装
echo ============================================
echo.

where python >nul 2>nul
if errorlevel 1 (
    echo [错误] 没找到 Python，请先安装 Python 3.9 以上版本并勾选 Add to PATH
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo [1/4] 创建虚拟环境...
    python -m venv .venv
)

echo [2/4] 更新 pip...
".venv\Scripts\python.exe" -m pip install --upgrade pip -i https://mirrors.aliyun.com/pypi/simple/ --quiet

echo [3/4] 安装界面库 PySide6（约 80MB，请耐心等待）...
".venv\Scripts\python.exe" -m pip install PySide6 pywin32 -i https://mirrors.aliyun.com/pypi/simple/ --timeout 300
if errorlevel 1 (
    echo.
    echo [错误] 依赖安装失败，请检查网络后重新运行本文件
    pause
    exit /b 1
)

echo [4/4] 生成快捷方式（生成后可以右键固定到任务栏）...
".venv\Scripts\python.exe" tools\make_shortcut.py

echo.
echo 安装完成！双击桌面或开始菜单里的「方块云匣 · MC 存档管家」即可使用。
pause
