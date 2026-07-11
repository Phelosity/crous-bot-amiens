"""
telegram_notifier.py
=====================
Envoi des notifications Telegram via python-telegram-bot.

Note sur le nom de ce fichier
------------------------------
Le cahier des charges initial prévoyait un fichier `telegram.py`. Il a été
renommé en `telegram_notifier.py` car un fichier `telegram.py` à la racine du
projet entrerait en conflit direct avec le package installé
`python-telegram-bot`, qui s'importe lui aussi via `import telegram`. Avec un
fichier local `telegram.py` sur le PYTHONPATH, Python importerait ce fichier
au lieu de la vraie librairie, provoquant une ImportError immédiate. Ce
renommage est la seule déviation par rapport à l'arborescence demandée.
"""

import html
import logging

from telegram import Bot
from telegram.constants import ParseMode
from telegram.error import TelegramError

logger = logging.getLogger(__name__)


class TelegramNotifier:
    def __init__(self, token: str, chat_id: str):
        self.bot = Bot(token=token)
        self.chat_id = chat_id

    async def _send(self, text: str):
        try:
            await self.bot.send_message(
                chat_id=self.chat_id,
                text=text,
                parse_mode=ParseMode.HTML,
                disable_web_page_preview=False,
            )
        except TelegramError as e:
            logger.error("Échec de l'envoi du message Telegram : %s", e)
            raise

    async def send_startup(self, ville: str, code_postal: str, intervalle: int):
        text = (
            "🤖 <b>Bot CROUS démarré</b>\n\n"
            f"📍 Surveillance : {html.escape(ville)} ({html.escape(code_postal)})\n"
            f"⏱ Intervalle de scan : {intervalle} s\n"
            "Je vous préviens dès qu'un nouveau logement apparaît."
        )
        await self._send(text)

    async def send_new_listing(self, listing: dict):
        residence = html.escape(listing.get("residence", "Résidence inconnue"))
        prix = html.escape(listing.get("prix", "Non communiqué"))
        surface = html.escape(listing.get("surface", "Non communiquée"))
        type_logement = html.escape(listing.get("type_logement", "Non communiqué"))
        lien = html.escape(listing["lien"])

        text = (
            "🏠 <b>Nouveau logement CROUS disponible !</b>\n\n"
            f"📍 Résidence : {residence}\n"
            f"💰 Prix : {prix}\n"
            f"📐 Surface : {surface}\n"
            f"🛏 Type : {type_logement}\n"
            f"🔗 Lien direct : {lien}"
        )
        await self._send(text)

    async def send_error(self, message: str):
        text = f"⚠️ <b>Alerte bot CROUS</b>\n\n{html.escape(message)}"
        await self._send(text)

    async def send_site_down(self, details: str = ""):
        text = (
            "🔴 <b>Le site CROUS semble inaccessible</b>\n\n"
            "Le bot va réessayer automatiquement."
        )
        if details:
            text += f"\n\nDétail : {html.escape(details)}"
        await self._send(text)

    async def send_site_recovered(self):
        await self._send(
            "🟢 <b>Le site CROUS est de nouveau accessible.</b> "
            "Reprise de la surveillance."
        )
