@echo off
setlocal
taskkill /F /IM ScreenTutor.exe >nul 2>&1

pyinstaller --onefile --windowed --name ScreenTutor --clean ^
  --exclude-module PyQt6.QtWebEngine ^
  --exclude-module PyQt6.QtWebEngineCore ^
  --exclude-module PyQt6.QtWebEngineWidgets ^
  --exclude-module PyQt6.QtMultimedia ^
  --exclude-module PyQt6.QtMultimediaWidgets ^
  --exclude-module PyQt6.QtQml ^
  --exclude-module PyQt6.QtQuick ^
  --exclude-module PyQt6.QtQuickWidgets ^
  --exclude-module PyQt6.Qt3DCore ^
  --exclude-module PyQt6.Qt3DRender ^
  --exclude-module PyQt6.QtBluetooth ^
  --exclude-module PyQt6.QtNfc ^
  --exclude-module PyQt6.QtPositioning ^
  --exclude-module PyQt6.QtSensors ^
  --exclude-module PyQt6.QtSql ^
  --exclude-module PyQt6.QtTest ^
  --exclude-module PyQt6.QtDesigner ^
  --exclude-module PyQt6.QtPdf ^
  --exclude-module tkinter ^
  main.py

echo.
echo Built dist\ScreenTutor.exe successfully.
endlocal
