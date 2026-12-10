"""Provádění obchodů: PaperExecutor (simulace) a LiveExecutor (skutečné swapy přes Jupiter)."""
from __future__ import annotations

import base64
import json
import logging
import threading
import time
from dataclasses import dataclass

from .config import Config
import requests

from .jupiter import Jupiter, JupiterError, price_impact_pct, priority_fee_param
from .parser import LAMPORTS_PER_SOL, SwapSignal, parse_swap
from .rpc import RpcError, SolanaRpc
from .state import Position, State

log = logging.getLogger(__name__)


class SkipTrade(Exception):
    """Obchod se nemá / nedá provést – důvod je v textu výjimky."""


class Unsellable(SkipTrade):
    """Jupiter token neprodá (žádná cesta, token neobchodovatelný) – typicky po rugu."""


class SwapFailed(SkipTrade):
    """Swap nevyšel, ale token prodat jde (Jupiter dal nabídku) – např. transakce na chainu
    selhala kvůli skluzu. Nic se nezměnilo kromě zaplaceného poplatku.

    fee_sol = poplatek, který se za neúspěšný swap strhl (papír); bot ho zaúčtuje jako ztrátu.
    None = neznámý (live ho z chainu nečte)."""

    def __init__(self, message: str, fee_sol: float | None = None):
        super().__init__(message)
        self.fee_sol = fee_sol


class PendingTx(SkipTrade):
    """Transakce odešla, ale potvrzení zatím nepřišlo. Může ještě projít – bot ji sleduje dál.

    before = zůstatek tokenu před odesláním, amount/out_sol = co se prodávalo a kolik SOL
    nabízel Jupiter (pro odhad, kdyby se transakce nedala přečíst)."""

    def __init__(self, sig: str, message: str, before: int = 0, amount: int = 0, out_sol: float = 0.0,
                 out_raw: int = 0):
        super().__init__(message)
        self.sig, self.before, self.amount, self.out_sol, self.out_raw = sig, before, amount, out_sol, out_raw
        self.at = time.time()  # skutečný čas odeslání (platnost transakce se měří v reálném čase)


PENDING_EXPIRY_SEC = 180  # po tolika s je blockhash transakce určitě prošlý – už projít nemůže


def _sell_error(exc: JupiterError) -> SkipTrade:
    if exc.route:
        return Unsellable(f"Jupiter token neprodá: {exc}")
    if not exc.transient:
        return SkipTrade(f"Jupiter odmítá dotaz (API klíč / adresa v nastavení?): {exc}")
    return SkipTrade(str(exc))


@dataclass
class Fill:
    token_raw: int
    sol: float
    price_source: str  # "jupiter" | "trader" | "chain" | "cost"
    signature: str | None = None
    premium_pct: float | None = None  # o kolik % dráž jsme koupili než trader
    wallet_empty: bool = False  # po prodeji v peněžence žádné tokeny nezůstaly (pozice je pryč)
    # Pro deník obchodů (trades.csv). sol je vždy včetně poplatku transakce, když je známý
    # (nákup: zaplaceno celkem, prodej: dostali jsme čistého).
    quoted_out: float | None = None  # nabídka Jupiteru před swapem: nákup = surové tokeny, prodej = SOL
    fee_sol: float | None = None  # poplatek transakce (papír: paper_tx_cost_sol, live: meta.fee z chainu)
    block_time: int | None = None  # live: blockTime naší transakce
    note: str = ""  # poznámka simulace / provedení (např. „bez zpožděné kotace“)
    # Papír: False = druhá (zpožděná) kotace neproběhla (paper_fill_delay_sec 0 nebo nešla),
    # skluz tedy změřený není a v deníku zůstane prázdný.
    slippage_measured: bool = True


def sell_slippage_bps(cfg: Config) -> int:
    """Skluz při prodeji: chceme ven za každou cenu, proto aspoň 30 %."""
    return max(cfg.slippage_bps, 3000)


class BaseExecutor:
    def __init__(self, cfg: Config, jup: Jupiter):
        self.cfg = cfg
        self.jup = jup
        # Zavolá se s (podpis, údaje) hned po podpisu, PŘED odesláním transakce: bot si ji
        # uloží do state.json, takže ji po restartu/pádu uprostřed čekání dohledá.
        self.on_signed = None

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
            if exc.transient:  # výpadek/limit Jupiteru neznamená honeypot
                log.warning("Test prodejnosti nešel (Jupiter: %s), pokračuji", exc)
                return
            if not exc.route:
                raise _sell_error(exc) from exc
            raise SkipTrade(f"token nejde prodat zpět (možný honeypot): {exc}") from exc
        loss = (1 - int(back["outAmount"]) / lamports) * 100
        # Nabídka prodeje nepočítá s naším nákupem, takže skluz se v ní projeví 2x (tam i zpět).
        # Ten už hlídá max_price_impact_pct – tady jde o to, co zbude navíc: daň, poplatky, past.
        extra = loss - 2 * (price_impact_pct(quote) + price_impact_pct(back))
        if extra > limit:
            raise SkipTrade(
                f"okamžitý prodej by ztratil {loss:.0f} % (bez skluzu {extra:.0f} %, limit {limit:.0f} %)"
                " – daň nebo past"
            )

    def position_value_sol(self, position: Position) -> float | None:
        """Kolik SOL by teď přinesl prodej celé pozice (None = Jupiter teď cenu nedá).

        Když Jupiter token neprodá vůbec (ne výpadek, ale „žádná cesta“), vyhodí Unsellable."""
        try:
            q = self.jup.quote_sell(position.mint, position.token_raw, self.cfg.slippage_bps)
        except JupiterError as exc:
            if not exc.transient:
                raise _sell_error(exc) from exc
            log.warning("Cena %s nedostupná: %s", position.mint[:6], exc)
            return None
        return int(q["outAmount"]) / LAMPORTS_PER_SOL

    def resolve_pending_buy(self, info: dict) -> Fill | None:
        """Nepotvrzený nákup: Fill = nakonec prošel, None = neprošel, PendingTx = pořád nevíme."""
        return None

    def after_close(self, mint: str) -> None:
        """Pozice je celá prodaná (live: zavřít prázdný token účet)."""

    def resolve_pending_sell(self, position: Position) -> Fill | None:
        return None

    def available_sol(self) -> float:
        raise NotImplementedError

    def buy(self, signal: SwapSignal, lamports: int) -> Fill:
        raise NotImplementedError

    def sell(self, position: Position, token_raw: int, signal: SwapSignal | None) -> Fill:
        """signal = prodej tradera, který kopírujeme; None = vlastní výstup bota."""
        raise NotImplementedError


class PaperExecutor(BaseExecutor):
    """Nic neposílá na blockchain. Filtry kontrolují Jupiter nabídku v okamžiku kopírování,
    pak papír počká paper_fill_delay_sec (jako přistání skutečné transakce), zeptá se znovu
    a plní za tu pozdější nabídku. Když cena mezitím utekla víc, než dovolí skluz, swap by
    naživo selhal – papír vyhodí SwapFailed a strhne jen poplatek. Když Jupiter nejde vůbec,
    použije cenu tradera. Čekání blokuje hlavní smyčku (viz README)."""

    def __init__(self, cfg: Config, jup: Jupiter, state: State, sleep=time.sleep):
        super().__init__(cfg, jup)
        self.state = state
        self.sleep = sleep

    def available_sol(self) -> float:
        return self.state.paper_sol_balance

    def _delayed_out(self, requote, t0_out: int, slippage_bps: int, what: str) -> tuple[int, str, bool]:
        """Nabídka po paper_fill_delay_sec: (výstup, poznámka, skluz změřen). SwapFailed = cena
        utekla víc, než dovolí skluz (naživo by transakce na chainu selhala), poplatek se strhne."""
        delay = self.cfg.paper_fill_delay_sec
        if delay <= 0:
            return t0_out, "", False
        self.sleep(delay)
        try:
            out = int(requote()["outAmount"])
        except (JupiterError, KeyError, TypeError, ValueError) as exc:
            log.warning("Zpožděná kotace %s nejde (%s), plním za první nabídku", what, exc)
            return t0_out, "bez zpožděné kotace", False
        if out < t0_out * (1 - slippage_bps / 1e4):
            fee = self.cfg.paper_tx_cost_sol
            self.state.paper_sol_balance -= fee
            drop = (1 - out / t0_out) * 100 if t0_out else 0.0
            raise SwapFailed(
                f"{what}: za {delay:g} s cena utekla o {drop:.0f} % (víc než skluz {slippage_bps / 100:g} %) – "
                f"naživo by transakce selhala, papírově zaplacen jen poplatek {fee:g} SOL",
                fee_sol=fee,
            )
        return out, "", True

    def buy(self, signal: SwapSignal, lamports: int) -> Fill:
        sol = lamports / LAMPORTS_PER_SOL
        try:
            quote, premium = self._buy_quote(signal, lamports)
            t0 = int(quote["outAmount"])
            out, note, measured = self._delayed_out(
                lambda: self.jup.quote_buy(signal.mint, lamports, self.cfg.slippage_bps), t0,
                self.cfg.slippage_bps, "nákup")
            if premium is not None and out > 0 and out != t0:
                # Filtr viděl první nabídku, plní se ale za pozdější: přirážku hlásit podle skutečné ceny.
                premium = ((1 + premium / 100) * t0 / out - 1) * 100
            fill = Fill(out, sol, "jupiter", premium_pct=premium, quoted_out=t0, note=note,
                        slippage_measured=measured)
        except JupiterError as exc:
            if exc.route:  # Jupiter token nekoupí (žádná cesta) – ani naživo by to nešlo
                raise SkipTrade(f"Jupiter token nekoupí: {exc}") from exc
            if not exc.transient:  # klíč/adresa: simulace cenou tradera by byla růžovější než realita
                raise _sell_error(exc) from exc
            price = signal.price_sol()
            if not price:
                raise SkipTrade(f"není cena (Jupiter: {exc})") from exc
            log.warning("Jupiter nedostupný, simuluji cenou tradera: %s", exc)
            fill = Fill(int(sol / price * 10**signal.decimals), sol, "trader")
        fill.fee_sol = self.cfg.paper_tx_cost_sol
        fill.sol += fill.fee_sol  # poplatek transakce jako naživo
        self.state.paper_sol_balance -= fill.sol
        return fill

    def sell(self, position: Position, token_raw: int, signal: SwapSignal | None) -> Fill:
        try:
            quote = self.jup.quote_sell(position.mint, token_raw, self.cfg.slippage_bps)
            t0 = int(quote["outAmount"])
            out, note, measured = self._delayed_out(
                lambda: self.jup.quote_sell(position.mint, token_raw, self.cfg.slippage_bps), t0,
                sell_slippage_bps(self.cfg), "prodej")
            fill = Fill(token_raw, out / LAMPORTS_PER_SOL, "jupiter", quoted_out=t0 / LAMPORTS_PER_SOL, note=note,
                        slippage_measured=measured)
        except JupiterError as exc:
            if signal is None:  # vlastní výstup bez ceny neprovádět – zkusí se při další kontrole
                raise _sell_error(exc) from exc
            price = signal.price_sol()
            if price:
                sol = price * token_raw / 10**position.decimals
                fill = Fill(token_raw, sol, "trader")
            else:  # trader prodal za stablecoin a Jupiter nejde – zavřeme za nákupní cenu
                sol = position.cost_sol * token_raw / position.token_raw
                fill = Fill(token_raw, sol, "cost")
            log.warning("Jupiter nedostupný, prodej simulován (%s): %s", fill.price_source, exc)
        fill.fee_sol = self.cfg.paper_tx_cost_sol
        fill.sol = max(0.0, fill.sol - fill.fee_sol)  # poplatek transakce jako naživo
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

    def check_rpc(self) -> None:
        """Live režim potřebuje RPC, které umí zůstatky tokenů (getTokenAccountsByOwner).
        Veřejné publicnode to odmítá – bez toho by bot nepoznal, co koupil a prodal."""
        try:
            self.rpc.get_token_balance(self.pubkey, "So11111111111111111111111111111111111111112", retries=0)
        except RpcError as exc:
            if exc.unsupported:
                raise SystemExit(
                    "Tohle RPC nedovolí zjistit zůstatky tokenů, live režim s ním nejde. "
                    "Dej do .env RPC_URL z Helius (zdarma): https://www.helius.dev"
                ) from exc
            log.warning("Kontrola RPC selhala (%s) – zkusím pokračovat", exc)

    def _execute(self, quote: dict, journal: dict | None = None) -> tuple[str, bool]:
        """Pošle swap. Vrací (podpis, potvrzeno). Po podpisu vyhodí jen SwapFailed (transakce
        je na chainu s chybou – definitivně neprošla). Jinak výjimku nevyhodí: transakce mohla
        odejít, i když RPC hlásí chybu – volající to dorovná podle zůstatku a nepotvrzené
        transakce sleduje dál (PendingTx)."""
        from solders.transaction import VersionedTransaction

        cfg = self.cfg
        fee = priority_fee_param(cfg.priority_fee_mode, cfg.priority_fee_lamports,
                                 cfg.priority_fee_max_lamports, cfg.jito_tip_lamports)
        try:
            tx_b64 = self.jup.swap_transaction(quote, self.pubkey, fee)
        except JupiterError as exc:  # nic neodešlo (nabídka ale byla – token prodat jde)
            raise SwapFailed(f"Jupiter transakci nepostavil: {exc}") from exc
        unsigned = VersionedTransaction.from_bytes(base64.b64decode(tx_b64))
        signed = VersionedTransaction(unsigned.message, [self.keypair])
        signed_b64 = base64.b64encode(bytes(signed)).decode()
        sig = str(signed.signatures[0])  # podpis známe dřív, než transakce odejde
        if self.on_signed:  # uložit dřív, než odejde – restart uprostřed čekání ji pak neztratí
            self.on_signed(sig, dict(journal or {}, at=time.time()))
        if cfg.priority_fee_mode == "jito":  # paralelně, ať čekání na Jito nezdrží normální odeslání
            threading.Thread(target=self._send_jito, args=(signed_b64,), daemon=True).start()
        try:
            self.rpc.send_transaction(signed_b64)
        except Exception as exc:
            log.warning("Odeslání %s hlásí chybu (%s) – mohla i tak projít, ověřuji", sig[:12], exc)
        try:
            status = self.rpc.wait_for_status(sig)
        except Exception as exc:
            log.warning("Potvrzení %s nejde zjistit: %s", sig[:12], exc)
            status = None
        if status == "failed":
            raise SwapFailed(f"transakce {sig[:12]}… na chainu selhala (skluz / cena utekla), "
                             "zaplacen jen poplatek")
        return sig, status == "ok"

    def after_close(self, mint: str) -> None:
        if self.cfg.close_token_accounts:  # na pozadí – další obchody na to nečekají
            threading.Thread(target=self.close_empty_accounts, args=(mint,), daemon=True).start()

    def close_empty_accounts(self, mint: str) -> int:
        """Zavře prázdné token účty daného tokenu: vrátí nájem (~0.002 SOL za účet).

        Při 0.1 SOL na obchod jsou to ~2 % každého obchodu. Vrací počet zavíraných účtů."""
        from solders.hash import Hash
        from solders.instruction import AccountMeta, Instruction
        from solders.message import MessageV0
        from solders.pubkey import Pubkey
        from solders.transaction import VersionedTransaction

        try:
            res = self.rpc.call("getTokenAccountsByOwner", [
                self.pubkey, {"mint": mint}, {"encoding": "jsonParsed", "commitment": "confirmed"}])
            owner = Pubkey.from_string(self.pubkey)
            ixs = []
            for acc in (res or {}).get("value", []):
                amount = acc["account"]["data"]["parsed"]["info"]["tokenAmount"]["amount"]
                if int(amount) != 0:
                    continue
                ixs.append(Instruction(  # SPL Token CloseAccount (9): účet, kam nájem, vlastník
                    Pubkey.from_string(acc["account"]["owner"]), bytes([9]),
                    [AccountMeta(Pubkey.from_string(acc["pubkey"]), False, True),
                     AccountMeta(owner, False, True), AccountMeta(owner, True, False)]))
            if not ixs:
                return 0
            blockhash = self.rpc.call("getLatestBlockhash", [{"commitment": "confirmed"}])["value"]["blockhash"]
            msg = MessageV0.try_compile(owner, ixs, [], Hash.from_string(blockhash))
            tx = VersionedTransaction(msg, [self.keypair])
            self.rpc.send_transaction(base64.b64encode(bytes(tx)).decode())
            log.info("Zavírám %d prázdný token účet %s (vrácení nájmu)", len(ixs), mint[:6])
            return len(ixs)
        except Exception as exc:  # jen úspora, prodej už proběhl
            log.warning("Token účet %s nešel zavřít: %s", mint[:6], exc)
            return 0

    def _send_jito(self, signed_b64: str) -> None:
        """Pošle transakci i do Jito block engine (tip dostane validátor, který ji zařadí).
        Selhání nevadí – stejná transakce jde i přes normální RPC, podpis je jeden."""
        try:
            requests.post(self.cfg.jito_url, json={
                "jsonrpc": "2.0", "id": 1, "method": "sendTransaction",
                "params": [signed_b64, {"encoding": "base64"}],
            }, timeout=5).raise_for_status()
        except requests.RequestException as exc:
            log.warning("Jito neodpověděl (%s), transakce jde jen přes RPC", exc)

    def _balance(self, mint: str, retries: int | None = None) -> int | None:
        try:
            return self.rpc.get_token_balance(self.pubkey, mint, retries=retries)
        except Exception as exc:  # RPC chyba nesmí rozbít účetnictví už odeslaného obchodu
            log.warning("Zůstatek %s nejde zjistit: %s", mint[:6], exc)
            return None

    @staticmethod
    def _chain_fill(own: SwapSignal, sig: str, **kw) -> Fill:
        """Fill podle naší transakce na chainu, včetně jejího poplatku (meta.fee = základ + priority
        fee; Jito tip je převod, ten už v částce je) – jako papír s paper_tx_cost_sol."""
        fee = (own.fee_lamports or 0) / LAMPORTS_PER_SOL
        sol = own.quote_amount + fee if own.side == "buy" else max(0.0, own.quote_amount - fee)
        return Fill(own.token_amount_raw, sol, "chain", sig,
                    fee_sol=fee if own.fee_lamports is not None else None, block_time=own.block_time, **kw)

    def _own_swap(self, sig: str, mint: str, side: str) -> SwapSignal | None:
        try:
            tx = self.rpc.get_transaction(sig)
        except Exception as exc:
            log.warning("Transakci %s nejde načíst: %s", sig[:12], exc)
            return None
        parsed = parse_swap(tx, self.pubkey, sig) if tx else None
        if parsed and parsed.mint == mint and parsed.side == side and parsed.quote == "SOL":
            return parsed
        return None

    def _status(self, sig: str) -> str | None:
        try:
            return self.rpc.signature_status(sig, history=True)
        except Exception as exc:
            log.warning("Stav %s nejde zjistit: %s", sig[:12], exc)
            return None

    def buy(self, signal: SwapSignal, lamports: int) -> Fill:
        try:
            quote, premium = self._buy_quote(signal, lamports)
        except JupiterError as exc:
            raise SkipTrade(str(exc)) from exc
        before = self._balance(signal.mint, retries=0) or 0  # rychle – nákup na to nečeká
        sig, confirmed = self._execute(quote, {"side": "buy", "before": before,
                                               "out_raw": int(quote["outAmount"])})
        own = self._own_swap(sig, signal.mint, "buy") if confirmed else None
        quoted = int(quote["outAmount"])
        if own:
            return self._chain_fill(own, sig, premium_pct=premium, quoted_out=quoted)
        # Skutečný příchozí počet tokenů podle peněženky (přesnější než nabídka, skluz až 15 %).
        after = self._balance(signal.mint)
        if after is not None and after > before:
            return Fill(after - before, lamports / LAMPORTS_PER_SOL, "balance", sig, premium_pct=premium,
                        quoted_out=quoted)
        if confirmed:
            return Fill(quoted, lamports / LAMPORTS_PER_SOL, "jupiter", sig,
                        premium_pct=premium, quoted_out=quoted)
        raise PendingTx(sig, f"nákup {sig[:12]}… zatím nepotvrzen, sleduji ho dál", before=before,
                        out_raw=int(quote["outAmount"]))

    def resolve_pending_buy(self, info: dict) -> Fill | None:
        sig, mint = info["sig"], info["mint"]
        sol = info["lamports"] / LAMPORTS_PER_SOL
        status = self._status(sig)
        if status == "failed":
            return None
        if status == "ok":
            own = self._own_swap(sig, mint, "buy")
            if own:
                return self._chain_fill(own, sig, quoted_out=info.get("out_raw") or None)
            after = self._balance(mint)
            if after is not None and after > info.get("before", 0):
                return Fill(after - info.get("before", 0), sol, "balance", sig)
            return Fill(int(info.get("out_raw", 0)), sol, "jupiter", sig)
        if time.time() - info["at"] > PENDING_EXPIRY_SEC:  # prošlá – leda by stav RPC nevidělo
            after = self._balance(mint)
            if after is None:
                raise PendingTx(sig, "zůstatek nejde ověřit")
            return Fill(after - info.get("before", 0), sol, "balance", sig) if after > info.get("before", 0) else None
        raise PendingTx(sig, "pořád čeká na potvrzení")

    def sell(self, position: Position, token_raw: int, signal: SwapSignal | None) -> Fill:
        actual = self._balance(position.mint)
        if actual is None:
            raise SkipTrade("zůstatek tokenu nejde zjistit (RPC), zkusím znovu")
        for _ in range(2):  # 0 může být jen zpožděný uzel RPC – ověřit, než pozici odepíšeme
            if actual:
                break
            time.sleep(1.0)
            actual = self._balance(position.mint) or 0
        if actual <= 0:
            if time.time() - position.opened_at < 120:  # čerstvý nákup – RPC ho ještě nemusí ukazovat
                raise SkipTrade("tokeny z nákupu v peněžence zatím nevidím, zkusím znovu")
            # Tokeny nejsou (prodané mimo bota, přesunuté, nebo nákup dopadl jinak) – pozici uzavřít.
            return Fill(0, 0.0, "chain", None, wallet_empty=True)
        token_raw = min(token_raw, actual)
        # Při prodeji chceme ven za každou cenu – vyšší skluz.
        slippage = sell_slippage_bps(self.cfg)
        try:
            quote = self.jup.quote_sell(position.mint, token_raw, slippage)
        except JupiterError as exc:
            raise _sell_error(exc) from exc
        out_sol = int(quote["outAmount"]) / LAMPORTS_PER_SOL
        sig, confirmed = self._execute(quote, {"side": "sell", "before": actual, "amount": token_raw,
                                               "out_sol": out_sol})
        own = self._own_swap(sig, position.mint, "sell") if confirmed else None
        after = self._balance(position.mint)
        empty = after == 0
        if own:
            return self._chain_fill(own, sig, wallet_empty=empty, quoted_out=out_sol)
        if after is not None and after < actual:
            sold = actual - after
            return Fill(sold, out_sol * sold / token_raw, "balance", sig, wallet_empty=empty,
                        quoted_out=out_sol * sold / token_raw)
        if confirmed:
            return Fill(token_raw, out_sol, "jupiter", sig, wallet_empty=empty, quoted_out=out_sol)
        raise PendingTx(sig, f"prodej {sig[:12]}… zatím nepotvrzen, sleduji ho dál",
                        before=actual, amount=token_raw, out_sol=out_sol)

    def resolve_pending_sell(self, position: Position) -> Fill | None:
        sig = position.pending_sig or ""
        status = self._status(sig)
        if status == "failed":
            return None
        if status is None and time.time() - position.pending_at <= PENDING_EXPIRY_SEC:
            raise PendingTx(sig, "předchozí prodej pořád čeká na potvrzení")
        after = self._balance(position.mint)
        if after is None:
            raise PendingTx(sig, "zůstatek nejde ověřit")
        own = self._own_swap(sig, position.mint, "sell") if status == "ok" else None
        if own:
            return self._chain_fill(own, sig, wallet_empty=after == 0, quoted_out=(
                position.pending_out_sol * own.token_amount_raw / position.pending_amount
                if position.pending_amount else None))
        sold = position.pending_before - after
        if sold <= 0 and status == "ok":
            # Potvrzeno, ale zůstatek/transakce to zatím neukazuje (zpožděný uzel RPC).
            # Nikdy to nebrat jako „neprošel“ – jinak by bot prodával znovu a zaúčtoval ztrátu.
            if time.time() - position.pending_at <= 2 * PENDING_EXPIRY_SEC:
                raise PendingTx(sig, "prodej je potvrzený, čekám, až ho RPC ukáže v zůstatku")
            log.warning("Prodej %s je potvrzený, ale nejde přečíst – účtuji podle nabídky Jupiteru", sig[:12])
            return Fill(position.pending_amount, position.pending_out_sol, "jupiter", sig,
                        wallet_empty=position.pending_full)
        if sold <= 0:
            return None  # tokeny neubyly – prodej neprošel
        est = position.pending_out_sol * sold / position.pending_amount if position.pending_amount else 0.0
        return Fill(sold, est, "balance", sig, wallet_empty=after == 0)
