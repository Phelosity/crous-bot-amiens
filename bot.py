"""
bot.py
======
Point d'entrée principal du bot de surveillance des logements CROUS.

Boucle générale :
  1. Démarre le navigateur Playwright et se connecte (si USE_LOGIN=true).
  2. Envoie une notification Telegram de démarrage.
  3. Lors de la toute première exécution (base vide), enregistre les
     logements déjà présents sans notifier (sauf NOTIFY_ON_FIRST_RUN=true),
     pour n'alerter que sur de VRAIES nouveautés par la suite.
  4. Toutes les SCAN_INTERVAL_SECONDS secondes : scrute le site, compare
     avec la base SQLite, notifie chaque nouveauté, avec retry automatique
     et notification si le site est indisponible.
"""

import asyncio
import logging
import logging.handlers
import signal
import sys
from pathlib import Path

from config import config
from database import Database
from scraper import CrousScraper, SiteUnavailableError
from telegram_notifier import TelegramNotifier


def setup_logging():
    Path(config.log_file).parent.mkdir(parents=True, exist_ok=True)
    level = getattr(logging, config.log_level.upper(), logging.INFO)

    formatter = logging.Formatter(
        "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
    )

    root = logging.getLogger()
    root.setLevel(level)

    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(formatter)
    root.addHandler(console_handler)

    file_handler = logging.handlers.RotatingFileHandler(
        config.log_file, maxBytes=5_000_000, backupCount=5, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    root.addHandler(file_handler)

    # Réduit le bruit des librairies tierces
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("telegram").setLevel(logging.WARNING)


logger = logging.getLogger(__name__)


class CrousBot:
    def __init__(self):
        self.db = Database(config.db_path)
        self.notifier = TelegramNotifier(config.telegram_bot_token, config.telegram_chat_id)
        self.scraper = CrousScraper(config)
        self._stop_event = asyncio.Event()
        self._was_site_down = False

    async def _process_listings(self, listings: list[dict], notify: bool = True) -> int:
        """Enregistre les nouveaux logements en base, notifie si demandé.
        Ne notifie jamais deux fois la même annonce (clé primaire SQLite)."""
        nouveaux = 0
        for listing in listings:
            if await self.db.is_known(listing["id"]):
                continue
            await self.db.add(listing)
            nouveaux += 1
            logger.info(
                "Nouveau logement détecté : %s (id=%s)",
                listing["residence"], listing["id"],
            )
            if notify:
                try:
                    await self.notifier.send_new_listing(listing)
                except Exception as e:
                    logger.error(
                        "Échec de la notification Telegram pour l'annonce %s : %s",
                        listing["id"], e,
                    )
        return nouveaux

    async def _scan_once(self):
        """Effectue un cycle de scan avec retry exponentiel en cas d'erreur."""
        attempt = 0
        while attempt < config.max_retries:
            attempt += 1
            try:
                listings = await self.scraper.fetch_listings()

                if config.use_login:
                    await self.scraper.check_logged_in()

                if self._was_site_down:
                    logger.info("Le site est de nouveau accessible.")
                    try:
                        await self.notifier.send_site_recovered()
                    except Exception:
                        logger.warning("Impossible d'envoyer la notification de reprise.")
                    self._was_site_down = False

                nb_nouveaux = await self._process_listings(listings, notify=True)
                if nb_nouveaux == 0:
                    logger.info("Scan terminé : aucun nouveau logement.")
                else:
                    logger.info("Scan terminé : %s nouveau(x) logement(s) notifié(s).", nb_nouveaux)
                return

            except SiteUnavailableError as e:
                logger.warning(
                    "Site indisponible (tentative %s/%s) : %s",
                    attempt, config.max_retries, e,
                )
            except Exception:
                logger.exception(
                    "Erreur inattendue pendant le scan (tentative %s/%s)",
                    attempt, config.max_retries,
                )
                await self.scraper.screenshot_on_error("scan_error")
                # Tente une reconnexion en cas de session expirée
                if config.use_login:
                    self.scraper._logged_in = False

            if attempt >= config.max_retries:
                if not self._was_site_down:
                    self._was_site_down = True
                    try:
                        await self.notifier.send_site_down(
                            f"Échec après {config.max_retries} tentatives consécutives."
                        )
                    except Exception:
                        logger.error("Impossible d'envoyer la notification 'site indisponible'.")
                logger.error("Nombre maximal de tentatives atteint pour ce cycle.")
                return

            wait_time = min(config.retry_backoff_base * (2 ** (attempt - 1)), 600)
            logger.info("Nouvelle tentative dans %s secondes…", wait_time)
            await asyncio.sleep(wait_time)

    async def _ensure_session(self):
        """Relance une connexion si la session semble avoir expiré."""
        if config.use_login and not self.scraper._logged_in:
            logger.info("Session expirée ou absente, tentative de reconnexion…")
            await self.scraper.login()

    async def run(self):
        errors = config.validate()
        if errors:
            for e in errors:
                logger.error("Configuration invalide : %s", e)
            sys.exit(1)

        await self.scraper.start()
        try:
            await self.scraper.login()  # no-op si USE_LOGIN=false

            try:
                await self.notifier.send_startup(
                    config.city_filter, config.postal_code_filter, config.scan_interval_seconds
                )
            except Exception:
                logger.exception(
                    "Impossible d'envoyer la notification de démarrage. "
                    "Vérifiez TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID."
                )

            logger.info(
                "Surveillance démarrée pour %s (%s), scan toutes les %s s.",
                config.city_filter, config.postal_code_filter, config.scan_interval_seconds,
            )

            # Première exécution : on évite de notifier sur des dizaines
            # d'annonces déjà en ligne, sauf si explicitement demandé.
            first_run = len(await self.db.get_all_ids()) == 0
            if first_run and not config.notify_on_first_run:
                logger.info("Première exécution : initialisation silencieuse de la base.")
                try:
                    listings = await self.scraper.fetch_listings()
                    nb = await self._process_listings(listings, notify=False)
                    logger.info("%s logement(s) existant(s) enregistré(s) sans notification.", nb)
                except Exception:
                    logger.exception("Erreur lors de l'initialisation de la base.")

            while not self._stop_event.is_set():
                await self._ensure_session()
                await self._scan_once()
                try:
                    await asyncio.wait_for(
                        self._stop_event.wait(), timeout=config.scan_interval_seconds
                    )
                except asyncio.TimeoutError:
                    pass  # fin normale de l'attente entre deux scans

        finally:
            await self.scraper.stop()
            logger.info("Bot arrêté proprement.")

    def stop(self):
        self._stop_event.set()


async def main():
    setup_logging()
    logger.info("=== Démarrage du bot de surveillance CROUS ===")
    bot = CrousBot()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, bot.stop)
        except NotImplementedError:
            # add_signal_handler non supporté sur certaines plateformes (Windows)
            pass

    await bot.run()


if __name__ == "__main__":
    asyncio.run(main())
