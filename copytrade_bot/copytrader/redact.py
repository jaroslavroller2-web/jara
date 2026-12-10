"""Skrytí tajných údajů (klíče, tokeny) v logu a v oznámeních.

Chybové hlášky z knihoven často obsahují celou URL – s Helius RPC tedy i `?api-key=…`,
u Telegramu token bota. Nic z toho nesmí skončit v logu ani v chatu."""
from __future__ import annotations

import logging
import os
import re

SECRET_ENV_VARS = ("SOLANA_PRIVATE_KEY", "TELEGRAM_BOT_TOKEN", "JUPITER_API_KEY", "X_BEARER_TOKEN",
                   "HEALTHCHECK_URL")
MASK = "[skryto]"

_QUERY_KEY = re.compile(
    r"([?&;](?:api[-_]?key|apikey|key|token|access[-_]?token|auth|secret)=)[^&\s\"'#<>]+", re.IGNORECASE
)
_BEARER = re.compile(r"(\bBearer\s+)[A-Za-z0-9._~+/=-]+", re.IGNORECASE)
_TELEGRAM = re.compile(r"\bbot\d{5,}:[A-Za-z0-9_-]{20,}")
# Privátní klíč v base58 má 87–88 znaků. Stejně dlouhý je i podpis transakce – nechá se
# z něj začátek, ať jde dohledat v trades.csv (6 znaků z klíče nic neprozradí).
_LONG_BASE58 = re.compile(r"(?<![1-9A-HJ-NP-Za-km-z])([1-9A-HJ-NP-Za-km-z]{6})[1-9A-HJ-NP-Za-km-z]{74,}"
                          r"(?![1-9A-HJ-NP-Za-km-z])")


def redact(text: object) -> str:
    """Vrátí text bez tajných údajů. Bezpečné volat opakovaně."""
    s = str(text)
    for name in SECRET_ENV_VARS:
        value = (os.environ.get(name) or "").strip()
        if len(value) >= 8 and value in s:
            s = s.replace(value, MASK)
    s = _QUERY_KEY.sub(lambda m: m.group(1) + MASK, s)
    s = _BEARER.sub(lambda m: m.group(1) + MASK, s)
    s = _TELEGRAM.sub("bot" + MASK, s)
    s = _LONG_BASE58.sub(lambda m: m.group(1) + "…" + MASK, s)
    return s


class RedactingFilter(logging.Filter):
    """Filtr pro handlery logu: skryje tajné údaje ve zprávě i ve výpisu výjimky.
    Formát řádky nemění."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # špatné argumenty zprávy – ať to nahlásí formatter jako dřív
            return True
        record.msg, record.args = redact(message), None
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = redact(record.exc_text)
        if record.stack_info:
            record.stack_info = redact(record.stack_info)
        return True


LOG_FORMAT = "%(asctime)s %(levelname)s %(message)s"
LOG_DATEFMT = "%Y-%m-%d %H:%M:%S"  # s datem: log ze souboru / journalctl jde dohledat podle dne


def install_log_redaction(logger: logging.Logger | None = None) -> None:
    """Všem handlerům loggeru (výchozí: kořenový) přidá RedactingFilter. Handler přidaný
    později (např. soubor s logem) potřebuje zavolat znovu. Opakované volání nevadí."""
    logger = logger or logging.getLogger()
    for handler in logger.handlers:
        if not any(isinstance(f, RedactingFilter) for f in handler.filters):
            handler.addFilter(RedactingFilter())
