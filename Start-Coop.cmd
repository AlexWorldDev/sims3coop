@echo off
cd /d "%~dp0"
python -m sims3coop launcher
if errorlevel 1 pause
