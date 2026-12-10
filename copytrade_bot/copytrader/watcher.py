"""Okamžité zachycení obchodu přes websocket (logsSubscribe), jako to dělají profi boti.

Bez websocketu se bot ptá každé 2 s. S ním mu RPC samo pošle zprávu ve chvíli, kdy
peněženka tradera podepíše transakci – bot se hned probudí a obchod načte. Dotazování
zůstává jako záloha (kdyby websocket vypadl, nic se neztratí); když websocket prokazatelně
doručuje, běží záloha jen jednou za ws_poll_interval_sec (šetří kvótu RPC).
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


OPCODE_TEXT = 0x1
LIVENESS_SEC = 90.0  # tak dlouho bez jakékoli odpovědi (ani na ping) = spojení je mrtvé


class TradeWatcher(threading.Thread):
    """Websocket bota PROBUDÍ dřív – obchod se načte hned, ne až při dalším dotazu.

    Některá RPC (např. veřejné publicnode) websocket přijmou, ale zprávy o obchodech
    nikdy nepošlou. Kdyby se kvůli websocketu dotazovalo méně často, bot by byl pomalejší
    než bez něj. Proto se dotazování zpomalí (ws_poll_interval_sec) až ve chvíli, kdy je
    websocket připojený (connected) a přišla aspoň jedna zpráva o obchodu (delivering).
    Po výpadku spojení se hned vrací rychlé dotazování, dokud se odběr znovu nepotvrdí."""

    def __init__(self, ws_url: str, wallets: list[str], wake: threading.Event):
        super().__init__(daemon=True, name="trade-watcher")
        self.ws_url = ws_url
        self.wallets = wallets
        self.wake = wake
        self.connected = False  # odběr potvrzen
        self.delivering = False  # přišla aspoň jedna zpráva o obchodu (RPC websocket opravdu doručuje)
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
            except Exception as exc:  # výpadek spojení – zkusit znovu
                log.warning("Websocket spadl (%s), znovu za %.0f s", exc, 1.0 if self.connected else backoff)
            if self.connected:  # spojení fungovalo – po výpadku zkusit hned, ne s narostlým čekáním
                backoff = 1.0
            self.connected = False
            self._stop.wait(backoff)
            backoff = min(backoff * 2, 60)

    def _listen(self, websocket) -> None:
        ca = os.environ.get("SSL_CERT_FILE") or os.environ.get("REQUESTS_CA_BUNDLE")
        ws = websocket.create_connection(self.ws_url, timeout=30, sslopt={"ca_certs": ca} if ca else None)
        try:
            pending = set()
            for i, wallet in enumerate(self.wallets, start=1):
                ws.send(json.dumps({
                    "jsonrpc": "2.0", "id": i, "method": "logsSubscribe",
                    "params": [{"mentions": [wallet]}, {"commitment": "confirmed"}],
                }))
                pending.add(i)
            last_rx = opened = time.monotonic()
            warned = False
            while not self._stop.is_set():
                if pending and not warned and time.monotonic() - opened > 30:
                    warned = True
                    log.warning("RPC odběr přes websocket nepotvrdilo (veřejné RPC to nedělá) – obchody "
                                "zachytí dotazování každých pár sekund. Okamžité zachycení: Helius RPC")
                try:
                    opcode, data = ws.recv_data(control_frame=True)
                except websocket.WebSocketTimeoutException:
                    if time.monotonic() - last_rx > LIVENESS_SEC:
                        raise RuntimeError(f"{LIVENESS_SEC:.0f} s žádná odpověď ani na ping")
                    ws.ping()  # odpověď (pong) potvrdí, že spojení žije
                    continue
                last_rx = time.monotonic()
                if opcode != OPCODE_TEXT:
                    continue  # pong / ping
                msg = json.loads(data)
                if msg.get("id") in pending:
                    if "error" in msg:
                        raise RuntimeError(f"odběr odmítnut: {msg['error']}")
                    pending.discard(msg["id"])
                    if not pending:
                        self.connected = True
                        log.info("Websocket připojen, sleduji %d peněženek v reálném čase", len(self.wallets))
                        self.wake.set()  # po (znovu)připojení hned zkontrolovat, co se mezitím stalo
                elif msg.get("method") == "logsNotification":
                    if not self.delivering:
                        self.delivering = True
                        log.info("Websocket doručuje zprávy o obchodech")
                    self.wake.set()
                elif "error" in msg:
                    raise RuntimeError(msg["error"])
        finally:
            try:
                ws.close()
            except Exception:
                pass
