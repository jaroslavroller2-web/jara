"""Velikost nákupu jako procento účtu (position_pct) s tvrdými stropy."""
import pytest

from copytrader.config import Config, load_config
from copytrader.executor import SkipTrade
from copytrader.state import Position
from fixtures import MINT, buy_tx
from test_bot import make_bot


def pct_bot(tmp_path, **kw):
    kw.setdefault("position_pct", 5.0)
    kw.setdefault("buy_amount_sol", 0.1)
    kw.setdefault("min_buy_sol", 0.03)
    kw.setdefault("paper_start_sol", 1.0)
    kw.setdefault("max_total_pct", 30.0)
    kw.setdefault("sol_reserve", 0.05)
    bot, rpc, state, jup, notes = make_bot(tmp_path, **{k: v for k, v in kw.items() if k != "buy_amount_sol"})
    bot.cfg.buy_amount_sol = kw["buy_amount_sol"]
    return bot, rpc, state, jup, notes


def fake_position(mint, cost):
    return Position(mint=mint, trader="orangie", token_raw=1, decimals=6, cost_sol=cost,
                    opened_at=0, entry_signature="x", trader_entry_signature="y")


def test_buy_is_percent_of_account(tmp_path):
    bot, rpc, state, _, _ = pct_bot(tmp_path)
    rpc.add(buy_tx(2.0, 1000, sig="b1"))
    bot.poll_once()
    assert state.positions[MINT].cost_sol == pytest.approx(0.05)  # 5 % z 1 SOL
    assert state.paper_sol_balance == pytest.approx(0.95)


def test_size_shrinks_after_losses(tmp_path):
    bot, _, state, _, _ = pct_bot(tmp_path)
    assert bot.trade_size(0.8) == pytest.approx(0.04)  # účet 0.8 SOL -> 0.04


def test_size_capped_by_buy_amount(tmp_path):
    bot, _, state, _, _ = pct_bot(tmp_path)
    assert bot.trade_size(10.0) == pytest.approx(0.1)  # 5 % z 10 = 0.5, strop 0.1


def test_too_small_account_skips(tmp_path):
    bot, _, state, _, _ = pct_bot(tmp_path)
    with pytest.raises(SkipTrade, match="min_buy_sol"):
        bot.trade_size(0.5)  # 5 % = 0.025 < 0.03


def test_total_percent_cap(tmp_path):
    bot, _, state, _, _ = pct_bot(tmp_path)
    state.positions["A"] = fake_position("A", 0.13)
    state.positions["B"] = fake_position("B", 0.13)
    # kapitál 0.74 + 0.26 = 1.0; 0.26 + 0.05 = 0.31 > 30 %
    with pytest.raises(SkipTrade, match="30 % účtu"):
        bot.trade_size(0.74)
    state.positions.pop("B")
    assert bot.trade_size(0.87) == pytest.approx(0.05)


def test_total_cap_blocks_real_buy(tmp_path):
    bot, rpc, state, _, notes = pct_bot(tmp_path, max_total_pct=4.0)
    rpc.add(buy_tx(2.0, 1000, sig="b1"))
    bot.poll_once()
    assert state.positions == {}
    assert any("4 % účtu" in m for m in notes.messages)


def test_fixed_mode_still_works(tmp_path):
    bot, _, _, _, _ = pct_bot(tmp_path, position_pct=0, max_total_pct=0)
    assert bot.trade_size(0.2) == pytest.approx(0.1)


def test_startup_text_mentions_percent(tmp_path):
    bot, _, _, _, _ = pct_bot(tmp_path)
    text = bot.sizing_text()
    assert "5 % účtu" in text and "max 0.1 SOL" in text and "30 % účtu" in text


def test_defaults_are_conservative():
    cfg = Config()
    assert cfg.position_pct == 5.0 and cfg.max_total_pct == 30.0
    assert cfg.max_open_positions == 5 and cfg.paper_start_sol == 1.0
    assert cfg.position_pct / 100 * cfg.stop_loss_pct / 100 <= 0.03  # riziko na obchod max ~3 % účtu


def test_config_rejects_reckless_percent(tmp_path, monkeypatch):
    monkeypatch.delenv("RPC_URL", raising=False)
    path = tmp_path / "config.yaml"
    path.write_text("position_pct: 50\ntraders:\n  - name: a\n    wallet: W\n")
    with pytest.raises(SystemExit, match="position_pct"):
        load_config(path)
