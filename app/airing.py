"""Passages à la télé des programmes suivis, trouvés dans le guide TNT."""

from __future__ import annotations

import logging
import re
import threading
import time
from datetime import datetime, timedelta

from .catalog import CatalogError, norm

log = logging.getLogger("nidoreplay")
FRESH = 20 * 3600  # le guide est relu une fois par jour
RETRY = 1800
LATE = 300  # un passage commencé depuis plus longtemps n'est plus annoncé
KEEP = 8 * 86400
MOVED = 3 * 3600  # un passage décalé dans le guide n'est pas une nouveauté
# Moment du rappel : minutes avant, « day » (le matin même, à 9 h) ou « eve » (la veille, à 19 h)
REMINDERS = ("5", "15", "30", "60", "180", "day", "eve")


def remind_at(start, choice) -> float:
    if choice not in ("day", "eve"):
        return start - int(choice) * 60
    begins = datetime.fromtimestamp(start)
    moment = begins.replace(hour=9, minute=0) if choice == "day" else (begins - timedelta(days=1)).replace(hour=19, minute=0)
    return min(moment.timestamp(), start - 900)  # émission de la nuit : au plus tard un quart d'heure avant


def title_of(sub) -> str:
    return norm(sub["tv_title"] or (sub["ref"] if sub["kind"] in ("search", "tv") else sub["name"]))


def same(sub, title) -> bool:
    """Le titre du guide est-il celui du programme suivi ? `title` est déjà normalisé."""
    wanted = title_of(sub)
    if not wanted:
        return False
    if sub["kind"] == "search" and not sub["tv_title"]:
        return set(wanted.split()) <= set(title.split())
    # « Un si grand soleil : épisode 12 » compte ; un titre d'un seul mot doit être exact.
    return title == wanted or (" " in wanted and title.startswith(f"{wanted} "))


class Airings:
    def __init__(self, store, catalog):
        self.store, self.catalog = store, catalog
        self.reading, self.lock = threading.Lock(), threading.Lock()
        self.tried, self.titles_at, self.titles = 0.0, None, {}

    def refresh(self, force=False) -> str:
        """Relit le guide s'il a vieilli. Renvoie l'erreur s'il en reste un ancien."""
        with self.reading:
            at, now = self.store.get("guide_at", 0), time.time()
            if not force and now - at <= FRESH:
                return ""
            self.tried = now
            try:
                self.store.save_guide(self.catalog().guide())
            except CatalogError as err:
                if not at:
                    raise
                return str(err)
            return ""

    def _titles(self):
        with self.lock:
            at = self.store.get("guide_at", 0)
            if at != self.titles_at:
                self.titles = {}
                for row in self.store.rows("SELECT * FROM guide ORDER BY start, rank"):
                    self.titles.setdefault(norm(row["title"]), []).append(row)
                self.titles_at = at
            return self.titles

    def of(self, sub, now=None) -> list[dict]:
        """Passages à venir ou en cours, dans l'ordre ; un même horaire ne compte qu'une fois."""
        now, found = now or time.time(), {}
        for title, rows in self._titles().items():
            if same(sub, title):
                for row in rows:
                    if row["stop"] > now:
                        found.setdefault(row["start"], row)
        return [found[start] for start in sorted(found)]

    def upcoming(self, now=None) -> list[dict]:
        """Prochains passages de tous les programmes suivis, le nom de l'abonnement en plus."""
        now, out = now or time.time(), []
        for sub in self.store.subs():
            if sub["enabled"]:
                out += [row | {"series": sub["name"], "image": sub["image"]} for row in self.of(sub, now) if row["start"] > now]
        return sorted(out, key=lambda r: r["start"])

    def planned(self, now=None) -> list[list[dict]]:
        """Passages apparus dans le guide depuis la dernière fois, groupés par programme suivi.

        Ce qui y est déjà quand on commence à suivre un programme n'est pas une nouveauté."""
        now = now or time.time()
        before = self.store.get("planned", {})
        after, out = {}, []
        for sub in self.store.subs():
            if not (sub["enabled"] and sub["alert_plan"]):
                continue
            known, title = before.get(str(sub["id"])), title_of(sub)
            first = not known or known["title"] != title
            seen = [] if first else [t for t in known["seen"] if now - t["start"] < KEEP]
            fresh = []
            for row in self.of(sub, now):
                if row["start"] <= now or any(abs(t["start"] - row["start"]) < 60 for t in seen):
                    continue
                moved = any(t["channel"] == row["channel"] and abs(t["start"] - row["start"]) < MOVED for t in seen)
                if not (first or moved or any(self._again(t, row) for t in seen)):
                    fresh.append(row | {"series": sub["name"], "image": sub["image"], "sub": sub["id"]})
                seen.append({k: row[k] for k in ("start", "channel", "number", "subtitle")})
            after[str(sub["id"])] = {"title": title, "seen": seen}
            if fresh:
                out.append(fresh)
        if after != before:
            self.store.set("planned", after)
        return out

    def due(self, choice, now=None) -> list[dict]:
        """Passages à rappeler maintenant, au moment choisi pour le programme, sinon `choice`. Chacun ne sort qu'une fois, rediffusions écartées."""
        now = now or time.time()
        told = [t for t in self.store.get("aired", []) if now - t["start"] < KEEP]
        out = []
        for sub in self.store.subs():
            if not (sub["enabled"] and sub["alert_air"]):
                continue
            mine = [t for t in told if t["sub"] == sub["id"]]
            for row in self.of(sub, now):
                if remind_at(row["start"], sub["reminder"] or choice) > now:
                    continue
                if now - row["start"] > LATE or any(t["start"] == row["start"] for t in mine):
                    continue
                again = any(self._again(t, row) for t in mine)
                mark = {"sub": sub["id"], "start": row["start"], "number": row["number"], "subtitle": row["subtitle"]}
                told.append(mark)
                mine.append(mark)
                if not again:
                    out.append(row | {"series": sub["name"], "image": sub["image"], "sub": sub["id"]})
        if told != self.store.get("aired", []):
            self.store.set("aired", told)
        return out

    @staticmethod
    def _again(told, row) -> bool:
        if re.search(r"E\d", row["number"] or "", re.I):
            return told["number"] == row["number"]
        # Un sous-titre peut être le même chaque jour : il ne désigne une rediffusion que dans la journée.
        return bool(row["subtitle"]) and told["subtitle"] == row["subtitle"] and abs(row["start"] - told["start"]) < 20 * 3600
