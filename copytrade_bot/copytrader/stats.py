"""Statistika tradera: kolik obchodů denně dělá a jak velké.

Slouží k rozhodnutí, jestli kopírovat všechno, nebo filtrovat
(viz MEMECOIN_PLAYBOOK.md, kapitola "Filtry pro bota").
"""
from __future__ import annotations

import statistics
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Iterable

from .parser import SwapSignal, parse_swap
from .rpc import SolanaRpc

PAGE = 1000  # maximum getSignaturesForAddress


@dataclass
class TraderStats:
    days: float
    buys: int
    sells: int
    tokens: int
    buys_per_day: float
    sol_buys: list[float]
    buys_over: dict[float, int]  # práh SOL -> počet nákupů aspoň takhle velkých
    per_day: dict[str, tuple[int, int]]  # "2026-12-08" -> (nákupy, prodeje)
    hold_minutes: list[float]  # od prvního nákupu do prvního prodeje tokenu

    @property
    def median_buy_sol(self) -> float | None:
        return statistics.median(self.sol_buys) if self.sol_buys else None


def collect_signals(
    rpc: SolanaRpc,
    wallet: str,
    days: float,
    max_tx: int,
    now: float | None = None,
    progress: Callable[[int], None] | None = None,
) -> tuple[list[SwapSignal], float]:
    """Stáhne swapy peněženky za posledních `days` dní (nejvýš `max_tx` transakcí).
    Vrátí signály a skutečně pokryté období ve dnech (může být kratší kvůli max_tx)."""
    now = now or time.time()
    since = now - days * 86400
    signals: list[SwapSignal] = []
    before = None
    seen = 0
    oldest = now
    while seen < max_tx:
        page = rpc.signatures_for_address(wallet, limit=min(PAGE, max_tx - seen), before=before)
        if not page:
            break
        for item in page:
            bt = item.get("blockTime")
            if bt and bt < since:
                return signals, (now - since) / 86400
            seen += 1
            if bt:
                oldest = min(oldest, bt)
            if item.get("err") is None:
                tx = rpc.get_transaction(item["signature"])
                s = parse_swap(tx, wallet, item["signature"]) if tx else None
                if s:
                    signals.append(s)
            if progress and seen % 50 == 0:
                progress(seen)
            if seen >= max_tx:
                break
        before = page[-1]["signature"]
    covered = max((now - oldest) / 86400, 1 / 24)
    return signals, min(covered, days)


def summarize(
    signals: Iterable[SwapSignal], days: float, thresholds: tuple[float, ...] = (0.5, 1, 2, 5, 10)
) -> TraderStats:
    signals = sorted(signals, key=lambda s: s.block_time or 0)
    buys = [s for s in signals if s.side == "buy"]
    sells = [s for s in signals if s.side == "sell"]
    sol_buys = [s.sol_amount for s in buys if s.sol_amount is not None]

    per_day: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for s in signals:
        if s.block_time:
            day = datetime.fromtimestamp(s.block_time, tz=timezone.utc).strftime("%Y-%m-%d")
            per_day[day][0 if s.side == "buy" else 1] += 1

    first_buy: dict[str, int] = {}
    hold: list[float] = []
    for s in signals:
        if not s.block_time:
            continue
        if s.side == "buy":
            first_buy.setdefault(s.mint, s.block_time)
        elif s.mint in first_buy:
            hold.append((s.block_time - first_buy.pop(s.mint)) / 60)

    return TraderStats(
        days=days,
        buys=len(buys),
        sells=len(sells),
        tokens=len({s.mint for s in buys}),
        buys_per_day=len(buys) / days if days else 0.0,
        sol_buys=sol_buys,
        buys_over={t: sum(1 for x in sol_buys if x >= t) for t in thresholds},
        per_day={d: (v[0], v[1]) for d, v in sorted(per_day.items())},
        hold_minutes=hold,
    )


def format_stats(name: str, st: TraderStats) -> str:
    lines = [
        f"=== {name} – posledních {st.days:.1f} dní ===",
        f"Nákupy: {st.buys} ({st.buys_per_day:.1f} denně), prodeje: {st.sells}, různých tokenů: {st.tokens}",
    ]
    if st.median_buy_sol is not None:
        lines.append(
            f"Velikost nákupu: medián {st.median_buy_sol:.2f} SOL, "
            f"max {max(st.sol_buys):.2f} SOL"
        )
        over = ", ".join(
            f"≥{t:g} SOL: {n} ({n / st.days:.1f}/den)" for t, n in st.buys_over.items()
        )
        lines.append(f"Nákupy podle velikosti: {over}")
    if st.hold_minutes:
        lines.append(
            f"Doba držení (první nákup → první prodej): medián {statistics.median(st.hold_minutes):.0f} min"
        )
    if st.per_day:
        lines.append("Po dnech (UTC): " + ", ".join(f"{d[5:]} {b}/{s}" for d, (b, s) in st.per_day.items()))
        lines.append("  (nákupy/prodeje)")
    return "\n".join(lines)
