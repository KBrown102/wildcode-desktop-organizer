@echo off
chcp 936 >nul
setlocal
cd /d "%~dp0"

set "RUNNER="
py -3.12 -c "import PySide6" >nul 2>nul && set "RUNNER=pyw -3.12"
if not defined RUNNER py -3 -c "import PySide6" >nul 2>nul && set "RUNNER=pyw -3"
if not defined RUNNER python -c "import PySide6" >nul 2>nul && set "RUNNER=pythonw"
if not defined RUNNER goto nodeps

start "" %RUNNER% "%~dp0main.py"
exit /b 0

:nodeps
echo 没找到装了 PySide6 的 Python。
echo 请先在命令行运行：
echo     py -3.12 -m pip install -r requirements.txt
pause
exit /b 1
