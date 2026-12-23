@echo off
rem Run ankiauto from this folder without installing anything.
rem Usage: ankiauto.cmd build notes.pdf --profile stem
rem No parenthesised blocks here: they break on arguments like "a+(b).pdf".
setlocal
rem Both CLI and GUI use the project directory as their working/data root.
cd /d "%~dp0"
set "PYTHONPATH=%~dp0src;%PYTHONPATH%"
where py >nul 2>nul
if errorlevel 1 goto use_python
py -3 -m ankiauto %*
exit /b %errorlevel%
:use_python
python -m ankiauto %*
exit /b %errorlevel%
