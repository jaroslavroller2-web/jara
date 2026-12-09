"""Oznámení – výpis do konzole a volitelně zpráva na Telegram."""
from __future__ import annotations

import logging

import requests

from .redact import redact

log = logging.getLogger("copytrader")


class Notifier:
    def __init__(self, telegram_token: str | None, telegram_chat_id: str | None):
        self.token = telegram_token
        self.chat_id = telegram_chat_id

    def send(self, text: str) -> None:
        text = redact(text)  # chyby z RPC můžou obsahovat URL s klíčem
        log.info(text)
        if not (self.token and self.chat_id):
            return
        try:
            requests.post(
                f"https://api.telegram.org/bot{self.token}/sendMessage",
                json={"chat_id": self.chat_id, "text": text, "disable_web_page_preview": True},
                timeout=10,
            )
        except requests.RequestException as exc:
            log.warning("Telegram oznámení se nepovedlo: %s", redact(exc))  # URL obsahuje token bota
