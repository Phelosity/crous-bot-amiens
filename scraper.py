"""
scraper.py
==========
Scraping du site "Trouver un logement" du CROUS avec Playwright.

Stratégie de filtrage par ville
--------------------------------
Le site est construit avec le Système de Design de l'État (DSFR) et son champ
de recherche fonctionne par autocomplétion JavaScript : il n'existe pas de
paramètre d'URL fiable pour filtrer par ville (testé : ?q=Amiens est ignoré).

Le bot applique donc une double sécurité :
  1. Il tente de renseigner le champ de recherche avec la ville configurée,
     en best-effort, pour réduire le nombre de pages à parcourir. Si cette
     étape échoue (site modifié), elle est simplement ignorée : elle n'est
     qu'une optimisation, jamais une condition bloquante.
  2. Il parcourt de toute façon TOUTES les pages de résultats renvoyées par
     le site et filtre lui-même chaque annonce sur le code postal / nom de
     ville dans le texte de l'adresse. C'est cette étape qui garantit
     qu'aucune annonce n'est manquée ni faussement filtrée.

Les sélecteurs d'extraction reposent volontairement sur la structure
sémantique (liens vers /accommodations/<id>) plutôt que sur des noms de
classes CSS, qui sont plus susceptibles de changer.
"""

import asyncio
import logging
import random
import re
from datetime import datetime
from pathlib import Path
from typing import Optional

from playwright.async_api import (
    async_playwright,
    Browser,
    BrowserContext,
    Page,
    TimeoutError as PlaywrightTimeoutError,
)

logger = logging.getLogger(__name__)

# Quelques user-agents réalistes et récents, choisis aléatoirement à chaque
# démarrage pour limiter la détection comme bot.
USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/17.4 Safari/605.1.15",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
]

ACCOMMODATION_LINK_SELECTOR = 'a[href*="/accommodations/"]'


class SiteUnavailableError(Exception):
    """Levée quand le site CROUS ne répond pas correctement après plusieurs tentatives."""


class CrousScraper:
    def __init__(self, config):
        self.config = config
        self._playwright = None
        self.browser: Optional[Browser] = None
        self.context: Optional[BrowserContext] = None
        self.page: Optional[Page] = None
        self._logged_in = False

    # ================== cycle de vie du navigateur ==================

    async def start(self):
        logger.info("Démarrage du navigateur Playwright…")
        self._playwright = await async_playwright().start()
        self.browser = await self._playwright.chromium.launch(
            headless=self.config.headless,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
            ],
        )
        self.context = await self.browser.new_context(
            user_agent=random.choice(USER_AGENTS),
            locale="fr-FR",
            timezone_id="Europe/Paris",
            viewport={"width": 1366, "height": 850},
        )
        self.context.set_default_navigation_timeout(self.config.navigation_timeout_ms)

        # Masque quelques indices classiques d'automatisation navigateur
        await self.context.add_init_script(
            "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
        )

        self.page = await self.context.new_page()
        logger.info("Navigateur prêt.")

    async def stop(self):
        logger.info("Fermeture du navigateur…")
        try:
            if self.context:
                await self.context.close()
            if self.browser:
                await self.browser.close()
            if self._playwright:
                await self._playwright.stop()
        except Exception as e:
            logger.warning("Erreur pendant la fermeture du navigateur : %s", e)

    # ================== utilitaires ==================

    async def human_delay(self, min_s: float = 0.6, max_s: float = 2.2):
        """Petite pause aléatoire pour imiter un comportement humain."""
        await asyncio.sleep(random.uniform(min_s, max_s))

    async def screenshot_on_error(self, name: str) -> Optional[str]:
        try:
            Path(self.config.screenshot_dir).mkdir(parents=True, exist_ok=True)
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            path = f"{self.config.screenshot_dir}/{name}_{ts}.png"
            if self.page:
                await self.page.screenshot(path=path, full_page=True)
                logger.info("Capture d'écran enregistrée : %s", path)
                return path
        except Exception as e:
            logger.warning("Impossible de prendre une capture d'écran : %s", e)
        return None

    # ================== authentification (optionnelle) ==================

    async def login(self) -> bool:
        """
        Tentative de connexion au compte CROUS.

        Non nécessaire pour la surveillance des annonces (recherche publique),
        cette étape n'est exécutée que si USE_LOGIN=true dans le .env.

        Le portail de connexion du CROUS repose sur un système fédéré qui peut
        évoluer dans le temps. Si les sélecteurs ci-dessous ne correspondent
        plus au formulaire réel, adaptez-les : le bot continue de fonctionner
        pour la surveillance même si la connexion échoue.
        """
        if not self.config.use_login:
            return True

        logger.info("Tentative de connexion au compte CROUS…")
        try:
            await self.page.goto(self.config.login_url, wait_until="domcontentloaded")
            await self.human_delay()

            email_selector = (
                'input[type="email"], input[name*="email" i], '
                'input[name*="username" i], input#username'
            )
            password_selector = 'input[type="password"]'

            await self.page.wait_for_selector(email_selector, timeout=15000)
            await self.page.fill(email_selector, self.config.crous_email)
            await self.human_delay(0.3, 0.9)
            await self.page.fill(password_selector, self.config.crous_password)
            await self.human_delay(0.3, 0.9)

            submit_selector = 'button[type="submit"], input[type="submit"]'
            await self.page.click(submit_selector)
            await self.page.wait_for_load_state("networkidle", timeout=20000)

            # Le formulaire de mot de passe ne doit plus être présent si la
            # connexion a réussi.
            still_on_login = await self.page.locator(password_selector).count()
            if still_on_login:
                logger.warning(
                    "La connexion CROUS semble avoir échoué (formulaire encore présent)."
                )
                await self.screenshot_on_error("login_failed")
                self._logged_in = False
                return False

            logger.info("Connexion CROUS réussie.")
            self._logged_in = True
            return True

        except PlaywrightTimeoutError:
            logger.warning(
                "Formulaire de connexion introuvable (structure du site "
                "peut-être modifiée). Poursuite sans connexion : la "
                "recherche reste accessible publiquement."
            )
            await self.screenshot_on_error("login_timeout")
            return False
        except Exception as e:
            logger.error("Erreur pendant la connexion CROUS : %s", e)
            await self.screenshot_on_error("login_error")
            return False

    async def check_logged_in(self) -> bool:
        """Vérifie (best-effort) si la session semble toujours active."""
        if not self.config.use_login:
            return True
        try:
            still_guest = await self.page.locator(
                'a:has-text("Identification")'
            ).count()
            self._logged_in = still_guest == 0
        except Exception:
            pass
        return self._logged_in

    # ================== filtrage ville (best-effort UI) ==================

    async def _try_fill_city_filter(self):
        """
        Renseigne le champ de recherche avec la ville configurée pour réduire
        le nombre de pages à parcourir. Best-effort uniquement : le filtrage
        Python (_matches_target_city) reste la garantie finale.
        """
        try:
            search_input = self.page.locator(
                'input[placeholder*="Ville" i], input[type="search"]'
            ).first
            if await search_input.count() == 0:
                return
            await search_input.click()
            await self.human_delay(0.2, 0.5)
            await search_input.fill("")
            for char in self.config.city_filter:
                await search_input.type(char, delay=random.randint(40, 120))
            await self.human_delay(0.8, 1.5)

            suggestion = self.page.get_by_text(
                re.compile(self.config.city_filter, re.IGNORECASE)
            ).first
            if await suggestion.count() > 0:
                await suggestion.click()
                await self.page.wait_for_load_state("networkidle", timeout=15000)
                logger.debug("Filtre ville appliqué via l'interface du site.")
        except Exception as e:
            logger.debug(
                "Filtre ville via l'UI non appliqué (%s) — le filtrage "
                "Python de secours s'applique dans tous les cas.", e
            )

    # ================== extraction des annonces ==================

    def _parse_listing_text(
        self, href: str, block_text: str, residence_name: str
    ) -> Optional[dict]:
        match_id = re.search(r"/accommodations/(\d+)", href)
        if not match_id:
            return None
        listing_id = match_id.group(1)

        price_match = re.search(r"(de\s+)?[\d,.]+(\s*à\s*[\d,.]+)?\s*€", block_text)
        surface_match = re.search(r"(de\s+)?[\d,.]+(\s*à\s*[\d,.]+)?\s*m²", block_text)

        type_labels = ["Individuel", "Couple", "Colocation"]
        found_types = [t for t in type_labels if t in block_text]

        link = href if href.startswith("http") else f"https://trouverunlogement.lescrous.fr{href}"

        return {
            "id": listing_id,
            "residence": residence_name.strip(),
            "adresse": block_text.strip(),
            "prix": price_match.group(0).strip() if price_match else "Non communiqué",
            "surface": surface_match.group(0).strip() if surface_match else "Non communiquée",
            "type_logement": ", ".join(found_types) if found_types else "Non communiqué",
            "lien": link,
        }

    def _matches_target_city(self, listing: dict) -> bool:
        haystack = listing["adresse"].upper()
        return (
            self.config.postal_code_filter in haystack
            or self.config.city_filter.upper() in haystack
        )

    async def _extract_listings_on_page(self) -> list[dict]:
        listings = []
        links = self.page.locator(ACCOMMODATION_LINK_SELECTOR)
        count = await links.count()
        seen_hrefs = set()

        for i in range(count):
            link = links.nth(i)
            href = await link.get_attribute("href")
            if not href or href in seen_hrefs:
                continue
            seen_hrefs.add(href)

            residence_name = (await link.inner_text()).strip()
            if not residence_name:
                continue

            # Remonte au conteneur de l'annonce (li/article) pour récupérer
            # prix / surface / type situés à côté du lien.
            container = link.locator("xpath=ancestor::li[1] | ancestor::article[1]").first
            try:
                block_text = await container.inner_text(timeout=3000)
            except Exception:
                block_text = residence_name

            item = self._parse_listing_text(href, block_text, residence_name)
            if item:
                listings.append(item)

        return listings

    async def _get_total_pages(self) -> int:
        try:
            body_text = await self.page.inner_text("body")
            match = re.search(r"page\s+\d+\s+sur\s+(\d+)", body_text, re.IGNORECASE)
            if match:
                return int(match.group(1))
        except Exception:
            pass
        return 1

    async def fetch_listings(self) -> list[dict]:
        """Récupère toutes les annonces correspondant à la ville configurée."""
        base_url = self.config.search_url
        await self.page.goto(base_url, wait_until="domcontentloaded")
        await self.human_delay()

        try:
            await self.page.wait_for_selector(ACCOMMODATION_LINK_SELECTOR, timeout=15000)
        except PlaywrightTimeoutError:
            body_text = (await self.page.inner_text("body")).lower()
            if "0 logement" in body_text or "aucun logement" in body_text:
                logger.info("Aucun logement trouvé au niveau national.")
                return []
            raise SiteUnavailableError(
                "Impossible de trouver les annonces sur la page de résultats "
                "(structure du site changée ou site indisponible)."
            )

        await self._try_fill_city_filter()

        total_pages = await self._get_total_pages()
        logger.info("Nombre total de pages de résultats : %s", total_pages)

        all_listings: list[dict] = []
        for page_num in range(1, total_pages + 1):
            if page_num > 1:
                url = f"{base_url}?page={page_num}"
                await self.page.goto(url, wait_until="domcontentloaded")
                await self.human_delay(0.8, 1.8)
                try:
                    await self.page.wait_for_selector(
                        ACCOMMODATION_LINK_SELECTOR, timeout=15000
                    )
                except PlaywrightTimeoutError:
                    logger.warning(
                        "Page %s : aucune annonce trouvée, arrêt de la pagination.",
                        page_num,
                    )
                    break

            page_listings = await self._extract_listings_on_page()
            all_listings.extend(page_listings)
            logger.debug("Page %s : %s annonces extraites.", page_num, len(page_listings))

        filtered = [l for l in all_listings if self._matches_target_city(l)]
        logger.info(
            "%s annonces au total en France, %s correspondant au filtre (%s / %s).",
            len(all_listings), len(filtered), self.config.city_filter, self.config.postal_code_filter,
        )
        return filtered
