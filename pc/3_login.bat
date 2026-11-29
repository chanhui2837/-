@echo off
chcp 65001 > nul
cd /d "%~dp0"
python pin_helper.py --login
pause
