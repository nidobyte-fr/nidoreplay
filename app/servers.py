"""Plex, Emby et Jellyfin : demande l'analyse de la bibliothèque après un téléchargement, pour que l'épisode y apparaisse."""

from __future__ import annotations

import logging
import threading
import time

import httpx

from .catalog import CatalogError

log = logging.getLogger("nidoreplay")
NAMES = {"plex": "Plex", "emby": "Emby", "jellyfin": "Jellyfin"}
TIMEOUT = 15
PATIENCE = 600  # attente maximale avant l'analyse, tant que d'autres épisodes de la série arrivent
RETRIES = (60, 300, 1800)  # serveur éteint ou en redémarrage
VIDEO = ("show", "movie")


class Servers:
    def __init__(self, store, transport=None):
        self.store, self.transport = store, transport
        self.wake, self.lock = threading.Event(), threading.RLock()
        self.stopping = False
        self.expects = lambda series: False  # d'autres téléchargements de cette série vont-ils suivre ?

    # Réglages
    def known(self) -> dict:
        return self.store.get("servers") or {}

    def public(self) -> dict:
        """Serveurs enregistrés, sans leur clé."""
        return {kind: {k: v for k, v in s.items() if k != "token"} for kind, s in self.known().items()}

    def connect(self, kind, url, token, library=""):
        """Vérifie l'adresse et la clé, puis les garde. Une clé déjà donnée ne sert qu'à la même adresse."""
        url = url.strip().rstrip("/")
        old = self.known().get(kind) or {}
        token = token.strip() or (old.get("token") if old.get("url") == url else "")
        if not token:
            raise CatalogError("Indiquez la clé du serveur")
        found = self._look(kind, url, token)
        if library and library not in {x["id"] for x in found["libraries"]}:
            raise CatalogError("Cette bibliothèque n'existe plus")
        with self.lock:
            self.store.set("servers", self.known() | {kind: found | {"url": url, "token": token, "library": library, "last": old.get("last")}})
        self.store.note("server", server=NAMES[kind], on=True)

    def remove(self, kind):
        with self.lock:
            kept = self.known()
            if kept.pop(kind, None):
                self.store.set("servers", kept)
                self.store.set("scans", {k: v for k, v in (self.store.get("scans") or {}).items() if k != kind})
                self.store.note("server", server=NAMES[kind], on=False)

    # Appels
    def _call(self, kind, url, token, method, path, slow=False):
        headers = {"Accept": "application/json"}
        if kind == "plex":
            headers |= {"X-Plex-Token": token, "X-Plex-Client-Identifier": "nidoreplay", "X-Plex-Product": "NidoReplay"}
        elif kind == "jellyfin":  # les autres en-têtes y sont abandonnés
            headers["Authorization"] = f'MediaBrowser Token="{token}"'
        else:
            headers["X-Emby-Token"] = token
        name = NAMES[kind]
        try:
            # Sans redirection : la clé ne part jamais vers une autre adresse.
            with httpx.Client(timeout=TIMEOUT, transport=self.transport, follow_redirects=False) as client:
                r = client.request(method, url + path, headers=headers)
        except httpx.ReadTimeout as err:
            if slow:  # Emby peut ne répondre qu'à la fin de l'analyse
                return None
            raise CatalogError(f"{name} ne répond pas à cette adresse") from err
        except (httpx.HTTPError, httpx.InvalidURL, UnicodeError) as err:
            raise CatalogError(f"{name} ne répond pas à cette adresse") from err
        if r.status_code in (401, 403):
            raise CatalogError(f"{name} a refusé la clé : il faut celle d'un administrateur")
        if not r.is_success:
            raise CatalogError(f"{name} a répondu {r.status_code} : vérifiez l'adresse")
        return r

    def _json(self, kind, url, token, path):
        try:
            return self._call(kind, url, token, "GET", path).json()
        except ValueError as err:
            raise CatalogError(f"Cette adresse n'est pas celle d'un serveur {NAMES[kind]}") from err

    def _look(self, kind, url, token):
        """Nom du serveur et bibliothèques."""
        try:
            if kind == "plex":
                rows = self._json(kind, url, token, "/library/sections")["MediaContainer"].get("Directory") or []
                name = self._json(kind, url, token, "/")["MediaContainer"].get("friendlyName")
                libraries = [{"id": str(x["key"]), "name": str(x["title"])} for x in rows if x.get("type") in VIDEO]
            else:
                name = self._json(kind, url, token, "/System/Info").get("ServerName")
                rows = self._json(kind, url, token, "/Library/VirtualFolders/Query")["Items"] if kind == "emby" else self._json(kind, url, token, "/Library/VirtualFolders")
                libraries = [{"id": str(x["ItemId"]), "name": str(x["Name"])} for x in rows]
        except (KeyError, TypeError, AttributeError) as err:
            raise CatalogError(f"Cette adresse n'est pas celle d'un serveur {NAMES[kind]}") from err
        if not libraries:
            raise CatalogError(f"{NAMES[kind]} n'a aucune bibliothèque de vidéos")
        return {"name": str(name or NAMES[kind])[:100], "libraries": libraries[:100]}

    def scan(self, kind):
        """Demande l'analyse. Plex : la bibliothèque choisie, ou toutes celles de vidéos. Emby et Jellyfin : toutes."""
        s = self.known().get(kind)
        if not s:
            raise CatalogError("Serveur introuvable")
        try:
            if kind == "plex":
                for key in [s["library"]] if s["library"] else [x["id"] for x in s["libraries"]]:
                    self._call(kind, s["url"], s["token"], "GET", f"/library/sections/{key}/refresh")
            else:
                self._call(kind, s["url"], s["token"], "POST", "/Library/Refresh", slow=True)
        except CatalogError as err:
            self._last(kind, str(err))
            raise
        self._last(kind)
        self.store.note("scan", server=NAMES[kind])
        log.info("%s : analyse de la bibliothèque demandée", NAMES[kind])

    def _last(self, kind, error=""):
        with self.lock:
            kept = self.known()
            if kind in kept:
                kept[kind]["last"] = {"at": time.time(), "error": error}
                self.store.set("servers", kept)

    # Après un téléchargement
    def done(self, row):
        """Demande gardée en base : elle survit à un redémarrage."""
        with self.lock:
            waiting, now = self.store.get("scans") or {}, time.time()
            for kind in self.known():
                since = waiting.get(kind, {}).get("since", now)
                waiting[kind] = {"since": since, "series": row["series"], "tries": 0, "next": now}
            self.store.set("scans", waiting)
        self.wake.set()

    def turn(self, now=None):
        """Envoie les demandes arrivées à terme."""
        now = now or time.time()
        for kind, job in (self.store.get("scans") or {}).items():
            if now < job["next"] or (self.expects(job["series"]) and now - job["since"] < PATIENCE):
                continue
            again = None
            try:
                self.scan(kind)
            except CatalogError as err:
                if kind in self.known():
                    final = job["tries"] >= len(RETRIES)
                    again = None if final else job | {"tries": job["tries"] + 1, "next": now + RETRIES[job["tries"]]}
                    log.warning("%s : %s", NAMES[kind], err)
                    if final or not job["tries"]:
                        self.store.note("scan", level="error" if final else "warn", server=NAMES[kind], error=str(err), retry=again and again["next"])
            with self.lock:
                waiting = self.store.get("scans") or {}
                if waiting.get(kind) == job:  # sinon, un autre épisode est arrivé entre-temps
                    waiting.pop(kind)
                    self.store.set("scans", waiting | ({kind: again} if again else {}))

    def start(self):
        threading.Thread(target=self._run, daemon=True, name="serveurs").start()

    def stop(self):
        self.stopping = True
        self.wake.set()

    def _run(self):
        while not self.stopping:
            try:
                self.turn()
            except Exception:
                log.exception("Serveurs multimédias")
            self.wake.wait(20)
            self.wake.clear()
