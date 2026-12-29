@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion

set "TOOLS_DIR=%~dp0"
set "ROOT_DIR=%TOOLS_DIR%.."
set "PY_EXE=%ROOT_DIR%\.venv\Scripts\python.exe"
if not exist "%PY_EXE%" set "PY_EXE=python"

set "SRC_DIR=%~1"
if "%SRC_DIR%"=="" (
    echo [*] Searching removable drives for Sony A7R3 SD card ^(PRIVATE\M4ROOT\CLIP + GYRO^)...
    for %%D in (D E F G H I J K L M N O P Q R S T U V W X Y Z) do (
        if exist "%%D:\GYRO\" if exist "%%D:\PRIVATE\M4ROOT\CLIP\" (
            set "SRC_DIR=%%D:\"
            goto :found_sd
        )
    )
)

:found_sd
if "%SRC_DIR%"=="" (
    echo [!] No Sony SD card with GYRO + PRIVATE\M4ROOT\CLIP detected.
    echo     Tip: Insert your SD card or drag-and-drop any folder containing MP4 + AGYR/GCSV onto this .bat file.
    pause
    exit /b 1
)

echo [+] Source: "%SRC_DIR%"
echo [*] Running Gyroflow v2.0 auto-sync ^(dynamic zoom + auto IBIS Hall compensation^)...
"%PY_EXE%" "%TOOLS_DIR%batch_gyroflow.py" "%SRC_DIR%" --sync --auto-hall --overwrite
set "RC=%ERRORLEVEL%"

if "%RC%"=="0" (
    echo.
    echo [+] Done! Synced .gyroflow projects are in "%SRC_DIR%\GYRO_V2_OUT"
    echo     You can open them directly in Gyroflow or DaVinci Resolve / Premiere Pro Gyroflow plugins.
    if exist "%SRC_DIR%\GYRO_V2_OUT" explorer "%SRC_DIR%\GYRO_V2_OUT"
) else (
    echo [!] Batch finished with error code %RC%.
)
pause
exit /b %RC%
