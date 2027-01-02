"""Serveur web : API JSON et page unique."""

from __future__ import annotations

import functools
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import shutil
import time
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal

import httpx
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field, StringConstraints

from . import VERSION
from .airing import REMINDERS, same
from .catalog import CHANNELS, Catalog, CatalogError, channel_support, is_extract, norm
from .engine import OWNED, Engine, next_due, safe, subtitles, to_vtt
from .notify import Notifier
from .servers import Servers
from .store import Store

logging.basicConfig(level=os.environ.get("LOG_LEVEL", "info").upper(), format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
logging.getLogger("httpx").setLevel(logging.WARNING)

DATA = Path(os.environ.get("NIDOREPLAY_DATA", "/data"))
ROOTS = [r for r in os.environ.get("NIDOREPLAY_ROOTS", os.pathsep.join(("/media", "/share"))).split(os.pathsep) if r]
WEB = Path(__file__).parent / "web"
# Icônes et manifeste, qui permettent d'installer la page sur un téléphone : lisibles sans connexion.
ASSETS = {"manifest.webmanifest": "application/manifest+json", "icon.svg": "image/svg+xml", "sw.js": "text/javascript", **{p.name: "image/png" for p in WEB.glob("icon-*.png")}}
INGRESS_PEER = "172.30.32.2"
ADDON = bool(os.environ.get("SUPERVISOR_TOKEN"))
# L'image est la même sur dev et main : la configuration de dev annonce la branche.
DEV = os.environ.get("NIDOBYTE_BRANCH") == "dev"
PASSWORD = os.environ.get("NIDOREPLAY_PASSWORD", "")
# Fenêtre de l'application Windows, qui fournit choose_folder, open_video, notify, starts_alone et start_alone. None partout ailleurs.
DESKTOP = None

store: Store
engine: Engine
catalog: Catalog
notifier: Notifier
servers: Servers
_failures: list[float] = []


@asynccontextmanager
async def lifespan(_app):
    global store, engine, catalog, notifier, servers
    DATA.mkdir(parents=True, exist_ok=True)
    store = Store(str(DATA / "nidoreplay.db"))
    if not store.get("cookie_key"):
        store.set("cookie_key", secrets.token_hex(32))
    catalog = Catalog()
    engine = Engine(store, catalog, DATA, [*ROOTS, *(store.get("places", []) if DESKTOP else [])])
    catalog.sources["arte"].playlist = engine.playlist
    notifier = Notifier(store, DEV)
    if DESKTOP:
        notifier.desktop = DESKTOP.notify
    servers = Servers(store)
    servers.expects = engine.expects

    def finished(ep_id):
        notifier.episode(ep_id)
        servers.done(store.episode(ep_id))
    engine.on_done, engine.on_new, engine.on_plan, engine.on_air = finished, notifier.new, notifier.plan, notifier.air
    engine.reminder = lambda: notifier.config()["reminder"]
    notifier.expects = engine.expects
    notifier.upcoming = engine.airings.upcoming
    if os.environ.get("NIDOREPLAY_NO_WORKER") != "1":
        engine.start()
        notifier.start()
        servers.start()
    if not ADDON and not PASSWORD:
        logging.warning("NIDOREPLAY_PASSWORD n'est pas défini : l'accès est refusé.")
    store.note("started", version=VERSION)
    logging.info("NidoReplay %s démarré, yt-dlp %s", VERSION, engine.version() or "introuvable")
    yield
    engine.stop()
    notifier.stop()
    servers.stop()


app = FastAPI(title="NidoReplay", version=VERSION, lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@functools.lru_cache(maxsize=1)
def _signature(key: str, password: str) -> str:
    # Calcul volontairement lent, fait une seule fois : un cookie volé n'aide pas à retrouver le mot de passe.
    return hashlib.scrypt(password.encode(), salt=bytes.fromhex(key), n=2**14, r=8, p=1, dklen=32).hex()


def _cookie() -> str:
    # Le mot de passe entre dans la signature : le changer déconnecte tout le monde.
    return _signature(store.get("cookie_key"), PASSWORD)


def _ingress(request: Request) -> bool:
    """Requête du proxy Ingress, que Home Assistant a déjà authentifiée. En Docker, cette adresse ne prouve rien."""
    return ADDON and bool(request.client) and request.client.host == INGRESS_PEER


def _allowed(request: Request) -> bool:
    if _ingress(request):
        return True
    return bool(PASSWORD) and hmac.compare_digest(request.cookies.get("nidoreplay", ""), _cookie())


@app.middleware("http")
async def guard(request: Request, call_next):
    public = request.url.path in ("/", "/api/login", "/api/health") or request.url.path[1:] in ASSETS
    if not public and not _allowed(request):
        return JSONResponse({"detail": "Connexion nécessaire"}, 401)
    # Un formulaire d'un autre site ne peut pas ajouter cet en-tête.
    if request.method != "GET" and request.headers.get("x-nidoreplay") != "1":
        return JSONResponse({"detail": "Requête refusée"}, 403)
    response = await call_next(request)
    response.headers.update({
        "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "Cache-Control": "no-store",
        "Content-Security-Policy": "default-src 'none'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; "
                                   "connect-src 'self'; media-src 'self'; img-src 'self' data: https:; manifest-src 'self'; worker-src 'self'; base-uri 'none'; form-action 'none'"})
    if not _ingress(request):
        response.headers["X-Frame-Options"] = "DENY"
    return response


@app.exception_handler(CatalogError)
async def catalog_error(request, err):
    logging.warning("%s : %s", request.url.path, err)
    return JSONResponse({"detail": str(err)}, 400)


@app.get("/")
def index():
    return FileResponse(WEB / "index.html", media_type="text/html")


@app.get("/{name}", include_in_schema=False)
def asset(name: str):
    # Le nom du fichier vient de la liste, jamais de l'adresse demandée.
    for known, kind in ASSETS.items():
        if known == name:
            return FileResponse(WEB / known, media_type=kind)
    raise HTTPException(404, "Page introuvable")


@app.get("/api/health")
def health():
    return {"ok": True, "version": VERSION}


class Login(BaseModel):
    password: str = Field(max_length=500)


@app.post("/api/login")
def login(body: Login, request: Request, response: Response):
    if _ingress(request):
        return {"ok": True}
    _failures[:] = [t for t in _failures if time.time() - t < 300]
    if len(_failures) >= 10:
        raise HTTPException(429, "Trop d'essais, réessayez dans quelques minutes")
    if not PASSWORD:
        if ADDON:
            raise HTTPException(403, "Accès direct fermé : définissez l'option admin_password de l'add-on, ou ouvrez la page depuis Home Assistant")
        raise HTTPException(403, "Aucun mot de passe défini sur le serveur (NIDOREPLAY_PASSWORD)")
    if not hmac.compare_digest(body.password.encode(), PASSWORD.encode()):
        _failures.append(time.time())
        raise HTTPException(401, "Mot de passe incorrect")
    secure = request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
    response.set_cookie("nidoreplay", _cookie(), httponly=True, samesite="strict", secure=secure, max_age=90 * 86400)
    return {"ok": True}


# --- Modèles ------------------------------------------------------------------
Clock = Annotated[str, StringConstraints(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")]
Word = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class Sub(BaseModel):
    name: str = Field(min_length=1, max_length=150)
    kind: Literal["program", "search", "tv"]
    source: Literal["francetv", "arte", "all", "tv"]
    ref: str = Field(min_length=1, max_length=200)
    image: str | None = Field(None, max_length=1000, pattern=r"^https://")
    include: list[Word] = Field([], max_length=20)
    exclude: list[Word] = Field([], max_length=20)
    min_minutes: int = Field(0, ge=0, le=600)
    pick: Literal["new", "all", "last"] = "new"
    last: int = Field(5, ge=1, le=100)
    folder: str = Field("", max_length=500)
    times: list[Clock] = Field([], max_length=12)
    days: list[Annotated[int, Field(ge=0, le=6)]] = Field([], max_length=7)
    download: bool = True
    alert_plan: bool = False
    alert_air: bool = False
    alert_new: bool = False
    alert_done: bool = True
    reminder: Literal["", *REMINDERS] = ""
    tv_title: str = Field("", max_length=150)


class Settings(BaseModel):
    times: list[Clock] = Field(min_length=1, max_length=12)
    window: tuple[Clock | Literal[""], Clock | Literal[""]]
    folder: str = Field(max_length=500)
    height: Literal[540, 720, 1080, 2160]
    subtitles: bool
    min_free_gb: int = Field(ge=0, le=1000)
    min_minutes: int = Field(5, ge=0, le=600)


class Video(BaseModel):
    source: Literal["francetv", "arte"]
    id: str = Field(pattern=r"^[\w-]{1,80}$")
    url: str = Field("", max_length=200, pattern=r"^(|francetv:[\w-]+|https://www\.(france|arte)\.tv/[\w./-]+)$")
    title: str = Field(max_length=400)
    program: str = Field("", max_length=300)
    season: int | None = None
    episode: int | None = None
    day: str | None = Field(None, pattern=r"^\d{4}-\d\d-\d\d$")
    duration: int | None = None
    image: str | None = Field(None, max_length=1000)
    summary: str = Field("", max_length=1000)


class Order(BaseModel):
    video: Video
    folder: str = Field("", max_length=500)


class MediaPath(BaseModel):
    path: str = Field(min_length=1, max_length=1000)


class CatchUp(BaseModel):
    count: int = Field(ge=1, le=100)


class NewFolder(BaseModel):
    parent: str = Field(max_length=500)
    name: str = Field(min_length=1, max_length=100)


class Start(BaseModel):
    start: str = Field("", max_length=500)


class Enabled(BaseModel):
    enabled: bool


# --- État -----------------------------------------------------------------------
@app.get("/api/state")
def state():
    now, settings = datetime.now().astimezone(), store.settings()
    counts = {}
    for r in store.rows("SELECT sub_id, status, COUNT(*) n FROM episodes GROUP BY sub_id, status"):
        counts.setdefault(r["sub_id"], {})[r["status"]] = r["n"]
    subs = store.subs()
    for s in subs:
        due = next_due(s["times"] or settings["times"], s["days"], now) if s["enabled"] else None
        air = engine.airings.of(s)[:1]
        s |= {"counts": counts.get(s["id"], {}), "next": due.timestamp() if due and s["kind"] != "tv" else None, "air": air[0] if air else None,
              "start": engine.next_start(s["id"])}
    episodes = store.rows("""SELECT id, sub_id, data, folder, series, season, episode, day, status, urgent, message, file, size, next_try, created, updated, done, gone FROM episodes
                             WHERE status NOT IN ('ignore', 'supprime') ORDER BY CASE status WHEN 'encours' THEN 0 WHEN 'attente' THEN 1 ELSE 2 END,
                             CASE status WHEN 'attente' THEN -urgent ELSE -updated END, day IS NULL, day, episode, id LIMIT 200""")
    for e in episodes:
        place = engine.whereabouts(e) if e["status"] == "fait" else ""
        item = json.loads(e.pop("data"))
        e |= {"title": item["title"], "program": item["program"], "image": item["image"], "duration": item["duration"],
              "lost": place == "gone", "away": place == "away",
              "start": engine.starts(e) if e["status"] == "attente" else None}
        if e["status"] == "fait" and not place:
            e["key"] = engine.key(e["file"])
    return {"version": VERSION, "subs": subs, "episodes": episodes, "current": engine.current, "checking": engine.checking, "settings": settings,
            "channels": CHANNELS, "addon": ADDON, "desktop": bool(DESKTOP), "dev": DEV, "ready": bool(settings["folder"])}


# --- Catalogue ------------------------------------------------------------------
@app.get("/api/channels/{cid}/programs")
def programs(cid: str):
    return {"items": catalog.programs(cid)}


@app.get("/api/channels/{cid}/latest")
def latest(cid: str):
    if cid == "all":
        items, errors = catalog.latest_all()
        return {"items": _mark(items), "errors": errors}
    return {"items": _mark(catalog.latest(cid))}


@app.get("/api/search")
def search(q: str):
    q = q.strip()
    if len(q) < 2 or len(q) > 100:
        raise HTTPException(400, "Tapez au moins deux lettres")
    items, errors = catalog.search(q)
    return {"items": _mark(items), "errors": errors}


@app.get("/api/programs/{source}/{ref}")
def program_episodes(source: Literal["francetv", "arte"], ref: str):
    return {"items": _mark(catalog.episodes(source, ref))}


def _mark(items):
    known = {(r["source"], r["video_id"]): r["status"] for r in store.rows("SELECT source, video_id, status FROM episodes")}
    return [i | {"status": known.get((i["source"], i["id"])), "extract": is_extract(i)} if i["kind"] == "video" else i for i in items]


@app.get("/api/guide")
def guide(start: int, stop: int, refresh: bool = False):
    error = engine.airings.refresh(refresh)
    at = store.get("guide_at", 0)
    if not 0 < stop - start <= 2 * 86400:
        raise HTTPException(400, "Période invalide")
    rows = store.rows("SELECT * FROM guide WHERE stop>? AND start<? ORDER BY rank, start", start, stop)
    support, subs = {}, store.subs()
    for r in rows:
        r["sub"] = next((s["id"] for s in subs if same(s, norm(r["title"]))), None)
        r["support"] = support.setdefault(r["channel"], channel_support(r["channel"]))
    return {"items": rows, "at": at, "error": error}


# --- Abonnements ----------------------------------------------------------------
def _sub(body: Sub):
    data = body.model_dump()
    if data["kind"] == "tv":
        data |= {"source": "tv", "download": False, "alert_new": False}
    elif data["source"] == "tv":
        raise HTTPException(400, "Source inconnue")
    if data["kind"] == "program" and data["source"] == "all":
        raise HTTPException(400, "Source inconnue")
    if data["kind"] == "search" and not norm(data["ref"]):
        raise HTTPException(400, "Recherche vide")
    if data["folder"]:
        data["folder"] = str(engine.folder(data["folder"]))
    elif data["download"] and not store.settings()["folder"]:
        raise HTTPException(400, "Choisissez un dossier de destination")
    return data | {"times": sorted(set(data["times"])), "days": sorted(set(data["days"]))}


def _known(sub_id):
    found = store.subs(sub_id)
    if not found:
        raise HTTPException(404, "Abonnement introuvable")
    return found[0]


@app.post("/api/subs/preview")
def preview(body: Sub):
    data = body.model_dump()
    rows = engine.preview(data)
    folder = data["folder"] or store.settings()["folder"]
    sample = next((i for i, kept, *_ in rows if kept), None)
    path = engine.target(engine.folder(folder), data["name"], sample["season"], sample["episode"], sample["day"], sample["title"]) if sample and folder else ""
    return {"items": [i | {"kept": k, "first": f, "here": h} for i, k, f, h in rows[:200]], "total": len(rows), "kept": sum(k for _, k, *_ in rows),
            "first": sum(f for _, _, f, _ in rows), "path": f"{path}.mp4" if path else ""}


@app.post("/api/subs")
def add_sub(body: Sub):
    data = _sub(body)
    if any((s["kind"], s["source"], s["ref"]) == (data["kind"], data["source"], data["ref"]) for s in store.subs()):
        raise HTTPException(409, "Vous suivez déjà ce programme")
    sub_id = store.save_sub(data)
    try:
        store.note("sub", data["name"], action="add")
        added = engine.check(sub_id, manual=True)
    except CatalogError as err:  # l'abonnement reste : nouvel essai planifié
        return {"id": sub_id, "added": 0, "error": str(err)}
    return {"id": sub_id, "added": added, "start": engine.next_start(sub_id)}


@app.put("/api/subs/{sub_id}")
def edit_sub(sub_id: int, body: Sub):
    _known(sub_id)
    data = _sub(body)
    store.save_sub(data, sub_id)
    store.run("UPDATE episodes SET folder=?, series=? WHERE sub_id=? AND status IN ('attente','ignore','erreur')", data["folder"], data["name"], sub_id)
    store.note("sub", data["name"], action="edit")
    return {"id": sub_id}


@app.post("/api/subs/{sub_id}/enabled")
def enable_sub(sub_id: int, body: Enabled):
    sub = _known(sub_id)
    store.sub_set(sub_id, enabled=int(body.enabled))
    store.note("sub", sub["name"], action="resume" if body.enabled else "pause")
    return {"ok": True}


@app.post("/api/subs/{sub_id}/check")
def check_sub(sub_id: int):
    _known(sub_id)
    return {"added": engine.check(sub_id, manual=True), "start": engine.next_start(sub_id)}


@app.get("/api/media")
def media(name: str, folder: str = ""):
    """Contenu du dossier d'une série, avant même d'être abonné."""
    return engine.media({"name": name[:150], "folder": folder[:500]})


@app.get("/api/subs/{sub_id}/media")
def sub_media(sub_id: int):
    return engine.media(_known(sub_id))


@app.post("/api/subs/{sub_id}/media/delete")
def delete_media(sub_id: int, body: MediaPath):
    engine.delete_media(_known(sub_id), body.path)
    return {"ok": True}


@app.post("/api/subs/{sub_id}/catchup")
def catch_up(sub_id: int, body: CatchUp):
    _known(sub_id)
    return {"added": engine.catch_up(sub_id, body.count), "start": engine.next_start(sub_id)}


@app.get("/api/subs/{sub_id}/episodes")
def sub_episodes(sub_id: int):
    _known(sub_id)
    rows = store.rows("SELECT id, data, season, episode, day, status, message, urgent, next_try, created, done, gone FROM episodes WHERE sub_id=? "
                      "ORDER BY day DESC, season DESC, episode DESC, id DESC LIMIT 500", sub_id)
    for r in rows:
        item = json.loads(r.pop("data"))
        r |= {"title": item["title"], "duration": item["duration"], "lost": bool(r["gone"]), "start": engine.starts(r) if r["status"] == "attente" else None}
    return {"items": rows}


@app.delete("/api/subs/{sub_id}")
def delete_sub(sub_id: int):
    sub = _known(sub_id)
    for r in store.rows("SELECT id FROM episodes WHERE sub_id=? AND status IN ('attente','encours')", sub_id):
        engine.cancel(r["id"], quiet=True)
    # Les épisodes seulement vus passer sont oubliés ; les fichiers téléchargés restent.
    store.run("DELETE FROM episodes WHERE sub_id=? AND status IN ('ignore','annule')", sub_id)
    store.run("DELETE FROM subs WHERE id=?", sub_id)
    store.note("sub", sub["name"], action="remove")
    return {"ok": True}


# --- Téléchargements --------------------------------------------------------------
@app.post("/api/episodes")
def order(body: Order):
    """Téléchargement d'une vidéo choisie dans le catalogue, tout de suite."""
    folder = str(engine.folder(body.folder)) if body.folder else ""
    if not folder and not store.settings()["folder"]:
        raise HTTPException(400, "Choisissez d'abord un dossier de destination dans les réglages")
    item = body.video.model_dump()
    if not store.add_episode(item, "attente", folder=folder, series=item["program"], urgent=True):
        row = store.rows("SELECT id FROM episodes WHERE source=? AND video_id=?", item["source"], item["id"])[0]
        return retry(row["id"])
    engine.wake.set()
    return {"ok": True}


@app.post("/api/episodes/{ep_id}/retry")
def retry(ep_id: int):
    row = store.episode(ep_id)
    if not row:
        raise HTTPException(404, "Épisode introuvable")
    if row["status"] == "encours":
        raise HTTPException(409, "Déjà en cours")
    store.ep_set(ep_id, status="attente", urgent=1, tries=0, next_try=0, message="")
    engine.wake.set()
    return {"ok": True}


@app.post("/api/episodes/{ep_id}/cancel")
def cancel(ep_id: int):
    engine.cancel(ep_id)
    return {"ok": True}


@app.delete("/api/episodes/{ep_id}")
def delete_episode(ep_id: int):
    if not store.episode(ep_id):
        raise HTTPException(404, "Épisode introuvable")
    engine.delete(ep_id)
    return {"ok": True}


# --- Vidéos présentes -------------------------------------------------------------
@app.get("/api/library")
def library():
    return engine.contents()


@app.post("/api/library/clean")
def clean():
    if engine.clean():
        raise HTTPException(400, "Suppression refusée : le dossier est-il accessible en écriture ?")
    return {"ok": True}


@app.get("/api/video/{key}")
def video(key: str):
    path = engine.video(key)
    kind = {".webm": "video/webm", ".mov": "video/quicktime", ".mkv": "video/x-matroska", ".ts": "video/mp2t", ".avi": "video/x-msvideo", ".mpg": "video/mpeg"}.get(path.suffix.lower(), "video/mp4")
    return FileResponse(path, media_type=kind, filename=path.name, content_disposition_type="inline")


@app.get("/api/video/{key}/subtitles")
def video_subtitles(key: str):
    file = subtitles(engine.video(key))
    return Response(to_vtt(file.read_text("utf-8-sig", "replace")) if file else "WEBVTT\n", media_type="text/vtt")


@app.delete("/api/video/{key}")
def delete_video(key: str):
    engine.delete_video(key)
    return {"ok": True}


# --- Dossiers et réglages -----------------------------------------------------------
@app.get("/api/folders")
def folders(path: str = ""):
    if not path:
        return {"path": "", "parent": None, "folders": [{"name": str(r), "path": str(r)} for r in engine.roots if r.is_dir()], "free": None}
    p = engine.folder(path)
    if not p.is_dir():
        raise HTTPException(404, "Dossier introuvable")
    try:
        entries = [e for e in p.iterdir() if not e.name.startswith((".", "@", "#"))]
        names = sorted((e.name for e in entries if e.is_dir()), key=norm)[:1000]
        videos = sorted((e.name for e in entries if e.suffix.lower() in OWNED and e.is_file()), key=norm)
    except OSError as err:
        raise HTTPException(400, "Dossier illisible") from err
    top = any(p == r.resolve() for r in engine.roots)
    return {"path": str(p), "parent": "" if top else str(p.parent), "folders": [{"name": n, "path": str(p / n)} for n in names],
            "videos": videos[:200], "video_count": len(videos), "free": shutil.disk_usage(p).free, "writable": os.access(p, os.W_OK)}


@app.post("/api/folders")
def new_folder(body: NewFolder):
    if re.search(r'[/\\\x00]', body.name):
        raise HTTPException(400, "Nom de dossier invalide")
    p = engine.folder(body.parent) / safe(body.name)
    try:
        p.mkdir(exist_ok=True)
    except OSError as err:
        raise HTTPException(400, "Création refusée dans ce dossier") from err
    return {"path": str(p)}


# --- Application Windows --------------------------------------------------------------
@app.post("/api/desktop/folder")
def desktop_folder(body: Start):
    """Dossier choisi dans la fenêtre du système ; vide si la personne a renoncé."""
    if not DESKTOP:
        raise HTTPException(404, "Page introuvable")
    chosen = DESKTOP.choose_folder(body.start)
    if not chosen:
        return {"path": ""}
    # Le choix vaut autorisation pour tout le disque ou le partage réseau, gardée au prochain démarrage.
    place = Path(chosen).anchor
    if Path(place) not in engine.roots:
        engine.roots.append(Path(place))
        store.set("places", [*store.get("places", []), place])
    return {"path": str(engine.folder(chosen))}


@app.get("/api/desktop/start")
def desktop_start():
    if not DESKTOP:
        raise HTTPException(404, "Page introuvable")
    return {"enabled": DESKTOP.starts_alone()}


@app.put("/api/desktop/start")
def desktop_start_set(body: Enabled):
    """Démarrage de l'application avec Windows."""
    if not DESKTOP:
        raise HTTPException(404, "Page introuvable")
    try:
        DESKTOP.start_alone(body.enabled)
    except OSError as err:
        raise HTTPException(400, "Windows a refusé ce réglage") from err
    return {"enabled": DESKTOP.starts_alone()}


@app.post("/api/desktop/video/{key}")
def desktop_video(key: str):
    """Ouvre la vidéo dans le lecteur habituel."""
    if not DESKTOP:
        raise HTTPException(404, "Page introuvable")
    try:
        DESKTOP.open_video(engine.video(key))
    except OSError as err:
        raise HTTPException(400, "Aucun lecteur vidéo n'a pu être ouvert") from err
    return {"ok": True}


@app.put("/api/settings")
def save_settings(body: Settings):
    data = body.model_dump()
    if data["folder"]:
        folder = engine.folder(data["folder"])
        if not folder.is_dir() and not engine.vanished(folder):
            raise HTTPException(400, "Dossier introuvable")
        data["folder"] = str(folder)
    data["times"] = sorted(set(data["times"]))
    store.set("settings", data)
    store.note("settings")
    engine.wake.set()
    return {"ok": True}


# --- Serveurs multimédias -----------------------------------------------------------
class Server(BaseModel):
    url: str = Field(max_length=300, pattern=r"^\s*https?://[^\s/?#@]+(/[^\s?#]*)?\s*$")
    token: str = Field("", max_length=300, pattern=r"^[\w.-]*$")
    library: str = Field("", max_length=100)


ServerKind = Literal["plex", "emby", "jellyfin"]


@app.get("/api/servers")
def media_servers():
    return servers.public()


@app.put("/api/servers/{kind}")
def connect_server(kind: ServerKind, body: Server):
    servers.connect(kind, body.url, body.token, body.library)
    return servers.public()[kind]


@app.delete("/api/servers/{kind}")
def remove_server(kind: ServerKind):
    servers.remove(kind)
    return {"ok": True}


@app.post("/api/servers/{kind}/scan")
def scan_server(kind: ServerKind):
    servers.scan(kind)
    return {"ok": True}


# --- Journal ------------------------------------------------------------------------
GROUPS = {"all": (), "problems": (), "downloads": ("begin", "done", "failed", "skipped", "cancelled", "catchup", "folder"),
          "files": ("deleted", "removed", "gone", "moved", "clean", "folder"), "subs": ("check", "sub", "catchup"), "sent": ("sent", "scan")}


@app.get("/api/journal")
def journal(group: Literal["all", "problems", "downloads", "files", "subs", "sent"] = "all", before: int = 0):
    rows = store.journal(GROUPS[group], group == "problems", before, 101)
    return {"items": rows[:100], "more": len(rows) > 100}


# --- Notifications ------------------------------------------------------------------
Kind = Literal["plan", "air", "new", "done"]


class Notifications(BaseModel):
    ha: dict[Annotated[str, StringConstraints(pattern=r"^[a-z0-9_]{1,100}$")], list[Kind]] = Field({}, max_length=50)
    mqtt: list[Kind]
    desktop: list[Kind] = []
    reminder: Literal[REMINDERS] = "15"
    lang: Literal["fr", "en"] = "fr"


class Device(BaseModel):
    endpoint: str = Field(max_length=1000, pattern=r"^https://")
    p256dh: str = Field(max_length=200, pattern=r"^[A-Za-z0-9_=-]+$")
    auth: str = Field(max_length=100, pattern=r"^[A-Za-z0-9_=-]+$")
    lang: Literal["fr", "en"] = "fr"
    kinds: list[Kind] = ["plan", "air", "new", "done"]


class Endpoint(BaseModel):
    endpoint: str = Field(max_length=1000)


@app.get("/api/notifications")
def notifications():
    config, services, error = notifier.config(), [], ""
    if ADDON:
        try:
            services = notifier.services()
        except (httpx.HTTPError, ValueError) as err:
            logging.warning("Services notify : %s", type(err).__name__)
            error = "Home Assistant ne répond pas"
    return {"ha": config["ha"], "services": services, "error": error, "reminder": config["reminder"], "mqtt": config["mqtt"], "desktop": config["desktop"], "broker": notifier.connected() or bool(notifier.broker()),
            "connected": notifier.connected(), "devices": [{"endpoint": d["endpoint"], "kinds": d["kinds"]} for d in notifier.devices()], "key": notifier.push_key()}


@app.put("/api/notifications")
def save_notifications(body: Notifications):
    notifier.save({s: kinds for s, kinds in body.ha.items() if kinds}, body.mqtt, body.lang, body.reminder, body.desktop)
    return {"ok": True}


@app.post("/api/notifications/device")
def add_device(body: Device):
    notifier.subscribe(body.endpoint, body.p256dh, body.auth, body.lang, body.kinds)
    return {"ok": True}


@app.post("/api/notifications/device/remove")
def remove_device(body: Endpoint):
    notifier.unsubscribe(body.endpoint)
    return {"ok": True}


@app.post("/api/notifications/test")
def test_notifications():
    sent, failed = notifier.test()
    return {"sent": sent, "failed": failed}


@app.get("/api/tool")
def tool():
    return {"version": engine.version()}


@app.post("/api/tool/update")
def update_tool():
    version = engine.update_tool()
    store.note("tool", version=version)
    return {"version": version}
