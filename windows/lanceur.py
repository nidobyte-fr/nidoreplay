"""Application Windows : la page de NidoReplay dans sa propre fenêtre, et une icône près de l'horloge.

    NidoReplay.exe                 ouvre la fenêtre, ou montre celle qui est déjà ouverte
    NidoReplay.exe --discret       démarre sans montrer la fenêtre (démarrage avec Windows)
    NidoReplay.exe --quitter       arrête l'application et attend la fin
    NidoReplay.exe --sans-fenetre  seulement le moteur, pour les essais

La page n'écoute que sur cette machine. Une adresse à usage interne, tirée au sort à chaque démarrage,
ouvre la session de la fenêtre : il n'y a pas de mot de passe à saisir, et une page web ne peut pas s'y inviter.
"""
from __future__ import annotations

import asyncio
import ctypes
import logging
import os
import secrets
import socket
import sys
import threading
import time
import winreg
from ctypes import wintypes
from pathlib import Path

CODE = Path(__file__).resolve().parent.parent
HOME = Path(sys.executable).resolve().parent
DATA = Path(os.environ.get("NIDOREPLAY_DATA") or Path(os.environ["LOCALAPPDATA"], "NidoReplay"))
PORT = 48102  # toujours le même si possible : le thème et la langue choisis y sont attachés
RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
WEBVIEW = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
WEBVIEW_PAGE = "https://developer.microsoft.com/microsoft-edge/webview2/"

kernel, user = ctypes.WinDLL("kernel32", use_last_error=True), ctypes.WinDLL("user32", use_last_error=True)
kernel.CreateEventW.restype = kernel.CreateMutexW.restype = kernel.OpenMutexW.restype = kernel.OpenEventW.restype = wintypes.HANDLE
kernel.SetEvent.argtypes = kernel.CloseHandle.argtypes = [wintypes.HANDLE]
kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
SHOW, QUIT, ALONE = "Local\\NidoReplay-montrer", "Local\\NidoReplay-quitter", "Local\\NidoReplay"

FRENCH = kernel.GetUserDefaultUILanguage() & 0x3FF == 0x0C
WORDS = {
    "open": ("Ouvrir NidoReplay", "Open NidoReplay"),
    "auto": ("Démarrer avec Windows", "Start with Windows"),
    "quit": ("Quitter", "Quit"),
    "stays": ("NidoReplay continue ses téléchargements. Pour l'arrêter : clic droit sur cette icône, puis Quitter.",
              "NidoReplay keeps downloading. To stop it, right-click this icon, then Quit."),
    "webview": ("Un composant de Windows manque : Microsoft Edge WebView2. Sa page de téléchargement va s'ouvrir. Installez-le, puis relancez NidoReplay.",
                "A Windows component is missing: Microsoft Edge WebView2. Its download page will open. Install it, then start NidoReplay again."),
    "crash": ("NidoReplay n'a pas pu démarrer. Le détail est dans :\n{path}", "NidoReplay could not start. Details are in:\n{path}"),
}


def word(key):
    return WORDS[key][0 if FRENCH else 1]


def alert(text):
    user.MessageBoxW(None, text, "NidoReplay", 0x30)


# --- Une seule application à la fois ------------------------------------------------
def signal(name) -> bool:
    """Prévient l'application déjà ouverte ; False s'il n'y en a pas."""
    event = kernel.OpenEventW(0x0002, False, name)
    if not event:
        return False
    user.AllowSetForegroundWindow(0xFFFFFFFF)
    kernel.SetEvent(event)
    kernel.CloseHandle(event)
    return True


def running() -> bool:
    found = kernel.OpenMutexW(0x00100000, False, ALONE)
    if found:
        kernel.CloseHandle(found)
    return bool(found)


def leave() -> int:
    """Demande l'arrêt et l'attend : l'installateur peut ensuite remplacer les fichiers."""
    limit = time.time() + 30
    while running() and time.time() < limit:
        signal(QUIT)
        time.sleep(0.3)
    return int(running())


def on_signal(name, action):
    event = kernel.CreateEventW(None, False, False, name)

    def wait():
        while kernel.WaitForSingleObject(event, 0xFFFFFFFF) == 0:
            action()
    threading.Thread(target=wait, daemon=True, name=name).start()


# --- Windows -----------------------------------------------------------------------
def videos() -> Path:
    """Dossier Vidéos de la personne, même déplacé."""
    class Guid(ctypes.Structure):
        _fields_ = [("a", wintypes.DWORD), ("b", wintypes.WORD), ("c", wintypes.WORD), ("d", ctypes.c_ubyte * 8)]
    known, found = Guid(0x18989B1D, 0x99B5, 0x455B, (ctypes.c_ubyte * 8)(0x84, 0x1C, 0xAB, 0x7C, 0x74, 0xE4, 0xDD, 0xFC)), ctypes.c_wchar_p()
    if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(known), 0, None, ctypes.byref(found)) == 0 and found.value:
        return Path(found.value)
    return Path.home() / "Videos"


def has_webview() -> bool:
    for root, path in ((winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients"), (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\EdgeUpdate\Clients"),
                       (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\EdgeUpdate\Clients")):
        try:
            with winreg.OpenKey(root, rf"{path}\{WEBVIEW}") as key:
                if winreg.QueryValueEx(key, "pv")[0] not in ("", "0.0.0.0"):
                    return True
        except OSError:
            continue
    return False


def auto_start() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN) as key:
            return bool(winreg.QueryValueEx(key, "NidoReplay")[0])
    except OSError:
        return False


def set_auto_start(on):
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN) as key:
        if on:
            winreg.SetValueEx(key, "NidoReplay", 0, winreg.REG_SZ, f'"{HOME / "NidoReplay.exe"}" --discret')
        elif auto_start():
            winreg.DeleteValue(key, "NidoReplay")


def closing_session() -> bool:
    """Windows s'arrête ou ferme la session : la fenêtre ne doit pas s'y opposer."""
    return bool(user.GetSystemMetrics(0x2000))


# --- Moteur --------------------------------------------------------------------------
class Engine:
    """Le serveur de l'app, joignable seulement par la fenêtre."""

    def __init__(self, desktop):
        import uvicorn

        from app import main
        self.main, self.key = main, secrets.token_urlsafe(32)
        main.DESKTOP = desktop
        self.socket = socket.socket()
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            self.socket.bind(("127.0.0.1", PORT))
        except OSError:
            self.socket.bind(("127.0.0.1", 0))
        self.url = f"http://127.0.0.1:{self.socket.getsockname()[1]}"
        self.server = uvicorn.Server(uvicorn.Config(self.site, interface="asgi3", lifespan="on", proxy_headers=False, server_header=False, log_level="warning", timeout_graceful_shutdown=3))
        self.thread = threading.Thread(target=lambda: asyncio.run(self.server.serve([self.socket])), name="serveur", daemon=True)

    async def site(self, scope, receive, send):
        if scope["type"] == "http" and secrets.compare_digest(scope["path"].encode(), f"/ouvrir/{self.key}".encode()):
            cookie = f"nidoreplay={self.main._cookie()}; Path=/; HttpOnly; SameSite=Strict"
            await send({"type": "http.response.start", "status": 303, "headers": [(b"location", b"/"), (b"set-cookie", cookie.encode()), (b"cache-control", b"no-store")]})
            await send({"type": "http.response.body"})
            return
        await self.main.app(scope, receive, send)

    def start(self) -> str:
        self.thread.start()
        while not self.server.started:
            if not self.thread.is_alive():
                raise RuntimeError("le moteur s'est arrêté au démarrage")
            time.sleep(0.05)
        store = self.main.store
        if store.get("settings") is None:  # première ouverture : prête à l'emploi, le dossier se change dans les réglages
            folder = videos() / "NidoReplay"
            try:
                folder.mkdir(parents=True, exist_ok=True)
                store.set("settings", store.settings() | {"folder": str(self.main.engine.folder(folder))})
            except (OSError, self.main.CatalogError) as err:
                logging.warning("Dossier par défaut : %s", err)
        return f"{self.url}/ouvrir/{self.key}"

    def stop(self):
        self.server.should_exit = True
        self.thread.join(15)


# --- Fenêtre ---------------------------------------------------------------------------
class Desktop:
    """Fenêtre, icône près de l'horloge, et ce que l'app demande à Windows."""

    def __init__(self):
        self.window = self.icon = None
        self.leaving = self.told = self.small = False

    # Demandé par l'app
    def choose_folder(self, start):
        import webview
        chosen = self.window.create_file_dialog(webview.FileDialog.FOLDER, directory=start if start and os.path.isdir(start) else "")
        return (chosen if isinstance(chosen, str) else chosen[0]) if chosen else ""

    def open_video(self, path):
        os.startfile(path)

    def notify(self, title, text):
        if not self.icon:
            raise RuntimeError("icône absente")
        self.icon.notify(text[:255], title[:63])  # limites de Windows

    def starts_alone(self):
        return auto_start()

    def start_alone(self, on):
        set_auto_start(on)
        if self.icon:
            self.icon.update_menu()

    # Fenêtre
    def show(self, *_):
        if self.window:
            if self.small:  # réduite : sinon elle garde sa taille, plein écran compris
                self.window.restore()
            self.window.show()

    def quit(self, *_):
        self.leaving = True
        if self.window:
            self.window.destroy()

    def closing(self):
        """La croix range la fenêtre près de l'horloge : les téléchargements prévus continuent."""
        if self.leaving or closing_session() or not self.icon:
            return None
        self.window.hide()
        if not self.told:
            self.told = True
            if not self.main.store.get("told"):
                self.main.store.set("told", True)
                try:
                    self.notify("NidoReplay", word("stays"))
                except Exception as err:  # la fenêtre se range quand même
                    logging.warning("Notification Windows : %s", err)
        return False

    def tray(self):
        import pystray
        from PIL import Image
        menu = pystray.Menu(pystray.MenuItem(word("open"), self.show, default=True),
                            pystray.MenuItem(word("auto"), lambda *_: set_auto_start(not auto_start()), checked=lambda _: auto_start()),
                            pystray.Menu.SEPARATOR, pystray.MenuItem(word("quit"), self.quit))
        self.icon = pystray.Icon("NidoReplay", Image.open(CODE / "app/web/icon-192.png"), "NidoReplay", menu)
        self.icon.run_detached()

    def run(self, quiet):
        import webview
        engine = Engine(self)
        self.main = engine.main
        url = engine.start()
        try:
            self.window = webview.create_window("NidoReplay", url, width=1180, height=820, min_size=(420, 520), hidden=quiet, text_select=True)
            self.window.events.closing += self.closing
            self.window.events.minimized += lambda: setattr(self, "small", True)
            self.window.events.restored += lambda: setattr(self, "small", False)
            self.tray()
            on_signal(SHOW, self.show)
            on_signal(QUIT, self.quit)
            webview.start(gui="edgechromium", private_mode=False, storage_path=str(DATA / "fenetre"))
        finally:
            if self.icon:
                self.icon.stop()
            engine.stop()


def headless():
    """Moteur seul : l'adresse de la session est écrite sur la sortie standard, pour les essais."""
    done = threading.Event()
    on_signal(QUIT, done.set)
    engine = Engine(Desktop())
    print(engine.start(), flush=True)
    done.wait()
    engine.stop()


def prepare():
    """Journal, dossiers et variables, avant de charger l'app."""
    DATA.mkdir(parents=True, exist_ok=True)
    os.chdir(DATA)
    for name in ("SUPERVISOR_TOKEN", "NIDOBYTE_BRANCH"):
        os.environ.pop(name, None)
    os.environ.update(NIDOREPLAY_DATA=str(DATA), NIDOREPLAY_PASSWORD=secrets.token_urlsafe(32), NIDOREPLAY_ROOTS=os.pathsep.join(os.listdrives()),
                      PATH=f"{HOME / 'ffmpeg'}{os.pathsep}{os.environ.get('PATH', '')}")
    sys.path.insert(0, str(CODE))


def journal():
    path = DATA / "nidoreplay.log"
    if path.exists() and path.stat().st_size > 2_000_000:
        path.replace(path.with_suffix(".log.1"))
    sys.stdout = sys.stderr = open(path, "a", encoding="utf-8", buffering=1)
    return path


def main() -> int:
    asked = set(sys.argv[1:])
    if "--quitter" in asked:
        return leave()
    alone = kernel.CreateMutexW(None, False, ALONE)
    if ctypes.get_last_error() == 183:  # déjà ouverte
        kernel.CloseHandle(alone)
        for _ in range(20):  # elle démarre peut-être encore
            if "--discret" in asked or signal(SHOW):
                break
            time.sleep(0.5)
        return 0
    prepare()
    if "--sans-fenetre" in asked:
        headless()
        return 0
    path = journal()
    try:
        if not has_webview():
            alert(word("webview"))
            os.startfile(WEBVIEW_PAGE)
            return 1
        Desktop().run("--discret" in asked)
    except Exception:
        logging.exception("Arrêt imprévu")
        alert(word("crash").format(path=path))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
