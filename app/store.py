"""Base SQLite : abonnements, épisodes, guide et réglages."""

from __future__ import annotations

import json
import sqlite3
import threading
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS subs (
  id INTEGER PRIMARY KEY, data TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1, created REAL NOT NULL, last_try REAL NOT NULL DEFAULT 0,
  last_ok REAL NOT NULL DEFAULT 0, message TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS episodes (
  id INTEGER PRIMARY KEY, sub_id INTEGER REFERENCES subs(id) ON DELETE SET NULL, source TEXT NOT NULL, video_id TEXT NOT NULL,
  data TEXT NOT NULL, folder TEXT NOT NULL DEFAULT '', series TEXT NOT NULL DEFAULT '', season INTEGER, episode INTEGER, day TEXT,
  status TEXT NOT NULL, urgent INTEGER NOT NULL DEFAULT 0, tries INTEGER NOT NULL DEFAULT 0, next_try REAL NOT NULL DEFAULT 0,
  message TEXT NOT NULL DEFAULT '', file TEXT NOT NULL DEFAULT '', size INTEGER, created REAL NOT NULL, updated REAL NOT NULL,
  UNIQUE (source, video_id));
CREATE INDEX IF NOT EXISTS episodes_status ON episodes(status);
CREATE TABLE IF NOT EXISTS guide (channel TEXT, rank INTEGER, start INTEGER, stop INTEGER, title TEXT, subtitle TEXT, category TEXT,
  number TEXT, summary TEXT);
CREATE INDEX IF NOT EXISTS guide_start ON guide(start);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
# attente, encours, fait, supprime (fichier supprimé ou ligne retirée), erreur, drm, ignore (déjà là avant l'abonnement, ou rediffusion), annule
SUB_DEFAULT = {"name": "", "kind": "program", "source": "francetv", "ref": "", "image": None, "include": [], "exclude": [], "min_minutes": 0,
               "pick": "new", "last": 5, "folder": "", "times": [], "days": [], "download": True, "alert_plan": False, "alert_air": False, "alert_new": False, "alert_done": True,
               "reminder": "", "tv_title": ""}
SETTINGS = {"times": ["07:00", "21:30"], "window": ["", ""], "folder": "", "height": 1080, "subtitles": True, "min_free_gb": 5, "min_minutes": 5}


class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript(SCHEMA)
        # Un téléchargement coupé par un redémarrage reprend.
        self.run("UPDATE episodes SET status='attente' WHERE status='encours'")

    def run(self, sql, *args):
        with self.lock:
            return self.db.execute(sql, args)

    def rows(self, sql, *args):
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, args)]

    # Réglages
    def get(self, key, default=None):
        row = self.rows("SELECT value FROM settings WHERE key=?", key)
        return json.loads(row[0]["value"]) if row else default

    def set(self, key, value):
        self.run("INSERT INTO settings VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", key, json.dumps(value))

    def settings(self):
        return SETTINGS | (self.get("settings") or {})

    # Abonnements
    def subs(self, sub_id=None):
        rows = self.rows("SELECT * FROM subs" + (" WHERE id=?" if sub_id else "") + " ORDER BY id", *([sub_id] if sub_id else []))
        return [SUB_DEFAULT | self._alerts(json.loads(r.pop("data"))) | r for r in rows]

    @staticmethod
    def _alerts(data):
        """La 0.4.0 avait une seule case pour les passages à la télé."""
        tv = data.pop("alert_tv", False)
        return {"alert_plan": tv, "alert_air": tv} | data

    def save_sub(self, data, sub_id=None):
        text = json.dumps({k: data[k] for k in SUB_DEFAULT if k in data}, ensure_ascii=False)
        if sub_id:
            self.run("UPDATE subs SET data=? WHERE id=?", text, sub_id)
            return sub_id
        return self.run("INSERT INTO subs (data, created) VALUES (?,?)", text, time.time()).lastrowid

    def sub_set(self, sub_id, **values):
        self.run(f"UPDATE subs SET {', '.join(f'{k}=?' for k in values)} WHERE id=?", *values.values(), sub_id)

    # Épisodes
    def add_episode(self, item, status, sub_id=None, folder="", series="", urgent=False, message=""):
        now = time.time()
        cur = self.run("""INSERT OR IGNORE INTO episodes (sub_id, source, video_id, data, folder, series, season, episode, day, status, urgent,
                       message, created, updated) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                       sub_id, item["source"], item["id"], json.dumps(item, ensure_ascii=False), folder, series, item["season"], item["episode"],
                       item["day"], status, int(urgent), message, now, now)
        return cur.rowcount == 1

    def ep_set(self, ep_id, **values):
        values["updated"] = time.time()
        self.run(f"UPDATE episodes SET {', '.join(f'{k}=?' for k in values)} WHERE id=?", *values.values(), ep_id)

    def episode(self, ep_id):
        rows = self.rows("SELECT * FROM episodes WHERE id=?", ep_id)
        return rows[0] if rows else None

    def save_guide(self, programs):
        with self.lock:
            self.db.execute("BEGIN")
            self.db.execute("DELETE FROM guide")
            self.db.executemany("""INSERT INTO guide VALUES (:channel,:rank,:start,:stop,:title,:subtitle,:category,:number,:summary)""", programs)
            self.db.execute("COMMIT")
        self.set("guide_at", time.time())
