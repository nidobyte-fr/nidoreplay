import json
import shutil
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from app.catalog import CatalogError
from app.engine import Engine, has, in_window, last_due, next_due, owned, plex_path, subtitles, to_vtt
from app.store import SUB_DEFAULT
from tests.conftest import ep

FAKE = """
import json, pathlib, sys, time
a = sys.argv
url, work = a[-1], pathlib.Path(a[a.index('-P') + 1])
assert a[a.index('--remux-video') + 1] == 'mp4'
if 'uuid-2' in url:
    print('ERROR: [francetv] uuid-2: This video is DRM protected'); sys.exit(1)
if 'uuid-3' in url:
    print('ERROR: [francetv] uuid-3: Unable to download JSON metadata: HTTP Error 500'); sys.exit(1)
if 'uuid-4' in url:
    print('@@10|100|5', flush=True); time.sleep(30)
if 'uuid-5' in url and '--match-filters' in a:
    print('[download] x does not pass filter (duration>=?300), skipping ..'); sys.exit(0)
print('@@50|100|1000'); print('@@NA|NA|NA')
(work / 'video.mp4').write_bytes(b'x' * 1000)
(work / 'video.fr.srt').write_text('1')
(work / 'video.info.json').write_text(json.dumps({'upload_date': '20261201'}))
"""


@pytest.fixture
def engine(store, catalog, media, tmp_path):
    fake = tmp_path / "fake.py"
    fake.write_text(FAKE)
    store.set("settings", {"folder": str(media / "Series"), "min_free_gb": 0})
    return Engine(store, catalog, tmp_path, [str(media)], [sys.executable, str(fake)])


def follow(store, **more):
    return store.save_sub(SUB_DEFAULT | {"name": "Le Feuilleton", "ref": "france-3_le-feuilleton"} | more)


def statuses(store, sub):
    return {r["video_id"]: r["status"] for r in store.rows("SELECT * FROM episodes WHERE sub_id=?", sub)}


def test_seulement_les_prochains(engine, store, site, catalog):
    sub = follow(store)
    assert engine.check(sub) == 0 and set(statuses(store, sub).values()) == {"ignore"}
    site.episodes.append(ep(6))
    catalog.http.cache.clear()
    assert engine.check(sub) == 1 and statuses(store, sub)["9006"] == "attente"
    assert engine.check(sub) == 0


def test_derniers_et_criteres(engine, store):
    sub = follow(store, pick="last", last=2, exclude=["titre 5"])
    assert engine.check(sub) == 2
    got = statuses(store, sub)
    assert [k for k, v in got.items() if v == "attente"] == ["9004", "9003"]
    assert "9050" not in got  # les extraits ne sont jamais pris


def test_rediffusion_non_reprise(engine, store, site, catalog):
    sub = follow(store, pick="all")
    engine.check(sub)
    site.episodes.append(ep(7, id=9999, episode_title="S3 E5 - Titre 5"))
    catalog.http.cache.clear()
    assert engine.check(sub) == 0 and statuses(store, sub)["9999"] == "ignore"


def test_panne_puis_reprise(engine, store, site, catalog):
    sub = follow(store, pick="all")
    site.down = True
    with pytest.raises(CatalogError):
        engine.check(sub)
    s = store.subs(sub)[0]
    assert "503" in s["message"] and not s["last_ok"]
    now = datetime.now().astimezone()
    assert not engine.due(s, now) and engine.due(s, now + timedelta(minutes=31))
    site.down = False
    assert engine.check(sub) == 5  # le choix initial vaut encore


def test_recherche_suivie(engine, store):
    sub = follow(store, kind="search", source="all", ref="feuilleton", pick="all")
    assert engine.check(sub) == 5  # les épisodes du programme trouvé, sans doublon ni extrait


def order(store, n):
    from app.catalog import Http, FranceTV
    store.add_episode(FranceTV(Http()).item(ep(n)), "attente", series="Le Feuilleton", urgent=True)
    return store.rows("SELECT * FROM episodes WHERE video_id=?", str(9000 + n))[0]


def test_telechargement_et_rangement(engine, store, media):
    engine.fetch(order(store, 1))
    row = store.rows("SELECT * FROM episodes")[0]
    base = media / "Series" / "Le Feuilleton" / "Season 03"
    assert row["status"] == "fait" and row["file"] == str(base / "Le Feuilleton - S03E01 - Titre 1.mp4")
    assert sorted(f.name for f in base.iterdir()) == ["Le Feuilleton - S03E01 - Titre 1.fr.srt", "Le Feuilleton - S03E01 - Titre 1.mp4"]
    assert not (media / "Series" / ".nidoreplay").exists()


def test_drm_jamais_retente(engine, store):
    engine.fetch(order(store, 2))
    assert store.rows("SELECT status FROM episodes")[0]["status"] == "drm" and engine.pick() is None


def test_echec_retente_trois_fois(engine, store):
    row = order(store, 3)
    for want in ("attente", "attente", "erreur"):
        engine.fetch(store.episode(row["id"]))
        assert store.episode(row["id"])["status"] == want
    assert "HTTP Error 500" in store.episode(row["id"])["message"]


def test_annulation(engine, store, media):
    row = order(store, 4)
    t = threading.Thread(target=engine.fetch, args=(row,))
    t.start()
    for _ in range(100):
        if engine.current and engine.current["percent"] == 10:
            break
        time.sleep(0.05)
    engine.cancel(row["id"])
    t.join(5)
    assert not t.is_alive() and store.episode(row["id"])["status"] == "annule"
    assert not (media / "Series" / ".nidoreplay").exists()


def test_partage_absent(engine, store, media):
    (media / "Series").rmdir()
    row = order(store, 1)
    engine.fetch(row)
    assert "partage" in store.episode(row["id"])["message"] and not (media / "Series").exists()


def test_dossier_interdit(engine, media):
    for bad in ("/etc", str(media / ".." / "autre"), "/"):
        with pytest.raises(CatalogError):
            engine.folder(bad)


def test_horaires():
    now = datetime(2026, 12, 27, 12, 0)  # dimanche
    assert last_due(["07:00", "21:30"], [], now) == datetime(2026, 12, 27, 7)
    assert next_due(["07:00", "21:30"], [], now) == datetime(2026, 12, 27, 21, 30)
    assert last_due(["21:30"], [0], now) == datetime(2026, 12, 21, 21, 30)
    assert next_due(["07:00"], [6], now) == datetime(2027, 1, 3, 7)
    assert in_window(["23:00", "06:00"], now.replace(hour=2)) and not in_window(["23:00", "06:00"], now)
    assert in_window(["", ""], now)


def test_plage_ne_bloque_pas_la_demande_manuelle(engine, store):
    store.set("settings", store.settings() | {"window": ["01:00", "02:00"]})
    noon = datetime(2027, 1, 1, 12)
    row = order(store, 1)
    assert engine.pick(noon)["id"] == row["id"]
    store.ep_set(row["id"], urgent=0)
    assert engine.pick(noon) is None and engine.pick(noon.replace(hour=1, minute=30))


def test_noms_de_fichiers():
    assert str(plex_path("Un/Titre: ?", None, None, "2026-12-27", "Émission")) == "Un Titre/Season 2026/Un Titre - 2026-12-27 - Émission"
    assert str(plex_path("..", None, None, None, "../../etc")) == "Sans titre/Sans titre - etc"
    assert json.dumps(str(plex_path("Série", 2, 7, None, "Série"))) == json.dumps("Série/Season 02/Série - S02E07")


@pytest.mark.parametrize("name, seen", [
    ("Le Feuilleton - S03E05 - Autre.mkv", True), ("le.feuilleton.3x05.ts", True), ("Le Feuilleton S03E50.mp4", False),
    ("Le Feuilleton - S13E05.mp4", False), ("Le Feuilleton du {d}.mp4", True), ("Le Feuilleton - Le grand départ.mp4", True), ("Le Feuilleton.mp4", False)])
def test_fichiers_deja_presents(media, name, seen):
    item = {"season": 3, "episode": 5, "day": "2026-12-24", "title": "Le grand départ"}
    folder = media / "Series"
    (folder / name.format(d="24-12-2026")).touch()
    assert has([f.stem for f in owned(folder, "Le Feuilleton")], item, "Le Feuilleton") is seen


def test_seulement_ce_qui_manque(engine, store, media):
    season = media / "Series" / "Le Feuilleton" / "Season 03"
    season.mkdir(parents=True)
    (season / "Le Feuilleton - S03E05 - Titre 5.mp4").touch()
    sub = follow(store, pick="last", last=3)
    assert engine.check(sub) == 2
    assert [k for k, v in statuses(store, sub).items() if v == "attente"] == ["9004", "9003"]


def test_rattrapage(engine, store):
    sub = follow(store)
    engine.check(sub)
    store.run("UPDATE episodes SET status='fait' WHERE video_id='9005'")  # vu puis supprimé
    assert engine.catch_up(sub, 3) == 2 and engine.catch_up(sub, 3) == 0
    assert {k for k, v in statuses(store, sub).items() if v == "attente"} == {"9004", "9003"}


def test_extraits_ecartes(engine, store, site):
    site.episodes = [ep(1), ep(2, episode_title="Bande-annonce : la suite"), ep(3, duration=90), ep(4, duration=30), ep(5, type="resume")]
    sub = follow(store, pick="all")
    assert engine.check(sub) == 2  # la durée de 30 s, douteuse, sera contrôlée par yt-dlp
    assert {k for k, v in statuses(store, sub).items() if v == "attente"} == {"9001", "9004"}


def test_duree_reelle_controlee(engine, store):
    sub = follow(store, pick="last", last=1)
    engine.check(sub)
    engine.fetch(engine.pick())
    row = store.rows("SELECT * FROM episodes WHERE video_id='9005'")[0]
    assert row["status"] == "ignore" and "Trop court" in row["message"]
    store.ep_set(row["id"], status="attente", urgent=1)  # demandé à la main : pas de limite
    engine.fetch(engine.pick())
    assert store.episode(row["id"])["status"] == "fait"


def test_suppression(engine, store, media):
    row = order(store, 1)
    engine.fetch(row)
    show = media / "Series" / "Le Feuilleton"
    other = show / "Season 03" / "Le Feuilleton - S03E02.mp4"
    other.touch()
    engine.delete(row["id"])
    assert [f.name for f in (show / "Season 03").iterdir()] == [other.name]
    assert store.episode(row["id"])["status"] == "supprime" and engine.pick() is None
    other.unlink()
    store.ep_set(row["id"], status="attente")
    engine.fetch(store.episode(row["id"]))
    engine.delete(row["id"])
    assert not show.exists() and (media / "Series").is_dir()


def test_suppression_hors_dossier_refusee(engine, store, tmp_path):
    outside = tmp_path / "secret.mp4"
    outside.touch()
    row = order(store, 1)
    store.ep_set(row["id"], status="fait", file=str(outside))
    with pytest.raises(CatalogError):
        engine.delete(row["id"])
    assert outside.exists()


def test_dossier_de_la_serie_choisi_directement(engine, store, media):
    show = media / "Series" / "le feuilleton"
    (show / ".nidoreplay" / "1").mkdir(parents=True)
    (show / ".nidoreplay" / "1" / "video.mp4").touch()
    (show / "Le Feuilleton S03E05.ts").touch()
    sub = follow(store, pick="last", last=2, folder=str(show))
    assert [f["name"] for f in engine.media(store.subs(sub)[0])["files"]] == ["Le Feuilleton S03E05.ts"]
    assert engine.check(sub) == 1
    store.run("UPDATE episodes SET video_id='x', data=replace(data, 'uuid-4', 'uuid-1') WHERE status='attente'")
    engine.fetch(engine.pick())
    assert (show / "Season 03" / "Le Feuilleton - S03E04 - Titre 4.mp4").exists()


def test_dossier_existant_reutilise(engine, store, media):
    (media / "Series" / "le feuilleton").mkdir()
    engine.fetch(order(store, 1))
    assert [d.name for d in (media / "Series").iterdir()] == ["le feuilleton"]


def test_contenu_du_dossier_et_suppression(engine, store, media):
    sub = follow(store)
    assert engine.media(store.subs(sub)[0]) == {"path": str(media / "Series" / "Le Feuilleton"), "exists": False, "files": [], "size": 0}
    show = media / "Series" / "Le Feuilleton"
    (show / "@eaDir").mkdir(parents=True)
    (show / "@eaDir" / "x.mp4").touch()
    (show / "notes.txt").touch()
    old = show / "le.feuilleton.3x05.ts"
    old.write_bytes(b"123")
    engine.check(sub)
    seen = engine.media(store.subs(sub)[0])
    assert [f["name"] for f in seen["files"]] == [old.name] and seen["size"] == 3
    for bad in (str(show / "notes.txt"), "/etc/passwd", str(show / "@eaDir" / "x.mp4")):
        with pytest.raises(CatalogError):
            engine.delete_media(store.subs(sub)[0], bad)
    engine.delete_media(store.subs(sub)[0], str(old))
    assert not old.exists() and statuses(store, sub)["9005"] == "supprime"
    assert engine.catch_up(sub, 2) == 1  # le 5, supprimé volontairement, n'est pas repris


def test_tout_ce_qui_occupe_le_disque_est_visible(engine, store, media):
    row = order(store, 1)
    engine.fetch(row)
    show = media / "Series" / "Le Feuilleton"
    (show / "Le Feuilleton S03E09.ts").write_bytes(b"123")  # déposé par un autre outil, sans abonnement
    old = Path(store.episode(row["id"])["file"])
    store.ep_set(row["id"], status="attente")
    engine.fetch(store.episode(row["id"]))  # téléchargé à nouveau : l'ancien fichier reste visible
    (media / "Autre").mkdir()
    store.set("settings", {"folder": str(media / "Autre"), "min_free_gb": 0})  # dossier par défaut changé ensuite
    seen = engine.contents()
    assert [g["name"] for g in seen["shows"]] == ["Le Feuilleton"] and seen["count"] == 3 and seen["size"] == 2003
    assert not seen["shows"][0]["followed"] and not seen["missing"] and not seen["leftovers"]
    files = {f["name"]: f for f in seen["shows"][0]["files"]}
    for f in files.values():
        engine.delete_video(f["key"])
    assert not show.exists() and (media / "Series").is_dir() and engine.contents()["count"] == 0
    with pytest.raises(CatalogError):
        engine.video(files[old.name]["key"])


def test_dossier_absent_signale(engine, store, media):
    engine.fetch(order(store, 1))
    (media / "Series").rename(media / "Debranche")
    assert engine.contents()["missing"] == [str(media / "Series")]


def test_restes_de_telechargements(engine, store, media):
    base = media / "Series" / ".nidoreplay"
    failed, waiting = order(store, 3), order(store, 1)
    for name in (str(failed["id"]), str(waiting["id"]), "999", "divers"):
        (base / name).mkdir(parents=True)
        (base / name / "video.part").write_bytes(b"1234")
    engine.fail(failed, "Panne")
    assert (base / str(failed["id"])).exists()  # il reste des essais : le téléchargement reprendra là
    left = engine.leftovers()
    assert [(Path(x["path"]).name, x["size"]) for x in left] == [("999", 4)]
    assert engine.clean() == [] and (base / str(waiting["id"])).exists() and (base / "divers").exists()
    engine.fail(failed, "Panne", final=True)
    engine.cancel(waiting["id"])
    assert [d.name for d in base.iterdir()] == ["divers"]


def test_sous_titres_pour_le_navigateur(tmp_path):
    (tmp_path / "a.mp4").touch()
    assert subtitles(tmp_path / "a.mp4") is None
    (tmp_path / "a.fr.srt").touch()
    assert subtitles(tmp_path / "a.mp4").name == "a.fr.srt"
    assert to_vtt("1\r\n00:00:01,500 --> 00:00:02,000\r\nOui, 1,500\r\n") == "WEBVTT\n\n1\n00:00:01.500 --> 00:00:02.000\nOui, 1,500\n"


def test_fichier_deplace_retrouve(engine, store, media):
    row = order(store, 1)
    engine.fetch(row)
    done = store.episode(row["id"])
    old = Path(done["file"])
    show = media / "Series" / "Le Feuilleton"
    new = show / "Saison 3" / old.name
    new.parent.mkdir()
    old.rename(new)  # déplacé
    assert engine.whereabouts(done) == "" and done["file"] == str(new)
    assert store.episode(row["id"])["file"] == str(new) and store.episode(row["id"])["updated"] == done["updated"]
    renamed = show / "Le Feuilleton 3x01.mp4"
    new.rename(renamed)  # renommé
    assert engine.whereabouts(done) == "" and done["file"] == str(renamed)
    renamed.unlink()
    assert engine.whereabouts(done) == "gone"
    (media / "Series").rename(media / "Debranche")
    assert engine.whereabouts(done) == "away"


def test_ancien_sous_dossier_en_double(engine, store, media):
    """Le dossier choisi porte le nom de la série et le fichier a quitté le sous-dossier du même nom."""
    show = media / "Series" / "le feuilleton"
    (show / "Season 03").mkdir(parents=True)
    name = "Le Feuilleton - S03E01 - Titre 1.mp4"
    (show / "Season 03" / name).touch()
    row = order(store, 1)
    store.ep_set(row["id"], status="fait", folder=str(show), file=str(show / "Le Feuilleton" / "Season 03" / name))
    seen = store.episode(row["id"])
    assert engine.whereabouts(seen) == "" and seen["file"] == str(show / "Season 03" / name)


def test_dossier_supprime_par_plex_puis_recree(engine, store, media):
    folder = media / "nas" / "serie" / "Le Feuilleton"
    folder.mkdir(parents=True)
    (media / "nas" / "serie" / "Autre").mkdir()
    store.set("settings", {"folder": str(folder), "min_free_gb": 0})
    engine.fetch(order(store, 1))
    row = store.rows("SELECT * FROM episodes")[0]
    shutil.rmtree(folder)
    assert engine.vanished(folder) and engine.whereabouts(row) == "gone"
    found = engine.contents()
    assert not found["missing"] and found["vanished"] == [str(folder)]
    engine.whereabouts(store.rows("SELECT * FROM episodes")[0])
    assert [j["kind"] for j in store.journal()].count("gone") == 1  # noté une seule fois
    store.ep_set(row["id"], status="attente")
    engine.fetch(store.episode(row["id"]))
    row = store.episode(row["id"])
    assert row["status"] == "fait" and Path(row["file"]).parent == folder / "Season 03" and row["gone"] is None
    assert "folder" in [j["kind"] for j in store.journal()]


def test_rien_n_est_ecrit_sans_le_partage(engine, store, media):
    # Point de montage vide, absent, ou dossier directement sous l'emplacement autorisé : le partage manque peut-être.
    (media / "nas").mkdir()
    for folder in (media / "nas" / "Le Feuilleton", media / "nas" / "serie" / "Le Feuilleton", media / "partage"):
        store.set("settings", {"folder": str(folder), "min_free_gb": 0})
        store.run("DELETE FROM episodes")
        engine.fetch(order(store, 1))
        row = store.rows("SELECT * FROM episodes")[0]
        assert row["status"] == "attente" and "partage" in row["message"] and not folder.exists()
        assert engine.whereabouts(row | {"file": str(folder / "x.mp4")}) == "away"


def test_heure_de_depart(engine, store):
    now = datetime(2027, 1, 1, 9, 56)
    row = {"urgent": 0, "next_try": 0}
    assert engine.starts(row, now) is None
    store.set("settings", {"window": ["18:00", "19:00"]})
    at = lambda *x: datetime(2027, 1, *x).timestamp()  # noqa: E731
    assert engine.starts(row, now) == at(1, 18, 0)
    assert engine.starts(row, datetime(2027, 1, 1, 18, 30)) is None
    assert engine.starts(row | {"next_try": at(1, 19, 10)}, now) == at(2, 18, 0)  # nouvel essai après la plage
    assert engine.starts(row | {"urgent": 1}, now) is None


def test_journal_d_un_episode(engine, store):
    store.set("settings", store.settings() | {"window": ["00:00", "00:01"]})
    sub = follow(store, pick="last", last=1)
    engine.check(sub, manual=True)
    check = store.journal()[0]
    assert check["kind"] == "check" and check["data"]["added"] == 1 and check["data"]["manual"] and check["data"]["episodes"] == [[3, 5, "Titre 5"]]
    order(store, 1)
    store.run("UPDATE episodes SET status='attente', urgent=1 WHERE video_id='9001'")
    engine.fetch(store.rows("SELECT * FROM episodes WHERE video_id='9001'")[0])
    done = store.rows("SELECT * FROM episodes WHERE status='fait'")[0]
    assert abs(done["done"] - time.time()) < 5
    engine.delete(done["id"])
    assert [j["kind"] for j in store.journal(("begin", "done", "deleted"))] == ["deleted", "done", "begin"]
    assert not store.journal(problems=True)
    engine.fail(store.rows("SELECT * FROM episodes WHERE status='attente'")[0], "Panne")
    assert store.journal(problems=True)[0]["data"]["error"] == "Panne"
    newest = store.journal(limit=1)[0]["id"]
    assert all(j["id"] < newest for j in store.journal(before=newest))


def test_base_de_la_0_4(tmp_path):
    import sqlite3

    from app.store import SCHEMA, Store
    db = sqlite3.connect(tmp_path / "a.db")
    db.executescript(SCHEMA)
    db.execute("INSERT INTO episodes (source, video_id, data, status, created, updated) VALUES ('francetv', '1', '{}', 'fait', 1, 42), ('francetv', '2', '{}', 'attente', 1, 43)")
    db.commit()
    db.close()
    for _ in range(2):  # une seconde ouverture ne change rien
        rows = Store(str(tmp_path / "a.db")).rows("SELECT done, gone FROM episodes ORDER BY id")
        assert rows == [{"done": 42, "gone": None}, {"done": None, "gone": None}]
