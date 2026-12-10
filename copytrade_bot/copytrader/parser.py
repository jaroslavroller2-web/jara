"""Rozpoznání nákupu / prodeje memecoinu z transakce (getTransaction, jsonParsed).

Nezáleží na tom, přes jakou platformu trader obchodoval (pump.fun, Raydium,
Jupiter, Photon, FOMO app…). Díváme se jen na to, jak se změnily zůstatky jeho
peněženky: ubylo SOL a přibyl token = NÁKUP, ubyl token a přibylo SOL = PRODEJ.
"""
from __future__ import annotations

from dataclasses import dataclass

WSOL_MINT = "So11111111111111111111111111111111111111112"
USDC_MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
USDT_MINT = "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB"
STABLE_MINTS = {USDC_MINT, USDT_MINT}
LAMPORTS_PER_SOL = 1_000_000_000

# Změny SOL menší než tohle (poplatky, rent token účtu) nepovažujeme za obchod.
MIN_SOL_CHANGE_LAMPORTS = 1_000_000  # 0.001 SOL
# Vrácený rent za zavřený token účet (~0.002 SOL) je menší než tohle.
RENT_LIKE_LAMPORTS = 10_000_000  # 0.01 SOL
# Když se v transakci pohne víc tokenů, změny do tolika surových jednotek jsou „prach“ a
# nepočítají se: terminály některých traderů ke každému nákupu přidají 1 jednotku jiného
# tokenu (např. tokenizovanou akcii xStock) a parser by pak obchod neviděl (token↔token).
DUST_RAW_MAX = 1000

# Programy launchpadů, kde token obchoduje proti „bonding curve“ (ještě nemá pool).
BONDING_CURVE_PROGRAMS = {
    "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P",  # pump.fun
    "dbcij3LWUppWqq96dh6gJWwBifmcGfLSB5D4DuSMaqN",  # Meteora Dynamic Bonding Curve
    "LanMV9sAd7wArD4vJFi2qDdfnVhFxYSUg6eADduJ3uj",  # Raydium LaunchLab
    "MoonCVVNZFSYkqNXP6bxHLPL6QQJiMagDL3qcqUQTrG",  # Moonshot
    "boop8hVGQGqehUK2iVEMEnMrL5RbjywRzHKBmBE7ry4",  # boop.fun
}


@dataclass
class SwapSignal:
    side: str  # "buy" | "sell"
    wallet: str
    mint: str
    signature: str
    block_time: int | None
    token_amount_raw: int  # kolik tokenu trader koupil / prodal (surové jednotky)
    decimals: int
    quote: str  # "SOL" | "USDC" | "USDT"
    quote_amount: float  # kolik SOL/USD trader utratil (buy) nebo dostal (sell)
    sell_fraction: float = 0.0  # jakou část své pozice trader prodal (0–1)
    bonding_curve: bool = False  # obchod šel přes bonding curve launchpadu (token ještě nemá pool)
    cash_before: float | None = None  # kolik měl trader před obchodem v měně obchodu (SOL nebo USD)
    trader_balance_after: int | None = None  # kolik tokenu trader držel po transakci (surové jednotky)
    outflow: bool = False  # tokeny odešly bez platby (převod jinam, výměna za jiný token, pálení)
    fee_lamports: int | None = None  # poplatek transakce (základ + priority fee), když ho peněženka platila
    trader_pre_raw: int = 0  # kolik tokenu trader držel před transakcí (surové jednotky); >0 u nákupu = dokup

    @property
    def sol_amount(self) -> float | None:
        return self.quote_amount if self.quote == "SOL" else None

    @property
    def token_amount(self) -> float:
        return self.token_amount_raw / (10**self.decimals)

    def price_sol(self) -> float | None:
        """Cena za 1 celý token v SOL, za kterou obchodoval trader."""
        if self.quote != "SOL" or self.token_amount_raw == 0:
            return None
        return self.quote_amount / self.token_amount


def _owner_token_balances(entries: list[dict] | None, wallet: str) -> dict[str, tuple[int, int]]:
    """mint -> (surový zůstatek, decimals) pro token účty vlastněné peněženkou."""
    out: dict[str, tuple[int, int]] = {}
    for e in entries or []:
        if e.get("owner") != wallet:
            continue
        ui = e["uiTokenAmount"]
        amount = int(ui["amount"])
        decimals = int(ui["decimals"])
        prev = out.get(e["mint"], (0, decimals))[0]
        out[e["mint"]] = (prev + amount, decimals)
    return out


def _all_keys(tx: dict) -> set[str]:
    keys = {k["pubkey"] if isinstance(k, dict) else k for k in tx["transaction"]["message"]["accountKeys"]}
    loaded = (tx.get("meta") or {}).get("loadedAddresses") or {}
    return keys | set(loaded.get("writable") or []) | set(loaded.get("readonly") or [])


def _account_index(tx: dict, wallet: str) -> int | None:
    for i, key in enumerate(tx["transaction"]["message"]["accountKeys"]):
        pubkey = key["pubkey"] if isinstance(key, dict) else key
        if pubkey == wallet:
            return i
    return None


def parse_swap(tx: dict, wallet: str, signature: str | None = None) -> SwapSignal | None:
    """Vrátí SwapSignal, pokud transakce je nákup/prodej tokenu peněženkou, jinak None."""
    meta = tx.get("meta") or {}
    if meta.get("err") is not None:
        return None
    signature = signature or tx["transaction"]["signatures"][0]

    idx = _account_index(tx, wallet)
    if idx is None:
        return None

    # Změna nativního SOL (poplatek transakce vracíme zpět, nejde o cenu obchodu).
    sol_delta = meta["postBalances"][idx] - meta["preBalances"][idx]
    if idx == 0:
        sol_delta += meta.get("fee", 0)

    pre = _owner_token_balances(meta.get("preTokenBalances"), wallet)
    post = _owner_token_balances(meta.get("postTokenBalances"), wallet)

    token_deltas: dict[str, tuple[int, int, int]] = {}  # mint -> (delta, pre, decimals)
    for mint in set(pre) | set(post):
        pre_amt, dec = pre.get(mint, (0, None))
        post_amt, dec2 = post.get(mint, (0, None))
        decimals = dec if dec is not None else dec2
        delta = post_amt - pre_amt
        if delta != 0:
            token_deltas[mint] = (delta, pre_amt, decimals)

    # WSOL se počítá jako SOL.
    if WSOL_MINT in token_deltas:
        sol_delta += token_deltas.pop(WSOL_MINT)[0]

    sol_before = (meta["preBalances"][idx] + pre.get(WSOL_MINT, (0, 9))[0]) / LAMPORTS_PER_SOL
    stable_before = sum(a / 10**d for m, (a, d) in pre.items() if m in STABLE_MINTS)
    stable_deltas = {m: token_deltas.pop(m) for m in list(token_deltas) if m in STABLE_MINTS}
    if len(token_deltas) > 1:  # prach jiného tokenu vedle skutečného obchodu nepočítat
        token_deltas = {m: v for m, v in token_deltas.items() if abs(v[0]) > DUST_RAW_MAX}
    if len(token_deltas) != 1:
        return None  # žádný token, nebo token↔token swap – nekopírujeme
    mint, (delta, pre_amt, decimals) = next(iter(token_deltas.items()))

    # Čím se platilo: SOL, nebo stablecoin? Když se pohne stablecoin proti
    # tokenu a SOL jen trochu (vrácený rent za zavřený token účet ~0.002 SOL),
    # platilo se stablecoinem.
    stable_pays = len(stable_deltas) == 1 and next(iter(stable_deltas.values()))[0] * delta < 0
    if stable_pays and abs(sol_delta) < RENT_LIKE_LAMPORTS:
        sol_delta = 0
    if abs(sol_delta) >= MIN_SOL_CHANGE_LAMPORTS:
        quote, quote_delta = "SOL", sol_delta / LAMPORTS_PER_SOL
    elif len(stable_deltas) == 1:
        smint, (sdelta, _, sdec) = next(iter(stable_deltas.items()))
        quote = "USDC" if smint == USDC_MINT else "USDT"
        quote_delta = sdelta / (10**sdec)
    else:
        return None

    common = dict(
        wallet=wallet,
        mint=mint,
        signature=signature,
        block_time=tx.get("blockTime"),
        decimals=decimals,
        quote=quote,
        bonding_curve=not BONDING_CURVE_PROGRAMS.isdisjoint(_all_keys(tx)),
        cash_before=sol_before if quote == "SOL" else stable_before,
        trader_balance_after=post.get(mint, (0, decimals))[0],
        fee_lamports=int(meta.get("fee", 0)) if idx == 0 else None,
        trader_pre_raw=pre_amt,
    )
    if delta > 0 and quote_delta < 0:
        return SwapSignal(side="buy", token_amount_raw=delta, quote_amount=-quote_delta, **common)
    if delta < 0 and quote_delta > 0:
        sold = -delta
        fraction = 1.0 if pre_amt <= 0 else min(1.0, sold / pre_amt)
        return SwapSignal(
            side="sell",
            token_amount_raw=sold,
            quote_amount=quote_delta,
            sell_fraction=fraction,
            **common,
        )
    return None  # např. převod tokenu bez platby


def token_balance_changes(tx: dict, wallet: str, mints: set[str]) -> dict[str, tuple[int, int, int]]:
    """mint -> (zůstatek před, po, decimals) pro sledované tokeny, jejichž zůstatek
    peněženky transakce změnila. Neúspěšná transakce nic nemění."""
    meta = tx.get("meta") or {}
    if meta.get("err") is not None or not mints:
        return {}
    pre = _owner_token_balances(meta.get("preTokenBalances"), wallet)
    post = _owner_token_balances(meta.get("postTokenBalances"), wallet)
    out = {}
    for mint in mints:
        pre_amt, dec = pre.get(mint, (0, None))
        post_amt, dec2 = post.get(mint, (0, None))
        if pre_amt != post_amt:
            out[mint] = (pre_amt, post_amt, dec if dec is not None else dec2)
    return out


def parse_token_outflow(tx: dict, wallet: str, mints: set[str]) -> list[tuple[str, float, int, int]]:
    """Sledované tokeny, kterých peněženka v transakci ubylo, aniž by to byl prodej za
    SOL/USDC (převod do jiné peněženky, výměna za jiný token, pálení, prodej, kde peníze
    dorazily jinam). Vrací [(mint, podíl 0–1, kolik zůstalo, decimals)]."""
    out = []
    for mint, (pre_amt, post_amt, decimals) in token_balance_changes(tx, wallet, mints).items():
        if pre_amt > 0 and post_amt < pre_amt:
            out.append((mint, min(1.0, (pre_amt - post_amt) / pre_amt), post_amt, decimals))
    return out
