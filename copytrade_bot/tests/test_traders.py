"""Výsledky studie traderů (TRADERS.md): prach druhého tokenu v parseru, kopírovat jen první
nákup tradera, blok jeho návratu a hlídání zahlcené peněženky."""
import json
from pathlib import Path

import pytest

import copytrader.bot as botmod
from copytrader.__main__ import print_scorecard
from copytrader.config import Config, Trader, load_config, risky_settings
from copytrader.parser import DUST_RAW_MAX, SwapSignal, parse_swap
from copytrader.state import State
from fixtures import MINT, OTHER, SOL, WALLET, buy_tx, make_tx, sell_tx, tb
from test_bot import NOW, FakeJupiter, make_bot
from test_exits import Rpc, copy_buy, later, noise_tx, setup

EURIS = "DfMxre4cKmvogbLrPigxmibVTTQDuzjdXojWzjCXXhzj"
DPGQ = "DPGQ2QxMGFLpwC6NkUGsrmZjtegP4mmbSVB4FUdpjvi3"
XSTOCK = "Xs8S1uUs1zvS2p7iwtsG3b6fkhpvmwz4GYU3gWAmWHZ"
FIXTURE = Path(__file__).parent / "fixtures" / "euris_5PNj.json"
ROOT = Path(__file__).parent.parent


def euris_tx() -> dict:
    return json.loads(FIXTURE.read_text())["result"]


# --- 1) parser: prach druhého tokenu ------------------------------------------------

def test_euris_buy_with_xstock_dust_is_parsed():
    """Skutečná transakce 5PNjDefs… (Euris, 9. 12. 2026): vedle nákupu DPGQ přibyla 1 surová
    jednotka xStock Xs8S1u…. Dřív parse_swap vracel None (dva tokeny)."""
    tx = euris_tx()
    xs = [b for b in tx["meta"]["postTokenBalances"] if b["mint"] == XSTOCK and b["owner"] == EURIS]
    assert xs, "fixture musí obsahovat prach xStock"
    s = parse_swap(tx, EURIS)
    assert s is not None and s.side == "buy"
    assert s.mint == DPGQ and s.quote == "SOL"
    assert s.quote_amount == pytest.approx(1.512, abs=0.001)  # poplatek tx (signer) parser vrací zpět
    assert s.fee_lamports == 1_005_000
    assert s.bonding_curve is True
    assert s.trader_pre_raw == 0  # první nákup
    assert s.trader_balance_after == s.token_amount_raw  # prach se do zůstatku nepočítá
    assert s.signature.startswith("5PNjDefs")


def dust(owner_pre: int, owner_post: int, mint=XSTOCK) -> tuple[dict, dict]:
    return tb(7, mint, WALLET, owner_pre, 8), tb(7, mint, WALLET, owner_post, 8)


def test_two_real_token_deltas_still_none():
    other = "Other11111111111111111111111111111111111pump"
    tx = make_tx(10 * SOL, 9 * SOL,
                 pre_tokens=[tb(2, MINT, WALLET, 0), tb(4, other, WALLET, 0)],
                 post_tokens=[tb(2, MINT, WALLET, 5_000_000), tb(4, other, WALLET, DUST_RAW_MAX + 1)])
    assert parse_swap(tx, WALLET) is None


def test_only_dust_deltas_is_none():
    pre1, post1 = dust(1, 2)
    pre2, post2 = dust(0, 5, mint="Dust2111111111111111111111111111111111111111")
    pre2["accountIndex"] = post2["accountIndex"] = 8
    tx = make_tx(10 * SOL, 9 * SOL, pre_tokens=[pre1, pre2], post_tokens=[post1, post2])
    assert parse_swap(tx, WALLET) is None


def test_sell_with_dust_of_other_mint_keeps_sell_fraction():
    tx = sell_tx(4_000_000, 1_000_000, 0.5)
    pre, post = dust(1, 2)
    tx["meta"]["preTokenBalances"].append(pre)
    tx["meta"]["postTokenBalances"].append(post)
    s = parse_swap(tx, WALLET)
    assert s.side == "sell" and s.mint == MINT
    assert s.sell_fraction == pytest.approx(0.25)
    assert s.trader_balance_after == 3_000_000 and s.trader_pre_raw == 4_000_000


def test_single_token_is_not_filtered():
    # jen jeden token: pravidlo prachu se neuplatní (chování jako dřív)
    s = parse_swap(buy_tx(1.0, 500), WALLET)
    assert s is not None and s.token_amount_raw == 500


def test_buy_reports_trader_pre_balance():
    assert parse_swap(buy_tx(1.0, 1_000_000, pre_tokens=3_000_000), WALLET).trader_pre_raw == 3_000_000


# --- 3) jen první nákup tradera a blok jeho návratu --------------------------------

def test_euris_first_buy_is_copied(tmp_path):
    tx = euris_tx()
    bot, rpc, state, _, notes = make_bot(tmp_path, jup=FakeJupiter(price=1.33e-7))
    trader = Trader("euris", EURIS)
    bot.cfg.traders.append(trader)
    bot.now = lambda: tx["blockTime"] + 5
    bot.handle(trader, parse_swap(tx, EURIS))
    assert DPGQ in state.positions, notes.messages


def test_add_on_buy_is_skipped_when_first_buy_was_missed(tmp_path):
    bot, rpc, state, _, notes = make_bot(tmp_path)
    state.halted = "test"  # první nákup bot zmešká
    rpc.add(buy_tx(2.0, 1_000_000_000, sig="b1"))
    bot.poll_once()
    state.halted = None
    rpc.add(buy_tx(1.0, 1_000_000_000, sig="b2", pre_tokens=10_000_000_000))  # dokup, předtím 10× víc
    bot.poll_once()
    assert MINT not in state.positions
    assert "dokupuje, kopíruji jen jeho první nákup" in notes.messages[-1]
    assert state.trader_stats["orangie"].skipped == 2


def test_small_pre_balance_within_tolerance_is_copied(tmp_path):
    bot, rpc, state, _, notes = make_bot(tmp_path)
    rpc.add(buy_tx(2.0, 1_000_000_000, sig="b1", pre_tokens=10_000_000))  # 1 % nákupu (prach, zbytek)
    bot.poll_once()
    assert MINT in state.positions


def test_add_on_copied_when_first_buy_only_off(tmp_path):
    bot, rpc, state, _, _ = make_bot(tmp_path, copy_first_buy_only=False)
    rpc.add(buy_tx(1.0, 1_000_000_000, sig="b2", pre_tokens=10_000_000_000))
    bot.poll_once()
    assert MINT in state.positions


def test_tolerance_is_configurable(tmp_path):
    bot, rpc, state, _, _ = make_bot(tmp_path, first_buy_pre_tolerance_pct=50)
    rpc.add(buy_tx(1.0, 1_000_000_000, sig="b2", pre_tokens=400_000_000))  # 40 % < 50 %
    bot.poll_once()
    assert MINT in state.positions


def exit_and_return(tmp_path, minutes, **cfg):
    """Trader prodá celý token, který nekopírujeme, a za `minutes` min ho koupí znovu."""
    bot, rpc, state, _, notes = make_bot(tmp_path, **cfg)
    rpc.add(sell_tx(1_000_000_000, 1_000_000_000, 1.0, sig="s1", block_time=NOW - 5))
    bot.poll_once()
    assert MINT not in state.positions
    back = NOW + minutes * 60
    bot.now = lambda: back + 5
    rpc.add(buy_tx(2.0, 1_000_000_000, sig="b1", block_time=back))
    bot.poll_once()
    return bot, state, notes


def test_trader_return_within_block_is_skipped(tmp_path):
    bot, state, notes = exit_and_return(tmp_path, 5, trader_reentry_block_min=30)
    assert MINT not in state.positions
    assert "návrat nekopíruji (trader_reentry_block_min 30)" in notes.messages[-1]


def test_trader_return_after_block_is_copied(tmp_path):
    _, state, _ = exit_and_return(tmp_path, 40, trader_reentry_block_min=30)
    assert MINT in state.positions


def test_trader_return_block_off(tmp_path):
    _, state, _ = exit_and_return(tmp_path, 5, trader_reentry_block_min=0)
    assert MINT in state.positions
    assert state.trader_exits == {}


def test_partial_sell_does_not_block_return(tmp_path):
    bot, rpc, state, _, _ = make_bot(tmp_path, trader_reentry_block_min=30)
    rpc.add(sell_tx(1_000_000_000, 500_000_000, 1.0, sig="s1", block_time=NOW - 5))
    bot.poll_once()
    assert state.trader_exits == {}


def test_trader_exit_survives_restart_and_old_ones_are_pruned(tmp_path):
    bot, rpc, state, _, _ = make_bot(tmp_path, trader_reentry_block_min=30)
    state.trader_exits["orangie:Old"] = NOW - 3600  # starší než blok – při dalším zápisu se smaže
    rpc.add(sell_tx(1_000_000_000, 1_000_000_000, 1.0, sig="s1", block_time=NOW - 5))
    bot.poll_once()
    assert state.trader_exits == {f"orangie:{MINT}": NOW - 5}
    assert State.load(tmp_path, 1.0).trader_exits == {f"orangie:{MINT}": NOW - 5}


def test_usdc_buy_below_min_is_skipped(tmp_path):
    bot, rpc, state, _, notes = make_bot(tmp_path)  # SOL = 200 $, min 0.5 SOL = 100 $
    trader = bot.cfg.traders[0]
    small = SwapSignal(side="buy", wallet=WALLET, mint=MINT, signature="u1", block_time=NOW - 5,
                       token_amount_raw=1_000_000_000, decimals=6, quote="USDC", quote_amount=50.0)
    bot.handle(trader, small)
    assert MINT not in state.positions
    assert "trader dal jen 50.00 USDC (≈ 0.250 SOL, min 0.5)" in notes.messages[-1]


def test_usdc_buy_above_min_passes_size_check(tmp_path):
    bot, *_ = make_bot(tmp_path)
    big = SwapSignal(side="buy", wallet=WALLET, mint=MINT, signature="u1", block_time=NOW - 5,
                     token_amount_raw=1_000_000_000, decimals=6, quote="USDC", quote_amount=500.0)
    bot.check_trader_size(big)  # nevyhodí SkipTrade
    bot.executor.jup.down = True  # cena SOL neznámá -> nákup projde
    bot.check_trader_size(SwapSignal(**{**big.__dict__, "quote_amount": 1.0}))


# --- 2) zahlcená peněženka -------------------------------------------------------------

def flood(rpc, n, start, seconds, prefix="f"):
    """n úspěšných cizích transakcí za `seconds` s od `start` (jako Cented)."""
    for i in range(n):
        rpc.add(noise_tx(f"{prefix}{i:04d}", block_time=start + int(i * seconds / n)))


def flood_messages(notes):
    return [m for m in notes.messages if "zahlcují" in m]


def test_flooded_wallet_fetches_nothing_and_notifies_once(tmp_path):
    bot, rpc, state, _, notes = setup(tmp_path)
    flood(rpc, 1000, NOW - 30, 30)
    bot.poll_once()
    assert rpc.fetched == []  # žádný getTransaction
    assert "orangie" in state.flooded_traders
    assert state.last_signatures[WALLET] == "f0999"
    assert len(flood_messages(notes)) == 1 and "podpisů za minutu" in flood_messages(notes)[0]
    assert not any("nedohledány" in m for m in notes.messages)  # ne jako výpadek
    pages = len(rpc.pages)
    flood(rpc, 300, NOW, 10, prefix="g")
    bot.poll_once()
    assert rpc.fetched == [] and len(flood_messages(notes)) == 1
    assert len(rpc.pages) == pages + 1  # zahlcený: jen nejnovější stránka
    assert state.last_signatures[WALLET] == "g0299"
    assert State.load(tmp_path, 1.0).flooded_traders["orangie"]["rate"] > 600


def test_flooded_trader_buy_is_skipped(tmp_path):
    bot, rpc, state, _, notes = make_bot(tmp_path)
    state.flooded_traders["orangie"] = {"since": NOW, "rate": 1000.0}
    bot.handle(bot.cfg.traders[0], parse_swap(buy_tx(2.0, 1_000_000_000, sig="b1"), WALLET))
    assert MINT not in state.positions and "zahlcují cizí transakce" in notes.messages[-1]


def test_incomplete_twice_in_a_row_is_flood(tmp_path, monkeypatch):
    monkeypatch.setattr(botmod, "SIGNATURE_PAGE", 10)
    bot, rpc, state, _, notes = setup(tmp_path, catchup_max_pages=1)
    for i in range(30):  # 30 podpisů za 30 min: rychlost malá, ale stránky nestačí
        rpc.add(noise_tx(f"a{i:02d}", block_time=NOW - 1800 + i * 60))
    bot.poll_once()
    assert state.flooded_traders == {}  # poprvé = výpadek
    for i in range(30):
        rpc.add(noise_tx(f"b{i:02d}", block_time=NOW - 1800 + i * 60))
    bot.poll_once()
    assert "orangie" in state.flooded_traders
    assert "dvakrát za sebou víc než 10 nových transakcí" in flood_messages(notes)[0]


def test_flood_clears_after_ten_calm_minutes(tmp_path):
    bot, rpc, state, _, notes = setup(tmp_path)
    flood(rpc, 1000, NOW - 30, 30)
    bot.poll_once()
    for i, minute in enumerate((1, 6, 9)):  # klid, ale teprve 8 min od prvního klidného dotazu
        later(bot, minute * 60)
        rpc.add(noise_tx(f"c{i}", block_time=NOW + minute * 60))
        bot.poll_once()
    assert "orangie" in state.flooded_traders and rpc.fetched == []
    later(bot, 11 * 60)
    rpc.add(noise_tx("c3", block_time=NOW + 11 * 60))
    bot.poll_once()
    assert state.flooded_traders == {}
    assert any("zahlcení skončilo" in m for m in notes.messages)
    assert rpc.fetched == ["c3"]  # zase stahuje


def test_new_burst_resets_calm_period(tmp_path):
    bot, rpc, state, _, notes = setup(tmp_path)
    flood(rpc, 1000, NOW - 30, 30)
    bot.poll_once()
    later(bot, 60)
    rpc.add(noise_tx("c0", block_time=NOW + 60))
    bot.poll_once()
    later(bot, 300)
    flood(rpc, 300, NOW + 290, 10, prefix="g")  # znovu záplava
    bot.poll_once()
    later(bot, 11 * 60)
    rpc.add(noise_tx("c1", block_time=NOW + 11 * 60))
    bot.poll_once()
    assert "orangie" in state.flooded_traders  # klid trvá teprve od 11. minuty


def test_flooded_trader_with_position_reconciles(tmp_path):
    bot, rpc, state, _, notes = setup(tmp_path)
    copy_buy(bot, rpc, state)
    later(bot, 300)
    flood(rpc, 1000, NOW + 270, 30)
    bot.poll_once()
    assert "ověřuji jeho zůstatek každých 30 s" in flood_messages(notes)[0]
    rpc.balances[MINT] = 0  # trader mezitím prodal (prodej v záplavě nevidíme)
    bot.reconcile_flooded()
    assert MINT not in state.positions
    assert rpc.balance_calls == 1


def test_flooded_trader_with_position_without_reconcile_asks_for_manual_check(tmp_path):
    bot, rpc, state, _, notes = setup(tmp_path, trader_reconcile_min=0)
    copy_buy(bot, rpc, state)
    later(bot, 300)
    flood(rpc, 1000, NOW + 270, 30)
    bot.poll_once()
    msg = flood_messages(notes)[0]
    assert "Jeho prodeje teď nevidím" in msg and "zkontroluj je ručně" in msg
    bot.reconcile_flooded()
    assert rpc.balance_calls == 0 and MINT in state.positions


class TwoWallets(Rpc):
    """Rpc s vlastní historií druhé peněženky."""

    def __init__(self, history, other):
        super().__init__(history)
        self.other, self.other_history = other, []

    def signatures_for_address(self, address, limit=20, until=None, before=None):
        if address != self.other:
            return super().signatures_for_address(address, limit, until, before)
        saved, self.history = self.history, self.other_history
        try:
            return super().signatures_for_address(address, limit, until, before)
        finally:
            self.history = saved

    def get_transaction(self, sig):
        self.fetched.append(sig)
        return dict(self.history + self.other_history)[sig]


def test_flood_does_not_stall_other_traders(tmp_path):
    bot, old, state, _, notes = make_bot(tmp_path)
    other = "Second1111111111111111111111111111111111111"
    rpc = bot.rpc = TwoWallets(old.history, other)
    bot.cfg.traders.append(Trader("druhy", other))
    rpc.other_history.append(("o0", noise_tx("o0", block_time=NOW - 100)))
    state.last_signatures[other] = "o0"
    flood(rpc, 1000, NOW - 30, 30)
    tx = buy_tx(2.0, 1_000_000_000, sig="x1", block_time=NOW - 2)
    for key in ("preTokenBalances", "postTokenBalances"):
        for b in tx["meta"][key]:
            if b["owner"] == WALLET:
                b["owner"] = other
    tx["transaction"]["message"]["accountKeys"][0]["pubkey"] = other
    rpc.other_history.append(("x1", tx))
    bot.poll_once()
    assert list(state.flooded_traders) == ["orangie"]
    assert rpc.fetched == ["x1"]  # zahlcený nic, druhý trader stáhnut a zkopírován
    assert state.positions[MINT].trader == "druhy"


def test_quiet_trader_is_unchanged(tmp_path):
    bot, rpc, state, _, notes = setup(tmp_path)
    for i in range(30):  # 30 podpisů za den
        rpc.add(noise_tx(f"q{i:02d}", block_time=NOW - 86_400 + i * 2880))
    rpc.add(buy_tx(2.0, 1_000_000_000, sig="b1"))
    bot.poll_once()
    assert state.flooded_traders == {} and MINT in state.positions
    assert rpc.fetched == ["b1"]  # staré bez pozice se nestahují, nový nákup ano


def test_quick_burst_of_own_trades_is_not_flood(tmp_path):
    bot, rpc, state, _, notes = setup(tmp_path)
    for i in range(botmod.FLOOD_MIN_SIGS - 1):  # žebřík nákupů během 1 s
        rpc.add(noise_tx(f"l{i:02d}", block_time=NOW))
    bot.poll_once()
    assert state.flooded_traders == {}


def test_flood_guard_off(tmp_path):
    bot, rpc, state, _, notes = setup(tmp_path, flood_max_sig_per_min=0)
    state.flooded_traders["orangie"] = {"since": NOW, "rate": 1000.0}  # z dřívějška
    flood(rpc, 200, NOW - 2, 2)
    bot.poll_once()
    assert state.flooded_traders == {} and len(rpc.fetched) == 200


def test_flood_survives_restart_without_new_notice(tmp_path):
    bot, rpc, state, _, notes = setup(tmp_path)
    flood(rpc, 1000, NOW - 30, 30)
    bot.poll_once()
    bot2, rpc2, state2, _, notes2 = setup(tmp_path)  # restart: stejný state_dir
    assert "orangie" in state2.flooded_traders
    rpc2.history = rpc.history
    flood(rpc2, 300, NOW, 10, prefix="g")
    bot2.poll_once()
    assert flood_messages(notes2) == [] and rpc2.fetched == []


def test_run_loop_reconciles_flooded(tmp_path, monkeypatch):
    bot, rpc, state, _, _ = setup(tmp_path, use_websocket=False)
    state.flooded_traders["orangie"] = {"since": NOW, "rate": 1000.0}
    calls = []
    monkeypatch.setattr(bot, "reconcile_all", lambda: None)
    monkeypatch.setattr(bot, "reconcile_flooded", lambda: calls.append(1) or bot.stop.set())
    monkeypatch.setattr(botmod.time, "sleep", lambda s: None)
    bot.run_forever()
    assert calls == [1]


def steady_stream(bot, rpc, per_poll, polls, gap=0.5):
    """Websocket: každá cizí transakce bota probudí, dotaz tedy každých MIN_POLL_GAP_SEC."""
    rpc.add(noise_tx("start", block_time=NOW - 1))
    bot.poll_once()
    n = 0
    for step in range(polls):
        later(bot, step * gap)
        for _ in range(per_poll):
            rpc.add(noise_tx(f"s{n:05d}", block_time=int(NOW + step * gap)))
            n += 1
        bot.poll_once()
    return n


def test_steady_flood_with_frequent_polls_is_detected(tmp_path):
    bot, rpc, state, _, notes = setup(tmp_path)  # výchozí práh 600 za minutu
    steady_stream(bot, rpc, 11, 240)  # 22 za sekundu = 1320 za minutu, po 11 na dotaz
    assert "orangie" in state.flooded_traders
    assert len(flood_messages(notes)) == 1
    assert len([s for s in rpc.fetched if s.startswith("s0")]) < botmod.FLOOD_MIN_SIGS


def test_steady_stream_below_limit_with_frequent_polls_is_not_flood(tmp_path):
    bot, rpc, state, _, notes = setup(tmp_path)
    n = steady_stream(bot, rpc, 4, 240)  # 8 za sekundu = 480 za minutu
    assert state.flooded_traders == {}
    assert len([s for s in rpc.fetched if s.startswith("s0")]) == n


def test_steady_flood_with_frequent_polls_never_clears(tmp_path):
    bot, rpc, state, _, notes = setup(tmp_path)
    steady_stream(bot, rpc, 11, 1300)  # 10 min 50 s
    assert "orangie" in state.flooded_traders
    assert not any("zahlcení skončilo" in m for m in notes.messages)


def test_disabled_flooded_trader_is_forgotten(tmp_path):
    bot, rpc, state, _, notes = setup(tmp_path)
    flood(rpc, 1000, NOW - 30, 30)
    bot.poll_once()
    assert "orangie" in state.flooded_traders
    bot.cfg.traders[0].enabled = False  # podle rady v oznámení
    later(bot, 60)
    bot.poll_once()
    assert state.flooded_traders == {}
    assert State.load(tmp_path, 1.0).flooded_traders == {}
    assert "Zahlcení" not in bot.heartbeat()
    bot.cfg.traders[0].enabled = True  # o den později, záplava dávno skončila
    later(bot, 86_400)
    rpc.add(buy_tx(2.0, 1_000_000_000, sig="realbuy", block_time=NOW + 86_400))
    bot.poll_once()
    assert state.flooded_traders == {}
    assert "realbuy" in rpc.fetched and MINT in state.positions


def test_heartbeat_ignores_flood_of_trader_not_followed(tmp_path):
    bot, rpc, state, _, notes = make_bot(tmp_path)
    bot.cfg.traders.append(Trader("cented", "CyaE1VxvBrahnPWkqm5VsdCvyS2QmNht2UFrKJHga54o",
                                  enabled=False))
    state.flooded_traders["cented"] = {"since": 0.0, "rate": 1300.0}
    state.flooded_traders["smazany"] = {"since": 0.0, "rate": 900.0}  # už není v configu
    assert "Zahlcení" not in bot.heartbeat()
    bot.poll_once()
    assert state.flooded_traders == {}


def test_status_and_heartbeat_show_flood(tmp_path, capsys):
    bot, rpc, state, _, notes = make_bot(tmp_path)
    state.flooded_traders["orangie"] = {"since": NOW, "rate": 1000.0}
    print_scorecard(bot.cfg, state)
    assert "ZAHLCENÝ" in capsys.readouterr().out
    assert "Zahlcení (nákupy nekopíruji): orangie" in bot.heartbeat()


# --- stav, config, dokumentace -----------------------------------------------------------

def test_old_state_without_new_fields_loads(tmp_path):
    (tmp_path / "state.json").write_text(json.dumps({"last_signatures": {WALLET: "x"}}))
    state = State.load(tmp_path, 1.0)
    assert state.flooded_traders == {} and state.trader_exits == {}
    state.flooded_traders["a"] = {"since": 1.0, "rate": 700.0}
    state.trader_exits["a:m"] = 2.0
    state.save()
    again = State.load(tmp_path, 1.0)
    assert again.flooded_traders == {"a": {"since": 1.0, "rate": 700.0}}
    assert again.trader_exits == {"a:m": 2.0}


def write_cfg(tmp_path, extra: str):
    p = tmp_path / "config.yaml"
    p.write_text(f"traders:\n  - name: a\n    wallet: {WALLET}\n{extra}")
    return p


def test_config_defaults_and_validation(tmp_path):
    cfg = Config()
    assert cfg.flood_max_sig_per_min == 600 and cfg.copy_first_buy_only is True
    assert cfg.first_buy_pre_tolerance_pct == 5 and cfg.trader_reentry_block_min == 30
    for bad in ("flood_max_sig_per_min: 30", "flood_max_sig_per_min: -1",
                "first_buy_pre_tolerance_pct: 150", "first_buy_pre_tolerance_pct: -1",
                "trader_reentry_block_min: -5"):
        with pytest.raises(SystemExit):
            load_config(write_cfg(tmp_path, bad + "\n"))
    ok = load_config(write_cfg(tmp_path, "flood_max_sig_per_min: 0\ncopy_first_buy_only: false\n"
                                         "trader_reentry_block_min: 0\n"))
    assert ok.flood_max_sig_per_min == 0 and ok.copy_first_buy_only is False
    assert risky_settings(ok) == []  # filtry strategie, ne pojistky rizika


def test_new_keys_documented():
    example = (ROOT / "config.example.yaml").read_text()
    readme = (ROOT / "README.md").read_text()
    for key in ("flood_max_sig_per_min", "copy_first_buy_only", "first_buy_pre_tolerance_pct",
                "trader_reentry_block_min"):
        assert f"\n{key}:" in example
        assert f"`{key}`" in readme
    assert "TRADERS.md" in readme


def test_paper_instance_does_not_ping_live_healthcheck(tmp_path, monkeypatch):
    """Druhá papírová instance vedle živého bota (TRADERS.md) čte stejný .env. Prázdné
    HEALTHCHECK_URL= při spuštění má přednost, jinak by pingala check živého bota."""
    (tmp_path / ".env").write_text("HEALTHCHECK_URL=https://hc-ping.com/abc\n")
    live = write_cfg(tmp_path, "mode: paper\n")
    monkeypatch.delenv("HEALTHCHECK_URL", raising=False)
    assert load_config(live).healthcheck_url == "https://hc-ping.com/abc"
    monkeypatch.setenv("HEALTHCHECK_URL", "")
    assert load_config(live).healthcheck_url is None
    doc = (ROOT / "TRADERS.md").read_text()
    advice = doc[doc.index("**Až bot poběží naživo,**"):].split("\n- ")[0]
    assert "HEALTHCHECK_URL= python -m copytrader --config config.paper.yaml run" in advice
    assert "rpc_daily_budget" in advice


def test_traders_doc_does_not_call_cented_flood_almost_all_successful():
    doc = (ROOT / "TRADERS.md").read_text()
    assert "skoro všechny jsou **úspěšné**" not in doc
    assert "zátěž nesníží" not in doc
    assert "31 %" in doc  # 9. 12.: 6 205 úspěšných z 20 000
