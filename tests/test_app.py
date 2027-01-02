import ast
import json
import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import VERSION, main
from tests.conftest import ROOTS

ROOT = Path(__file__).resolve().parent.parent
H = {"x-nidoreplay": "1"}


@pytest.fixture
def client(catalog):
    with TestClient(main.app) as c:
        main.catalog = main.engine.catalog = catalog
        c.headers.update(H)
        yield c


@pytest.fixture
def user(client):
    assert client.post("/api/login", json={"password": "motdepasse-test"}).status_code == 200
    Path(ROOTS, "Series").mkdir(exist_ok=True)
    return client


def test_acces(client):
    assert client.get("/api/state").status_code == 401
    assert client.post("/api/login", json={"password": "non"}).status_code == 401
    client.post("/api/login", json={"password": "motdepasse-test"})
    assert client.get("/api/state").status_code == 200
    assert client.put("/api/settings", json={}, headers={"x-nidoreplay": "0"}).status_code == 403


@pytest.fixture
def addon(client, monkeypatch):
    monkeypatch.setattr(main, "ADDON", True)
    monkeypatch.setattr(main, "_failures", [])
    return client


def test_addon_acces_direct(addon, monkeypatch):
    monkeypatch.setattr(main, "PASSWORD", "")
    assert addon.get("/").status_code == 200 and addon.get("/api/state").status_code == 401
    refused = addon.post("/api/login", json={"password": ""})
    assert refused.status_code == 403 and "admin_password" in refused.json()["detail"]
    monkeypatch.setattr(main, "PASSWORD", "choisi")
    assert addon.post("/api/login", json={"password": "choisi"}).status_code == 200
    direct = addon.get("/api/state")
    assert direct.status_code == 200 and direct.json()["addon"] and direct.headers["x-frame-options"] == "DENY"
    assert "choisi" not in direct.text


def test_ingress_sans_mot_de_passe(addon, monkeypatch):
    from starlette.requests import Request
    seen = Request({"type": "http", "client": (main.INGRESS_PEER, 1), "headers": []})
    assert main._allowed(seen)
    monkeypatch.setattr(main, "ADDON", False)
    assert not main._allowed(seen)  # en Docker, cette adresse ne prouve rien


def test_repere_de_la_branche_dev(user, monkeypatch):
    assert user.get("/api/state").json()["dev"] is False
    monkeypatch.setattr(main, "DEV", True)
    assert user.get("/api/state").json()["dev"] is True


def test_installable_sans_connexion(client):
    manifest = client.get("/manifest.webmanifest")
    assert manifest.headers["content-type"].startswith("application/manifest+json")
    icons = manifest.json()["icons"]
    assert {i["sizes"] for i in icons} == {"192x192", "512x512"} and any(i.get("purpose") == "maskable" for i in icons)
    for name in [i["src"] for i in icons] + ["icon.svg", "icon-180.png"]:
        assert client.get("/" + name).status_code == 200
    assert client.get("/main.py").status_code == 401


def test_blocage_apres_dix_echecs(addon):
    codes = [addon.post("/api/login", json={"password": "non"}).status_code for _ in range(11)]
    assert codes == [401] * 10 + [429]


def test_parcours(user):
    sub = {"name": "Le Feuilleton", "kind": "program", "source": "francetv", "ref": "france-3_le-feuilleton", "pick": "last", "last": 2}
    assert user.post("/api/subs", json=sub).status_code == 400  # aucun dossier
    folder = user.post("/api/folders", json={"parent": f"{ROOTS}/Series", "name": "TV"}).json()["path"]
    settings = user.get("/api/state").json()["settings"] | {"folder": folder}
    assert user.put("/api/settings", json=settings).status_code == 200
    seen = user.post("/api/subs/preview", json=sub).json()
    assert (seen["total"], seen["kept"], seen["first"]) == (6, 5, 2)
    assert seen["path"].endswith("/TV/Le Feuilleton/Season 03/Le Feuilleton - S03E05 - Titre 5.mp4")
    made = user.post("/api/subs", json=sub).json()
    assert made["added"] == 2 and user.post("/api/subs", json=sub).status_code == 409
    state = user.get("/api/state").json()
    assert state["subs"][0]["counts"] == {"attente": 2, "ignore": 3} and len(state["episodes"]) == 2
    items = user.get("/api/programs/francetv/france-3_le-feuilleton").json()["items"]
    one = next(i for i in items if i["status"] == "ignore")
    assert user.post("/api/episodes", json={"video": {k: v for k, v in one.items() if k not in ("status", "kind", "type")}}).status_code == 200
    assert user.delete(f"/api/subs/{made['id']}").status_code == 200
    assert {e["status"] for e in user.get("/api/state").json()["episodes"]} <= {"attente", "annule"}


def test_lecture(user):
    show = Path(ROOTS, "Series", "Le Film")
    show.mkdir()
    (show / "Le Film.mp4").write_bytes(b"0123456789")
    user.put("/api/settings", json=user.get("/api/state").json()["settings"] | {"folder": f"{ROOTS}/Series"})
    main.store.add_episode({"source": "arte", "id": "film", "title": "Le Film", "program": "", "season": None, "episode": None, "day": None}, "fait")
    main.store.run("UPDATE episodes SET file=? WHERE video_id='film'", str(show / "Le Film.mp4"))
    key = next(f["key"] for g in user.get("/api/library").json()["shows"] for f in g["files"])
    part = user.get(f"/api/video/{key}", headers={"range": "bytes=2-4"})
    assert (part.status_code, part.content, part.headers["content-type"]) == (206, b"234", "video/mp4")
    assert user.get(f"/api/video/{key}/subtitles").text.startswith("WEBVTT")
    assert user.get("/api/video/inconnu").status_code == 400
    cookies = dict(user.cookies)
    user.cookies.clear()
    assert user.get(f"/api/video/{key}").status_code == 401
    user.cookies.update(cookies)
    assert user.delete(f"/api/video/{key}").status_code == 200 and not show.exists()


def test_entrees_refusees(user):
    assert user.get("/api/folders?path=/etc").status_code == 400
    assert user.post("/api/folders", json={"parent": ROOTS, "name": "../x"}).status_code == 400
    bad = {"source": "francetv", "id": "1", "title": "x", "url": "https://exemple.test/a"}
    assert user.post("/api/episodes", json={"video": bad}).status_code == 422
    settings = user.get("/api/state").json()["settings"]
    assert user.put("/api/settings", json=settings | {"times": ["25:00"]}).status_code == 422


def test_suivre_un_programme_tv(client, monkeypatch):
    client.post("/api/login", json={"password": "motdepasse-test"})
    main.store.run("DELETE FROM settings WHERE key='settings'")  # aucun dossier choisi
    now = int(time.time())
    rows = [{"channel": "TF1", "rank": 1, "start": now + 3600, "stop": now + 7200, "title": "Koh-Lanta", "subtitle": "", "category": "", "number": "", "summary": ""}]
    monkeypatch.setattr(type(main.catalog), "guide", lambda self: rows)
    sub = {"name": "Koh-Lanta", "kind": "tv", "source": "tv", "ref": "Koh-Lanta", "alert_air": True, "reminder": "eve"}
    assert client.post("/api/subs", json=sub | {"kind": "program"}).status_code == 400
    made = client.post("/api/subs", json=sub).json()
    assert client.get(f"/api/guide?start={now}&stop={now + 9000}&refresh=true").json()["items"][0]["sub"] == made["id"]
    seen = next(s for s in client.get("/api/state").json()["subs"] if s["id"] == made["id"])
    assert seen["air"]["channel"] == "TF1" and not seen["download"] and seen["next"] is None
    client.delete(f"/api/subs/{made['id']}")


def test_reglages_des_notifications(user):
    seen = user.get("/api/notifications").json()
    assert seen["services"] == [] and not seen["mqtt"] and not seen["broker"] and len(seen["key"]) == 87
    assert user.put("/api/notifications", json={"ha": {"../x": ["done"]}, "mqtt": []}).status_code == 422
    assert user.put("/api/notifications", json={"ha": {"mobile_app_tel": ["air"], "autre": []}, "mqtt": []}).status_code == 200
    assert user.get("/api/notifications").json()["ha"] == {"mobile_app_tel": ["air"]}
    device = {"endpoint": "https://127.0.0.1/x", "p256dh": "k", "auth": "a"}
    assert user.post("/api/notifications/device", json=device).status_code == 400
    assert "private" not in user.get("/api/notifications").text + user.get("/api/state").text
    assert user.post("/api/notifications/test").json() == {"sent": 0, "failed": 1}


def test_versions_alignees():
    assert re.search(r"NIDOREPLAY_VERSION:-([\d.]+)\}", (ROOT / "docker-compose.yml").read_text())[1] == VERSION
    assert re.search(r"^## (\S+)", (ROOT / "CHANGELOG.md").read_text(), re.M)[1] == VERSION


def _server_messages():
    """Tous les messages que le serveur peut montrer, valeurs remplacées par un mot ou un nombre."""
    def text(node):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return [node.value]
        if isinstance(node, ast.JoinedStr):
            return ["".join(p.value if isinstance(p, ast.Constant) else "12" for p in node.values)]
        if isinstance(node, ast.IfExp):
            return text(node.body) + text(node.orelse)
        return []

    for path in (ROOT / "app").glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            found = []
            if isinstance(node, ast.Call):
                name = getattr(node.func, "id", getattr(node.func, "attr", ""))
                if name in ("CatalogError", "HTTPException", "fail"):
                    found = [t for a in node.args for t in text(a)]
                found += [t for k in node.keywords if k.arg == "message" for t in text(k.value)]
            elif isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") in ("note", "empty"):
                found = text(node.value)
            elif isinstance(node, ast.Dict):
                found = [t for k, v in zip(node.keys, node.values, strict=True) if getattr(k, "value", "") == "detail" for t in text(v)]
            yield from (t for t in found if t.strip(" ;"))


def test_tout_est_traduit():
    page = (ROOT / "app/web/index.html").read_text()
    english = json.loads(re.search(r"^const EN = (.*);$", page, re.M)[1])
    patterns = [p for p, _ in json.loads(re.search(r"^const EN_SERVER = (.*);$", page, re.M)[1])]
    used = {json.loads(m) for m in re.findall(r'\bL\(("(?:[^"\\]|\\.)*")', page)}
    assert len(used) > 150 and not used - set(english)
    for fr, en in english.items():
        assert set(re.findall(r"\{\w+\}", fr)) == set(re.findall(r"\{\w+\}", en)), fr
    messages = set(_server_messages())
    assert len(messages) > 40
    assert not [m for m in messages if m not in english and not any(re.search(p, m) for p in patterns)]


def test_journal_et_serveurs(user):
    assert user.get("/api/journal").json()["items"][-1]["kind"] == "started"
    assert user.get("/api/journal?group=inconnu").status_code == 422
    assert user.get("/api/servers").json() == {}
    for url in ("ftp://x", "http://a@b", "http://x/?a=1", ""):
        assert user.put("/api/servers/plex", json={"url": url, "token": "x"}).status_code == 422
    assert user.put("/api/servers/kodi", json={"url": "http://x", "token": "x"}).status_code == 422
    assert user.post("/api/servers/plex/scan").status_code == 400


def test_file_dans_l_ordre_des_telechargements(user):
    from app import main
    from tests.conftest import ep
    france = main.catalog.sources["francetv"]
    for n in (8, 7, 6):
        main.store.add_episode(france.item(ep(n, begin_date=1_798_000_000)), "attente", series="Ordre")
    assert [e["episode"] for e in user.get("/api/state").json()["episodes"] if e["series"] == "Ordre"] == [6, 7, 8]
    main.store.run("DELETE FROM episodes WHERE series='Ordre'")


def test_icone_de_notification(user):
    """Android n'en garde que la transparence : une image sans canal alpha y devient un carré."""
    assert 'badge: "icon-badge.png"' in user.get("/sw.js").text
    image = user.get("/icon-badge.png").content
    assert image.startswith(b"\x89PNG") and image[25] == 6  # type 6 : couleurs et transparence


def test_arret_propre(tmp_path):
    """SIGTERM termine avec le code 0, comme le superviseur de Home Assistant l'attend."""
    if sys.platform == "win32":
        pytest.skip("signal absent de Windows")
    env = os.environ | {"NIDOREPLAY_DATA": str(tmp_path), "NIDOREPLAY_ROOTS": str(tmp_path), "NIDOREPLAY_NO_WORKER": "1"}
    server = subprocess.Popen([sys.executable, "-m", "app"], env=env, cwd=Path(__file__).parent.parent)
    try:
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", 8099), 1).close()
                break
            except OSError:
                time.sleep(0.1)
        server.terminate()
        assert server.wait(15) == 0
    finally:
        server.kill()


def test_application_windows(user, monkeypatch, tmp_path):
    assert user.get("/api/state").json()["desktop"] is False
    assert user.post("/api/desktop/folder", json={}).status_code == 404

    class Window:
        said, opened, chosen, alone = [], [], "", False

        def starts_alone(self):
            return self.alone

        def start_alone(self, on):
            self.alone = on

        def choose_folder(self, start):
            return self.chosen

        def open_video(self, path):
            self.opened.append(path)

        def notify(self, title, text):
            self.said.append(title)

    window = Window()
    monkeypatch.setattr(main, "DESKTOP", window)
    monkeypatch.setattr(main.notifier, "desktop", window.notify)
    assert user.get("/api/state").json()["desktop"] is True
    assert user.post("/api/desktop/folder", json={}).json() == {"path": ""}
    window.chosen = str(tmp_path)  # hors des emplacements connus : le choix de la personne l'autorise
    assert user.post("/api/desktop/folder", json={}).json() == {"path": str(tmp_path.resolve())}
    assert main.store.get("places") == [tmp_path.anchor]
    assert user.put("/api/notifications", json={"mqtt": [], "desktop": ["done"]}).status_code == 200
    assert user.post("/api/notifications/test").json() == {"sent": 1, "failed": 0}
    assert window.said == ["NidoReplay"]
    assert user.get("/api/desktop/start").json() == {"enabled": False}
    assert user.put("/api/desktop/start", json={"enabled": True}).json() == {"enabled": True}
    monkeypatch.setattr(main, "DESKTOP", None)
    assert user.get("/api/desktop/start").status_code == 404
