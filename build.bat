@echo off
REM Build a one-file, windowed ScreenTutor.exe with PyInstaller.
pyinstaller --onefile --windowed --name ScreenTutor --clean main.py
