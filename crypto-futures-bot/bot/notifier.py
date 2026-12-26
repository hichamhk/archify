"""Logging + optional Telegram notifications."""
import logging
import os

import requests

log = logging.getLogger("bot")


def notify(msg: str) -> None:
    log.info(msg)
    token, chat = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if token and chat:
        try:
            requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                          json={"chat_id": chat, "text": msg}, timeout=10)
        except Exception as e:  # never crash the bot because of notifications
            log.warning("telegram failed: %s", e)
