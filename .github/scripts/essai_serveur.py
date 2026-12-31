"""Installe l'app sans conteneur, comme un administrateur, puis vérifie la page et le mot de passe."""
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
URL = "http://127.0.0.1:8102"


def status(path, body=None):
    request = urllib.request.Request(URL + path, json.dumps(body).encode() if body else None, {"x-nidoreplay": "1", "content-type": "application/json"})
    try:
        return urllib.request.urlopen(request, timeout=5).status
    except urllib.error.HTTPError as err:
        return err.code
    except OSError:
        return 0


assert subprocess.call([sys.executable, "start.py"], cwd=ROOT) == 1, "démarre sans réglages"
media = tempfile.mkdtemp(prefix="mes séries ")
(ROOT / ".env").write_text(f'NIDOREPLAY_PASSWORD="mot de passe"\nNIDOREPLAY_ROOTS={media}\n', encoding="utf-8")
app = subprocess.Popen([sys.executable, str(ROOT / "start.py")], cwd=tempfile.gettempdir())
try:
    limit = time.time() + 300
    while status("/api/health") != 200:
        assert app.poll() is None and time.time() < limit, "la page ne répond pas"
        time.sleep(1)
    seen = {"page": status("/"), "sans connexion": status("/api/state"), "mot de passe faux": status("/api/login", {"password": "faux"}),
            "mot de passe": status("/api/login", {"password": "mot de passe"})}
    print(seen)
    assert list(seen.values()) == [200, 401, 401, 200]
    assert (ROOT / "data/nidoreplay.db").exists(), "données absentes du dossier data"
finally:
    if os.name == "nt":
        subprocess.call(["taskkill", "/F", "/T", "/PID", str(app.pid)])
    else:
        app.terminate()
    app.wait(30)
