"""Jupiter (DEX agregátor) – cenové nabídky a sestavení swap transakce."""
from __future__ import annotations

import requests

from .parser import WSOL_MINT


class JupiterError(Exception):
    pass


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
            raise JupiterError(f"quote selhal: HTTP {resp.status_code} {data}")
        return data

    def quote_buy(self, mint: str, lamports: int, slippage_bps: int) -> dict:
        return self.quote(WSOL_MINT, mint, lamports, slippage_bps)

    def quote_sell(self, mint: str, token_raw: int, slippage_bps: int) -> dict:
        return self.quote(mint, WSOL_MINT, token_raw, slippage_bps)

    def swap_transaction(self, quote: dict, user_pubkey: str, priority_fee_lamports: int) -> str:
        """Vrátí nepodepsanou transakci v base64."""
        try:
            resp = self.session.post(
                f"{self.base_url}/swap",
                json={
                    "quoteResponse": quote,
                    "userPublicKey": user_pubkey,
                    "wrapAndUnwrapSol": True,
                    "dynamicComputeUnitLimit": True,
                    "prioritizationFeeLamports": priority_fee_lamports,
                },
                timeout=self.timeout,
            )
            data = resp.json()
        except (requests.RequestException, ValueError) as exc:
            raise JupiterError(f"swap selhal: {exc}") from exc
        if resp.status_code != 200 or "swapTransaction" not in data:
            raise JupiterError(f"swap selhal: HTTP {resp.status_code} {data}")
        return data["swapTransaction"]


def price_impact_pct(quote: dict) -> float:
    try:
        return abs(float(quote.get("priceImpactPct") or 0)) * 100
    except (TypeError, ValueError):
        return 0.0
