"""Ochrany z lekcí od traderů: žádný opětovný nákup hned po prodeji, pozastavení
tradera, který prodává hned po kopírovačích."""
import json


from copytrader.__main__ import main
from copytrader.state import State
from fixtures import MINT, WALLET, buy_tx, sell_tx
from test_bot import NOW, make_bot

TOKENS = 5_000_000_000


def copy_round(bot, rpc, jup, n, sell_price, buy_time, sell_time):
    jup.price = 0.0004
    rpc.add(buy_tx(2.0, TOKENS, sig=f"b{n}", block_time=buy_time))
    bot.poll_once()
    jup.price = sell_price
    rpc.add(sell_tx(TOKENS, TOKENS, 0.5, sig=f"s{n}", block_time=sell_time))
    bot.poll_once()


def test_no_rebuy_within_cooldown_then_allowed(tmp_path):
    bot, rpc, state, jup, notes = make_bot(tmp_path, rebuy_cooldown_min=240)
    copy_round(bot, rpc, jup, 1, 0.0001, NOW - 5, NOW + 30)
    assert MINT not in state.positions and state.closed_mints[MINT] == NOW

    rpc.add(buy_tx(2.0, TOKENS, sig="b2", block_time=NOW))
    bot.poll_once()
    assert MINT not in state.positions
    assert any("token jsme prodali před 0 min" in m for m in notes.messages)
    assert state.trader_stats["orangie"].skipped == 1

    later = NOW + 241 * 60
    bot.now = lambda: later
    rpc.add(buy_tx(2.0, TOKENS, sig="b3", block_time=later))
    bot.poll_once()
    assert MINT in state.positions


def test_partial_sell_does_not_start_cooldown_and_cooldown_survives_restart(tmp_path):
    bot, rpc, state, jup, _ = make_bot(tmp_path, rebuy_cooldown_min=240)
    rpc.add(buy_tx(2.0, TOKENS, sig="b1", block_time=NOW))
    bot.poll_once()
    rpc.add(sell_tx(TOKENS, TOKENS // 2, 0.5, sig="s1", block_time=NOW + 1))
    bot.poll_once()
    assert MINT in state.positions and state.closed_mints == {}
    rpc.add(sell_tx(TOKENS // 2, TOKENS // 2, 0.5, sig="s2", block_time=NOW + 2))
    bot.poll_once()
    assert MINT not in state.positions
    assert State.load(tmp_path, 5).closed_mints == {MINT: NOW}


def test_cooldown_off(tmp_path):
    bot, rpc, state, jup, _ = make_bot(tmp_path, rebuy_cooldown_min=0)
    copy_round(bot, rpc, jup, 1, 0.0001, NOW - 5, NOW + 30)
    rpc.add(buy_tx(2.0, TOKENS, sig="b2", block_time=NOW))
    bot.poll_once()
    assert MINT in state.positions and state.closed_mints == {}


def test_trader_dumping_on_copiers_gets_paused(tmp_path):
    bot, rpc, state, jup, notes = make_bot(tmp_path, max_quick_dumps=3, quick_dump_sec=60,
                                           trader_max_loss_sol=0, max_daily_loss_sol=0)
    for n in (1, 2):
        copy_round(bot, rpc, jup, n, 0.0001, NOW - 5, NOW + 20)
    score = state.trader_stats["orangie"]
    assert score.quick_dumps == 2 and "orangie" not in state.paused_traders
    copy_round(bot, rpc, jup, 3, 0.0001, NOW - 5, NOW + 20)
    assert "orangie" in state.paused_traders
    assert "3× z posledních 10 kopií" in state.paused_traders["orangie"]
    assert sum("Pozastavuji kopírování orangie" in m for m in notes.messages) == 1

    rpc.add(buy_tx(2.0, TOKENS, sig="b4", block_time=NOW))
    bot.poll_once()
    assert MINT not in state.positions  # pozastavený

    cfg = tmp_path / "config.yaml"
    cfg.write_text(f"state_dir: {tmp_path}\ntraders:\n  - name: orangie\n    wallet: {WALLET}\n")
    main(["--config", str(cfg), "unpause", "orangie"])
    bot.apply_requests()  # provede běžící bot
    assert "orangie" not in state.paused_traders
    s = State.load(tmp_path, 5)
    assert s.trader_stats["orangie"].recent_exits == [] and s.trader_stats["orangie"].quick_dumps == 3


def test_slow_or_profitable_sells_are_not_dumps(tmp_path):
    bot, rpc, state, jup, _ = make_bot(tmp_path, max_quick_dumps=1, quick_dump_sec=60,
                                       trader_max_loss_sol=0, max_daily_loss_sol=0)
    copy_round(bot, rpc, jup, 1, 0.0001, NOW - 5, NOW + 600)   # ztráta, ale po 10 min
    copy_round(bot, rpc, jup, 2, 0.0008, NOW - 5, NOW + 10)    # rychle, ale se ziskem
    score = state.trader_stats["orangie"]
    assert score.quick_dumps == 0 and score.recent_exits == [False, False]
    assert "orangie" not in state.paused_traders


def test_only_first_trader_sell_counts(tmp_path):
    bot, rpc, state, jup, _ = make_bot(tmp_path, max_quick_dumps=3, trader_max_loss_sol=0, max_daily_loss_sol=0)
    rpc.add(buy_tx(2.0, TOKENS, sig="b1", block_time=NOW))
    bot.poll_once()
    jup.price = 0.0001
    rpc.add(sell_tx(TOKENS, TOKENS // 2, 0.5, sig="s1", block_time=NOW + 5))
    bot.poll_once()
    rpc.add(sell_tx(TOKENS // 2, TOKENS // 2, 0.5, sig="s2", block_time=NOW + 6))
    bot.poll_once()
    assert state.trader_stats["orangie"].recent_exits == [True]


def test_old_state_without_new_fields_loads(tmp_path):
    (tmp_path / "state.json").write_text(json.dumps({
        "positions": {MINT: {"mint": MINT, "trader": "orangie", "token_raw": 1, "decimals": 6,
                             "cost_sol": 0.1, "opened_at": 1}},
        "trader_stats": {"orangie": {"copied": 1, "skipped": 0, "closed": 0, "wins": 0, "pnl_sol": 0.0}},
    }))
    s = State.load(tmp_path, 5)
    assert s.closed_mints == {} and s.positions[MINT].trader_sold is False
    assert s.trader_stats["orangie"].recent_exits == []
