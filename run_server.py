"""
Bodyline ERP – Start als Browser-App
====================================
Startet den Webserver. Danach ist Bodyline im Browser erreichbar,
standardmässig unter http://127.0.0.1:8000

    python run_server.py            # nur starten
    python run_server.py --open     # starten und Browser öffnen

Host und Port kommen aus HOST / PORT (Umgebung oder .env). Für den Zugriff
von anderen Rechnern im Netz bzw. in der Cloud: HOST=0.0.0.0
"""
import sys
import threading
import webbrowser

import uvicorn

from app import config


def main() -> None:
    url = f"http://{'127.0.0.1' if config.HOST in ('0.0.0.0', '::') else config.HOST}:{config.PORT}"
    print(f"Bodyline ERP läuft unter {url}  (Beenden mit Ctrl+C)")
    if "--open" in sys.argv:
        threading.Timer(1.5, webbrowser.open, args=(url,)).start()
    uvicorn.run(
        "app.main:app",
        host=config.HOST,
        port=config.PORT,
        proxy_headers=True,  # korrekte Client-IP/HTTPS hinter Reverse-Proxy
        log_level="info",
    )


if __name__ == "__main__":
    main()
