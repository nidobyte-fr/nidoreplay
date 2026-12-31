import json
import time
import types
from datetime import datetime

import httpx
import pytest

from app import notify
from app.airing import Airings, remind_at, same
from app.catalog import CatalogError, norm
from app.notify import KINDS, Notifier, message, public_address, tv_message, when_text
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
    notifier.handle("done", order(store, 1)["id"])
    notifier.flush()  # le premier service échoue, le second reçoit quand même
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
    assert event["event_types"] == ["programme", "bientot", "en_ligne", "telecharge"] and topics["nidoreplay/etat"] == ("online", True)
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
    notifier.flush()
    assert len(seen) == 2 and seen[0]["body"].startswith("Episode downloaded")
    assert [d["endpoint"] for d in notifier.devices()] == ["https://push.test/un"]  # appareil parti : oublié


def guide_row(start, title="Le Feuilleton", **more):
    return {"channel": "France 3", "rank": 1, "start": int(start), "stop": int(start) + 1500, "title": title, "subtitle": "", "category": "", "number": "",
            "summary": ""} | more


def tv(store, name="Le Feuilleton", **more):
    return store.save_sub(SUB_DEFAULT | {"name": name, "kind": "tv", "source": "tv", "ref": name, "download": False, "alert_plan": True, "alert_air": True} | more)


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
    assert airings.due("5", now) == []  # trop tôt
    assert [(r["start"] - now, r["channel"], r["series"]) for r in airings.due("15", now)] == [(600, "France 3", "Le Feuilleton")]
    assert airings.due("15", now + 60) == []
    assert airings.due("15", now + 39_500) == []  # rediffusion du même épisode
    assert len(airings.due("15", now + 89_500)) == 1
    assert [r["start"] - now for r in airings.upcoming(now)] == [600, 40_000, 90_000]
    store.sub_set(sub, enabled=0)
    assert airings.upcoming(now) == []


def test_sous_titre_identique_chaque_jour(store):
    now = 1_798_000_000
    tv(store)
    store.save_guide([guide_row(now + d * 86400, subtitle="Magazine") for d in range(3)])
    airings = Airings(store, None)
    assert [len(airings.due("5", now + d * 86400)) for d in range(3)] == [1, 1, 1]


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
    notifier.save({"mobile_app_tel": list(KINDS)}, list(KINDS), "fr", "30")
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
    assert [c[2]["message"] for c in home] == ["2 nouveaux replays : S03E01, S03E02", "4 nouveaux replays : S03E01, S03E02, S03E03, S03E04",
                                               "Jeudi 1 janvier à 20:45 sur France 3 : Épisode 5"]
    kinds = [json.loads(p)["event_type"] for _, p, _ in notifier.client.sent]
    assert kinds == ["en_ligne"] * 6 + ["bientot"]


def test_telechargements_groupes(notifier, store, home):
    notifier.save({"famille": ["done"]}, [], "fr")
    busy = {"Le Feuilleton"}
    notifier.expects = lambda series: series in busy
    for n in (1, 2, 3):
        notifier.handle("done", order(store, n)["id"])
        notifier.flush()
    assert not home  # d'autres épisodes de la série arrivent
    again = Notifier(store)  # après un redémarrage
    again.flush()
    again.flush()
    assert [c[2]["message"] for c in home] == ["3 nouveaux épisodes téléchargés : S03E01, S03E02, S03E03"]
    notifier.handle("done", order(store, 4)["id"])
    store.set("downloaded", [[e, 0] for e, _ in store.get("downloaded")])
    notifier.flush()  # attente trop longue : annoncé quand même
    assert home[-1][2]["message"] == "Épisode téléchargé : S03E04 · Titre 4"


def test_autres_telechargements_attendus(engine, store):  # noqa: F811
    row = order(store, 1)
    assert engine.expects("Le Feuilleton") and not engine.expects("Autre")
    store.ep_set(row["id"], next_try=time.time() + 3600)  # nouvel essai plus tard : on n'attend pas
    assert not engine.expects("Le Feuilleton")


def test_dates():
    now = datetime(2027, 1, 5, 12).timestamp()
    at = lambda day, hour: datetime(2027, 1, day, hour, 45).timestamp()  # noqa: E731
    assert [when_text(at(d, 20), "fr", now) for d in (5, 6, 7)] == ["aujourd'hui à 20:45", "demain à 20:45", "jeudi 7 janvier à 20:45"]
    assert when_text(at(7, 20), "en", now) == "Thursday 7 January at 20:45"
    rows = [guide_row(at(6, 20), subtitle="Le départ") | {"series": "S"}, guide_row(at(7, 20)) | {"series": "S"}]
    assert tv_message(rows[:1], "fr", "plan", now)[1] == "Programmé demain à 20:45 sur France 3 : Le départ"
    assert tv_message(rows, "fr", "plan", now)[1] == "2 nouveaux épisodes programmés, le prochain demain à 20:45 sur France 3"


def test_moment_du_rappel():
    start = datetime(2027, 1, 7, 20, 45).timestamp()
    seen = [datetime.fromtimestamp(remind_at(start, c)).strftime("%d %H:%M") for c in ("eve", "day", "180", "5")]
    assert seen == ["06 19:00", "07 09:00", "07 17:45", "07 20:40"]
    night = datetime(2027, 1, 7, 0, 30).timestamp()
    assert datetime.fromtimestamp(remind_at(night, "day")).strftime("%d %H:%M") == "07 00:15"


def test_nouveaux_passages_programmes(store):
    now, day = 1_798_000_000, 86400
    sub = tv(store)
    airings = Airings(store, None)
    guide = [guide_row(now + day, number="S01E01"), guide_row(now + 2 * day, number="S01E02")]

    def seen(rows, at=now):
        guide_at = store.get("guide_at", 0)
        store.save_guide(rows)
        store.set("guide_at", guide_at + 1)
        return [[(r["start"] - now) // day for r in group] for group in airings.planned(at)]
    assert seen(guide) == []  # déjà dans le guide quand on commence à suivre
    assert seen(guide) == []
    more = [*guide, guide_row(now + 3 * day, number="S01E03"), guide_row(now + 3 * day + 40_000, number="S01E03"), guide_row(now + 4 * day, number="S01E04")]
    assert seen(more) == [[3, 4]]  # la rediffusion de l'épisode 3 n'est pas comptée
    assert seen(more) == []
    late = [r | {"start": r["start"] + 600, "number": ""} for r in more]  # la grille est décalée de dix minutes
    assert seen(late) == []
    store.save_sub(store.subs(sub)[0] | {"tv_title": "Autre"}, sub)
    assert seen([guide_row(now + 5 * day, "Autre")]) == []  # autre titre suivi : on repart de zéro


def test_reglage_de_la_version_precedente(notifier, store):
    store.set("notify", {"ha": {"famille": ["air"]}, "mqtt": [], "lang": "fr", "minutes": 20})
    assert notifier.config()["reminder"] == "15" and notifier.config()["ha"] == {"famille": ["air"]}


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
    for kind, what in (("done", row), ("new", row), ("air", [show])):
        notifier.handle(kind, what)
    notifier.flush()
    assert sorted(c[1].rsplit("/", 1)[1] for c in home) == ["famille", "mobile_app_tel", "mobile_app_tel"]
    assert pushed == [("https://push.test/a", "Nouveau replay : S03E01 · Titre 1")]
    assert [json.loads(p)["event_type"] for t, p, _ in broker.sent if t.endswith("/programme")] == ["en_ligne"]


def test_chaque_programme_a_son_choix(notifier, store, home):
    now = 1_798_000_000
    tv(store, "Programmé", alert_air=False)
    tv(store, "Rappel", alert_plan=False)
    tv(store, "Tard", alert_plan=False, reminder="180")
    airings = Airings(store, None)
    airings.planned(now)
    store.save_guide([guide_row(now + 3600, name) for name in ("Programmé", "Rappel", "Tard")])
    assert [rows[0]["series"] for rows in airings.planned(now)] == ["Programmé"]
    assert [r["series"] for r in airings.due("15", now)] == ["Tard"]
    assert [r["series"] for r in airings.due("15", now + 3000)] == ["Rappel"]
    notifier.save({"famille": ["done"]}, ["done"], "fr")
    broker = notifier.client = Broker()
    row = order(store, 1)["id"]
    store.run("UPDATE episodes SET sub_id=?, urgent=0 WHERE id=?", follow(store, alert_done=False), row)
    notifier.handle("done", row)
    notifier.flush()
    assert not home and [t for t, *_ in broker.sent] == ["nidoreplay/dernier"]  # le capteur suit quand même
    store.ep_set(row, urgent=1)  # demandé à la main : toujours annoncé
    notifier.handle("done", row)
    notifier.flush()
    assert len(home) == 1


def test_abonnement_de_la_version_precedente(store):
    sub = tv(store)
    store.run("UPDATE subs SET data=? WHERE id=?", json.dumps({"name": "x", "kind": "tv", "ref": "x", "alert_tv": True}), sub)
    seen = store.subs(sub)[0]
    assert seen["alert_plan"] and seen["alert_air"] and seen["alert_done"] and "alert_tv" not in seen
