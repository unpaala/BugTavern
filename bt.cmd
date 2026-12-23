@echo off
setlocal
rem BugTavern #28: long-running processes use the renamed interpreter, so Task Manager shows
rem   "BugTavern" instead of "python".
rem   ui = desktop window. Both the window shell and the backend service it starts run as
rem   BugTavern.exe, a renamed copy of pythonw.exe.
rem ASCII only (same as tools\launch.vbs): cmd.exe reads batch files in the OEM code page
rem (GBK on zh-CN Windows) and would split UTF-8 comments into bogus commands.
set "PY=%~dp0.venv\Scripts\python.exe"
if /i "%~1"=="ui" (
    if exist "%~dp0.venv\Scripts\BugTavern.exe" set "PY=%~dp0.venv\Scripts\BugTavern.exe"
)
if not exist "%PY%" set "PY=python"
"%PY%" "%~dp0main.py" %*
