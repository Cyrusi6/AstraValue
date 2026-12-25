@echo off
rem Opens the local report page. Closing this window stops it.
title AstraReport
cd /d "%~dp0"
python -m astrareport.web
if errorlevel 1 pause
