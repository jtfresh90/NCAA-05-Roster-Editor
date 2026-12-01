@echo off
cd /d "%~dp0"
python NCAA05-Mod-Studio.py %*
if errorlevel 1 pause
