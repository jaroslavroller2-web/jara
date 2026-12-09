"""Hlavní logika: sleduje peněženky traderů a kopíruje jejich nákupy a prodeje."""
from __future__ import annotations

import logging
import time
from typing import Callable

from .config import Config, Trader
from .dexscreener import DexScreener, DexScreenerError
from .executor import BaseExecutor, SkipTrade
from .notify import Notifier
from .parser import LAMPORTS_PER_SOL, SwapSignal, parse_swap
from .rpc import SolanaRpc
from .state import Position, State, log_trade

log = logging.getLogger("copytrader")

SIGNATURE_PAGE = 25


def short(mint: str) -> str:
    return f"{mint[:4]}…{mint[-4:]}"


class CopyBot:
    def __init__(
        self,
        cfg: Config,
        rpc: SolanaRpc,
        executor: BaseExecutor,
        state: State,
        notifier: Notifier,
        now: Callable[[], float] = time.time,
        dex: DexScreener | None = None,
    ):
        self.cfg = cfg
        self.rpc = rpc
        self.executor = executor
        self.state = state
        self.notifier = notifier
        self.now = now
        self.dex = dex

    @property
    def traders(self) -> list[Trader]:
        return [t for t in self.cfg.traders if t.enabled]

    # --- sledování -------------------------------------------------------

    def poll_once(self) -> None:
        for trader in self.traders:
            try:
                self._poll_trader(trader)
            except Exception as exc:  # jeden trader nesmí shodit celého bota
                log.error("Chyba při sledování %s: %s", trader.name, exc)

    def _poll_trader(self, trader: Trader) -> None:
        last = self.state.last_signatures.get(trader.wallet)
        sigs = self.rpc.signatures_for_address(trader.wallet, limit=SIGNATURE_PAGE, until=last)
        if not sigs:
            return
        if last is None:
            # První spuštění: starou historii nekopírujeme, začínáme od teď.
            self.state.last_signatures[trader.wallet] = sigs[0]["signature"]
            self.state.save()
            log.info("Sleduji %s (%s)", trader.name, trader.wallet)
            return
        if len(sigs) == SIGNATURE_PAGE:
            log.warning("%s: hodně nových transakcí najednou, starší mohly být přeskočeny", trader.name)

        for item in reversed(sigs):  # od nejstarší
            sig = item["signature"]
            if item.get("err") is None:
                tx = self.rpc.get_transaction(sig)
                signal = parse_swap(tx, trader.wallet, sig) if tx else None
                if signal:
                    self.handle(trader, signal)
            self.state.last_signatures[trader.wallet] = sig
            self.state.save()

    def handle(self, trader: Trader, signal: SwapSignal) -> None:
        try:
            if signal.side == "buy":
                self.on_buy(trader, signal)
            else:
                self.on_sell(trader, signal)
        except SkipTrade as exc:
            self.notifier.send(f"⏭️ Nekopíruji {signal.side} {short(signal.mint)} od {trader.name}: {exc}")
        except Exception as exc:
            log.exception("Neočekávaná chyba")
            self.notifier.send(f"⚠️ Chyba při kopírování {short(signal.mint)} od {trader.name}: {exc}")
        finally:
            self.state.save()

    # --- nákup -----------------------------------------------------------

    def on_buy(self, trader: Trader, signal: SwapSignal) -> None:
        cfg = self.cfg
        self.notifier.send(
            f"🟢 {trader.name} KOUPIL {short(signal.mint)} za {signal.quote_amount:.3f} {signal.quote}\n"
            f"https://dexscreener.com/solana/{signal.mint}"
        )

        if signal.block_time and self.now() - signal.block_time > cfg.max_copy_delay_sec:
            raise SkipTrade(f"obchod je starší než {cfg.max_copy_delay_sec:.0f} s")
        if signal.sol_amount is not None and signal.sol_amount < cfg.min_trader_buy_sol:
            raise SkipTrade(f"trader dal jen {signal.sol_amount:.3f} SOL (min {cfg.min_trader_buy_sol})")
        if signal.mint in self.state.positions:
            raise SkipTrade("tento token už držíme")
        if len(self.state.positions) >= cfg.max_open_positions:
            raise SkipTrade(f"limit {cfg.max_open_positions} otevřených pozic")
        if self.state.invested_sol + cfg.buy_amount_sol > cfg.max_total_sol + 1e-9:
            raise SkipTrade(f"limit celkem {cfg.max_total_sol} SOL v pozicích")
        if self.executor.available_sol() - cfg.buy_amount_sol < cfg.sol_reserve:
            raise SkipTrade("málo SOL v peněžence")

        liquidity = self.check_liquidity(signal)

        lamports = int(cfg.buy_amount_sol * LAMPORTS_PER_SOL)
        fill = self.executor.buy(signal, lamports)
        if fill.token_raw <= 0:
            raise SkipTrade("nákup nevrátil žádné tokeny")

        self.state.positions[signal.mint] = Position(
            mint=signal.mint,
            trader=trader.name,
            token_raw=fill.token_raw,
            decimals=signal.decimals,
            cost_sol=fill.sol,
            opened_at=self.now(),
            entry_signature=fill.signature,
            trader_entry_signature=signal.signature,
        )
        log_trade(cfg.state_dir, {
            "mode": cfg.mode, "side": "buy", "trader": trader.name, "mint": signal.mint,
            "sol": round(fill.sol, 6), "tokens": fill.token_raw / 10**signal.decimals,
            "pnl_sol": "", "price_source": fill.price_source, "our_signature": fill.signature or "",
            "trader_signature": signal.signature,
            "note": "; ".join(n for n in (
                "" if fill.premium_pct is None else f"{fill.premium_pct:+.0f}% vs trader", liquidity) if n),
        })
        tag = "📝 PAPÍROVĚ" if cfg.mode == "paper" else "💸"
        premium = "" if fill.premium_pct is None else f", cena {fill.premium_pct:+.0f} % oproti traderovi"
        liq = f", {liquidity}" if liquidity else ""
        self.notifier.send(
            f"{tag} Koupeno {short(signal.mint)} za {fill.sol:.3f} SOL (kopie {trader.name}{premium}{liq})"
        )

    def check_liquidity(self, signal: SwapSignal) -> str:
        """Přeskočí token s malou likviditou. Vrací poznámku pro log/oznámení.

        Když DEX Screener nejde nebo token ještě nezná, nákup nebrzdí: chrání ho
        pak limit dopadu na cenu z Jupiteru (max_price_impact_pct)."""
        minimum = self.cfg.min_liquidity_usd
        if not self.dex or minimum <= 0:
            return ""
        try:
            stats = self.dex.token_stats(signal.mint)
        except DexScreenerError as exc:
            log.warning("DEX Screener nedostupný, likviditu nekontroluji: %s", exc)
            return "likvidita neověřena"
        if stats is None:
            return "DEX Screener token nezná"
        if stats.liquidity_usd is None:
            if stats.bonding_curve:
                cap = f", mcap ${stats.market_cap_usd:,.0f}" if stats.market_cap_usd else ""
                return f"bonding curve{cap}"
            return "likvidita neuvedena"
        if stats.liquidity_usd < minimum:
            raise SkipTrade(
                f"malá likvidita ${stats.liquidity_usd:,.0f} (minimum ${minimum:,.0f})"
            )
        return f"likvidita ${stats.liquidity_usd:,.0f}"

    # --- prodej ----------------------------------------------------------

    def on_sell(self, trader: Trader, signal: SwapSignal) -> None:
        pos = self.state.positions.get(signal.mint)
        if not pos or pos.trader != trader.name:
            log.debug("%s prodal %s, ale tuto pozici nekopírujeme", trader.name, short(signal.mint))
            return

        pct = signal.sell_fraction * 100
        self.notifier.send(f"🔴 {trader.name} PRODAL {pct:.0f} % pozice {short(signal.mint)}")

        full_exit = signal.sell_fraction >= 0.99
        amount = pos.token_raw if full_exit else int(pos.token_raw * signal.sell_fraction)
        if amount <= 0:
            return

        fill = self.executor.sell(pos, amount, signal)
        sold = min(fill.token_raw, pos.token_raw)
        cost_part = pos.cost_sol * sold / pos.token_raw
        pnl = fill.sol - cost_part
        pos.token_raw -= sold
        pos.cost_sol -= cost_part
        if full_exit or pos.token_raw <= 0:
            del self.state.positions[signal.mint]
        self.state.realized_pnl_sol += pnl

        log_trade(self.cfg.state_dir, {
            "mode": self.cfg.mode, "side": "sell", "trader": trader.name, "mint": signal.mint,
            "sol": round(fill.sol, 6), "tokens": sold / 10**pos.decimals, "pnl_sol": round(pnl, 6),
            "price_source": fill.price_source, "our_signature": fill.signature or "",
            "trader_signature": signal.signature, "note": f"{pct:.0f}% pozice tradera",
        })
        sign = "+" if pnl >= 0 else ""
        self.notifier.send(
            f"{'📝 PAPÍROVĚ' if self.cfg.mode == 'paper' else '💸'} Prodáno {short(signal.mint)} "
            f"za {fill.sol:.3f} SOL ({sign}{pnl:.3f} SOL). Celkem realizováno: "
            f"{self.state.realized_pnl_sol:+.3f} SOL"
        )

    # --- smyčka ----------------------------------------------------------

    def run_forever(self) -> None:
        names = ", ".join(t.name for t in self.traders)
        self.notifier.send(
            f"🤖 Copytrader běží ({self.cfg.mode.upper()}) – sleduji: {names}. "
            f"Nákup {self.cfg.buy_amount_sol} SOL na obchod."
        )
        while True:
            started = self.now()
            self.poll_once()
            time.sleep(max(0.0, self.cfg.poll_interval_sec - (self.now() - started)))
