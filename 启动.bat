@echo off
chcp 936 >nul
cd /d "%~dp0"

if not exist ".venv\Scripts\pythonw.exe" (
    echo [错误] 还没安装运行环境，请先双击 install.bat
    pause
    exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" "main.py"
exit /b 0
