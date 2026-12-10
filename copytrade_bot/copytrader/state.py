"""Trvalý stav bota (otevřené pozice, poslední viděné transakce) a log obchodů."""
from __future__ import annotations

import csv
import json
import logging
import os
import time
import uuid
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

log = logging.getLogger("copytrader")


class StateCorrupt(Exception):
    """state.json nejde přečíst (poškozený nebo nečekaný tvar)."""


def _known(cls, data: dict, what: str, unknown: set[str]) -> dict:
    """Jen položky, které dataclass zná. Neznámé (novější verze bota, návrat ke starší)
    se zapíšou do `unknown` a ignorují – jinak by Position(**p) start shodil."""
    if not isinstance(data, dict):
        raise StateCorrupt(f"{what}: čekal jsem objekt, je tam {type(data).__name__}")
    names = {f.name for f in fields(cls)}
    unknown.update(f"{what}.{k}" for k in data if k not in names)
    return {k: v for k, v in data.items() if k in names}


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
    # Trader prodal část, ale náš prodej stejného podílu selhal (např. papír: cena za
    # paper_fill_delay_sec utekla víc než skluz): tento podíl pozice prodá check_exits (reason retry).
    retry_sell_fraction: float = 0.0
    exit_failures: int = 0  # neúspěšné pokusy o prodej za sebou
    next_exit_try: float = 0.0  # dřív se o prodej nepokoušet (prodleva po chybách)
    unsellable_since: float | None = None  # od kdy Jupiter token neprodá
    trader_sold_at: float | None = None  # kdy trader z pozice poprvé prodal
    dump_check_pending: bool = False  # „rychlý prodej“ se vyhodnotí, až se náš prodej zaúčtuje
    pending_trader_sig: str = ""  # prodej tradera, kvůli kterému běží nepotvrzený prodej
    trader_sell_sigs: list[str] = field(default_factory=list)  # už zpracované prodeje tradera (po restartu ne znovu)
    # Kolik tokenu trader podle posledního viděného obchodu drží (pro kontrolu zůstatku tradera).
    trader_token_raw: int | None = None
    # Zůstatek tradera, podle kterého kontrola zůstatku už prodala: jeho prodeje, které dorazí
    # později a skončí na stejném nebo vyšším zůstatku, jsou už zpracované (neprodat dvakrát).
    reconciled_balance: int | None = None
    # Kdy kontrola zůstatku naposledy prodala: obchody tradera z doby před ní už zůstatek
    # obsahuje (jen se později objevily v historii) – neprodávat je ani neměnit podle nich základ.
    reconciled_at: float | None = None
    # Prodej po kontrole zůstatku (část pozice) selhal u tohoto zůstatku tradera: další kontrola
    # ho zopakuje, ale znovu nehlásí ani nepočítá jako zmeškaný odchod.
    reconcile_retry_balance: int | None = None
    # Deník obchodů (trades.csv): id spojuje nákup s prodeji téže pozice, i když se stejný token
    # později koupí znovu. Pozice ze starší verze bota dostanou při načtení nové id.
    position_id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    trader_price_sol: float | None = None  # za kolik SOL/token koupil trader (vstup, se kterým se srovnává)
    detect_delay_s: float | None = None  # za kolik s po obchodu tradera (blockTime) ho bot zpracoval
    initial_cost_sol: float | None = None  # kolik stál nákup (cost_sol se po částečných prodejích snižuje)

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
    halted: str | None = None  # nákupy zastavené (příkaz halt / pojistka), prodeje běží dál
    last_alive: float | None = None  # kdy bot naposledy prokazatelně běžel (výpadky v outages.csv)
    clean_shutdown: bool = False  # bot skončil řádně (stop/Ctrl+C) – výpadek po něm je restart, ne pád
    duplicates: int = 0  # kolikrát bot koupil podruhé na stejný obchod tradera
    # Podpisy nákupů tradera u pozic uzavřených za posledních 24 h (podpis -> kdy) – pro odhalení
    # dvojitého nákupu na stejný signál.
    recent_entry_sigs: dict[str, float] = field(default_factory=dict)
    # Tradeři se zahlcenou peněženkou (jméno -> {"since": kdy, "rate": podpisů/min}): nákupy od
    # nich nekopírujeme a jejich transakce nestahujeme, dokud zahlcení neskončí.
    flooded_traders: dict[str, dict] = field(default_factory=dict)
    # Kdy trader celý token prodal ("trader:mint" -> čas) – jeho návrat do trader_reentry_block_min
    # se nekopíruje.
    trader_exits: dict[str, float] = field(default_factory=dict)
    # Neukládá se: state.json byl poškozený a načetla se záloha – bot to po startu jednou oznámí.
    recovery_note: str = field(default="", compare=False)
    _rotate_backup: bool = field(default=True, repr=False, compare=False)

    @property
    def backup_path(self) -> Path:
        return self.path.with_name(self.path.name + ".bak")

    @classmethod
    def load(cls, state_dir: str | Path, paper_start_sol: float) -> "State":
        """Načte state.json. Když je poškozený (nebo chybí a záloha ne), vezme state.json.bak
        a zapíše to do recovery_note. Když nejde ani záloha, bot nespustí: s prázdným stavem
        by zapomněl otevřené pozice a nepotvrzené transakce."""
        path = Path(state_dir) / "state.json"
        backup = path.with_name(path.name + ".bak")
        if not path.exists() and not backup.exists():
            return cls(path=path, paper_sol_balance=paper_start_sol)
        problem = "state.json chybí"
        if path.exists():
            try:
                return cls._parse(path, path.read_text(), paper_start_sol)
            except (OSError, ValueError, TypeError, AttributeError, StateCorrupt) as exc:
                problem = f"state.json je poškozený ({str(exc)[:200]})"
                log.error("%s", problem)
        if not backup.exists():
            raise SystemExit(
                f"{problem} a záloha {backup} neexistuje. Bot nespouštím – s prázdným stavem by zapomněl "
                "otevřené pozice a nepotvrzené transakce. Oprav soubor ručně, nebo ho přejmenuj "
                "(pak bot začne od nuly – otevřené pozice zkontroluj a prodej v peněžence)."
            )
        try:
            state = cls._parse(path, backup.read_text(), paper_start_sol)
        except (OSError, ValueError, TypeError, AttributeError, StateCorrupt) as exc:
            raise SystemExit(
                f"{problem} a záloha {backup.name} taky nejde přečíst ({str(exc)[:200]}). Bot nespouštím – "
                "s prázdným stavem by zapomněl otevřené pozice a nepotvrzené transakce. Oprav jeden ze "
                "souborů ručně, nebo oba přejmenuj (pak bot začne od nuly – otevřené pozice zkontroluj "
                "a prodej v peněžence)."
            ) from exc
        state._rotate_backup = False  # poškozený soubor nesmí přepsat dobrou zálohu
        state.recovery_note = (f"⚠️ {problem}, načetl jsem zálohu {backup.name}. Poslední změna před "
                               "výpadkem může chybět – zkontroluj pozice (python -m copytrader status) a peněženku.")
        log.warning("%s", state.recovery_note)
        return state

    @classmethod
    def _parse(cls, path: Path, text: str, paper_start_sol: float) -> "State":
        raw = json.loads(text)
        if not isinstance(raw, dict):
            raise StateCorrupt("čekal jsem objekt")
        unknown: set[str] = set()
        positions = {m: Position(**_known(Position, p, "positions", unknown))
                     for m, p in (raw.get("positions") or {}).items()}
        stats = {n: TraderScore(**_known(TraderScore, s, "trader_stats", unknown))
                 for n, s in (raw.get("trader_stats") or {}).items()}
        if unknown:
            log.warning("state.json: neznámé položky ignoruji (jiná verze bota?): %s", ", ".join(sorted(unknown)))
        halted = raw.get("halted")
        return cls(
            path=path,
            last_signatures=raw.get("last_signatures", {}),
            positions=positions,
            paper_sol_balance=raw.get("paper_sol_balance", paper_start_sol),
            realized_pnl_sol=raw.get("realized_pnl_sol", 0.0),
            daily_pnl_sol=raw.get("daily_pnl_sol", {}),
            trader_stats=stats,
            paused_traders=raw.get("paused_traders", {}),
            daily_limit_notified=raw.get("daily_limit_notified", ""),
            closed_mints=raw.get("closed_mints", {}),
            pending_buys=raw.get("pending_buys", {}),
            start_equity=raw.get("start_equity"),
            drawdown_notified=raw.get("drawdown_notified", False),
            applied_requests=raw.get("applied_requests", []),
            halted=str(halted) if halted else None,
            last_alive=raw.get("last_alive"),
            clean_shutdown=bool(raw.get("clean_shutdown", False)),
            duplicates=int(raw.get("duplicates", 0) or 0),
            recent_entry_sigs=raw.get("recent_entry_sigs") or {},
            flooded_traders=raw.get("flooded_traders") or {},
            trader_exits=raw.get("trader_exits") or {},
        )

    def save(self) -> None:
        """Zápis přes dočasný soubor (nikdy napůl zapsaný state.json); předchozí verze
        zůstane jako state.json.bak pro případ, že by se poslední zápis poškodil."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        data = json.dumps(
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
                "halted": self.halted,
                "last_alive": self.last_alive,
                "clean_shutdown": self.clean_shutdown,
                "duplicates": self.duplicates,
                "recent_entry_sigs": self.recent_entry_sigs,
                "flooded_traders": self.flooded_traders,
                "trader_exits": self.trader_exits,
            },
            indent=2,
        )
        with open(tmp, "w") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())  # po výpadku proudu nesmí zůstat prázdný soubor
        if self._rotate_backup and self.path.exists():
            os.replace(self.path, self.backup_path)
        os.replace(tmp, self.path)
        self._rotate_backup = True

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
    missed_exits: int = 0  # kolikrát trader z naší pozice odešel a bot jeho prodej nezachytil (kontrola zůstatku)

    def note_exit(self, quick_dump: bool) -> int:
        """Zapíše, jak trader z kopírované pozice poprvé prodal; vrátí počet rychlých z posledních 10."""
        self.quick_dumps += quick_dump
        self.recent_exits = (self.recent_exits + [quick_dump])[-10:]
        return sum(self.recent_exits)

    @property
    def winrate(self) -> float | None:
        return self.wins / self.closed if self.closed else None


def acquire_lock(state_dir: str | Path):
    """Zámek proti dvěma běžícím botům nad stejným stavem (přepisovali by si pozice,
    naživo by kupovali dvakrát). Vrací otevřený soubor – musí zůstat otevřený, dokud bot
    běží; po skončení procesu (i pádu) ho systém uvolní sám. Bez fcntl (Windows) None."""
    try:
        import fcntl
    except ImportError:
        log.warning("Zámek proti dvojímu spuštění tu nejde (chybí fcntl) – nespouštěj bota dvakrát")
        return None
    path = Path(state_dir) / "bot.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    f = open(path, "a+")
    try:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.seek(0)
        other = f.read().strip()
        f.close()
        raise SystemExit(
            f"Bot už běží{f' (PID {other})' if other else ''} – {path} je zamčený. Dva boty nad stejným "
            "stavem by si přepisovaly pozice a naživo kupovaly dvakrát. Zastav ten první "
            "(Ctrl+C, na serveru systemctl stop copytrader), nebo použij jiný state_dir."
        )
    f.seek(0)
    f.truncate()
    f.write(str(os.getpid()))
    f.flush()
    return f


TRADE_FIELDS = [
    "time", "mode", "side", "trader", "mint", "sol", "tokens", "pnl_sol",
    "price_source", "our_signature", "trader_signature", "note",
    # od verze deníku 2 (starý trades.csv se přesune do trades_v1.csv):
    "position_id", "reason", "trader_price_sol", "our_price_sol", "premium_pct",
    "quoted_out", "filled_out", "slippage_pct", "detect_delay_s", "fill_delay_s",
    "sol_usd", "fee_sol", "trader_exit_price_sol", "exit_gap_pct",
]

# Proč obchod proběhl (sloupec reason).
TRADE_REASONS = (
    "copy",          # kopie nákupu / celého prodeje tradera
    "partial_copy",  # kopie částečného prodeje tradera
    "outflow",       # trader tokeny poslal pryč bez prodeje (převod, výměna) – prodán stejný podíl
    "missed_exit",   # kontrola zůstatku: trader drží méně, prodej jsme nezachytili
    "retry",         # opakovaný prodej po traderovi, předchozí pokus selhal
    "take_profit", "stop_loss", "max_hold",
    "write_off",     # neprodejný token odepsán jako ztráta
    "pending_late",  # transakce potvrzená až dodatečně (live)
    "failed_swap",   # swap selhal (papír: cena za paper_fill_delay_sec utekla víc než skluz) – jen poplatek
)


def migrate_trades(state_dir: str | Path) -> Path | None:
    """trades.csv se starou hlavičkou přesune do trades_v1.csv (žádný řádek se neztratí, nic
    se nepřepíše – když trades_v1.csv už je, vezme trades_v1_2.csv atd.). Vrací nový název
    starého souboru, nebo None, když přesun nebyl potřeba."""
    path = Path(state_dir) / "trades.csv"
    try:
        with path.open(newline="") as f:
            header = next(csv.reader(f), None)
    except FileNotFoundError:
        return None
    except (OSError, csv.Error, UnicodeDecodeError) as exc:
        log.warning("trades.csv nejde přečíst (%s) – nechávám ho, jak je", exc)
        return None
    if not header or header == TRADE_FIELDS:
        return None
    target, n = path.with_name("trades_v1.csv"), 2
    while target.exists():
        target, n = path.with_name(f"trades_v1_{n}.csv"), n + 1
    try:
        os.replace(path, target)
    except OSError as exc:
        log.warning("trades.csv má starý formát, ale nejde přesunout (%s)", exc)
        return None
    log.warning("trades.csv má starý formát – přesunut do %s", target.name)
    return target


def log_trade(state_dir: str | Path, row: dict) -> None:
    path = Path(state_dir) / "trades.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    migrate_trades(state_dir)
    new = not path.exists() or path.stat().st_size == 0
    with path.open("a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=TRADE_FIELDS)
        if new:
            w.writeheader()
        w.writerow({"time": time.strftime("%Y-%m-%d %H:%M:%S"), **row})
