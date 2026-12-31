#!/usr/bin/env python3
"""Prépare et démarre l'app sans conteneur, sur tout système où Python tourne.

    python start.py             installe ce qui manque dans .venv, puis démarre
    python start.py --prepare   installe seulement, et affiche la commande de démarrage

Les réglages viennent des variables d'environnement, sinon du fichier .env. Rien n'est
écrit hors de ce dossier et du dossier de données. Le démarrage automatique, le proxy
HTTPS et les sauvegardes restent à la charge de l'administrateur.

Même fichier dans toutes les apps Nidobyte en Python : seul APP change.
"""
from __future__ import annotations  # laisse un Python trop ancien afficher le message prévu

import hashlib
import os
import shutil
import subprocess
import sys
import venv
from pathlib import Path

APP = {
    "prefix": "NIDOREPLAY",
    "module": "app.main:app",
    "options": ["--no-proxy-headers", "--no-server-header", "--log-level", "warning"],
    "port": 8102,
    "python": (3, 11),
    "tools": ["ffmpeg"],
    "required": ["NIDOREPLAY_PASSWORD", "NIDOREPLAY_ROOTS"],
}
HERE = Path(__file__).resolve().parent
VENV = HERE / ".venv"


def read_env(path: Path) -> dict[str, str]:
    """Lignes NOM=valeur ; guillemets facultatifs autour de la valeur."""
    found = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            name, sign, value = line.strip().partition("=")
            if not sign or name.startswith("#"):
                continue
            value = value.strip()
            if len(value) > 1 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            found[name.strip()] = value
    return found


def stop(text: str):
    sys.exit(f"Erreur : {text}")


def prepare() -> Path:
    """Crée ou met à jour l'environnement Python ; ne refait rien si les dépendances n'ont pas changé."""
    python = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    wanted = hashlib.sha256((HERE / "requirements.txt").read_bytes() + sys.version.encode()).hexdigest()
    mark = VENV / "installed"
    if not (python.exists() and mark.is_file() and mark.read_text() == wanted):
        print("Installation des dépendances dans .venv", flush=True)
        try:
            venv.create(VENV, with_pip=True, clear=True)
        except subprocess.CalledProcessError:
            stop("ce Python n'a pas le module pip de venv ; sous Debian et Ubuntu, installez le paquet python3-venv")
        if subprocess.call([str(python), "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "-r", str(HERE / "requirements.txt")]):
            stop("les dépendances n'ont pas pu être installées, voir le message de pip ci-dessus")
        mark.write_text(wanted)
    return python


def main():
    prefix = APP["prefix"]
    if sys.version_info < APP["python"]:
        stop(f"Python {'.'.join(map(str, APP['python']))} ou plus récent est nécessaire, version présente : {sys.version.split()[0]}")
    env = read_env(HERE / ".env") | dict(os.environ)
    env.setdefault(f"{prefix}_DATA", str(HERE / "data"))
    only_prepare = "--prepare" in sys.argv[1:]
    absent = [name for name in APP["required"] if not env.get(name)]
    if absent and not only_prepare:
        stop(f"à définir dans le fichier .env (voir .env.example) : {', '.join(absent)}")
    host, port = env.get(f"{prefix}_HOST") or "127.0.0.1", env.get(f"{prefix}_PORT") or str(APP["port"])
    python = prepare()
    command = [str(python), "-m", "uvicorn", APP["module"], "--host", host, "--port", port, *APP["options"]]
    missing = [tool for tool in APP["tools"] if not shutil.which(tool, path=env.get("PATH"))]
    if missing:
        print(f"Attention : à installer sur ce système et à rendre accessible dans le PATH : {', '.join(missing)}", flush=True)
    if only_prepare:
        print(f"Prêt. Démarrage depuis {HERE}, avec les variables de .env :\n{subprocess.list2cmdline(command)}")
        return
    print(f"Page : http://{host}:{port}", flush=True)
    os.chdir(HERE)
    if os.name == "nt":
        sys.exit(subprocess.call(command, env=env))
    os.execve(command[0], command, env)  # remplace ce processus : un gestionnaire de services arrête l'app directement


if __name__ == "__main__":
    main()
