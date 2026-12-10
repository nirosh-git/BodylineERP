@echo off
echo ============================================================
echo   Bodyline ERP - Windows Reparatur
echo ============================================================
echo.

echo [1/3] Entferne inkompatibles passlib...
pip uninstall passlib -y 2>nul

echo [2/3] Installiere korrekte Abhaengigkeiten...
pip install -r requirements-desktop.txt

echo [3/3] Setze Passwoerter zurueck...
python reset_passwords.py

echo.
echo ============================================================
echo   REPARATUR ABGESCHLOSSEN
echo   Starte die App jetzt mit:
echo     python bodyline_desktop.py
echo ============================================================
pause
