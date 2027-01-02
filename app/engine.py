"""Vérification planifiée des abonnements et téléchargement par yt-dlp."""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import zipfile
from collections import deque
from datetime import datetime, timedelta
from pathlib import Path

import httpx

from .airing import RETRY as GUIDE_RETRY, Airings
from .catalog import CatalogError, is_extract, norm, numbering

log = logging.getLogger("nidoreplay")
VIDEO = {".mp4", ".mkv", ".webm", ".mov", ".ts"}
OWNED = VIDEO | {".avi", ".m4v", ".mpg"}
RETRY = 1800  # délai avant de relire un catalogue en panne
TRIES = 3
PYPI = "https://pypi.org/pypi/yt-dlp/json"


# --- Règles pures -------------------------------------------------------------
def matches(sub, item, shortest=0) -> bool:
    if is_extract(item):
        return False
    text = f" {norm(item['program'])} {norm(item['title'])} "
    if sub["include"] and not any(f" {norm(w)}" in text for w in sub["include"]):
        return False
    if any(f" {norm(w)}" in text for w in sub["exclude"] if norm(w)):
        return False
    # Une durée de moins d'une minute est douteuse : yt-dlp tranchera avec la durée réelle.
    if (item["duration"] or 0) >= 60 and item["duration"] < (sub["min_minutes"] or shortest) * 60:
        return False
    return not (item["day"] and item["day"] > datetime.now().date().isoformat())


def newest(items):
    return sorted(items, key=lambda i: (i["day"] or "", i["season"] or 0, i["episode"] or 0), reverse=True)


def last_due(times, days, now):
    """Dernier passage prévu, ou None. days : 0 = lundi ; vide = tous les jours."""
    slots = []
    for back in range(8):
        day = now - timedelta(days=back)
        if days and day.weekday() not in days:
            continue
        for t in times:
            slot = day.replace(hour=int(t[:2]), minute=int(t[3:]), second=0, microsecond=0)
            if slot <= now:
                slots.append(slot)
    return max(slots, default=None)


def next_due(times, days, now):
    slots = []
    for ahead in range(8):
        day = now + timedelta(days=ahead)
        if not days or day.weekday() in days:
            slots += [day.replace(hour=int(t[:2]), minute=int(t[3:]), second=0, microsecond=0) for t in times]
    return min((s for s in slots if s > now), default=None)


def in_window(window, now) -> bool:
    low, high = window
    if not low or not high or low == high:
        return True
    t = now.strftime("%H:%M")
    return low <= t < high if low < high else t >= low or t < high


def opening(window, at):
    """Premier moment, à partir de `at`, où la plage de téléchargement est ouverte."""
    if in_window(window, at):
        return at
    slot = at.replace(hour=int(window[0][:2]), minute=int(window[0][3:]), second=0, microsecond=0)
    return slot if slot >= at else slot + timedelta(days=1)


def safe(name, limit=120) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", name or "")
    name = re.sub(r"\s+", " ", name).strip(" .")
    while len(name.encode()) > limit:
        name = name[:-1]
    return name.strip(" .") or "Sans titre"


def plex_path(series, season, episode, day, title) -> Path:
    """Rangement lu par Plex, Emby et Jellyfin : numéro d'épisode, sinon date de diffusion."""
    show = safe(series or title)
    tail = "" if not title or norm(title) == norm(series) else f" - {safe(title)}"
    if episode:
        return Path(show, f"Season {season or 1:02d}", f"{show} - S{season or 1:02d}E{episode:02d}{tail}")
    if day:
        return Path(show, f"Season {day[:4]}", f"{show} - {day}{tail}")
    return Path(show, f"{show}{tail}")


def show_dir(folder: Path, series) -> Path:
    """Dossier de la série : celui choisi s'il porte déjà son nom, sinon un sous-dossier, existant (à la casse près) ou à créer."""
    name = norm(series)
    if name and norm(folder.name) == name:
        return folder
    try:
        found = sorted(d for d in folder.iterdir() if name and norm(d.name) == name and d.is_dir())
    except OSError:
        found = []
    return next((d for d in found if d.name == safe(series)), found[0] if found else folder / safe(series))


def owned(folder: Path, series) -> list[Path]:
    """Vidéos déjà rangées pour cette série, quel que soit l'outil qui les a déposées."""
    show, files = show_dir(folder, series), []
    try:
        if show.is_dir():
            files = [f for f in show.rglob("*") if not any(p[0] in ".@#" for p in f.relative_to(show).parts)]
        if show != folder:
            files += [f for f in folder.iterdir() if norm(series) and f"{norm(f.stem)} ".startswith(f"{norm(series)} ")]
        return [f for f in files if f.suffix.lower() in OWNED and f.is_file()]
    except OSError:
        return []


def subtitles(media: Path) -> Path | None:
    return next((s for s in (media.with_name(f"{media.stem}.fr.srt"), media.with_name(f"{media.stem}.srt")) if s.is_file()), None)


def to_vtt(text: str) -> str:
    """Sous-titres SRT au format lu par les navigateurs."""
    return "WEBVTT\n\n" + re.sub(r"(\d\d:\d\d:\d\d),(\d{3})", r"\1.\2", text.replace("\r\n", "\n"))


def has(names, item, series) -> bool:
    """L'épisode est-il parmi ces fichiers : même numéro, sinon même date, sinon même titre."""
    if item["episode"]:
        season, episode = item["season"] or 1, item["episode"]
        number = re.compile(rf"(?<![a-z0-9])(s0*{season}[ ._-]*e(p\.?)?|0*{season}x)0*{episode}(?!\d)", re.I)
        if any(number.search(n) for n in names):
            return True
    if item["day"]:
        y, m, d = item["day"].split("-")
        date = re.compile(rf"(?<!\d)({y}[ ._-]?{m}[ ._-]?{d}|{d}[ ._-]?{m}[ ._-]?{y})(?!\d)")
        if any(date.search(n) for n in names):
            return True
    title = norm(item["title"])
    return len(title) >= 8 and title != norm(series) and any(f" {title} " in f" {norm(n)} " for n in names)


# --- Moteur -------------------------------------------------------------------
class Engine:
    def __init__(self, store, catalog, data: Path, roots, command=None):
        self.store, self.catalog, self.data, self.roots = store, catalog, data, [Path(r) for r in roots]
        self.command = command or [sys.executable, "-m", "yt_dlp"]
        self.wake, self.check_lock, self.tool_lock = threading.Event(), threading.Lock(), threading.RLock()
        self.current: dict | None = None
        self.process: subprocess.Popen | None = None
        self.checking: str = ""
        self.stopping = False
        self.keys: dict[str, str] = {}
        self.looked: dict[int, float] = {}
        # Prévenus d'un téléchargement terminé, de sorties en ligne et d'un passage à la télé
        self.on_done = lambda ep_id: None
        self.on_new = lambda ep_ids: None
        self.on_air = lambda row: None
        self.on_plan = lambda rows: None
        self.reminder = lambda: "15"
        self.airings = Airings(store, lambda: self.catalog)

    def start(self):
        for target in (self._schedule, self._download):
            threading.Thread(target=target, daemon=True, name=target.__name__).start()

    def stop(self):
        self.stopping = True
        self.wake.set()
        if self.process:
            self.process.terminate()

    # Dossiers
    def folder(self, path) -> Path:
        """Dossier demandé, seulement s'il est dans un emplacement autorisé."""
        p = Path(path or "/").resolve()
        if not any(p == r.resolve() or r.resolve() in p.parents for r in self.roots):
            raise CatalogError("Dossier hors des emplacements autorisés")
        return p

    def vanished(self, folder: Path) -> bool:
        """Dossier supprimé, par exemple par un serveur multimédia qui l'a vidé, et que l'app peut recréer.

        À ne pas confondre avec un partage réseau absent : écrire à sa place remplirait le disque du système.
        Il faut donc que le dossier parent soit bien là : inscriptible, et soit monté, soit non vide."""
        parent, roots = folder.parent, [r.resolve() for r in self.roots]
        try:
            if folder.exists() or parent in roots or not parent.is_dir() or not os.access(parent, os.W_OK):
                return False
            inside = [p for p in (parent, *parent.parents) if any(r in p.parents for r in roots)]
            return any(os.path.ismount(p) for p in inside) or any(parent.iterdir())
        except OSError:
            return False

    def starts(self, row, now=None):
        """Heure prévue d'un téléchargement en attente ; None s'il peut partir tout de suite."""
        now = now or datetime.now()
        at = max(now, datetime.fromtimestamp(row["next_try"]))
        if not row["urgent"]:
            at = opening(self.store.settings()["window"], at)
        return at.timestamp() if at > now else None

    def next_start(self, sub_id):
        """Heure prévue du premier téléchargement en attente d'un abonnement."""
        found = [self.starts(r) for r in self.store.rows("SELECT next_try, urgent FROM episodes WHERE sub_id=? AND status='attente'", sub_id)]
        return None if None in found else min(found, default=None)

    def note(self, kind, row, level="info", **data):
        """Action du journal qui concerne un épisode."""
        item = json.loads(row["data"])
        self.store.note(kind, row["series"] or item["program"], item["title"], level, season=row["season"], episode=row["episode"], **data)

    # yt-dlp
    @property
    def library(self):
        return self.data / "yt-dlp"

    def env(self):
        env = os.environ | {"PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8"}
        for secret in ("SUPERVISOR_TOKEN", "NIDOREPLAY_PASSWORD", "MQTT_PASSWORD"):
            env.pop(secret, None)
        if self.library.is_dir():
            env["PYTHONPATH"] = str(self.library)
        return env

    def version(self):
        """Version de yt-dlp, lue dans ses fichiers : pas de programme à lancer."""
        spec = importlib.util.find_spec("yt_dlp")
        for folder in (self.library / "yt_dlp", *(Path(p) for p in (spec.submodule_search_locations or [] if spec else []))):
            try:
                return re.search(r"^__version__ = ['\"](.+?)['\"]", (folder / "version.py").read_text(encoding="utf-8"), re.M)[1]
            except (OSError, TypeError):
                continue
        return ""

    def works(self) -> bool:
        try:
            return subprocess.run([*self.command, "--version"], capture_output=True, timeout=120, env=self.env()).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False

    def update_tool(self):
        """Installe la dernière version de yt-dlp publiée sur PyPI, à côté de celle livrée avec l'app."""
        new, old = self.data / "yt-dlp-new", self.data / "yt-dlp-old"
        with self.tool_lock:
            if self.process:
                raise CatalogError("Attendez la fin du téléchargement en cours")
            shutil.rmtree(new, ignore_errors=True)
            try:
                with httpx.Client(timeout=60, follow_redirects=True) as web:
                    found = web.get(PYPI).raise_for_status().json()
                    if found["info"]["version"] == self.version():
                        return self.version()
                    wheel = next(u for u in found["urls"] if u["filename"].endswith("-none-any.whl"))
                    data = web.get(wheel["url"]).raise_for_status().content
                if hashlib.sha256(data).hexdigest() != wheel["digests"]["sha256"]:
                    raise ValueError("empreinte inattendue")
                with zipfile.ZipFile(io.BytesIO(data)) as box:
                    box.extractall(new, [n for n in box.namelist() if n.startswith("yt_dlp") and ".data/" not in n])
            except (httpx.HTTPError, OSError, ValueError, KeyError, StopIteration, zipfile.BadZipFile) as err:
                log.warning("Mise à jour de yt-dlp : %s", err)
                shutil.rmtree(new, ignore_errors=True)
                raise CatalogError("La mise à jour de yt-dlp a échoué, la version actuelle reste en place") from err
            shutil.rmtree(old, ignore_errors=True)
            if self.library.exists():
                self.library.rename(old)
            new.rename(self.library)
            if not self.works():
                shutil.rmtree(self.library, ignore_errors=True)
                if old.exists():
                    old.rename(self.library)
                raise CatalogError("La nouvelle version de yt-dlp ne démarre pas, l'ancienne reste en place")
            shutil.rmtree(old, ignore_errors=True)
        return self.version()

    def playlist(self, url):
        try:
            r = subprocess.run([*self.command, "--ignore-config", "--flat-playlist", "-J", "--", url], capture_output=True, text=True,
                               timeout=120, env=self.env())
            data = json.loads(r.stdout)
        except (OSError, ValueError, subprocess.TimeoutExpired) as err:
            raise CatalogError("Arte : la liste des épisodes n'a pas pu être lue") from err
        return [e for e in (data or {}).get("entries") or [] if e]

    # Abonnements
    def listing(self, sub):
        if sub["kind"] == "tv":  # suivi à la télé seulement : pas de catalogue
            return []
        if sub["kind"] == "search":
            # Les vidéos trouvées, plus tous les épisodes des programmes dont le titre correspond.
            found, _ = self.catalog.search(sub["ref"], [sub["source"]] if sub["source"] != "all" else None)
            words = norm(sub["ref"]).split()
            hits = [i for i in found if all(w in norm(f"{i.get('program', '')} {i['title']}") for w in words)]
            out = {}
            for show in [i for i in hits if i["kind"] == "program"][:5]:
                for i in self.catalog.episodes(show["source"], show["ref"]):
                    out.setdefault((i["source"], i["id"]), i | {"program": i["program"] or show["title"]})
            for i in hits:
                if i["kind"] == "video":
                    out.setdefault((i["source"], i["id"]), i)
            return list(out.values())
        return self.catalog.episodes(sub["source"], sub["ref"])

    def preview(self, sub):
        """Ce que donnerait l'abonnement : (épisode, retenu, à télécharger au premier passage, déjà dans le dossier)."""
        items = newest(self.listing(sub))
        shortest = self.store.settings()["min_minutes"]
        kept = [i for i in items if matches(sub, i, shortest)]
        first = {"all": kept, "last": kept[:sub["last"]], "new": []}[sub["pick"]]
        chosen, known = {id(i) for i in first}, {id(i) for i in kept}
        names = [f.stem for f in self.owned(sub)]
        rows = []
        for i in items:
            here = has(names, i, sub["name"])
            rows.append((i, id(i) in known, id(i) in chosen and not here, here))
        return rows

    def owned(self, sub):
        folder = sub["folder"] or self.store.settings()["folder"]
        return owned(self.folder(folder), sub["name"]) if folder else []

    def target(self, base, series, season, episode, day, title) -> Path:
        """Chemin d'un épisode, sans extension, dans le dossier de la série."""
        path = plex_path(series, season, episode, day, title)
        return show_dir(base, series or title).joinpath(*path.parts[1:])

    def media(self, sub):
        """Contenu du dossier de la série, du plus récent au plus ancien."""
        folder = sub["folder"] or self.store.settings()["folder"]
        if not folder:
            raise CatalogError("Aucun dossier de destination choisi")
        base = self.folder(folder)
        if not base.is_dir() and not self.vanished(base):
            raise CatalogError("Dossier introuvable : le partage du NAS est-il monté ?")
        show, files = show_dir(base, sub["name"]), []
        for f in self.owned(sub):
            try:
                info = f.stat()
            except OSError:
                continue
            files.append(self._describe(f, info, (show, base)))
        files.sort(key=lambda f: (f["date"], f["name"]), reverse=True)
        return {"path": str(show), "exists": show.is_dir(), "files": files, "size": sum(f["size"] for f in files)}

    def key(self, path) -> str:
        """Identifiant d'une vidéo dans l'adresse de lecture, à la place de son chemin."""
        key = hashlib.sha256(str(path).encode()).hexdigest()[:24]
        self.keys[key] = str(path)
        return key

    def _describe(self, f, info, tops):
        return {"path": str(f), "name": f.name, "size": info.st_size, "date": info.st_mtime, "folder": "" if f.parent in tops else f.parent.name,
                "key": self.key(f)}

    def bases(self) -> list[Path]:
        """Tous les dossiers de destination utilisés, y compris ceux qui ne sont plus dans les réglages."""
        paths = [self.store.settings()["folder"], *self.store.get("bases", []), *(s["folder"] for s in self.store.subs()),
                 *(r["folder"] for r in self.store.rows("SELECT DISTINCT folder FROM episodes WHERE file<>'' OR tries>0"))]
        out = []
        for path in dict.fromkeys(p for p in paths if p):
            try:
                out.append(self.folder(path))
            except CatalogError:
                continue
        return list(dict.fromkeys(out))

    def contents(self):
        """Tout ce qui occupe le disque : dossiers des séries suivies ou téléchargées, même sans abonnement, et restes de téléchargements."""
        groups, seen = {}, set()

        def add(show, name, files, followed=False):
            group = groups.setdefault(str(show), {"name": name, "path": str(show), "followed": False, "files": []})
            group["followed"] = group["followed"] or followed
            for f in files:
                try:
                    info = f.stat()
                except OSError:
                    continue
                if str(f) not in seen:
                    seen.add(str(f))
                    group["files"].append(self._describe(f, info, (show, show.parent)))

        for sub in self.store.subs():
            try:
                base = self.folder(sub["folder"] or self.store.settings()["folder"])
            except CatalogError:
                continue
            add(show_dir(base, sub["name"]), sub["name"], owned(base, sub["name"]), True)
        for row in self.store.rows("SELECT file, series, data FROM episodes WHERE file<>''"):
            name = row["series"] or json.loads(row["data"])["program"]
            try:
                file = self.folder(row["file"])
            except CatalogError:
                continue
            home = next((p for p in file.parents if norm(name) and norm(p.name) == norm(name) and p.is_dir()), None)
            if not home:
                add(file.parent, name or file.parent.name, [file])
            elif str(home) not in groups:
                add(home, name, owned(home, name))
        shows = [g | {"size": sum(f["size"] for f in g["files"])} for g in groups.values() if g["files"]]
        for g in shows:
            g["files"].sort(key=lambda f: (f["date"], f["name"]), reverse=True)
        shows.sort(key=lambda g: g["size"], reverse=True)
        disks = {}
        for base in (b for b in self.bases() if b.is_dir()):
            usage = shutil.disk_usage(base)
            disks.setdefault((usage.total, usage.free), {"path": str(base), "free": usage.free})
        return {"shows": shows, "size": sum(g["size"] for g in shows), "count": sum(len(g["files"]) for g in shows), "disks": list(disks.values()),
                "missing": [str(b) for b in self.bases() if not b.is_dir() and not self.vanished(b)],
                "vanished": [str(b) for b in self.bases() if self.vanished(b)], "leftovers": self.leftovers()}

    def leftovers(self):
        """Fichiers de travail qu'aucun téléchargement en attente ou en cours ne reprendra."""
        busy = {r["id"] for r in self.store.rows("SELECT id FROM episodes WHERE status IN ('attente', 'encours')")}
        if self.current:
            busy.add(self.current["id"])
        out = []
        for base in self.bases():
            try:
                works = [d for d in (base / ".nidoreplay").iterdir() if d.name.isdigit() and int(d.name) not in busy and d.is_dir() and not d.is_symlink()]
                for d in works:
                    row = self.store.episode(int(d.name))
                    title = json.loads(row["data"])["title"] if row else ""
                    out.append({"path": str(d), "title": title, "size": sum(f.stat().st_size for f in d.rglob("*") if f.is_file())})
            except OSError:
                continue
        return out

    def clean(self):
        """Efface les restes de téléchargements."""
        lost = self.leftovers()
        for left in lost:
            self._drop(Path(left["path"]))
        if lost:
            self.store.note("clean", size=sum(x["size"] for x in lost))
        return self.leftovers()

    @staticmethod
    def _drop(work):
        shutil.rmtree(work, ignore_errors=True)
        try:
            work.parent.rmdir()  # seulement s'il est vide
        except OSError:
            pass

    def _drop_work(self, row):
        try:
            self._drop(self.folder(row["folder"] or self.store.settings()["folder"]) / ".nidoreplay" / str(row["id"]))
        except CatalogError:
            pass

    def whereabouts(self, row) -> str:
        """Où est le fichier d'un épisode téléchargé : "" (à sa place, ou retrouvé), "away" (dossier injoignable) ou "gone"."""
        file = Path(row["file"])
        if file.exists():
            if row["gone"]:
                self.store.run("UPDATE episodes SET gone=NULL WHERE id=?", row["id"])
            return ""
        folder = row["folder"] or self.store.settings()["folder"]
        if folder and not Path(folder).is_dir():
            return self._lost(row) if self.vanished(Path(folder)) else "away"
        # Parcourir un partage réseau est lent, et la page se rafraîchit souvent : une recherche toutes les cinq minutes au plus.
        if time.time() - self.looked.get(row["id"], 0) < 300:
            return "gone"
        self.looked[row["id"]] = time.time()
        found = self._find(row, file, folder)
        if not found:
            return self._lost(row)
        self.note("moved", row, file=str(found))
        log.info("Déplacé : %s est maintenant %s", file, found)
        # Sans passer par ep_set : la date de téléchargement ne change pas.
        self.store.run("UPDATE episodes SET file=?, gone=NULL WHERE id=? AND file=?", str(found), row["id"], row["file"])
        row["file"] = str(found)
        self.looked.pop(row["id"], None)
        return ""

    def _lost(self, row) -> str:
        """Fichier supprimé par un autre logiciel : noté une seule fois dans le journal."""
        if not row["gone"]:
            self.store.run("UPDATE episodes SET gone=? WHERE id=?", time.time(), row["id"])
            self.note("gone", row, file=row["file"])
        return "gone"

    def _find(self, row, file, folder):
        """Fichier déplacé ou renommé dans le dossier de sa série : même nom, sinon même épisode."""
        item = json.loads(row["data"])
        name = row["series"] or item["program"]
        shows = [Path(folder), *(p for p in file.parents if norm(name) and norm(p.name) == norm(name) and p.is_dir())]
        taken = {r["file"] for r in self.store.rows("SELECT file FROM episodes WHERE status='fait' AND id<>?", row["id"])}
        try:
            files = [f for show in shows if str(show) != "." for f in owned(self.folder(show), name) if str(f) not in taken]
        except CatalogError:
            return None
        item |= {"season": row["season"], "episode": row["episode"], "day": row["day"]}
        return next((f for f in files if f.name == file.name), None) or next((f for f in files if has([f.stem], item, name)), None)

    def video(self, key) -> Path:
        if key not in self.keys:  # après un redémarrage
            self.contents()
        path = self.folder(self.keys[key]) if key in self.keys else None
        if not path or path.suffix.lower() not in OWNED or not path.is_file():
            raise CatalogError("Vidéo introuvable : elle a peut-être été supprimée")
        return path

    def delete_video(self, key):
        """Supprime une vidéo vue dans la bibliothèque, avec ou sans abonnement."""
        path = self.video(key)
        mine = self.store.rows("SELECT id FROM episodes WHERE file=? AND status='fait'", str(path))
        if mine:
            return self.delete(mine[0]["id"])
        for sub in self.store.subs():
            if path in self.owned(sub):
                return self.delete_media(sub, str(path))
        self._erase(path, self._home(path))
        self.store.note("deleted", file=str(path))
        return None

    def _home(self, path):
        """Dossier de destination qui contient cette vidéo : lui n'est jamais supprimé, même vide."""
        return max((b for b in self.bases() if b in path.parents), key=lambda b: len(b.parts), default=path.parent)

    def delete_media(self, sub, path):
        """Supprime une vidéo du dossier de la série, même déposée par un autre outil."""
        media = next((f for f in self.owned(sub) if str(f) == path), None)
        if not media:
            raise CatalogError("Vidéo introuvable dans le dossier de la série")
        mine = self.store.rows("SELECT id FROM episodes WHERE file=? AND status='fait'", path)
        if mine:
            return self.delete(mine[0]["id"])
        self._erase(media, self.folder(sub["folder"] or self.store.settings()["folder"]))
        self.store.note("deleted", sub["name"], file=path)
        # Supprimé volontairement : « Rattraper » ne doit pas le reprendre.
        for row in self.store.rows("SELECT id, data FROM episodes WHERE sub_id=? AND status='ignore'", sub["id"]):
            if has([media.stem], json.loads(row["data"]), sub["name"]):
                self.store.ep_set(row["id"], status="supprime", message="")
        return None

    def catch_up(self, sub_id, count):
        """Reprend, parmi les derniers épisodes en ligne, ceux qui manquent. Un épisode déjà téléchargé puis supprimé ne manque pas."""
        self.check(sub_id, manual=True)
        sub = self.store.subs(sub_id)[0]
        latest = [i for i, kept, *_ in self.preview(sub) if kept][:count]
        names, added = [f.stem for f in self.owned(sub)], 0
        for i in latest:
            row = self.store.rows("SELECT id, status, message FROM episodes WHERE source=? AND video_id=?", i["source"], i["id"])
            if row and row[0]["status"] in ("ignore", "annule", "erreur") and row[0]["message"] != "Rediffusion" and not has(names, i, sub["name"]):
                self.store.ep_set(row[0]["id"], status="attente", tries=0, next_try=0, message="", folder=sub["folder"], series=sub["name"], sub_id=sub_id)
                added += 1
        if added:
            self.store.note("catchup", sub["name"], n=added)
        self.wake.set()
        return added

    def check(self, sub_id, manual=False):
        with self.check_lock:
            found = self.store.subs(sub_id)
            if not found:
                return 0
            sub = found[0]
            self.checking = sub["name"]
            self.store.sub_set(sub_id, last_try=time.time())
            try:
                items = self.preview(sub)
            except CatalogError as err:
                if manual or sub["message"] != str(err):  # une panne qui dure n'est notée qu'une fois
                    self.store.note("check", sub["name"], level="error", manual=manual, error=str(err))
                self.store.sub_set(sub_id, message=str(err))
                raise
            finally:
                self.checking = ""
            added, fresh, numbers = 0, [], []
            for item, kept, chosen, here in items:
                if not kept:
                    # Gardé en mémoire : assouplir un critère plus tard ne lance pas tout l'historique.
                    if not is_extract(item) and not (item["day"] and item["day"] > datetime.now().date().isoformat()):
                        self.store.add_episode(item, "ignore", sub_id, sub["folder"], sub["name"], message="Écarté par les critères")
                    continue
                wanted = sub["download"] and (chosen or bool(sub["last_ok"])) and not here
                again = item["episode"] and self.store.rows(
                    "SELECT 1 FROM episodes WHERE sub_id=? AND season IS ? AND episode=? AND NOT (source=? AND video_id=?)",
                    sub_id, item["season"], item["episode"], item["source"], item["id"])
                status = "attente" if wanted and not again else "ignore"
                note = "" if status == "attente" else "Rediffusion" if again else "Déjà dans le dossier" if here else "Déjà en ligne avant l'abonnement" if sub["download"] or not sub["last_ok"] else "Nouvelle sortie, non téléchargée"
                if self.store.add_episode(item, status, sub_id, sub["folder"], sub["name"], message=note):
                    if status == "attente":
                        added += 1
                        numbers.append([item["season"], item["episode"], item["title"]])
                    if sub["last_ok"] and not again and not here:
                        fresh.append(item)
            if fresh and sub["alert_new"]:
                self.on_new([self.store.rows("SELECT id FROM episodes WHERE source=? AND video_id=?", i["source"], i["id"])[0]["id"] for i in fresh])
            empty = "" if items or sub["kind"] == "tv" else "Aucun épisode en ligne pour le moment"
            self.store.sub_set(sub_id, last_ok=time.time(), message=empty)
            log.info("%s : %d épisode(s) en ligne, %d à télécharger", sub["name"], len(items), added)
            if sub["kind"] != "tv":
                self.store.note("check", sub["name"], manual=manual, online=len(items), added=added, episodes=numbers[:10], start=self.next_start(sub_id) if added else None)
            self.wake.set()
            return added

    def due(self, sub, now):
        times = sub["times"] or self.store.settings()["times"]
        slot = last_due(times, sub["days"], now)
        late = not sub["last_ok"] or (slot and slot.timestamp() > sub["last_ok"])
        return bool(late and now.timestamp() - sub["last_try"] > RETRY)

    def _schedule(self):
        while not self.stopping:
            for sub in self.store.subs():
                if sub["enabled"] and self.due(sub, datetime.now().astimezone()):
                    try:
                        self.check(sub["id"])
                    except CatalogError as err:
                        log.warning("%s : %s", sub["name"], err)
                    except Exception:
                        log.exception("Vérification de %s", sub["name"])
                        self.store.sub_set(sub["id"], message="Erreur inattendue, voir le journal")
            try:
                self._watch_tv()
            except CatalogError as err:
                log.warning("Guide TV : %s", err)
            except Exception:
                log.exception("Passages à la télé")
            time.sleep(20)

    def _watch_tv(self):
        if not any(s["enabled"] for s in self.store.subs()):
            return
        if time.time() - self.airings.tried > GUIDE_RETRY:
            self.airings.refresh()
        for rows in self.airings.planned():
            self.on_plan(rows)
        for row in self.airings.due(self.reminder()):
            self.on_air(row)

    # Téléchargements
    def pick(self, now=None):
        now = now or datetime.now()
        open_ = in_window(self.store.settings()["window"], now)
        rows = self.store.rows("SELECT * FROM episodes WHERE status='attente' AND next_try<=? AND (urgent=1 OR ?) "
                               "ORDER BY urgent DESC, day IS NULL, day, episode, id LIMIT 1", now.timestamp(), int(open_))
        return rows[0] if rows else None

    def expects(self, series) -> bool:
        """D'autres épisodes de cette série vont-ils être téléchargés dans la foulée ?"""
        open_ = in_window(self.store.settings()["window"], datetime.now())
        return bool(self.store.rows("SELECT 1 FROM episodes WHERE series=? AND (status='encours' OR (status='attente' AND next_try<=? AND "
                                    "(urgent=1 OR ?))) LIMIT 1", series, time.time(), int(open_)))

    def _download(self):
        while not self.stopping:
            row = self.pick()
            if not row:
                self.wake.wait(20)
                self.wake.clear()
                continue
            try:
                self.fetch(row)
            except Exception as err:
                log.exception("Téléchargement %s", row["id"])
                self.fail(row, f"Erreur inattendue : {type(err).__name__}")

    def fail(self, row, message, final=False):
        tries = row["tries"] + 1
        again = not final and tries < TRIES
        self.note("failed", row, "warn" if again else "error", error=message, retry=time.time() + 3600 * tries if again else None)
        self.store.ep_set(row["id"], status="attente" if again else "erreur", tries=tries, message=message,
                          next_try=time.time() + 3600 * tries if again else 0)
        if not again:
            self._drop_work(row)

    def cancel(self, ep_id, quiet=False):
        with self.store.lock:
            row = self.store.episode(ep_id)
            if row and row["status"] in ("attente", "encours", "erreur"):
                self.store.ep_set(ep_id, status="annule", message="")
                if not quiet:
                    self.note("cancelled", row)
                if row["status"] != "encours":  # sinon, le téléchargement interrompu nettoie lui-même
                    self._drop_work(row)
        current, process = self.current, self.process
        if current and current["id"] == ep_id and process:
            process.terminate()

    def _erase(self, media, base):
        try:
            if media.is_file():
                media.unlink()
            for srt in media.parent.glob("*.srt") if media.parent.is_dir() else []:
                if srt.name in (f"{media.stem}.srt", f"{media.stem}.fr.srt"):
                    srt.unlink()
            for parent in media.parents:  # dossiers de saison et de série devenus vides
                if base not in parent.parents:
                    break
                parent.rmdir()
        except OSError as err:
            if media.exists():
                log.warning("Suppression de %s : %s", media, err)
                raise CatalogError("Suppression refusée : le dossier est-il accessible en écriture ?") from err
        log.info("Supprimé : %s", media)

    def delete(self, ep_id):
        """Supprime le fichier et ses sous-titres. L'épisode reste connu : il ne sera pas repris."""
        self.cancel(ep_id, quiet=True)
        row = self.store.episode(ep_id)
        if row and row["file"]:
            path = self.folder(row["file"])
            there = path.is_file()
            self._erase(path, self._home(path))
            self.note("deleted" if there else "removed", row, file=row["file"])
        elif row:
            self.note("removed", row)
        self.store.ep_set(ep_id, status="supprime", message="")

    def fetch(self, row):
        item, settings = json.loads(row["data"]), self.store.settings()
        try:
            base = self.folder(row["folder"] or settings["folder"])
        except CatalogError as err:
            return self.fail(row, str(err), final=True)
        if self.vanished(base):
            try:
                base.mkdir()
            except OSError:
                return self.fail(row, "Écriture refusée dans le dossier")
            log.info("Dossier recréé : %s", base)
            self.store.note("folder", row["series"], file=str(base))
        if not base.is_dir():
            return self.fail(row, "Dossier introuvable : le partage du NAS est-il monté ?")
        if shutil.disk_usage(base).free < settings["min_free_gb"] * 1e9:
            return self.fail(row, f"Moins de {settings['min_free_gb']} Go libres dans le dossier")
        try:
            url = self.catalog.address(item)
        except CatalogError as err:
            return self.fail(row, str(err))
        # À côté de la destination : la carte SD n'est pas sollicitée et le déplacement final est immédiat.
        work = base / ".nidoreplay" / str(row["id"])
        try:
            work.mkdir(parents=True, exist_ok=True)
            if str(base) not in self.store.get("bases", []):
                self.store.set("bases", [*self.store.get("bases", []), str(base)])
        except OSError:
            return self.fail(row, "Écriture refusée dans le dossier")
        high = settings["height"]
        args = [*self.command, "--ignore-config", "--no-playlist", "--newline", "--no-colors", "--write-info-json", "--no-mtime",
                "-f", f"bv*[height<=?{high}]+ba/b[height<=?{high}]/b", "--merge-output-format", "mp4", "--concurrent-fragments", "3",
                # Toujours un MP4, sans perte ; à définition égale, H.264 et AAC, les plus largement lus.
                "--remux-video", "mp4", "-S", "lang,quality,res,fps,hdr:12,vcodec:h264,acodec:aac",
                "--retries", "5", "--fragment-retries", "10", "-P", str(work), "-o", "video.%(ext)s", "--progress-template",
                "download:@@%(progress.downloaded_bytes)s|%(progress.total_bytes,progress.total_bytes_estimate)s|%(progress.speed)s"]
        owner = self.store.subs(row["sub_id"]) if row["sub_id"] and not row["urgent"] else []
        shortest = (owner[0]["min_minutes"] or settings["min_minutes"]) if owner else 0
        if shortest:
            args += ["--match-filters", f"duration>=?{shortest * 60}"]
        if settings["subtitles"]:
            args += ["--write-subs", "--sub-langs", "fr.*", "--convert-subs", "srt"]
        with self.tool_lock:
            with self.store.lock:
                fresh = self.store.episode(row["id"])
                if not fresh or fresh["status"] != "attente":
                    self._drop(work)
                    return None
                self.store.ep_set(row["id"], status="encours", message="")
            self.note("begin", row, manual=bool(row["urgent"]))
            began = time.time()
            self.current = {"id": row["id"], "percent": None, "speed": None}
            self.process = subprocess.Popen([*args, "--", url], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                                            env=self.env(), stdin=subprocess.DEVNULL)
        tail = deque(maxlen=30)
        try:
            for line in self.process.stdout:
                self._line(line.strip(), tail)
            code = self.process.wait()
        finally:
            self.process, self.current = None, None
        now = self.store.episode(row["id"])
        if not now or now["status"] != "encours":  # annulé pendant le téléchargement
            self._drop(work)
            return None
        text = "\n".join(tail)
        if code:
            if self.stopping:
                return None
            if "DRM" in text:
                self._drop(work)
                self.note("failed", row, "error", error="Replay protégé par DRM : téléchargement impossible", retry=None)
                return self.store.ep_set(row["id"], status="drm", message="Replay protégé par DRM : téléchargement impossible")
            log.warning("yt-dlp, épisode %s : %s", row["id"], text[-1500:])
            errors = [x for x in tail if x.startswith("ERROR:")]
            return self.fail(row, re.sub(r"^ERROR:\s*(\[[^\]]+\]\s*)?", "", errors[-1])[:300] if errors else "yt-dlp a échoué, voir le journal")
        return self._store(row, item, base, work, text, began)

    def _line(self, line, tail):
        if not line.startswith("@@"):
            if line:
                tail.append(line)
            return
        done, total, speed = ([*line[2:].split("|"), "", ""])[:3]

        def number(x):
            try:
                return float(x)
            except ValueError:
                return None
        done, total = number(done), number(total)
        if self.current is not None:
            self.current.update(percent=min(100, round(100 * done / total)) if done and total else None, speed=number(speed))

    def _store(self, row, item, base, work, text="", began=None):
        files = [f for f in work.iterdir() if f.suffix in VIDEO]
        if not files and "does not pass filter" in text:
            self._drop(work)
            self.note("skipped", row, error="Trop court : extrait ou bande-annonce")
            return self.store.ep_set(row["id"], status="ignore", message="Trop court : extrait ou bande-annonce")
        if not files:
            return self.fail(row, "Aucun fichier vidéo produit")
        media = max(files, key=lambda f: f.stat().st_size)
        info = {}
        try:
            info = json.loads((work / "video.info.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        season, episode = row["season"] or info.get("season_number"), row["episode"] or info.get("episode_number")
        day = row["day"]
        if not day and re.fullmatch(r"\d{8}", str(info.get("upload_date") or "")):
            day = f"{info['upload_date'][:4]}-{info['upload_date'][4:6]}-{info['upload_date'][6:]}"
        target = self.target(base, row["series"] or item["program"] or info.get("series"), season, episode, day, numbering(item["title"])[2])
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            final, n = target.with_name(target.name + media.suffix), 2
            while final.exists():
                final, n = target.with_name(f"{target.name} ({n}){media.suffix}"), n + 1
            for sub in work.glob("video.*.srt"):
                shutil.move(sub, final.with_name(f"{final.name[:-len(media.suffix)]}.fr.srt"))
            size = media.stat().st_size
            shutil.move(media, final)
        except OSError as err:
            log.warning("Rangement : %s", err)
            return self.fail(row, "Impossible de ranger le fichier dans le dossier")
        self._drop(work)
        self.store.ep_set(row["id"], status="fait", file=str(final), size=size, message="", season=season, episode=episode, day=day, done=time.time(), gone=None)
        self.note("done", row | {"season": season, "episode": episode}, file=str(final), size=size, seconds=round(time.time() - began) if began else None)
        log.info("Téléchargé : %s", final)
        self.on_done(row["id"])
        return None
