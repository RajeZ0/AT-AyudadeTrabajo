@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\pyinstaller.exe" (
    echo [INFO] Installing PyInstaller into .venv...
    ".venv\Scripts\python.exe" -m pip install pyinstaller
)

echo [INFO] Building standalone LiveEnglishAssist.exe...
".venv\Scripts\pyinstaller.exe" ^
    --noconfirm ^
    --clean ^
    --windowed ^
    --onefile ^
    --name "LiveEnglishAssist" ^
    --hidden-import "pyaudiowpatch" ^
    --hidden-import "pynput.keyboard._win32" ^
    --hidden-import "pynput.mouse._win32" ^
    --hidden-import "google.genai" ^
    --hidden-import "pypdf" ^
    main.py

if %ERRORLEVEL% NEQ 0 (
    echo [ERROR] PyInstaller build failed.
    pause
    exit /b 1
)

if exist ".env" (
    copy /Y ".env" "dist\.env" >nul
)
if exist ".env.example" (
    copy /Y ".env.example" "dist\.env.example" >nul
)

echo.
echo [OK] Build complete: dist\LiveEnglishAssist.exe
pause
endlocal
