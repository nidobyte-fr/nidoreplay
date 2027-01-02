"""Mise à jour de yt-dlp, sans réseau."""
import hashlib
import io
import zipfile

import httpx
import pytest

from app import engine as module
from app.catalog import CatalogError
from app.engine import Engine


@pytest.fixture
def tool(monkeypatch, tmp_path):
    """Moteur relié à un faux PyPI, qui propose la version 9999.1.1."""
    def publish(main="print('9999.1.1')", digest=None):
        box = io.BytesIO()
        with zipfile.ZipFile(box, "w") as z:
            z.writestr("yt_dlp/__init__.py", "")
            z.writestr("yt_dlp/version.py", "__version__ = '9999.1.1'\n")
            z.writestr("yt_dlp/__main__.py", main)
            z.writestr("yt_dlp-9999.1.1.data/scripts/yt-dlp", "inutile")
        data = box.getvalue()
        page = {"info": {"version": "9999.1.1"}, "urls": [{"filename": "yt_dlp-9999.1.1-py3-none-any.whl", "url": "https://files/x.whl",
                                                            "digests": {"sha256": digest or hashlib.sha256(data).hexdigest()}}]}
        answer = httpx.MockTransport(lambda r: httpx.Response(200, json=page) if r.url.host == "pypi.org" else httpx.Response(200, content=data))
        real = httpx.Client
        monkeypatch.setattr(module.httpx, "Client", lambda **k: real(transport=answer))
        return Engine(None, None, tmp_path, [])
    return publish


def test_mise_a_jour(tool):
    engine = tool()
    assert engine.version().startswith("20")  # celle livrée avec l'app
    assert engine.update_tool() == engine.version() == "9999.1.1"
    assert sorted(p.name for p in engine.library.iterdir()) == ["yt_dlp"]  # aucun programme ajouté


@pytest.mark.parametrize("broken", [{"digest": "0" * 64}, {"main": "raise SystemExit(1)"}])
def test_mise_a_jour_refusee(tool, broken):
    engine = tool(**broken)
    with pytest.raises(CatalogError):
        engine.update_tool()
    assert engine.version().startswith("20") and not engine.library.exists()
