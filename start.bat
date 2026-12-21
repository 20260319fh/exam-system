@echo off
chcp 65001 >nul
cd /d "%~dp0"

if "%MYSQL_PASSWORD%"=="" (
    for /f "delims=" %%p in ('powershell -NoProfile -Command "$s = Read-Host '请输入 MySQL root 密码' -AsSecureString; $c = New-Object System.Net.NetworkCredential('', $s); $c.Password"') do set "MYSQL_PASSWORD=%%p"
)

echo 正在启动在线考试系统 http://127.0.0.1:5002
start "" cmd /c "timeout /t 3 >nul && start http://127.0.0.1:5002"
python app.py
pause
