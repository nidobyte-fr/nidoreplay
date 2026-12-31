import json
import types
from datetime import datetime

import httpx
import pytest

from app import notify
from app.airing import Airings, same
from app.catalog import CatalogError, norm
from app.notify import KINDS, Notifier, message, public_address
from app.store import SUB_DEFAULT
from tests.conftest import ep
from tests.test_engine import engine, follow, order  # noqa: F401


class Broker:
    """Client MQTT factice : garde ce qui est publié."""

    def __init__(self):
        self.sent = []

    def publish(self, topic, payload="", qos=0, retain=False):
        self.sent.append((topic, payload, retain))
        return types.SimpleNamespace(wait_for_publish=lambda timeout: None)

    def is_connected(self):
        return True

    def disconnect(self):
        pass

    loop_stop = disconnect


@pytest.fixture
def notifier(store, monkeypatch):
    for name in ("MQTT_HOST", "MQTT_BASE_TOPIC", "SUPERVISOR_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    return Notifier(store)


@pytest.fixture
def home(monkeypatch):
    """Faux Home Assistant : garde les appels aux services."""
    calls = []

    def request(method, url, json=None, headers=None, timeout=None):
        calls.append((method, url.removeprefix("http://supervisor"), json))
        body = {"/core/api/services": [{"domain": "light", "services": {"turn_on": {}}},
                                       {"domain": "notify", "services": {"send_message": {}, "famille": {}, "mobile_app_tel": {}}}],
                "/core/api/states": [{"entity_id": "device_tracker.tel", "attributes": {"friendly_name": "Mon téléphone"}}],
                "/services/mqtt": {"data": {"host": "core-mosquitto", "port": 1883, "username": "addons", "password": "p", "ssl": False}}}
        path = url.removeprefix("http://supervisor")
        status = 500 if path.endswith("/panne") else 200
        return httpx.Response(status, json=body.get(path, []), request=httpx.Request(method, url))
    monkeypatch.setenv("SUPERVISOR_TOKEN", "x")
    monkeypatch.setattr(notify.httpx, "request", request)
    return calls


def test_un_telechargement_termine_previent(engine, store):  # noqa: F811
    seen = []
    engine.on_done = seen.append
    row, failed = order(store, 1), order(store, 3)
    engine.fetch(row)
    engine.fetch(failed)
    assert seen == [row["id"]]


def test_textes(store):
    row = order(store, 1)
    assert message(row) == ("Le Feuilleton", "Épisode téléchargé : S03E01 · Titre 1")
    assert message(row, "en")[1] == "Episode downloaded : S03E01 · Titre 1"
    film = {"data": json.dumps({"title": "Le Film", "program": "", "image": "http://a/b"}), "series": "", "season": None, "episode": None}
    assert message(film) == ("Le Film", "Vidéo téléchargée") and notify.picture(film) == ""


def test_home_assistant(notifier, store, home):
    names = [(s["service"], s["label"], s["mobile"]) for s in notifier.services()]
    assert names == [("mobile_app_tel", "Mon téléphone", True), ("famille", "Famille", False)]
    home.clear()
    notifier.save({"panne": ["done"], "mobile_app_tel": ["done"], "famille": ["air"]}, [], "fr")
    notifier.handle("done", order(store, 1)["id"])  # le premier service échoue, le second reçoit quand même
    assert [c[1] for c in home] == ["/core/api/services/notify/panne", "/core/api/services/notify/mobile_app_tel"]
    assert home[1][2]["title"] == "Le Feuilleton" and home[1][2]["data"]["image"].startswith("https://")
    assert notifier.test() == (2, 1)


def test_sans_home_assistant(notifier):
    assert notifier.broker() is None
    with pytest.raises(CatalogError):
        notifier.services()


def test_mqtt(notifier, store):
    row = order(store, 1)
    store.ep_set(row["id"], status="fait", file="/media/a.mp4", size=5)
    notifier.save({}, ["done"], "fr")
    broker = notifier.client = Broker()
    notifier._connected(broker, None, None, types.SimpleNamespace(is_failure=False), None)
    topics = {t: (p, retain) for t, p, retain in broker.sent}
    event = json.loads(topics["homeassistant/event/nidoreplay/programme/config"][0])
    assert event["event_types"] == ["telecharge", "en_ligne", "bientot"] and topics["nidoreplay/etat"] == ("online", True)
    assert json.loads(topics["nidoreplay/dernier"][0])["nom"] == "Le Feuilleton · S03E01 · Titre 1"
    broker.sent.clear()
    notifier.handle("done", row["id"])
    (topic, payload, retain), last = broker.sent
    assert topic == "nidoreplay/programme" and not retain and json.loads(payload)["event_type"] == "telecharge" and last[2]
    broker.sent.clear()
    notifier.save({}, [], "fr")
    notifier.connect()  # désactivé : les entités sont retirées
    assert all(p == "" and retain for _, p, retain in broker.sent) and len(broker.sent) == 6 and notifier.client is None


def test_broker(notifier, home, monkeypatch):
    assert not notifier.config()["mqtt"] and notifier.broker()["host"] == "core-mosquitto"
    monkeypatch.setenv("MQTT_HOST", "10.0.0.2")
    assert notifier.config()["mqtt"] and notifier.broker()["host"] == "10.0.0.2"


@pytest.mark.parametrize("address, ok", [("8.8.8.8", True), ("192.168.0.10", False), ("127.0.0.1", False), ("172.30.32.2", False)])
def test_adresse_push(monkeypatch, address, ok):
    monkeypatch.setattr(notify.socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", (address, 443))])
    assert public_address("https://push.test/x") is ok and not public_address("http://push.test/x")


def test_push(notifier, store, monkeypatch):
    import pywebpush
    assert notifier.push_key() == notifier.push_key()
    monkeypatch.setattr(notify, "public_address", lambda url: "lan" not in url)
    with pytest.raises(CatalogError):
        notifier.subscribe("https://lan/x", "k", "a", "fr")
    for name in ("un", "deux", "un"):
        notifier.subscribe(f"https://push.test/{name}", "k", "a", "en")
    assert [d["endpoint"][-4:] for d in notifier.devices()] == ["deux", "t/un"]
    seen = []

    def webpush(info, data, **more):
        seen.append(json.loads(data))
        if info["endpoint"].endswith("deux"):
            raise pywebpush.WebPushException("parti", response=types.SimpleNamespace(status_code=410, text=""))
    monkeypatch.setattr(pywebpush, "webpush", webpush)
    notifier.handle("done", order(store, 1)["id"])
    assert len(seen) == 2 and seen[0]["body"].startswith("Episode downloaded")
    assert [d["endpoint"] for d in notifier.devices()] == ["https://push.test/un"]  # appareil parti : oublié


def guide_row(start, title="Le Feuilleton", **more):
    return {"channel": "France 3", "rank": 1, "start": int(start), "stop": int(start) + 1500, "title": title, "subtitle": "", "category": "", "number": "",
            "summary": ""} | more


def tv(store, name="Le Feuilleton", **more):
    return store.save_sub(SUB_DEFAULT | {"name": name, "kind": "tv", "source": "tv", "ref": name, "download": False, "alert_tv": True} | more)


@pytest.mark.parametrize("sub, title, ok", [
    ({"name": "Un si grand soleil"}, "Un si grand soleil : épisode 12", True), ({"name": "Journal"}, "Journal de la nuit", False),
    ({"name": "Journal"}, "JOURNAL", True), ({"name": "x", "tv_title": "19/20"}, "19/20", True),
    ({"name": "x", "kind": "search", "ref": "patinage artistique"}, "Championnat de patinage artistique", True), ({"name": "x"}, "Le x", False)])
def test_titre_du_guide(sub, title, ok):
    assert same(SUB_DEFAULT | sub, norm(title)) is ok


def test_passages_annonces_une_fois(store):
    now = 1_798_000_000
    sub = tv(store)
    store.save_guide([guide_row(now + 600, number="S01E05"), guide_row(now + 600, channel="France 3 HD", rank=9), guide_row(now + 40_000, number="S01E05"),
                      guide_row(now + 90_000, number="S01E06"), guide_row(now - 1000), guide_row(now + 600, "Autre")])
    airings = Airings(store, None)
    assert [r["start"] - now for r in airings.of(store.subs(sub)[0], now)] == [-1000, 600, 40_000, 90_000]
    assert airings.due(300, now) == []  # trop tôt
    assert [(r["start"] - now, r["channel"], r["series"]) for r in airings.due(900, now)] == [(600, "France 3", "Le Feuilleton")]
    assert airings.due(900, now + 60) == []
    assert airings.due(900, now + 39_500) == []  # rediffusion du même épisode
    assert len(airings.due(900, now + 89_500)) == 1
    assert [r["start"] - now for r in airings.upcoming(now)] == [600, 40_000, 90_000]
    store.sub_set(sub, enabled=0)
    assert airings.upcoming(now) == []


def test_sous_titre_identique_chaque_jour(store):
    now = 1_798_000_000
    tv(store)
    store.save_guide([guide_row(now + d * 86400, subtitle="Magazine") for d in range(3)])
    airings = Airings(store, None)
    assert [len(airings.due(0, now + d * 86400)) for d in range(3)] == [1, 1, 1]


def test_suivre_sans_telecharger(engine, store, site, catalog):  # noqa: F811
    seen = []
    engine.on_new = seen.append
    sub = follow(store, download=False, alert_new=True)
    assert engine.check(sub) == 0 and not seen  # ce qui est déjà en ligne n'est pas une nouveauté
    site.episodes.append(ep(6))
    catalog.http.cache.clear()
    assert engine.check(sub) == 0 and engine.pick() is None
    row = store.rows("SELECT * FROM episodes WHERE video_id='9006'")[0]
    assert seen == [[row["id"]]] and row["message"] == "Nouvelle sortie, non téléchargée"
    assert engine.check(sub) == 0 and len(seen) == 1


def test_annonces(notifier, store, home):
    notifier.save({"mobile_app_tel": list(KINDS)}, list(KINDS), "fr", 10)
    notifier.client = Broker()
    rows = [order(store, n)["id"] for n in (1, 2, 3, 4)]
    notifier.new(rows[:2])
    notifier.new(rows)
    start = datetime(2099, 1, 1, 20, 45).timestamp()
    notifier.air(guide_row(start, subtitle="Épisode 5") | {"series": "Le Feuilleton", "image": None, "sub": 7})
    while not notifier.jobs.empty():
        job = notifier.jobs.get()
        if job:
            notifier.handle(*job)
    assert [c[2]["message"] for c in home] == ["En ligne : S03E01 · Titre 1", "En ligne : S03E02 · Titre 2", "4 nouveautés en ligne",
                                               "À 20:45 sur France 3 : Épisode 5"]
    kinds = [json.loads(p)["event_type"] for _, p, _ in notifier.client.sent]
    assert kinds == ["en_ligne"] * 6 + ["bientot"]


def test_capteur_de_la_prochaine_diffusion(notifier):
    broker = notifier.client = Broker()
    notifier.publish_next()
    notifier.publish_next()  # inchangé : pas publié à nouveau
    notifier.upcoming = lambda: [guide_row(4_070_908_800 + n, series="Le Feuilleton", image=None) for n in range(12)]
    notifier.publish_next()
    empty, full = (json.loads(p) for _, p, _ in broker.sent)
    assert empty == {"debut": None, "a_venir": []} and full["chaine"] == "France 3" and len(full["a_venir"]) == 10
    assert datetime.fromisoformat(full["debut"]).tzinfo


def test_chaque_destination_a_son_choix(notifier, store, home, monkeypatch):
    pushed = []
    monkeypatch.setattr(notify, "public_address", lambda url: True)
    monkeypatch.setattr(notifier, "send_push", lambda device, payload: pushed.append((device["endpoint"], payload["body"])) or True)
    notifier.subscribe("https://push.test/a", "k", "a", "fr", ["new"])
    notifier.subscribe("https://push.test/b", "k", "a", "fr", [])
    notifier.save({"famille": ["air"], "mobile_app_tel": ["done", "air"]}, ["new"], "fr")
    broker = notifier.client = Broker()
    row = order(store, 1)["id"]
    show = guide_row(4_070_908_800) | {"series": "Le Feuilleton", "image": None, "sub": 7}
    for kind, what in (("done", row), ("new", row), ("air", show)):
        notifier.handle(kind, what)
    assert [c[1].rsplit("/", 1)[1] for c in home] == ["mobile_app_tel", "famille", "mobile_app_tel"]
    assert pushed == [("https://push.test/a", "En ligne : S03E01 · Titre 1")]
    assert [json.loads(p)["event_type"] for t, p, _ in broker.sent if t.endswith("/programme")] == ["en_ligne"]
