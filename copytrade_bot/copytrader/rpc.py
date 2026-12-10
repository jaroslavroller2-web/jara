"""Tenký klient pro Solana JSON-RPC s opakováním při chybách a rate limitu."""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable

import requests

log = logging.getLogger(__name__)


# JSON-RPC kódy a texty chyb, které znamenají „tohle RPC metodu nepodporuje / nepovolí“.
# Posuzuje se jen strukturovaná odpověď (HTTP status, error.code, error.message), nikdy text
# výjimky – ten obsahuje URL (API klíč) nebo čísla slotů, kde se „403“ najde náhodou.
UNSUPPORTED_CODES = (-32601, -32602)
UNSUPPORTED_TEXTS = ("personal token", "not supported", "method not found")


class RpcError(Exception):
    def __init__(self, message: str, unsupported: bool = False):
        super().__init__(message)
        self.unsupported = unsupported


def _rpc_error_unsupported(error) -> bool:
    if isinstance(error, dict):
        if error.get("code") in UNSUPPORTED_CODES:
            return True
        message = str(error.get("message", ""))
    else:
        message = str(error)
    return any(t in message.lower() for t in UNSUPPORTED_TEXTS)


USAGE_FILE = "rpc_usage.json"


def local_day(ts: float) -> str:
    """Den v místním čase (jako denní limit ztráty)."""
    return time.strftime("%Y-%m-%d", time.localtime(ts))


class RpcUsage:
    """Kolik RPC dotazů (HTTP požadavků včetně opakování) bot dnes poslal. Placená / free
    RPC (Helius) účtují každý dotaz – ať je vidět, kolik bot spotřebuje. Ukládá se do
    state/rpc_usage.json, aby ho viděl i `status` (jiný proces) a přežil restart."""

    def __init__(self, now: Callable[[], float] = time.time):
        self.now = now
        self._lock = threading.Lock()
        self.day = local_day(now())
        self.count = 0

    def _roll(self) -> None:
        day = local_day(self.now())
        if day != self.day:
            self.day, self.count = day, 0

    def add(self, n: int = 1) -> None:
        with self._lock:
            self._roll()
            self.count += n

    def today(self) -> int:
        with self._lock:
            self._roll()
            return self.count

    def restore(self, state_dir: str | Path) -> None:
        """Po restartu pokračovat v dnešním počtu (soubor z jiného dne se ignoruje)."""
        saved = read_usage(state_dir, self.now())
        if saved:
            with self._lock:
                self._roll()
                self.count += saved

    def save(self, state_dir: str | Path) -> None:
        """Atomicky zapsat dnešní počet. Chyba zápisu bota neshodí (jen statistika)."""
        with self._lock:
            self._roll()
            data = {"day": self.day, "calls": self.count}
        path = Path(state_dir) / USAGE_FILE
        try:
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data))
            os.replace(tmp, path)
        except OSError as exc:
            log.warning("%s nejde uložit: %s", USAGE_FILE, exc)


def read_usage(state_dir: str | Path, now: float | None = None) -> int | None:
    """Dnešní počet RPC dotazů z state/rpc_usage.json; 0 = soubor je z jiného dne,
    None = bot ještě neměřil (nebo soubor nejde přečíst)."""
    try:
        data = json.loads((Path(state_dir) / USAGE_FILE).read_text())
        day, calls = data["day"], int(data["calls"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return calls if day == local_day(time.time() if now is None else now) else 0


def usage_text(calls: int | None, budget: int) -> str:
    """„RPC dotazů dnes: N“ + upozornění nad denním rozpočtem (rpc_daily_budget, 0 = vypnuto)."""
    if calls is None:
        return "RPC dotazů dnes: zatím neměřeno"
    text = f"RPC dotazů dnes: {calls}"
    if budget > 0 and calls > budget:
        text += (f" ⚠️ nad denním rozpočtem {budget} (rpc_daily_budget) – při placeném / free RPC hrozí "
                 "vyčerpání kvóty; zvyš poll_interval_sec, zapni websocket (Helius) nebo sleduj méně traderů")
    elif budget > 0:
        text += f" (rozpočet {budget})"
    return text


class SolanaRpc:
    def __init__(self, url: str, timeout: float = 15.0, retries: int = 4):
        self.url = url
        self.timeout = timeout
        self.retries = retries
        self.session = requests.Session()
        self._id = 0
        self.usage = RpcUsage()

    def call(self, method: str, params: list | None = None, retries: int | None = None) -> Any:
        delay = 0.5
        last_err: Exception | None = None
        unsupported = False
        retries = self.retries if retries is None else retries
        for attempt in range(retries + 1):
            self._id += 1
            payload = {"jsonrpc": "2.0", "id": self._id, "method": method, "params": params or []}
            self.usage.add()  # každý pokus je samostatný (účtovaný) dotaz
            try:
                resp = self.session.post(self.url, json=payload, timeout=self.timeout)
                if resp.status_code == 403:  # RPC metodu nepovolí (např. veřejné publicnode)
                    raise RpcError(f"{method}: HTTP 403", unsupported=True)
                if resp.status_code == 429 or resp.status_code >= 500:
                    raise RpcError(f"HTTP {resp.status_code}")
                resp.raise_for_status()
                data = resp.json()
                if "error" in data:
                    raise RpcError(f"{method}: {data['error']}", unsupported=_rpc_error_unsupported(data["error"]))
                return data.get("result")
            except (requests.RequestException, RpcError, ValueError) as exc:
                last_err = exc
                if isinstance(exc, RpcError) and exc.unsupported:
                    unsupported = True
                    break  # metodu RPC nepodporuje – další pokusy jen zdržují
                if attempt < retries:
                    time.sleep(delay)
                    delay = min(delay * 2, 8)
        raise RpcError(f"{method} selhalo: {last_err}", unsupported=unsupported)

    # --- pohodlné obálky -------------------------------------------------

    def signatures_for_address(
        self, address: str, limit: int = 20, until: str | None = None, before: str | None = None
    ) -> list[dict]:
        opts: dict[str, Any] = {"limit": limit, "commitment": "confirmed"}
        if until:
            opts["until"] = until
        if before:
            opts["before"] = before
        return self.call("getSignaturesForAddress", [address, opts]) or []

    def get_transaction(self, signature: str, attempts: int = 5) -> dict | None:
        """Transakce může být chvíli po potvrzení ještě nedostupná – zkus to víckrát."""
        for i in range(attempts):
            tx = self.call(
                "getTransaction",
                [
                    signature,
                    {
                        "encoding": "jsonParsed",
                        "maxSupportedTransactionVersion": 1,
                        "commitment": "confirmed",
                    },
                ],
            )
            if tx:
                return tx
            time.sleep(0.5 * (i + 1))
        return None

    def get_account_info(self, address: str, retries: int | None = None) -> dict | None:
        res = self.call("getAccountInfo", [address, {"encoding": "jsonParsed", "commitment": "confirmed"}],
                        retries=retries)
        return (res or {}).get("value")

    def token_holders(self, mint: str) -> tuple[list[tuple[str, int]], int]:
        """Největší token účty [(vlastník, surové množství)] a celkový supply.

        Používá indexované metody – veřejné RPC je často nepodporuje (pak RpcError
        s .unsupported), Helius ano. Vlastník None = účet je tak čerstvý, že ho RPC ještě
        neukazuje (typicky dev / sniper v prvních vteřinách) – počítá se jako peněženka."""
        largest = self.call("getTokenLargestAccounts", [mint, {"commitment": "confirmed"}], retries=1)
        supply = self.call("getTokenSupply", [mint, {"commitment": "confirmed"}], retries=1)
        accounts = (largest or {}).get("value") or []
        addresses = [a["address"] for a in accounts]
        infos = self.call("getMultipleAccounts", [addresses, {"encoding": "jsonParsed", "commitment": "confirmed"}],
                          retries=1) if addresses else {}
        values = (infos or {}).get("value") or []
        owners = []
        for i, acc in enumerate(accounts):
            info = values[i] if i < len(values) else None
            owner = (((info or {}).get("data") or {}).get("parsed") or {}).get("info", {}).get("owner")
            owners.append((owner, int(acc["amount"])))
        return owners, int(supply["value"]["amount"])

    def get_balance(self, address: str) -> int:
        res = self.call("getBalance", [address, {"commitment": "confirmed"}])
        return int(res["value"])

    def get_slot(self, retries: int | None = 1) -> int:
        return int(self.call("getSlot", [{"commitment": "confirmed"}], retries=retries))

    def get_block_time(self, slot: int, retries: int | None = 0) -> int | None:
        """Unixový čas bloku (None = RPC ho nezná)."""
        res = self.call("getBlockTime", [slot], retries=retries)
        return None if res is None else int(res)

    def get_token_balance(self, owner: str, mint: str, retries: int | None = None) -> int:
        """Součet surových jednotek daného tokenu ve všech token účtech vlastníka."""
        res = self.call(
            "getTokenAccountsByOwner",
            [owner, {"mint": mint}, {"encoding": "jsonParsed", "commitment": "confirmed"}],
            retries=retries,
        )
        total = 0
        for acc in res.get("value", []):
            info = acc["account"]["data"]["parsed"]["info"]
            total += int(info["tokenAmount"]["amount"])
        return total

    def send_transaction(self, tx_base64: str) -> str:
        return self.call(
            "sendTransaction",
            [tx_base64, {"encoding": "base64", "skipPreflight": True, "maxRetries": 3}],
        )

    def signature_status(self, signature: str, history: bool = False) -> str | None:
        """"ok" = potvrzeno, "failed" = na chainu, ale s chybou, None = zatím nevidím."""
        res = self.call("getSignatureStatuses", [[signature], {"searchTransactionHistory": history}], retries=1)
        status = ((res or {}).get("value") or [None])[0]
        if not status:
            return None
        if status.get("err"):
            log.warning("Transakce %s selhala: %s", signature, status["err"])
            return "failed"
        if status.get("confirmationStatus") in ("confirmed", "finalized"):
            return "ok"
        return None

    def wait_for_status(self, signature: str, timeout: float = 90.0) -> str | None:
        """"ok" = potvrzeno, "failed" = na chainu s chybou (už neprojde), None = zatím nevíme
        (mohla projít později – volající to ověří). Chyby RPC během čekání nejsou konec."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                status = self.signature_status(signature)
            except RpcError as exc:
                log.warning("Stav transakce %s teď nejde zjistit: %s", signature[:12], exc)
                status = None
            if status:
                return status
            time.sleep(1.0)
        log.warning("Transakce %s nebyla potvrzena do %ss", signature, timeout)
        return None

    def wait_for_confirmation(self, signature: str, timeout: float = 90.0) -> bool:
        return self.wait_for_status(signature, timeout) == "ok"
