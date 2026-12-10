"""Hlídání, že bot žije: systemd watchdog, ping na healthchecks.io, záznam výpadků
(state/outages.csv) a provozu (state/uptime.json), výpis vláken při zaseknutí,
kontrola hodin a Mac bez spánku.

Nic odsud nesmí shodit bota: síťové chyby se jen zapíšou do logu."""
from __future__ import annotations

import csv
import json
import logging
import os
import socket
import sys
import threading
import time
import traceback
from datetime import datetime, timedelta
from pathlib import Path

from .redact import redact

log = logging.getLogger("copytrader")

UPTIME_KEEP_DAYS = 120
OUTAGE_FIELDS = ["start", "end", "minutes", "cause"]
OUTAGE_CAUSES = ("restart", "crash", "sleep", "stall")
SLEEP_DRIFT_SEC = 30  # hodiny utekly o tolik víc než monotónní čas = počítač spal
MIN_CLOCK_SKEW_SEC = 10  # blockTime posledního slotu je 1–2 s pozadu, menší práh by planě hlásil
HEALTHCHECK_TIMEOUT_SEC = 5
TIME_FMT = "%Y-%m-%d %H:%M:%S"


def sd_notify(message: str, env: dict | None = None) -> bool:
    """Zpráva pro systemd (např. "WATCHDOG=1"). Bez NOTIFY_SOCKET (bot neběží pod systemd,
    nebo služba watchdog nemá) nic nedělá. Chyby se jen zalogují. True = odesláno."""
    addr = (os.environ if env is None else env).get("NOTIFY_SOCKET") or ""
    family = getattr(socket, "AF_UNIX", None)
    if not addr or family is None or addr[0] not in "/@":
        return False
    if addr[0] == "@":  # abstraktní jmenný prostor Linuxu
        addr = "\0" + addr[1:]
    try:
        with socket.socket(family, socket.SOCK_DGRAM) as sock:
            sock.settimeout(1.0)
            sock.connect(addr)
            sock.sendall(message.encode())
        return True
    except OSError as exc:
        log.debug("sd_notify nejde: %s", exc)
        return False


def ping_healthcheck(url: str, fail: bool = False, http_get=None) -> bool:
    """Ping na healthchecks.io (nebo podobnou službu). fail=True pošle /fail. Nikdy nevyhodí."""
    if not url:
        return False
    target = url.rstrip("/") + ("/fail" if fail else "")
    try:
        if http_get is None:
            import requests

            http_get = requests.get
        http_get(target, timeout=HEALTHCHECK_TIMEOUT_SEC)
        return True
    except Exception as exc:  # výpadek služby nesmí bota ohrozit
        log.debug("Ping na healthcheck se nepovedl: %s", redact(exc))
        return False


def thread_stacks() -> str:
    """Kde právě stojí všechna vlákna (pro log při zaseknutí)."""
    names = {t.ident: t.name for t in threading.enumerate()}
    parts = []
    for ident, frame in sys._current_frames().items():
        parts.append(f"Vlákno {names.get(ident, ident)}:\n" + "".join(traceback.format_stack(frame)))
    return "\n".join(parts)


def record_outage(state_dir: str | Path, start: float, end: float, cause: str) -> None:
    """Přidá řádek do state/outages.csv (start, end, minutes, cause)."""
    path = Path(state_dir) / "outages.csv"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        new = not path.exists() or path.stat().st_size == 0
        with path.open("a", newline="") as f:
            w = csv.DictWriter(f, fieldnames=OUTAGE_FIELDS)
            if new:
                w.writeheader()
            w.writerow({
                "start": time.strftime(TIME_FMT, time.localtime(start)),
                "end": time.strftime(TIME_FMT, time.localtime(end)),
                "minutes": round((end - start) / 60, 1),
                "cause": cause,
            })
    except OSError as exc:
        log.warning("outages.csv nejde zapsat: %s", exc)


def read_outages(state_dir: str | Path) -> list[dict]:
    path = Path(state_dir) / "outages.csv"
    try:
        with path.open(newline="") as f:
            return list(csv.DictReader(f))
    except (OSError, csv.Error, UnicodeDecodeError):
        return []


def _day(ts: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(ts))


class UptimeLog:
    """Kolik minut denně bot běžel a viděl obchody (alive_min) a kolik minut nešlo RPC
    (rpc_error_min). Každá minuta se počítá jednou. Ukládá se do state/uptime.json
    (posledních 120 dní): {"since": čas prvního záznamu, "days": {"YYYY-MM-DD": {...}}}."""

    KINDS = ("alive_min", "rpc_error_min")

    def __init__(self, state_dir: str | Path):
        self.path = Path(state_dir) / "uptime.json"
        self._last_minute = {k: None for k in self.KINDS}
        self._pending: dict[str, dict[str, int]] = {}
        self._first_mark: float | None = None

    def mark(self, ts: float, kind: str = "alive_min") -> None:
        minute = int(ts // 60)
        if self._last_minute[kind] == minute:
            return
        self._last_minute[kind] = minute
        if self._first_mark is None:
            self._first_mark = ts
        day = self._pending.setdefault(_day(ts), {})
        day[kind] = day.get(kind, 0) + 1

    @staticmethod
    def load(path: Path) -> dict:
        try:
            data = json.loads(path.read_text())
        except FileNotFoundError:
            return {"since": None, "days": {}}
        except (OSError, ValueError) as exc:
            log.warning("uptime.json nejde přečíst (%s) – začínám znovu", exc)
            return {"since": None, "days": {}}
        if not isinstance(data, dict) or not isinstance(data.get("days"), dict):
            return {"since": None, "days": {}}
        return data

    def flush(self, now: float) -> None:
        if not self._pending:
            return
        data = self.load(self.path)
        if data.get("since") is None:
            data["since"] = self._first_mark if self._first_mark is not None else now
        days = data["days"]
        for day, counts in self._pending.items():
            entry = days.setdefault(day, {})
            if not isinstance(entry, dict):
                entry = days[day] = {}
            for kind, n in counts.items():
                entry[kind] = int(entry.get(kind, 0) or 0) + n
        cutoff = (datetime.fromtimestamp(now) - timedelta(days=UPTIME_KEEP_DAYS)).strftime("%Y-%m-%d")
        data["days"] = {d: v for d, v in sorted(days.items()) if d >= cutoff}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=1))
            os.replace(tmp, self.path)
        except OSError as exc:
            log.warning("uptime.json nejde zapsat: %s", exc)
            return
        self._pending = {}


def uptime_summary(state_dir: str | Path, missed_exits: int, duplicates: int, now: float | None = None,
                   days: int = 7) -> str:
    """„Uptime 7 dní: 98,7 % (nejdelší výpadek 47 min), zmeškané výstupy: 1, duplicity: 0“.
    Uptime = minuty, kdy bot běžel a RPC odpovídalo, z doby od začátku měření (max. 7 dní)."""
    now = time.time() if now is None else now
    tail = f"zmeškané výstupy: {missed_exits}, duplicity: {duplicates}"
    data = UptimeLog.load(Path(state_dir) / "uptime.json")
    since = data.get("since")
    window_start = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0) \
        - timedelta(days=days - 1)
    start = max(window_start.timestamp(), float(since)) if isinstance(since, (int, float)) else None
    first_day = window_start.strftime("%Y-%m-%d")
    alive = sum(int((v or {}).get("alive_min", 0) or 0) for d, v in data["days"].items()
                if d >= first_day and isinstance(v, dict))
    longest = 0.0
    for row in read_outages(state_dir):
        try:
            end = datetime.strptime(row["end"], TIME_FMT).timestamp()
            minutes = float(row["minutes"])
        except (KeyError, TypeError, ValueError):
            continue
        if end >= window_start.timestamp():
            longest = max(longest, minutes)
    if start is None or now - start < 60:
        return f"Uptime {days} dní: zatím neměřeno, {tail}"
    pct = min(100.0, alive / ((now - start) / 60) * 100)
    pct_s = f"{pct:.1f}".replace(".", ",")
    return f"Uptime {days} dní: {pct_s} % (nejdelší výpadek {longest:.0f} min), {tail}"


def keep_mac_awake(enabled: bool, platform: str | None = None, popen=None):
    """Na Macu spustí `caffeinate`, aby počítač neusnul, dokud bot běží (-w = skončí s botem).
    Vrací proces, nebo None (jiný systém, vypnuto, caffeinate chybí)."""
    platform = sys.platform if platform is None else platform
    if platform != "darwin" or not enabled:
        return None
    if popen is None:
        import subprocess

        popen = subprocess.Popen
    try:
        proc = popen(["caffeinate", "-i", "-m", "-s", "-w", str(os.getpid())])
    except OSError as exc:
        log.warning("caffeinate nejde spustit (%s) – Mac může usnout a bot pak nejede", exc)
        return None
    log.info("Mac neusne, dokud bot běží (zavřené víko na baterii ho uspí i tak – nech ho v zásuvce).")
    return proc


def add_file_log(state_dir: str | Path, env: dict | None = None):
    """Log i do state/bot.log (5 MB, 5 starších souborů). Pod systemd (INVOCATION_ID) ne –
    tam je log v journalctl. Volat jen z `run`: status/stats běží jako samostatné procesy
    a rotovaly by stejný soubor současně."""
    from logging.handlers import RotatingFileHandler

    from .redact import LOG_DATEFMT, LOG_FORMAT, install_log_redaction

    if (os.environ if env is None else env).get("INVOCATION_ID"):
        return None
    path = Path(state_dir) / "bot.log"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(path, maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8")
    except OSError as exc:
        log.warning("Log do %s nejde zapisovat: %s", path, exc)
        return None
    handler.setFormatter(logging.Formatter(LOG_FORMAT, LOG_DATEFMT))
    logging.getLogger().addHandler(handler)
    install_log_redaction()  # i nový handler musí skrývat klíče
    return handler
