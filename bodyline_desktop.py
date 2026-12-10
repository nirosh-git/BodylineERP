"""
Bodyline ERP – Native Desktop-Applikation
==========================================
Startet den FastAPI-Server intern und öffnet ein natives Fenster
mit eingebettetem WebView (kein Browser nötig).

Für Windows 11 – wird via PyInstaller zu einer .exe gebündelt.
"""
import sys
import os
import threading
import time
import socket
import webbrowser

# ─── Pfade korrekt setzen (für PyInstaller) ───
if getattr(sys, 'frozen', False):
    # Im PyInstaller-Bundle
    APP_DIR = sys._MEIPASS
    # Benutzerdaten neben der .exe speichern
    USER_DIR = os.path.dirname(sys.executable)
else:
    # Entwicklungsmodus
    APP_DIR = os.path.dirname(os.path.abspath(__file__))
    USER_DIR = APP_DIR

# Working directory setzen
os.chdir(APP_DIR)

# Daten-Verzeichnisse
DATA_DIR = os.path.join(USER_DIR, "data")
UPLOADS_DIR = os.path.join(USER_DIR, "uploads")
BACKUPS_DIR = os.path.join(USER_DIR, "backups")

os.makedirs(DATA_DIR, exist_ok=True)
os.makedirs(os.path.join(UPLOADS_DIR, "photos"), exist_ok=True)
os.makedirs(os.path.join(UPLOADS_DIR, "documents"), exist_ok=True)
os.makedirs(BACKUPS_DIR, exist_ok=True)

# Environment-Variablen setzen BEVOR app importiert wird
os.environ["BODYLINE_DATA_DIR"] = DATA_DIR
os.environ["BODYLINE_UPLOADS_DIR"] = UPLOADS_DIR
os.environ["BODYLINE_BACKUPS_DIR"] = BACKUPS_DIR
os.environ["BODYLINE_APP_DIR"] = APP_DIR


def find_free_port():
    """Findet einen freien TCP-Port."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


def start_server(port):
    """Startet den FastAPI-Server in einem Thread."""
    import uvicorn
    from app.main import app
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


def wait_for_server(port, timeout=15):
    """Wartet bis der Server bereit ist."""
    start = time.time()
    while time.time() - start < timeout:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                return True
        except (ConnectionRefusedError, OSError):
            time.sleep(0.2)
    return False


def main():
    port = find_free_port()
    url = f"http://127.0.0.1:{port}"

    # Server im Hintergrund-Thread starten
    server_thread = threading.Thread(target=start_server, args=(port,), daemon=True)
    server_thread.start()

    print(f"Bodyline ERP startet auf {url} ...")

    if not wait_for_server(port):
        print("FEHLER: Server konnte nicht gestartet werden!")
        sys.exit(1)

    print("Server bereit!")

    # ─── Versuche pywebview (natives Fenster) ───
    try:
        import webview

        # Fenster-Einstellungen
        window = webview.create_window(
            title="Bodyline ERP – Fitnesszentrum Management",
            url=url,
            width=1400,
            height=900,
            min_size=(1024, 700),
            resizable=True,
            text_select=True,
            confirm_close=True,
        )

        # Event: Beim Schliessen Server stoppen
        def on_closing():
            print("Bodyline ERP wird beendet...")
            return True

        window.events.closing += on_closing

        # Starte die native GUI-Schleife
        webview.start(
            debug=False,
            private_mode=False,
            storage_path=os.path.join(USER_DIR, ".webview_cache"),
        )

    except ImportError:
        # Fallback: System-Browser öffnen
        print("pywebview nicht installiert – öffne System-Browser...")
        print(f"Bodyline ERP läuft unter: {url}")
        webbrowser.open(url)

        # Server am Leben halten
        try:
            print("\nDrücke Ctrl+C zum Beenden.")
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            print("\nBodyline ERP beendet.")


if __name__ == "__main__":
    main()
