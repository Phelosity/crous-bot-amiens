"""
database.py
============
Persistance des logements déjà vus dans une base SQLite, afin de ne jamais
notifier deux fois la même annonce (y compris après un redémarrage du bot).

sqlite3 est une librairie synchrone : les appels sont exécutés dans un thread
séparé via asyncio.to_thread pour ne pas bloquer la boucle asyncio du bot.
"""

import sqlite3
import asyncio
import logging
from pathlib import Path
from datetime import datetime, timezone

logger = logging.getLogger(__name__)


class Database:
    def __init__(self, db_path: str):
        self.db_path = db_path
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._init_sync()

    # ---------- connexion ----------

    def _get_conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.execute("PRAGMA journal_mode=WAL;")
        return conn

    def _init_sync(self):
        conn = self._get_conn()
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS logements (
                    id             TEXT PRIMARY KEY,
                    residence      TEXT,
                    adresse        TEXT,
                    prix           TEXT,
                    surface        TEXT,
                    type_logement  TEXT,
                    lien           TEXT NOT NULL,
                    first_seen_at  TEXT NOT NULL
                )
                """
            )
            conn.commit()
        finally:
            conn.close()
        logger.info("Base de données initialisée : %s", self.db_path)

    # ---------- opérations synchrones (exécutées dans un thread) ----------

    def _is_known_sync(self, listing_id: str) -> bool:
        conn = self._get_conn()
        try:
            cur = conn.execute("SELECT 1 FROM logements WHERE id = ?", (listing_id,))
            return cur.fetchone() is not None
        finally:
            conn.close()

    def _add_sync(self, listing: dict):
        conn = self._get_conn()
        try:
            conn.execute(
                """
                INSERT OR IGNORE INTO logements
                    (id, residence, adresse, prix, surface, type_logement, lien, first_seen_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    listing["id"],
                    listing.get("residence", ""),
                    listing.get("adresse", ""),
                    listing.get("prix", ""),
                    listing.get("surface", ""),
                    listing.get("type_logement", ""),
                    listing["lien"],
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
            conn.commit()
        finally:
            conn.close()

    def _get_all_ids_sync(self) -> set[str]:
        conn = self._get_conn()
        try:
            cur = conn.execute("SELECT id FROM logements")
            return {row[0] for row in cur.fetchall()}
        finally:
            conn.close()

    # ---------- API asynchrone utilisée par le reste du bot ----------

    async def is_known(self, listing_id: str) -> bool:
        return await asyncio.to_thread(self._is_known_sync, listing_id)

    async def add(self, listing: dict):
        await asyncio.to_thread(self._add_sync, listing)

    async def get_all_ids(self) -> set[str]:
        return await asyncio.to_thread(self._get_all_ids_sync)
