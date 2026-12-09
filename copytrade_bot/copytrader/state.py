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
                },
                indent=2,
            )
        )
        tmp.replace(self.path)

    @property
    def invested_sol(self) -> float:
        return sum(p.cost_sol for p in self.positions.values())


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
