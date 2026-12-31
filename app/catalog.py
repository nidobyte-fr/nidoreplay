"""Catalogues de replay (France Télévisions, Arte) et guide des programmes TNT.

Les catalogues lus sont ceux des sites et applications des chaînes. Leurs API ne
sont pas documentées : l'analyse est tolérante, et une réponse illisible donne une
erreur claire plutôt qu'une liste vide.
"""

from __future__ import annotations

import gzip
import html
import io
import json
import logging
import re
import time
import unicodedata
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import httpx

FTV_API = "https://api-mobile.yatta.francetv.fr"
FTV_FRONT = "https://api-front.yatta.francetv.fr"
FTV_SITE = "https://www.france.tv"
ARTE_API = "https://api.arte.tv/api/emac/v4/fr/web"
ARTE_SITE = "https://www.arte.tv"
GUIDE_URL = "https://xmltvfr.fr/xmltv/xmltv_tnt.xml.gz"
AGENT = "Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0"
MAX_BYTES = 60_000_000

# Chaînes de la TNT dont le replay est lisible, avec leur adresse dans le catalogue.
CHANNELS = [
    {"id": "france-2", "name": "France 2", "source": "francetv", "path": "france-2"},
    {"id": "france-3", "name": "France 3", "source": "francetv", "path": "france-3"},
    {"id": "france-4", "name": "France 4", "source": "francetv", "path": "france-4"},
    {"id": "france-5", "name": "France 5", "source": "francetv", "path": "france-5"},
    {"id": "franceinfo", "name": "franceinfo", "source": "francetv", "path": "franceinfo"},
    {"id": "arte", "name": "Arte", "source": "arte", "path": ""},
]
ARTE_PAGES = ("SER", "EMI", "CINEMA", "HOME")
DRM_CHANNELS = ("tf1", "tmc", "tfx", "tf1seriesfilms", "lci", "m6", "w9", "6ter", "gulli", "parispremiere", "canal")
FULL = {"integrale", "unitaire", ""}  # le reste : extraits, résumés, bandes-annonces


log = logging.getLogger("nidoreplay")


# Aucun motif ne franchit un « < » : le temps de lecture reste proportionnel à la taille de la page.
ANCHOR = re.compile(r"<(/?)a\b([^<>]{0,2000})>", re.I)
CARD = re.compile(r'href="(?:https://www\.france\.tv)?(/[^"?#]{0,500}/(\d{1,12})-([^/"?#]{1,300})\.html)"')
EXTRACT = re.compile(r" (bandes? annonces?|teasers?|trailers?|extraits?|making of) ")


class CatalogError(Exception):
    """Catalogue injoignable ou illisible ; le message est affiché tel quel."""


def norm(text) -> str:
    text = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def clean(text) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^<>]+>", " ", str(text or "")))).strip()


def links(page):
    """Liens d'une page : (attributs, contenu). Une seule lecture, sans retour en arrière, quelle que soit la page."""
    opened = None
    for tag in ANCHOR.finditer(page):
        if opened:
            yield opened[2], page[opened.end():tag.start()]
        opened = None if tag[1] else tag


def integer(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def is_extract(item) -> bool:
    """Extrait, résumé ou bande-annonce, d'après le type donné par la chaîne ou le titre."""
    return item.get("type", "") not in FULL or bool(EXTRACT.search(f" {norm(item['title'])} "))


def day_of(value):
    """Date locale AAAA-MM-JJ d'un horodatage (secondes) ou d'une date ISO."""
    try:
        if isinstance(value, (int, float)) or str(value).isdigit():
            return datetime.fromtimestamp(int(value)).date().isoformat() if int(value) > 0 else None
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone().date().isoformat()
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def numbering(text):
    """« S7 E6 - Terre » -> (7, 6, « Terre »)."""
    m = re.match(r"\s*S(?:aison)?\s*(\d+)\s*[,-]?\s*[EÉ](?:p(?:isode)?\.?)?\s*(\d+)\s*(?:[-:–]\s*)?(.*)$", text or "", re.I)
    return (int(m[1]), int(m[2]), m[3].strip()) if m else (None, None, (text or "").strip())


class Http:
    def __init__(self, transport=None):
        self.client = httpx.Client(headers={"User-Agent": AGENT, "Accept-Language": "fr-FR,fr;q=0.9"}, timeout=25,
                                   follow_redirects=True, transport=transport)
        self.cache: dict[str, tuple[float, bytes]] = {}

    def get(self, url, params=None, ttl=900) -> bytes:
        full = str(httpx.URL(url, params=params)) if params else url
        hit = self.cache.get(full)
        if hit and time.time() - hit[0] < ttl:
            return hit[1]
        host = httpx.URL(url).host
        try:
            with self.client.stream("GET", full) as r:
                if r.status_code >= 400:
                    raise CatalogError(f"{host} a répondu {r.status_code}")
                body = bytearray()
                for part in r.iter_bytes():
                    body += part
                    if len(body) > MAX_BYTES:
                        raise CatalogError(f"Réponse trop volumineuse de {host}")
        except httpx.HTTPError as err:
            raise CatalogError(f"{host} ne répond pas ({type(err).__name__})") from err
        if len(self.cache) > 200:
            self.cache.clear()
        self.cache[full] = (time.time(), bytes(body))
        return bytes(body)

    def json(self, url, params=None, ttl=900):
        try:
            return json.loads(self.get(url, params, ttl))
        except ValueError as err:
            raise CatalogError(f"Réponse illisible de {httpx.URL(url).host}") from err


def program(source, ref, title, image=None, channel="", subtitle=""):
    return {"kind": "program", "source": source, "ref": ref, "title": title, "image": image, "channel": channel, "subtitle": subtitle}


def video(source, vid, title, url, **more):
    base = {"kind": "video", "source": source, "id": str(vid), "title": title, "url": url, "program": "", "season": None,
            "episode": None, "day": None, "duration": None, "image": None, "summary": ""}
    return base | {k: v for k, v in more.items() if v is not None}


# --- France Télévisions -------------------------------------------------------
def _image(item):
    images = [i for i in item.get("images") or [] if isinstance(i, dict) and isinstance(i.get("urls"), dict)]
    images.sort(key=lambda i: i.get("type") != "vignette_16x9")
    for i in images:
        for size in ("w:400", "w:800", "w:1024"):
            if i["urls"].get(size):
                return i["urls"][size]
        if i["urls"]:
            return next(iter(i["urls"].values()))
    return None


def _seconds(value):
    """La durée est donnée en secondes, en minutes pour les anciennes fiches, ou en ISO 8601."""
    m = re.fullmatch(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", str(value or ""))
    if m and any(m.groups()):
        return sum(int(g or 0) * f for g, f in zip(m.groups(), (3600, 60, 1), strict=True))
    n = integer(value)
    return None if not n else n


class FranceTV:
    PATH = re.compile(r"[a-z0-9_-]{1,200}")

    def __init__(self, http: Http):
        self.http = http

    def item(self, raw):
        kind = raw.get("type")
        if kind == "program" and self.PATH.fullmatch(str(raw.get("program_path") or "")):
            channel = raw.get("channel")
            return program("francetv", raw["program_path"], clean(raw.get("label") or raw.get("title")), _image(raw),
                           clean(channel.get("label")) if isinstance(channel, dict) else "")
        if kind in ("integrale", "unitaire", "extrait", "resume"):
            show = raw.get("program") if isinstance(raw.get("program"), dict) else {}
            season, episode, title = numbering(clean(raw.get("episode_title") or raw.get("title")))
            sid, cid = str(raw.get("si_id") or ""), str(raw.get("id") or "")
            if not re.fullmatch(r"[\w-]+", sid):
                sid = ""
            if not sid and not cid.isdigit():
                return None
            return video("francetv", cid or sid, title or clean(raw.get("title")), f"francetv:{sid}" if sid else "",
                         program=clean(show.get("label")), season=integer(raw.get("saison") or raw.get("season")) or season,
                         episode=integer(raw.get("episode")) or episode, day=day_of(raw.get("begin_date")),
                         duration=_seconds(raw.get("duration")), image=_image(raw),
                         summary=clean(raw.get("description") or raw.get("text"))[:400], type=kind)
        return None

    def _items(self, data):
        """Éléments d'une réponse, rangés en rubriques ou non, sans doublon."""
        out, seen = [], set()
        groups = data.get("collections") if isinstance(data.get("collections"), list) else [data]
        for group in groups:
            for raw in (group.get("items") or []) if isinstance(group, dict) else []:
                it = self.item(raw) if isinstance(raw, dict) else None
                key = it and (it["kind"], it.get("ref") or it.get("id"))
                if it and key not in seen:
                    seen.add(key)
                    out.append(it)
        return out

    def _pages(self, url, pages, ttl=900):
        page, out = 0, []
        for _ in range(pages):
            data = self.http.json(url, {"platform": "apps", "page": str(page)}, ttl)
            if not isinstance(data, dict) or not ("items" in data or "collections" in data):
                raise CatalogError("France TV : le format du catalogue a changé")
            out += self._items(data)
            holder = data if "cursor" in data else next(
                (c for c in data.get("collections") or [] if isinstance(c, dict) and c.get("cursor")), {})
            following = integer((holder.get("cursor") or {}).get("next"))
            if not following or following <= page:
                break
            page = following
        return out

    def programs(self, path, pages=12):
        items = self._pages(f"{FTV_API}/apps/regions/{path}/programs", pages, 6 * 3600)
        return [i for i in items if i["kind"] == "program"]

    def latest(self, path, pages=2):
        return [i for i in self._pages(f"{FTV_API}/generic/taxonomy/{path}/contents", pages) if i["kind"] == "video"]

    def episodes(self, ref, pages=10, ttl=300):
        if not self.PATH.fullmatch(ref):
            raise CatalogError("Programme France TV inconnu")
        try:
            items = [i for i in self._pages(f"{FTV_API}/generic/taxonomy/{ref}/contents", pages, ttl) if i["kind"] == "video"]
            if items:
                return items
            failure = None
        except CatalogError as err:
            failure = err
        try:
            items = self._site(ref, ttl)
        except CatalogError:
            items = []
        if not items and failure:
            raise failure
        return items

    def _site(self, ref, ttl):
        """Secours : les cartes de la page du programme sur france.tv."""
        page = self.http.get(f"{FTV_SITE}/{ref.replace('_', '/')}/", ttl=ttl).decode("utf-8", "replace")
        out = {}
        for attributes, body in links(page):
            m = CARD.search(attributes)
            if not m:
                continue
            path, vid, slug = m.groups()
            if not path.startswith(f"/{ref.replace('_', '/')}/"):
                continue
            texts = [t for t in (clean(s) for s in re.findall(r"<span[^<>]*>([^<]*)</span>", body)) if t]
            named = next((t for t in texts if numbering(t)[0]), None) or slug.replace("-", " ").capitalize()
            season, episode, title = numbering(named)
            out[vid] = video("francetv", vid, title or named, FTV_SITE + path, season=season, episode=episode)
        return list(out.values())

    def search(self, term):
        data = self.http.json(f"{FTV_API}/apps/search", {"platform": "apps", "filters": "with-collections", "term": term})
        return self._items(data) if isinstance(data, dict) else []

    def address(self, item):
        """Adresse à donner à yt-dlp ; la recherche ne fournit que l'identifiant du contenu."""
        if item.get("url"):
            return item["url"]
        data = self.http.json(f"{FTV_FRONT}/standard/publish/contents/{int(item['id'])}")
        for media in data.get("content_has_medias") or [] if isinstance(data, dict) else []:
            sid = str((media.get("media") or {}).get("si_id") or "")
            if re.fullmatch(r"[\w-]+", sid):
                return f"francetv:{sid}"
        raise CatalogError("France TV : vidéo introuvable")


# --- Arte ---------------------------------------------------------------------
class Arte:
    SHOW, GROUP = re.compile(r"\d{6}-\d{3}-[A-Z]"), re.compile(r"RC-\d{6}")

    def __init__(self, http: Http, playlist=None):
        self.http, self.playlist = http, playlist

    def _teaser(self, raw):
        ref, title = str(raw.get("programId") or ""), clean(raw.get("title"))
        image = raw.get("mainImage")
        image = str(image.get("url") or "").replace("__SIZE__", "400x225") if isinstance(image, dict) else None
        sub = clean(raw.get("subtitle"))
        if not title:
            return None
        if self.GROUP.fullmatch(ref):
            return program("arte", ref, title, image, "Arte", sub)
        if self.SHOW.fullmatch(ref):
            kind = raw["kind"].get("code") if isinstance(raw.get("kind"), dict) else None
            span = raw.get("availability") if isinstance(raw.get("availability"), dict) else {}
            return video("arte", ref, sub or title, f"{ARTE_SITE}/fr/videos/{ref}/", program=title if sub else "",
                         day=day_of(span.get("start")), duration=integer(raw.get("duration")), image=image,
                         summary=clean(raw.get("teaserText") or raw.get("shortDescription"))[:400],
                         type="extrait" if kind and not str(kind).startswith("SHOW") else "")
        return None

    def _zones(self, url, params=None):
        data = self.http.json(url, params)
        if not isinstance(data, dict) or not isinstance(data.get("zones"), list):
            raise CatalogError("Arte : le format du catalogue a changé")
        out = {}
        for zone in data["zones"]:
            for raw in ((zone or {}).get("content") or {}).get("data") or []:
                it = self._teaser(raw) if isinstance(raw, dict) else None
                if it:
                    out.setdefault(it.get("ref") or it["id"], it)
        return list(out.values())

    def _all(self):
        out, failure = {}, None
        for page in ARTE_PAGES:
            try:
                for it in self._zones(f"{ARTE_API}/pages/{page}/"):
                    out.setdefault(it.get("ref") or it["id"], it)
            except CatalogError as err:
                failure = err
        if not out and failure:
            raise failure
        return list(out.values())

    def programs(self, _path=""):
        return [i for i in self._all() if i["kind"] == "program"]

    def latest(self, _path=""):
        return sorted((i for i in self._all() if i["kind"] == "video"), key=lambda i: i["day"] or "", reverse=True)

    def search(self, term):
        return self._zones(f"{ARTE_API}/pages/SEARCH/", {"query": term})

    def episodes(self, ref, ttl=300):
        """La liste d'une collection demande un jeton : yt-dlp sait la lire."""
        if not self.GROUP.fullmatch(ref):
            raise CatalogError("Collection Arte inconnue")
        out = []
        for e in self.playlist(f"{ARTE_SITE}/fr/videos/{ref}/"):
            found = self.SHOW.search(str(e.get("id") or "") + " " + str(e.get("url") or ""))
            if not found:
                continue
            label = clean(e.get("alt_title") or e.get("title")) or found[0]
            m = re.search(r"\((\d+)/\d+\)", label)
            out.append(video("arte", found[0], label, f"{ARTE_SITE}/fr/videos/{found[0]}/", duration=integer(e.get("duration")),
                             episode=int(m[1]) if m else None, season=1 if m else None))
        return out

    def address(self, item):
        return item["url"]


# --- Guide des programmes -----------------------------------------------------
def channel_support(name) -> str:
    """« replay », « drm » (replay protégé) ou « non » (pas encore lu)."""
    key = norm(re.sub(r"\b(U?HD|4K)\b", "", name, flags=re.I)).replace(" ", "")
    if key in {"france2", "france3", "france4", "france5", "franceinfo", "arte"}:
        return "replay"
    return "drm" if key.startswith(DRM_CHANNELS) else "non"


def parse_guide(raw: bytes, days=7, now=None) -> list[dict]:
    if raw[:2] == b"\x1f\x8b":
        with gzip.open(io.BytesIO(raw)) as f:
            raw = f.read(MAX_BYTES * 4 + 1)
        if len(raw) > MAX_BYTES * 4:
            raise CatalogError("Guide trop volumineux")
    now = now or datetime.now().astimezone()
    low, high = (now - timedelta(days=1)).replace(hour=0, minute=0), now + timedelta(days=days)

    def when(text):
        text = text.strip()
        return datetime.strptime(text, "%Y%m%d%H%M%S %z" if " " in text else "%Y%m%d%H%M%S").astimezone()

    names, order, out = {}, {}, []
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as err:
        raise CatalogError("Guide TV illisible") from err
    for c in root.findall("channel"):
        names[c.get("id")] = clean(c.findtext("display-name")) or c.get("id")
        order[c.get("id")] = len(order)
    for p in root.findall("programme"):
        try:
            start, stop = when(p.get("start")), when(p.get("stop"))
        except (AttributeError, ValueError):
            continue
        if stop < low or start > high:
            continue
        num = next((clean(n.text) for n in p.findall("episode-num") if n.get("system") == "onscreen"), "")
        out.append({"channel": names.get(p.get("channel"), p.get("channel")), "rank": order.get(p.get("channel"), 999),
                    "start": int(start.timestamp()), "stop": int(stop.timestamp()), "title": clean(p.findtext("title")),
                    "subtitle": clean(p.findtext("sub-title")), "category": clean(p.findtext("category")), "number": num,
                    "summary": clean(p.findtext("desc"))[:400]})
    return out


class Catalog:
    def __init__(self, http=None, playlist=None):
        self.http = http or Http()
        self.sources = {"francetv": FranceTV(self.http), "arte": Arte(self.http, playlist)}

    def channel(self, cid):
        found = next((c for c in CHANNELS if c["id"] == cid), None)
        if not found:
            raise CatalogError("Chaîne inconnue")
        return found, self.sources[found["source"]]

    def programs(self, cid):
        c, source = self.channel(cid)
        return sorted(({**p, "channel": p["channel"] or c["name"]} for p in source.programs(c["path"])), key=lambda p: norm(p["title"]))

    def latest(self, cid):
        c, source = self.channel(cid)
        return [{**v, "channel": c["name"]} for v in source.latest(c["path"]) if not is_extract(v)]

    def latest_all(self):
        """Derniers replays de toutes les chaînes, du plus récent au plus ancien. Une chaîne en panne n'empêche pas les autres."""
        def one(c):
            try:
                return self.latest(c["id"]), None
            except CatalogError as err:
                log.warning("Derniers replays de %s : %s", c["name"], err)
                return [], str(err)

        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(one, CHANNELS))
        today, out = datetime.now().date().isoformat(), {}
        for items, _ in results:
            for v in items:
                if not v["day"] or v["day"] <= today:
                    out.setdefault((v["source"], v["id"]), v)
        errors = sorted({err for _, err in results if err})
        if errors and not out:
            raise CatalogError(" ; ".join(errors))
        return sorted(out.values(), key=lambda v: v["day"] or "", reverse=True), errors

    def search(self, term, sources=None):
        out, errors = [], []
        for name, source in self.sources.items():
            if sources and name not in sources:
                continue
            try:
                out += source.search(term)
            except CatalogError as err:
                errors.append(str(err))
                log.warning("Recherche : %s", err)
        if errors and not out:
            raise CatalogError(" ; ".join(errors))
        return sorted(out, key=lambda i: i["kind"] != "program"), errors

    def episodes(self, source, ref):
        return self.sources[source].episodes(ref)

    def address(self, item):
        return self.sources[item["source"]].address(item)

    def guide(self):
        return parse_guide(self.http.get(GUIDE_URL, ttl=3600))
