@echo off
chcp 65001 > nul
cd /d "%~dp0"
python -m pip install -r requirements.txt\r\npython -m playwright install chromium\r\necho.\r\necho Done! Next: 2_make_token.bat
pause
