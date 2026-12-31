import json
import types

import httpx
import pytest

from app import notify
from app.catalog import CatalogError
from app.notify import Notifier, message, public_address
from tests.test_engine import engine, order  # noqa: F401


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
    notifier.save(["panne", "mobile_app_tel"], False, "fr")
    notifier.send(order(store, 1))  # le premier service échoue, le second reçoit quand même
    assert [c[1] for c in home] == ["/core/api/services/notify/panne", "/core/api/services/notify/mobile_app_tel"]
    assert home[1][2]["title"] == "Le Feuilleton" and home[1][2]["data"]["image"].startswith("https://")
    assert notifier.test() == (1, 1)


def test_sans_home_assistant(notifier):
    assert notifier.broker() is None
    with pytest.raises(CatalogError):
        notifier.services()


def test_mqtt(notifier, store):
    row = order(store, 1)
    store.ep_set(row["id"], status="fait", file="/media/a.mp4", size=5)
    broker = notifier.client = Broker()
    notifier._connected(broker, None, None, types.SimpleNamespace(is_failure=False), None)
    topics = {t: (p, retain) for t, p, retain in broker.sent}
    event = json.loads(topics["homeassistant/event/nidoreplay/episode/config"][0])
    assert event["event_types"] == ["telecharge"] and topics["nidoreplay/etat"] == ("online", True)
    assert json.loads(topics["nidoreplay/dernier"][0])["nom"] == "Le Feuilleton · S03E01 · Titre 1"
    broker.sent.clear()
    notifier.publish(store.episode(row["id"]))
    (topic, payload, retain), last = broker.sent
    assert topic == "nidoreplay/episode" and not retain and json.loads(payload)["event_type"] == "telecharge" and last[2]
    broker.sent.clear()
    notifier.save([], False, "fr")
    notifier.connect()  # désactivé : les entités sont retirées
    assert all(p == "" and retain for _, p, retain in broker.sent) and len(broker.sent) == 4 and notifier.client is None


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
    notifier.send(order(store, 1))
    assert len(seen) == 2 and seen[0]["body"].startswith("Episode downloaded")
    assert [d["endpoint"] for d in notifier.devices()] == ["https://push.test/un"]  # appareil parti : oublié
