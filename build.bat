@echo off
REM 一键打包脚本：安装依赖 + 用 PyInstaller 打包成单文件 exe
REM 双击运行，或在命令行执行 build.bat

set PYEXE=.venv\Scripts\python.exe
set PYINSTALLER=.venv\Scripts\pyinstaller.exe

echo [1/2] 安装 / 升级打包依赖（pyinstaller、customtkinter、darkdetect）...
"%PYEXE%" -m pip install --upgrade pyinstaller customtkinter darkdetect
if errorlevel 1 (
    echo ❌ 依赖安装失败，请检查网络或 venv 路径。
    pause
    exit /b 1
)

echo.
echo [2/2] 开始打包（--onefile --windowed，单文件，无控制台黑框）...
"%PYINSTALLER%" --noconfirm --onefile --windowed --name 工单群聊抓取 --collect-all customtkinter --collect-all darkdetect app.py
if errorlevel 1 (
    echo ❌ 打包失败。可尝试把下方命令中的 --onefile 改为 --onedir 再试。
    pause
    exit /b 1
)

echo.
echo ✅ 打包完成！exe 位于：D:\wangluo_ticket\dist\工单群聊抓取.exe
pause
