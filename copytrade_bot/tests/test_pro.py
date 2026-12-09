"""Profi funkce: rychlé zachycení (websocket), priority fee/Jito, držitelé, vlastní výstupy."""
import base64
import json
import threading

import pytest
from solders.keypair import Keypair
from solders.pubkey import Pubkey

from copytrader import watcher as watcher_mod
from copytrader.config import Config
from copytrader.executor import LiveExecutor
from copytrader.jupiter import priority_fee_param
from copytrader.rugcheck import top_holders_pct
from fixtures import MINT, buy_tx, sell_tx
from test_bot import NOW, FakeJupiter, make_bot

TOKENS = 5_000_000_000
PUMP = Pubkey.from_string("6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P")


def wallet():
    return str(Keypair().pubkey())


def pool():  # adresa programu (PDA) – mimo křivku, jako pool / bonding curve
    return str(Pubkey.find_program_address([bytes(Keypair().pubkey())], PUMP)[0])


# --- priority fee / Jito ----------------------------------------------------

def test_priority_fee_modes():
    assert priority_fee_param("dynamic", 1, 2_000_000, 3) == {
        "priorityLevelWithMaxLamports": {"maxLamports": 2_000_000, "priorityLevel": "veryHigh"}}
    assert priority_fee_param("jito", 1, 2, 500_000) == {"jitoTipLamports": 500_000}
    assert priority_fee_param("fixed", 100_000, 2, 3) == 100_000


def _live(mode, monkeypatch):
    from solders.hash import Hash
    from solders.message import MessageV0
    from solders.signature import Signature
    from solders.system_program import TransferParams, transfer
    from solders.transaction import VersionedTransaction

    kp = Keypair()
    ix = transfer(TransferParams(from_pubkey=kp.pubkey(), to_pubkey=Keypair().pubkey(), lamports=1))
    unsigned = VersionedTransaction.populate(MessageV0.try_compile(kp.pubkey(), [ix], [], Hash.default()),
                                             [Signature.default()])
    seen = {}

    class Jup:
        def swap_transaction(self, quote, pubkey, fee):
            seen["fee"] = fee
            return base64.b64encode(bytes(unsigned)).decode()

    class Rpc:
        def send_transaction(self, b64):
            seen["rpc"] = b64
            return "sig"

        def wait_for_confirmation(self, sig):
            return True

    class Resp:
        def raise_for_status(self):
            pass

    def fake_post(url, json, timeout):
        seen["jito"] = (url, json["params"][0])
        return Resp()

    monkeypatch.setattr("copytrader.executor.requests.post", fake_post)
    ex = LiveExecutor(Config(mode="live", private_key=str(kp), priority_fee_mode=mode), Jup(), Rpc())
    ex._execute({})
    return seen


def test_live_dynamic_fee_goes_to_jupiter(monkeypatch):
    seen = _live("dynamic", monkeypatch)
    assert "priorityLevelWithMaxLamports" in seen["fee"] and "jito" not in seen


def test_live_jito_sends_same_signed_tx_to_block_engine(monkeypatch):
    seen = _live("jito", monkeypatch)
    assert seen["fee"] == {"jitoTipLamports": 500_000}
    assert seen["jito"][0].startswith("https://mainnet.block-engine.jito.wtf")
    assert seen["jito"][1] == seen["rpc"]


# --- držitelé ---------------------------------------------------------------

def test_top_holders_ignore_pools_and_curves():
    holders = [(pool(), 800), (wallet(), 50), (wallet(), 30)] + [(wallet(), 1) for _ in range(15)]
    assert top_holders_pct(holders, 1000) == pytest.approx((50 + 30 + 8) / 1000 * 100)


def test_top_holders_zero_supply():
    assert top_holders_pct([(wallet(), 1)], 0) is None


def test_bot_skips_concentrated_token(tmp_path):
    bot, rpc, state, _, notes = make_bot(tmp_path)
    rpc.holders = ([(pool(), 500)] + [(wallet(), 45) for _ in range(10)], 1000)  # top 10 = 45 %
    rpc.add(buy_tx(2.0, TOKENS, sig="b1"))
    bot.poll_once()
    assert state.positions == {}
    assert any("top 10 peněženek drží 45 %" in m for m in notes.messages)


def test_bot_buys_spread_token_and_notes_it(tmp_path):
    bot, rpc, state, _, _ = make_bot(tmp_path)
    rpc.holders = ([(pool(), 700)] + [(wallet(), 2) for _ in range(50)], 1000)
    rpc.add(buy_tx(2.0, TOKENS, sig="b1"))
    bot.poll_once()
    assert MINT in state.positions
    assert "top 10 drží 2 %" in (tmp_path / "trades.csv").read_text()


def test_holder_check_backs_off_when_rpc_cannot(tmp_path):
    bot, rpc, state, _, _ = make_bot(tmp_path)
    calls = []
    orig = rpc.token_holders

    def counting(mint):
        calls.append(mint)
        return orig(mint)
    rpc.token_holders = counting  # holders=None -> RpcError jako na veřejném RPC
    rpc.add(buy_tx(2.0, TOKENS, sig="b1"))
    bot.poll_once()
    assert MINT in state.positions and len(calls) == 1
    rpc.add(buy_tx(2.0, TOKENS, sig="b2", block_time=1_000_005))
    bot.cfg.max_open_positions = 1  # druhý nákup stejného tokenu stejně neprojde, jde o počet dotazů
    bot.check_holders(state.positions[MINT])
    assert len(calls) == 1  # hodinu se nezkouší znovu (RPC to neumí)
    bot.now = lambda: NOW + 3601
    bot.check_holders(state.positions[MINT])
    assert len(calls) == 2


# --- vlastní výstupy --------------------------------------------------------

OURS = 250_000_000  # 0.1 SOL / 0.0004 SOL za token = 250 tokenů (6 des. míst)


def opened(tmp_path, **cfg):
    bot, rpc, state, jup, notes = make_bot(tmp_path, **cfg)
    rpc.add(buy_tx(2.0, TOKENS, sig="b1"))
    bot.poll_once()
    assert state.positions[MINT].token_raw == OURS
    return bot, rpc, state, jup, notes


def test_take_profit_sells_half_once_at_2x(tmp_path):
    bot, rpc, state, jup, notes = opened(tmp_path)
    jup.price = 0.0004 * 2.1
    bot.check_exits()
    pos = state.positions[MINT]
    assert pos.take_profit_done and pos.token_raw == OURS // 2
    assert state.realized_pnl_sol == pytest.approx(0.05 * 2.1 - 0.05, rel=0.01)
    bot.check_exits()  # podruhé už ne
    assert pos.token_raw == OURS // 2
    assert sum("Take profit" in m for m in notes.messages) == 1
    # trader pak prodá vše -> prodá se i zbytek
    rpc.add(sell_tx(TOKENS, TOKENS, 4.0, sig="s1"))
    bot.poll_once()
    assert state.positions == {}
    assert state.trader_stats["orangie"].closed == 1 and state.trader_stats["orangie"].wins == 1


def test_stop_loss_sells_everything(tmp_path):
    bot, rpc, state, jup, notes = opened(tmp_path, trader_max_loss_sol=0, max_daily_loss_sol=0)
    jup.price = 0.0004 * 0.35
    bot.check_exits()
    assert state.positions == {}
    assert state.realized_pnl_sol == pytest.approx(-0.065, rel=0.01)
    assert any("Stop loss" in m for m in notes.messages)
    assert "Stop loss -65 %" in (tmp_path / "trades.csv").read_text()


def test_small_dip_does_nothing(tmp_path):
    bot, rpc, state, jup, _ = opened(tmp_path)
    jup.price = 0.0004 * 0.7
    bot.check_exits()
    assert state.positions[MINT].token_raw == OURS


def test_max_hold_closes_old_position(tmp_path):
    bot, rpc, state, jup, notes = opened(tmp_path, max_hold_hours=1)
    bot.now = lambda: NOW + 3601
    bot.check_exits()
    assert state.positions == {}
    assert any("max_hold_hours" in m for m in notes.messages)


def test_no_price_no_action_and_take_profit_retried(tmp_path):
    bot, rpc, state, jup, _ = opened(tmp_path)
    jup.down = True
    bot.check_exits()
    assert state.positions[MINT].token_raw == OURS and not state.positions[MINT].take_profit_done


def test_failed_take_profit_sale_is_retried(tmp_path):
    bot, rpc, state, jup, notes = opened(tmp_path)
    jup.price = 0.0008
    real_sell = bot.executor.sell
    bot.executor.sell = lambda *a: (_ for _ in ()).throw(__import__("copytrader.executor").executor.SkipTrade("rpc"))
    bot.check_exits()
    assert not state.positions[MINT].take_profit_done
    assert any("Vlastní výstup" in m for m in notes.messages)
    bot.executor.sell = real_sell
    bot.check_exits()  # hned ne – prodleva po chybě (1 min)
    assert not state.positions[MINT].take_profit_done
    bot.now = lambda: NOW + 61
    bot.check_exits()
    assert state.positions[MINT].take_profit_done


def test_exits_disabled(tmp_path):
    bot, rpc, state, jup, _ = opened(tmp_path, take_profit_x=0, stop_loss_pct=0, max_hold_hours=0)
    jup.price = 0.01
    bot.check_exits()
    assert state.positions[MINT].token_raw == OURS


# --- websocket --------------------------------------------------------------

def test_ws_url_from_rpc():
    assert watcher_mod.ws_url_from_rpc("https://mainnet.helius-rpc.com/?api-key=K") == \
        "wss://mainnet.helius-rpc.com/?api-key=K"


def test_watcher_subscribes_each_wallet_and_wakes(monkeypatch):
    sent, wake = [], threading.Event()

    class Timeout(Exception):
        pass

    class FakeWs:
        msgs = [json.dumps({"jsonrpc": "2.0", "result": 1, "id": 1}),
                json.dumps({"jsonrpc": "2.0", "result": 2, "id": 2}),
                json.dumps({"jsonrpc": "2.0", "method": "logsNotification", "params": {}})]

        def send(self, m):
            sent.append(json.loads(m))

        def recv_data(self, control_frame=False):
            if self.msgs:
                return 1, self.msgs.pop(0)
            w.stop()
            raise Timeout()

        def ping(self):
            pass

        def close(self):
            pass

    class FakeModule:
        WebSocketTimeoutException = Timeout

        @staticmethod
        def create_connection(url, timeout, sslopt):
            assert url == "wss://x"
            return FakeWs()

    w = watcher_mod.TradeWatcher("wss://x", ["A", "B"], wake)
    w._listen(FakeModule)
    assert [m["params"][0]["mentions"] for m in sent] == [["A"], ["B"]]
    assert wake.is_set() and w.connected and w.delivering


def _fake_ws_module(frames, now):
    """frames: seznam (opcode, text) nebo "timeout"; now: [čas] pro time.monotonic."""
    class Timeout(Exception):
        pass

    class FakeWs:
        pings = 0

        def send(self, m):
            pass

        def recv_data(self, control_frame=False):
            if not frames:
                raise AssertionError("došly zprávy")
            f = frames.pop(0)
            if f == "timeout":
                now[0] += 30
                raise Timeout()
            return f

        def ping(self):
            FakeWs.pings += 1

        def close(self):
            pass

    class FakeModule:
        WebSocketTimeoutException = Timeout

        @staticmethod
        def create_connection(url, timeout, sslopt):
            return FakeWs()

    return FakeModule, FakeWs


def test_watcher_not_connected_until_subscription_acked_and_rejects_errors(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(watcher_mod.time, "monotonic", lambda: now[0])
    ack = (1, json.dumps({"jsonrpc": "2.0", "result": 5, "id": 1}))
    err = (1, json.dumps({"jsonrpc": "2.0", "error": {"code": -32601, "message": "nope"}, "id": 2}))
    mod, _ = _fake_ws_module([ack, err], now)
    w = watcher_mod.TradeWatcher("wss://x", ["A", "B"], threading.Event())
    with pytest.raises(RuntimeError, match="odběr odmítnut"):
        w._listen(mod)
    assert not w.connected


def test_watcher_detects_dead_connection_via_missing_pong(monkeypatch):
    now = [0.0]
    monkeypatch.setattr(watcher_mod.time, "monotonic", lambda: now[0])
    ack = (1, json.dumps({"jsonrpc": "2.0", "result": 5, "id": 1}))
    pong = (0xA, b"")
    mod, ws = _fake_ws_module([ack, "timeout", pong, "timeout", "timeout", "timeout", "timeout"], now)
    w = watcher_mod.TradeWatcher("wss://x", ["A"], threading.Event())
    with pytest.raises(RuntimeError, match="žádná odpověď"):
        w._listen(mod)
    assert w.connected and not w.delivering and ws.pings == 4  # pong po prvním pingu spojení prodloužil
