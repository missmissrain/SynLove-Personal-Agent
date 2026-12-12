@echo off
rem 功能：通过统一启动器准备 Core，再由受管服务入口启动控制台并打开浏览器。
rem 参数：--no-browser 只准备服务；--desktop 通过公共进程管理器打开桌面窗口。
setlocal
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "ROOT=%~dp0.."
set "PYTHON=D:\py39\python.exe"
if exist "%ROOT%\.venv\Scripts\python.exe" set "PYTHON=%ROOT%\.venv\Scripts\python.exe"
if not exist "%PYTHON%" (
  echo [错误] 找不到 Python: %PYTHON%
  exit /b 1
)
pushd "%ROOT%"
"%PYTHON%" -X utf8 "%ROOT%\start_stack.py"
if errorlevel 1 (popd & exit /b 1)
"%PYTHON%" -X utf8 -c "from microServices.ServiceManager import ServiceManager; ServiceManager(r'%ROOT%').ensure_service('console')"
if errorlevel 1 (popd & exit /b 1)
if /i "%~1"=="--desktop" (
  "%PYTHON%" -X utf8 -c "from tools.consoleWatch import electron_running, start_console; electron_running() or start_console()"
  if errorlevel 1 (popd & exit /b 1)
  popd
  endlocal
  exit /b 0
)
if /i not "%~1"=="--no-browser" "%PYTHON%" -X utf8 -c "import webbrowser; from kernel.registry.ServiceCatalog import ServiceCatalog; webbrowser.open(ServiceCatalog(root=r'%ROOT%').get_service('console')['baseURL'])"
popd
endlocal
