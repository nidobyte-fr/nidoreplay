import json

import httpx
import pytest

from app.catalog import CatalogError
from app.servers import Servers

KEY = "cle-admin"


class Fake:
    """Plex, Emby et Jellyfin : chacun refuse une clé absente de l'en-tête qu'il attend."""

    def __init__(self):
        self.seen, self.down, self.slow = [], False, False

    def __call__(self, request):
        path, h = request.url.path, request.headers
        self.seen.append((request.method, str(request.url)))
        if self.down:
            raise httpx.ConnectError("éteint")
        given = {"plex.test": h.get("x-plex-token"), "emby.test": h.get("x-emby-token"), "jellyfin.test": h.get("authorization", "").removeprefix("MediaBrowser Token=").strip('"')}[request.url.host]
        if given != KEY:
            return httpx.Response(401)
        if path == "/library/sections":
            return httpx.Response(200, json={"MediaContainer": {"Directory": [{"key": "1", "type": "movie", "title": "Films"}, {"key": "2", "type": "show", "title": "Séries"}, {"key": "3", "type": "artist", "title": "Musique"}]}})
        if path == "/":
            return httpx.Response(200, json={"MediaContainer": {"friendlyName": "Salon"}})
        if path == "/System/Info":
            return httpx.Response(200, json={"ServerName": "Salon"})
        if path == "/Library/VirtualFolders/Query" and request.url.host == "emby.test":
            return httpx.Response(200, json={"Items": [{"Name": "Séries", "ItemId": "abc"}]})
        if path == "/Library/VirtualFolders" and request.url.host == "jellyfin.test":
            return httpx.Response(200, json=[{"Name": "Séries", "ItemId": "abc"}])
        if path == "/Library/Refresh" and request.method == "POST":
            if self.slow:
                raise httpx.ReadTimeout("analyse en cours")
            return httpx.Response(204)
        if path.endswith("/refresh") and request.method == "GET":
            return httpx.Response(200)
        return httpx.Response(404)


@pytest.fixture
def fake():
    return Fake()


@pytest.fixture
def servers(store, fake):
    return Servers(store, httpx.MockTransport(fake))


@pytest.mark.parametrize("kind", ["plex", "emby", "jellyfin"])
def test_connexion_puis_analyse(servers, store, fake, kind):
    servers.connect(kind, f" http://{kind}.test:1234/ ", KEY)
    assert servers.public()[kind]["name"] == "Salon" and KEY not in json.dumps(servers.public())
    fake.seen.clear()
    servers.done({"series": "Le Feuilleton"})
    servers.turn()
    wanted = [("GET", f"http://plex.test:1234/library/sections/{n}/refresh") for n in (1, 2)] if kind == "plex" else [("POST", f"http://{kind}.test:1234/Library/Refresh")]
    assert fake.seen == wanted and not store.get("scans")
    assert [j["kind"] for j in store.journal()] == ["scan", "server"] and KEY not in json.dumps(store.journal())


def test_bibliotheque_plex_choisie(servers, fake):
    servers.connect("plex", "http://plex.test", KEY)
    servers.connect("plex", "http://plex.test", "", "2")  # même adresse : la clé enregistrée suffit
    fake.seen.clear()
    servers.scan("plex")
    assert fake.seen == [("GET", "http://plex.test/library/sections/2/refresh")]


def test_cle_jamais_envoyee_ailleurs(servers, fake):
    servers.connect("plex", "http://plex.test", KEY)
    fake.seen.clear()
    with pytest.raises(CatalogError, match="Indiquez la clé"):
        servers.connect("plex", "http://autre.test", "")
    assert not fake.seen


def test_refus_expliques(servers, fake):
    with pytest.raises(CatalogError, match="refusé la clé"):
        servers.connect("jellyfin", "http://jellyfin.test", "fausse")
    with pytest.raises(CatalogError, match="vérifiez l'adresse"):
        servers.connect("emby", "http://emby.test/inconnu", KEY)
    fake.down = True
    with pytest.raises(CatalogError, match="ne répond pas"):
        servers.connect("plex", "http://plex.test", KEY)
    assert not servers.known()


def test_attend_la_fin_de_la_serie(servers, store, fake):
    servers.connect("emby", "http://emby.test", KEY)
    fake.seen.clear()
    servers.expects = lambda series: True
    servers.done({"series": "Le Feuilleton"})
    servers.turn()
    assert not fake.seen
    servers.turn(store.get("scans")["emby"]["since"] + 601)
    assert len(fake.seen) == 1


def test_serveur_eteint_puis_abandon(servers, store, fake):
    servers.connect("emby", "http://emby.test", KEY)
    fake.down = True
    servers.done({"series": "X"})
    at = store.get("scans")["emby"]["next"]
    for delay in (0, 60, 300, 1800):
        at += delay
        servers.turn(at)
    assert not store.get("scans")
    assert [j["level"] for j in store.journal() if j["kind"] == "scan"] == ["error", "warn"]
    assert "ne répond pas" in servers.public()["emby"]["last"]["error"]


def test_emby_repond_apres_l_analyse(servers, fake):
    servers.connect("emby", "http://emby.test", KEY)
    fake.slow = True
    servers.scan("emby")
    assert servers.public()["emby"]["last"]["error"] == ""
