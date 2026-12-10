@echo off
echo ============================================================
echo   Bodyline ERP - Windows Desktop Build
echo ============================================================
echo.

REM Python-Version pruefen
python --version 2>nul
if errorlevel 1 (
    echo FEHLER: Python ist nicht installiert!
    echo Bitte Python 3.12+ von python.org installieren.
    echo Bei der Installation "Add Python to PATH" aktivieren!
    pause
    exit /b 1
)

echo [1/4] Virtuelle Umgebung erstellen...
if not exist "venv" (
    python -m venv venv
)

echo [2/4] Abhaengigkeiten installieren...
call venv\Scripts\activate.bat
pip install -r requirements-desktop.txt --quiet

echo [3/4] EXE erstellen mit PyInstaller...
pyinstaller bodyline.spec --noconfirm

echo [4/4] Benutzerdaten kopieren...
if not exist "dist\BodylineERP\data" mkdir dist\BodylineERP\data
if not exist "dist\BodylineERP\uploads\photos" mkdir dist\BodylineERP\uploads\photos
if not exist "dist\BodylineERP\uploads\documents" mkdir dist\BodylineERP\uploads\documents
if not exist "dist\BodylineERP\backups" mkdir dist\BodylineERP\backups

REM Datenbanken kopieren
copy /Y data\stammdaten.db dist\BodylineERP\data\ 2>nul
copy /Y data\vertraege.db dist\BodylineERP\data\ 2>nul
copy /Y data\finanzen.db dist\BodylineERP\data\ 2>nul
copy /Y data\checkin.db dist\BodylineERP\data\ 2>nul
copy /Y data\artikel.db dist\BodylineERP\data\ 2>nul

REM Fotos kopieren
copy /Y uploads\photos\*.jpg dist\BodylineERP\uploads\photos\ 2>nul

echo.
echo ============================================================
echo   BUILD ERFOLGREICH!
echo ============================================================
echo.
echo   Die Applikation befindet sich in:
echo     dist\BodylineERP\BodylineERP.exe
echo.
echo   Diesen ganzen Ordner "dist\BodylineERP" auf den
echo   Windows 11 PC kopieren und BodylineERP.exe starten!
echo.
echo   Standard-Login:
echo     Admin:   admin / admin123
echo     Empfang: empfang / empfang123
echo ============================================================
pause
