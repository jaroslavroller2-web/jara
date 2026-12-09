"""Opravy z druhé revize odolnosti: selhané prodeje bez zacyklení, restart uprostřed
swapu, prodej tradera během nepotvrzeného nákupu, chyby Jupiteru, RPC 403, požadavky
z příkazové řádky, pořadí pojistek u velikosti nákupu."""
import base64
import json
import time

import pytest
import requests
from solders.keypair import Keypair

from copytrader.__main__ import main
from copytrader.config import Config, Trader, load_config
from copytrader.executor import LiveExecutor, PendingTx, PENDING_EXPIRY_SEC, SkipTrade, SwapFailed
from copytrader.jupiter import Jupiter, JupiterError, is_route_error
from copytrader.parser import SwapSignal
from copytrader.rpc import RpcError, SolanaRpc
from copytrader.state import Position, State
from fixtures import MINT, WALLET
from test_bot import NOW, FakeJupiter, Silent
from test_robust import OURS, Rpc, bot_with, live, sig_buy
from test_sizing import pct_bot

TRADER = Trader("orangie", WALLET)


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr("copytrader.executor.time.sleep", lambda s: None)


def sell_signal(fraction=1.0, block_time=NOW + 5):
    return SwapSignal(side="sell", wallet=WALLET, mint=MINT, signature="ts", block_time=block_time,
                      token_amount_raw=OURS, decimals=6, quote="SOL", quote_amount=0.5, sell_fraction=fraction)


def unsigned_tx(kp):
    from solders.hash import Hash
    from solders.message import MessageV0
    from solders.signature import Signature
    from solders.system_program import TransferParams, transfer
    from solders.transaction import VersionedTransaction

    ix = transfer(TransferParams(from_pubkey=kp.pubkey(), to_pubkey=Keypair().pubkey(), lamports=1))
    tx = VersionedTransaction.populate(MessageV0.try_compile(kp.pubkey(), [ix], [], Hash.default()),
                                       [Signature.default()])
    return base64.b64encode(bytes(tx)).decode()


class Killed(BaseException):
    """Jako kill -9 / výpadek proudu uprostřed odesílání."""


class RealSendRpc(Rpc):
    def __init__(self, status="ok", **kw):
        super().__init__(**kw)
        self.wait_status = status

    def send_transaction(self, b64):
        raise Killed()

    def wait_for_status(self, sig):
        return self.wait_status


def real_live(rpc, **cfg):
    kp = Keypair()
    ex = LiveExecutor(Config(mode="live", private_key=str(kp), max_roundtrip_loss_pct=0, rug_checks=False,
                             max_top10_holders_pct=0, trader_max_loss_sol=0, max_daily_loss_sol=0, **cfg),
                      FakeJupiter(), rpc)
    ex.jup.swap_transaction = lambda q, pk, fee: unsigned_tx(kp)
    return ex


# --- 1. transakce, která na chainu selhala ------------------------------------

def test_failed_on_chain_swap_raises_swapfailed_and_buy_is_not_tracked(tmp_path):
    rpc = RealSendRpc(status="failed", balance=0)
    rpc.send_transaction = lambda b64: "x"
    ex = real_live(rpc)
    bot, state, notes = bot_with(tmp_path, ex)
    state.positions.clear()
    ex.available_sol = lambda: 5.0
    with pytest.raises(SwapFailed, match="selhala"):
        bot.on_buy(TRADER, sig_buy())
    assert state.pending_buys == {} and state.invested_sol == 0


def test_swap_failure_clears_unsellable_timer(tmp_path):
    bot, state, _ = bot_with(tmp_path, live(Rpc()))
    pos = state.positions[MINT]
    pos.unsellable_since = NOW - 100
    bot._exit_failed(pos, SwapFailed("skluz"))
    assert pos.unsellable_since is None and pos.exit_failures == 1


# --- 2. restart / pád uprostřed swapu -----------------------------------------

def test_buy_is_journaled_before_send_and_not_bought_twice_after_crash(tmp_path):
    ex = real_live(RealSendRpc(balance=0))
    bot, state, _ = bot_with(tmp_path, ex)
    state.positions.clear()
    ex.available_sol = lambda: 5.0
    with pytest.raises(Killed):
        bot.on_buy(TRADER, sig_buy())
    saved = State.load(tmp_path, 5)  # co zůstalo na disku po „pádu“
    (sig, info), = saved.pending_buys.items()
    assert info["mint"] == MINT and info["trader"] == "orangie" and info["lamports"] > 0 and info["at"]
    # po restartu bot vidí stejný nákup tradera znovu – podruhé nekoupí
    bot2, _, _ = bot_with(tmp_path, ex)
    bot2.state = saved
    with pytest.raises(SkipTrade, match="už držíme"):
        bot2.on_buy(TRADER, sig_buy())


def test_sell_is_journaled_before_send(tmp_path):
    ex = real_live(RealSendRpc())
    bot, state, _ = bot_with(tmp_path, ex)
    with pytest.raises(Killed):
        bot.sell_position(state.positions[MINT], OURS, True, None, "test")
    pos = State.load(tmp_path, 5).positions[MINT]
    assert pos.pending_sig and pos.pending_before == OURS and pos.pending_amount == OURS and pos.pending_full


def test_successful_buy_leaves_no_pending_entry(tmp_path):
    rpc = RealSendRpc(balance=0)
    reads = iter([0, OURS])
    rpc.get_token_balance = lambda o, m, retries=None: next(reads, OURS)
    rpc.send_transaction = lambda b64: "x"
    ex = real_live(rpc)
    bot, state, _ = bot_with(tmp_path, ex)
    state.positions.clear()
    ex.available_sol = lambda: 5.0
    bot.on_buy(TRADER, sig_buy())
    assert state.pending_buys == {} and state.positions[MINT].token_raw == OURS


def test_stop_flag_ends_polling_between_signatures(tmp_path):
    bot, state, _ = bot_with(tmp_path, live(Rpc()))
    bot.stop.set()
    bot.poll_once()  # nic nespadne, nic se nečte
    bot.cfg.use_websocket = False
    bot.run_forever()  # se zastavením rovnou uloží a skončí
    assert any("Bot zastaven" in m for m in bot.notifier.messages)


# --- 3. trader prodal, zatímco náš nákup čekal na potvrzení ----------------------

def pending_buy_bot(tmp_path):
    rpc = Rpc(balance=0)
    ex = live(rpc, confirmed=False, rug_checks=False, max_top10_holders_pct=0)
    bot, state, notes = bot_with(tmp_path, ex)
    state.positions.clear()
    ex.available_sol = lambda: 5.0
    with pytest.raises(PendingTx):
        bot.on_buy(TRADER, sig_buy())
    return bot, state, notes, rpc, ex


def test_trader_full_exit_during_pending_buy_is_sold_when_buy_lands(tmp_path):
    bot, state, notes, rpc, ex = pending_buy_bot(tmp_path)
    bot.on_sell(TRADER, sell_signal(1.0))
    assert any("náš nákup ještě čeká" in m for m in notes.messages)
    rpc.status, rpc.balance = "ok", 240_000_000
    ex._execute = lambda q, journal=None: (rpc.__setattr__("balance", 0), ("sigS", True))[1]
    bot.check_exits()
    assert state.pending_buys == {} and MINT not in state.positions  # koupeno a hned prodáno
    assert state.trader_stats["orangie"].recent_exits  # rychlý prodej vyhodnocen


def test_trader_partial_sell_during_pending_buy_sells_same_share(tmp_path):
    bot, state, notes, rpc, ex = pending_buy_bot(tmp_path)
    bot.on_sell(TRADER, sell_signal(0.5))
    rpc.status, rpc.balance = "ok", 240_000_000
    ex._execute = lambda q, journal=None: (rpc.__setattr__("balance", 120_000_000), ("sigS", True))[1]
    bot.check_exits()
    pos = state.positions[MINT]
    assert pos.token_raw == 120_000_000 and pos.trader_sold and not pos.exit_requested


# --- 4. potvrzený prodej, který RPC zatím neukazuje ---------------------------

def test_confirmed_sell_with_lagging_balance_is_not_resold(tmp_path):
    rpc = Rpc()
    ex = live(rpc, FakeJupiter(price=0.0001), confirmed=False)
    bot, state, _ = bot_with(tmp_path, ex)
    bot.check_exits()  # stop loss odeslán, nepotvrzen
    rpc.status = "ok"  # potvrzeno, ale zůstatek pořád ukazuje tokeny (zpožděný uzel)
    sent = []
    ex._execute = lambda q, journal=None: (sent.append(1), ("sigQ", True))[1]
    bot.check_exits()
    assert sent == [] and state.positions[MINT].pending_sig == "sigP"
    state.positions[MINT].pending_at = time.time() - 3 * PENDING_EXPIRY_SEC
    bot.check_exits()  # pořád nejde přečíst -> zaúčtovat podle nabídky, ne jako ztrátu celé pozice
    assert sent == [] and state.positions == {}
    assert state.realized_pnl_sol == pytest.approx(0.025 - 0.1, rel=0.01)


# --- 5. chyby Jupiteru: jen „žádná cesta“ = neprodejné ------------------------

@pytest.mark.parametrize("code,body,route", [
    (400, {"error": "Could not find any route", "errorCode": "COULD_NOT_FIND_ANY_ROUTE"}, True),
    (400, {"errorCode": "TOKEN_NOT_TRADABLE"}, True),
    (401, {"message": "Unauthorized"}, False),
    (403, {"error": "Forbidden"}, False),
    (404, {"message": "Not Found"}, False),
    (400, {"error": "invalid amount"}, False),
])
def test_route_errors(code, body, route, monkeypatch):
    assert is_route_error(code, body) is route

    class Resp:
        status_code = code

        def json(self):
            return body

    jup = Jupiter("https://x")
    monkeypatch.setattr(jup.session, "get", lambda *a, **k: Resp())
    with pytest.raises(JupiterError) as e:
        jup.quote_sell(MINT, 1, 100)
    assert e.value.route is route and e.value.transient is False  # klíč/adresa není výpadek


def test_unsellable_position_rechecked_before_write_off(tmp_path):
    bot, state, notes = bot_with(tmp_path, live(Rpc(), FakeJupiter(price=0.0004)))
    pos = state.positions[MINT]
    pos.unsellable_since = NOW - 25 * 3600  # dávno, ale teď už Jupiter cenu dá
    bot.check_exits()
    assert MINT in state.positions and pos.unsellable_since is None
    assert not any("odepsáno" in m for m in notes.messages)


def test_successful_price_check_resets_failure_backoff(tmp_path):
    bot, state, _ = bot_with(tmp_path, live(Rpc(), FakeJupiter(price=0.0004)))
    pos = state.positions[MINT]
    pos.exit_failures = 8
    bot.check_exits()
    assert pos.exit_failures == 0
    bot._exit_failed(pos, SkipTrade("blip"))
    assert pos.next_exit_try == NOW + 60  # nová série začíná na 1 min, ne na 1 h


# --- 6. rychlý prodej se vyhodnotí i u prodeje, který čekal -----------------

def test_quick_dump_counted_when_pending_sell_resolves(tmp_path):
    rpc = Rpc()
    ex = live(rpc, FakeJupiter(price=0.0001), confirmed=False)
    bot, state, _ = bot_with(tmp_path, ex, opened_at=NOW)
    bot.cfg.quick_dump_sec, bot.cfg.max_quick_dumps = 60, 3
    with pytest.raises(PendingTx):
        bot.on_sell(TRADER, sell_signal(1.0, block_time=NOW + 10))
    assert state.trader_stats.get("orangie") is None or state.trader_stats["orangie"].recent_exits == []
    rpc.status, rpc.balance = "ok", 0
    bot.check_exits()
    assert state.positions == {} and state.trader_stats["orangie"].recent_exits == [True]


# --- 7. RPC: „403“ v textu chyby neznamená nepodporovanou metodu ----------------

def test_rpc_unsupported_only_from_structured_errors(monkeypatch):
    rpc = SolanaRpc("https://rpc.example/?api-key=1a2b4030-0000", retries=1)

    def conn_error(*a, **k):
        raise requests.ConnectionError("Max retries exceeded with url: /?api-key=1a2b4030-0000")
    monkeypatch.setattr(rpc.session, "post", conn_error)
    monkeypatch.setattr("copytrader.rpc.time.sleep", lambda s: None)
    with pytest.raises(RpcError) as e:
        rpc.call("getBalance", [])
    assert not e.value.unsupported

    class Resp:
        def __init__(self, code, data):
            self.status_code, self.data = code, data

        def raise_for_status(self):
            pass

        def json(self):
            return self.data

    calls = []
    monkeypatch.setattr(rpc.session, "post", lambda *a, **k: calls.append(1) or Resp(
        200, {"error": {"code": -32005, "message": "Node is behind by 1403 slots"}}))
    with pytest.raises(RpcError) as e:
        rpc.call("getBalance", [])
    assert not e.value.unsupported and len(calls) == 2  # zkouší znovu

    monkeypatch.setattr(rpc.session, "post", lambda *a, **k: Resp(403, {}))
    with pytest.raises(RpcError) as e:
        rpc.call("getTokenLargestAccounts", [])
    assert e.value.unsupported


# --- 8. unpause / reset-equity přes běžícího bota -----------------------------

def test_cli_request_survives_running_bot_save(tmp_path):
    bot, state, notes = bot_with(tmp_path, live(Rpc()))
    state.start_equity, state.drawdown_notified = 10.0, True
    state.save()
    cfg = tmp_path / "config.yaml"
    cfg.write_text(f"state_dir: {tmp_path}\ntraders:\n  - name: orangie\n    wallet: {WALLET}\n")
    main(["--config", str(cfg), "reset-equity"])
    state.save()  # běžící bot uloží svoje (staré) hodnoty – dřív tím reset zmizel
    bot.apply_requests()
    assert state.start_equity is None and not state.drawdown_notified
    assert not json.loads((tmp_path / "state.json").read_text())["drawdown_notified"]


# --- 9. velikost nákupu: pořadí pojistek, status, nesmyslný strop --------------

def test_drawdown_alert_fires_before_small_account_skip(tmp_path):
    from fixtures import buy_tx
    bot, rpc, state, _, notes = pct_bot(tmp_path, max_drawdown_pct=40)
    state.start_equity, state.paper_sol_balance = 1.0, 0.55
    rpc.add(buy_tx(2.0, 1000, sig="b1"))
    bot.poll_once()
    assert state.drawdown_notified and any("Pojistka" in m for m in notes.messages)


def test_config_cap_below_min_buy(tmp_path, monkeypatch):
    monkeypatch.delenv("RPC_URL", raising=False)
    path = tmp_path / "config.yaml"
    # starší config bez position_pct: dál pevná částka (bot musí naběhnout a hlídat pozice)
    path.write_text("buy_amount_sol: 0.02\ntraders:\n  - name: a\n    wallet: W\n")
    cfg = load_config(path)
    assert cfg.position_pct == 0 and cfg.buy_amount_sol == 0.02
    # nově zapsaný nesmysl odmítnout
    path.write_text("position_pct: 5\nbuy_amount_sol: 0.02\ntraders:\n  - name: a\n    wallet: W\n")
    with pytest.raises(SystemExit, match="min_buy_sol"):
        load_config(path)


def test_status_next_buy_uses_bot_rules(tmp_path, capsys, monkeypatch):
    state = State.load(tmp_path, 1.0)
    state.positions["A"] = Position(mint="A", trader="orangie", token_raw=1, decimals=6, cost_sol=0.29,
                                    opened_at=0)
    state.paper_sol_balance = 0.71
    state.save()
    cfg = tmp_path / "config.yaml"
    cfg.write_text(f"state_dir: {tmp_path}\nexit_check_sec: 15\ntraders:\n  - name: orangie\n    wallet: {WALLET}\n")
    monkeypatch.setattr("copytrader.__main__.Jupiter.quote_sell",
                        lambda self, *a: (_ for _ in ()).throw(JupiterError("offline")))
    main(["--config", str(cfg), "status"])
    out = capsys.readouterr().out
    assert "Příští nákup: žádný" in out and "30 % účtu" in out


# --- třetí revize ---------------------------------------------------------------

def test_failing_stop_loss_backs_off_exponentially(tmp_path):
    """Úspěšná cena nesmí nulovat prodlevu, když prodej pořád selhává (poplatek za každý pokus)."""
    rpc = Rpc()
    ex = live(rpc, FakeJupiter(price=0.0001), confirmed=True)
    sent = []

    def failing(q, journal=None):
        sent.append(1)
        raise SwapFailed("skluz")
    ex._execute = failing
    bot, state, notes = bot_with(tmp_path, ex)
    t = NOW
    for _ in range(240):  # hodina po 15 s
        bot.now = lambda t=t: t
        bot.check_exits()
        t += 15
    assert len(sent) <= 7  # 1, 2, 4, 8, 16, 32 min – ne 60×
    assert sum("nepovedl" in m for m in notes.messages) == 1


def test_healthy_price_check_resets_old_failures(tmp_path):
    bot, state, _ = bot_with(tmp_path, live(Rpc(), FakeJupiter(price=0.0004)))
    pos = state.positions[MINT]
    pos.exit_failures = 8
    bot.check_exits()  # nic se neprodává
    assert pos.exit_failures == 0


def test_replayed_partial_sell_after_crash_is_not_sold_again(tmp_path):
    rpc = Rpc()
    ex = live(rpc, FakeJupiter(price=0.0004), confirmed=False)
    bot, state, _ = bot_with(tmp_path, ex)
    signal = sell_signal(0.5)
    with pytest.raises(PendingTx):
        bot.on_sell(TRADER, signal)
    pos = state.positions[MINT]
    assert pos.pending_trader_sig == signal.signature
    # restart: stejný prodej tradera se přečte znovu, náš první prodej mezitím prošel
    rpc.status, rpc.balance = "ok", OURS // 2
    sent = []
    ex._execute = lambda q, journal=None: (sent.append(1), ("sigX", True))[1]
    bot.on_sell(TRADER, signal)
    assert sent == []
    bot.check_exits()
    assert state.positions[MINT].token_raw == OURS // 2 and sent == []


def test_second_partial_sell_while_first_pending_sells_share_of_remainder(tmp_path):
    rpc = Rpc()
    ex = live(rpc, FakeJupiter(price=0.0004), confirmed=False)
    bot, state, _ = bot_with(tmp_path, ex)
    with pytest.raises(PendingTx):
        bot.on_sell(TRADER, sell_signal(0.5))
    rpc.status, rpc.balance = "ok", OURS // 2  # první polovina prošla
    amounts = []

    def execute(q, journal=None):
        amounts.append(journal["amount"])
        rpc.balance -= journal["amount"]
        return "sigY", True
    ex._execute = execute
    second = SwapSignal(side="sell", wallet=WALLET, mint=MINT, signature="ts2", block_time=NOW + 6,
                        token_amount_raw=1, decimals=6, quote="SOL", quote_amount=0.1, sell_fraction=0.5)
    bot.on_sell(TRADER, second)
    assert amounts == [OURS // 4]  # polovina ze zbytku, ne celý zbytek
    assert state.positions[MINT].token_raw == OURS // 4


def test_request_applied_once_even_if_file_cannot_be_deleted(tmp_path, monkeypatch):
    bot, state, notes = bot_with(tmp_path, live(Rpc()))
    cfg = tmp_path / "config.yaml"
    cfg.write_text(f"state_dir: {tmp_path}\ntraders:\n  - name: orangie\n    wallet: {WALLET}\n")
    main(["--config", str(cfg), "reset-equity"])
    monkeypatch.setattr("pathlib.Path.unlink", lambda self, *a, **k: (_ for _ in ()).throw(PermissionError("ro")))
    for _ in range(3):
        bot.apply_requests()
        state.start_equity, state.drawdown_notified = 1.0, True  # pojistka pak zase sepne
    assert state.drawdown_notified  # druhé a třetí kolo požadavek znovu neprovedlo
    assert sum("resetována" in m for m in notes.messages) == 1
    assert sum("nejde smazat" in m for m in notes.messages) == 1


def test_unreadable_requests_folder_does_not_crash(tmp_path, monkeypatch):
    bot, state, _ = bot_with(tmp_path, live(Rpc()))
    (tmp_path / "requests").mkdir()
    monkeypatch.setattr("pathlib.Path.is_dir", lambda self: (_ for _ in ()).throw(PermissionError("no")))
    bot.apply_requests()


def test_unpause_works_for_any_trader_name(tmp_path):
    bot, state, notes = bot_with(tmp_path, live(Rpc()))
    state.paused_traders["cupsey/alt"] = "test"
    state.save()
    cfg = tmp_path / "config.yaml"
    cfg.write_text(f"state_dir: {tmp_path}\ntraders:\n  - name: orangie\n    wallet: {WALLET}\n")
    main(["--config", str(cfg), "unpause", "cupsey/alt"])
    bot.apply_requests()
    assert "cupsey/alt" not in state.paused_traders


def test_paper_buy_skipped_when_jupiter_rejects_key(tmp_path):
    from test_bot import make_bot
    from fixtures import buy_tx

    class NoKey(FakeJupiter):
        def quote_buy(self, mint, lamports, slippage):
            raise JupiterError("quote selhal: HTTP 401", transient=False, route=False)
    bot, rpc, state, _, notes = make_bot(tmp_path, jup=NoKey())
    rpc.add(buy_tx(2.0, 1000, sig="b1"))
    bot.poll_once()
    assert state.positions == {}  # žádný „nákup“ za cenu tradera
    assert any("API klíč" in m for m in notes.messages)
