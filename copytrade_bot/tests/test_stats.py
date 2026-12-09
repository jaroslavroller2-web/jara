import pytest

from copytrader.stats import collect_signals, format_stats, summarize
from fixtures import WALLET, buy_tx, sell_tx

DAY = 86400
NOW = 1_700_000_000


class PagedRpc:
    """Transakce od nejnovější; podporuje stránkování přes `before`."""

    def __init__(self, txs):
        self.txs = sorted(txs, key=lambda t: -t["blockTime"])

    def signatures_for_address(self, address, limit=1000, until=None, before=None):
        sigs = [t["transaction"]["signatures"][0] for t in self.txs]
        start = sigs.index(before) + 1 if before else 0
        return [
            {"signature": t["transaction"]["signatures"][0], "blockTime": t["blockTime"], "err": None}
            for t in self.txs[start:start + limit]
        ]

    def get_transaction(self, sig):
        return next(t for t in self.txs if t["transaction"]["signatures"][0] == sig)


def history():
    return [
        buy_tx(2.0, 1000, sig="b1", block_time=NOW - 3600),
        sell_tx(1000, 1000, 3.0, sig="s1", block_time=NOW - 1800),
        buy_tx(0.3, 1000, sig="b2", block_time=NOW - DAY - 100),
        buy_tx(6.0, 1000, sig="b3", block_time=NOW - 2 * DAY - 100),
        buy_tx(1.0, 1000, sig="old", block_time=NOW - 10 * DAY),
    ]


def test_collect_stops_at_time_window():
    signals, covered = collect_signals(PagedRpc(history()), WALLET, days=3, max_tx=100, now=NOW)
    assert {s.signature for s in signals} == {"b1", "s1", "b2", "b3"}
    assert covered == pytest.approx(3)


def test_collect_respects_max_tx_and_pages():
    rpc = PagedRpc(history())
    rpc_calls = []
    orig = rpc.signatures_for_address
    rpc.signatures_for_address = lambda *a, **k: rpc_calls.append(k) or orig(*a, **k)
    signals, covered = collect_signals(rpc, WALLET, days=30, max_tx=3, now=NOW)
    assert len(signals) == 3
    assert covered < 30  # limit zkrátil období


def test_summarize():
    signals, covered = collect_signals(PagedRpc(history()), WALLET, days=3, max_tx=100, now=NOW)
    st = summarize(signals, covered)
    assert st.buys == 3 and st.sells == 1
    assert st.buys_per_day == pytest.approx(1.0)
    assert st.buys_over[0.5] == 2
    assert st.buys_over[5] == 1
    assert st.median_buy_sol == pytest.approx(2.0)
    # všechny nákupy jsou stejný token: držení od prvního nákupu (b3) do prodeje (s1)
    assert st.hold_minutes == [pytest.approx((2 * DAY + 100 - 1800) / 60)]
    text = format_stats("orangie", st)
    assert "1.0 denně" in text
