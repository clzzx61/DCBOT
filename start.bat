@echo off
chcp 65001 >nul
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [错误] 找不到虚拟环境，请先执行：
    echo     python -m venv .venv
    echo     .venv\Scripts\pip install -i https://pypi.tuna.tsinghua.edu.cn/simple -r requirements.txt
    pause
    exit /b 1
)

if not exist ".env" (
    echo [错误] 找不到 .env，请先执行： copy .env.example .env  然后填写 DISCORD_TOKEN
    pause
    exit /b 1
)

echo ============================================
echo  Discord 社区助理 启动中...
echo  按 Ctrl+C 停止
echo ============================================
echo.

".venv\Scripts\python.exe" -m dcbot.main

echo.
echo [进程已退出] 退出码 %ERRORLEVEL%
pause
