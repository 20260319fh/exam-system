@echo off
chcp 65001 >nul
cd /d %~dp0

if "%MYSQL_PASSWORD%"=="" (
    set /p MYSQL_PASSWORD=请输入 MySQL 密码: 
)

echo 正在启动考试系统，请稍候...
python app.py
echo.
echo 程序已退出，按任意键关闭窗口
pause >nul
