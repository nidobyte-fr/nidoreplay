import gzip
import time
from datetime import datetime, timezone

import pytest

from app.catalog import CatalogError, FranceTV, channel_support, clean, numbering, parse_guide
from tests.conftest import ep


def test_numerotation():
    assert numbering("S7 E6 - Terre") == (7, 6, "Terre")
    assert numbering("Saison 2 Épisode 14") == (2, 14, "")
    assert numbering("Sel et E12") == (None, None, "Sel et E12")


def test_programmes_sur_plusieurs_pages(catalog):
    assert [p["title"] for p in catalog.programs("france-3")] == ["Autre émission", "Le Feuilleton"]


def test_episodes_france_tv(catalog):
    items = catalog.episodes("francetv", "france-3_le-feuilleton")
    assert len(items) == 6
    assert (items[0]["season"], items[0]["episode"], items[0]["title"], items[0]["url"]) == (3, 1, "Titre 1", "francetv:uuid-1")
    assert items[0]["summary"] == "Résumé" and items[0]["image"] == "https://img.test/a.jpg"


def test_recherche_sans_identifiant_video(catalog):
    items, errors = catalog.search("feuilleton", ["francetv"])
    assert [i["kind"] for i in items] == ["program", "video"] and not errors
    assert items[1]["url"] == "" and catalog.address(items[1]) == "francetv:uuid-5"


def test_arte(catalog):
    assert [p["ref"] for p in catalog.programs("arte")] == ["RC-012345"]
    assert catalog.latest("arte")[0]["day"] == "2026-12-01"
    [first] = catalog.episodes("arte", "RC-012345")
    assert first["id"] == "123456-001-A" and first["episode"] == 1


def test_panne_annoncee(catalog, site):
    site.down = True
    with pytest.raises(CatalogError, match="503"):
        catalog.episodes("francetv", "france-3_le-feuilleton")
    with pytest.raises(CatalogError):
        catalog.episodes("francetv", "../secret")


def test_guide():
    xml = """<tv><channel id="F3"><display-name>France 3 HD</display-name></channel>
    <programme start="20261227203000 +0100" stop="20261227210000 +0100" channel="F3"><title>Le Feuilleton</title><sub-title>Suite</sub-title></programme>
    <programme start="20251227203000 +0100" stop="20251227210000 +0100" channel="F3"><title>Vieux</title></programme></tv>"""
    rows = parse_guide(gzip.compress(xml.encode()), now=datetime(2026, 12, 27, 12, tzinfo=timezone.utc))
    assert [(r["channel"], r["title"], r["subtitle"]) for r in rows] == [("France 3 HD", "Le Feuilleton", "Suite")]
    assert [channel_support(c) for c in ("France 3 HD", "Arte", "TF1", "TF1 Séries Films", "W9", "CNews")] == ["replay", "replay", "drm", "drm", "drm", "non"]


def test_derniers_replays_de_toutes_les_chaines(catalog, site):
    site.episodes.append(ep(9, begin_date=int(time.time()) + 3 * 86400))  # pas encore diffusé
    items, errors = catalog.latest_all()
    assert {i["channel"] for i in items} == {"France 3", "Arte"} and errors  # les autres chaînes sont en panne
    assert [i["day"] for i in items] == sorted((i["day"] for i in items), reverse=True)
    assert not {"9009", "9050"} & {i["id"] for i in items}
    site.down = True
    catalog.http.cache.clear()
    with pytest.raises(CatalogError):
        catalog.latest_all()


class Page:
    def __init__(self, text):
        self.text = text

    def get(self, *_args, **_more):
        return self.text.encode()


def test_secours_par_la_page_du_site():
    card = '<a class="c" href="/france-3/le-feuilleton/{0}"><span>S3 E5 - Titre</span><span>25 min</span></a>'
    page = card.format("123-titre.html") + card.format("124-autre.html?x=1") + '<a href="/france-3/autre/9-non.html">Non</a><a href="/x">'
    [only] = FranceTV(Page(page))._site("france-3_le-feuilleton", 0)
    assert (only["id"], only["season"], only["episode"], only["title"]) == ("123", 3, 5, "Titre")


def test_page_piegee_lue_rapidement():
    start = time.monotonic()
    for piece in ("<", "<a ", '<a href="/x/y/', '<a href="/x/y/1-a.html">', '<a href="/x/y/1-a/2-b/', "<span>"):
        FranceTV(Page(piece * 100_000))._site("x_y", 0)
        clean(piece * 100_000)
    assert time.monotonic() - start < 5
