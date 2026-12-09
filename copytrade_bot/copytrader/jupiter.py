"""Jupiter (DEX agregátor) – cenové nabídky a sestavení swap transakce."""
from __future__ import annotations

import time

import requests

from .parser import USDC_MINT, WSOL_MINT


class JupiterError(Exception):
    """transient=True: výpadek/limit (zkusit později). Jinak Jupiter odmítl:
    route=True – token nejde vyměnit (žádná cesta, neobchodovatelný = typicky rug),
    route=False – problém s přístupem/nastavením (API klíč 401/403, špatná adresa), ne s tokenem."""

    def __init__(self, message: str, transient: bool = True, route: bool | None = None):
        super().__init__(message)
        self.transient = transient
        self.route = (not transient) if route is None else route


class Jupiter:
    def __init__(self, base_url: str, api_key: str | None = None, timeout: float = 10.0):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.session = requests.Session()
        if api_key:
            self.session.headers["x-api-key"] = api_key

    def quote(self, input_mint: str, output_mint: str, amount_raw: int, slippage_bps: int) -> dict:
        try:
            resp = self.session.get(
                f"{self.base_url}/quote",
                params={
                    "inputMint": input_mint,
                    "outputMint": output_mint,
                    "amount": str(int(amount_raw)),
                    "slippageBps": slippage_bps,
                },
                timeout=self.timeout,
            )
            data = resp.json()
        except (requests.RequestException, ValueError) as exc:
            raise JupiterError(f"quote selhal: {exc}") from exc
        if resp.status_code != 200 or "outAmount" not in data:
            # Jen odpověď „pro tenhle token cesta není“ znamená neprodejný token (rug). Cokoli
            # jiného (401/403 klíč, 404, výpadek, limit) je problém Jupiteru, ne tokenu.
            route = is_route_error(resp.status_code, data)
            transient = not route and (resp.status_code == 429 or resp.status_code >= 500)
            raise JupiterError(f"quote selhal: HTTP {resp.status_code} {data}", transient=transient, route=route)
        return data

    def quote_buy(self, mint: str, lamports: int, slippage_bps: int) -> dict:
        return self.quote(WSOL_MINT, mint, lamports, slippage_bps)

    def quote_sell(self, mint: str, token_raw: int, slippage_bps: int) -> dict:
        return self.quote(mint, WSOL_MINT, token_raw, slippage_bps)

    _sol_usd: tuple[float, float] | None = None  # (cena, čas)

    def sol_price_usd(self) -> float:
        """Kolik USD stojí 1 SOL (z nabídky 1 SOL -> USDC, cache 60 s)."""
        if self._sol_usd and time.time() - self._sol_usd[1] < 60:
            return self._sol_usd[0]
        q = self.quote(WSOL_MINT, USDC_MINT, 1_000_000_000, 50)
        price = int(q["outAmount"]) / 1_000_000
        self._sol_usd = (price, time.time())
        return price

    def swap_transaction(self, quote: dict, user_pubkey: str, prioritization: int | dict) -> str:
        """Vrátí nepodepsanou transakci v base64. prioritization viz priority_fee_param()."""
        try:
            resp = self.session.post(
                f"{self.base_url}/swap",
                json={
                    "quoteResponse": quote,
                    "userPublicKey": user_pubkey,
                    "wrapAndUnwrapSol": True,
                    "dynamicComputeUnitLimit": True,
                    "prioritizationFeeLamports": prioritization,
                },
                timeout=self.timeout,
            )
            data = resp.json()
        except (requests.RequestException, ValueError) as exc:
            raise JupiterError(f"swap selhal: {exc}") from exc
        if resp.status_code != 200 or "swapTransaction" not in data:
            raise JupiterError(f"swap selhal: HTTP {resp.status_code} {data}")
        return data["swapTransaction"]


ROUTE_ERROR_MARKERS = ("route", "not_tradable", "not tradable", "market_not_found", "no market")


def is_route_error(status_code: int, data) -> bool:
    """Jupiter říká, že token nejde vyměnit (žádná cesta / neobchodovatelný)."""
    if status_code not in (200, 400, 404, 422):
        return False
    text = str(data).lower()
    return any(m in text for m in ROUTE_ERROR_MARKERS)


def priority_fee_param(mode: str, fixed_lamports: int, max_lamports: int, jito_tip: int) -> int | dict:
    """Hodnota pro Jupiter /swap prioritizationFeeLamports.

    dynamic: Jupiter odhadne poplatek podle aktuálního provozu (úroveň veryHigh, se stropem),
    jito: tip validátorům přes Jito (transakce se pak posílá i do Jito block engine),
    fixed: pevná částka.
    """
    if mode == "dynamic":
        return {"priorityLevelWithMaxLamports": {"maxLamports": max_lamports, "priorityLevel": "veryHigh"}}
    if mode == "jito":
        return {"jitoTipLamports": jito_tip}
    return fixed_lamports


def price_impact_pct(quote: dict) -> float:
    try:
        return abs(float(quote.get("priceImpactPct") or 0)) * 100
    except (TypeError, ValueError):
        return 0.0
