import re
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


def test_entrees_refusees(user):
    assert user.get("/api/folders?path=/etc").status_code == 400
    assert user.post("/api/folders", json={"parent": ROOTS, "name": "../x"}).status_code == 400
    bad = {"source": "francetv", "id": "1", "title": "x", "url": "https://exemple.test/a"}
    assert user.post("/api/episodes", json={"video": bad}).status_code == 422
    settings = user.get("/api/state").json()["settings"]
    assert user.put("/api/settings", json=settings | {"times": ["25:00"]}).status_code == 422


def test_versions_alignees():
    assert re.search(r'^version: "(.+)"', (ROOT / "config.yaml").read_text(), re.M)[1] == VERSION
    assert re.search(r"^## (\S+)", (ROOT / "CHANGELOG.md").read_text(), re.M)[1] == VERSION
