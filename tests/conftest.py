import json
import os
import sys
import tempfile
from pathlib import Path

ROOTS = tempfile.mkdtemp()
os.environ.update(NIDOREPLAY_NO_WORKER="1", NIDOREPLAY_PASSWORD="motdepasse-test", NIDOREPLAY_DATA=tempfile.mkdtemp(), NIDOREPLAY_ROOTS=ROOTS)
os.environ.pop("SUPERVISOR_TOKEN", None)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx  # noqa: E402
import pytest  # noqa: E402

from app.catalog import Catalog, Http  # noqa: E402

DAY = 1_798_000_000


def ep(n, **more):
    return {"id": 9000 + n, "type": "integrale", "title": f"Épisode {n}", "episode_title": f"S3 E{n} - Titre {n}", "si_id": f"uuid-{n}",
            "begin_date": DAY - (100 - n) * 86400, "duration": 1500, "description": "<p>Résumé</p>",
            "program": {"label": "Le Feuilleton"}, "images": [{"type": "vignette_16x9", "urls": {"w:400": "https://img.test/a.jpg"}}]} | more


class Site:
    """Fausses API des chaînes : les épisodes en ligne se changent pendant un test."""

    def __init__(self):
        self.episodes = [ep(n) for n in range(1, 6)] + [ep(50, type="extrait", episode_title="Bande-annonce")]
        self.down, self.seen = False, []

    def __call__(self, request):
        path, q = request.url.path, request.url.params
        self.seen.append(str(request.url))
        if self.down:
            return httpx.Response(503)
        if path == "/apps/regions/france-3/programs":
            page = int(q["page"])
            shows = [{"type": "program", "label": "Le Feuilleton", "program_path": "france-3_le-feuilleton"},
                     {"type": "program", "label": "Autre émission", "program_path": "france-3_autre"}]
            return httpx.Response(200, json={"items": shows[page:page + 1], "cursor": {"next": 1 if page == 0 else None}})
        if path == "/generic/taxonomy/france-3/contents":
            return httpx.Response(200, json={"collections": [{"items": self.episodes}]})
        if path == "/generic/taxonomy/france-3_le-feuilleton/contents":
            return httpx.Response(200, json={"items": self.episodes, "cursor": {"next": None}})
        if path == "/apps/search":
            return httpx.Response(200, json={"collections": [
                {"type": "playlist_program", "items": [{"id": 1, "type": "program", "label": "Le Feuilleton", "program_path": "france-3_le-feuilleton"}]},
                {"type": "playlist_video", "items": [{"id": 9005, "type": "integrale", "title": "Titre 5", "episode_title": "S3 E5 - Titre 5"}]}]})
        if path == "/standard/publish/contents/9005":
            return httpx.Response(200, json={"content_has_medias": [{"media": {}}, {"media": {"si_id": "uuid-5"}}]})
        if path.startswith("/api/emac/v4/fr/web/pages/"):
            return httpx.Response(200, json={"zones": [{"title": "Séries", "content": {"data": [
                {"programId": "RC-012345", "title": "Une série", "mainImage": {"url": "https://img.test/__SIZE__/x"}},
                {"programId": "123456-000-A", "title": "Un documentaire", "duration": 3000, "availability": {"start": "2026-12-01T04:00:00Z"}},
                {"programId": None, "title": "Rubrique"}]}}, {"title": "Vide", "content": None}]})
        return httpx.Response(404)


@pytest.fixture
def site():
    return Site()


@pytest.fixture
def catalog(site):
    flat = json.loads('[{"id": "123456-001-A", "title": "Une série", "alt_title": "Le départ (1/6)", "duration": 2700}, {"id": "x"}]')
    return Catalog(Http(httpx.MockTransport(site)), lambda url: flat)


@pytest.fixture
def store(tmp_path):
    from app.store import Store
    return Store(str(tmp_path / "t.db"))


@pytest.fixture
def media(tmp_path):
    (tmp_path / "media" / "Series").mkdir(parents=True)
    return tmp_path / "media"
