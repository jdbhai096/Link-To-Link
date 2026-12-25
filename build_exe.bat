@echo off
cd /d %~dp0
python -m pip install pyinstaller
python -m PyInstaller --onefile --windowed --name Link2Link --icon icon.ico --version-file version_info.txt link2link.py
echo Done! EXE is in dist\Link2Link.exe
pause
