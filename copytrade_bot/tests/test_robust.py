"""Odolnost: nepotvrzené transakce, prodleva po chybách, odpis neprodejných tokenů,
kontrola držitelů a RPC, které metodu nepodporuje."""
import time

import pytest
from solders.keypair import Keypair

from copytrader.bot import CopyBot
from copytrader.config import Config, Trader
from copytrader.executor import LiveExecutor, PendingTx, SkipTrade, Unsellable
from copytrader.jupiter import JupiterError
from copytrader.parser import SwapSignal
from copytrader.rpc import RpcError
from copytrader.rugcheck import top_holders_pct
from copytrader.state import Position, State
from fixtures import MINT, WALLET, buy_tx
from test_bot import NOW, FakeJupiter, Silent, make_bot

OURS = 250_000_000


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr("copytrader.executor.time.sleep", lambda s: None)


class Rpc:
    """Peněženka bota: zůstatek tokenu + stavy transakcí."""

    def __init__(self, balance=OURS, status=None):
        self.balance, self.status, self.balance_error = balance, status, None

    def get_token_balance(self, owner, mint, retries=None):
        if self.balance_error:
            raise self.balance_error
        return self.balance

    def get_transaction(self, sig):
        return None

    def signature_status(self, sig, history=False):
        return self.status


def live(rpc, jup=None, confirmed=False, sold_on_chain=0, **cfg):
    ex = LiveExecutor(Config(mode="live", private_key=str(Keypair()), max_roundtrip_loss_pct=0,
                             trader_max_loss_sol=0, max_daily_loss_sol=0, **cfg), jup or FakeJupiter(), rpc)

    def execute(quote, journal=None):
        rpc.balance -= sold_on_chain  # co se na chainu doopravdy stalo
        return "sigP", confirmed
    ex._execute = execute
    return ex


def bot_with(tmp_path, ex, opened_at=NOW - 3600):
    cfg = ex.cfg
    cfg.state_dir, cfg.traders = str(tmp_path), [Trader("orangie", WALLET)]
    state = State.load(tmp_path, 5)
    state.positions[MINT] = Position(mint=MINT, trader="orangie", token_raw=OURS, decimals=6,
                                     cost_sol=0.1, opened_at=opened_at)
    notes = Silent()
    bot = CopyBot(cfg, None, ex, state, notes, now=lambda: NOW)
    return bot, state, notes


# --- nepotvrzený prodej -------------------------------------------------------

def test_unconfirmed_take_profit_that_landed_is_booked_once(tmp_path, monkeypatch):
    rpc = Rpc()
    jup = FakeJupiter(price=0.0008)
    ex = live(rpc, jup, confirmed=False, sold_on_chain=0)  # potvrzení nepřišlo, tokeny zatím neubyly
    bot, state, notes = bot_with(tmp_path, ex)
    bot.check_exits()
    pos = state.positions[MINT]
    assert pos.pending_sig == "sigP" and pos.pending_tp and not pos.take_profit_done
    assert state.realized_pnl_sol == 0

    # transakce nakonec prošla: polovina tokenů je pryč
    rpc.balance, rpc.status = OURS // 2, "ok"
    bot.check_exits()
    pos = state.positions[MINT]
    assert pos.pending_sig is None and pos.take_profit_done and pos.token_raw == OURS // 2
    assert state.realized_pnl_sol == pytest.approx(0.1 - 0.05, rel=0.01)  # 125 tokenů × 0.0008 − 0.05
    bot.check_exits()  # take profit se neopakuje
    assert state.positions[MINT].token_raw == OURS // 2


def test_failed_pending_sell_backs_off_then_retries(tmp_path):
    rpc = Rpc()
    ex = live(rpc, FakeJupiter(price=0.0001), confirmed=False)
    bot, state, notes = bot_with(tmp_path, ex)
    bot.check_exits()  # stop loss odeslán, nepotvrzen
    assert state.positions[MINT].pending_sig == "sigP"
    rpc.status = "failed"
    sent = []
    ex._execute = lambda q, journal=None: (sent.append(1), rpc.__setattr__("balance", 0), ("sigQ", True))[2]
    for _ in range(5):  # selhaný se zahodí, ale nový swap jde až po prodlevě (ne každých 15 s)
        bot.check_exits()
    pos = state.positions[MINT]
    assert sent == [] and pos.pending_sig is None and pos.exit_failures == 1
    assert sum("nepovedl" in m for m in notes.messages) == 1
    bot.now = lambda: NOW + 61
    bot.check_exits()
    assert sent == [1] and state.positions == {} and state.realized_pnl_sol < 0


def test_pending_sell_still_unknown_blocks_second_sale(tmp_path):
    rpc = Rpc()
    ex = live(rpc, FakeJupiter(price=0.0001), confirmed=False)
    bot, state, _ = bot_with(tmp_path, ex)
    bot.check_exits()
    calls = []
    ex.sell = lambda *a: calls.append(a)
    bot.check_exits()  # status None, ještě není prošlá -> nic dalšího neprodávat
    assert calls == [] and state.positions[MINT].pending_sig == "sigP"


def test_expired_pending_sell_judged_by_balance(tmp_path, monkeypatch):
    rpc = Rpc()
    ex = live(rpc, FakeJupiter(price=0.0001), confirmed=False)
    bot, state, _ = bot_with(tmp_path, ex)
    bot.check_exits()
    pos = state.positions[MINT]
    pos.pending_at = time.time() - 600
    rpc.balance = 0  # RPC stav nezná, ale tokeny jsou pryč -> prodej prošel
    bot.check_exits()
    assert state.positions == {}
    assert state.realized_pnl_sol == pytest.approx(0.025 - 0.1, rel=0.01)  # odhad z nabídky, ne -0.1


# --- nepotvrzený nákup --------------------------------------------------------

def sig_buy():
    return SwapSignal(side="buy", wallet=WALLET, mint=MINT, signature="t", block_time=None,
                      token_amount_raw=OURS, decimals=6, quote="SOL", quote_amount=1.0)


def test_unconfirmed_buy_tracked_and_opened_when_it_lands(tmp_path):
    rpc = Rpc(balance=0)
    ex = live(rpc, confirmed=False, rug_checks=False, max_top10_holders_pct=0)
    bot, state, notes = bot_with(tmp_path, ex)
    state.positions.clear()
    bot.executor.available_sol = lambda: 5.0
    with pytest.raises(PendingTx):
        bot.on_buy(Trader("orangie", WALLET), sig_buy())
    assert list(state.pending_buys) == ["sigP"]
    assert state.invested_sol == pytest.approx(0.1)
    with pytest.raises(SkipTrade, match="už držíme"):
        bot.on_buy(Trader("orangie", WALLET), sig_buy())

    rpc.status, rpc.balance = "ok", 240_000_000
    bot.check_exits()
    assert state.pending_buys == {}
    assert state.positions[MINT].token_raw == 240_000_000
    assert any("nákup nakonec prošel" in m for m in notes.messages)


def test_unconfirmed_buy_that_failed_is_dropped(tmp_path):
    rpc = Rpc(balance=0)
    bot, state, notes = bot_with(tmp_path, live(rpc, confirmed=False))
    state.positions.clear()
    state.pending_buys["sigP"] = {"sig": "sigP", "mint": MINT, "trader": "orangie", "decimals": 6,
                                  "lamports": 100_000_000, "before": 0, "out_raw": OURS, "at": time.time()}
    rpc.status = "failed"
    bot.check_exits()
    assert state.pending_buys == {} and state.positions == {}
    assert any("neprošel" in m for m in notes.messages)


def test_pending_buys_survive_restart(tmp_path):
    s = State.load(tmp_path, 5)
    s.pending_buys["x"] = {"sig": "x", "mint": MINT, "lamports": 1}
    s.save()
    assert State.load(tmp_path, 5).pending_buys["x"]["mint"] == MINT


# --- prázdná peněženka --------------------------------------------------------

def test_zero_balance_rechecked_before_closing(tmp_path):
    rpc = Rpc()
    reads = iter([0, 0, OURS])  # dvakrát 0 ze zpožděného uzlu, potřetí tokeny jsou; po prodeji 0
    rpc.get_token_balance = lambda o, m, retries=None: next(reads, 0)
    ex = live(rpc, FakeJupiter(price=0.0004), confirmed=True)
    pos = Position(mint=MINT, trader="orangie", token_raw=OURS, decimals=6, cost_sol=0.1, opened_at=0)
    fill = ex.sell(pos, OURS, None)
    assert fill.token_raw == OURS and fill.sol == pytest.approx(0.1)  # opravdu prodáno, ne odepsáno


def test_fresh_position_with_zero_balance_not_written_off():
    rpc = Rpc(balance=0)
    ex = live(rpc)
    pos = Position(mint=MINT, trader="orangie", token_raw=OURS, decimals=6, cost_sol=0.1, opened_at=time.time())
    with pytest.raises(SkipTrade, match="zatím nevidím"):
        ex.sell(pos, OURS, None)


def test_balance_rpc_error_does_not_crash_sell():
    rpc = Rpc()
    rpc.balance_error = RpcError("getTokenAccountsByOwner selhalo: HTTP 503")
    pos = Position(mint=MINT, trader="orangie", token_raw=OURS, decimals=6, cost_sol=0.1, opened_at=0)
    with pytest.raises(SkipTrade, match="nejde zjistit"):
        live(rpc).sell(pos, OURS, None)


def test_failed_copy_full_exit_is_retried_by_exit_checks(tmp_path):
    bot, rpc, state, jup, notes = make_bot(tmp_path)
    rpc.add(buy_tx(2.0, 5_000_000_000, sig="b1", block_time=NOW))
    bot.poll_once()
    from fixtures import sell_tx
    jup.down = True  # paper: prodej po traderovi s cenou tradera projde i bez Jupiteru…
    real = bot.executor.sell
    bot.executor.sell = lambda *a: (_ for _ in ()).throw(SkipTrade("RPC 503"))  # …ale tady selže
    rpc.add(sell_tx(5_000_000_000, 5_000_000_000, 1.0, sig="s1", block_time=NOW + 5))
    bot.poll_once()
    assert state.positions[MINT].exit_requested
    bot.executor.sell = real
    jup.down = False
    bot.check_exits()
    assert state.positions == {}
    assert "opakovaný pokus" in (tmp_path / "trades.csv").read_text()


# --- neprodejné tokeny: žádný spam, odpis -----------------------------------

def test_unsellable_token_backs_off_notifies_once_and_is_written_off(tmp_path):
    bot, rpc, state, jup, notes = make_bot(tmp_path, max_hold_hours=1, write_off_hours=24,
                                           trader_max_loss_sol=0, max_daily_loss_sol=0)
    rpc.add(buy_tx(2.0, 5_000_000_000, sig="b1", block_time=NOW))
    bot.poll_once()

    def no_route(*a):
        raise JupiterError("400 TOKEN_NOT_TRADABLE", transient=False)
    jup.quote_sell = no_route
    before = len(notes.messages)
    t = NOW
    for _ in range(200):  # 200 kontrol po 15 s = 50 minut
        t += 15
        bot.now = lambda t=t: t
        bot.check_exits()
    pos = state.positions[MINT]
    assert len(notes.messages) - before == 1  # jedno oznámení, ne 400
    assert pos.unsellable_since is not None and pos.exit_failures <= 6

    bot.now = lambda: pos.unsellable_since + 24 * 3600 + 1
    bot.check_exits()
    assert state.positions == {} and state.realized_pnl_sol == pytest.approx(-0.1)
    assert any("odepsáno" in m for m in notes.messages)
    assert "write-off" in (tmp_path / "trades.csv").read_text()


def test_stop_loss_not_blocked_by_transient_outage(tmp_path):
    bot, rpc, state, jup, notes = make_bot(tmp_path)
    rpc.add(buy_tx(2.0, 5_000_000_000, sig="b1", block_time=NOW))
    bot.poll_once()
    jup.down = True  # dočasný výpadek: žádná akce, žádné odpisování
    bot.check_exits()
    pos = state.positions[MINT]
    assert pos.unsellable_since is None and pos.exit_failures == 0


def test_position_value_raises_unsellable_only_for_permanent_errors():
    jup = FakeJupiter()
    ex = live(Rpc(), jup)
    pos = Position(mint=MINT, trader="o", token_raw=OURS, decimals=6, cost_sol=0.1, opened_at=0)
    jup.down = True
    assert ex.position_value_sol(pos) is None
    jup.quote_sell = lambda *a: (_ for _ in ()).throw(JupiterError("no route", transient=False))
    with pytest.raises(Unsellable):
        ex.position_value_sol(pos)


# --- držitelé -----------------------------------------------------------------

def test_holder_check_fails_closed_on_transient_rpc_error(tmp_path):
    bot, rpc, state, _, notes = make_bot(tmp_path)

    def flaky(mint):
        raise RpcError("getTokenLargestAccounts selhalo: HTTP 429")
    rpc.token_holders = flaky
    rpc.add(buy_tx(2.0, 5_000_000_000, sig="b1", block_time=NOW))
    bot.poll_once()
    assert state.positions == {}
    assert any("držitele teď nejde ověřit" in m for m in notes.messages)


def test_not_yet_visible_accounts_count_as_wallets():
    # dva čerstvé účty bez vlastníka (RPC je ještě nevidí) drží 40 %
    assert top_holders_pct([(None, 25), (None, 15), (str(Keypair().pubkey()), 5)], 100) == pytest.approx(45)


def test_rpc_unsupported_detection_and_no_retry(monkeypatch):
    from copytrader.rpc import SolanaRpc

    calls = []

    class Resp:
        status_code = 200

        def raise_for_status(self):
            pass

        def json(self):
            return {"error": {"code": -32602, "message": "Indexed requests require a personal token"}}

    rpc = SolanaRpc("https://x")
    monkeypatch.setattr(rpc.session, "post", lambda *a, **k: calls.append(1) or Resp())
    with pytest.raises(RpcError) as e:
        rpc.get_token_balance("o", "m")
    assert e.value.unsupported and len(calls) == 1  # bez zbytečných opakování (dřív ~10 s)


def test_live_refuses_rpc_without_token_balances():
    rpc = Rpc()
    rpc.balance_error = RpcError("getTokenAccountsByOwner selhalo: personal token", unsupported=True)
    with pytest.raises(SystemExit, match="Helius"):
        live(rpc).check_rpc()
