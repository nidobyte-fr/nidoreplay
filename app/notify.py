"""Annonce d'un téléchargement, d'une sortie en ligne ou d'un passage à la télé : Home Assistant, push du navigateur et MQTT."""

from __future__ import annotations

import ipaddress
import json
import logging
import os
import queue
import socket
import threading
import time
from datetime import datetime
from urllib.parse import urlsplit

import httpx
import paho.mqtt.client as mqtt

from .catalog import CatalogError

log = logging.getLogger("nidoreplay")
TIMEOUT = 10
DEVICES = 20
KINDS = ("done", "new", "air")  # téléchargement terminé, sortie en ligne, passage à la télé
# Contact joint aux jetons VAPID, au format mailto exigé par les services push.
CONTACT = "mailto:nidoreplay@users.noreply.github.com"
TEXTS = {"fr": {"done": "Épisode téléchargé", "video": "Vidéo téléchargée", "new": "En ligne", "many": "{n} nouveautés en ligne", "air": "À {at} sur {channel}", "test": "Les notifications fonctionnent."},
         "en": {"done": "Episode downloaded", "video": "Video downloaded", "new": "Now online", "many": "{n} new videos online", "air": "At {at} on {channel}", "test": "Notifications are working."}}


def message(episode, lang="fr", kind="done"):
    """Titre et texte d'une notification : la série, puis le numéro et le titre de l'épisode."""
    item, words = json.loads(episode["data"]), TEXTS[lang]
    series = episode["series"] or item["program"]
    number = f"S{episode['season'] or 1:02d}E{episode['episode']:02d}" if episode["episode"] else ""
    if not series:
        return item["title"][:120], words["video" if kind == "done" else kind]
    return series[:120], f"{words[kind]} : {' · '.join(x for x in (number, item['title']) if x)}"[:300]


def air_message(row, lang="fr"):
    """« À 20:45 sur France 3 : titre de l'épisode »."""
    text = TEXTS[lang]["air"].format(at=datetime.fromtimestamp(row["start"]).strftime("%H:%M"), channel=row["channel"])
    return row["series"][:120], (f"{text} : {row['subtitle']}" if row["subtitle"] else text)[:300]


def picture(episode):
    image = (json.loads(episode["data"]) if "data" in episode else episode).get("image") or ""
    return image if image.startswith("https://") else ""


def public_address(url) -> bool:
    """Adresse https joignable sur Internet : jamais une machine du réseau local."""
    try:
        parts = urlsplit(url)
        found = {ipaddress.ip_address(a[4][0]) for a in socket.getaddrinfo(parts.hostname, parts.port or 443, type=socket.SOCK_STREAM)}
    except (OSError, ValueError, TypeError):
        return False
    return parts.scheme == "https" and bool(found) and all(a.is_global for a in found)


class Notifier:
    def __init__(self, store, dev=False):
        self.store = store
        self.base = os.environ.get("MQTT_BASE_TOPIC") or ("nidoreplay_dev" if dev else "nidoreplay")
        self.name = "NidoReplay (dev)" if dev else "NidoReplay"
        self.jobs: queue.Queue = queue.Queue()
        self.client: mqtt.Client | None = None
        self.lock = threading.RLock()
        self.stopping = False
        self.upcoming = lambda: []  # prochains passages à la télé
        self.announced = None

    # Réglages
    def config(self):
        """Ce que chaque destination reçoit ; rien : elle est éteinte. En Docker, indiquer un broker suffit à activer MQTT."""
        return {"ha": {}, "mqtt": list(KINDS) if os.environ.get("MQTT_HOST") else [], "lang": "fr", "minutes": 15} | (self.store.get("notify") or {})

    def save(self, ha, use_mqtt, lang, minutes=15):
        self.store.set("notify", {"ha": ha, "mqtt": use_mqtt, "lang": lang, "minutes": minutes})
        self.jobs.put(None)  # le fil d'envoi connecte ou déconnecte MQTT

    def start(self):
        threading.Thread(target=self._run, daemon=True, name="notifications").start()

    def stop(self):
        self.stopping = True
        self.jobs.put(None)
        with self.lock:
            self._disconnect()

    def episode(self, ep_id):
        """Appelé à la fin d'un téléchargement ; l'envoi se fait à part, sans le retarder."""
        self.jobs.put(("done", ep_id))

    def new(self, ep_ids):
        """Sorties en ligne d'un programme suivi. Au-delà de trois d'un coup, un seul message les résume."""
        for ep_id in ep_ids if len(ep_ids) <= 3 else [ep_ids]:
            self.jobs.put(("new", ep_id))

    def air(self, row):
        self.jobs.put(("air", row))

    def _run(self):
        job = None
        while not self.stopping:
            try:
                self.connect()
                if job:
                    self.handle(*job)
                self.publish_next()
            except Exception:
                log.exception("Notifications")
            try:
                job = self.jobs.get(timeout=60)  # MQTT : nouvel essai chaque minute si le broker n'est pas encore là
            except queue.Empty:
                job = None

    def handle(self, kind, what):
        if kind == "air":
            if time.time() < what["stop"]:
                self.send(kind, lambda lang: air_message(what, lang), f"nidoreplay-tv-{what['sub']}", picture(what))
                self.publish(kind, "bientot", self._airing(what))
            return
        rows = [r for r in map(self.store.episode, what if isinstance(what, list) else [what]) if r]
        if not rows:
            return
        row = rows[0]
        if len(rows) > 1:
            self.send(kind, lambda lang: (message(row)[0], TEXTS[lang]["many"].format(n=len(rows))), f"nidoreplay-{row['id']}", picture(row))
        else:
            self.send(kind, lambda lang: message(row, lang, kind), f"nidoreplay-{row['id']}", picture(row))
        for r in rows:
            self.publish(kind, "telecharge" if kind == "done" else "en_ligne", self._details(r))
        if kind == "done" and self.client:
            self.client.publish(f"{self.base}/dernier", json.dumps(self._details(row), ensure_ascii=False), qos=1, retain=True)

    def send(self, kind, words, tag, image):
        """Envoie à chaque destination qui veut ce type d'annonce. `words` donne le titre et le texte dans une langue. Un canal en panne n'empêche pas les autres."""
        config = self.config()
        title, text = words(config["lang"])
        for service in [s for s, kinds in config["ha"].items() if kind in kinds]:
            try:
                self.send_ha(service, title, text, tag, image)
            except (httpx.HTTPError, CatalogError) as err:
                log.warning("Notification notify.%s : %s", service, type(err).__name__)
        for device in [d for d in self.devices() if kind in d["kinds"]]:
            title, text = words(device["lang"])
            self.send_push(device, {"title": title, "body": text, "tag": tag, "image": image})

    def test(self):
        """Message d'essai sur tous les canaux choisis : (envoyés, en échec)."""
        config, sent, failed = self.config(), 0, 0
        for service in config["ha"]:
            try:
                self.send_ha(service, "NidoReplay", TEXTS[config["lang"]]["test"], "nidoreplay-test")
                sent += 1
            except (httpx.HTTPError, CatalogError) as err:
                log.warning("Notification notify.%s : %s", service, type(err).__name__)
                failed += 1
        for device in self.devices():
            if self.send_push(device, {"title": "NidoReplay", "body": TEXTS[device["lang"]]["test"], "tag": "nidoreplay-test"}):
                sent += 1
            else:
                failed += 1
        return sent, failed

    # Home Assistant
    @staticmethod
    def _home_assistant(method, path, body=None):
        token = os.environ.get("SUPERVISOR_TOKEN")
        if not token:
            raise CatalogError("Home Assistant n'est pas joignable depuis cette installation")
        r = httpx.request(method, f"http://supervisor{path}", json=body, headers={"Authorization": f"Bearer {token}"}, timeout=TIMEOUT)
        r.raise_for_status()
        return r.json() if r.content else None

    def send_ha(self, service, title, text, tag, image=""):
        data = {"tag": tag, "group": "nidoreplay"} | ({"image": image} if image else {})
        self._home_assistant("POST", f"/core/api/services/notify/{service}", {"title": title, "message": text, "data": data})

    def services(self):
        """Services notify de Home Assistant, avec le nom de l'appareil pour son application mobile."""
        found = next((d.get("services") or {} for d in self._home_assistant("GET", "/core/api/services") or [] if d.get("domain") == "notify"), {})
        names = {}
        if any(s.startswith("mobile_app_") for s in found):
            for state in self._home_assistant("GET", "/core/api/states") or []:
                if state.get("entity_id", "").startswith("device_tracker."):
                    names[state["entity_id"].split(".", 1)[1]] = (state.get("attributes") or {}).get("friendly_name")
        out = []
        for service in found:
            if service == "send_message":  # service générique, sans destinataire propre
                continue
            mobile = service.startswith("mobile_app_")
            short = service.removeprefix("mobile_app_")
            out.append({"service": service, "label": (names.get(short) if mobile else "") or short.replace("_", " ").capitalize(), "mobile": mobile})
        return sorted(out, key=lambda s: (not s["mobile"], s["label"].lower()))

    # Push du navigateur
    def devices(self):
        return self.store.get("push") or []

    def push_key(self):
        """Clé publique du serveur. La paire est créée une fois : la changer annulerait tous les appareils."""
        with self.lock:
            keys = self.store.get("vapid")
            if not keys:
                from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
                from py_vapid import Vapid02, b64urlencode
                pair = Vapid02()
                pair.generate_keys()
                keys = {"private": pair.private_pem().decode(),
                        "public": b64urlencode(pair.public_key.public_bytes(Encoding.X962, PublicFormat.UncompressedPoint))}
                self.store.set("vapid", keys)
            return keys["public"]

    def subscribe(self, endpoint, p256dh, auth, lang, kinds=KINDS):
        if not public_address(endpoint):
            raise CatalogError("Ce navigateur n'a pas donné d'adresse de notification valable")
        with self.lock:
            kept = [d for d in self.devices() if d["endpoint"] != endpoint]
            self.store.set("push", [*kept, {"endpoint": endpoint, "p256dh": p256dh, "auth": auth, "lang": lang, "kinds": list(kinds)}][-DEVICES:])

    def unsubscribe(self, endpoint):
        with self.lock:
            self.store.set("push", [d for d in self.devices() if d["endpoint"] != endpoint])

    def send_push(self, device, payload) -> bool:
        import requests
        from py_vapid import Vapid02
        from pywebpush import WebPushException, webpush
        self.push_key()
        session = requests.Session()
        session.max_redirects = 0
        try:
            if not public_address(device["endpoint"]):
                raise CatalogError("Ce navigateur n'a pas donné d'adresse de notification valable")
            webpush({"endpoint": device["endpoint"], "keys": {"p256dh": device["p256dh"], "auth": device["auth"]}}, json.dumps(payload),
                    vapid_private_key=Vapid02.from_pem(self.store.get("vapid")["private"].encode()), vapid_claims={"sub": CONTACT},
                    ttl=86400, timeout=TIMEOUT, requests_session=session)
            return True
        except WebPushException as err:
            status = getattr(err.response, "status_code", None)
            if status in (404, 410):  # notifications coupées sur l'appareil
                self.unsubscribe(device["endpoint"])
            log.warning("Notification push refusée par %s : %s", urlsplit(device["endpoint"]).hostname, status)
        except (requests.RequestException, CatalogError, ValueError) as err:
            log.warning("Notification push vers %s : %s", urlsplit(device["endpoint"]).hostname, type(err).__name__)
        return False

    # MQTT
    def broker(self):
        """Broker des variables d'environnement, sinon celui que Home Assistant annonce. None s'il n'y en a pas."""
        if os.environ.get("MQTT_HOST"):
            return {"host": os.environ["MQTT_HOST"], "port": os.environ.get("MQTT_PORT") or 1883,
                    "username": os.environ.get("MQTT_USERNAME"), "password": os.environ.get("MQTT_PASSWORD"), "ssl": False}
        try:
            data = (self._home_assistant("GET", "/services/mqtt") or {}).get("data") or {}
        except (httpx.HTTPError, CatalogError, ValueError):
            return None
        return data if data.get("host") else None

    def connected(self):
        client = self.client
        return bool(client and client.is_connected())

    def connect(self):
        """Met la connexion en accord avec le réglage."""
        with self.lock:
            wanted = bool(self.config()["mqtt"]) and not self.stopping
            if self.client and not wanted:
                if self.client.is_connected():  # l'appareil disparaît de Home Assistant
                    sent = [self.client.publish(topic, "", qos=1, retain=True) for topic in (*self._discovery(), f"{self.base}/dernier", f"{self.base}/prochaine", f"{self.base}/etat")]
                    for m in sent:
                        m.wait_for_publish(3)
                self._disconnect(goodbye=False)
            elif wanted and not self.client:
                broker = self.broker()
                if not broker:
                    return
                client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
                if broker.get("username"):
                    client.username_pw_set(broker["username"], broker.get("password"))
                if broker.get("ssl"):
                    client.tls_set()
                client.will_set(f"{self.base}/etat", "offline", qos=1, retain=True)
                client.on_connect = self._connected
                client.connect_async(broker["host"], int(broker["port"]))
                client.loop_start()
                self.client = client

    def _disconnect(self, goodbye=True):
        client, self.client = self.client, None
        if client:
            if goodbye and client.is_connected():
                client.publish(f"{self.base}/etat", "offline", qos=1, retain=True).wait_for_publish(3)
            client.disconnect()
            client.loop_stop()

    def _discovery(self):
        shared = {"availability_topic": f"{self.base}/etat",
                  "device": {"identifiers": [self.base], "name": self.name, "manufacturer": "Nidobyte", "model": "NidoReplay"}}
        return {
            f"homeassistant/event/{self.base}/programme/config": shared | {
                "name": "Programme suivi", "unique_id": f"{self.base}_programme", "icon": "mdi:television-play",
                "state_topic": f"{self.base}/programme", "event_types": ["telecharge", "en_ligne", "bientot"]},
            f"homeassistant/sensor/{self.base}/dernier/config": shared | {
                "name": "Dernier épisode téléchargé", "unique_id": f"{self.base}_dernier", "icon": "mdi:television-classic",
                "state_topic": f"{self.base}/dernier", "value_template": "{{ value_json.nom }}", "json_attributes_topic": f"{self.base}/dernier"},
            f"homeassistant/sensor/{self.base}/prochaine/config": shared | {
                "name": "Prochaine diffusion", "unique_id": f"{self.base}_prochaine", "icon": "mdi:television-guide", "device_class": "timestamp",
                "state_topic": f"{self.base}/prochaine", "value_template": "{{ value_json.debut }}", "json_attributes_topic": f"{self.base}/prochaine"}}

    def _connected(self, client, _data, _flags, reason, _properties):
        if reason.is_failure:
            log.warning("MQTT : connexion refusée (%s)", reason)
            return
        log.info("MQTT : connecté")
        for topic, body in self._discovery().items():
            client.publish(topic, json.dumps(body, ensure_ascii=False), qos=1, retain=True)
        client.publish(f"{self.base}/etat", "online", qos=1, retain=True)
        last = self.store.rows("SELECT * FROM episodes WHERE status='fait' ORDER BY updated DESC LIMIT 1")
        if last:
            client.publish(f"{self.base}/dernier", json.dumps(self._details(last[0]), ensure_ascii=False), qos=1, retain=True)
        self.announced = None
        self.jobs.put(None)  # publie la prochaine diffusion

    @staticmethod
    def _details(row):
        item = json.loads(row["data"])
        series = row["series"] or item["program"]
        number = f"S{row['season'] or 1:02d}E{row['episode']:02d}" if row["episode"] else ""
        return {"nom": " · ".join(x for x in (series, number, item["title"]) if x)[:250], "serie": series, "titre": item["title"],
                           "saison": row["season"], "episode": row["episode"], "diffusion": row["day"], "fichier": row["file"],
                           "taille": row["size"], "image": picture(row)}

    @staticmethod
    def _airing(row):
        moment = [datetime.fromtimestamp(row[k]).astimezone().isoformat() for k in ("start", "stop")]
        return {"serie": row["series"], "titre": row["subtitle"] or row["title"], "chaine": row["channel"], "debut": moment[0], "fin": moment[1],
                "numero": row["number"], "image": picture(row)}

    def publish(self, kind, event, details):
        if self.client and kind in self.config()["mqtt"]:
            # L'événement n'est pas retenu par le broker : un redémarrage ne doit pas l'annoncer à nouveau.
            self.client.publish(f"{self.base}/programme", json.dumps({"event_type": event} | details, ensure_ascii=False), qos=1)

    def publish_next(self):
        """Capteur de la prochaine diffusion, avec les dix suivantes en attribut. Publié seulement s'il change."""
        if not self.connected():
            return
        rows = [self._airing(r) for r in self.upcoming()[:10]]
        body = json.dumps((rows[0] if rows else {"debut": None}) | {"a_venir": rows}, ensure_ascii=False)
        if body != self.announced:
            self.client.publish(f"{self.base}/prochaine", body, qos=1, retain=True)
            self.announced = body
