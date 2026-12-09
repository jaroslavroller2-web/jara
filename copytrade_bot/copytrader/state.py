"""Trvalý stav bota (otevřené pozice, poslední viděné transakce) a log obchodů."""
from __future__ import annotations

import csv
import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path


@dataclass
class Position:
    mint: str
    trader: str
    token_raw: int
    decimals: int
    cost_sol: float  # kolik SOL jsme do pozice zatím dali (po částečných prodejích poměrně snížené)
    opened_at: float
    entry_signature: str | None = None
    trader_entry_signature: str | None = None
    realized_pnl_sol: float = 0.0  # zisk/ztráta z dosavadních částečných prodejů
    take_profit_done: bool = False  # vlastní take profit (take_profit_x) už proběhl
    trader_sold: bool = False  # trader už z pozice prodával (rychlý prodej se hodnotí jen poprvé)
    # Odeslaný, ale nepotvrzený prodej (live) – vyřeší se před dalším prodejem z pozice.
    pending_sig: str | None = None
    pending_at: float = 0.0
    pending_before: int = 0  # zůstatek tokenu před odesláním
    pending_amount: int = 0
    pending_out_sol: float = 0.0  # kolik SOL nabízel Jupiter (odhad, když transakci nejde přečíst)
    pending_full: bool = False
    pending_note: str = ""
    pending_tp: bool = False  # šlo o take profit
    exit_requested: bool = False  # trader prodal vše, ale náš prodej selhal – zkoušet znovu
    exit_failures: int = 0  # neúspěšné pokusy o prodej za sebou
    next_exit_try: float = 0.0  # dřív se o prodej nepokoušet (prodleva po chybách)
    unsellable_since: float | None = None  # od kdy Jupiter token neprodá
    trader_sold_at: float | None = None  # kdy trader z pozice poprvé prodal
    dump_check_pending: bool = False  # „rychlý prodej“ se vyhodnotí, až se náš prodej zaúčtuje
    pending_trader_sig: str = ""  # prodej tradera, kvůli kterému běží nepotvrzený prodej
    trader_sell_sigs: list[str] = field(default_factory=list)  # už zpracované prodeje tradera (po restartu ne znovu)

    def remember_trader_sell(self, sig: str) -> None:
        if sig and sig not in self.trader_sell_sigs:
            self.trader_sell_sigs = (self.trader_sell_sigs + [sig])[-10:]

    @property
    def token_amount(self) -> float:
        return self.token_raw / (10**self.decimals)


@dataclass
class State:
    path: Path
    last_signatures: dict[str, str] = field(default_factory=dict)  # wallet -> poslední podpis
    positions: dict[str, Position] = field(default_factory=dict)  # mint -> pozice
    paper_sol_balance: float = 0.0
    realized_pnl_sol: float = 0.0
    daily_pnl_sol: dict[str, float] = field(default_factory=dict)  # "2026-12-09" -> realizováno ten den
    trader_stats: dict[str, "TraderScore"] = field(default_factory=dict)
    paused_traders: dict[str, str] = field(default_factory=dict)  # jméno -> důvod
    daily_limit_notified: str = ""  # den, kdy už přišlo oznámení o denním limitu
    closed_mints: dict[str, float] = field(default_factory=dict)  # mint -> kdy jsme pozici uzavřeli
    pending_buys: dict[str, dict] = field(default_factory=dict)  # podpis -> nepotvrzený nákup (live)
    start_equity: float | None = None  # kapitál při prvním nákupu (pro max_drawdown_pct)
    drawdown_notified: bool = False
    applied_requests: list[str] = field(default_factory=list)  # id provedených požadavků z příkazové řádky

    @classmethod
    def load(cls, state_dir: str | Path, paper_start_sol: float) -> "State":
        path = Path(state_dir) / "state.json"
        if not path.exists():
            return cls(path=path, paper_sol_balance=paper_start_sol)
        raw = json.loads(path.read_text())
        return cls(
            path=path,
            last_signatures=raw.get("last_signatures", {}),
            positions={m: Position(**p) for m, p in raw.get("positions", {}).items()},
            paper_sol_balance=raw.get("paper_sol_balance", paper_start_sol),
            realized_pnl_sol=raw.get("realized_pnl_sol", 0.0),
            daily_pnl_sol=raw.get("daily_pnl_sol", {}),
            trader_stats={n: TraderScore(**s) for n, s in raw.get("trader_stats", {}).items()},
            paused_traders=raw.get("paused_traders", {}),
            daily_limit_notified=raw.get("daily_limit_notified", ""),
            closed_mints=raw.get("closed_mints", {}),
            pending_buys=raw.get("pending_buys", {}),
            start_equity=raw.get("start_equity"),
            drawdown_notified=raw.get("drawdown_notified", False),
            applied_requests=raw.get("applied_requests", []),
        )

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(
                {
                    "last_signatures": self.last_signatures,
                    "positions": {m: asdict(p) for m, p in self.positions.items()},
                    "paper_sol_balance": self.paper_sol_balance,
                    "realized_pnl_sol": self.realized_pnl_sol,
                    "daily_pnl_sol": self.daily_pnl_sol,
                    "trader_stats": {n: asdict(s) for n, s in self.trader_stats.items()},
                    "paused_traders": self.paused_traders,
                    "daily_limit_notified": self.daily_limit_notified,
                    "closed_mints": self.closed_mints,
                    "pending_buys": self.pending_buys,
                    "start_equity": self.start_equity,
                    "drawdown_notified": self.drawdown_notified,
                    "applied_requests": self.applied_requests,
                },
                indent=2,
            )
        )
        tmp.replace(self.path)

    @property
    def invested_sol(self) -> float:
        pending = sum(b.get("lamports", 0) for b in self.pending_buys.values()) / 1e9
        return sum(p.cost_sol for p in self.positions.values()) + pending

    def unpause(self, trader: str) -> bool:
        """Znovu kopírovat tradera; limit ztráty a rychlé prodeje se počítají od teď."""
        if trader not in self.paused_traders:
            return False
        del self.paused_traders[trader]
        score = self.trader_stats.get(trader)
        if score is not None:
            score.loss_base_sol = score.pnl_sol
            score.recent_exits = []
        return True

    def score(self, trader: str) -> "TraderScore":
        return self.trader_stats.setdefault(trader, TraderScore())

    def add_daily_pnl(self, day: str, pnl: float) -> None:
        self.daily_pnl_sol[day] = self.daily_pnl_sol.get(day, 0.0) + pnl
        for old in sorted(self.daily_pnl_sol)[:-31]:  # drž jen poslední měsíc
            del self.daily_pnl_sol[old]


@dataclass
class TraderScore:
    """Jak dopadají naše kopie obchodů jednoho tradera."""

    copied: int = 0  # kolik nákupů jsme zkopírovali
    skipped: int = 0  # kolik nákupů filtry přeskočily
    closed: int = 0  # kolik pozic je celé prodaných
    wins: int = 0  # z toho se ziskem
    pnl_sol: float = 0.0  # realizovaný zisk/ztráta z kopií
    loss_base_sol: float = 0.0  # pnl_sol v okamžiku posledního unpause (limit ztráty se měří od něj)
    quick_dumps: int = 0  # kolikrát trader prodal hned po naší kopii a my prodělali (celkem)
    recent_exits: list[bool] = field(default_factory=list)  # posledních 10 kopií: byl to rychlý prodej?

    def note_exit(self, quick_dump: bool) -> int:
        """Zapíše, jak trader z kopírované pozice poprvé prodal; vrátí počet rychlých z posledních 10."""
        self.quick_dumps += quick_dump
        self.recent_exits = (self.recent_exits + [quick_dump])[-10:]
        return sum(self.recent_exits)

    @property
    def winrate(self) -> float | None:
        return self.wins / self.closed if self.closed else None


TRADE_FIELDS = [
    "time", "mode", "side", "trader", "mint", "sol", "tokens", "pnl_sol",
    "price_source", "our_signature", "trader_signature", "note",
]


def log_trade(state_dir: str | Path, row: dict) -> None:
    path = Path(state_dir) / "trades.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.exists()
    with path.open("a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=TRADE_FIELDS)
        if new:
            w.writeheader()
        w.writerow({"time": time.strftime("%Y-%m-%d %H:%M:%S"), **row})
