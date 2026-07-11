"""
config.py
=========
Chargement et validation de la configuration du bot depuis le fichier .env.

Aucun identifiant ne doit jamais être écrit en dur dans le code : tout passe
par des variables d'environnement chargées via python-dotenv.
"""

import os
from dataclasses import dataclass
from dotenv import load_dotenv

# Charge le fichier .env situé à la racine du projet
load_dotenv()


def _get_bool(name: str, default: bool) -> bool:
    val = os.getenv(name)
    if val is None:
        return default
    return val.strip().lower() in ("1", "true", "yes", "oui", "on")


def _get_int(name: str, default: int) -> int:
    val = os.getenv(name)
    try:
        return int(val) if val not in (None, "") else default
    except ValueError:
        return default


@dataclass
class Config:
    # --- Identifiants CROUS (optionnels) ---
    # La recherche de logements est accessible publiquement sans compte.
    # La connexion n'est donc utile que si USE_LOGIN=true (ex : préparer une
    # future extension du bot pour consulter/valider un dossier).
    crous_email: str = os.getenv("CROUS_EMAIL", "")
    crous_password: str = os.getenv("CROUS_PASSWORD", "")
    use_login: bool = _get_bool("USE_LOGIN", False)

    # --- Telegram ---
    telegram_bot_token: str = os.getenv("TELEGRAM_BOT_TOKEN", "")
    telegram_chat_id: str = os.getenv("TELEGRAM_CHAT_ID", "")

    # --- Recherche ---
    search_url: str = os.getenv(
        "SEARCH_URL", "https://trouverunlogement.lescrous.fr/tools/47/search"
    )
    login_url: str = os.getenv(
        "LOGIN_URL", "https://trouverunlogement.lescrous.fr/mse/discovery/connect"
    )
    city_filter: str = os.getenv("CITY_FILTER", "AMIENS")
    postal_code_filter: str = os.getenv("POSTAL_CODE_FILTER", "80000")

    # --- Comportement du scan ---
    scan_interval_seconds: int = _get_int("SCAN_INTERVAL_SECONDS", 30)
    max_retries: int = _get_int("MAX_RETRIES", 5)
    retry_backoff_base: int = _get_int("RETRY_BACKOFF_BASE", 10)
    notify_on_first_run: bool = _get_bool("NOTIFY_ON_FIRST_RUN", False)

    # --- Playwright ---
    headless: bool = _get_bool("HEADLESS", True)
    navigation_timeout_ms: int = _get_int("NAVIGATION_TIMEOUT_MS", 30000)

    # --- Stockage / logs ---
    db_path: str = os.getenv("DB_PATH", "data/logements.db")
    log_level: str = os.getenv("LOG_LEVEL", "INFO")
    log_file: str = os.getenv("LOG_FILE", "logs/bot.log")
    screenshot_dir: str = os.getenv("SCREENSHOT_DIR", "screenshots")

    def validate(self) -> list[str]:
        """Retourne la liste des erreurs de configuration bloquantes."""
        errors = []
        if not self.telegram_bot_token:
            errors.append("TELEGRAM_BOT_TOKEN manquant dans le fichier .env")
        if not self.telegram_chat_id:
            errors.append("TELEGRAM_CHAT_ID manquant dans le fichier .env")
        if self.use_login and (not self.crous_email or not self.crous_password):
            errors.append(
                "USE_LOGIN=true mais CROUS_EMAIL et/ou CROUS_PASSWORD sont manquants"
            )
        return errors


# Instance unique importée partout dans le projet
config = Config()
