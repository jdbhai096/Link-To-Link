@echo off
cd /d %~dp0
python link2link.py || (echo. & echo Python not found. Install from python.org and tick "Add python.exe to PATH". & pause)
