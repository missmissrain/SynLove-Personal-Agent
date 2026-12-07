@echo off
rem 功能：欣爱全能力自检入口；参数原样传给 VerifyCapabilities.py（如 --deep）。
cd /d "%~dp0.."
".venv\Scripts\python.exe" -X utf8 tools\VerifyCapabilities.py %* >> runtime\verification\verify-run.log 2>&1
