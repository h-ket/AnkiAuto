@echo off
rem Launch the local web GUI with the DPAPI-stored API key injected.
rem Usage: ankiauto-gui.cmd [--port 8765] [--no-browser]
setlocal
cd /d "%~dp0"
call "%~dp0ankiauto-key.cmd" run web %*
exit /b %errorlevel%
