"""Kontrola likvidity tokenu přes veřejné API DEX Screeneru (zdarma, bez klíče)."""
from __future__ import annotations

import time
from dataclasses import dataclass

import requests

# Pooly „bonding curve“ launchpadů. DEX Screener u nich likviditu neuvádí a po
# přechodu tokenu na normální pool je v seznamu nechává (už mrtvé) – do likvidity
# je proto nepočítáme. Jestli trader kupoval na křivce, poznáme z jeho transakce
# (SwapSignal.bonding_curve), ne odtud.
BONDING_CURVE_DEXES = {"pumpfun", "meteoradbc", "launchlab", "moonshot", "boop"}

# Po chybě DEX Screener chvíli neptat, ať každý další nákup nečeká na timeout.
COOLDOWN_SEC = 60.0


class DexScreenerError(Exception):
    pass


@dataclass
class TokenStats:
    liquidity_usd: float | None  # součet přes normální pooly (ne křivky), None = žádný nemá údaj
    market_cap_usd: float | None
    pairs: int
    bonding_curve: bool  # všechny nalezené pooly jsou bonding curve
    pair_created_at: float | None  # unix čas nejstaršího normálního poolu
    symbol: str | None = None  # ticker tokenu (pro hledání na X)


def summarize_pairs(pairs: list[dict], mint: str) -> TokenStats | None:
    pairs = [
        p for p in pairs
        if isinstance(p, dict) and p.get("chainId", "solana") == "solana"
        and mint in ((p.get("baseToken") or {}).get("address"), (p.get("quoteToken") or {}).get("address"))
    ]
    if not pairs:
        return None
    pools = [p for p in pairs if p.get("dexId") not in BONDING_CURVE_DEXES]
    liq = [float(p["liquidity"]["usd"]) for p in pools
           if isinstance(p.get("liquidity"), dict) and p["liquidity"].get("usd") is not None]
    # market cap z hlavního poolu (nejvíc likvidity); vedlejší pooly mívají nesmyslné ceny
    def pool_liq(p):
        return float(p["liquidity"]["usd"]) if isinstance(p.get("liquidity"), dict) and p["liquidity"].get("usd") else 0.0
    main = max(pairs, key=pool_liq)
    caps = [float(main.get("marketCap") or main.get("fdv") or 0)]
    created = [float(p["pairCreatedAt"]) / 1000 for p in pools if p.get("pairCreatedAt")]
    return TokenStats(
        liquidity_usd=sum(liq) if liq else None,
        market_cap_usd=max(caps) if caps and max(caps) > 0 else None,
        pairs=len(pairs),
        bonding_curve=not pools,
        pair_created_at=min(created) if created else None,
        symbol=next((p["baseToken"].get("symbol") for p in pairs
                     if (p.get("baseToken") or {}).get("address") == mint and p["baseToken"].get("symbol")), None),
    )


class DexScreener:
    def __init__(self, base_url: str = "https://api.dexscreener.com", timeout: tuple[float, float] = (2.0, 3.0),
                 clock=time.monotonic):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout  # (spojení, čtení) – nákup na to čeká
        self.clock = clock
        self.session = requests.Session()
        self._down_until = 0.0

    def token_stats(self, mint: str) -> TokenStats | None:
        """Všechny pooly tokenu (endpoint token-pairs). None = DEX Screener token zatím nezná."""
        if self.clock() < self._down_until:
            raise DexScreenerError("nedávno neodpovídal, chvíli se neptám")
        try:
            r = self.session.get(f"{self.base_url}/token-pairs/v1/solana/{mint}", timeout=self.timeout)
            r.raise_for_status()
            data = r.json()
            if not isinstance(data, list):
                raise ValueError(f"nečekaná odpověď: {str(data)[:120]}")
            return summarize_pairs(data, mint)
        except (requests.RequestException, ValueError, TypeError, KeyError, AttributeError) as exc:
            self._down_until = self.clock() + COOLDOWN_SEC
            raise DexScreenerError(str(exc)) from exc
