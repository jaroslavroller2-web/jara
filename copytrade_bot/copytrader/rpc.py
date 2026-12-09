"""Tenký klient pro Solana JSON-RPC s opakováním při chybách a rate limitu."""
from __future__ import annotations

import logging
import time
from typing import Any

import requests

log = logging.getLogger(__name__)


class RpcError(Exception):
    pass


class SolanaRpc:
    def __init__(self, url: str, timeout: float = 15.0, retries: int = 4):
        self.url = url
        self.timeout = timeout
        self.retries = retries
        self.session = requests.Session()
        self._id = 0

    def call(self, method: str, params: list | None = None, retries: int | None = None) -> Any:
        delay = 0.5
        last_err: Exception | None = None
        retries = self.retries if retries is None else retries
        for attempt in range(retries + 1):
            self._id += 1
            payload = {"jsonrpc": "2.0", "id": self._id, "method": method, "params": params or []}
            try:
                resp = self.session.post(self.url, json=payload, timeout=self.timeout)
                if resp.status_code == 429 or resp.status_code >= 500:
                    raise RpcError(f"HTTP {resp.status_code}")
                resp.raise_for_status()
                data = resp.json()
                if "error" in data:
                    raise RpcError(f"{method}: {data['error']}")
                return data.get("result")
            except (requests.RequestException, RpcError, ValueError) as exc:
                last_err = exc
                if attempt < retries:
                    time.sleep(delay)
                    delay = min(delay * 2, 8)
        raise RpcError(f"{method} selhalo: {last_err}")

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
        hned, bez opakování), Helius ano."""
        largest = self.call("getTokenLargestAccounts", [mint, {"commitment": "confirmed"}], retries=0)
        supply = self.call("getTokenSupply", [mint, {"commitment": "confirmed"}], retries=0)
        accounts = (largest or {}).get("value") or []
        addresses = [a["address"] for a in accounts]
        infos = self.call("getMultipleAccounts", [addresses, {"encoding": "jsonParsed"}], retries=1) if addresses else {}
        owners = []
        for acc, info in zip(accounts, (infos or {}).get("value") or []):
            owner = (((info or {}).get("data") or {}).get("parsed") or {}).get("info", {}).get("owner")
            if owner:
                owners.append((owner, int(acc["amount"])))
        return owners, int(supply["value"]["amount"])

    def get_balance(self, address: str) -> int:
        res = self.call("getBalance", [address, {"commitment": "confirmed"}])
        return int(res["value"])

    def get_token_balance(self, owner: str, mint: str) -> int:
        """Součet surových jednotek daného tokenu ve všech token účtech vlastníka."""
        res = self.call(
            "getTokenAccountsByOwner",
            [owner, {"mint": mint}, {"encoding": "jsonParsed", "commitment": "confirmed"}],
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

    def wait_for_confirmation(self, signature: str, timeout: float = 60.0) -> bool:
        """True = potvrzeno bez chyby, False = transakce selhala nebo vypršel čas."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            res = self.call(
                "getSignatureStatuses", [[signature], {"searchTransactionHistory": False}]
            )
            status = (res or {}).get("value", [None])[0]
            if status:
                if status.get("err"):
                    log.warning("Transakce %s selhala: %s", signature, status["err"])
                    return False
                if status.get("confirmationStatus") in ("confirmed", "finalized"):
                    return True
            time.sleep(1.0)
        log.warning("Transakce %s nebyla potvrzena do %ss", signature, timeout)
        return False
