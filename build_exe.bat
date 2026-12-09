@echo off
cd /d "%~dp0"
echo Building standalone AlienSync.exe...
python -m PyInstaller --noconfirm --clean --onefile --windowed --name AlienSync ^
  --exclude-module cv2 ^
  --exclude-module PIL ^
  --exclude-module matplotlib ^
  --exclude-module scipy ^
  --exclude-module pandas ^
  --exclude-module pytest ^
  aliensync.py
if errorlevel 1 (
    echo Build failed!
    pause
    exit /b 1
)
echo.
echo Built standalone executable: dist\AlienSync.exe
