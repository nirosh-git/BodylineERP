@echo off
title Bodyline ERP - Fitnesszentrum Management
echo.
echo   ____            _       _ _
echo  ^|  _ \          ^| ^|     ^| (_)
echo  ^| ^|_) ^| ___   __^| ^|_   _^| ^|_ _ __   ___
echo  ^|  _ ^< / _ \ / _` ^| ^| ^| ^| ^| ^| '_ \ / _ \
echo  ^| ^|_) ^| (_) ^| (_^| ^| ^|_^| ^| ^| ^| ^| ^|  __/
echo  ^|____/ \___/ \__,_^|\__, ^|_^|_^|_^| ^|_^|\___^|
echo                      __/ ^|
echo                     ^|___/  ERP System
echo.
echo  Starte Bodyline ERP Desktop...
echo  (Dieses Fenster NICHT schliessen!)
echo.

python bodyline_desktop.py

if errorlevel 1 (
    echo.
    echo FEHLER beim Starten. Bitte Python installieren:
    echo   https://www.python.org/downloads/
    echo   pip install -r requirements.txt
    pause
)
