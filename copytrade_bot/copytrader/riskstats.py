"""Jak trader řídí riziko – změřeno z jeho skutečných obchodů na blockchainu.

- Velikost obchodu jako % hotovosti: nákup / (SOL nebo USD v peněžence těsně před ním).
  Tokeny, které trader zrovna drží, se do „účtu“ nepočítají (jejich cenu v minulosti
  neznáme), takže skutečné % celého účtu je spíš nižší.
- Uzavřené obchody: nákupy a prodeje jednoho tokenu od nuly do nuly. Výsledek v %
  (co dostal / co dal). Z nich úspěšnost, průměrná výhra a ztráta, poměr risk/reward,
  očekávaný výsledek na obchod a kde typicky usekne ztrátu.
- Obchody, které na konci období ještě drží, se nepočítají (výsledek neznáme).
"""
from __future__ import annotations

import statistics
from dataclasses import dataclass, field
from typing import Iterable

from .parser import SwapSignal

CLOSED_DUST = 0.01  # zbytek pod 1 % pozice = pozice je zavřená


@dataclass
class RoundTrip:
    mint: str
    quote: str
    cost: float
    proceeds: float
    opened: int
    closed: int
    buys: int
    sells: int
    # Všechny obchody tradera v tomhle tokenu (nákupy i prodeje) v čase – pro replay.
    signals: list[SwapSignal] = field(default_factory=list, repr=False)

    @property
    def return_pct(self) -> float:
        return (self.proceeds / self.cost - 1) * 100 if self.cost else 0.0

    @property
    def hold_min(self) -> float:
        return (self.closed - self.opened) / 60

    @property
    def first_buy(self) -> SwapSignal | None:
        return next((s for s in self.signals if s.side == "buy"), None)

    @property
    def buy_sig(self) -> str | None:
        b = self.first_buy
        return b.signature if b else None

    @property
    def buy_time(self) -> int:
        b = self.first_buy
        return (b.block_time or self.opened) if b else self.opened

    @property
    def exits(self) -> list[SwapSignal]:
        return [s for s in self.signals if s.side == "sell"]

    @property
    def sell_sig(self) -> str | None:
        ex = self.exits
        return ex[-1].signature if ex else None

    @property
    def sell_time(self) -> int:
        return self.closed


@dataclass
class RiskProfile:
    size_pcts: list[float] = field(default_factory=list)  # velikost nákupu jako % hotovosti
    trips: list[RoundTrip] = field(default_factory=list)
    open_positions: int = 0

    @property
    def wins(self) -> list[float]:
        return [t.return_pct for t in self.trips if t.return_pct > 0]

    @property
    def losses(self) -> list[float]:
        return [t.return_pct for t in self.trips if t.return_pct <= 0]

    @property
    def win_rate(self) -> float | None:
        return len(self.wins) / len(self.trips) if self.trips else None

    @property
    def reward_risk(self) -> float | None:
        if not self.wins or not self.losses or statistics.mean(self.losses) == 0:
            return None
        return statistics.mean(self.wins) / abs(statistics.mean(self.losses))

    @property
    def expectancy_pct(self) -> float | None:
        return statistics.mean(t.return_pct for t in self.trips) if self.trips else None


def risk_profile(signals: Iterable[SwapSignal]) -> RiskProfile:
    prof = RiskProfile()
    open_: dict[str, dict] = {}
    for s in sorted(signals, key=lambda s: s.block_time or 0):
        if s.side == "buy":
            if s.cash_before and s.cash_before > 0:
                prof.size_pcts.append(min(100.0, s.quote_amount / s.cash_before * 100))
            p = open_.get(s.mint)
            if p and p["quote"] != s.quote:
                continue  # míchání měn v jednom tokenu – nepočítat
            if not p:
                p = open_[s.mint] = {"quote": s.quote, "cost": 0.0, "proceeds": 0.0, "held": 0.0,
                                     "bought": 0.0, "opened": s.block_time or 0, "buys": 0, "sells": 0,
                                     "signals": []}
            p["cost"] += s.quote_amount
            p["held"] += s.token_amount_raw
            p["bought"] += s.token_amount_raw
            p["buys"] += 1
            p["signals"].append(s)
        else:
            p = open_.get(s.mint)
            if not p or p["quote"] != s.quote:
                continue  # prodej tokenu koupeného před začátkem období
            p["proceeds"] += s.quote_amount
            p["held"] -= s.token_amount_raw
            p["sells"] += 1
            p["signals"].append(s)
            if p["held"] <= p["bought"] * CLOSED_DUST or s.sell_fraction >= 0.99:
                prof.trips.append(RoundTrip(s.mint, p["quote"], p["cost"], p["proceeds"], p["opened"],
                                            s.block_time or p["opened"], p["buys"], p["sells"], p["signals"]))
                del open_[s.mint]
    prof.open_positions = len(open_)
    return prof


def _pct(values: list[float], q: float) -> float:
    v = sorted(values)
    return v[min(len(v) - 1, int(q * (len(v) - 1) + 0.5))]


def format_risk(name: str, prof: RiskProfile, days: float) -> str:
    lines = [f"=== {name} – řízení rizika, posledních {days:.1f} dní ==="]
    if prof.size_pcts:
        lines.append(
            f"Velikost obchodu (% hotovosti v peněžence): medián {statistics.median(prof.size_pcts):.1f} %, "
            f"90 % obchodů do {_pct(prof.size_pcts, 0.9):.1f} %, max {max(prof.size_pcts):.1f} % "
            f"({len(prof.size_pcts)} nákupů)"
        )
    n = len(prof.trips)
    lines.append(f"Uzavřené obchody: {n}" + (f", ještě drží: {prof.open_positions}" if prof.open_positions else ""))
    if n:
        wins, losses = prof.wins, prof.losses
        lines.append(f"Úspěšnost: {prof.win_rate * 100:.0f} % ({len(wins)} výher, {len(losses)} ztrát)")
        if wins:
            lines.append(f"Výhra: průměr {statistics.mean(wins):+.0f} %, medián {statistics.median(wins):+.0f} %, "
                         f"největší {max(wins):+.0f} %")
        if losses:
            lines.append(f"Ztráta: průměr {statistics.mean(losses):+.0f} %, medián {statistics.median(losses):+.0f} %, "
                         f"nejhorší {min(losses):+.0f} %  ← kde typicky usekne ztrátu")
        rr = prof.reward_risk
        if rr is not None:
            lines.append(f"Risk/reward (průměrná výhra : průměrná ztráta): {rr:.2f} : 1")
        lines.append(f"Očekávaný výsledek na obchod: {prof.expectancy_pct:+.1f} %")
        scaled = sum(1 for t in prof.trips if t.sells > 1)
        lines.append(f"Prodává po částech: {scaled} z {n} obchodů")
        win_hold = [t.hold_min for t in prof.trips if t.return_pct > 0]
        loss_hold = [t.hold_min for t in prof.trips if t.return_pct <= 0]
        if win_hold and loss_hold:
            lines.append(f"Doba držení: výhry medián {statistics.median(win_hold):.0f} min, "
                         f"ztráty medián {statistics.median(loss_hold):.0f} min"
                         + ("  (ztráty seká rychleji)" if statistics.median(loss_hold) < statistics.median(win_hold)
                            else "  (ztráty drží déle než výhry)"))
        if n < 30:
            lines.append(f"Pozor: jen {n} obchodů – na spolehlivý závěr je potřeba aspoň 30, lépe 100+.")
    return "\n".join(lines)
