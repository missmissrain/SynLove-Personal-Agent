@echo off
rem 新闻摘要手动入口：带上 PYTHONUTF8=1（本机 site-packages 有非 GBK 的 .pth，不带会崩），
rem 前台运行，命令转给新闻插件服务；传参支持 --dry-run 与 --limit。
setlocal
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
if not defined PYTHON set "PYTHON=python"
if not exist "%PYTHON%" set "PYTHON=python"
set "PYTHONPATH=%~dp0..;%PYTHONPATH%"
"%PYTHON%" -X utf8 -m microServices.ServiceCli digest %*
echo.
echo 退出码 %ERRORLEVEL%
pause
endlocal
