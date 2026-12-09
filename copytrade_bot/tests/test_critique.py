"""Z kritiky obchodního plánu: realistický papír, pojistka kapitálu, heartbeat, vrácení nájmu."""
import base64

import pytest
from solders.keypair import Keypair
from solders.transaction import VersionedTransaction

from copytrader.__main__ import main
from copytrader.config import Config
from copytrader.executor import LiveExecutor
from copytrader.state import State
from fixtures import MINT, WALLET, buy_tx, sell_tx
from test_bot import FakeJupiter, make_bot

TOKENS = 5_000_000_000


def test_paper_charges_fee_on_every_transaction(tmp_path):
    bot, rpc, state, jup, _ = make_bot(tmp_path, paper_tx_cost_sol=0.002)
    start = state.paper_sol_balance
    rpc.add(buy_tx(2.0, TOKENS, sig="b1", block_time=1_000_005))
    bot.poll_once()
    assert state.positions[MINT].cost_sol == pytest.approx(0.102)
    rpc.add(sell_tx(TOKENS, TOKENS, 2.0, sig="s1", block_time=1_000_006))
    bot.poll_once()
    # beze změny ceny: ztráta = 2 poplatky
    assert state.realized_pnl_sol == pytest.approx(-0.004)
    assert state.paper_sol_balance == pytest.approx(start - 0.004)


def test_drawdown_stop_blocks_buys_and_notifies_once(tmp_path):
    bot, rpc, state, jup, notes = make_bot(tmp_path, max_drawdown_pct=40, trader_max_loss_sol=0,
                                           max_daily_loss_sol=0)
    rpc.add(buy_tx(2.0, TOKENS, sig="b1", block_time=1_000_005))
    bot.poll_once()
    assert state.start_equity == pytest.approx(5.0)
    state.paper_sol_balance = 2.5  # kapitál spadl ~50 %
    state.positions.clear()
    for n in (2, 3):
        rpc.add(buy_tx(2.0, TOKENS, sig=f"b{n}", block_time=1_000_005))
        bot.poll_once()
    assert state.positions == {}
    assert sum("Pojistka" in m for m in notes.messages) == 1
    assert any("pojistka: kapitál klesl o 50 %" in m for m in notes.messages)

    cfg = tmp_path / "config.yaml"
    cfg.write_text(f"state_dir: {tmp_path}\ntraders:\n  - name: orangie\n    wallet: {WALLET}\n")
    state.save()
    main(["--config", str(cfg), "reset-equity"])
    # příkaz jen zadá požadavek – stav mění běžící bot (jinak by ho při uložení přepsal zpět)
    assert len(list((tmp_path / "requests").glob("reset-equity-*.json"))) == 1
    state.save()  # běžící bot uloží svůj stav – požadavek se tím neztratí
    bot.apply_requests()
    assert state.start_equity is None and not state.drawdown_notified
    assert list((tmp_path / "requests").glob("*.json")) == []
    assert any("Pojistka kapitálu resetována" in m for m in notes.messages)
    s = State.load(tmp_path, 5)
    assert s.start_equity is None and not s.drawdown_notified


def test_heartbeat_summary(tmp_path):
    bot, rpc, state, jup, notes = make_bot(tmp_path)
    rpc.add(buy_tx(2.0, TOKENS, sig="b1", block_time=1_000_005))
    bot.poll_once()
    msg = bot.heartbeat()
    assert "Bot běží (paper). Pozic 1, vloženo 0.100 SOL" in msg and msg in notes.messages


class AccRpc:
    def __init__(self, amounts):
        self.amounts, self.sent = amounts, []

    def call(self, method, params=None, retries=None):
        if method == "getTokenAccountsByOwner":
            return {"value": [{"pubkey": str(Keypair().pubkey()), "account": {
                "owner": "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA",
                "data": {"parsed": {"info": {"tokenAmount": {"amount": str(a)}}}}}} for a in self.amounts]}
        if method == "getLatestBlockhash":
            return {"value": {"blockhash": "11111111111111111111111111111111"}}
        raise AssertionError(method)

    def send_transaction(self, b64):
        self.sent.append(VersionedTransaction.from_bytes(base64.b64decode(b64)))
        return "sig"


def test_close_empty_token_accounts_builds_signed_close_tx():
    kp = Keypair()
    rpc = AccRpc([0, 5])  # jeden prázdný, jeden s tokeny (ten se nezavírá)
    ex = LiveExecutor(Config(mode="live", private_key=str(kp)), FakeJupiter(), rpc)
    assert ex.close_empty_accounts(MINT) == 1
    tx = rpc.sent[0]
    assert all(tx.verify_with_results())
    ix = tx.message.instructions[0]
    assert bytes(ix.data) == bytes([9]) and len(ix.accounts) == 3


def test_close_skipped_when_nothing_empty_and_errors_swallowed():
    ex = LiveExecutor(Config(mode="live", private_key=str(Keypair())), FakeJupiter(), AccRpc([7]))
    assert ex.close_empty_accounts(MINT) == 0

    class Broken(AccRpc):
        def call(self, *a, **k):
            raise RuntimeError("503")
    ex2 = LiveExecutor(Config(mode="live", private_key=str(Keypair())), FakeJupiter(), Broken([]))
    assert ex2.close_empty_accounts(MINT) == 0


def test_closing_a_position_triggers_after_close(tmp_path):
    bot, rpc, state, jup, _ = make_bot(tmp_path)
    closed = []
    bot.executor.after_close = closed.append
    rpc.add(buy_tx(2.0, TOKENS, sig="b1", block_time=1_000_005))
    bot.poll_once()
    rpc.add(sell_tx(TOKENS, TOKENS // 2, 1.0, sig="s1", block_time=1_000_006))
    bot.poll_once()
    assert closed == []  # částečný prodej účet nezavírá
    rpc.add(sell_tx(TOKENS // 2, TOKENS // 2, 1.0, sig="s2", block_time=1_000_007))
    bot.poll_once()
    assert closed == [MINT]
