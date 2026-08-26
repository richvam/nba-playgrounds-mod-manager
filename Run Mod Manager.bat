@echo off
title NBA Playgrounds Mod Manager
cd /d "%~dp0"

where python >nul 2>&1
if errorlevel 1 (
    echo Python was not found on this PC.
    echo Install Python 3.10 or newer from https://www.python.org/downloads/
    echo and tick "Add python.exe to PATH" during setup.
    echo.
    pause
    exit /b 1
)

python -c "import PIL, numpy, texture2ddecoder, soundfile" >nul 2>&1
if errorlevel 1 (
    echo Installing required packages, this only happens once...
    python -m pip install --quiet --disable-pip-version-check -r requirements.txt
    if errorlevel 1 (
        echo.
        echo Package installation failed. Try running:
        echo     python -m pip install -r requirements.txt
        echo.
        pause
        exit /b 1
    )
)

python app.py
if errorlevel 1 pause
