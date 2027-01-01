"""Lance le serveur dans l'image : `python3 -m app`."""

import signal
import sys

import uvicorn

if __name__ == "__main__":
    # Uvicorn s'arrête proprement, puis renvoie le signal reçu : sans ce gestionnaire, l'arrêt passerait pour un plantage.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    # proxy_headers=False : l'adresse vue est celle de la connexion réelle, c'est elle qui prouve que la requête vient du proxy Ingress.
    uvicorn.run("app.main:app", host="0.0.0.0", port=8099, proxy_headers=False, server_header=False, log_level="warning")
