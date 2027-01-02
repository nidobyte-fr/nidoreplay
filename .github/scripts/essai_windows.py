#!/usr/bin/env python3
"""Essaie l'installateur sous Windows : python essai_windows.py NidoReplay-Setup-x.y.z.exe

Installe, ouvre la vraie fenêtre, puis le moteur seul, télécharge une vidéo locale, met yt-dlp à jour, réinstalle
par-dessus l'app ouverte et désinstalle. À lancer sur une machine d'essai : l'app y est retirée à la fin.
"""
import ctypes
import functools
import hashlib
import http.cookiejar
import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import winreg
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LOCAL = Path(os.environ["LOCALAPPDATA"])
HOME, DATA = LOCAL / "Programs/NidoReplay", LOCAL / "NidoReplay"
EXE, LOG = HOME / "NidoReplay.exe", DATA / "nidoreplay.log"


def until(test, what, seconds=90):
    limit = time.time() + seconds
    while time.time() < limit:
        found = test()
        if found:
            return found
        time.sleep(0.5)
    if LOG.exists():
        print(LOG.read_text(encoding="utf-8"))
    sys.exit(f"ÉCHEC : {what}")


def check(ok, what):
    if not ok:
        if LOG.exists():
            print(LOG.read_text(encoding="utf-8"))
        sys.exit(f"ÉCHEC : {what}")
    print(f"OK : {what}", flush=True)


def autostart():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run") as key:
            return winreg.QueryValueEx(key, "NidoReplay")[0]
    except OSError:
        return ""


def window():
    """Vrai si la fenêtre de l'app est visible."""
    user = ctypes.WinDLL("user32")
    user.FindWindowW.restype = ctypes.c_void_p
    user.FindWindowExW.restype, user.FindWindowExW.argtypes = ctypes.c_void_p, [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p]
    user.IsWindowVisible.argtypes = [ctypes.c_void_p]
    found = None
    while found := user.FindWindowExW(None, found, None, "NidoReplay"):
        if user.IsWindowVisible(found):
            return True
    return False


def setup(file):
    check(subprocess.run([file, "/S"], timeout=300).returncode == 0 and EXE.is_file(), "installation")


def real_window(shot):
    subprocess.Popen([EXE])
    until(lambda: LOG.exists() and "démarré" in LOG.read_text(encoding="utf-8"), "l'app ne démarre pas")
    until(window, "la fenêtre ne s'ouvre pas")
    time.sleep(10)  # le temps d'afficher la page
    try:
        from PIL import ImageGrab
        ImageGrab.grab().save(shot)
    except Exception as err:  # la capture n'est qu'une aide
        print("Capture impossible :", err)
    text = LOG.read_text(encoding="utf-8")
    check(window() and "Traceback" not in text and "ERROR" not in text, "fenêtre ouverte, journal sans erreur")
    check(subprocess.run([EXE], timeout=30).returncode == 0, "un second lancement rend la main")


def engine():
    app = subprocess.Popen([EXE, "--sans-fenetre"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8")
    url = next((line.strip() for line in app.stdout if "/ouvrir/" in line), None)
    check(url, "moteur seul")
    threading.Thread(target=app.stdout.read, daemon=True).start()
    base = url.split("/ouvrir/")[0]
    web = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def api(path, method="GET", body=None):
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(f"{base}/api/{path}", data, {"x-nidoreplay": "1", "content-type": "application/json"}, method=method)
        return json.load(web.open(request, timeout=180))

    try:
        api("state")
        check(False, "la page est ouverte à tous")
    except urllib.error.HTTPError as err:
        check(err.code == 401, "page refusée sans la clé de la fenêtre")
    web.open(url, timeout=30)
    state = api("state")
    check(state["desktop"] and Path(state["settings"]["folder"]).is_dir(), f"dossier par défaut : {state['settings']['folder']}")
    check(not api("desktop/start", "PUT", {"enabled": False})["enabled"] and not autostart(), "démarrage avec Windows retiré")
    check(api("desktop/start", "PUT", {"enabled": True})["enabled"] and "--discret" in autostart(), "démarrage avec Windows remis")
    old = DATA / "yt-dlp/yt_dlp"
    old.mkdir(parents=True, exist_ok=True)
    (old / "version.py").write_text("__version__ = '2020.01.01'\n")
    check(api("tool")["version"] == "2020.01.01" and api("tool/update", "POST")["version"] > "2020.01.01", "mise à jour de yt-dlp")
    return app


def download():
    """yt-dlp et FFmpeg livrés : une vidéo en morceaux, servie ici, devient un MP4."""
    ffmpeg = HOME / "ffmpeg/ffmpeg.exe"
    with tempfile.TemporaryDirectory(prefix="vidéo à ") as folder:
        subprocess.run([ffmpeg, "-v", "error", "-f", "lavfi", "-i", "testsrc=d=6:s=320x180", "-f", "lavfi", "-i", "sine=d=6", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", "-f", "hls", "-hls_time", "2", "-hls_playlist_type", "vod", "v.m3u8"], cwd=folder, check=True, timeout=120)
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=folder)
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        done = subprocess.run([EXE, "-m", "yt_dlp", "--ignore-config", "--proxy", "", "--ffmpeg-location", ffmpeg, "--remux-video", "mp4", "-o", os.path.join(folder, "é.%(ext)s"),
                               f"http://127.0.0.1:{server.server_port}/v.m3u8"], capture_output=True, text=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, timeout=180)
        server.shutdown()
        video = Path(folder, "é.mp4")
        check(video.is_file() and video.stat().st_size > 10_000, f"téléchargement en MP4 {done.stdout[-300:] + done.stderr[-300:] if not video.is_file() else ''}")


def main():
    file = Path(sys.argv[1]).resolve()
    setup(file)
    same = hashlib.sha256(EXE.read_bytes()).digest() == hashlib.sha256((ROOT / "windows/NidoReplay.exe").read_bytes()).digest()
    check(same, "lanceur identique à celui du dépôt")
    check("--discret" in autostart(), "démarrage avec Windows coché par défaut")
    real_window(file.parent / "fenetre.png")
    check(subprocess.run([EXE, "--quitter"], timeout=60).returncode == 0, "arrêt demandé")
    download()
    app = engine()
    setup(file)
    check(app.poll() is not None, "app ouverte arrêtée par la réinstallation")
    check((DATA / "nidoreplay.db").is_file(), "données gardées")
    subprocess.run([HOME / "Desinstaller.exe", "/S"], timeout=120)
    until(lambda: not EXE.exists() and not autostart(), "désinstallation")
    check((DATA / "nidoreplay.db").is_file(), "désinstallation, données gardées")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
