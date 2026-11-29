@echo off
chcp 65001 > nul
cd /d "%~dp0"
title Changyeol Cube - Pin Helper\r\npython pin_helper.py
pause
