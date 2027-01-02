#!/usr/bin/env python3
"""Fabrique l'installateur Windows, sous Linux : python windows/construire.py dist

Il faut Python 3.13, les modules de construire.txt et NSIS, plus mingw-w64 pour refaire le lanceur. Rien n'est à installer sous Windows :
Python, FFmpeg et les dépendances sont dans l'installateur. Les versions sont fixées dans python.sha256
(paquets conda-forge, avec leur empreinte) et dans les deux requirements.txt.

NidoReplay.exe, le lanceur, est repris tel quel du dépôt. « construire.py --lanceur » le refait si son code change.
"""
from __future__ import annotations

import compileall
import hashlib
import io
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path
from py_compile import PycInvalidationMode

import zstandard
from PIL import Image

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
CHANNEL = "https://conda.anaconda.org/conda-forge/win-64/"
# Roue PyPI qui contient FFmpeg pour Windows, et son empreinte.
FFMPEG = "imageio-ffmpeg==0.8.2"
FFMPEG_SHA = "c5d528e1daa9c17c71d7a600c31e1a0983ca739a20dd014159b2b7431b0b1ea7"
# Inutile à l'app
DROPPED = ("test", "tkinter", "idlelib", "turtledemo", "ensurepip", "lib2to3", "venv", "pydoc_data")


def run(*args, **more):
    subprocess.run([str(a) for a in args], check=True, **more)


def sha(data) -> str:
    return hashlib.sha256(data).hexdigest()


def python(out: Path, cache: Path):
    """Python pour Windows et ses bibliothèques, à côté de l'exécutable."""
    (out / "DLLs").mkdir(parents=True)
    for line in (HERE / "python.sha256").read_text().splitlines():
        wanted, name = line.split()
        file = cache / name
        if not file.is_file():
            file.write_bytes(urllib.request.urlopen(CHANNEL + name, timeout=120).read())
        if sha(file.read_bytes()) != wanted:
            sys.exit(f"Empreinte inattendue : {name}")
        with zipfile.ZipFile(file) as box:
            for part in box.namelist():
                if not part.endswith(".tar.zst"):
                    continue
                with tarfile.open(fileobj=io.BytesIO(zstandard.ZstdDecompressor().stream_reader(box.open(part)).read())) as tar:
                    for item in tar:
                        path, target = item.name, None
                        if item.isfile() and re.match(r"(info/licenses|info/LICENSE)", path):
                            target = out / "licences" / name.split("-")[0] / Path(path).name
                        elif not item.isfile() or part.startswith("info"):
                            continue
                        elif re.fullmatch(r"[^/]+\.dll", path) and not path.startswith(("api-ms", "ucrtbase")):
                            target = out / path
                        elif re.fullmatch(r"Library/bin/(?!vc|msvcp|concrt)[^/]+\.dll", path):
                            target = out / "DLLs" / Path(path).name
                        elif path.startswith("DLLs/") and path.endswith((".pyd", ".dll")) and not re.search(r"_test|_tkinter|_ctypes_test", path):
                            target = out / path
                        elif path.startswith("Lib/") and path.split("/")[1] not in (*DROPPED, "site-packages") and "__pycache__" not in path:
                            target = out / path
                        if target:
                            target.parent.mkdir(parents=True, exist_ok=True)
                            target.write_bytes(tar.extractfile(item).read())


def packages(out: Path, cache: Path):
    site, wheels = out / "Lib/site-packages", cache / "roues"
    wheels.mkdir(exist_ok=True)
    # Seul paquet sans roue publiée ; il ne contient que du Python.
    run(sys.executable, "-m", "pip", "wheel", "-q", "--no-deps", "-w", wheels, "proxy_tools==0.1.0")
    aim = ["--platform", "win_amd64", "--python-version", "3.13", "--only-binary", ":all:"]
    # Marqueurs « sys_platform == win32 » : pip les lit pour ce système-ci, d'où les deux derniers noms.
    run(sys.executable, "-m", "pip", "install", "-q", "--no-compile", *aim, "--find-links", wheels, "--target", site, "-r", ROOT / "requirements.txt",
        "-r", HERE / "requirements.txt", "pythonnet==3.2.1", "colorama==0.4.6")
    for extra in ("bin", "Xlib", "webview/lib/pywebview-android.jar"):
        path = site / extra
        shutil.rmtree(path, ignore_errors=True) if path.is_dir() else path.unlink(missing_ok=True)
    run(sys.executable, "-m", "pip", "download", "-q", "--no-deps", *aim[:2], "--only-binary", ":all:", "-d", wheels, FFMPEG)
    wheel = next(wheels.glob("imageio_ffmpeg-*win_amd64.whl"))
    if sha(wheel.read_bytes()) != FFMPEG_SHA:
        sys.exit("Empreinte inattendue : FFmpeg")
    with zipfile.ZipFile(wheel) as box:
        (out / "ffmpeg").mkdir()
        (out / "ffmpeg/ffmpeg.exe").write_bytes(box.read(next(n for n in box.namelist() if n.endswith(".exe"))))


def program(out: Path):
    shutil.copytree(ROOT / "app", out / "code/app", ignore=shutil.ignore_patterns("__pycache__"))
    (out / "code/windows").mkdir()
    shutil.copy(HERE / "lanceur.py", out / "code/windows")
    shutil.copy(ROOT / "LICENSE", out / "licences/NidoReplay.txt")
    shutil.copy(HERE / "LICENCES.txt", out / "licences/LISEZMOI.txt")
    shutil.copy(HERE / "NidoReplay.exe", out)


def launcher():
    """Refait NidoReplay.exe et son icône. Seulement si son code change : voir NidoReplay.c."""
    Image.open(ROOT / "app/web/icon-512.png").save(HERE / "nidoreplay.ico", sizes=[(n, n) for n in (16, 20, 24, 32, 48, 64, 128, 256)])
    run("x86_64-w64-mingw32-windres", "NidoReplay.rc", "-O", "coff", "-o", "ressources.o", cwd=HERE)
    run("x86_64-w64-mingw32-gcc", "-municode", "-mwindows", "-O2", "-s", "-Wall", "-static", "-Wl,--no-insert-timestamp", "NidoReplay.c", "ressources.o", "-o", "NidoReplay.exe", cwd=HERE)
    (HERE / "ressources.o").unlink()


def main():
    if "--lanceur" in sys.argv:
        return launcher()
    if sys.version_info[:2] != (3, 13):
        sys.exit("Il faut Python 3.13, comme celui de l'installateur")
    dist = Path(sys.argv[1] if len(sys.argv) > 1 else "dist").resolve()
    version = re.search(r'^VERSION = "(.*)"', (ROOT / "app/__init__.py").read_text(encoding="utf-8"), re.M)[1]
    numbers = ".".join([*re.findall(r"\d+", version), "0", "0", "0"][:4])
    work, cache = dist / "travail", dist / "cache"
    shutil.rmtree(work, ignore_errors=True)
    out = work / "NidoReplay"
    out.mkdir(parents=True)
    cache.mkdir(exist_ok=True)
    python(out, cache)
    packages(out, cache)
    program(out)
    # Python précompilé : l'app démarre plus vite, et rien ne s'écrit dans son dossier.
    for folder in ("Lib", "code"):
        compileall.compile_dir(out / folder, quiet=2, stripdir=str(out), workers=0, invalidation_mode=PycInvalidationMode.UNCHECKED_HASH)
    setup = dist / f"NidoReplay-Setup-{version}.exe"
    run("makensis", "-V2", "-INPUTCHARSET", "UTF8", f"-DVERSION={version}", f"-DNUMBERS={numbers}", f"-DSOURCE={out}", f"-DICON={HERE / 'nidoreplay.ico'}", f"-DOUTPUT={setup}", HERE / "installateur.nsi")
    print(f"{setup} : {setup.stat().st_size / 1e6:.0f} Mo, sha256 {sha(setup.read_bytes())}")


if __name__ == "__main__":
    main()
