@echo off
rem 计划任务专用入口：与 runDigest.cmd 相同，但**不 pause**（前台会卡住计划任务）。
rem 旧任务迁移期使用同一个插件入口；迁移检查会识别并停用此计划任务。
setlocal
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "ROOT=%~dp0.."
if not defined PYTHON if exist "%ROOT%\.venv\Scripts\python.exe" set "PYTHON=%ROOT%\.venv\Scripts\python.exe"
if defined PYTHON if not exist "%PYTHON%" if exist "%ROOT%\.venv\Scripts\python.exe" set "PYTHON=%ROOT%\.venv\Scripts\python.exe"
if not defined PYTHON set "PYTHON=python"
set "PYTHONPATH=%ROOT%;%PYTHONPATH%"
"%PYTHON%" -X utf8 -m microServices.ServiceCli digest %*
endlocal
