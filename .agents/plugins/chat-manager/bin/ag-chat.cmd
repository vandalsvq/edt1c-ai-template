@echo off
setlocal
python3 --version >nul 2>nul
if not errorlevel 1 goto run_python3
py -3 --version >nul 2>nul
if not errorlevel 1 goto run_py
python --version >nul 2>nul
if not errorlevel 1 goto run_python
echo ag-chat: Python 3 not found in PATH (tried python3, py -3, python) 1>&2
exit /b 1

:run_python3
python3 "%~dp0ag-chat.py" %*
exit /b %ERRORLEVEL%

:run_py
py -3 "%~dp0ag-chat.py" %*
exit /b %ERRORLEVEL%

:run_python
python "%~dp0ag-chat.py" %*
exit /b %ERRORLEVEL%
