@echo off
rem ECO2_Python one-click launcher (ASCII only so Korean folder names and any code page work).
rem Finds Python 3.10+ ("py -3" first, then "python") and opens the Korean window (start.py).
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "PYEXE="
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1 && set "PYEXE=py -3"
if not defined PYEXE python -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1 && set "PYEXE=python"
if not defined PYEXE goto nopython
%PYEXE% "%~dp0start.py" %*
set "RC=%errorlevel%"
if not "%RC%"=="0" pause
exit /b %RC%

:nopython
echo.
echo  [ECO2_Python] Python 3.10 or newer was not found.
echo  1. Install Python 3.10+ from https://www.python.org/downloads/
echo  2. During setup, check "Add python.exe to PATH".
echo  3. Double-click start.cmd again.
echo.
pause
exit /b 1
