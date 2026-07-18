@echo off
cd /d "%~dp0"
start "通道机器人" cmd /k python channel_bot.py
start "财务机器人" cmd /k python finance_bot.py
start "网页后台" cmd /k python admin_web.py
