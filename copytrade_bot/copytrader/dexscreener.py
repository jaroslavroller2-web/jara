"""Kontrola likvidity tokenu přes veřejné API DEX Screeneru (zdarma, bez klíče)."""
from __future__ import annotations

from dataclasses import dataclass

import requests

# Pooly, kde token ještě obchoduje proti „bonding curve“ launchpadu. DEX Screener
# u nich likviditu neuvádí; křivka tokeny vždy vykoupí, takže se nedají „vytáhnout“.
BONDING_CURVE_DEXES = {"pumpfun", "meteoradbc", "launchlab", "moonshot", "boop"}


class DexScreenerError(Exception):
    pass


@dataclass
class TokenStats:
    liquidity_usd: float | None  # součet přes pooly s udanou likviditou, None = žádný takový
    market_cap_usd: float | None
    pairs: int
    bonding_curve: bool  # všechny nalezené pooly jsou bonding curve
    pair_created_at: float | None  # unix čas nejstaršího poolu


def summarize_pairs(pairs: list[dict], mint: str) -> TokenStats | None:
    pairs = [
        p for p in pairs
        if p.get("chainId", "solana") == "solana"
        and mint in ((p.get("baseToken") or {}).get("address"), (p.get("quoteToken") or {}).get("address"))
    ]
    if not pairs:
        return None
    liq = [float(p["liquidity"]["usd"]) for p in pairs if (p.get("liquidity") or {}).get("usd") is not None]
    caps = [float(p.get("marketCap") or p.get("fdv") or 0) for p in pairs
            if (p.get("baseToken") or {}).get("address") == mint]
    created = [p["pairCreatedAt"] / 1000 for p in pairs if p.get("pairCreatedAt")]
    return TokenStats(
        liquidity_usd=sum(liq) if liq else None,
        market_cap_usd=max(caps) if caps and max(caps) > 0 else None,
        pairs=len(pairs),
        bonding_curve=all(p.get("dexId") in BONDING_CURVE_DEXES for p in pairs),
        pair_created_at=min(created) if created else None,
    )


class DexScreener:
    def __init__(self, base_url: str = "https://api.dexscreener.com", timeout: float = 5.0):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.session = requests.Session()

    def token_stats(self, mint: str) -> TokenStats | None:
        """None = DEX Screener token zatím nezná (čerstvě vytvořený)."""
        try:
            r = self.session.get(f"{self.base_url}/tokens/v1/solana/{mint}", timeout=self.timeout)
            r.raise_for_status()
            data = r.json()
        except (requests.RequestException, ValueError) as exc:
            raise DexScreenerError(str(exc)) from exc
        if not isinstance(data, list):
            raise DexScreenerError(f"nečekaná odpověď: {str(data)[:120]}")
        return summarize_pairs(data, mint)
