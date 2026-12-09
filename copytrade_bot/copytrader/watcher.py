"""Okamžité zachycení obchodu přes websocket (logsSubscribe), jako to dělají profi boti.

Bez websocketu se bot ptá každé 2 s. S ním mu RPC samo pošle zprávu ve chvíli, kdy
peněženka tradera podepíše transakci – bot se hned probudí a obchod načte. Dotazování
zůstává jako záloha (kdyby websocket vypadl, nic se neztratí).
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time

log = logging.getLogger(__name__)


def ws_url_from_rpc(rpc_url: str) -> str:
    if rpc_url.startswith("https://"):
        return "wss://" + rpc_url[len("https://"):]
    if rpc_url.startswith("http://"):
        return "ws://" + rpc_url[len("http://"):]
    return rpc_url


class TradeWatcher(threading.Thread):
    def __init__(self, ws_url: str, wallets: list[str], wake: threading.Event):
        super().__init__(daemon=True, name="trade-watcher")
        self.ws_url = ws_url
        self.wallets = wallets
        self.wake = wake
        self.connected = False
        self._stop = threading.Event()

    def stop(self) -> None:
        self._stop.set()

    def run(self) -> None:
        try:
            import websocket  # balíček websocket-client
        except ImportError:
            log.warning("Chybí balíček websocket-client (pip install -r requirements.txt), jedu jen dotazováním")
            return
        backoff = 1.0
        while not self._stop.is_set():
            try:
                self._listen(websocket)
                backoff = 1.0
            except Exception as exc:  # výpadek spojení – zkusit znovu
                log.warning("Websocket spadl (%s), znovu za %.0f s", exc, backoff)
            self.connected = False
            self._stop.wait(backoff)
            backoff = min(backoff * 2, 60)

    def _listen(self, websocket) -> None:
        ca = os.environ.get("SSL_CERT_FILE") or os.environ.get("REQUESTS_CA_BUNDLE")
        ws = websocket.create_connection(self.ws_url, timeout=30, sslopt={"ca_certs": ca} if ca else None)
        try:
            for i, wallet in enumerate(self.wallets, start=1):
                ws.send(json.dumps({
                    "jsonrpc": "2.0", "id": i, "method": "logsSubscribe",
                    "params": [{"mentions": [wallet]}, {"commitment": "confirmed"}],
                }))
            self.connected = True
            log.info("Websocket připojen, sleduji %d peněženek v reálném čase", len(self.wallets))
            self.wake.set()  # po (znovu)připojení radši hned zkontrolovat, co se mezitím stalo
            while not self._stop.is_set():
                try:
                    msg = json.loads(ws.recv())
                except websocket.WebSocketTimeoutException:
                    ws.ping()  # udržet spojení naživu
                    continue
                if msg.get("method") == "logsNotification":
                    self.wake.set()
                elif "error" in msg:
                    raise RuntimeError(msg["error"])
        finally:
            try:
                ws.close()
            except Exception:
                pass
