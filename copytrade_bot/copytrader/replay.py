"""Historický replay: kolik z výnosu tradera by udržela kopie se zpožděním.

Pro každý uzavřený obchod tradera (první nákup → jeho prodeje) se z cizích swapů ve
stejném poolu zjistí, za kolik se dalo koupit d sekund po jeho nákupu a prodat d sekund
po každém jeho prodeji. Kopie dělá to co bot: koupí jen jednou (první nákup tradera, který
bot pustí), prodává stejné podíly jako on a platí pevný poplatek za transakce.

- Pravidla bota pro nákup:
  - min_trader_buy_sol pro každý nákup zvlášť, jen u nákupů za SOL (bot nákupy za USDC
    přepočítá aktuální cenou SOL, replay je nefiltruje);
  - copy_first_buy_only: dokup (trader token už držel) se nekopíruje, takže při malém prvním
    nákupu se obchod nekopíruje vůbec (s false se zkopíruje první větší dokup);
  - trader_reentry_block_min: návrat tradera do tokenu, který předtím celý prodal, se nekopíruje;
  - rebuy_cooldown_min: nákup tokenu, který kopie prodala před méně než rebuy_cooldown_min, se
    nekopíruje (konec kopie = poslední prodej tradera v tom obchodu).

- Pool: token účet, ze kterého v jeho nákupu odešly tokeny (vault poolu / bonding curve).
  Pro prodej se bere vault z transakce prodeje – token mezitím mohl přejít z pump.fun
  křivky do PumpSwap/Raydium.
- Cena kopie = medián prvních 3 cizích swapů stejného směru (nákup / prodej) v okně
  <čas + d, čas + d + 30 s>. Starší ceny se nepoužijí – obchod je pak „nedostupné“.
- Hledání v historii vaultu začíná u bloku těsně za oknem (getBlock), ne u nejnovější
  transakce – u rušného poolu by se jinak listovalo tisíci stránek. Když RPC getBlock
  nebo cizí podpis v `before` nezvládne, listuje se od nejnovější, nejvýš --max-pages.
- Výnos tradera se počítá taky jen z nákupu, který kopie zkopírovala (a z prodejů po něm),
  aby se srovnávalo srovnatelné. Dokupy tradera kopie nedělá (bot je přeskočí).
- Ceny v USDC se přepočítají na SOL kurzem z jeho transakce (USDC→SOL→token cesta);
  když v ní není, aktuálním kurzem (výpis na to upozorní).

Je to odhad z cizích obchodů: multi-hop cesty agregátorů, poplatky botů a rent za nový
token účet cenu trochu zkreslí, medián 3 swapů to tlumí. Obchody, které trader ještě
drží, se nepočítají. Take profit a stop loss bota se nesimulují.
"""
from __future__ import annotations

import hashlib
import json
import os
import random
import statistics
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .parser import USDC_MINT, WSOL_MINT, SwapSignal, parse_swap
from .riskstats import RoundTrip, risk_profile
from .rpc import RpcError

PAGE = 1000  # maximum getSignaturesForAddress
STALE_SEC = 30  # cena starší než d + 30 s už neplatí
SAMPLES = 3  # medián z tolika cizích swapů
MAX_FETCH = 8  # nejvýš tolik transakcí stáhnout na jedno okno
SLOT_SEC = 0.4  # průměrná délka slotu
MIN_SAMPLE_SOL = 0.05  # menší cizí swapy zkreslí rent / poplatky botů
PUMP_OFFSETS = (5, 15, 30)  # „dav“: cena tolik s po jeho nákupu
BOOTSTRAP = 10_000
MIN_TRADES = 30
KEEP_RULE_PCT = 50.0  # BUSINESS_REVIEW.md §7.1: kopie udrží pod polovinu = skončit

PUBLIC_RPC_HINTS = ("publicnode.com", "api.mainnet-beta.solana.com")
HELIUS_NOTE = ("Na replay potřebuješ Helius (zdarma, https://www.helius.dev) – veřejné RPC drží jen "
               "~1,5 dne historie, na 30 dní je potřeba Helius URL v .env jako RPC_URL.")

OK, PREMIUM, UNAVAILABLE = "ok", "premie", "nedostupné"


def is_public_rpc(url: str) -> bool:
    return any(h in (url or "").lower() for h in PUBLIC_RPC_HINTS)


# --- čistá matematika --------------------------------------------------------------------


def mirrored_return_pct(entry: float, exits: list[tuple[float, float]]) -> float:
    """Výnos v % z jednoho nákupu za cenu `entry`, prodávaného po částech jako trader.

    exits = [(podíl jeho pozice prodaný v tu chvíli 0–1, cena)]; poslední prodej zavírá zbytek."""
    rem, value = 1.0, 0.0
    for i, (frac, price) in enumerate(exits):
        q = rem if i == len(exits) - 1 else rem * min(max(frac, 0.0), 1.0)
        value += q * price
        rem -= q
    return (value / entry - 1) * 100


def bootstrap_ci(values: list[float], n: int = BOOTSTRAP, seed: int = 42,
                 level: float = 0.95) -> tuple[float, float] | None:
    """95% interval spolehlivosti průměru (bootstrap, deterministický – vždy stejný výsledek)."""
    if len(values) < 2:
        return None
    rng = random.Random(seed)
    k = len(values)
    means = sorted(sum(rng.choices(values, k=k)) / k for _ in range(n))
    lo = means[int((1 - level) / 2 * n)]
    hi = means[min(n - 1, int((1 + level) / 2 * n))]
    return lo, hi


def ticket_sol(cfg, bankroll: float) -> float:
    """Velikost nákupu jako v botovi (buy_size bez limitů expozice)."""
    if cfg.position_pct <= 0:
        return cfg.buy_amount_sol
    return min(bankroll * cfg.position_pct / 100, cfg.buy_amount_sol)


def cost_pct(cfg, ticket: float, transactions: int) -> float:
    """Pevné náklady kopie (poplatky sítě) v % nákupu. Poplatky poolu jsou už v cenách."""
    return transactions * cfg.paper_tx_cost_sol / ticket * 100 if ticket > 0 else 0.0


# --- čtení transakcí -----------------------------------------------------------------------


def _keys(tx: dict) -> list[str]:
    keys = [k["pubkey"] if isinstance(k, dict) else k for k in tx["transaction"]["message"]["accountKeys"]]
    loaded = (tx.get("meta") or {}).get("loadedAddresses") or {}
    extra = list(loaded.get("writable") or []) + list(loaded.get("readonly") or [])
    # jsonParsed už načtené adresy v accountKeys má; jinak je doplníme v pořadí indexů
    return keys if any(isinstance(k, dict) and k.get("source") == "lookupTable"
                       for k in tx["transaction"]["message"]["accountKeys"]) else keys + extra


def fee_payer(tx: dict) -> str | None:
    keys = _keys(tx)
    return keys[0] if keys else None


def _mint_balances(tx: dict, mint: str) -> dict[int, tuple[int, int, str | None]]:
    """accountIndex -> (před, po, vlastník) pro token účty daného mintu."""
    meta = tx.get("meta") or {}
    out: dict[int, list] = {}
    for which, entries in ((0, meta.get("preTokenBalances")), (1, meta.get("postTokenBalances"))):
        for e in entries or []:
            if e.get("mint") != mint:
                continue
            row = out.setdefault(e["accountIndex"], [0, 0, e.get("owner")])
            row[which] = int(e["uiTokenAmount"]["amount"])
            row[2] = row[2] or e.get("owner")
    return {i: (a, b, o) for i, (a, b, o) in out.items()}


def pool_vault(tx: dict, wallet: str, mint: str, side: str) -> tuple[str, str | None] | None:
    """(adresa, vlastník) token účtu poolu, se kterým trader obchodoval: při nákupu z něj
    tokeny odešly, při prodeji do něj přišly. Bere se největší změna mimo jeho peněženku."""
    best, best_delta = None, 0
    for idx, (pre, post, owner) in _mint_balances(tx, mint).items():
        if owner == wallet:
            continue
        delta = (pre - post) if side == "buy" else (post - pre)
        if delta > best_delta:
            best, best_delta = (idx, owner), delta
    if best is None:
        return None
    keys = _keys(tx)
    if best[0] >= len(keys):
        return None
    return keys[best[0]], best[1]


def tx_sol_usd(tx: dict, wallet: str) -> float | None:
    """Kurz SOL/USD v čase transakce z cesty USDC↔SOL↔token (pool USDC/SOL v ní).

    Počítají se jen účty mimo peněženku tradera: kolik USDC prošlo poolem vs. kolik WSOL."""
    sums = {USDC_MINT: [0, 0], WSOL_MINT: [0, 0]}  # [přibylo, ubylo] v surových jednotkách
    dec = {USDC_MINT: 6, WSOL_MINT: 9}
    for mint in sums:
        for _, (pre, post, owner) in _mint_balances(tx, mint).items():
            if owner == wallet:
                continue
            if post > pre:
                sums[mint][0] += post - pre
            else:
                sums[mint][1] += pre - post
    usdc = max(sums[USDC_MINT]) / 10 ** dec[USDC_MINT]
    sol = max(sums[WSOL_MINT]) / 10 ** dec[WSOL_MINT]
    if usdc <= 0 or sol <= 0:
        return None
    rate = usdc / sol
    return rate if 5 <= rate <= 5000 else None  # nesmysl = cesta je jiná, kurz nepoužít


class Rate:
    """Kurz SOL/USD pro jeden obchod: z transakce, jinak aktuální (líně, jen když je potřeba)."""

    def __init__(self, tx_rate: float | None, current: Callable[[], float | None]):
        self.tx_rate = tx_rate
        self.current = current
        self.used_current = False

    def get(self) -> float | None:
        if self.tx_rate:
            return self.tx_rate
        rate = self.current()
        if rate:
            self.used_current = True
        return rate


def sol_value(s: SwapSignal, rate: Rate) -> float | None:
    if s.quote == "SOL":
        return s.quote_amount
    r = rate.get()
    return s.quote_amount / r if r else None


def sol_price(s: SwapSignal, rate: Rate) -> float | None:
    """Cena za 1 celý token v SOL."""
    v = sol_value(s, rate)
    return v / s.token_amount if v is not None and s.token_amount_raw > 0 else None


def market_price(tx: dict, sig: str, mint: str, side: str, exclude: str, vault_owner: str | None,
                 rate: Rate) -> float | None:
    """Cena cizího swapu v SOL za token, když jde o swap daného směru, jinak None.

    Kdo swapoval: vlastník token účtu, kterému se změnil zůstatek nejvíc (mimo pool). Fee
    payer to být nemusí (FOMO a další aplikace platí poplatky za uživatele)."""
    if (tx.get("meta") or {}).get("err") is not None:
        return None
    changes = sorted(((abs(post - pre), owner) for pre, post, owner in _mint_balances(tx, mint).values()
                      if owner and owner != vault_owner and post != pre), reverse=True)
    candidates = [o for _, o in changes]
    payer = fee_payer(tx)
    if payer and payer not in candidates:
        candidates.append(payer)
    for who in candidates[:3]:
        if who == exclude:
            return None  # obchod samotného tradera
        s = parse_swap(tx, who, sig)
        if not s or s.mint != mint:
            continue
        if s.side != side:
            return None
        value = sol_value(s, rate)
        if value is None or value < MIN_SAMPLE_SOL:
            return None
        return sol_price(s, rate)
    return None


# --- RPC s cache ------------------------------------------------------------------------


def _slim(tx: dict) -> dict:
    """Pro cache stačí zůstatky a klíče – logy a instrukce zabírají většinu místa."""
    meta = {k: v for k, v in (tx.get("meta") or {}).items() if k not in ("logMessages", "innerInstructions")}
    msg = tx.get("transaction", {}).get("message", {})
    return {
        "slot": tx.get("slot"),
        "blockTime": tx.get("blockTime"),
        "meta": meta,
        "transaction": {"signatures": tx.get("transaction", {}).get("signatures", []),
                        "message": {"accountKeys": msg.get("accountKeys", [])}},
    }


class CachedRpc:
    """Obal RPC pro replay: transakce, bloky a uzavřená okna podpisů se ukládají na disk
    (state/replay_cache) – jsou neměnné, další běh je nestahuje znovu."""

    def __init__(self, rpc, cache_dir: str | Path | None, page_size: int = PAGE):
        self.rpc = rpc
        self.page_size = page_size
        self.dir: Path | None = None
        self.block_ok = True  # getBlock / cizí podpis v `before` funguje
        self.calls = 0
        if cache_dir is not None:
            try:
                Path(cache_dir).mkdir(parents=True, exist_ok=True)
                self.dir = Path(cache_dir)
            except OSError:
                self.dir = None  # bez cache to jde taky, jen pomaleji

    def _load(self, key: str):
        if self.dir is None:
            return None
        try:
            return json.loads((self.dir / f"{key}.json").read_text())
        except (OSError, ValueError):
            return None

    def _store(self, key: str, value) -> None:
        if self.dir is None:
            return
        try:
            tmp = self.dir / f".{key}.tmp"
            tmp.write_text(json.dumps(value))
            os.replace(tmp, self.dir / f"{key}.json")
        except OSError:
            pass

    def get_transaction(self, signature: str, attempts: int = 5) -> dict | None:
        cached = self._load(signature)
        if cached is not None:
            return cached
        self.calls += 1
        tx = self.rpc.get_transaction(signature, attempts=attempts)
        if tx:
            tx = _slim(tx)
            self._store(signature, tx)
        return tx

    def signatures_for_address(self, address: str, limit: int = 20, until: str | None = None,
                               before: str | None = None) -> list[dict]:
        # okno ohraničené z obou stran se už nezmění – jde do cache
        key = None
        if until and before:
            key = "sigs-" + hashlib.sha1(f"{address}|{before}|{until}|{limit}".encode()).hexdigest()
            cached = self._load(key)
            if cached is not None:
                return cached
        self.calls += 1
        page = self.rpc.signatures_for_address(address, limit=limit, until=until, before=before) or []
        if key:
            self._store(key, page)
        return page

    def block_anchor(self, slot: int) -> dict | None:
        """{"t": čas bloku, "sig": poslední podpis v bloku}, None = slot přeskočený / není."""
        key = f"block-{slot}"
        cached = self._load(key)
        if cached is not None:
            return cached
        self.calls += 1
        try:
            res = self.rpc.call("getBlock", [slot, {"encoding": "json", "transactionDetails": "signatures",
                                                    "rewards": False, "maxSupportedTransactionVersion": 0,
                                                    "commitment": "confirmed"}], retries=1)
        except RpcError as exc:
            if exc.unsupported:
                self.block_ok = False
            return None
        if not res:
            return None
        sigs = res.get("signatures") or []
        out = {"t": res.get("blockTime"), "sig": sigs[-1] if sigs else None}
        self._store(key, out)
        return out

    def anchor_after(self, slot: int | None, slot_time: int, end_time: int) -> str | None:
        """Podpis z bloku, který je časově až za `end_time` – start listování historie poolu."""
        if not self.block_ok or not slot:
            return None
        n = max(1, int((end_time - slot_time) / SLOT_SEC)) + 10
        for _ in range(6):
            b = self.block_anchor(slot + n)
            if not self.block_ok:
                return None
            if b is None or not b.get("sig"):
                n += 1
                continue
            if b.get("t") is not None and b["t"] < end_time:
                n += int((end_time - b["t"]) / SLOT_SEC) + 5
                continue
            return b["sig"]
        return None

    def _page(self, address: str, before: str | None, until: str, max_pages: int) -> list[dict] | None:
        items: list[dict] = []
        for _ in range(max_pages):
            page = self.signatures_for_address(address, limit=self.page_size, until=until, before=before)
            items.extend(page)
            if len(page) < self.page_size:
                return items
            before = page[-1]["signature"]
        return None  # začátek okna jsme v limitu stránek nenašli

    def window(self, address: str, start_sig: str, slot: int | None, start_time: int, end_time: int,
               max_pages: int) -> list[dict] | None:
        """Úspěšné transakce adresy s časem v <start_time, end_time>, od nejstarší.
        None = nejde zjistit (moc rušný pool bez getBlock)."""
        anchor = self.anchor_after(slot, start_time, end_time)
        items = None
        if anchor:
            try:
                items = self._page(address, anchor, start_sig, max_pages)
            except RpcError:
                items = None
            if not items:  # RPC cizí podpis v `before` nevzalo (nebo ignorovalo) – listovat od nejnovější
                items = None
        if items is None:
            items = self._page(address, None, start_sig, max_pages)
        if items is None:
            return None
        return [i for i in reversed(items)
                if i.get("err") is None and i.get("blockTime") is not None
                and start_time <= i["blockTime"] <= end_time]


def side_price(crpc: CachedRpc, items: list[dict], target: int, side: str, mint: str, exclude: str,
               vault_owner: str | None, rate: Rate) -> float | None:
    """Medián prvních SAMPLES cizích swapů daného směru s časem v <target, target + 30 s>."""
    prices: list[float] = []
    fetched = 0
    for it in items:
        bt = it["blockTime"]
        if bt < target:
            continue
        if bt > target + STALE_SEC or fetched >= MAX_FETCH:
            break
        tx = crpc.get_transaction(it["signature"], attempts=2)
        fetched += 1
        if not tx:
            continue
        p = market_price(tx, it["signature"], mint, side, exclude, vault_owner, rate)
        if p:
            prices.append(p)
            if len(prices) >= SAMPLES:
                break
    return statistics.median(prices) if prices else None


# --- replay obchodu -----------------------------------------------------------------------


@dataclass
class CopyResult:
    status: str  # OK / PREMIUM / UNAVAILABLE
    return_pct: float | None = None
    premium_pct: float | None = None


@dataclass
class TripReplay:
    mint: str
    buy_sig: str
    trader_pct: float | None  # výnos tradera z kopírovaného nákupu (v SOL)
    pump: dict[int, float | None] = field(default_factory=dict)  # cena +k s po jeho nákupu vs. jeho cena, %
    copies: dict[int, CopyResult] = field(default_factory=dict)
    sells: int = 0
    used_current_rate: bool = False
    error: str | None = None


def copy_entry(trip: RoundTrip, cfg, last_close: int | None,
               last_exit: int | None = None) -> tuple[SwapSignal | None, str | None]:
    """Nákup tradera, který by bot zkopíroval (jako bot.on_buy u každého nákupu zvlášť).

    Vrací (nákup, None), nebo (None, důvod): "small" = nákupy pod min_trader_buy_sol, "addon" =
    zbyly jen dokupy (copy_first_buy_only), "reentry" = návrat tradera do trader_reentry_block_min
    po jeho prodeji celé pozice (last_exit), "cooldown" = token kopie prodala před méně než
    rebuy_cooldown_min (last_close)."""
    cooldown = cfg.rebuy_cooldown_min * 60 if cfg.rebuy_cooldown_min > 0 else 0
    block = cfg.trader_reentry_block_min * 60 if cfg.trader_reentry_block_min > 0 else 0
    why = "small"
    for s in trip.signals:
        if s.side != "buy":
            continue
        if s.sol_amount is not None and s.sol_amount < cfg.min_trader_buy_sol:
            continue
        if (cfg.copy_first_buy_only
                and s.trader_pre_raw > s.token_amount_raw * cfg.first_buy_pre_tolerance_pct / 100):
            why = "addon" if why == "small" else why
            continue
        if block and last_exit is not None and (s.block_time or 0) - last_exit < block:
            why = "reentry"
            continue
        if cooldown and last_close is not None and (s.block_time or 0) - last_close < cooldown:
            why = "cooldown"
            continue
        return s, None
    return None, why


def exits_after(trip: RoundTrip, buy: SwapSignal) -> list[SwapSignal]:
    """Prodeje tradera po daném nákupu – dřívější prodeje kopie nemá z čeho kopírovat."""
    idx = next((i for i, s in enumerate(trip.signals) if s is buy), -1)
    return [s for s in trip.signals[idx + 1:] if s.side == "sell"]


def replay_trip(crpc: CachedRpc, trip: RoundTrip, wallet: str, delays: list[int], cfg, ticket: float,
                max_pages: int, current_rate: Callable[[], float | None],
                entry: SwapSignal | None = None) -> TripReplay:
    buy = entry or trip.first_buy
    exits = exits_after(trip, buy) if buy else []
    out = TripReplay(trip.mint, buy.signature if buy else "", None, sells=len(exits))

    def unavailable(reason: str) -> TripReplay:
        out.copies = {d: CopyResult(UNAVAILABLE) for d in delays}
        out.error = out.error or reason
        return out

    if not buy or not exits or not buy.block_time:
        return unavailable("chybí nákup nebo prodej")
    buy_tx = crpc.get_transaction(buy.signature)
    if not buy_tx:
        return unavailable("transakce nákupu není k dispozici")
    rate_b = Rate(tx_sol_usd(buy_tx, wallet), current_rate)
    trader_entry = sol_price(buy, rate_b)

    trader_exits: list[tuple[float, float]] = []
    exit_info = []  # (signál, transakce, kurz)
    for i, s in enumerate(exits):
        stx = crpc.get_transaction(s.signature)
        rate_s = Rate(tx_sol_usd(stx, wallet) if stx else None, lambda: rate_b.get())
        price = sol_price(s, rate_s)
        if price is None or stx is None or not s.block_time:
            out.used_current_rate = rate_b.used_current
            return unavailable("chybí cena prodeje tradera")
        frac = 1.0 if i == len(exits) - 1 else s.sell_fraction
        trader_exits.append((frac, price))
        exit_info.append((s, stx, rate_s))
    if not trader_entry:
        return unavailable("chybí cena nákupu tradera")
    out.trader_pct = mirrored_return_pct(trader_entry, trader_exits)

    vault = pool_vault(buy_tx, wallet, trip.mint, "buy")
    if not vault:
        return unavailable("pool nákupu nenalezen")
    horizon = max(max(delays), max(PUMP_OFFSETS)) + STALE_SEC
    t0 = buy.block_time
    items = crpc.window(vault[0], buy.signature, buy_tx.get("slot"), t0, t0 + horizon, max_pages)
    if items is None:
        return unavailable("historie poolu je moc dlouhá (zvyš --max-pages)")
    for k in PUMP_OFFSETS:
        p = side_price(crpc, items, t0 + k, "buy", trip.mint, wallet, vault[1], rate_b)
        out.pump[k] = (p / trader_entry - 1) * 100 if p else None

    entries: dict[int, float | None] = {}
    for d in delays:
        entries[d] = side_price(crpc, items, t0 + d, "buy", trip.mint, wallet, vault[1], rate_b)
    for d in delays:
        e = entries[d]
        if e is None:
            out.copies[d] = CopyResult(UNAVAILABLE)
            continue
        premium = (e / trader_entry - 1) * 100
        if premium > cfg.max_entry_premium_pct:
            out.copies[d] = CopyResult(PREMIUM, premium_pct=premium)
    pending = [d for d in delays if d not in out.copies]
    if pending:
        exit_prices: dict[int, list[tuple[float, float]]] = {d: [] for d in pending}
        for (s, stx, rate_s), (frac, _) in zip(exit_info, trader_exits):
            alive = [d for d in pending if exit_prices[d] is not None]
            if not alive:
                break  # žádné zpoždění už nemá všechny ceny – další prodeje nestahovat
            v = pool_vault(stx, wallet, trip.mint, "sell")  # po migraci je pool jiný než při nákupu
            win = crpc.window(v[0], s.signature, stx.get("slot"), s.block_time,
                              s.block_time + max(alive) + STALE_SEC, max_pages) if v else None
            for d in alive:
                p = side_price(crpc, win, s.block_time + d, "sell", trip.mint, wallet, v[1], rate_s) \
                    if win is not None else None
                if p is None:
                    exit_prices[d] = None
                else:
                    exit_prices[d].append((frac, p))
        fixed = cost_pct(cfg, ticket, 1 + len(exits))
        for d in pending:
            if exit_prices[d] is None:
                out.copies[d] = CopyResult(UNAVAILABLE)
                continue
            premium = (entries[d] / trader_entry - 1) * 100
            ret = mirrored_return_pct(entries[d], exit_prices[d]) - fixed
            out.copies[d] = CopyResult(OK, ret, premium)
    out.used_current_rate = rate_b.used_current or any(r.used_current for _, _, r in exit_info)
    return out


# --- souhrn -----------------------------------------------------------------------------


@dataclass
class DelayStats:
    delay: int
    n: int
    trader_mean: float | None
    copy_mean: float | None
    copy_median: float | None
    ci: tuple[float, float] | None
    kept_mean: float | None  # Ø kopie / Ø trader, %
    kept_median: float | None  # medián (kopie / trader) přes obchody, kde trader vydělal, %
    mean_without_best: float | None
    premium_skipped: int
    unavailable: int

    @property
    def kept(self) -> float | None:
        """Přísnější z obou podílů – podle něj se rozhoduje."""
        vals = [v for v in (self.kept_mean, self.kept_median) if v is not None]
        return min(vals) if vals else None


def delay_stats(trips: list[TripReplay], delay: int) -> DelayStats:
    ok = [t for t in trips if t.copies.get(delay) and t.copies[delay].status == OK and t.trader_pct is not None]
    copies = [t.copies[delay].return_pct for t in ok]
    traders = [t.trader_pct for t in ok]
    trader_mean = statistics.mean(traders) if traders else None
    copy_mean = statistics.mean(copies) if copies else None
    kept_mean = copy_mean / trader_mean * 100 if copies and trader_mean and trader_mean > 0 else None
    shares = [c / tr * 100 for c, tr in zip(copies, traders) if tr > 0]
    without_best = statistics.mean(sorted(copies)[:-1]) if len(copies) >= 2 else None
    return DelayStats(
        delay=delay,
        n=len(ok),
        trader_mean=trader_mean,
        copy_mean=copy_mean,
        copy_median=statistics.median(copies) if copies else None,
        ci=bootstrap_ci(copies),
        kept_mean=kept_mean,
        kept_median=statistics.median(shares) if shares else None,
        mean_without_best=without_best,
        premium_skipped=sum(1 for t in trips if t.copies.get(delay) and t.copies[delay].status == PREMIUM),
        unavailable=sum(1 for t in trips if t.copies.get(delay) and t.copies[delay].status == UNAVAILABLE),
    )


def verdict(st: DelayStats) -> str:
    if st.n == 0:
        return "nedá se posoudit – žádný obchod s cenami"
    if st.trader_mean is None or st.trader_mean <= 0:
        return "trader sám v těchto obchodech prodělává – nevyplatí se kopírovat"
    kept = st.kept
    if kept is None or kept < KEEP_RULE_PCT:
        return (f"kopie udrží pod {KEEP_RULE_PCT:.0f} % výnosu – nevyplatí se kopírovat "
                "(podle BUSINESS_REVIEW.md skonči, nebo zkus jiného tradera)")
    if st.ci is None or st.ci[0] <= 0:
        return (f"kopie udrží přes {KEEP_RULE_PCT:.0f} %, ale spodní hranice CI není nad nulou – "
                "zisk není prokázaný, nanejvýš papírový režim")
    return (f"kopie udrží přes {KEEP_RULE_PCT:.0f} % a CI je nad nulou – má smysl papírový režim "
            "(ještě ne live)")


@dataclass
class ReplayResult:
    delays: list[int]
    trips: list[TripReplay]
    closed: int  # uzavřených obchodů v období
    open_positions: int
    small_skipped: int  # nákupy pod min_trader_buy_sol (bot by je nekopíroval)
    ticket: float
    tx_cost_pct: float  # poplatek jedné transakce v % nákupu
    used_current_rate: bool
    errors: int
    max_premium_pct: float
    min_trader_buy_sol: float
    current_rate: float | None = None
    cooldown_skipped: int = 0  # nákup do rebuy_cooldown_min po prodeji (bot by ho nekopíroval)
    rebuy_cooldown_min: float = 0.0
    addon_skipped: int = 0  # zbyly jen dokupy tradera (copy_first_buy_only)
    reentry_skipped: int = 0  # návrat tradera do trader_reentry_block_min po jeho prodeji
    trader_reentry_block_min: float = 0.0


def replay_trader(crpc: CachedRpc, wallet: str, signals: list[SwapSignal], cfg, delays: list[int],
                  bankroll: float, max_pages: int = 20, max_trades: int = 200,
                  current_rate: Callable[[], float | None] = lambda: None,
                  progress: Callable[[int, int], None] | None = None) -> ReplayResult:
    prof = risk_profile(signals)
    trips = sorted(prof.trips, key=lambda t: t.buy_time)
    # Pravidla bota v čase: min_trader_buy_sol a copy_first_buy_only u každého nákupu,
    # trader_reentry_block_min od konce předchozího obchodu tradera v tokenu, rebuy_cooldown_min
    # od konce předchozí kopie stejného tokenu (jen té, kterou by bot opravdu udělal).
    copied: list[tuple[RoundTrip, SwapSignal]] = []
    last_close: dict[str, int] = {}
    last_exit: dict[str, int] = {}
    skipped = {"small": 0, "addon": 0, "reentry": 0, "cooldown": 0}
    for t in trips:
        entry, why = copy_entry(t, cfg, last_close.get(t.mint), last_exit.get(t.mint))
        last_exit[t.mint] = t.sell_time
        if entry is None:
            skipped[why] += 1
            continue
        copied.append((t, entry))
        last_close[t.mint] = t.sell_time
    todo = copied[-max_trades:] if max_trades > 0 else []
    ticket = ticket_sol(cfg, bankroll)
    out: list[TripReplay] = []
    errors = 0
    for i, (trip, entry) in enumerate(todo):
        try:
            r = replay_trip(crpc, trip, wallet, delays, cfg, ticket, max_pages, current_rate, entry=entry)
        except (RpcError, OSError, KeyError, TypeError, ValueError) as exc:
            errors += 1
            r = TripReplay(trip.mint, entry.signature or "", None,
                           copies={d: CopyResult(UNAVAILABLE) for d in delays}, error=str(exc))
        out.append(r)
        if progress:
            progress(i + 1, len(todo))
    return ReplayResult(
        delays=delays,
        trips=out,
        closed=len(trips),
        open_positions=prof.open_positions,
        small_skipped=skipped["small"],
        ticket=ticket,
        tx_cost_pct=cost_pct(cfg, ticket, 1),
        used_current_rate=any(t.used_current_rate for t in out),
        errors=errors,
        max_premium_pct=cfg.max_entry_premium_pct,
        min_trader_buy_sol=cfg.min_trader_buy_sol,
        cooldown_skipped=skipped["cooldown"],
        rebuy_cooldown_min=cfg.rebuy_cooldown_min,
        addon_skipped=skipped["addon"],
        reentry_skipped=skipped["reentry"],
        trader_reentry_block_min=cfg.trader_reentry_block_min,
    )


def _pct(v: float | None) -> str:
    return "?" if v is None else f"{v:+.0f} %"


def format_replay(name: str, res: ReplayResult, days: float) -> str:
    lines = [f"=== {name} – replay {days:.1f} dní, {res.closed} uzavřených obchodů ==="]
    skipped = res.small_skipped + res.addon_skipped + res.reentry_skipped + res.cooldown_skipped
    if skipped:
        why = []
        if res.small_skipped:
            why.append(f"{res.small_skipped}× trader dal pod {res.min_trader_buy_sol:g} SOL")
        if res.addon_skipped:
            why.append(f"{res.addon_skipped}× jen dokupy – kopíruje se první nákup")
        if res.reentry_skipped:
            why.append(f"{res.reentry_skipped}× návrat tradera do {res.trader_reentry_block_min:g} min "
                       "po jeho prodeji")
        if res.cooldown_skipped:
            why.append(f"{res.cooldown_skipped}× blokováno cooldownem – znovu nákup do "
                       f"{res.rebuy_cooldown_min:g} min po prodeji")
        lines.append(f"Bot by nekopíroval {skipped} ({', '.join(why)}), "
                     f"přehrávám {len(res.trips)}.")
    elif len(res.trips) < res.closed:
        lines.append(f"Přehrávám posledních {len(res.trips)} (limit --max-trades).")
    if not res.trips:
        lines.append("Žádný uzavřený obchod k přehrání.")
        return "\n".join(lines)
    pumps = []
    for k in PUMP_OFFSETS:
        vals = [t.pump[k] for t in res.trips if t.pump.get(k) is not None]
        pumps.append(f"+{k} s medián {_pct(statistics.median(vals)) if vals else '?'} ({len(vals)})")
    lines.append("Cena po jeho nákupu (dav kopírovačů): " + ", ".join(pumps))
    lines.append(f"Náklady kopie: nákup {res.ticket:.3f} SOL, každá transakce {res.tx_cost_pct:.1f} % "
                 "(poplatky poolu jsou už v cenách)")
    for d in res.delays:
        st = delay_stats(res.trips, d)
        head = f"zpoždění {d} s: {st.n} obchodů"
        if st.n:
            ci = f"95% CI {st.ci[0]:+.0f} až {st.ci[1]:+.0f} %" if st.ci else "CI ?"
            head += (f" – trader Ø {_pct(st.trader_mean)}, kopie Ø {_pct(st.copy_mean)} / medián "
                     f"{_pct(st.copy_median)} ({ci}), udrží {_kept(st.kept_mean)} (medián po obchodech "
                     f"{_kept(st.kept_median)}), bez nejlepšího {_pct(st.mean_without_best)}")
        extra = []
        if st.premium_skipped:
            extra.append(f"{st.premium_skipped} vyřazeno (cena o >{res.max_premium_pct:.0f} % výš)")
        if st.unavailable:
            extra.append(f"{st.unavailable} nedostupné")
        if extra:
            head += "; " + ", ".join(extra)
        lines.append(head)
        lines.append(f"  VERDIKT: {verdict(st)}")
        if 0 < st.n < MIN_TRADES:
            lines.append(f"  Pozor: jen {st.n} obchodů – málo dat, jen orientačně (spolehlivé od {MIN_TRADES}, lépe 100+).")
    lines.append("Pozn.: TP/SL nesimulováno; obchody, které trader ještě drží"
                 + (f" ({res.open_positions})" if res.open_positions else "")
                 + ", se nepočítají. Kladný replay je jen hrubé síto – pak ještě papírový režim.")
    if res.used_current_rate:
        lines.append("Pozn.: u části USDC obchodů chyběl kurz v transakci – použit aktuální kurz SOL.")
    if res.errors:
        lines.append(f"Pozn.: {res.errors} obchodů nešlo načíst (chyba RPC) – počítají se jako nedostupné.")
    return "\n".join(lines)


def _kept(v: float | None) -> str:
    return "?" if v is None else f"{v:.0f} %"


def parse_delays(text: str) -> list[int]:
    try:
        delays = sorted({int(x) for x in str(text).replace(" ", "").split(",") if x})
    except ValueError:
        raise SystemExit("--delays: čísla v sekundách oddělená čárkou, např. 5,15,60")
    if not delays or any(d < 0 or d > 600 for d in delays):
        raise SystemExit("--delays: 0–600 s, např. 5,15,60")
    return delays
