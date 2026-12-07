@echo off
chcp 65001 >nul
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
cd /d "%~dp0.."
rem 只向主动服务提交一次登记任务；日志和错误码由Python入口负责，不重放未知结果。
".venv\Scripts\python.exe" tools\RunBackgroundTask.py --task skills
exit /b %errorlevel%
