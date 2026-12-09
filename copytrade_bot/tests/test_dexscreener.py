import pytest

from copytrader.dexscreener import DexScreenerError, TokenStats, summarize_pairs
from fixtures import MINT, buy_tx
from test_bot import make_bot


def pair(dex="pumpswap", liq=16392.92, cap=35091, base=MINT, quote="So11111111111111111111111111111111111111112",
         created=1796779880000):
    p = {"chainId": "solana", "dexId": dex, "baseToken": {"address": base}, "quoteToken": {"address": quote},
         "marketCap": cap, "fdv": cap, "pairCreatedAt": created}
    if liq is not None:
        p["liquidity"] = {"usd": liq, "base": 1, "quote": 1}
    return p


def test_summarize_sums_pools_and_ignores_other_tokens():
    s = summarize_pairs([pair(liq=10_000), pair(dex="raydium", liq=5_000, created=1796000000000),
                         pair(base="OTHER", quote="X", liq=1e9)], MINT)
    assert s.liquidity_usd == 15_000 and s.pairs == 2 and not s.bonding_curve
    assert s.pair_created_at == 1796000000


def test_summarize_bonding_curve_has_no_liquidity():
    s = summarize_pairs([pair(dex="pumpfun", liq=None, cap=21409.96)], MINT)
    assert s.liquidity_usd is None and s.bonding_curve and s.market_cap_usd == pytest.approx(21409.96)


def test_summarize_unknown_token():
    assert summarize_pairs([], MINT) is None


class FakeDex:
    def __init__(self, stats=None, down=False):
        self.stats, self.down, self.calls = stats, down, 0

    def token_stats(self, mint):
        self.calls += 1
        if self.down:
            raise DexScreenerError("timeout")
        return self.stats


def stats(liq, bonding=False):
    return TokenStats(liquidity_usd=liq, market_cap_usd=50_000, pairs=1, bonding_curve=bonding, pair_created_at=None)


def run(tmp_path, dex, **cfg):
    bot, rpc, state, _, notes = make_bot(tmp_path, dex=dex, **cfg)
    rpc.add(buy_tx(2.0, 5_000_000_000, sig="b1"))
    bot.poll_once()
    return state, notes.messages


def test_low_liquidity_skipped(tmp_path):
    state, msgs = run(tmp_path, FakeDex(stats(4_000)))
    assert state.positions == {}
    assert any("malá likvidita $4,000 (minimum $10,000)" in m for m in msgs)


def test_enough_liquidity_bought_and_reported(tmp_path):
    state, msgs = run(tmp_path, FakeDex(stats(26_872.66)))
    assert MINT in state.positions
    assert any("likvidita $26,873" in m for m in msgs)
    assert "likvidita $26,873" in (tmp_path / "trades.csv").read_text()


def test_bonding_curve_allowed(tmp_path):
    state, msgs = run(tmp_path, FakeDex(stats(None, bonding=True)))
    assert MINT in state.positions
    assert any("bonding curve, mcap $50,000" in m for m in msgs)


@pytest.mark.parametrize("dex", [FakeDex(down=True), FakeDex(None)])
def test_dexscreener_down_or_unknown_does_not_block(tmp_path, dex):
    state, _ = run(tmp_path, dex)
    assert MINT in state.positions


def test_check_disabled_with_zero(tmp_path):
    dex = FakeDex(stats(1))
    state, _ = run(tmp_path, dex, min_liquidity_usd=0)
    assert MINT in state.positions and dex.calls == 0


def test_cheap_filters_run_before_dexscreener(tmp_path):
    dex = FakeDex(stats(50_000))
    bot, rpc, state, _, _ = make_bot(tmp_path, dex=dex)
    rpc.add(buy_tx(0.2, 1000, sig="tiny"))  # pod min_trader_buy_sol
    bot.poll_once()
    assert dex.calls == 0
