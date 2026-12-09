"""Hlavní logika: sleduje peněženky traderů a kopíruje jejich nákupy a prodeje."""
from __future__ import annotations

import logging
import threading
import time
from typing import Callable

from .config import Config, Trader
from .dexscreener import DexScreener, DexScreenerError
from .executor import BaseExecutor, SkipTrade
from .notify import Notifier
from .parser import LAMPORTS_PER_SOL, SwapSignal, parse_swap
from .rpc import RpcError, SolanaRpc
from .rugcheck import mint_risks, top_holders_pct
from .state import Position, State, log_trade
from .watcher import TradeWatcher, ws_url_from_rpc
from .xsignal import XClient, log_signal

log = logging.getLogger("copytrader")

SIGNATURE_PAGE = 25
FALLBACK_POLL_SEC = 10.0  # záložní dotazování, když je websocket připojený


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
        x: XClient | None = None,
    ):
        self.cfg = cfg
        self.rpc = rpc
        self.executor = executor
        self.state = state
        self.notifier = notifier
        self.now = now
        self.dex = dex
        self.x = x
        self._symbols: dict[str, str] = {}  # mint -> ticker z DEX Screeneru
        self._holders_off_until = 0.0  # RPC neumí indexované dotazy -> chvíli nezkoušet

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
            if signal.side == "buy":
                self.state.score(trader.name).skipped += 1
            self.notifier.send(f"⏭️ Nekopíruji {signal.side} {short(signal.mint)} od {trader.name}: {exc}")
        except Exception as exc:
            log.exception("Neočekávaná chyba")
            self.notifier.send(f"⚠️ Chyba při kopírování {short(signal.mint)} od {trader.name}: {exc}")
        finally:
            self.state.save()

    # --- nákup -----------------------------------------------------------

    def on_buy(self, trader: Trader, signal: SwapSignal) -> None:
        cfg = self.cfg
        x_profile = f" · https://x.com/{trader.x}" if trader.x else ""
        self.notifier.send(
            f"🟢 {trader.name} KOUPIL {short(signal.mint)} za {signal.quote_amount:.3f} {signal.quote}\n"
            f"https://dexscreener.com/solana/{signal.mint}\n"
            f"X: https://x.com/search?q={signal.mint}&f=live{x_profile}"
        )

        if trader.name in self.state.paused_traders:
            raise SkipTrade(f"trader je pozastavený ({self.state.paused_traders[trader.name]})")
        if cfg.max_daily_loss_sol > 0 and self.today_pnl() <= -cfg.max_daily_loss_sol:
            raise SkipTrade(
                f"denní limit ztráty {cfg.max_daily_loss_sol} SOL dosažen ({self.today_pnl():+.3f} SOL), "
                "dnes už nekupuji"
            )
        if signal.block_time and self.now() - signal.block_time > cfg.max_copy_delay_sec:
            raise SkipTrade(f"obchod je starší než {cfg.max_copy_delay_sec:.0f} s")
        if signal.sol_amount is not None and signal.sol_amount < cfg.min_trader_buy_sol:
            raise SkipTrade(f"trader dal jen {signal.sol_amount:.3f} SOL (min {cfg.min_trader_buy_sol})")
        if signal.mint in self.state.positions:
            raise SkipTrade("tento token už držíme")
        closed_at = self.state.closed_mints.get(signal.mint)
        if cfg.rebuy_cooldown_min > 0 and closed_at and self.now() - closed_at < cfg.rebuy_cooldown_min * 60:
            raise SkipTrade(
                f"token jsme prodali před {(self.now() - closed_at) / 60:.0f} min, znovu nekupuji "
                f"(rebuy_cooldown_min {cfg.rebuy_cooldown_min:g})"
            )
        if len(self.state.positions) >= cfg.max_open_positions:
            raise SkipTrade(f"limit {cfg.max_open_positions} otevřených pozic")
        if self.state.invested_sol + cfg.buy_amount_sol > cfg.max_total_sol + 1e-9:
            raise SkipTrade(f"limit celkem {cfg.max_total_sol} SOL v pozicích")
        if self.executor.available_sol() - cfg.buy_amount_sol < cfg.sol_reserve:
            raise SkipTrade("málo SOL v peněžence")

        self.check_rug(signal)
        holders = self.check_holders(signal)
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
        self.state.score(trader.name).copied += 1
        log_trade(cfg.state_dir, {
            "mode": cfg.mode, "side": "buy", "trader": trader.name, "mint": signal.mint,
            "sol": round(fill.sol, 6), "tokens": fill.token_raw / 10**signal.decimals,
            "pnl_sol": "", "price_source": fill.price_source, "our_signature": fill.signature or "",
            "trader_signature": signal.signature,
            "note": "; ".join(n for n in (
                "" if fill.premium_pct is None else f"{fill.premium_pct:+.0f}% vs trader", liquidity, holders) if n),
        })
        tag = "📝 PAPÍROVĚ" if cfg.mode == "paper" else "💸"
        premium = "" if fill.premium_pct is None else f", cena {fill.premium_pct:+.0f} % oproti traderovi"
        liq = f", {liquidity}" if liquidity else ""
        self.notifier.send(
            f"{tag} Koupeno {short(signal.mint)} za {fill.sol:.3f} SOL (kopie {trader.name}{premium}{liq})"
        )
        if self.x:  # až po nákupu a na pozadí – kopie kvůli X nečeká
            threading.Thread(target=self.report_x, args=(trader.name, signal.mint), daemon=True).start()

    def report_x(self, trader_name: str, mint: str) -> None:
        symbol = self._symbols.get(mint)
        try:
            buzz = self.x.buzz(mint, symbol)
        except Exception as exc:  # běží na pozadí – chyba X nesmí nic shodit
            log.warning("X nejde (%s)", exc)
            return
        top = buzz.top_authors[0] if buzz.top_authors else ("", 0)
        log_signal(self.cfg.state_dir, {"trader": trader_name, "mint": mint, "symbol": symbol or "",
                                        "posts": buzz.posts, "engagement": buzz.engagement,
                                        "top_author": top[0], "top_followers": top[1]})
        self.notifier.send(f"𝕏 {('$' + symbol) if symbol else short(mint)}: {buzz.summary()}")

    def check_liquidity(self, signal: SwapSignal) -> str:
        """Přeskočí token s malou likviditou. Vrací poznámku pro log/oznámení.

        Kupuje-li trader na bonding curve (pump.fun apod.), likvidita se nekontroluje:
        křivka tokeny vždy vykoupí. Jinak se sečte likvidita všech normálních poolů.
        Když DEX Screener nejde nebo token ještě nezná (čerstvý pool), nákup projde –
        zbývá jen test okamžitého prodeje (max_roundtrip_loss_pct) a dopad na cenu.
        U úplně nového malého poolu to nestačí; kdo chce jistotu, nastaví
        require_liquidity_data: true.
        """
        minimum = self.cfg.min_liquidity_usd
        if not self.dex or minimum <= 0:
            return ""
        if signal.bonding_curve:
            return "bonding curve"
        try:
            stats = self.dex.token_stats(signal.mint)
        except DexScreenerError as exc:
            log.warning("DEX Screener nedostupný, likviditu nekontroluji: %s", exc)
            stats, note = None, "likvidita neověřena (DEX Screener nejde)"
        else:
            note = "DEX Screener token nezná"
        if stats is not None and stats.symbol:
            self._symbols[signal.mint] = stats.symbol
        if stats is not None and stats.liquidity_usd is not None:
            if stats.liquidity_usd < minimum:
                raise SkipTrade(
                    f"malá likvidita ${stats.liquidity_usd:,.0f} (minimum ${minimum:,.0f})"
                )
            return f"likvidita ${stats.liquidity_usd:,.0f}"
        if stats is not None:
            note = "likvidita neuvedena"
        if self.cfg.require_liquidity_data:
            raise SkipTrade(f"{note} a require_liquidity_data je zapnuté")
        return note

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
        first_sell = not pos.trader_sold
        pos.trader_sold = True
        pnl = self.sell_position(pos, amount, full_exit, signal, f"{pct:.0f}% pozice tradera")
        if first_sell:
            self.check_quick_dump(trader, pos, signal, pnl)

    def check_quick_dump(self, trader: Trader, pos: Position, signal: SwapSignal, pnl: float | None) -> None:
        """Hlídá tradery, kteří prodávají hned, jak je kopírovači nakoupí.

        Když trader prodá do quick_dump_sec po naší kopii a my na tom proděláme, je to
        „rychlý prodej“. Několik takových z posledních 10 kopií znamená, že na kopírovačích
        vydělává (nebo je pro nás moc rychlý) – bot ho pozastaví."""
        cfg = self.cfg
        sold_at = signal.block_time or self.now()
        quick = pnl is not None and pnl < 0 and sold_at - pos.opened_at <= cfg.quick_dump_sec
        count = self.state.score(trader.name).note_exit(quick)
        if quick:
            log.info("%s prodal %s %.0f s po naší kopii se ztrátou", trader.name, short(pos.mint),
                     sold_at - pos.opened_at)
        if (cfg.max_quick_dumps > 0 and count >= cfg.max_quick_dumps
                and trader.name not in self.state.paused_traders):
            reason = (f"{count}× z posledních 10 kopií prodal do {cfg.quick_dump_sec:g} s po našem nákupu "
                      "a my prodělali (prodává do kopírovačů?)")
            self.state.paused_traders[trader.name] = reason
            self.notifier.send(
                f"⏸️ Pozastavuji kopírování {trader.name}: {reason}. "
                f"Znovu zapnout: zastav bota, python -m copytrader unpause {trader.name}, spusť bota"
            )

    def sell_position(self, pos: Position, amount: int, full_exit: bool,
                      signal: SwapSignal | None, note: str) -> float | None:
        """Prodá `amount` tokenů z pozice a zaúčtuje zisk/ztrátu (kopie i vlastní výstupy).

        Vrací zisk/ztrátu tohoto prodeje v SOL (None, když se nic neprodávalo)."""
        if amount <= 0:
            return None
        fill = self.executor.sell(pos, amount, signal)
        sold = min(fill.token_raw, pos.token_raw)
        closed = full_exit or fill.wallet_empty or sold >= pos.token_raw
        # Při uzavření se započítá celý zbylý náklad – i když v peněžence bylo méně
        # tokenů, než bot evidoval (skluz u nákupu), jinak by ztráta zmizela.
        cost_part = pos.cost_sol if closed else pos.cost_sol * sold / pos.token_raw
        pnl = fill.sol - cost_part
        if fill.wallet_empty and sold == 0:
            note += "; v peněžence nebyly tokeny – zkontroluj ručně"
        pos.token_raw -= sold
        pos.cost_sol -= cost_part
        pos.realized_pnl_sol += pnl
        if closed:
            self.state.positions.pop(pos.mint, None)
            self.remember_closed(pos.mint)
        self.record_pnl(pos.trader, pnl, closed, pos.realized_pnl_sol)

        log_trade(self.cfg.state_dir, {
            "mode": self.cfg.mode, "side": "sell", "trader": pos.trader, "mint": pos.mint,
            "sol": round(fill.sol, 6), "tokens": sold / 10**pos.decimals, "pnl_sol": round(pnl, 6),
            "price_source": fill.price_source, "our_signature": fill.signature or "",
            "trader_signature": signal.signature if signal else "", "note": note,
        })
        sign = "+" if pnl >= 0 else ""
        self.notifier.send(
            f"{'📝 PAPÍROVĚ' if self.cfg.mode == 'paper' else '💸'} Prodáno {short(pos.mint)} "
            f"za {fill.sol:.3f} SOL ({sign}{pnl:.3f} SOL, {note}). Celkem realizováno: "
            f"{self.state.realized_pnl_sol:+.3f} SOL"
        )
        return pnl

    def remember_closed(self, mint: str) -> None:
        """Zapamatuje si prodaný token kvůli rebuy_cooldown_min (staré záznamy zahodí)."""
        now = self.now()
        keep = max(self.cfg.rebuy_cooldown_min * 60, 0)
        self.state.closed_mints = {m: t for m, t in self.state.closed_mints.items() if now - t < keep}
        if keep:
            self.state.closed_mints[mint] = now

    # --- vlastní výstupy: take profit, stop loss, max. doba držení ---------

    def check_exits(self) -> None:
        """Projde otevřené pozice a podle aktuální ceny (Jupiter) případně prodá.

        Doplňuje kopírování prodejů tradera: vybere vklad při take_profit_x, pojistí
        proti propadu (stop_loss_pct, i když bot prodej tradera nezachytí – např. když
        trader tokeny přesune jinam) a zavře zapomenuté pozice (max_hold_hours)."""
        for pos in list(self.state.positions.values()):
            try:
                self._check_exit(pos)
            except SkipTrade as exc:
                self.notifier.send(f"⚠️ Vlastní výstup {short(pos.mint)} se nepovedl: {exc}")
            except Exception as exc:  # jedna pozice nesmí zastavit ostatní
                log.error("Kontrola výstupu %s selhala: %s", short(pos.mint), exc)
            finally:
                self.state.save()

    def _check_exit(self, pos: Position) -> None:
        cfg = self.cfg
        age_h = (self.now() - pos.opened_at) / 3600
        if cfg.max_hold_hours > 0 and age_h >= cfg.max_hold_hours:
            self.notifier.send(f"⌛ {short(pos.mint)} držím {age_h:.0f} h, prodávám (max_hold_hours)")
            self.sell_position(pos, pos.token_raw, True, None, f"max. doba držení {cfg.max_hold_hours:g} h")
            return
        if cfg.take_profit_x <= 0 and cfg.stop_loss_pct <= 0:
            return
        if pos.cost_sol <= 0:
            return
        value = self.executor.position_value_sol(pos)
        if value is None:
            return
        multiple = value / pos.cost_sol
        if cfg.stop_loss_pct > 0 and multiple <= 1 - cfg.stop_loss_pct / 100:
            self.notifier.send(f"🛑 Stop loss {short(pos.mint)}: {(multiple - 1) * 100:+.0f} %, prodávám vše")
            self.sell_position(pos, pos.token_raw, True, None, f"stop loss {(multiple - 1) * 100:+.0f} %")
        elif cfg.take_profit_x > 0 and not pos.take_profit_done and multiple >= cfg.take_profit_x:
            share = cfg.take_profit_sell_pct / 100
            self.notifier.send(
                f"🎯 Take profit {short(pos.mint)}: {multiple:.1f}x, prodávám {cfg.take_profit_sell_pct:g} %"
            )
            full = share >= 0.999
            self.sell_position(pos, pos.token_raw if full else int(pos.token_raw * share), full, None,
                               f"take profit {multiple:.1f}x")
            pos.take_profit_done = True  # až po úspěšném prodeji, jinak se zkusí znovu

    # --- riziko: rug check, denní limit, skóre traderů --------------------

    def day(self) -> str:
        return time.strftime("%Y-%m-%d", time.localtime(self.now()))

    def today_pnl(self) -> float:
        return self.state.daily_pnl_sol.get(self.day(), 0.0)

    def check_rug(self, signal: SwapSignal) -> None:
        if not self.cfg.rug_checks:
            return
        try:  # jedno rychlé opakování – nákup na to čeká
            account = self.rpc.get_account_info(signal.mint, retries=1)
        except RpcError as exc:
            raise SkipTrade(f"rug check nešel ověřit (RPC: {exc})") from exc
        risks = mint_risks(account)
        if risks:
            raise SkipTrade("riziko rug: " + ", ".join(risks))

    def check_holders(self, signal: SwapSignal) -> str:
        """Přeskočí token, kde pár peněženek drží moc velký podíl (můžou kdykoli prodat).

        Potřebuje indexované RPC metody (Helius). Veřejné RPC je odmítá – pak se kontrola
        na 10 minut vypne a nákup projde."""
        limit = self.cfg.max_top10_holders_pct
        if limit <= 0 or self.now() < self._holders_off_until:
            return ""
        try:
            holders, supply = self.rpc.token_holders(signal.mint)
        except (RpcError, KeyError, TypeError, ValueError) as exc:
            self._holders_off_until = self.now() + 600
            log.warning("Držitele nejde zjistit (%s) – na veřejném RPC to nejde, s Helius ano", exc)
            return ""
        pct = top_holders_pct(holders, supply)
        if pct is None:
            return ""
        if pct > limit:
            raise SkipTrade(f"top 10 peněženek drží {pct:.0f} % tokenů (limit {limit:.0f} %)")
        return f"top 10 drží {pct:.0f} %"

    def record_pnl(self, trader_name: str, pnl: float, closed: bool, position_pnl: float) -> None:
        cfg, state = self.cfg, self.state
        state.realized_pnl_sol += pnl
        state.add_daily_pnl(self.day(), pnl)
        score = state.score(trader_name)
        score.pnl_sol += pnl
        if closed:
            score.closed += 1
            score.wins += position_pnl > 0

        if (cfg.trader_max_loss_sol > 0 and trader_name not in state.paused_traders
                and score.pnl_sol - score.loss_base_sol <= -cfg.trader_max_loss_sol):
            reason = (f"kopie ztratily {score.pnl_sol - score.loss_base_sol:+.3f} SOL "
                      f"(limit {cfg.trader_max_loss_sol})")
            state.paused_traders[trader_name] = reason
            self.notifier.send(
                f"⏸️ Pozastavuji kopírování {trader_name}: {reason}. Otevřené pozice dál prodávám s ním. "
                f"Znovu zapnout: zastav bota, python -m copytrader unpause {trader_name}, spusť bota"
            )
        today = self.today_pnl()
        if (cfg.max_daily_loss_sol > 0 and today <= -cfg.max_daily_loss_sol
                and state.daily_limit_notified != self.day()):
            state.daily_limit_notified = self.day()
            self.notifier.send(
                f"🛑 Denní limit ztráty: dnes {today:+.3f} SOL (limit {cfg.max_daily_loss_sol} SOL). "
                "Do půlnoci nové nákupy nekopíruji, prodeje ano."
            )

    # --- smyčka ----------------------------------------------------------

    def run_forever(self) -> None:
        cfg = self.cfg
        names = ", ".join(t.name for t in self.traders)
        self.notifier.send(
            f"🤖 Copytrader běží ({cfg.mode.upper()}) – sleduji: {names}. "
            f"Nákup {cfg.buy_amount_sol} SOL na obchod."
        )
        wake = threading.Event()
        watcher = None
        if cfg.use_websocket:
            watcher = TradeWatcher(cfg.ws_url or ws_url_from_rpc(cfg.rpc_url),
                                   [t.wallet for t in self.traders], wake)
            watcher.start()
        last_exit_check = 0.0
        while True:
            started = self.now()
            wake.clear()
            self.poll_once()
            if self.now() - last_exit_check >= cfg.exit_check_sec:
                self.check_exits()
                last_exit_check = self.now()
            # S websocketem stačí záložní dotaz jednou za čas, probudí nás zpráva o obchodu.
            interval = FALLBACK_POLL_SEC if watcher and watcher.connected else cfg.poll_interval_sec
            interval = min(interval, cfg.exit_check_sec)
            wake.wait(max(0.0, interval - (self.now() - started)))
