"""Replay kopií se zpožděním – matematika a výběr cen na syntetických transakcích (bez sítě)."""
import pytest

from copytrader.config import Config
from copytrader.replay import (
    OK, PREMIUM, UNAVAILABLE, CachedRpc, CopyResult, TripReplay, bootstrap_ci, delay_stats,
    format_replay, is_public_rpc, mirrored_return_pct, parse_delays, replay_trader, tx_sol_usd, verdict,
)
from copytrader.riskstats import risk_profile
from copytrader.rpc import RpcError
from copytrader.stats import collect_signals
from fixtures import MINT, SOL, USDC, WALLET, WSOL, tb

VAULT = "VaultA11111111111111111111111111111111111111"
VAULT_B = "VaultB11111111111111111111111111111111111111"
CURVE = "Curve111111111111111111111111111111111111111"
AMM = "Amm11111111111111111111111111111111111111111"
USDC_POOL = "UsdcPoo1111111111111111111111111111111111111"
T0 = 1_700_000_000
DEC = 6


def slot_of(t: float) -> int:
    return int(t * 2.5)


def swap(sig, t, user, side, sol, tokens, vault=VAULT, owner=CURVE, user_pre=0, vault_pre=10**15):
    """Swap uživatele proti poolu: SOL za token (buy) nebo token za SOL (sell)."""
    lam = int(sol * SOL)
    sol_pre = 100 * SOL
    sol_post = sol_pre - lam - 5000 if side == "buy" else sol_pre + lam - 5000
    user_post = user_pre + tokens if side == "buy" else user_pre - tokens
    vault_post = vault_pre - tokens if side == "buy" else vault_pre + tokens
    return {
        "slot": slot_of(t),
        "blockTime": t,
        "transaction": {"signatures": [sig], "message": {"accountKeys": [
            {"pubkey": user, "signer": True, "writable": True, "source": "transaction"},
            {"pubkey": vault, "signer": False, "writable": True, "source": "transaction"},
            {"pubkey": "UserAta" + user[:8], "signer": False, "writable": True, "source": "transaction"},
        ]}},
        "meta": {
            "err": None, "fee": 5000, "logMessages": ["x" * 100],
            "preBalances": [sol_pre, 0, 0], "postBalances": [sol_post, 0, 0],
            "preTokenBalances": [tb(1, MINT, owner, vault_pre)] + ([tb(2, MINT, user, user_pre)] if user_pre else []),
            "postTokenBalances": [tb(1, MINT, owner, vault_post), tb(2, MINT, user, user_post)],
        },
    }


def usdc_swap(sig, t, side, usdc, tokens, sol_usd=200.0, user_pre=0):
    """Trader obchoduje v USDC: cesta USDC <-> SOL (pool USDC/SOL) <-> token (vault)."""
    sign = 1 if side == "buy" else -1
    u = sign * int(usdc * 10**6)
    w = sign * int(usdc / sol_usd * SOL)
    tokens = sign * tokens
    keys = [WALLET, VAULT, "TraderAta111", "UsdcVault", "WsolVault", "AmmWsol", "TraderUsdc"]
    return {
        "slot": slot_of(t), "blockTime": t,
        "transaction": {"signatures": [sig], "message": {"accountKeys": [
            {"pubkey": k, "signer": i == 0, "writable": True, "source": "transaction"} for i, k in enumerate(keys)]}},
        "meta": {
            "err": None, "fee": 5000,
            "preBalances": [SOL] * 7, "postBalances": [SOL - 5000] + [SOL] * 6,
            "preTokenBalances": [tb(1, MINT, CURVE, 10**15), tb(3, USDC, USDC_POOL, 10**12),
                                 tb(4, WSOL, USDC_POOL, 10**13, 9), tb(5, WSOL, CURVE, 10**13, 9),
                                 tb(6, USDC, WALLET, 10**10)] + ([tb(2, MINT, WALLET, user_pre)] if user_pre else []),
            "postTokenBalances": [tb(1, MINT, CURVE, 10**15 - tokens), tb(2, MINT, WALLET, user_pre + tokens),
                                  tb(3, USDC, USDC_POOL, 10**12 + u), tb(4, WSOL, USDC_POOL, 10**13 - w, 9),
                                  tb(5, WSOL, CURVE, 10**13 + w, 9), tb(6, USDC, WALLET, 10**10 - u)],
        },
    }


class Chain:
    """Falešné RPC: getSignaturesForAddress (before/until jako na Solaně), getTransaction, getBlock."""

    def __init__(self, txs, block_ok=True):
        self.txs = sorted(txs, key=lambda t: t["slot"])
        self.by_sig = {t["transaction"]["signatures"][0]: t for t in self.txs}
        self.block_ok = block_ok
        self.counts = {"tx": 0, "sigs": 0, "block": 0}

    def _pos(self, sig):
        if sig in self.by_sig:
            tx = self.by_sig[sig]
            return (tx["slot"], self.txs.index(tx))
        return (int(sig[3:]), -1)  # "blk<slot>" – podpis z bloku, který adresu nezahrnuje

    def signatures_for_address(self, address, limit=1000, until=None, before=None):
        self.counts["sigs"] += 1
        items = [t for t in reversed(self.txs)
                 if address in [k["pubkey"] for k in t["transaction"]["message"]["accountKeys"]]
                 or any(e["owner"] == address for e in t["meta"]["postTokenBalances"])]
        if before:
            bp = self._pos(before)
            items = [t for t in items if (t["slot"], self.txs.index(t)) < bp]
        out = []
        for t in items:
            s = t["transaction"]["signatures"][0]
            if s == until:
                break
            out.append({"signature": s, "blockTime": t["blockTime"], "err": None})
        return out[:limit]

    def get_transaction(self, sig, attempts=5):
        self.counts["tx"] += 1
        return self.by_sig.get(sig)

    def call(self, method, params=None, retries=None):
        assert method == "getBlock"
        self.counts["block"] += 1
        if not self.block_ok:
            raise RpcError("getBlock: HTTP 403", unsupported=True)
        slot = params[0]
        return {"blockTime": int(slot / 2.5), "signatures": [f"blk{slot}"]}


def cfg(**kw):
    base = dict(max_entry_premium_pct=30.0, min_trader_buy_sol=0.5, position_pct=5.0, buy_amount_sol=0.1,
                paper_tx_cost_sol=0.0)
    base.update(kw)
    return Config(**base)


def price_tokens(sol, price):
    """Kolik surových tokenů dostane `sol` při ceně `price` SOL za celý token."""
    return int(sol / price * 10**DEC)


def basic_chain(entry_prices=(1.15e-6, 1.2e-6, 1.25e-6, 9e-6), exit_prices=(1.8e-6, 2.0e-6, 2.2e-6), sell_vault=VAULT,
                sell_owner=CURVE):
    """Trader koupí 1 SOL za 1e-6, prodá vše za 2e-6. Ostatní nakupují po něm a prodávají po něm."""
    tok = price_tokens(1.0, 1e-6)
    txs = [
        swap("tb", T0, WALLET, "buy", 1.0, tok),
        swap("early", T0 + 2, "Early1", "buy", 1.0, price_tokens(1.0, 1.1e-6)),  # před zpožděním 5 s
        swap("own", T0 + 6, WALLET, "buy", 1.0, price_tokens(1.0, 5e-6)),  # trader sám – ignorovat
    ]
    for i, p in enumerate(entry_prices):
        txs.append(swap(f"m{i}", T0 + 6 + i, f"Buyer{i}", "buy", 1.0, price_tokens(1.0, p)))
    txs.append(swap("m20", T0 + 20, "Buyer20", "buy", 1.0, price_tokens(1.0, 1.5e-6)))
    txs.append(swap("msell", T0 + 7, "Seller0", "sell", 1.0, price_tokens(1.0, 0.5e-6), user_pre=10**12))
    ts = T0 + 600
    txs.append(swap("ts", ts, WALLET, "sell", 2.0, tok, vault=sell_vault, owner=sell_owner, user_pre=tok))
    for i, p in enumerate(exit_prices):
        txs.append(swap(f"x{i}", ts + 6 + i, f"Exit{i}", "sell", 1.0, price_tokens(1.0, p),
                        vault=sell_vault, owner=sell_owner, user_pre=10**12))
    return txs


def run(chain, tmp_path, delays=(5,), conf=None, **kw):
    crpc = CachedRpc(chain, tmp_path / "cache")
    signals, _ = collect_signals(crpc, WALLET, 1, 100, now=T0 + 3600)
    res = replay_trader(crpc, WALLET, signals, conf or cfg(), list(delays), bankroll=1.0, **kw)
    return res, crpc


# --- matematika ---


def test_mirrored_return_partial_sells():
    assert mirrored_return_pct(1.0, [(1.0, 2.0)]) == pytest.approx(100)
    # polovina při 3x, zbytek (poslední prodej zavírá) při 1x -> (1.5 + 0.5) - 1
    assert mirrored_return_pct(1.0, [(0.5, 3.0), (0.2, 1.0)]) == pytest.approx(100)


def test_bootstrap_is_deterministic():
    vals = [10.0, -20.0, 35.0, 5.0, -3.0, 60.0, -40.0]
    a, b = bootstrap_ci(vals, n=2000), bootstrap_ci(vals, n=2000)
    assert a == b and a[0] < sum(vals) / len(vals) < a[1]
    assert bootstrap_ci([7.0, 7.0, 7.0]) == (7.0, 7.0)
    assert bootstrap_ci([1.0]) is None


def trip(trader, copy, status=OK):
    return TripReplay("M", "s", trader, copies={5: CopyResult(status, copy if status == OK else None)})


def test_kept_share_and_verdict():
    trips = [trip(100, 20), trip(50, 20), trip(-30, -40), trip(40, None, PREMIUM), trip(10, None, UNAVAILABLE)]
    st = delay_stats(trips, 5)
    assert st.n == 3 and st.premium_skipped == 1 and st.unavailable == 1
    assert st.trader_mean == pytest.approx(40) and st.copy_mean == pytest.approx(0)
    assert st.kept_mean == pytest.approx(0)
    assert st.kept_median == pytest.approx((20 + 40) / 2)  # 20/100, 20/50 – jen obchody, kde trader vydělal
    assert st.mean_without_best == pytest.approx(-10)
    assert "nevyplatí se kopírovat" in verdict(st)
    good = delay_stats([trip(100, 80), trip(60, 50), trip(40, 30)], 5)
    assert good.kept > 50 and "papírový režim" in verdict(good) and "nevyplatí" not in verdict(good)
    losing = delay_stats([trip(-10, -20), trip(-5, -8)], 5)
    assert "trader sám" in verdict(losing)


def test_parse_delays_and_public_rpc():
    assert parse_delays("60, 5,15") == [5, 15, 60]
    with pytest.raises(SystemExit):
        parse_delays("pět")
    assert is_public_rpc("https://solana-rpc.publicnode.com")
    assert not is_public_rpc("https://mainnet.helius-rpc.com/?api-key=x")


def test_round_trip_keeps_signals_for_replay():
    from test_riskstats import sig
    p = risk_profile([sig("buy", "A", 1.0, 100, 0), sig("buy", "A", 1.0, 50, 10),
                      sig("sell", "A", 3.0, 150, 100, frac=1.0)])
    t = p.trips[0]
    assert t.buy_sig == t.first_buy.signature and len(t.exits) == 1 and t.sell_time == 100
    assert t.return_pct == pytest.approx(50)  # stará metrika beze změny


# --- výběr cen ze syntetického chainu ---


def test_first_three_buys_after_delay_median_and_exit(tmp_path):
    res, _ = run(Chain(basic_chain()), tmp_path)
    t = res.trips[0]
    assert t.trader_pct == pytest.approx(100, rel=1e-3)
    c = t.copies[5]
    assert c.status == OK
    # vstup: medián 1.15/1.2/1.25 (ne „early“ před 5 s, ne vlastní nákup tradera, ne prodej) = 1.2e-6
    assert c.premium_pct == pytest.approx(20, abs=0.1)
    # výstup: medián prodejů 1.8/2.0/2.2 = 2.0e-6 -> 2.0/1.2 - 1
    assert c.return_pct == pytest.approx((2.0 / 1.2 - 1) * 100, rel=1e-3)
    assert t.pump[5] == pytest.approx(20, abs=0.1)
    assert t.pump[15] == pytest.approx(50, abs=0.1)
    assert t.pump[30] is None  # v okně <+30, +60 s> nikdo nekoupil – starší cena se nepoužije


def test_premium_filter(tmp_path):
    res, _ = run(Chain(basic_chain()), tmp_path, conf=cfg(max_entry_premium_pct=15))
    assert res.trips[0].copies[5].status == PREMIUM
    st = delay_stats(res.trips, 5)
    assert st.n == 0 and st.premium_skipped == 1


def test_stale_price_is_unavailable(tmp_path):
    # zpoždění 60 s: v okně <+60, +90 s> nikdo nekoupil -> nedostupné, nepočítá se
    res, _ = run(Chain(basic_chain()), tmp_path, delays=(5, 60))
    t = res.trips[0]
    assert t.copies[60].status == UNAVAILABLE and t.copies[5].status == OK
    assert delay_stats(res.trips, 60).n == 0 and delay_stats(res.trips, 60).unavailable == 1


def test_exit_vault_from_sell_tx_after_migration(tmp_path):
    # token mezitím přešel z křivky do AMM poolu: prodeje jsou ve VAULT_B, ne ve VAULT
    res, _ = run(Chain(basic_chain(sell_vault=VAULT_B, sell_owner=AMM)), tmp_path)
    c = res.trips[0].copies[5]
    assert c.status == OK and c.return_pct == pytest.approx((2.0 / 1.2 - 1) * 100, rel=1e-3)


def test_trader_return_from_first_buy_only(tmp_path):
    txs = basic_chain()
    tok = price_tokens(1.0, 1e-6)
    add = price_tokens(1.0, 4e-6)
    txs = [t for t in txs if t["transaction"]["signatures"][0] not in ("ts", "own")]
    txs.append(swap("add", T0 + 100, WALLET, "buy", 1.0, add, user_pre=tok))
    txs.append(swap("ts", T0 + 600, WALLET, "sell", 2.0 * (tok + add) / tok, tok + add, user_pre=tok + add))
    res, crpc = run(Chain(txs), tmp_path)
    t = res.trips[0]
    # jeho prodejní cena 2e-6; z prvního nákupu (1e-6) +100 %, ne zprůměrováno s dokupem za 4e-6
    assert t.trader_pct == pytest.approx(100, rel=1e-3)
    prof = risk_profile(collect_signals(crpc, WALLET, 1, 100, now=T0 + 3600)[0])
    assert prof.trips[0].return_pct == pytest.approx(25, rel=1e-3)  # stará metrika míchá dokup za 4e-6


def test_fixed_cost_lowers_copy_return(tmp_path):
    res, _ = run(Chain(basic_chain()), tmp_path, conf=cfg(paper_tx_cost_sol=0.001))
    # nákup 5 % z 1 SOL = 0.05 SOL, 2 transakce po 0.001 = 4 %
    assert res.ticket == pytest.approx(0.05)
    assert res.trips[0].copies[5].return_pct == pytest.approx((2.0 / 1.2 - 1) * 100 - 4, rel=1e-3)


def test_small_trader_buy_skipped_like_bot(tmp_path):
    res, crpc = run(Chain(basic_chain()), tmp_path, conf=cfg(min_trader_buy_sol=2.0))
    assert res.small_skipped == 1 and res.trips == []
    assert "Bot by nekopíroval 1" in format_replay("t", res, 1.0)


def test_cache_reused_without_second_rpc_call(tmp_path):
    chain = Chain(basic_chain())
    run(chain, tmp_path)
    first = dict(chain.counts)
    assert first["tx"] > 0 and first["block"] > 0
    assert list((tmp_path / "cache").glob("tb.json"))
    res, _ = run(chain, tmp_path)
    assert chain.counts["tx"] == first["tx"]  # žádná transakce podruhé
    assert chain.counts["block"] == first["block"]
    assert res.trips[0].copies[5].status == OK
    # cache je zeštíhlená (bez logů)
    import json
    assert "logMessages" not in json.loads((tmp_path / "cache" / "m0.json").read_text())["meta"]


def test_fallback_without_getblock(tmp_path):
    chain = Chain(basic_chain(), block_ok=False)
    res, crpc = run(chain, tmp_path)
    assert not crpc.block_ok
    assert res.trips[0].copies[5].status == OK


def test_too_long_pool_history_is_unavailable(tmp_path):
    chain = Chain(basic_chain(), block_ok=False)
    crpc = CachedRpc(chain, None, page_size=2)
    signals, _ = collect_signals(crpc, WALLET, 1, 100, now=T0 + 3600)
    res = replay_trader(crpc, WALLET, signals, cfg(), [5], bankroll=1.0, max_pages=1)
    assert res.trips[0].copies[5].status == UNAVAILABLE


def test_anchor_limits_paging_on_busy_pool(tmp_path):
    # hodně obchodů dlouho po nákupu: s getBlock kotvou se listuje jen kousek historie
    txs = basic_chain()
    for i in range(50):
        txs.append(swap(f"late{i}", T0 + 300 + i, f"Late{i}", "buy", 1.0, price_tokens(1.0, 3e-6)))
    chain = Chain(txs)
    crpc = CachedRpc(chain, None, page_size=10)
    signals, _ = collect_signals(crpc, WALLET, 1, 100, now=T0 + 3600)
    res = replay_trader(crpc, WALLET, signals, cfg(), [5], bankroll=1.0, max_pages=2)
    assert res.trips[0].copies[5].status == OK


def test_usdc_trader_uses_rate_from_his_tx(tmp_path):
    tok = price_tokens(1.0, 1e-6)
    txs = [t for t in basic_chain() if t["transaction"]["signatures"][0] not in ("tb", "own", "ts")]
    txs.append(usdc_swap("tb", T0, "buy", 200.0, tok))  # 200 USDC při kurzu 200 = 1 SOL -> 1e-6 SOL/token
    # prodej za 300 USDC při kurzu 150 = 2 SOL -> 2e-6 SOL/token (+100 % v SOL, +50 % v USDC)
    txs.append(usdc_swap("ts", T0 + 600, "sell", 300.0, tok, sol_usd=150.0, user_pre=tok))
    assert tx_sol_usd(txs[-2], WALLET) == pytest.approx(200)
    assert tx_sol_usd(txs[-1], WALLET) == pytest.approx(150)
    res, _ = run(Chain(txs), tmp_path, current_rate=lambda: 999.0)
    t = res.trips[0]
    assert t.trader_pct == pytest.approx(100, rel=1e-3)
    assert t.copies[5].premium_pct == pytest.approx(20, abs=0.1)
    assert t.copies[5].return_pct == pytest.approx((2.0 / 1.2 - 1) * 100, rel=1e-3)
    assert not t.used_current_rate


def test_format_output_czech(tmp_path):
    res, _ = run(Chain(basic_chain()), tmp_path, delays=(5, 60))
    out = format_replay("orangie", res, 30)
    assert "=== orangie – replay 30.0 dní, 1 uzavřených obchodů ===" in out
    assert "Cena po jeho nákupu" in out and "+5 s medián +20 %" in out
    assert "zpoždění 5 s: 1 obchodů" in out and "udrží" in out
    assert "málo dat, jen orientačně" in out
    assert "VERDIKT" in out and "TP/SL nesimulováno" in out
    assert "1 nedostupné" in out


def test_cmd_replay_fails_softly(tmp_path, monkeypatch, capsys):
    import copytrader.__main__ as main_mod

    class DownRpc:
        def __init__(self, *a, **kw):
            pass

        def signatures_for_address(self, *a, **kw):
            raise RpcError("getSignaturesForAddress selhalo: https://x.helius-rpc.com/?api-key=SECRET123456")

    monkeypatch.setattr(main_mod, "SolanaRpc", DownRpc)
    conf = tmp_path / "config.yaml"
    conf.write_text(f"state_dir: {tmp_path / 'state'}\ntraders:\n  - name: t\n    wallet: {WALLET}\n")
    main_mod.main(["--config", str(conf), "replay", "--rpc", "https://solana-rpc.publicnode.com"])
    out = capsys.readouterr().out
    assert "Replay t teď nejde" in out and "SECRET123456" not in out
    assert "Helius" in out and "1,5 dne" in out


def test_rpc_ignoring_foreign_before_falls_back(tmp_path):
    # RPC, které cizí podpis v `before` neumí (vrátí prázdno) – listuje se od nejnovější
    class NoForeignBefore(Chain):
        def signatures_for_address(self, address, limit=1000, until=None, before=None):
            if before and before.startswith("blk"):
                return []
            return super().signatures_for_address(address, limit, until, before)

    res, _ = run(NoForeignBefore(basic_chain()), tmp_path)
    assert res.trips[0].copies[5].status == OK
