"""Live režim: dorovnání stavu podle skutečného zůstatku, když RPC po odeslání zlobí."""
import pytest
from solders.keypair import Keypair

from copytrader.bot import CopyBot
from copytrader.config import Config, Trader
from copytrader.executor import LiveExecutor, PendingTx
from copytrader.parser import SwapSignal
from copytrader.rpc import RpcError
from copytrader.rugcheck import mint_risks
from copytrader.state import Position, State
from fixtures import MINT, WALLET
from test_bot import FakeJupiter, Silent


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr("copytrader.executor.time.sleep", lambda s: None)

SIG = SwapSignal(side="buy", wallet=WALLET, mint=MINT, signature="t", block_time=None,
                 token_amount_raw=250_000_000, decimals=6, quote="SOL", quote_amount=0.1)


class Rpc:
    def __init__(self, balances, tx_error=False):
        self.balances = list(balances)  # postupné odpovědi get_token_balance
        self.tx_error = tx_error

    def get_token_balance(self, owner, mint, retries=None):
        return self.balances.pop(0) if len(self.balances) > 1 else self.balances[0]

    def get_transaction(self, sig):
        if self.tx_error:
            raise RpcError("HTTP 503")
        return None


def live(rpc, confirmed=True, **cfg):
    ex = LiveExecutor(Config(mode="live", private_key=str(Keypair()), max_roundtrip_loss_pct=0, **cfg),
                      FakeJupiter(), rpc)
    ex._execute = lambda quote, journal=None: ("sigL", confirmed)
    return ex


def test_buy_uses_wallet_balance_when_tx_unreadable():
    ex = live(Rpc([0, 212_000_000], tx_error=True))  # dostali jsme o 15 % míň než nabídka
    fill = ex.buy(SIG, 100_000_000)
    assert (fill.token_raw, fill.price_source) == (212_000_000, "balance")


def test_unconfirmed_buy_that_landed_is_recorded():
    fill = live(Rpc([0, 250_000_000]), confirmed=False).buy(SIG, 100_000_000)
    assert fill.token_raw == 250_000_000


def test_unconfirmed_buy_without_tokens_is_skipped():
    with pytest.raises(PendingTx, match="zatím nepotvrzen"):
        live(Rpc([0, 0]), confirmed=False).buy(SIG, 100_000_000)


def make(tmp_path, ex):
    cfg = ex.cfg
    cfg.state_dir = str(tmp_path)
    cfg.traders = [Trader("orangie", WALLET)]
    state = State.load(tmp_path, 5)
    state.positions[MINT] = Position(mint=MINT, trader="orangie", token_raw=250_000_000, decimals=6,
                                     cost_sol=0.1, opened_at=0)
    return CopyBot(cfg, None, ex, state, Silent()), state


def test_full_exit_books_whole_cost_when_wallet_had_less(tmp_path):
    # bot eviduje 250 tokenů, v peněžence je jen 212 (skluz u nákupu)
    ex = live(Rpc([212_000_000, 0], tx_error=True))
    bot, state = make(tmp_path, ex)
    bot.sell_position(state.positions[MINT], 250_000_000, True, None, "test")
    assert state.positions == {}
    expected = 212 * 0.0004 - 0.1  # dostaneme za 212 tokenů, náklad je celých 0.1
    assert state.realized_pnl_sol == pytest.approx(expected, rel=1e-3)


def test_partial_sell_emptying_wallet_closes_position(tmp_path):
    ex = live(Rpc([212_000_000, 0], tx_error=True))
    bot, state = make(tmp_path, ex)
    pos = state.positions[MINT]
    bot.sell_position(pos, int(250_000_000 * 0.9), False, None, "90 %")
    assert state.positions == {}  # nic nezůstalo, pozice nevisí
    assert state.trader_stats["orangie"].closed == 1


def test_missing_tokens_close_position_with_full_loss(tmp_path):
    ex = live(Rpc([0]))
    bot, state = make(tmp_path, ex)
    bot.sell_position(state.positions[MINT], 250_000_000, True, None, "trader prodal")
    assert state.positions == {} and state.realized_pnl_sol == pytest.approx(-0.1)
    assert "zkontroluj ručně" in (tmp_path / "trades.csv").read_text()


# --- rug check doplňky ------------------------------------------------------

def mint(ext):
    return {"data": {"parsed": {"type": "mint", "info": {"mintAuthority": None, "freezeAuthority": None,
                                                          "extensions": [ext]}}}}


def test_hook_authority_flagged_even_without_program():
    r = mint_risks(mint({"extension": "transferHook", "state": {"programId": None, "authority": "Dev"}}))
    assert any("zapnout transfer hook" in x for x in r)


def test_fee_authority_flagged_even_at_zero_fee():
    r = mint_risks(mint({"extension": "transferFeeConfig", "state": {
        "transferFeeConfigAuthority": "Dev", "newerTransferFee": {"transferFeeBasisPoints": 0},
        "olderTransferFee": {"transferFeeBasisPoints": 0}}}))
    assert any("zavést daň" in x for x in r)


def test_rug_check_rpc_failure_skips_buy(tmp_path):
    from fixtures import buy_tx
    from test_bot import make_bot

    bot, rpc, state, _, notes = make_bot(tmp_path)

    def boom(address, retries=None):
        raise RpcError("HTTP 503")
    rpc.get_account_info = boom
    rpc.add(buy_tx(2.0, 5_000_000_000, sig="b1"))
    bot.poll_once()
    assert state.positions == {}
    assert any("rug check nešel ověřit" in m for m in notes.messages)
