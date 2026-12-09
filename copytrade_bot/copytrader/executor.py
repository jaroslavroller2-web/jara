"""Provádění obchodů: PaperExecutor (simulace) a LiveExecutor (skutečné swapy přes Jupiter)."""
from __future__ import annotations

import base64
import json
import logging
from dataclasses import dataclass

from .config import Config
from .jupiter import Jupiter, JupiterError, price_impact_pct
from .parser import LAMPORTS_PER_SOL, SwapSignal, parse_swap
from .rpc import SolanaRpc
from .state import Position, State

log = logging.getLogger(__name__)


class SkipTrade(Exception):
    """Obchod se nemá / nedá provést – důvod je v textu výjimky."""


@dataclass
class Fill:
    token_raw: int
    sol: float
    price_source: str  # "jupiter" | "trader" | "chain" | "cost"
    signature: str | None = None
    premium_pct: float | None = None  # o kolik % dráž jsme koupili než trader


class BaseExecutor:
    def __init__(self, cfg: Config, jup: Jupiter):
        self.cfg = cfg
        self.jup = jup

    def trader_price_sol(self, signal: SwapSignal) -> float | None:
        """Cena za 1 token v SOL, za kterou koupil trader (i když platil v USDC)."""
        price = signal.price_sol()
        if price is not None or signal.token_amount_raw == 0:
            return price
        try:  # trader platil stablecoinem -> přepočet přes cenu SOL
            usd_per_token = signal.quote_amount / signal.token_amount
            return usd_per_token / self.jup.sol_price_usd()
        except (JupiterError, ZeroDivisionError):
            return None

    def entry_premium_pct(self, signal: SwapSignal, lamports: int, quote: dict) -> float | None:
        trader = self.trader_price_sol(signal)
        out = int(quote["outAmount"])
        if not trader or out <= 0:
            return None
        ours = (lamports / LAMPORTS_PER_SOL) / (out / 10**signal.decimals)
        return (ours / trader - 1) * 100

    def _buy_quote(self, signal: SwapSignal, lamports: int) -> tuple[dict, float | None]:
        quote = self.jup.quote_buy(signal.mint, lamports, self.cfg.slippage_bps)
        impact = price_impact_pct(quote)
        if impact > self.cfg.max_price_impact_pct:
            raise SkipTrade(f"příliš velký dopad na cenu ({impact:.1f} %)")
        premium = self.entry_premium_pct(signal, lamports, quote)
        if premium is not None and premium > self.cfg.max_entry_premium_pct:
            raise SkipTrade(
                f"cena je už o {premium:.0f} % výš než nákup tradera "
                f"(limit {self.cfg.max_entry_premium_pct:.0f} %)"
            )
        self._roundtrip_check(signal, lamports, quote)
        return quote, premium

    def _roundtrip_check(self, signal: SwapSignal, lamports: int, quote: dict) -> None:
        """Test prodejnosti (honeypot): dá se to, co koupíme, hned zase prodat a za kolik?"""
        limit = self.cfg.max_roundtrip_loss_pct
        if limit <= 0:
            return
        try:
            back = self.jup.quote_sell(signal.mint, int(quote["outAmount"]), self.cfg.slippage_bps)
        except JupiterError as exc:
            raise SkipTrade(f"token nejde prodat zpět (možný honeypot): {exc}") from exc
        loss = (1 - int(back["outAmount"]) / lamports) * 100
        if loss > limit:
            raise SkipTrade(
                f"okamžitý prodej by ztratil {loss:.0f} % (limit {limit:.0f} %) – daň nebo mizerná likvidita"
            )

    def available_sol(self) -> float:
        raise NotImplementedError

    def buy(self, signal: SwapSignal, lamports: int) -> Fill:
        raise NotImplementedError

    def sell(self, position: Position, token_raw: int, signal: SwapSignal) -> Fill:
        raise NotImplementedError


class PaperExecutor(BaseExecutor):
    """Nic neposílá na blockchain. Cenu bere z Jupiter nabídky v okamžiku kopírování
    (realistické – zahrnuje zpoždění i skluz). Když Jupiter nejde, použije cenu tradera."""

    def __init__(self, cfg: Config, jup: Jupiter, state: State):
        super().__init__(cfg, jup)
        self.state = state

    def available_sol(self) -> float:
        return self.state.paper_sol_balance

    def buy(self, signal: SwapSignal, lamports: int) -> Fill:
        sol = lamports / LAMPORTS_PER_SOL
        try:
            quote, premium = self._buy_quote(signal, lamports)
            fill = Fill(int(quote["outAmount"]), sol, "jupiter", premium_pct=premium)
        except JupiterError as exc:
            price = signal.price_sol()
            if not price:
                raise SkipTrade(f"není cena (Jupiter: {exc})") from exc
            log.warning("Jupiter nedostupný, simuluji cenou tradera: %s", exc)
            fill = Fill(int(sol / price * 10**signal.decimals), sol, "trader")
        self.state.paper_sol_balance -= sol
        return fill

    def sell(self, position: Position, token_raw: int, signal: SwapSignal) -> Fill:
        try:
            quote = self.jup.quote_sell(position.mint, token_raw, self.cfg.slippage_bps)
            fill = Fill(token_raw, int(quote["outAmount"]) / LAMPORTS_PER_SOL, "jupiter")
        except JupiterError as exc:
            price = signal.price_sol()
            if price:
                sol = price * token_raw / 10**position.decimals
                fill = Fill(token_raw, sol, "trader")
            else:  # trader prodal za stablecoin a Jupiter nejde – zavřeme za nákupní cenu
                sol = position.cost_sol * token_raw / position.token_raw
                fill = Fill(token_raw, sol, "cost")
            log.warning("Jupiter nedostupný, prodej simulován (%s): %s", fill.price_source, exc)
        self.state.paper_sol_balance += fill.sol
        return fill


def load_keypair(secret: str):
    from solders.keypair import Keypair

    secret = secret.strip()
    if secret.startswith("["):  # formát solana-keygen (JSON pole bajtů)
        return Keypair.from_bytes(bytes(json.loads(secret)))
    return Keypair.from_base58_string(secret)  # formát exportu z Phantomu / Solflare


class LiveExecutor(BaseExecutor):
    """Skutečné obchody: Jupiter postaví transakci, bot ji podepíše a pošle."""

    def __init__(self, cfg: Config, jup: Jupiter, rpc: SolanaRpc):
        super().__init__(cfg, jup)
        self.rpc = rpc
        self.keypair = load_keypair(cfg.private_key or "")
        self.pubkey = str(self.keypair.pubkey())

    def available_sol(self) -> float:
        return self.rpc.get_balance(self.pubkey) / LAMPORTS_PER_SOL

    def _execute(self, quote: dict) -> str:
        from solders.transaction import VersionedTransaction

        tx_b64 = self.jup.swap_transaction(quote, self.pubkey, self.cfg.priority_fee_lamports)
        unsigned = VersionedTransaction.from_bytes(base64.b64decode(tx_b64))
        signed = VersionedTransaction(unsigned.message, [self.keypair])
        sig = self.rpc.send_transaction(base64.b64encode(bytes(signed)).decode())
        if not self.rpc.wait_for_confirmation(sig):
            raise SkipTrade(f"transakce {sig} neprošla")
        return sig

    def _own_swap(self, sig: str, mint: str, side: str) -> SwapSignal | None:
        tx = self.rpc.get_transaction(sig)
        parsed = parse_swap(tx, self.pubkey, sig) if tx else None
        if parsed and parsed.mint == mint and parsed.side == side and parsed.quote == "SOL":
            return parsed
        return None

    def buy(self, signal: SwapSignal, lamports: int) -> Fill:
        try:
            quote, premium = self._buy_quote(signal, lamports)
        except JupiterError as exc:
            raise SkipTrade(str(exc)) from exc
        sig = self._execute(quote)
        own = self._own_swap(sig, signal.mint, "buy")
        if own:
            return Fill(own.token_amount_raw, own.quote_amount, "chain", sig, premium_pct=premium)
        return Fill(int(quote["outAmount"]), lamports / LAMPORTS_PER_SOL, "jupiter", sig, premium_pct=premium)

    def sell(self, position: Position, token_raw: int, signal: SwapSignal) -> Fill:
        actual = self.rpc.get_token_balance(self.pubkey, position.mint)
        token_raw = min(token_raw, actual)
        if token_raw <= 0:
            raise SkipTrade("v peněžence žádné tokeny k prodeji")
        # Při prodeji chceme ven za každou cenu – vyšší skluz.
        slippage = max(self.cfg.slippage_bps, 3000)
        try:
            quote = self.jup.quote_sell(position.mint, token_raw, slippage)
        except JupiterError as exc:
            raise SkipTrade(str(exc)) from exc
        sig = self._execute(quote)
        own = self._own_swap(sig, position.mint, "sell")
        if own:
            return Fill(own.token_amount_raw, own.quote_amount, "chain", sig)
        return Fill(token_raw, int(quote["outAmount"]) / LAMPORTS_PER_SOL, "jupiter", sig)
