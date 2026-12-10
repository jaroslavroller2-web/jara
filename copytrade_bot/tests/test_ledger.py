"""Deník obchodů (trades.csv verze 2) a realistické plnění papíru: zpožděná kotace, poplatek,
přesun starého trades.csv, position_id, upozornění na jiný papírový účet."""
import csv
import json

import pytest

from copytrader.config import Config, Trader, bankroll_warning, load_config
from copytrader.executor import LiveExecutor, PaperExecutor, SwapFailed
from copytrader.jupiter import JupiterError
from copytrader.parser import SwapSignal, parse_swap
from copytrader.state import TRADE_FIELDS, TRADE_REASONS, State, log_trade, migrate_trades
from fixtures import MINT, WALLET, buy_tx, sell_tx
from test_bot import NOW, FakeJupiter, make_bot
from test_prereq import write_cfg

OLD_HEADER = ("time,mode,side,trader,mint,sol,tokens,pnl_sol,price_source,our_signature,"
              "trader_signature,note\n")
OLD_ROWS = ("2026-12-01 10:00:00,paper,buy,orangie,Meme,0.1,250,,jupiter,,b0,+3% vs trader\n"
            "2026-12-01 11:00:00,paper,sell,orangie,Meme,0.15,250,0.05,jupiter,,s0,100% pozice tradera\n")


def rows(tmp_path):
    with (tmp_path / "trades.csv").open(newline="") as f:
        return list(csv.DictReader(f))


def paper(tmp_path, jup, delay=3.0, fee=0.002, **kw):
    cfg = Config(state_dir=str(tmp_path), paper_fill_delay_sec=delay, paper_tx_cost_sol=fee,
                 max_roundtrip_loss_pct=0, **kw)
    slept = []

    def sleep(s):
        slept.append(s)
        if jup.after_sleep:
            jup.after_sleep()

    return PaperExecutor(cfg, jup, State.load(tmp_path, 1.0), sleep=sleep), slept


class MovingJupiter(FakeJupiter):
    """Cena se během čekání papíru změní (after_sleep), nebo druhá kotace selže."""

    def __init__(self, price=0.0004):
        super().__init__(price=price)
        self.after_sleep = None


BUY = SwapSignal(side="buy", wallet=WALLET, mint=MINT, signature="t", block_time=NOW - 5,
                 token_amount_raw=5_000_000_000, decimals=6, quote="SOL", quote_amount=2.0)


# --- výchozí hodnoty a nastavení ---------------------------------------------

def test_defaults_are_more_realistic():
    cfg = Config()
    assert cfg.paper_tx_cost_sol == 0.002 and cfg.paper_fill_delay_sec == 3.0 and cfg.live_bankroll_sol == 1.0


@pytest.mark.parametrize("extra", ["paper_fill_delay_sec: -1\n", "paper_fill_delay_sec: 60\n",
                                   "live_bankroll_sol: 0\n"])
def test_invalid_new_settings_are_rejected(tmp_path, extra):
    with pytest.raises(SystemExit):
        load_config(write_cfg(tmp_path, extra))


# --- zpožděné plnění papíru --------------------------------------------------

def test_paper_buy_fills_at_delayed_quote_after_injected_sleep(tmp_path):
    jup = MovingJupiter()
    ex, slept = paper(tmp_path, jup)

    def pump():
        jup.price = 0.0004 * 1.05  # za 3 s o 5 % dráž (pod skluzem 15 %)
    jup.after_sleep = pump
    fill = ex.buy(BUY, 100_000_000)
    assert slept == [3.0]
    assert fill.quoted_out == 250_000_000  # první nabídka (filtry)
    assert fill.token_raw == int(0.1 / (0.0004 * 1.05) * 1e6)  # plní se za pozdější
    assert fill.sol == pytest.approx(0.102) and fill.fee_sol == 0.002
    assert ex.state.paper_sol_balance == pytest.approx(1.0 - 0.102)


def test_paper_buy_better_delayed_quote_is_used_too(tmp_path):
    jup = MovingJupiter()
    ex, _ = paper(tmp_path, jup)
    jup.after_sleep = lambda: setattr(jup, "price", 0.0002)
    assert ex.buy(BUY, 100_000_000).token_raw == 500_000_000


def test_paper_buy_fails_like_chain_when_price_ran_past_slippage(tmp_path):
    jup = MovingJupiter()
    ex, _ = paper(tmp_path, jup)  # slippage_bps 1500
    jup.after_sleep = lambda: setattr(jup, "price", 0.0004 * 1.25)  # o 20 % méně tokenů
    with pytest.raises(SwapFailed, match="zaplacen jen poplatek"):
        ex.buy(BUY, 100_000_000)
    assert ex.state.paper_sol_balance == pytest.approx(1.0 - 0.002)  # jen poplatek


def test_paper_uses_first_quote_when_requote_fails(tmp_path):
    jup = MovingJupiter()
    ex, _ = paper(tmp_path, jup)
    jup.after_sleep = lambda: setattr(jup, "down", True)
    fill = ex.buy(BUY, 100_000_000)
    assert fill.token_raw == 250_000_000 and fill.note == "bez zpožděné kotace"


def test_paper_delay_zero_does_not_sleep(tmp_path):
    jup = MovingJupiter()
    ex, slept = paper(tmp_path, jup, delay=0)
    assert ex.buy(BUY, 100_000_000).token_raw == 250_000_000 and slept == []


def test_paper_sell_delay_uses_sell_slippage(tmp_path):
    from copytrader.state import Position

    jup = MovingJupiter()
    ex, slept = paper(tmp_path, jup)
    pos = Position(mint=MINT, trader="orangie", token_raw=250_000_000, decimals=6, cost_sol=0.1, opened_at=NOW)
    jup.after_sleep = lambda: setattr(jup, "price", 0.0004 * 0.8)  # -20 %: prodej má skluz aspoň 30 %
    fill = ex.sell(pos, 250_000_000, None)
    assert fill.quoted_out == pytest.approx(0.1) and fill.sol == pytest.approx(0.08 - 0.002)
    jup.price = 0.0004
    jup.after_sleep = lambda: setattr(jup, "price", 0.0004 * 0.6)  # -40 %: naživo by selhal
    balance = ex.state.paper_sol_balance
    with pytest.raises(SwapFailed):
        ex.sell(pos, 250_000_000, None)
    assert ex.state.paper_sol_balance == pytest.approx(balance - 0.002)
    assert slept == [3.0, 3.0]


def test_failed_paper_buy_is_skipped_in_bot(tmp_path):
    bot, rpc, state, jup, notes = make_bot(tmp_path, paper_fill_delay_sec=3, paper_tx_cost_sol=0.002)
    bot.executor.sleep = lambda s: setattr(jup, "price", 0.0004 * 1.3)
    rpc.add(buy_tx(2.0, 5_000_000_000, sig="b1"))
    bot.poll_once()
    assert state.positions == {}
    assert state.paper_sol_balance == pytest.approx(5.0 - 0.002)
    assert state.trader_stats["orangie"].skipped == 1
    assert any("naživo by transakce selhala" in m for m in notes.messages)


def test_failed_paper_exit_is_retried_with_reason_retry(tmp_path):
    bot, rpc, state, jup, notes = make_bot(tmp_path, paper_fill_delay_sec=3)
    bot.executor.sleep = lambda s: None
    rpc.add(buy_tx(2.0, 5_000_000_000, sig="b1"))
    bot.poll_once()
    bot.executor.sleep = lambda s: setattr(jup, "price", jup.price * 0.5)  # prodej -50 %: selže
    rpc.add(sell_tx(5_000_000_000, 5_000_000_000, 2.0, sig="s1"))
    bot.poll_once()
    pos = state.positions[MINT]
    assert pos.exit_requested
    bot.executor.sleep = lambda s: None
    bot.check_exits()
    assert state.positions == {}
    assert [r["reason"] for r in rows(tmp_path)] == ["copy", "retry"]


# --- sloupce deníku ----------------------------------------------------------

def test_ledger_columns_for_buy_and_sell(tmp_path):
    bot, rpc, state, jup, _ = make_bot(tmp_path, paper_fill_delay_sec=3, paper_tx_cost_sol=0.002)
    bot.executor.sleep = lambda s: setattr(jup, "price", 0.00044)  # za 3 s o 10 % dráž
    rpc.add(buy_tx(2.0, 5_000_000_000, sig="b1", block_time=NOW - 10))  # trader 0.0004 SOL/token
    bot.poll_once()
    pos = state.positions[MINT]
    assert pos.trader_price_sol == pytest.approx(0.0004) and pos.detect_delay_s == 10
    assert pos.initial_cost_sol == pytest.approx(0.102)

    bot.executor.sleep = lambda s: None
    jup.price = 0.0006
    rpc.add(sell_tx(5_000_000_000, 5_000_000_000, 3.5, sig="s1", block_time=NOW - 4))  # trader 0.0007
    bot.poll_once()
    buy, sell = rows(tmp_path)
    assert list(buy) == TRADE_FIELDS
    assert buy["position_id"] == sell["position_id"] == pos.position_id
    assert (buy["side"], buy["reason"], sell["reason"]) == ("buy", "copy", "copy")
    assert float(buy["trader_price_sol"]) == pytest.approx(0.0004)
    assert float(buy["our_price_sol"]) == pytest.approx(0.00044, rel=1e-4)  # bez poplatku
    assert float(buy["premium_pct"]) == pytest.approx(10, abs=0.05)
    assert float(buy["quoted_out"]) == pytest.approx(250)
    assert float(buy["slippage_pct"]) == pytest.approx(100 / 11, abs=0.01)  # 250 -> 227.27 tokenů
    assert float(buy["fee_sol"]) == 0.002 and float(buy["sol"]) == pytest.approx(0.102)
    assert float(buy["detect_delay_s"]) == 10 and float(buy["fill_delay_s"]) == 10
    assert float(buy["sol_usd"]) == 200
    assert buy["trader_exit_price_sol"] == "" and buy["exit_gap_pct"] == ""

    assert float(sell["our_price_sol"]) == pytest.approx(0.0006, rel=1e-4)
    assert float(sell["trader_exit_price_sol"]) == pytest.approx(0.0007)
    assert float(sell["exit_gap_pct"]) == pytest.approx((0.0006 / 0.0007 - 1) * 100, abs=0.01)
    assert float(sell["trader_price_sol"]) == pytest.approx(0.0004)  # vstup tradera, pro srovnání
    assert float(sell["detect_delay_s"]) == 4 and sell["premium_pct"] == ""
    assert float(sell["slippage_pct"]) == 0


def test_position_id_links_buy_and_sell_after_rebuy_of_same_mint(tmp_path):
    bot, rpc, state, jup, _ = make_bot(tmp_path)  # rebuy_cooldown_min 0
    rpc.add(buy_tx(2.0, 5_000_000_000, sig="b1"))
    bot.poll_once()
    rpc.add(sell_tx(5_000_000_000, 2_500_000_000, 1.0, sig="s1"))  # polovina
    bot.poll_once()
    rpc.add(sell_tx(2_500_000_000, 2_500_000_000, 1.0, sig="s2"))
    bot.poll_once()
    rpc.add(buy_tx(2.0, 5_000_000_000, sig="b2"))  # stejný token znovu
    bot.poll_once()
    rpc.add(sell_tx(5_000_000_000, 5_000_000_000, 2.0, sig="s3"))
    bot.poll_once()
    r = rows(tmp_path)
    assert [x["side"] for x in r] == ["buy", "sell", "sell", "buy", "sell"]
    assert [x["reason"] for x in r] == ["copy", "partial_copy", "copy", "copy", "copy"]
    first, second = {x["position_id"] for x in r[:3]}, {x["position_id"] for x in r[3:]}
    assert len(first) == len(second) == 1 and first != second


def test_own_exit_reasons(tmp_path):
    bot, rpc, state, jup, _ = make_bot(tmp_path, take_profit_x=2.0, stop_loss_pct=60)
    rpc.add(buy_tx(2.0, 5_000_000_000, sig="b1"))
    bot.poll_once()
    jup.price = 0.0009
    bot.check_exits()  # take profit
    jup.price = 0.0001
    bot.check_exits()  # stop loss
    assert [x["reason"] for x in rows(tmp_path)] == ["copy", "take_profit", "stop_loss"]
    assert all(x["reason"] in TRADE_REASONS for x in rows(tmp_path))


def test_outflow_reason(tmp_path):
    from fixtures import make_tx, tb, OTHER

    bot, rpc, state, jup, _ = make_bot(tmp_path)
    rpc.add(buy_tx(2.0, 5_000_000_000, sig="b1"))
    bot.poll_once()
    pos_id = state.positions[MINT].position_id
    rpc.add(make_tx(10 * 10**9, 10 * 10**9 - 5000, sig="t1",  # převod všech tokenů jinam
                    pre_tokens=[tb(2, MINT, WALLET, 5_000_000_000), tb(3, MINT, OTHER, 0)],
                    post_tokens=[tb(2, MINT, WALLET, 0), tb(3, MINT, OTHER, 5_000_000_000)]))
    bot.poll_once()
    sell = rows(tmp_path)[-1]
    assert (sell["reason"], sell["position_id"], sell["trader_exit_price_sol"]) == ("outflow", pos_id, "")


def test_write_off_row(tmp_path):
    bot, rpc, state, jup, _ = make_bot(tmp_path)
    rpc.add(buy_tx(2.0, 5_000_000_000, sig="b1"))
    bot.poll_once()
    pos = state.positions[MINT]
    bot.write_off(pos)
    row = rows(tmp_path)[-1]
    assert (row["reason"], row["position_id"], row["price_source"]) == ("write_off", pos.position_id, "write-off")


def test_ledger_survives_missing_sol_price(tmp_path):
    bot, rpc, state, jup, _ = make_bot(tmp_path)
    jup.sol_price_usd = lambda: (_ for _ in ()).throw(JupiterError("down"))
    rpc.add(buy_tx(2.0, 5_000_000_000, sig="b1"))
    bot.poll_once()
    assert MINT in state.positions and rows(tmp_path)[0]["sol_usd"] == ""


def test_late_confirmed_buy_keeps_ledger_context(tmp_path):
    from copytrader.executor import Fill

    bot, rpc, state, jup, _ = make_bot(tmp_path)
    state.pending_buys["sigB"] = {"mint": MINT, "trader": "orangie", "decimals": 6, "lamports": 100_000_000,
                                  "trader_sig": "b1", "sig": "sigB", "at": NOW, "trader_price_sol": 0.0004,
                                  "detect_delay_s": 3.0, "trader_block_time": NOW - 20}
    bot.executor.resolve_pending_buy = lambda info: Fill(250_000_000, 0.1, "chain", "sigB", fee_sol=0.00001)
    bot.resolve_pending_buys()
    row = rows(tmp_path)[0]
    assert row["reason"] == "pending_late" and float(row["trader_price_sol"]) == 0.0004
    assert float(row["detect_delay_s"]) == 3 and float(row["fee_sol"]) == 0.00001
    assert state.positions[MINT].trader_price_sol == 0.0004


# --- přesun starého trades.csv -----------------------------------------------

def test_old_trades_csv_is_moved_not_lost(tmp_path, caplog):
    (tmp_path / "trades.csv").write_text(OLD_HEADER + OLD_ROWS)
    log_trade(tmp_path, {"mode": "paper", "side": "buy", "reason": "copy"})
    assert (tmp_path / "trades_v1.csv").read_text() == OLD_HEADER + OLD_ROWS
    new = rows(tmp_path)
    assert list(new[0]) == TRADE_FIELDS and len(new) == 1
    assert "přesunut do trades_v1.csv" in caplog.text

    # další starý soubor (třeba z návratu ke starší verzi) nepřepíše první zálohu
    (tmp_path / "trades.csv").write_text(OLD_HEADER + OLD_ROWS[:1])
    assert migrate_trades(tmp_path).name == "trades_v1_2.csv"
    assert (tmp_path / "trades_v1.csv").read_text() == OLD_HEADER + OLD_ROWS
    assert migrate_trades(tmp_path) is None  # trades.csv už není


def test_current_or_empty_trades_csv_stays(tmp_path):
    log_trade(tmp_path, {"side": "buy"})
    assert migrate_trades(tmp_path) is None
    (tmp_path / "trades.csv").write_text("")
    log_trade(tmp_path, {"side": "sell"})
    assert [r["side"] for r in rows(tmp_path)] == ["sell"]
    assert not (tmp_path / "trades_v1.csv").exists()


def test_migration_is_announced_at_startup(tmp_path):
    bot, *_ = make_bot(tmp_path)
    (tmp_path / "trades.csv").write_text(OLD_HEADER + OLD_ROWS)
    notes = bot.startup_notices()
    assert any("trades_v1.csv" in n and "měření papíru začíná znovu" in n for n in notes)
    assert (tmp_path / "trades_v1.csv").exists()
    assert not any("trades_v1" in n for n in bot.startup_notices())  # jen jednou


# --- starý state.json --------------------------------------------------------

def test_old_state_without_ledger_fields_loads(tmp_path):
    (tmp_path / "state.json").write_text(json.dumps({"positions": {MINT: {
        "mint": MINT, "trader": "orangie", "token_raw": 5, "decimals": 6, "cost_sol": 0.1, "opened_at": 1.0}}}))
    pos = State.load(tmp_path, 1.0).positions[MINT]
    assert len(pos.position_id) == 8 and int(pos.position_id, 16) >= 0
    assert pos.trader_price_sol is None and pos.initial_cost_sol is None
    s = State.load(tmp_path, 1.0)
    s.save()
    assert State.load(tmp_path, 1.0).positions[MINT].position_id == s.positions[MINT].position_id


# --- live: poplatek z transakce ----------------------------------------------

def test_live_fill_includes_chain_fee():
    tx = buy_tx(0.1, 250_000_000)
    own = parse_swap(tx, WALLET)
    assert own.fee_lamports == 5000 and own.quote_amount == pytest.approx(0.1)
    fill = LiveExecutor._chain_fill(own, "sig", quoted_out=260_000_000)
    assert fill.sol == pytest.approx(0.100005, abs=1e-9) and fill.fee_sol == pytest.approx(0.000005)
    assert fill.quoted_out == 260_000_000 and fill.block_time == tx["blockTime"]
    sold = parse_swap(sell_tx(250_000_000, 250_000_000, 0.2), WALLET)
    assert LiveExecutor._chain_fill(sold, "sig").sol == pytest.approx(0.199995, abs=1e-9)


# --- upozornění: papír s jiným účtem než naživo ------------------------------

def test_bankroll_warning_when_live_bankroll_differs(tmp_path):
    bot, *_ = make_bot(tmp_path)
    bot.cfg = load_config(write_cfg(tmp_path, "live_bankroll_sol: 2\n"))  # papír výchozí 1 SOL
    notes = bot.startup_notices()
    assert ("⚠️ Papír běží na 1 SOL, naživo plánuješ 2 SOL – velikosti nákupů a poměr poplatků "
            "nebudou srovnatelné.") in notes


def test_bankroll_warning_not_duplicated_with_risky_paper_start(tmp_path):
    bot, *_ = make_bot(tmp_path)
    bot.cfg = load_config(write_cfg(tmp_path, "paper_start_sol: 5.0\n"))
    notes = bot.startup_notices()
    assert len(notes) == 1 and "paper_start_sol 5 (doporučeno 1 = live_bankroll_sol" in notes[0]
    assert bankroll_warning(bot.cfg).startswith("⚠️ Papír běží na 5 SOL")


def test_no_bankroll_warning_when_equal_or_live(tmp_path):
    assert bankroll_warning(load_config(write_cfg(tmp_path, "paper_start_sol: 2\nlive_bankroll_sol: 2\n"))) == ""
    assert bankroll_warning(Config(paper_start_sol=5, traders=[Trader("a", WALLET)])) == ""  # bez souboru
    cfg = Config(mode="live", paper_start_sol=5, explicit_keys=frozenset({"paper_start_sol"}))
    assert bankroll_warning(cfg) == ""
