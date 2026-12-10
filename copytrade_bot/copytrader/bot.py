"""Hlavní logika: sleduje peněženky traderů a kopíruje jejich nákupy a prodeje."""
from __future__ import annotations

import json
import logging
import signal as signals
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Callable

from .config import Config, Trader, bankroll_warning, risky_settings
from .dexscreener import DexScreener, DexScreenerError
from .executor import PendingTx, Unsellable, BaseExecutor, SkipTrade, SwapFailed
from .liveness import (MIN_CLOCK_SKEW_SEC, SLEEP_DRIFT_SEC, UptimeLog, ping_healthcheck, record_outage,
                       sd_notify, thread_stacks, uptime_summary)
from .notify import Notifier
from .redact import redact
from .parser import LAMPORTS_PER_SOL, SwapSignal, parse_swap, parse_token_outflow, token_balance_changes
from .rpc import RpcError, SolanaRpc, usage_text
from .rugcheck import mint_risks, top_holders_pct
from .state import Position, State, log_trade, migrate_trades
from .watcher import TradeWatcher, ws_url_from_rpc
from .xsignal import XClient, log_signal

log = logging.getLogger("copytrader")

SIGNATURE_PAGE = 100  # getSignaturesForAddress: 100 podpisů stojí stejně jako 25
RECONCILE_MIN_AGE_SEC = 120  # zůstatek tradera kontrolovat až u pozice starší než tohle
RECONCILE_EXIT_PCT = 10  # trader drží nejvýš tolik % = odešel celý
RECONCILE_DROP_PCT = 25  # zůstatek klesl aspoň o tolik % = prodat stejný podíl
# Obchod tradera s blockTime nejvýš o tolik po kontrole zůstatku se bere jako už v ní započtený
# (rozdíl hodin chainu a počítače). Prodej, který tím přehlédneme, zachytí další kontrola.
RECONCILE_CLOCK_SLACK_SEC = 15
# Zahlcená peněženka tradera (flood_max_sig_per_min): rychlost se měří přes posledních
# FLOOD_WINDOW_SEC podle blockTime (s websocketem se bot ptá každých MIN_POLL_GAP_SEC a jeden dotaz
# vidí jen pár podpisů) a posuzuje se až od FLOOD_MIN_SIGS podpisů v tom okně (pár rychlých obchodů
# tradera za sebou není záplava). Zahlcení skončí, když dotazy FLOOD_CLEAR_SEC ukazují pod polovinou
# prahu, a zůstatek tradera, od kterého držíme pozice, se mezitím ověřuje každých
# FLOOD_RECONCILE_SEC (jeho prodeje bot nevidí).
FLOOD_MIN_SIGS = 20
FLOOD_WINDOW_SEC = 60
FLOOD_CLEAR_SEC = 600
FLOOD_RECONCILE_SEC = 30
MIN_POLL_GAP_SEC = 0.5  # i při záplavě zpráv z websocketu se ptát nejvýš 2x za sekundu
JUP_DOWN_ALERT_SEC = 600  # Jupiter tolik s nedal cenu žádné otevřené pozici = oznámení
CLOCK_CHECK_SEC = 6 * 3600  # jak často porovnat hodiny počítače s blockchainem
ALIVE_SAVE_SEC = 60  # jak často uložit state.last_alive (přesnost začátku výpadku)
PING_STALE_SEC = 300  # bez stall_alert_sec: smyčka tolik s bez postupu = nepingovat healthcheck
UPTIME_FLUSH_SEC = 600  # jak často zapsat state/uptime.json
DUPLICATE_WINDOW_SEC = 24 * 3600  # dvojitý nákup hlídat i u pozic uzavřených za tolik s
WATCHDOG_PING_SEC = 1.0  # systemd watchdog nejvýš jednou za sekundu
# Po probuzení websocketem se ptát po poll_interval_sec ještě tolik s (nebo než dotaz najde novou
# transakci): HTTP RPC může obchod vrátit o chvíli později, než ho websocket ohlásil.
WS_WAKE_FAST_SEC = 10.0


def short(mint: str) -> str:
    return f"{mint[:4]}…{mint[-4:]}"


def _g(x: float | None, digits: int = 6):
    """Číslo do trades.csv: prázdné, když není; jinak na `digits` platných číslic (ceny
    memecoinů jsou 1e-7 SOL, pevný počet desetinných míst by je smazal)."""
    return "" if x is None else float(f"{x:.{digits}g}")


def buy_size(cfg: Config, available: float, invested: float) -> float:
    """Kolik SOL dát do dalšího nákupu – nebo SkipTrade s důvodem, proč nekoupit.

    Jako profík: procento z aktuálního kapitálu (volné SOL + vložené), se stropem
    buy_amount_sol. Po ztrátách se sázky samy zmenší. Hlídá i podíl celého účtu v pozicích
    (max_total_pct), absolutní strop (max_total_sol) a rezervu na poplatky (sol_reserve).
    Stejný výpočet používá i příkaz status."""
    equity = available + invested
    if cfg.position_pct <= 0:
        size = cfg.buy_amount_sol
    else:
        size = min(equity * cfg.position_pct / 100, cfg.buy_amount_sol)
        if size < cfg.min_buy_sol:
            raise SkipTrade(
                f"nákup by byl jen {size:.4f} SOL ({cfg.position_pct:g} % z {equity:.3f} SOL), "
                f"pod min_buy_sol {cfg.min_buy_sol:g} – poplatky by sežraly zisk, účet je na to malý"
            )
    if cfg.max_total_pct > 0 and invested + size > equity * cfg.max_total_pct / 100 + 1e-9:
        raise SkipTrade(
            f"v pozicích už je {invested:.3f} SOL, další nákup by přesáhl "
            f"{cfg.max_total_pct:g} % účtu ({equity * cfg.max_total_pct / 100:.3f} SOL)"
        )
    if invested + size > cfg.max_total_sol + 1e-9:
        raise SkipTrade(f"limit celkem {cfg.max_total_sol} SOL v pozicích")
    if available - size < cfg.sol_reserve:
        raise SkipTrade("málo SOL v peněžence")
    return size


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
        mono: Callable[[], float] = time.monotonic,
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
        self._signing = None  # ("buy", údaje) / ("sell", (pozice, full, poznámka, tp)) během swapu
        self._signed_buy: str | None = None
        self._reconcile_off_until = 0.0  # RPC neumí getTokenAccountsByOwner -> chvíli nezkoušet
        self._reconcile_warned = False
        self.skipped_old = 0  # staré transakce bez naší pozice, které jsme ani nestahovali
        self.stop = threading.Event()  # SIGTERM: dokončit rozdělanou práci a skončit
        executor.on_signed = self._on_signed
        # --- hlídání, že bot žije (liveness.py) ---
        self.mono = mono  # monotónní čas: neběží, když počítač spí -> pozná spánek od zaseknutí
        self.uptime = UptimeLog(cfg.state_dir)
        self.step = "start"  # co bot právě dělá (do hlášení o zaseknutí)
        self.beat_wall, self.beat_mono = now(), mono()  # poslední postup práce
        self._health_lock = threading.Lock()
        self._stalled: float | None = None  # beat_mono, u kterého přišlo hlášení o zaseknutí
        self.loop_done_mono: float | None = None  # konec posledního celého kola smyčky (None = ještě žádné)
        self._pending_gap: dict | None = None  # výpadek zjištěný v _beat, vyřídí ho smyčka
        self._watchdog_at = -1e18
        self.rpc_fail_since: float | None = None  # od kdy RPC nejde u žádného tradera
        self.rpc_error = ""
        self._rpc_alerted = False
        self._jup_fail_since: float | None = None  # od kdy Jupiter nedal cenu žádné pozici
        self._jup_alerted = False
        self.tx_processed = 0  # zpracované transakce traderů (pro souhrn po výpadku)
        self.trader_sells_copied = 0
        self.http_get = None  # pro testy: náhrada requests.get u pingu na healthcheck
        self.watcher: TradeWatcher | None = None  # websocket (run_forever)
        self.fast_until: float | None = None  # monotónní čas: do té doby rychlé dotazování po probuzení
        self._budget_logged_day = ""  # den, kdy log už hlásil překročení rpc_daily_budget
        # --- zahlcení peněženek (flood_max_sig_per_min) ---
        self._newest_block_time: dict[str, int] = {}  # wallet -> blockTime nejnovějšího viděného podpisu
        # wallet -> dávky podpisů z posledních FLOOD_WINDOW_SEC: (blockTime začátku, nejnovější, počet)
        self._flood_window: dict[str, list[tuple[int, int, int]]] = {}
        self._incomplete: dict[str, int] = {}  # trader -> kolikrát za sebou nešlo dočíst všechny podpisy
        self._calm_since: dict[str, float] = {}  # zahlcený trader -> od kdy je provoz pod polovinou prahu
        usage = self.rpc_usage
        if usage is not None:  # dnešní počet RPC dotazů pokračuje i po restartu
            usage.restore(cfg.state_dir)

    @property
    def traders(self) -> list[Trader]:
        return [t for t in self.cfg.traders if t.enabled]

    @property
    def rpc_usage(self):
        """Počítadlo RPC dotazů (SolanaRpc.usage); None = RPC ho nemá (testy, jiné klienty)."""
        return getattr(self.rpc, "usage", None)

    def ws_delivering(self) -> bool:
        """Websocket je připojený a prokazatelně doručuje zprávy o obchodech (veřejné RPC
        odběr přijme, ale nic nepošle – tam se na něj spoléhat nejde)."""
        w = self.watcher
        return bool(w is not None and w.connected and w.delivering)

    def poll_interval(self) -> float:
        """Za kolik s se znovu zeptat RPC na transakce traderů. Když websocket doručuje, obchod
        ohlásí hned on a dotaz je jen záloha – stačí jednou za ws_poll_interval_sec (šetří
        kvótu RPC). Když websocket vypadne, hned zpátky na poll_interval_sec."""
        cfg = self.cfg
        if self.fast_until is not None and self.mono() < self.fast_until:
            return cfg.poll_interval_sec  # websocket právě ohlásil obchod, RPC ho ještě nemusí vracet
        if cfg.ws_poll_interval_sec > 0 and self.ws_delivering():
            return max(cfg.poll_interval_sec, cfg.ws_poll_interval_sec)
        return cfg.poll_interval_sec

    def rpc_usage_text(self) -> str:
        usage = self.rpc_usage
        return usage_text(usage.today() if usage is not None else None, self.cfg.rpc_daily_budget)

    def check_rpc_budget(self) -> bool:
        """Jednou za den do logu, když počet RPC dotazů přešel rpc_daily_budget (Telegram to
        ukáže heartbeat). Vrací True, když právě zapsal."""
        usage, budget = self.rpc_usage, self.cfg.rpc_daily_budget
        if usage is None or budget <= 0 or self._budget_logged_day == self.day():
            return False
        calls = usage.today()
        if calls <= budget:
            return False
        self._budget_logged_day = self.day()
        log.warning("RPC dotazů dnes už %d – nad denním rozpočtem %d (rpc_daily_budget). Dotazování teď "
                    "každých %g s%s", calls, budget, self.poll_interval(),
                    " (websocket doručuje)" if self.ws_delivering() else " (websocket nedoručuje)")
        return True

    # --- sledování -------------------------------------------------------

    def poll_once(self) -> tuple[int, int]:
        """Projde nové transakce všech traderů. Vrací (ok, failed): u kolika traderů se
        dotaz povedl / nepovedl – když nejde žádný, nefunguje RPC (oznámení v _after_poll)."""
        ok = failed = 0
        self._forget_unfollowed_floods()
        for trader in self.traders:
            if self.stop.is_set():
                break
            self._beat(f"sledování {trader.name}")
            try:
                self._poll_trader(trader)
                ok += 1
            except Exception as exc:  # jeden trader nesmí shodit celého bota
                failed += 1
                self.rpc_error = redact(exc)[:200]
                log.error("Chyba při sledování %s: %s", trader.name, exc)
        return ok, failed

    def _new_signatures(self, trader: Trader, last: str) -> tuple[list[dict], bool]:
        """Všechny transakce tradera novější než `last` (od nejnovější), po stránkách.

        Vrací (seznam, complete). complete=False: po výpadku jich bylo víc než
        catchup_max_pages stránek a ty nejstarší chybí."""
        sigs: list[dict] = []
        before = None
        for _ in range(max(1, self.cfg.catchup_max_pages)):
            kwargs = {"before": before} if before else {}
            page = self.rpc.signatures_for_address(trader.wallet, limit=SIGNATURE_PAGE, until=last, **kwargs)
            sigs.extend(page)
            if len(page) < SIGNATURE_PAGE:
                return sigs, True
            before = page[-1]["signature"]
        return sigs, False

    def _sig_rate(self, trader: Trader, sigs: list[dict], complete: bool) -> tuple[float | None, int]:
        """Kolik podpisů za minutu peněženka dostává za posledních FLOOD_WINDOW_SEC (podle blockTime)
        a kolik jich v tom okně je. Dávka, která sahá až k minulému dotazu, začíná posledním viděným
        podpisem a navazuje na dřívější dávky; jinak (výpadek, chybějící stránky) okno začíná znovu.
        Bez nových podpisů = 0. None = čas neznámý."""
        wallet = trader.wallet
        newest = sigs[0].get("blockTime") if sigs else None
        prev = self._newest_block_time.get(wallet) if complete else None
        if newest:
            self._newest_block_time[wallet] = newest
        if not sigs:
            return 0.0, 0
        start = prev if prev is not None else sigs[-1].get("blockTime")
        if not newest or not start:
            self._flood_window.pop(wallet, None)
            return None, len(sigs)
        window = self._flood_window.get(wallet, []) if prev is not None else []
        window = [b for b in window if b[1] >= newest - FLOOD_WINDOW_SEC]
        window.append((start, newest, len(sigs)))
        self._flood_window[wallet] = window
        count = sum(b[2] for b in window)
        return count * 60 / max(1, newest - window[0][0]), count

    def _check_flood(self, trader: Trader, sigs: list[dict], complete: bool) -> bool:
        """Hlídání zahlcené peněženky – ještě před stahováním transakcí. Zahlcená = víc podpisů za
        minutu než flood_max_sig_per_min, nebo dvakrát za sebou víc nových podpisů, než jde dočíst.
        Pak bot nákupy od tradera nekopíruje a jeho transakce nestahuje (každá by stála dotaz a
        zdržela kopírování ostatních traderů). Skončí, když 10 min všechny dotazy ukazují pod
        polovinou prahu. Oznámení jen při změně. Vrací True = transakce teď nestahovat."""
        limit, name = self.cfg.flood_max_sig_per_min, trader.name
        if limit <= 0:  # hlídání vypnuté (i když bylo zahlcení uložené dřív)
            if self.state.flooded_traders.pop(name, None) is not None:
                self.state.save()
            return False
        rate, count = self._sig_rate(trader, sigs, complete)
        streak = 0 if complete else self._incomplete.get(name, 0) + 1
        self._incomplete[name] = streak
        flooded = self.state.flooded_traders.get(name)
        if flooded is None:
            if rate is not None and count >= FLOOD_MIN_SIGS and rate > limit:
                why = f"~{rate:.0f} podpisů za minutu, práh flood_max_sig_per_min {limit:g}"
            elif streak >= 2:
                why = (f"dvakrát za sebou víc než {self.cfg.catchup_max_pages * SIGNATURE_PAGE} "
                       "nových transakcí")
            else:
                return False
            self.state.flooded_traders[name] = {"since": self.now(), "rate": round(rate or 0.0, 1)}
            self._calm_since.pop(name, None)
            self.state.save()
            self._notify_flood(trader, why)
            return True
        if complete and rate is not None and rate < limit / 2:
            calm = self._calm_since.setdefault(name, self.now())
            if self.now() - calm >= FLOOD_CLEAR_SEC:
                del self.state.flooded_traders[name]
                self._calm_since.pop(name, None)
                self.state.save()
                self.notifier.send(f"✅ {name}: zahlcení skončilo ({FLOOD_CLEAR_SEC // 60} min pod "
                                   f"{limit / 2:g} podpisů za minutu) – zase kopíruji jeho obchody.")
                return False
        else:
            self._calm_since.pop(name, None)
        if rate is not None:
            flooded["rate"] = round(rate, 1)
        return True

    def _forget_unfollowed_floods(self) -> None:
        """Zahlcení vypnutého nebo z configu odebraného tradera zapomenout: bot ho nesleduje, tak se
        o konci záplavy nedozví. Když ho uživatel zase zapne, posoudí se znovu od prvního dotazu."""
        followed = {t.name for t in self.traders}
        gone = [name for name in self.state.flooded_traders if name not in followed]
        for name in gone:
            del self.state.flooded_traders[name]
            self._calm_since.pop(name, None)
            log.info("%s už nesleduji – zahlcení zapomenuto", name)
        if gone:
            self.state.save()

    def _notify_flood(self, trader: Trader, why: str) -> None:
        msg = (f"🌊 {trader.name}: peněženku zahlcují cizí transakce ({why}). Nákupy od něj nekopíruji "
               "a jeho transakce nestahuji, ať nezdržuje kopírování ostatních traderů. Až zahlcení "
               f"{FLOOD_CLEAR_SEC // 60} min ustane, ozvu se. Když to potrvá, vypni ho v configu "
               "(enabled: false) – websocket kvůli němu bota pořád budí a stojí to dotazy na RPC.")
        held = sorted({p.mint for p in self.state.positions.values() if p.trader == trader.name})
        if held:
            tokens = ", ".join(short(m) for m in held)
            reason = self._reconcile_unavailable()
            if reason:
                msg += (f" Jeho prodeje teď nevidím a ověřit zůstatek nejde ({reason}) – pozice {tokens} "
                        "chrání jen stop-loss, take-profit a max_hold_hours, zkontroluj je ručně.")
            else:
                msg += (f" Jeho prodeje teď nevidím – u pozic {tokens} ověřuji jeho zůstatek každých "
                        f"{FLOOD_RECONCILE_SEC} s.")
        self.notifier.send(msg)

    def reconcile_flooded(self) -> None:
        """Zahlcený trader, od kterého držíme pozice: jeho prodeje bot nevidí, tak častěji ověřit
        jeho zůstatek (jen s Helius RPC, viz reconcile_trader)."""
        for trader in self.traders:
            if self.stop.is_set():
                return
            if trader.name not in self.state.flooded_traders:
                continue
            try:
                self.reconcile_trader(trader)
            except Exception as exc:  # jeden trader nesmí shodit ostatní
                log.error("Kontrola zůstatku %s selhala: %s", trader.name, exc)

    def _held_mints(self, trader: Trader) -> set[str]:
        """Tokeny, které držíme (nebo kupujeme) jako kopii tohoto tradera."""
        mints = {m for m, p in self.state.positions.items() if p.trader == trader.name}
        mints.update(b.get("mint") for b in self.state.pending_buys.values()
                     if b.get("trader") == trader.name and b.get("mint"))
        return mints

    def _poll_trader(self, trader: Trader) -> bool:
        """Zpracuje nové transakce tradera. Vrací True, když po výpadku proběhla i kontrola
        zůstatku (reconcile_trader)."""
        last = self.state.last_signatures.get(trader.wallet)
        if last is None:
            sigs = self.rpc.signatures_for_address(trader.wallet, limit=SIGNATURE_PAGE)
            if sigs:
                # První spuštění: starou historii nekopírujeme, začínáme od teď.
                self.state.last_signatures[trader.wallet] = sigs[0]["signature"]
                self.state.save()
                log.info("Sleduji %s (%s)", trader.name, trader.wallet)
            return False
        if self.cfg.flood_max_sig_per_min > 0 and trader.name in self.state.flooded_traders:
            # Zahlcený: jen nejnovější stránka – na rychlost a posun kurzoru stačí.
            sigs = self.rpc.signatures_for_address(trader.wallet, limit=SIGNATURE_PAGE, until=last)
            complete = len(sigs) < SIGNATURE_PAGE
        else:
            sigs, complete = self._new_signatures(trader, last)
        if self._check_flood(trader, sigs, complete):
            # Zahlcený: žádnou transakci nestahovat (ani úspěšnou), jen posunout kurzor.
            if sigs:
                self.state.last_signatures[trader.wallet] = sigs[0]["signature"]
                self.state.save()
            return False
        if not sigs:
            return False

        skipped_old = 0
        for item in reversed(sigs):  # od nejstarší
            if self.stop.is_set():  # zbytek dočte po restartu (last_signatures je uložené)
                return False
            sig = item["signature"]
            self._beat(f"transakce {trader.name} {sig[:8]}")
            self.tx_processed += 1
            if item.get("err") is None:
                held = self._held_mints(trader)
                block_time = item.get("blockTime")
                if not held and block_time and self.now() - block_time > self.cfg.max_copy_delay_sec:
                    # Od tradera nic nedržíme a na kopírování nákupu je pozdě – getTransaction ušetřit.
                    skipped_old += 1
                else:
                    tx = self.rpc.get_transaction(sig)
                    if tx:
                        self._handle_tx(trader, tx, sig, held)
            self.state.last_signatures[trader.wallet] = sig
            self.state.save()
        self.skipped_old += skipped_old
        if skipped_old:
            log.info("%s: %d starých transakcí přeskočeno bez stažení (nic od něj nedržíme)",
                     trader.name, skipped_old)
        if complete:
            return False
        held = sorted({p.mint for p in self.state.positions.values() if p.trader == trader.name})
        limit = self.cfg.catchup_max_pages * SIGNATURE_PAGE
        if not held:
            log.warning("%s: po výpadku víc než %d nových transakcí, nejstarší nedohledány "
                        "(nic od něj nedržíme)", trader.name, limit)
            return False
        head = f"⚠️ {trader.name}: po výpadku víc než {limit} nových transakcí, nejstarší nedohledány."
        reason = self._reconcile_unavailable()
        if reason:  # kontrolu zůstatku nejde udělat – neslibovat ji, ať pozici zkontroluje sám
            self.notifier.send(f"{head} Jestli ještě drží naše tokeny, ověřit nejde ({reason}) – "
                               f"zkontroluj ručně: {', '.join(short(m) for m in held)}")
            return True
        self.notifier.send(f"{head} Kontroluji, jestli ještě drží naše tokeny: "
                           f"{', '.join(short(m) for m in held)}")
        _, reason, unchecked = self._reconcile(trader, poll=False)
        if unchecked:
            self.notifier.send(f"⚠️ {trader.name}: zůstatek tradera nejde ověřit ({reason}) – "
                               f"zkontroluj ručně: {', '.join(short(m) for m in unchecked)}")
        return True

    def _handle_tx(self, trader: Trader, tx: dict, sig: str, held: set[str]) -> None:
        signal = parse_swap(tx, trader.wallet, sig)
        if signal:
            self.handle(trader, signal)
            return
        if not held:
            return
        # Není to obchod za SOL/USDC, ale pohnul se token, který od tradera držíme.
        for mint, fraction, post, decimals in parse_token_outflow(tx, trader.wallet, held):
            self.handle(trader, SwapSignal(
                side="sell", wallet=trader.wallet, mint=mint, signature=sig, block_time=tx.get("blockTime"),
                token_amount_raw=0, decimals=decimals, quote="SOL", quote_amount=0.0,
                sell_fraction=fraction, trader_balance_after=post, outflow=True,
            ))
        for mint, (pre, post, _) in token_balance_changes(tx, trader.wallet, held).items():
            pos = self.state.positions.get(mint)
            if (post > pre and pos is not None and pos.trader == trader.name  # přikoupil jinak než za SOL/USDC
                    and not self._before_reconcile(pos, tx.get("blockTime"))):
                pos.trader_token_raw, pos.reconciled_balance, pos.reconcile_retry_balance = post, None, None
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
        detect_delay = self.now() - signal.block_time if signal.block_time else None
        x_profile = f" · https://x.com/{trader.x}" if trader.x else ""
        self.notifier.send(
            f"🟢 {trader.name} KOUPIL {short(signal.mint)} za {signal.quote_amount:.3f} {signal.quote}\n"
            f"https://dexscreener.com/solana/{signal.mint}\n"
            f"X: https://x.com/search?q={signal.mint}&f=live{x_profile}"
        )
        self._refresh_trader_balance(trader, signal)

        if self.state.halted:
            raise SkipTrade(f"nákupy jsou zastavené ({self.state.halted}), "
                            "pokračovat: python -m copytrader resume")
        if trader.name in self.state.paused_traders:
            raise SkipTrade(f"trader je pozastavený ({self.state.paused_traders[trader.name]})")
        if trader.name in self.state.flooded_traders:
            raise SkipTrade("peněženku tradera zahlcují cizí transakce – nákupy od něj nekopíruji, "
                            "dokud zahlcení neskončí")
        if cfg.max_daily_loss_sol > 0 and self.today_pnl() <= -cfg.max_daily_loss_sol:
            raise SkipTrade(
                f"denní limit ztráty {cfg.max_daily_loss_sol} SOL dosažen ({self.today_pnl():+.3f} SOL), "
                "dnes už nekupuji"
            )
        if signal.block_time and self.now() - signal.block_time > cfg.max_copy_delay_sec:
            raise SkipTrade(f"obchod je starší než {cfg.max_copy_delay_sec:.0f} s")
        self.check_trader_size(signal)
        if signal.mint in self.state.positions or any(
                b["mint"] == signal.mint for b in self.state.pending_buys.values()):
            raise SkipTrade("tento token už držíme")
        if (cfg.copy_first_buy_only
                and signal.trader_pre_raw > signal.token_amount_raw * cfg.first_buy_pre_tolerance_pct / 100):
            held_pct = signal.trader_pre_raw / signal.token_amount_raw * 100
            raise SkipTrade(f"trader token už držel (před nákupem {held_pct:.0f} % tohoto nákupu) – dokupuje, "
                            "kopíruji jen jeho první nákup (copy_first_buy_only)")
        self.check_reentry(trader, signal)
        closed_at = self.state.closed_mints.get(signal.mint)
        if cfg.rebuy_cooldown_min > 0 and closed_at and self.now() - closed_at < cfg.rebuy_cooldown_min * 60:
            raise SkipTrade(
                f"token jsme prodali před {(self.now() - closed_at) / 60:.0f} min, znovu nekupuji "
                f"(rebuy_cooldown_min {cfg.rebuy_cooldown_min:g})"
            )
        if len(self.state.positions) + len(self.state.pending_buys) >= cfg.max_open_positions:
            raise SkipTrade(f"limit {cfg.max_open_positions} otevřených pozic")
        available = self.executor.available_sol()
        self.check_drawdown(available)  # pojistka účtu má přednost (a hlášku) před „účet je malý“
        size = self.trade_size(available)

        self.check_rug(signal)
        holders = self.check_holders(signal)
        liquidity = self.check_liquidity(signal)

        lamports = int(size * LAMPORTS_PER_SOL)
        ctx = {"mint": signal.mint, "trader": trader.name, "decimals": signal.decimals, "lamports": lamports,
               "trader_sig": signal.signature, "note": "; ".join(n for n in (liquidity, holders) if n),
               "trader_balance_after": signal.trader_balance_after,
               # pro deník obchodů (i když se nákup potvrdí až později)
               "trader_price_sol": self._trader_price(signal), "detect_delay_s": detect_delay,
               "trader_block_time": signal.block_time}
        self._signing, self._signed_buy = ("buy", ctx), None
        try:
            fill = self.executor.buy(signal, lamports)
        except PendingTx as exc:  # odešlo, ale nevíme, jestli prošlo – rozhodne se v check_exits
            entry = self.state.pending_buys.pop(self._signed_buy, None) if self._signed_buy else None
            self.state.pending_buys[exc.sig] = dict(entry or {}, **ctx, sig=exc.sig, before=exc.before,
                                                    out_raw=exc.out_raw, at=exc.at)
            raise
        except SkipTrade as exc:  # neodešlo, nebo na chainu definitivně selhalo – nic nesledovat
            if self._signed_buy:
                self.state.pending_buys.pop(self._signed_buy, None)
            if isinstance(exc, SwapFailed):
                self._book_failed_swap(trader.name, signal.mint, "buy", exc, None)
            raise
        finally:
            self._signing = None
        if self._signed_buy:  # hotovo – už není nepotvrzený
            self.state.pending_buys.pop(self._signed_buy, None)
        if fill.token_raw <= 0:
            raise SkipTrade("nákup nevrátil žádné tokeny")
        self.open_position(trader.name, signal.mint, signal.decimals, fill, signal.signature,
                           "; ".join(n for n in (liquidity, holders) if n), liquidity,
                           trader_balance=signal.trader_balance_after, trader_price=ctx["trader_price_sol"],
                           detect_delay=detect_delay, trader_block_time=signal.block_time)

    def check_trader_size(self, signal: SwapSignal) -> None:
        """min_trader_buy_sol: malé („testovací“) nákupy tradera nekopírovat. Nákup za USDC/USDT se
        přepočítá aktuální cenou SOL; když ji Jupiter nedá, nákup projde."""
        cfg = self.cfg
        if signal.sol_amount is not None:
            if signal.sol_amount < cfg.min_trader_buy_sol:
                raise SkipTrade(f"trader dal jen {signal.sol_amount:.3f} SOL (min {cfg.min_trader_buy_sol})")
            return
        sol_usd = self._sol_usd() if signal.quote in ("USDC", "USDT") else None
        if sol_usd and signal.quote_amount / sol_usd < cfg.min_trader_buy_sol:
            raise SkipTrade(f"trader dal jen {signal.quote_amount:.2f} {signal.quote} "
                            f"(≈ {signal.quote_amount / sol_usd:.3f} SOL, min {cfg.min_trader_buy_sol})")

    def _exit_key(self, trader: Trader, mint: str) -> str:
        return f"{trader.name}:{mint}"

    def check_reentry(self, trader: Trader, signal: SwapSignal) -> None:
        """Trader se vrací do tokenu, který před chvílí celý prodal: do trader_reentry_block_min
        takový nákup nekopírovat (prodej jeho „výstupu“ nemusí být konec – viz TRADERS.md, Cented)."""
        block = self.cfg.trader_reentry_block_min
        exited = self.state.trader_exits.get(self._exit_key(trader, signal.mint))
        if block <= 0 or exited is None:
            return
        ago = (signal.block_time or self.now()) - exited
        if ago < block * 60:
            raise SkipTrade(f"trader token celý prodal před {max(0.0, ago) / 60:.0f} min a vrací se – návrat "
                            f"nekopíruji (trader_reentry_block_min {block:g})")
        log.info("%s se vrací do %s po %.0f min (po trader_reentry_block_min)", trader.name,
                 short(signal.mint), ago / 60)

    def _remember_trader_exit(self, trader: Trader, signal: SwapSignal) -> None:
        """Trader prodal celou pozici (i token, který nekopírujeme) – pro check_reentry."""
        block = self.cfg.trader_reentry_block_min
        if block <= 0 or signal.sell_fraction < 0.99:
            return
        now = self.now()
        self.state.trader_exits = {k: t for k, t in self.state.trader_exits.items() if now - t < block * 60}
        self.state.trader_exits[self._exit_key(trader, signal.mint)] = signal.block_time or now

    def _refresh_trader_balance(self, trader: Trader, signal: SwapSignal) -> None:
        """Trader přikoupil token, který od něj už držíme (nebo kupujeme): zapamatovat jeho nový
        zůstatek dřív, než nákup přeskočí „tento token už držíme“ – jinak by kontrola
        zůstatku nepoznala, že pak prodal i přikoupené."""
        if signal.trader_balance_after is None:
            return
        pos = self.state.positions.get(signal.mint)
        if pos is not None and pos.trader == trader.name and not self._before_reconcile(pos, signal.block_time):
            pos.trader_token_raw, pos.reconciled_balance = signal.trader_balance_after, None
            pos.reconcile_retry_balance = None
        for info in self.state.pending_buys.values():
            if info.get("mint") == signal.mint and info.get("trader") == trader.name:
                info["trader_balance_after"] = signal.trader_balance_after

    def open_position(self, trader_name: str, mint: str, decimals: int, fill, trader_sig: str,
                      note: str = "", liquidity: str = "", late: bool = False,
                      trader_balance: int | None = None, trader_price: float | None = None,
                      detect_delay: float | None = None, trader_block_time: float | None = None) -> None:
        cfg = self.cfg
        duplicate = self._is_duplicate(trader_sig)
        existing = self.state.positions.get(mint)
        if duplicate and existing is not None:
            # Druhý nákup stejného tokenu na stejný signál: tokeny přičíst k pozici, ať o ně
            # bot nepřijde (přepsáním by zapomněl první nákup).
            existing.token_raw += fill.token_raw
            existing.cost_sol += fill.sol
            existing.initial_cost_sol = (existing.initial_cost_sol or 0.0) + fill.sol
            log_trade(cfg.state_dir, {
                "mode": cfg.mode, "side": "buy", "trader": trader_name, "mint": mint,
                "sol": round(fill.sol, 6), "tokens": fill.token_raw / 10**decimals, "pnl_sol": "",
                "price_source": fill.price_source, "our_signature": fill.signature or "",
                "trader_signature": trader_sig, "note": "DVOJITÝ NÁKUP – přičteno k pozici",
                **self._ledger("buy", existing, "pending_late" if late else "copy", fill, fill.token_raw,
                               trader_block_time, detect_delay),
            })
            self._report_duplicate(trader_name, mint, trader_sig)
            return
        pos = self.state.positions[mint] = Position(
            mint=mint,
            trader=trader_name,
            token_raw=fill.token_raw,
            decimals=decimals,
            cost_sol=fill.sol,
            opened_at=self.now(),
            entry_signature=fill.signature,
            trader_entry_signature=trader_sig,
            trader_token_raw=trader_balance,
            trader_price_sol=trader_price,
            detect_delay_s=None if detect_delay is None else round(detect_delay, 1),
            initial_cost_sol=fill.sol,
        )
        self.state.score(trader_name).copied += 1
        log_trade(cfg.state_dir, {
            "mode": cfg.mode, "side": "buy", "trader": trader_name, "mint": mint,
            "sol": round(fill.sol, 6), "tokens": fill.token_raw / 10**decimals,
            "pnl_sol": "", "price_source": fill.price_source, "our_signature": fill.signature or "",
            "trader_signature": trader_sig,
            "note": "; ".join(n for n in (
                "" if fill.premium_pct is None else f"{fill.premium_pct:+.0f}% vs trader", note,
                getattr(fill, "note", ""), "potvrzeno později" if late else "") if n),
            **self._ledger("buy", pos, "pending_late" if late else "copy", fill, fill.token_raw,
                           trader_block_time, detect_delay),
        })
        tag = "📝 PAPÍROVĚ" if cfg.mode == "paper" else "💸"
        premium = "" if fill.premium_pct is None else f", cena {fill.premium_pct:+.0f} % oproti traderovi"
        liq = f", {liquidity}" if liquidity else ""
        later = " – nákup nakonec prošel" if late else ""
        self.notifier.send(
            f"{tag} Koupeno {short(mint)} za {fill.sol:.3f} SOL (kopie {trader_name}{premium}{liq}){later}"
        )
        if self.x and not late:  # až po nákupu a na pozadí – kopie kvůli X nečeká
            threading.Thread(target=self.report_x, args=(trader_name, mint), daemon=True).start()
        if duplicate:
            self._report_duplicate(trader_name, mint, trader_sig)

    def _is_duplicate(self, trader_sig: str) -> bool:
        """Na tenhle obchod tradera už bot koupil (otevřená pozice, nebo uzavřená za 24 h).
        Prázdný podpis (nákup potvrzený později ze starší verze stavu) se nehodnotí."""
        if not trader_sig:
            return False
        if any(p.trader_entry_signature == trader_sig for p in self.state.positions.values()):
            return True
        closed = self.state.recent_entry_sigs.get(trader_sig)
        return closed is not None and self.now() - closed < DUPLICATE_WINDOW_SEC

    def _report_duplicate(self, trader_name: str, mint: str, trader_sig: str) -> None:
        self.state.duplicates += 1
        self.notifier.send(f"❗ Dvojitý nákup na stejný signál ({trader_name}, {short(mint)}, obchod "
                           f"{trader_sig[:12]}…) – zastav bota a prověř. Nové nákupy zastavuji.")
        self.halt(f"dvojitý nákup na stejný signál ({short(mint)})")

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
        self._remember_trader_exit(trader, signal)
        pos = self.state.positions.get(signal.mint)
        if not pos or pos.trader != trader.name:
            pending = next((b for b in self.state.pending_buys.values()
                            if b.get("mint") == signal.mint and b.get("trader") == trader.name), None)
            if pending is not None:  # náš nákup ještě čeká na potvrzení – prodej si zapamatovat
                pending["trader_remaining"] = pending.get("trader_remaining", 1.0) * (1 - signal.sell_fraction)
                pending.setdefault("trader_sold_at", signal.block_time or self.now())
                if signal.trader_balance_after is not None:
                    pending["trader_balance_after"] = signal.trader_balance_after
                verb = "POSLAL PRYČ (převod/výměna)" if signal.outflow else "PRODAL"
                self.notifier.send(
                    f"🔴 {trader.name} {verb} {signal.sell_fraction * 100:.0f} % {short(signal.mint)} – "
                    "náš nákup ještě čeká na potvrzení, prodám hned, jak projde"
                )
                return
            log.debug("%s prodal %s, ale tuto pozici nekopírujeme", trader.name, short(signal.mint))
            return

        if signal.signature and (signal.signature == pos.pending_trader_sig
                                 or signal.signature in pos.trader_sell_sigs):
            log.info("Prodej tradera %s už je zpracovaný (po restartu) – nekopíruji podruhé", signal.signature[:12])
            return
        if self._covered_by_reconcile(pos, signal):
            # Tenhle pokles už prodala kontrola zůstatku (prodej se jen později objevil v historii).
            pos.remember_trader_sell(signal.signature)
            log.info("Prodej tradera %s už prodala kontrola zůstatku – nekopíruji podruhé", signal.signature[:12])
            return
        if signal.trader_balance_after is not None:
            pos.trader_token_raw, pos.reconcile_retry_balance = signal.trader_balance_after, None
        pct = signal.sell_fraction * 100
        if signal.outflow:
            self.notifier.send(f"🔴 {trader.name} poslal {pct:.0f} % {short(signal.mint)} pryč bez prodeje "
                               "(převod/výměna) – prodávám stejný podíl")
            note = f"{pct:.0f}% pozice tradera – trader tokeny přesunul/vyměnil mimo SOL/USDC"
        else:
            self.notifier.send(f"🔴 {trader.name} PRODAL {pct:.0f} % pozice {short(signal.mint)}")
            note = f"{pct:.0f}% pozice tradera"
        full_exit = signal.sell_fraction >= 0.99
        fraction = signal.sell_fraction
        if not full_exit and pos.retry_sell_fraction > 0:  # předchozí podíl tradera se ještě neprodal
            fraction = 1 - (1 - pos.retry_sell_fraction) * (1 - fraction)
            note += f" + {pos.retry_sell_fraction * 100:.0f}% z dřívějšího neprošlého prodeje"
        pos.retry_sell_fraction = 0.0  # celý odchod ho pokryje (exit_requested), jinak je v `fraction`
        amount = pos.token_raw if full_exit else int(pos.token_raw * fraction)
        if not pos.trader_sold:  # první prodej tradera: vyhodnotí se, až se náš prodej zaúčtuje
            pos.trader_sold, pos.dump_check_pending = True, True
            pos.trader_sold_at = signal.block_time or self.now()
        if full_exit:  # kdyby náš prodej selhal, check_exits ho zkusí znovu
            pos.exit_requested = True
        reason = "outflow" if signal.outflow else "copy" if full_exit else "partial_copy"
        try:
            pnl = self.sell_position(pos, amount, full_exit, signal, note,
                                     fraction=None if full_exit else fraction, reason=reason)
        except PendingTx:  # odešlo – o výsledku rozhodne check_exits
            self.trader_sells_copied += 1
            raise
        except SkipTrade as exc:
            if full_exit:  # exit_requested: check_exits to zkusí znovu
                raise
            # Část: zapamatovat si podíl tradera, jinak by se už neprodal (kontrola zůstatku
            # vidí u tradera stejný zůstatek, jaký čeká, a exit_requested je jen pro celý odchod).
            pos.retry_sell_fraction = fraction
            raise SkipTrade(f"{exc} – prodej {fraction * 100:.0f} % pozice zkusím znovu při další "
                            "kontrole výstupů") from exc
        self.trader_sells_copied += 1
        if pnl is None and pos.dump_check_pending:  # nebylo co prodat – vyhodnotit hned
            pos.dump_check_pending = False
            self.check_quick_dump(trader.name, pos, pos.trader_sold_at or self.now(), None)

    def check_quick_dump(self, trader_name: str, pos: Position, sold_at: float, pnl: float | None) -> None:
        """Hlídá tradery, kteří prodávají hned, jak je kopírovači nakoupí.

        Když trader prodá do quick_dump_sec po naší kopii a my na tom proděláme, je to
        „rychlý prodej“. Několik takových z posledních 10 kopií znamená, že na kopírovačích
        vydělává (nebo je pro nás moc rychlý) – bot ho pozastaví."""
        cfg = self.cfg
        quick = pnl is not None and pnl < 0 and sold_at - pos.opened_at <= cfg.quick_dump_sec
        count = self.state.score(trader_name).note_exit(quick)
        if quick:
            log.info("%s prodal %s %.0f s po naší kopii se ztrátou", trader_name, short(pos.mint),
                     sold_at - pos.opened_at)
        if (cfg.max_quick_dumps > 0 and count >= cfg.max_quick_dumps
                and trader_name not in self.state.paused_traders):
            reason = (f"{count}× z posledních 10 kopií prodal do {cfg.quick_dump_sec:g} s po našem nákupu "
                      "a my prodělali (prodává do kopírovačů?)")
            self.state.paused_traders[trader_name] = reason
            self.notifier.send(
                f"⏸️ Pozastavuji kopírování {trader_name}: {reason}. "
                f"Znovu zapnout: python -m copytrader unpause {trader_name}"
            )

    def sell_position(self, pos: Position, amount: int, full_exit: bool, signal: SwapSignal | None,
                      note: str, tp: bool = False, fraction: float | None = None,
                      reason: str = "copy") -> float | None:
        """Prodá `amount` tokenů z pozice a zaúčtuje zisk/ztrátu (kopie i vlastní výstupy).
        reason = proč (sloupec reason v trades.csv, viz state.TRADE_REASONS).

        Vrací zisk/ztrátu tohoto prodeje v SOL (None, když se nic neprodávalo)."""
        detect_delay = self.now() - signal.block_time if signal and signal.block_time else None
        if pos.pending_sig:  # nejdřív vyřešit předchozí nepotvrzený prodej, ať neprodáme dvakrát
            self.resolve_pending_sell(pos)
            if pos.mint not in self.state.positions:
                return None
            # Podíl tradera počítat ze zbytku po předchozím prodeji, ne ze staré velikosti pozice.
            amount = (pos.token_raw if full_exit else
                      int(pos.token_raw * fraction) if fraction is not None else min(amount, pos.token_raw))
        if amount <= 0:
            return None
        trader_sig = signal.signature if signal else ""
        self._signing = ("sell", (pos, full_exit, note, tp, trader_sig))
        try:
            fill = self.executor.sell(pos, amount, signal)
        except PendingTx as exc:
            pos.pending_sig, pos.pending_at = exc.sig, exc.at
            pos.pending_before, pos.pending_amount, pos.pending_out_sol = exc.before, exc.amount, exc.out_sol
            pos.pending_full, pos.pending_note, pos.pending_tp = full_exit, note, tp
            pos.pending_trader_sig = trader_sig
            raise
        except SkipTrade as exc:  # neodešlo, nebo na chainu selhalo – nic nečeká
            pos.pending_sig, pos.pending_trader_sig = None, ""
            if isinstance(exc, SwapFailed):
                self._book_failed_swap(pos.trader, pos.mint, "sell", exc, pos)
            raise
        finally:
            self._signing = None
        pos.pending_sig, pos.pending_trader_sig = None, ""
        pos.remember_trader_sell(trader_sig)
        if tp:
            pos.take_profit_done = True
        return self._book_sell(pos, fill, full_exit, signal.signature if signal else "", note,
                               reason=reason, signal=signal, detect_delay=detect_delay)

    def resolve_pending_sell(self, pos: Position) -> bool:
        """Rozhodne o odeslaném, ale nepotvrzeném prodeji. PendingTx = pořád nevíme.
        Vrací True = zaúčtováno, False = neprošel (selhal nebo vypršel)."""
        fill = self.executor.resolve_pending_sell(pos)  # může vyhodit PendingTx
        sig, full, note, tp = pos.pending_sig, pos.pending_full, pos.pending_note, pos.pending_tp
        trader_sig, pos.pending_sig, pos.pending_trader_sig = pos.pending_trader_sig, None, ""
        pos.remember_trader_sell(trader_sig)  # i neprošlý – prodej tradera už nekopírovat podruhé
        if fill is None or (fill.token_raw <= 0 and not fill.wallet_empty):
            log.info("Nepotvrzený prodej %s neprošel", (sig or "")[:12])
            return False
        if tp:
            pos.take_profit_done = True
        self._book_sell(pos, fill, full, "", f"{note} (potvrzeno později)", reason="pending_late")
        return True

    def _book_sell(self, pos: Position, fill, full_exit: bool, trader_sig: str, note: str,
                   reason: str = "copy", signal: SwapSignal | None = None,
                   detect_delay: float | None = None) -> float:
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
        pos.exit_failures, pos.next_exit_try, pos.unsellable_since = 0, 0.0, None
        if closed:
            self.state.positions.pop(pos.mint, None)
            self.remember_closed(pos.mint, pos.trader_entry_signature or "")
            self.executor.after_close(pos.mint)
        self.record_pnl(pos.trader, pnl, closed, pos.realized_pnl_sol)
        if pos.dump_check_pending:  # první prodej tradera z téhle pozice – byl to „rychlý prodej“?
            pos.dump_check_pending = False
            self.check_quick_dump(pos.trader, pos, pos.trader_sold_at or self.now(), pnl)

        log_trade(self.cfg.state_dir, {
            "mode": self.cfg.mode, "side": "sell", "trader": pos.trader, "mint": pos.mint,
            "sol": round(fill.sol, 6), "tokens": sold / 10**pos.decimals, "pnl_sol": round(pnl, 6),
            "price_source": fill.price_source, "our_signature": fill.signature or "",
            "trader_signature": trader_sig, "note": "; ".join(n for n in (note, getattr(fill, "note", "")) if n),
            **self._ledger("sell", pos, reason, fill, sold, signal.block_time if signal else None,
                           detect_delay, trader_exit=self._trader_price(signal) if signal else None),
        })
        sign = "+" if pnl >= 0 else ""
        self.notifier.send(
            f"{'📝 PAPÍROVĚ' if self.cfg.mode == 'paper' else '💸'} Prodáno {short(pos.mint)} "
            f"za {fill.sol:.3f} SOL ({sign}{pnl:.3f} SOL, {note}). Celkem realizováno: "
            f"{self.state.realized_pnl_sol:+.3f} SOL"
        )
        return pnl

    def _book_failed_swap(self, trader_name: str, mint: str, side: str, exc: SwapFailed,
                          pos: Position | None) -> None:
        """Swap selhal, ale poplatek se zaplatil (papír: paper_tx_cost_sol): zaúčtovat ho jako
        realizovanou ztrátu (denní limit, ztráta tradera, status) a zapsat do deníku, ať
        trades.csv a „Realizovaný zisk/ztráta“ sedí s papírovým zůstatkem."""
        fee = getattr(exc, "fee_sol", None)
        if not fee or fee <= 0:
            return
        if pos is not None:
            pos.realized_pnl_sol -= fee
        self.record_pnl(trader_name, -fee, False, 0.0)
        log_trade(self.cfg.state_dir, {
            "mode": self.cfg.mode, "side": side, "trader": trader_name, "mint": mint, "sol": 0,
            "tokens": 0, "pnl_sol": round(-fee, 6), "price_source": "failed", "our_signature": "",
            "trader_signature": "", "note": str(exc)[:300],
            "position_id": pos.position_id if pos is not None else "", "reason": "failed_swap",
            "trader_price_sol": _g(pos.trader_price_sol) if pos is not None else "",
            "sol_usd": _g(self._sol_usd(), 5), "fee_sol": _g(fee),
        })

    def remember_closed(self, mint: str, trader_sig: str = "") -> None:
        """Zapamatuje si prodaný token kvůli rebuy_cooldown_min a podpis nákupu tradera kvůli
        odhalení dvojitého nákupu (24 h). Staré záznamy zahodí."""
        now = self.now()
        keep = max(self.cfg.rebuy_cooldown_min * 60, 0)
        self.state.closed_mints = {m: t for m, t in self.state.closed_mints.items() if now - t < keep}
        if keep:
            self.state.closed_mints[mint] = now
        self.state.recent_entry_sigs = {s: t for s, t in self.state.recent_entry_sigs.items()
                                        if now - t < DUPLICATE_WINDOW_SEC}
        if trader_sig:
            self.state.recent_entry_sigs[trader_sig] = now

    # --- vlastní výstupy: take profit, stop loss, max. doba držení ---------

    def check_exits(self) -> None:
        """Projde otevřené pozice a podle aktuální ceny (Jupiter) případně prodá.

        Doplňuje kopírování prodejů tradera: vybere vklad při take_profit_x, pojistí
        proti propadu (stop_loss_pct, i když bot prodej tradera nezachytí – např. když
        trader tokeny přesune jinam), zavře zapomenuté pozice (max_hold_hours), dokončí
        prodej po traderovi, který předtím selhal, a vyřeší nepotvrzené transakce."""
        self.resolve_pending_buys()
        for pos in list(self.state.positions.values()):
            if self.stop.is_set():
                return
            if pos.mint not in self.state.positions or self.now() < pos.next_exit_try:
                continue
            self._beat(f"výstup {short(pos.mint)}")
            try:
                self._check_exit(pos)
            except PendingTx as exc:
                log.info("%s: %s", short(pos.mint), exc)
            except SkipTrade as exc:
                self._exit_failed(pos, exc)
            except Exception as exc:  # jedna pozice nesmí zastavit ostatní
                log.error("Kontrola výstupu %s selhala: %s", short(pos.mint), exc)
                self._exit_failed(pos, exc, notify=False)
            finally:
                self.state.save()
        self._check_jupiter_down()

    def _exit_failed(self, pos: Position, exc: Exception, notify: bool = True) -> None:
        """Prodej nevyšel: další pokus až po prodlevě (1, 2, 4 … max 60 min), oznámení jen poprvé."""
        pos.exit_failures += 1
        delay = min(60 * 2 ** (pos.exit_failures - 1), 3600)
        pos.next_exit_try = self.now() + delay
        if isinstance(exc, Unsellable):
            if pos.unsellable_since is None:
                pos.unsellable_since = self.now()
        elif isinstance(exc, SwapFailed):  # Jupiter nabídku dal – token prodat jde, jen swap nevyšel
            pos.unsellable_since = None
        if notify and pos.exit_failures == 1:
            self.notifier.send(f"⚠️ Vlastní výstup {short(pos.mint)} se nepovedl: {exc}. Zkusím to znovu.")

    def _check_exit(self, pos: Position) -> None:
        cfg = self.cfg
        if pos.pending_sig:
            if not self.resolve_pending_sell(pos):
                # Selhal / vypršel: další pokus až po prodlevě (jinak by každých 15 s šel nový
                # swap a každý by platil poplatek), oznámení jen poprvé.
                self._exit_failed(pos, SwapFailed("předchozí prodej neprošel (selhal na chainu nebo vypršel)"))
                return
            if pos.mint not in self.state.positions:
                return
        if (pos.unsellable_since is not None and cfg.write_off_hours > 0
                and self.now() - pos.unsellable_since >= cfg.write_off_hours * 3600):
            try:  # naposledy ověřit, že token opravdu nejde prodat
                value = self.executor.position_value_sol(pos)
            except Unsellable:
                self.write_off(pos)
                return
            if value is None:  # Jupiter teď neodpovídá – odpis počká
                return
            pos.unsellable_since = None  # zase prodat jde
        if pos.exit_requested:
            self.sell_position(pos, pos.token_raw, True, None, "prodej po traderovi (opakovaný pokus)",
                               reason="retry")
            return
        if pos.retry_sell_fraction > 0:  # částečný prodej po traderovi předtím selhal
            fraction = pos.retry_sell_fraction
            try:
                self.sell_position(pos, int(pos.token_raw * fraction), False, None,
                                   f"{fraction * 100:.0f}% pozice – prodej po traderovi (opakovaný pokus)",
                                   fraction=fraction, reason="retry")
            except PendingTx:  # odešlo – po potvrzení by se jinak prodalo podruhé
                pos.retry_sell_fraction = 0.0
                raise
            pos.retry_sell_fraction = 0.0
            return
        age_h = (self.now() - pos.opened_at) / 3600
        if cfg.max_hold_hours > 0 and age_h >= cfg.max_hold_hours:
            self.sell_position(pos, pos.token_raw, True, None,
                               f"⌛ max. doba držení {cfg.max_hold_hours:g} h (max_hold_hours)", reason="max_hold")
            return
        if cfg.take_profit_x <= 0 and cfg.stop_loss_pct <= 0 and cfg.write_off_hours <= 0:
            return
        if pos.cost_sol <= 0:
            return
        value = self.executor.position_value_sol(pos)  # Unsellable = Jupiter token neprodá
        if value is None:
            if self._jup_fail_since is None:
                self._jup_fail_since = self.now()
            return
        self._price_ok()
        pos.unsellable_since = None  # cena se dá zjistit = token je prodejný
        multiple = value / pos.cost_sol
        if cfg.stop_loss_pct > 0 and multiple <= 1 - cfg.stop_loss_pct / 100:
            self.sell_position(pos, pos.token_raw, True, None, f"🛑 Stop loss {(multiple - 1) * 100:+.0f} %",
                               reason="stop_loss")
        elif cfg.take_profit_x > 0 and not pos.take_profit_done and multiple >= cfg.take_profit_x:
            share = cfg.take_profit_sell_pct / 100
            full = share >= 0.999
            self.sell_position(pos, pos.token_raw if full else int(pos.token_raw * share), full, None,
                               f"🎯 Take profit {multiple:.1f}x, prodáno {cfg.take_profit_sell_pct:g} %", tp=True,
                               reason="take_profit")
        else:  # zdravá pozice, nic se neprodává: starší chyby už nezvyšují prodlevu příští chyby
            pos.exit_failures, pos.next_exit_try = 0, 0.0

    def write_off(self, pos: Position) -> None:
        """Token Jupiter dlouho neprodá (rug, vytažená likvidita) – odepsat jako ztrátu, ať
        pozice neblokuje limity. Tokeny zůstanou v peněžence."""
        pnl = -pos.cost_sol
        pos.realized_pnl_sol += pnl
        self.state.positions.pop(pos.mint, None)
        self.remember_closed(pos.mint, pos.trader_entry_signature or "")
        self.record_pnl(pos.trader, pnl, True, pos.realized_pnl_sol)
        if pos.dump_check_pending:
            pos.dump_check_pending = False
            self.check_quick_dump(pos.trader, pos, pos.trader_sold_at or self.now(), pnl)
        note = (f"neprodejné {self.cfg.write_off_hours:g} h – odepsáno jako ztráta, "
                "tokeny zůstaly v peněžence")
        log_trade(self.cfg.state_dir, {
            "mode": self.cfg.mode, "side": "sell", "trader": pos.trader, "mint": pos.mint, "sol": 0,
            "tokens": 0, "pnl_sol": round(pnl, 6), "price_source": "write-off", "our_signature": "",
            "trader_signature": "", "note": note, "position_id": pos.position_id, "reason": "write_off",
            "trader_price_sol": _g(pos.trader_price_sol), "sol_usd": _g(self._sol_usd(), 5),
        })
        self.notifier.send(f"🪦 {short(pos.mint)}: {note} ({pnl:+.3f} SOL)")

    def resolve_pending_buys(self) -> None:
        for sig, info in list(self.state.pending_buys.items()):
            try:
                fill = self.executor.resolve_pending_buy(info)
            except PendingTx:
                continue
            except Exception as exc:
                log.warning("Nepotvrzený nákup %s nejde ověřit: %s", sig[:12], exc)
                continue
            self.state.pending_buys.pop(sig, None)
            if fill is None or fill.token_raw <= 0:
                self.notifier.send(f"ℹ️ Nákup {short(info['mint'])} ({sig[:12]}…) neprošel, nic se nekoupilo")
                continue
            self.open_position(info["trader"], info["mint"], info["decimals"], fill, info.get("trader_sig", ""),
                               info.get("note", ""), late=True, trader_balance=info.get("trader_balance_after"),
                               trader_price=info.get("trader_price_sol"), detect_delay=info.get("detect_delay_s"),
                               trader_block_time=info.get("trader_block_time"))
            pos = self.state.positions.get(info["mint"])
            remaining = info.get("trader_remaining")
            if pos is not None and remaining is not None:  # trader mezitím prodával
                pos.trader_sold, pos.dump_check_pending = True, True
                pos.trader_sold_at = info.get("trader_sold_at") or self.now()
                if remaining <= 0.01:
                    pos.exit_requested = True  # prodá se hned v check_exits
                else:
                    try:
                        self.sell_position(pos, int(pos.token_raw * (1 - remaining)), False, None,
                                           f"{(1 - remaining) * 100:.0f}% pozice tradera (prodal, než se náš nákup potvrdil)",
                                           reason="partial_copy")
                    except SkipTrade as exc:
                        log.warning("Dorovnání prodeje tradera %s: %s", short(info["mint"]), exc)
                        if not isinstance(exc, PendingTx) and info["mint"] in self.state.positions:
                            pos.retry_sell_fraction = 1 - remaining  # prodá check_exits (reason retry)
            self.state.save()

    # --- kontrola zůstatku tradera: prodej, který jsme neviděli ------------

    def reconcile_all(self) -> None:
        for trader in self.traders:
            if self.stop.is_set():
                return
            try:
                self.reconcile_trader(trader)
            except Exception as exc:  # jeden trader nesmí shodit ostatní
                log.error("Kontrola zůstatku %s selhala: %s", trader.name, exc)

    def reconcile_trader(self, trader: Trader, poll: bool = True) -> int:
        """Ověří na chainu, že trader tokeny našich pozic od něj ještě drží. Když ne (prodal
        jinde, přesunul je, nebo jsme byli offline a prodej nezachytili), prodá stejný podíl
        (sell_on_leader_exit: false = jen ohlásí). Vrací počet pozic, kde trader odešel.

        Volá se každých trader_reconcile_min minut a hned po výpadku (víc transakcí, než se
        dalo dočíst). Potřebuje getTokenAccountsByOwner – veřejné RPC ho odmítá, pak se kontrola
        na hodinu vypne (funguje s Helius). Pozice s nepotvrzeným prodejem nebo už prodávané
        (exit_requested) a pozice mladší než 2 min přeskočí. poll=True: nejdřív načíst nové
        transakce tradera, ať se prodej, který už v historii je, nezapočítá dvakrát."""
        return self._reconcile(trader, poll)[0]

    def _reconcile_unavailable(self) -> str:
        """Proč kontrola zůstatku tradera teď neběží ("" = běží)."""
        if self.cfg.trader_reconcile_min <= 0:
            return "kontrola zůstatku je vypnutá, trader_reconcile_min: 0"
        if self.now() < self._reconcile_off_until:
            return "potřebuje Helius RPC – veřejné RPC zůstatek tradera nezjistí"
        return ""

    def _reconcile(self, trader: Trader, poll: bool = True) -> tuple[int, str, list[str]]:
        """reconcile_trader, navíc vrací, které tokeny ověřit nešlo a proč (po výpadku se to hlásí)."""
        reason = self._reconcile_unavailable()
        if reason:
            return 0, reason, []

        def candidates() -> list[Position]:
            return [p for p in self.state.positions.values()
                    if p.trader == trader.name and not p.pending_sig and not p.exit_requested
                    and self.now() - p.opened_at >= RECONCILE_MIN_AGE_SEC]

        if not candidates():
            return 0, "", []
        if poll and self._poll_trader(trader):
            return 0, "", []  # po výpadku už kontrolu udělal _poll_trader
        acted, unchecked, reason = 0, [], ""
        todo = candidates()
        for i, pos in enumerate(todo):
            if self.stop.is_set():
                break
            self._beat(f"zůstatek {trader.name} {short(pos.mint)}")
            try:
                balance = self.rpc.get_token_balance(trader.wallet, pos.mint, retries=1)
            except RpcError as exc:
                if exc.unsupported:
                    self._reconcile_off_until = self.now() + 3600
                    if not self._reconcile_warned:
                        self._reconcile_warned = True
                        log.warning("Kontrola zůstatku tradera potřebuje Helius RPC (veřejné RPC "
                                    "getTokenAccountsByOwner odmítá) – zkusím to znovu za hodinu")
                    unchecked += [p.mint for p in todo[i:]]
                    return acted, self._reconcile_unavailable(), unchecked
                log.warning("Zůstatek %s u %s teď nejde zjistit: %s", short(pos.mint), trader.name, exc)
                unchecked.append(pos.mint)
                reason = reason or f"RPC teď neodpovídá: {exc}"
                continue
            except Exception as exc:  # nečekaný tvar odpovědi
                log.warning("Zůstatek %s u %s nejde přečíst: %s", short(pos.mint), trader.name, exc)
                unchecked.append(pos.mint)
                reason = reason or f"nečekaná odpověď RPC: {exc}"
                continue
            if self._reconcile_position(trader, pos, int(balance)):
                acted += 1
            self.state.save()
        return acted, reason, unchecked

    def _before_reconcile(self, pos: Position, block_time: float | None) -> bool:
        """Obchod tradera proběhl ještě před kontrolou zůstatku, která z pozice prodávala –
        její zůstatek ho už obsahuje (jen se později objevil v historii)."""
        return (pos.reconciled_at is not None and bool(block_time)
                and block_time <= pos.reconciled_at + RECONCILE_CLOCK_SLACK_SEC)

    def _covered_by_reconcile(self, pos: Position, signal: SwapSignal) -> bool:
        """Prodej tradera, který už prodala kontrola zůstatku: proběhl před ní a skončil na
        zůstatku, který viděla, nebo vyšším. Pozdější prodej je nový, i když skončí výš (trader
        mezitím tokeny dostal); prodej pod tu úroveň v ní započtený být nemohl. Bez času (obchod
        bez blockTime, pozice ze starší verze bota) rozhoduje jen úroveň zůstatku."""
        if (pos.reconciled_balance is None or signal.trader_balance_after is None
                or signal.trader_balance_after < pos.reconciled_balance):
            return False
        return pos.reconciled_at is None or not signal.block_time or self._before_reconcile(pos, signal.block_time)

    def _mark_reconciled(self, pos: Position, balance: int) -> None:
        """Kontrola zůstatku prodala (nebo prodej odeslala): nový základ a dedupe pozdních prodejů."""
        pos.trader_token_raw, pos.reconciled_balance = balance, balance
        pos.reconciled_at, pos.reconcile_retry_balance = self.now(), None

    def _reconcile_position(self, trader: Trader, pos: Position, balance: int) -> bool:
        known = pos.trader_token_raw
        if known is None:
            if balance > 0:  # starší pozice bez údaje: zapamatovat si, kolik drží teď
                pos.trader_token_raw = balance
                return False
            fraction = 1.0  # nedrží nic – od nás koupený token prodal/přesunul celý
        elif balance >= known:
            if balance > known:  # přikoupil (obchod, který jsme nepoznali) – nový základ
                pos.trader_token_raw, pos.reconciled_balance, pos.reconcile_retry_balance = balance, None, None
            return False
        else:
            fraction = 1 - balance / known
        full = known is None or balance * 100 <= known * RECONCILE_EXIT_PCT
        if not full and fraction * 100 < RECONCILE_DROP_PCT:
            return False  # malý pokles – počká na jeho prodej, nebo se sečte s dalším
        if full:
            fraction = 1.0
        # Opakovaný pokus o prodej, který minule selhal (zůstatek od té doby neklesl dál).
        retry = pos.reconcile_retry_balance is not None and balance >= pos.reconcile_retry_balance
        if retry and self.now() < pos.next_exit_try:
            return False  # po chybě počkat (prodleva jako u vlastních výstupů)
        held_pct = 0 if known is None else balance / known * 100
        if retry:
            log.info("%s: opakuji prodej %.0f %% po kontrole zůstatku %s", short(pos.mint), fraction * 100,
                     trader.name)
        else:
            self.state.score(trader.name).missed_exits += 1
            log.warning("missed_exit: %s %s drží %.0f %% (bylo %s, je %d)", trader.name, pos.mint, held_pct,
                        known, balance)
        if not self.cfg.sell_on_leader_exit:
            pos.trader_token_raw, pos.reconcile_retry_balance = balance, None
            self.notifier.send(
                f"❗ {trader.name} už drží jen {held_pct:.0f} % {short(pos.mint)}, ale prodej jsem neviděl "
                "(prodej jinde, přesun, nebo jsem byl offline). Neprodávám (sell_on_leader_exit: false) – "
                "zkontroluj pozici sám."
            )
            return True
        if not retry:
            self.notifier.send(
                f"❗ {trader.name} už drží jen {held_pct:.0f} % {short(pos.mint)}, ale prodej jsem neviděl "
                "(prodej jinde, přesun, nebo jsem byl offline) – prodávám stejný podíl."
            )
        if not pos.trader_sold:
            pos.trader_sold, pos.dump_check_pending = True, True
            pos.trader_sold_at = self.now()
        if full:  # celý odchod: kdyby prodej selhal, check_exits ho zkusí znovu (exit_requested)
            self._mark_reconciled(pos, balance)
            pos.exit_requested = True
        else:  # část: základ se posune až po prodeji, jinak by se neúspěšný prodej už nezopakoval
            pos.reconcile_retry_balance = balance
        self.state.save()
        try:
            if full:
                pnl = self.sell_position(pos, pos.token_raw, True, None,
                                         "trader token už nedrží (prodej jsme nezachytili)", reason="missed_exit")
            else:
                pnl = self.sell_position(pos, int(pos.token_raw * fraction), False, None,
                                         f"{fraction * 100:.0f}% pozice – trader drží méně (prodej jsme nezachytili)",
                                         fraction=fraction, reason="missed_exit")
        except PendingTx as exc:  # odešlo – o výsledku rozhodne check_exits
            log.info("%s: %s", short(pos.mint), exc)
            if not full:
                self._mark_reconciled(pos, balance)
            return True
        except Exception as exc:
            if not isinstance(exc, SkipTrade):
                log.error("Prodej %s po kontrole zůstatku selhal: %s", short(pos.mint), exc)
            if full:
                self._exit_failed(pos, exc, notify=isinstance(exc, SkipTrade))
            else:
                self._exit_failed(pos, exc, notify=False)
                if not retry:
                    self.notifier.send(
                        f"⚠️ Prodej {fraction * 100:.0f} % {short(pos.mint)} po kontrole zůstatku se nepovedl: "
                        f"{exc}. Zkusím to znovu při další kontrole zůstatku tradera "
                        f"(nejdřív za {max(self.cfg.trader_reconcile_min, (pos.next_exit_try - self.now()) / 60):g} min)."
                    )
            return True
        if not full:
            self._mark_reconciled(pos, balance)
        if pnl is None and pos.dump_check_pending:  # nebylo co prodat – vyhodnotit hned
            pos.dump_check_pending = False
            self.check_quick_dump(trader.name, pos, pos.trader_sold_at or self.now(), None)
        return True

    # --- riziko: rug check, denní limit, skóre traderů --------------------

    def day(self) -> str:
        return time.strftime("%Y-%m-%d", time.localtime(self.now()))

    def today_pnl(self) -> float:
        return self.state.daily_pnl_sol.get(self.day(), 0.0)

    # --- deník obchodů (trades.csv) -------------------------------------

    def _trader_price(self, signal: SwapSignal | None) -> float | None:
        """Cena tradera v SOL za token (i při platbě v USDC). Chyba deník nesmí shodit."""
        if signal is None or signal.token_amount_raw <= 0:
            return None
        try:
            return self.executor.trader_price_sol(signal)
        except Exception as exc:
            log.debug("Cenu tradera nejde zjistit: %s", exc)
            return None

    def _sol_usd(self) -> float | None:
        """Cena SOL v USD pro daně (Jupiter, cache 60 s). Když nejde, prázdné."""
        try:
            return float(self.executor.jup.sol_price_usd())
        except Exception as exc:
            log.debug("Cenu SOL v USD nejde zjistit: %s", exc)
            return None

    def _ledger(self, side: str, pos: Position, reason: str, fill, token_raw: int,
                trader_time: float | None, detect_delay: float | None,
                trader_exit: float | None = None) -> dict:
        """Strukturované sloupce trades.csv k nákupu/prodeji (viz README, Deník obchodů).

        Ceny jsou bez poplatku transakce (fee_sol je zvlášť), sol je s ním. quoted_out/filled_out:
        nákup = tokeny, prodej = SOL; slippage_pct = o kolik % méně, než slibovala nabídka
        (papír: první nabídka vs. nabídka po paper_fill_delay_sec)."""
        tokens = token_raw / 10**pos.decimals
        fee = getattr(fill, "fee_sol", None)
        gross = fill.sol - (fee or 0.0) if side == "buy" else fill.sol + (fee or 0.0)
        our_price = gross / tokens if tokens > 0 and gross > 0 else None
        quoted = getattr(fill, "quoted_out", None)
        if side == "buy":
            quoted = None if quoted is None else quoted / 10**pos.decimals
            filled = tokens
        else:
            filled = gross
        # skluz jen tam, kde je skutečný výsledek známý (ne odhad podle nabídky)
        # (papír: jen když druhá kotace po paper_fill_delay_sec opravdu proběhla)
        measured = getattr(fill, "slippage_measured", True) and (
            fill.price_source == "chain" or (side == "buy" and fill.price_source == "balance")
            or (not self.cfg.is_live and fill.price_source == "jupiter"))
        slippage = (quoted - filled) / quoted * 100 if quoted and measured else None
        trader_price = pos.trader_price_sol
        premium = (our_price / trader_price - 1) * 100 if side == "buy" and our_price and trader_price else None
        gap = (our_price / trader_exit - 1) * 100 if our_price and trader_exit else None
        end = getattr(fill, "block_time", None) or (None if self.cfg.is_live else self.now())
        fill_delay = end - trader_time if end and trader_time else None
        return {
            "position_id": pos.position_id, "reason": reason,
            "trader_price_sol": _g(trader_price), "our_price_sol": _g(our_price),
            "premium_pct": _g(premium, 4), "quoted_out": _g(quoted, 9), "filled_out": _g(filled, 9),
            "slippage_pct": _g(slippage, 4),
            "detect_delay_s": "" if detect_delay is None else round(detect_delay, 1),
            "fill_delay_s": "" if fill_delay is None else round(fill_delay, 1),
            "sol_usd": _g(self._sol_usd(), 5), "fee_sol": _g(fee),
            "trader_exit_price_sol": _g(trader_exit), "exit_gap_pct": _g(gap, 4),
        }

    def _on_signed(self, sig: str, info: dict) -> None:
        """Transakce je podepsaná a za chvíli odejde: zapsat ji do state.json hned teď.
        Když bot spadne nebo se restartuje během čekání na potvrzení (až 90 s), po startu
        ji najde: nákup v pending_buys (nekoupí podruhé), prodej v pending_sig pozice."""
        ctx = self._signing
        if ctx is None:
            return
        if ctx[0] == "buy":
            self.state.pending_buys[sig] = dict(ctx[1], sig=sig, before=info.get("before", 0),
                                                out_raw=info.get("out_raw", 0), at=info.get("at", time.time()))
            self._signed_buy = sig
        else:
            pos, full, note, tp, trader_sig = ctx[1]
            pos.pending_sig, pos.pending_at = sig, info.get("at", time.time())
            pos.pending_trader_sig = trader_sig
            pos.pending_before, pos.pending_amount = info.get("before", 0), info.get("amount", 0)
            pos.pending_out_sol = info.get("out_sol", 0.0)
            pos.pending_full, pos.pending_note, pos.pending_tp = full, note, tp
        self.state.save()

    def trade_size(self, available: float) -> float:
        return buy_size(self.cfg, available, self.state.invested_sol)

    def sizing_text(self) -> str:
        cfg = self.cfg
        if cfg.position_pct <= 0:
            return f"Nákup {cfg.buy_amount_sol:g} SOL na obchod."
        total = f", v pozicích max {cfg.max_total_pct:g} % účtu" if cfg.max_total_pct > 0 else ""
        return (f"Nákup {cfg.position_pct:g} % účtu na obchod (max {cfg.buy_amount_sol:g} SOL, "
                f"min {cfg.min_buy_sol:g} SOL){total}.")

    def check_drawdown(self, available: float) -> None:
        """Pojistka celého účtu: když kapitál (volné SOL + vložené v pozicích) klesne o víc
        než max_drawdown_pct od startu, bot přestane kupovat. Prodeje běží dál."""
        limit = self.cfg.max_drawdown_pct
        equity = available + self.state.invested_sol
        if self.state.start_equity is None:
            self.state.start_equity = equity
        if limit <= 0 or not self.state.start_equity:
            return
        drop = (1 - equity / self.state.start_equity) * 100
        if drop >= limit:
            if not self.state.drawdown_notified:
                self.state.drawdown_notified = True
                self.notifier.send(
                    f"🧯 Pojistka: kapitál klesl o {drop:.0f} % ({self.state.start_equity:.3f} → {equity:.3f} SOL, "
                    f"limit {limit:g} %). Nové nákupy zastaveny, prodeje běží. Než budeš pokračovat, "
                    "zastav se a vyhodnoť to (python -m copytrader status). Pokračovat: python -m copytrader reset-equity"
                )
            raise SkipTrade(f"pojistka: kapitál klesl o {drop:.0f} % (limit {limit:g} %)")

    def heartbeat(self) -> str:
        """Pravidelná zpráva, že bot žije (na serveru jinak nepoznáš, že spadl)."""
        s = self.state
        msg = (f"💓 Bot běží ({self.cfg.mode}). Pozic {len(s.positions)}, vloženo {s.invested_sol:.3f} SOL. "
               f"Dnes {self.today_pnl():+.3f} SOL, celkem {s.realized_pnl_sol:+.3f} SOL.")
        if s.paused_traders:
            msg += " Pozastavení: " + ", ".join(s.paused_traders) + "."
        followed = {t.name for t in self.traders}
        flooded = [name for name in s.flooded_traders if name in followed]
        if flooded:
            msg += " Zahlcení (nákupy nekopíruji): " + ", ".join(flooded) + "."
        if s.halted:
            msg += f" Nákupy zastavené: {s.halted}."
        self.flush_uptime()
        msg += "\n" + self.uptime_text()
        ws = " (websocket doručuje)" if self.ws_delivering() else ""
        msg += f"\n{self.rpc_usage_text()}. Dotazování každých {self.poll_interval():g} s{ws}."
        self.notifier.send(msg)
        return msg

    def uptime_text(self) -> str:
        missed = sum(sc.missed_exits for sc in self.state.trader_stats.values())
        return uptime_summary(self.cfg.state_dir, missed, self.state.duplicates, now=self.now())

    def halt(self, reason: str) -> bool:
        """Zastaví nové nákupy (prodeje a výstupy běží dál). Vydrží restart, zruší ho až
        `python -m copytrader resume`. Vrací False, když už zastavené bylo."""
        if self.state.halted:
            return False
        self.state.halted = reason or "ručně"
        self.state.save()
        self.notifier.send(f"⛔ Nákupy zastaveny: {self.state.halted}. Prodeje a výstupy běží dál. "
                           "Pokračovat: python -m copytrader resume")
        return True

    def startup_notices(self) -> list[str]:
        """Upozornění při startu: obnova stavu ze zálohy, zastavené nákupy, odvážné nastavení."""
        notes = []
        if self.state.recovery_note:
            notes.append(self.state.recovery_note)
            self.state.recovery_note = ""  # jen jednou
        if self.state.halted:
            notes.append(f"⛔ Nákupy jsou zastavené ({self.state.halted}), prodeje běží. "
                         "Pokračovat: python -m copytrader resume")
        risky = risky_settings(self.cfg)
        if risky:
            notes.append("⚠️ Tvoje nastavení je odvážnější než doporučené: " + ", ".join(risky)
                         + ". Viz config.example.yaml a README (Velikost pozic).")
        bankroll = bankroll_warning(self.cfg)
        if bankroll:  # samostatně – risky_settings paper_start_sol neuvádí
            notes.append(bankroll)
        moved = migrate_trades(self.cfg.state_dir)
        if moved:
            notes.append(f"📒 trades.csv má starý formát – přesunut do {moved.name}. Nové obchody jdou do nového "
                         "trades.csv s víc sloupci (position_id, reason, skluz, zpoždění, poplatek). Papír teď "
                         "plní realističtěji (zpožděná kotace, vyšší poplatek) – měření papíru začíná znovu, "
                         "starší papírové výsledky s novými nesrovnávej.")
        return notes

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
        except RpcError as exc:
            if not exc.unsupported:  # Helius to umí, jen teď nestíhá – radši nekoupit naslepo
                raise SkipTrade(f"držitele teď nejde ověřit ({exc})") from exc
            if self._holders_off_until == 0:
                log.warning("Držitele nejde zjistit (%s) – veřejné RPC to neumí, s Helius ano. "
                            "Kontrola držitelů je vypnutá.", exc)
            self._holders_off_until = self.now() + 3600
            return ""
        except (KeyError, TypeError, ValueError) as exc:  # nečekaný tvar odpovědi
            log.warning("Držitele nejde přečíst (%s), kontrolu teď přeskakuji", exc)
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
                f"Znovu zapnout: python -m copytrader unpause {trader_name}"
            )
        today = self.today_pnl()
        if (cfg.max_daily_loss_sol > 0 and today <= -cfg.max_daily_loss_sol
                and state.daily_limit_notified != self.day()):
            state.daily_limit_notified = self.day()
            self.notifier.send(
                f"🛑 Denní limit ztráty: dnes {today:+.3f} SOL (limit {cfg.max_daily_loss_sol} SOL). "
                "Do půlnoci nové nákupy nekopíruji, prodeje ano."
            )

    # --- hlídání, že bot žije ----------------------------------------------

    def _beat(self, step: str) -> None:
        """Bot pokročil v práci (volá se ve smyčce, u každé transakce a pozice). Pozná výpadek
        od minulého postupu (spánek počítače, zaseknutí) a pingne systemd watchdog."""
        now, mono = self.now(), self.mono()
        wall_gap, mono_gap = now - self.beat_wall, mono - self.beat_mono
        self.beat_wall, self.beat_mono, self.step = now, mono, step
        self.state.last_alive = now
        if mono - self._watchdog_at >= WATCHDOG_PING_SEC:
            self._watchdog_at = mono
            sd_notify("WATCHDOG=1")
        with self._health_lock:
            stalled, self._stalled = self._stalled, None
        gap_sec = self.cfg.gap_alert_sec
        if gap_sec > 0 and wall_gap > gap_sec:
            slept = wall_gap - mono_gap > SLEEP_DRIFT_SEC
            gap = self._pending_gap
            if gap is None:
                self._pending_gap = {"start": now - wall_gap, "end": now, "cause": "sleep" if slept else "stall",
                                     "stalled": stalled is not None}
            else:  # dva výpadky před vyřízením – sloučit
                gap["end"] = now
                gap["stalled"] = gap["stalled"] or stalled is not None
                if slept:
                    gap["cause"] = "sleep"
        elif stalled is not None:
            self.notifier.send(f"✅ Bot zase běží (zaseknutí {mono_gap / 60:.0f} min).")

    def _loop_done(self) -> None:
        """Celé kolo smyčky (sledování, výstupy, kontrola zůstatků) doběhlo bez pádu."""
        self.loop_done_mono = self.mono()

    def ping_stale_sec(self) -> float:
        """Po kolika s bez postupu smyčky přestat pingovat healthcheck. Nezávisí na tom, jestli je
        zpráva o zaseknutí vypnutá (stall_alert_sec: 0) – zaseknutý bot pingovat nesmí nikdy."""
        if self.cfg.stall_alert_sec > 0:
            return self.cfg.stall_alert_sec
        cfg = self.cfg
        slowest_poll = max(cfg.poll_interval_sec, cfg.ws_poll_interval_sec)  # websocket doručuje
        return max(PING_STALE_SEC, 3 * min(slowest_poll, cfg.exit_check_sec))

    def check_stall(self) -> bool:
        """Volá vlákno hlídače: smyčka stojí déle než stall_alert_sec (monotónní čas – spánek
        počítače se nepočítá) -> jednou oznámit a zapsat do logu, kde vlákna stojí.
        Návrat ohlásí _beat. Vrací True, když právě oznámil."""
        limit = self.cfg.stall_alert_sec
        if limit <= 0:
            return False
        beat = self.beat_mono
        stuck = self.mono() - beat
        with self._health_lock:
            if stuck <= limit or self._stalled is not None:
                return False
            self._stalled = beat
        log.error("Bot se zasekl %.0f s (poslední krok: %s). Kde stojí vlákna:\n%s", stuck, self.step,
                  thread_stacks())
        self.notifier.send(f"🧊 Bot se zasekl: {stuck / 60:.0f} min bez průchodu smyčkou (poslední krok: "
                           f"{self.step}). Stop lossy teď nefungují.")
        return True

    def rpc_down(self) -> bool:
        return (self.rpc_fail_since is not None and self.cfg.rpc_down_alert_sec > 0
                and self.now() - self.rpc_fail_since >= self.cfg.rpc_down_alert_sec)

    def ping_healthcheck(self) -> bool:
        """Ping dead-man's switch (HEALTHCHECK_URL), jen když smyčka už aspoň jednou celá doběhla
        a nestojí; při výpadku RPC /fail. Když bot spadne (i opakovaně hned po startu), zasekne
        se nebo počítač spí, pingy přestanou a služba (healthchecks.io) pošle upozornění sama.
        Vrací True = ping odeslán."""
        url = self.cfg.healthcheck_url
        if not url or self.loop_done_mono is None:
            return False
        if self.mono() - self.beat_mono >= self.ping_stale_sec():
            return False
        return ping_healthcheck(url, fail=self.rpc_down(), http_get=self.http_get)

    def _after_poll(self, ok: int, failed: int) -> None:
        """Výpadek RPC: u žádného tradera nešlo načíst transakce. Oznámení jednou po
        rpc_down_alert_sec, pak jednou návrat. Zároveň počítá minuty provozu (uptime.json)."""
        now = self.now()
        if failed and not ok:
            self.uptime.mark(now, "rpc_error_min")
            if self.rpc_fail_since is None:
                self.rpc_fail_since = now
            if self.rpc_down() and not self._rpc_alerted:
                self._rpc_alerted = True
                self.notifier.send(f"📡 RPC {(now - self.rpc_fail_since) / 60:.0f} min nefunguje "
                                   f"({self.rpc_error}). Obchody traderů teď nevidím; prodeje podle ceny "
                                   "(Jupiter) běží.")
        elif ok:
            if self._rpc_alerted:
                self.notifier.send(f"📡 RPC zase funguje (výpadek {(now - self.rpc_fail_since) / 60:.0f} min).")
            self.rpc_fail_since, self._rpc_alerted = None, False
            self.uptime.mark(now, "alive_min")

    def _price_ok(self) -> None:
        if self._jup_alerted and self._jup_fail_since is not None:
            self.notifier.send(f"💱 Jupiter zase dává ceny (výpadek {(self.now() - self._jup_fail_since) / 60:.0f} min).")
        self._jup_fail_since, self._jup_alerted = None, False

    def _check_jupiter_down(self) -> None:
        """Jupiter nedal cenu žádné otevřené pozici JUP_DOWN_ALERT_SEC – stop loss a take profit
        teď nefungují. Oznámit jednou."""
        if not self.state.positions:
            self._jup_fail_since, self._jup_alerted = None, False
            return
        since = self._jup_fail_since
        if since is None or self._jup_alerted or self.now() - since < JUP_DOWN_ALERT_SEC:
            return
        self._jup_alerted = True
        self.notifier.send(f"💱 Jupiter {(self.now() - since) / 60:.0f} min nedává ceny ({len(self.state.positions)} "
                           "pozic). Stop loss a take profit teď nefungují; prodeje po traderovi zkouším dál.")

    def take_gap(self) -> dict | None:
        """Výpadek zjištěný v _beat: zapsat do outages.csv a oznámit. Vrací ho (smyčka pak hned
        zkontroluje výstupy, zůstatky traderů a pošle souhrn), jinak None."""
        gap, self._pending_gap = self._pending_gap, None
        if gap is None:
            return None
        minutes = (gap["end"] - gap["start"]) / 60
        record_outage(self.cfg.state_dir, gap["start"], gap["end"], gap["cause"])
        if gap["stalled"]:
            self.notifier.send(f"✅ Bot zase běží (zaseknutí {minutes:.0f} min). Dohledávám zmeškané obchody…")
        else:
            why = "počítač spal" if gap["cause"] == "sleep" else "zaseknutí/výpadek"
            self.notifier.send(f"😴 Bot {minutes:.0f} min nejel ({why}). Dohledávám zmeškané obchody…")
        return gap

    def check_restart_gap(self) -> dict | None:
        """Při startu: řádek do outages.csv a oznámení, když bot minule spadl (crash = pád /
        vypnutí bez ukončení – vždy, i krátký restart systemd po pádu) nebo byl řádně ukončený
        a nejel déle než gap_alert_sec (restart). gap_alert_sec 0 = vypnuto."""
        last, clean = self.state.last_alive, self.state.clean_shutdown
        now = self.now()
        if not last or self.cfg.gap_alert_sec <= 0 or (clean and now - last <= self.cfg.gap_alert_sec):
            return None
        cause = "restart" if clean else "crash"
        record_outage(self.cfg.state_dir, last, now, cause)
        why = "restart" if clean else "pád nebo vypnutí bez ukončení"
        sec = max(0.0, now - last)
        took = f"{sec / 60:.0f} min" if sec >= 60 else f"{sec:.0f} s"
        self.notifier.send(f"😴 Bot {took} nejel ({why}). Dohledávám zmeškané obchody…")
        return {"start": last, "end": now, "cause": cause, "stalled": False}

    def check_clock(self) -> float | None:
        """Porovná hodiny počítače s časem posledního bloku. Rozdíl nad max_clock_skew_sec
        rozbije kontrolu stáří obchodu (max_copy_delay_sec) a rychlých prodejů. Vrací rozdíl
        v s (kladný = počítač jde napřed), None = nejde zjistit (nevadí)."""
        limit = self.cfg.max_clock_skew_sec
        if limit <= 0:
            return None
        try:
            slot = self.rpc.get_slot()
            block_time = None
            for back in (0, 2, 5):  # nejnovější blok RPC někdy ještě „nemá“
                try:
                    block_time = self.rpc.get_block_time(slot - back)
                except RpcError:
                    continue
                if block_time:
                    break
        except Exception as exc:  # kontrola je jen pomocná
            log.debug("Čas blockchainu teď nejde zjistit: %s", redact(exc))
            return None
        if not block_time:
            return None
        skew = self.now() - block_time
        if abs(skew) > max(limit, MIN_CLOCK_SKEW_SEC):
            self.notifier.send(
                f"⏰ Hodiny počítače se liší od blockchainu o {skew:+.0f} s – kontrola stáří obchodu a rychlých "
                "prodejů nebude sedět. Mac: Nastavení › Obecné › Datum a čas › nastavit automaticky; "
                "VPS: timedatectl set-ntp true."
            )
        return skew

    def flush_uptime(self) -> None:
        try:
            self.uptime.flush(self.now())
        except Exception as exc:  # statistika nesmí bota shodit
            log.warning("uptime.json nejde uložit: %s", exc)
        self.save_rpc_usage()

    def save_rpc_usage(self) -> None:
        usage = self.rpc_usage
        if usage is not None:
            usage.save(self.cfg.state_dir)  # chybu zápisu jen zaloguje

    def mark_clean_shutdown(self) -> None:
        """Řádné ukončení (SIGTERM, Ctrl+C): výpadek do dalšího startu je restart, ne pád."""
        self.flush_uptime()
        self.state.last_alive = self.now()
        self.state.clean_shutdown = True
        self.state.save()

    def _background(self, every: float, tick: Callable[[], object], done: threading.Event) -> threading.Thread:
        def loop():
            while not done.wait(every):
                try:
                    tick()
                except Exception as exc:  # vlákno hlídače nesmí umřít
                    log.warning("Hlídání běhu: %s", redact(exc))

        t = threading.Thread(target=loop, daemon=True, name=getattr(tick, "__name__", "hlídač"))
        t.start()
        return t

    # --- smyčka ----------------------------------------------------------

    def loop_wait(self, last_poll: float | None, last_exit_check: float) -> float:
        """Za kolik s je na řadě další dotaz na transakce nebo kontrola výstupů (to dřívější)."""
        poll_in = 0.0 if last_poll is None else self.poll_interval() - (self.mono() - last_poll)
        exit_in = self.cfg.exit_check_sec - (self.now() - last_exit_check)
        return max(0.0, min(poll_in, exit_in))

    def run_forever(self) -> None:
        cfg = self.cfg
        names = ", ".join(t.name for t in self.traders)
        self.notifier.send(
            f"🤖 Copytrader běží ({cfg.mode.upper()}) – sleduji: {names}. {self.sizing_text()}"
        )
        for note in self.startup_notices():
            self.notifier.send(note)
        catchup = self.check_restart_gap()  # po prvním kole pošle souhrn dohledání
        self.beat_wall, self.beat_mono = self.now(), self.mono()
        self.state.last_alive, self.state.clean_shutdown = self.now(), False  # od teď by výpadek byl pád
        self.state.save()
        self.check_clock()
        last_clock = self.now()
        wake = threading.Event()
        watcher = None
        if cfg.use_websocket:
            watcher = TradeWatcher(cfg.ws_url or ws_url_from_rpc(cfg.rpc_url),
                                   [t.wallet for t in self.traders], wake)
            watcher.start()
        self.watcher = watcher
        done = threading.Event()  # konec vláken hlídače
        if cfg.stall_alert_sec > 0:
            self._background(min(30.0, max(1.0, cfg.stall_alert_sec / 5)), self.check_stall, done)
        if cfg.healthcheck_url:  # první ping až po prvním celém kole (pád hned po startu = žádný ping)
            self._background(cfg.healthcheck_ping_sec, self.ping_healthcheck, done)
        last_exit_check = 0.0
        last_poll: float | None = None  # monotónní čas posledního dotazu na transakce traderů
        last_reconcile = 0.0  # hned po startu: mezitím mohl trader prodat
        last_flood_reconcile = 0.0
        last_heartbeat = self.now()
        last_alive_save = last_uptime_flush = self.now()
        force_reconcile = catchup is not None

        def on_term(signum, frame):  # systemctl stop/restart: dokončit rozdělaný obchod, uložit, skončit
            log.info("Signál %s – končím po dokončení rozdělané práce", signum)
            self.stop.set()
            wake.set()

        if threading.current_thread() is threading.main_thread():
            signals.signal(signals.SIGTERM, on_term)
        try:
            while not self.stop.is_set():
                started = time.monotonic()
                woken = wake.is_set()  # websocket ohlásil obchod (nebo se znovu připojil)
                if woken:  # mazat jen viděné probuzení – set() z vlákna websocketu mezitím se neztratí
                    wake.clear()
                    self.fast_until = self.mono() + WS_WAKE_FAST_SEC
                self._beat("smyčka")
                counts = (self.tx_processed, self.trader_sells_copied, self.skipped_old)
                self.apply_requests()
                since_poll = None if last_poll is None else self.mono() - last_poll
                # Po výpadku (_pending_gap ze _beat) vždy hned dohledat, i když by dotaz ještě nebyl na řadě.
                if (woken or since_poll is None or since_poll < 0 or since_poll >= self.poll_interval()
                        or self._pending_gap is not None):
                    last_poll = self.mono()
                    seen = self.tx_processed
                    ok, failed = self.poll_once() or (0, 0)
                    if self.tx_processed > seen:
                        self.fast_until = None  # ohlášený obchod je načtený, zase stačí záloha
                    self._after_poll(ok, failed)
                gap = self.take_gap()  # spánek / zaseknutí (i během sledování)
                if gap is not None:
                    last_exit_check, force_reconcile = 0.0, True  # stop lossy a zůstatky traderů hned
                    catchup = catchup or gap
                if self.now() - last_exit_check >= cfg.exit_check_sec:
                    self.check_exits()
                    last_exit_check = self.now()
                if force_reconcile or (cfg.trader_reconcile_min > 0
                                       and self.now() - last_reconcile >= cfg.trader_reconcile_min * 60):
                    self.reconcile_all()  # po výpadku i s trader_reconcile_min 0: neověří, ale nic nerozbije
                    last_reconcile, force_reconcile = self.now(), False
                if self.state.flooded_traders and self.now() - last_flood_reconcile >= FLOOD_RECONCILE_SEC:
                    self.reconcile_flooded()
                    last_flood_reconcile = self.now()
                first_loop = self.loop_done_mono is None
                self._loop_done()
                if first_loop and cfg.healthcheck_url:
                    self.ping_healthcheck()  # hned, ne až za healthcheck_ping_sec
                if catchup is not None and not self.stop.is_set():
                    n, sells, old = (a - b for a, b in zip(
                        (self.tx_processed, self.trader_sells_copied, self.skipped_old), counts))
                    self.notifier.send(f"✅ Dohledáno: {n} transakcí, {sells} prodejů tradera zkopírováno, "
                                       f"{old} starých přeskočeno.")
                    catchup = None
                if cfg.heartbeat_hours > 0 and self.now() - last_heartbeat >= cfg.heartbeat_hours * 3600:
                    self.heartbeat()
                    last_heartbeat = self.now()
                if self.now() - last_clock >= CLOCK_CHECK_SEC:
                    self.check_clock()
                    last_clock = self.now()
                if self.now() - last_uptime_flush >= UPTIME_FLUSH_SEC:
                    self.flush_uptime()
                    last_uptime_flush = self.now()
                if self.now() - last_alive_save >= ALIVE_SAVE_SEC:
                    self.state.save()  # last_alive: začátek případného výpadku na minutu přesně
                    self.save_rpc_usage()  # ať `status` ukazuje počet dotazů na minutu přesně
                    last_alive_save = self.now()
                self.check_rpc_budget()
                # Dotazování běží v pravidelném tempu (s doručujícím websocketem v pomalejším –
                # ws_poll_interval_sec), websocket nás probudí dřív. Výstupy beze změny po exit_check_sec.
                wake.wait(self.loop_wait(last_poll, last_exit_check))
                elapsed = time.monotonic() - started
                if elapsed < MIN_POLL_GAP_SEC:  # záplava zpráv (spam na peněženku) nesmí zahltit RPC
                    time.sleep(MIN_POLL_GAP_SEC - elapsed)
        finally:
            done.set()
        self.mark_clean_shutdown()
        if watcher is not None:
            watcher.stop()
        self.notifier.send("⏹️ Bot zastaven (vše uloženo).")

    @staticmethod
    def _request_order(req: dict, path: Path) -> int:
        """Čas vytvoření požadavku v ns: "seq" (nové), jinak "at" (starší verze), jinak mtime."""
        seq = req.get("seq")
        if isinstance(seq, int) and not isinstance(seq, bool):
            return seq
        try:
            return int(datetime.fromisoformat(str(req["at"])).timestamp() * 1e9)
        except (KeyError, ValueError, TypeError, OverflowError, OSError):
            pass
        try:
            return path.stat().st_mtime_ns
        except OSError:
            return 0

    def apply_requests(self) -> None:
        """Příkazy z příkazové řádky (unpause, reset-equity, halt, resume) se zapíšou jako soubor do
        state/requests a provede je běžící bot – kdyby stav měnil přímo příkaz, bot by ho
        při dalším uložení přepsal zpět. Každý požadavek má id a provede se jen jednou,
        i když soubor nejde smazat."""
        folder = Path(self.cfg.state_dir) / "requests"
        try:
            paths = sorted(folder.glob("*.json")) if folder.is_dir() else []
        except OSError as exc:
            log.warning("Složku s požadavky nejde přečíst: %s", exc)
            return
        loaded = []
        for path in paths:
            try:
                req = json.loads(path.read_text())
                rid, action = str(req["id"]), req["action"]
            except (OSError, ValueError, KeyError, TypeError) as exc:
                log.warning("Požadavek %s nejde přečíst: %s", path.name, exc)
                continue
            loaded.append((self._request_order(req, path), path.name, path, req, rid, action))
        # v pořadí, v jakém je uživatel zadal – podle názvu by halt-* šel vždy před resume-*
        loaded.sort(key=lambda item: item[:2])
        changed = False
        for _, _, path, req, rid, action in loaded:
            new = rid not in self.state.applied_requests
            if new:
                changed = True
                self.state.applied_requests = (self.state.applied_requests + [rid])[-50:]
                if action == "reset-equity":
                    self.state.start_equity, self.state.drawdown_notified = None, False
                    self.notifier.send("🔁 Pojistka kapitálu resetována – počítá se znovu od dalšího nákupu.")
                elif action == "halt":
                    if not self.halt(str(req.get("reason") or "ručně (příkaz halt)")):
                        self.notifier.send(f"⛔ Nákupy už jsou zastavené ({self.state.halted}).")
                elif action == "resume":
                    if self.state.halted:
                        was, self.state.halted = self.state.halted, None
                        self.notifier.send(f"▶️ Nákupy znovu povolené (byly zastavené: {was}).")
                    else:
                        self.notifier.send("▶️ Nákupy nebyly zastavené, není co obnovit.")
                elif action == "unpause":
                    trader = str(req.get("trader", ""))
                    if self.state.unpause(trader):
                        self.notifier.send(f"▶️ {trader} znovu kopíruji, limity se počítají od teď.")
                else:
                    log.warning("Neznámý požadavek %s", action)
            try:
                path.unlink()
            except OSError as exc:
                if new:
                    self.notifier.send(f"⚠️ Požadavek {path.name} jsem provedl, ale nejde smazat ({exc}). "
                                       "Příkazy spouštěj jako uživatel bota (sudo -u copytrader …).")
        if changed:
            self.state.save()
