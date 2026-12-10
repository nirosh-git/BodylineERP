@echo off
title Bodyline ERP - Fitnesszentrum Management
cd /d "%~dp0"
echo.
echo  Bodyline ERP startet als Browser-App ...
echo  (Dieses Fenster offen lassen. Beenden mit Ctrl+C)
echo.

if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" run_server.py --open
) else (
    python run_server.py --open
)

if errorlevel 1 (
    echo.
    echo FEHLER beim Starten. Abhaengigkeiten installieren mit:
    echo   pip install -r requirements.txt
    pause
)
