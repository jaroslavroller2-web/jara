import pytest

from copytrader.parser import SwapSignal, parse_swap
from copytrader.riskstats import format_risk, risk_profile
from fixtures import MINT, WALLET, buy_tx, sell_tx


def sig(side, mint, amount, tokens, t, cash=None, quote="SOL", frac=0.0):
    return SwapSignal(side=side, wallet=WALLET, mint=mint, signature=f"{side}{t}", block_time=t,
                      token_amount_raw=tokens, decimals=6, quote=quote, quote_amount=amount,
                      sell_fraction=frac, cash_before=cash)


def test_parser_records_cash_before_trade():
    s = parse_swap(buy_tx(2.0, 5_000_000_000), WALLET)
    assert s.cash_before == pytest.approx(10.0)  # fixture: 10 SOL před nákupem


def test_profile_sizes_round_trips_and_reward_risk():
    signals = [
        # A: koupí 1 SOL z 20 (5 %), prodá po částech za 3 SOL -> +200 %
        sig("buy", "A", 1.0, 100, 0, cash=20), sig("sell", "A", 1.0, 50, 600, frac=0.5),
        sig("sell", "A", 2.0, 50, 1200, frac=1.0),
        # B: 2 SOL z 19 (≈10.5 %), prodá za 1.4 -> -30 % po 2 min
        sig("buy", "B", 2.0, 100, 100, cash=19), sig("sell", "B", 1.4, 100, 220, frac=1.0),
        # C: 1 SOL, -50 % po 1 min
        sig("buy", "C", 1.0, 100, 300, cash=10), sig("sell", "C", 0.5, 100, 360, frac=1.0),
        # D: pořád drží
        sig("buy", "D", 1.0, 100, 400, cash=10),
        # E: prodej bez nákupu v období – ignorovat
        sig("sell", "E", 5.0, 100, 500, frac=1.0),
    ]
    p = risk_profile(signals)
    assert len(p.trips) == 3 and p.open_positions == 1
    assert p.size_pcts[0] == pytest.approx(5.0)
    assert p.win_rate == pytest.approx(1 / 3)
    assert p.reward_risk == pytest.approx(200 / 40)
    assert p.expectancy_pct == pytest.approx((200 - 30 - 50) / 3)
    out = format_risk("x", p, 2)
    assert "Risk/reward (průměrná výhra : průměrná ztráta): 5.00 : 1" in out
    assert "Prodává po částech: 1 z 3" in out and "ztráty seká rychleji" in out
    assert "jen 3 obchodů" in out


def test_usdc_trader_and_fixture_round_trip():
    p = risk_profile([parse_swap(buy_tx(2.0, 5_000_000_000), WALLET),
                      parse_swap(sell_tx(5_000_000_000, 5_000_000_000, 3.0), WALLET)])
    assert len(p.trips) == 1 and p.trips[0].return_pct == pytest.approx(50, rel=0.01)
    u = risk_profile([sig("buy", "U", 500, 10, 0, cash=6500, quote="USDC"),
                      sig("sell", "U", 554.73, 10, 49_000, quote="USDC", frac=1.0)])
    assert u.size_pcts[0] == pytest.approx(7.69, rel=0.01) and u.trips[0].return_pct == pytest.approx(10.9, rel=0.01)
