@echo off
rem Called by tools\launch.vbs (not meant to be double-clicked).
rem 2026-12-08: a console python handed directly to wscript's Run has no valid stdout/stderr,
rem so the process exits silently. Redirect the output to temp\ui.log through cmd first, then
rem it starts normally. The cmd window is hidden by launch.vbs, and the WebView2 window is not
rem affected (verified).
rem ASCII only: cmd.exe reads batch files in the OEM code page (GBK on zh-CN Windows) and would
rem split UTF-8 comments into bogus commands.
cd /d "%~dp0.."
if not exist "temp" mkdir "temp"
set "PY=%~dp0..\.venv\Scripts\BugTavern.exe"
if not exist "%PY%" set "PY=%~dp0..\.venv\Scripts\pythonw.exe"
if not exist "%PY%" set "PY=%~dp0..\.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" "main.py" ui > "temp\ui.log" 2>&1
