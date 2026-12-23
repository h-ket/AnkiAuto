@echo off
rem Wrapper so the key script runs under the default Windows execution policy.
rem   ankiauto-key.cmd set
rem   ankiauto-key.cmd run build notes.pdf --profile stem
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\key.ps1" %*
exit /b %errorlevel%
