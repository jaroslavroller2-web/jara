"""Signál z X (Twitteru): kolik se o tokenu právě píše a kdo o něm píše.

X API je od 2026 placené za použití (~0.005 $ za přečtený příspěvek), takže jedna
kontrola s 10 příspěvky stojí ~0.05 $. Token se hledá podle adresy (CA), kterou lidi
do příspěvků vkládají, a podle tickeru ($SYMBOL), když ho známe.

Bot to dělá AŽ PO nákupu (na pozadí), aby kvůli tomu kopie nečekala. Výsledek pošle
jako oznámení a zapíše do state/x_signals.csv – po pár týdnech se dá porovnat, jestli
tokeny s větším „hypem“ na X dopadají líp.
"""
from __future__ import annotations

import calendar
import csv
import time
from dataclasses import dataclass, field
from pathlib import Path

import requests

API = "https://api.x.com/2/tweets/search/recent"


class XError(Exception):
    pass


@dataclass
class XBuzz:
    posts: int  # kolik příspěvků se vrátilo (max max_results)
    engagement: int  # součet lajků, retweetů, odpovědí a citací
    top_authors: list[tuple[str, int]] = field(default_factory=list)  # (@jméno, sledující)
    newest_age_min: float | None = None  # jak starý je nejnovější příspěvek
    more: bool = False  # X má další příspěvky, načetli jsme jen max_results
    lookback_min: int = 60

    def summary(self) -> str:
        if not self.posts:
            window = "hodinu" if self.lookback_min == 60 else f"{self.lookback_min} min"
            return f"na X o něm za poslední {window} nikdo nepíše"
        who = ", ".join(f"@{u} ({f / 1000:.0f}k)" if f >= 1000 else f"@{u} ({f})" for u, f in self.top_authors[:3])
        age = f", poslední před {self.newest_age_min:.0f} min" if self.newest_age_min is not None else ""
        return f"{self.posts}{'+' if self.more else ''} příspěvků, {self.engagement} reakcí{age}; píšou: {who}"


def build_query(mint: str, symbol: str | None) -> str:
    q = f'"{mint}"'
    if symbol and symbol.isascii() and symbol.replace("_", "").isalnum() and len(symbol) <= 15:
        q = f"({q} OR ${symbol})"
    return q + " -is:retweet"


def parse_search(data: dict, now: float, lookback_min: int = 60) -> XBuzz:
    posts = data.get("data") or []
    users = {u["id"]: u for u in (data.get("includes") or {}).get("users", [])}
    engagement = 0
    newest = None
    authors: dict[str, int] = {}
    for p in posts:
        m = p.get("public_metrics") or {}
        engagement += sum(int(m.get(k) or 0) for k in ("like_count", "retweet_count", "reply_count", "quote_count"))
        created = p.get("created_at")
        if created:
            ts = calendar.timegm(time.strptime(created[:19], "%Y-%m-%dT%H:%M:%S"))
            newest = ts if newest is None else max(newest, ts)
        u = users.get(p.get("author_id"))
        if u:
            authors[u.get("username", "?")] = int((u.get("public_metrics") or {}).get("followers_count") or 0)
    top = sorted(authors.items(), key=lambda a: -a[1])
    more = bool((data.get("meta") or {}).get("next_token"))
    return XBuzz(len(posts), engagement, top, None if newest is None else max(0.0, (now - newest) / 60),
                 more, lookback_min)


class XClient:
    def __init__(self, bearer_token: str, max_results: int = 10, lookback_min: int = 60, timeout: float = 10.0):
        self.max_results = max(10, min(100, max_results))  # X bere 10–100
        self.lookback_min = lookback_min
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers["Authorization"] = f"Bearer {bearer_token}"

    def buzz(self, mint: str, symbol: str | None = None, now: float | None = None) -> XBuzz:
        now = time.time() if now is None else now
        start = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - self.lookback_min * 60))
        try:
            r = self.session.get(API, params={
                "query": build_query(mint, symbol),
                "max_results": self.max_results,
                "start_time": start,
                "tweet.fields": "created_at,public_metrics,author_id",
                "expansions": "author_id",
                "user.fields": "username,public_metrics",
            }, timeout=self.timeout)
            data = r.json()
        except (requests.RequestException, ValueError) as exc:
            raise XError(str(exc)) from exc
        if r.status_code != 200:
            raise XError(f"HTTP {r.status_code}: {str(data)[:200]}")
        return parse_search(data, now, self.lookback_min)


def log_signal(state_dir: str | Path, row: dict) -> None:
    path = Path(state_dir) / "x_signals.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.exists()
    fields = ["time", "trader", "mint", "symbol", "posts", "engagement", "top_author", "top_followers"]
    with path.open("a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        if new:
            w.writeheader()
        w.writerow({"time": time.strftime("%Y-%m-%d %H:%M:%S"), **row})
