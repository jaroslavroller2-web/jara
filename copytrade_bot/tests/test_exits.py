"""Žádný zmeškaný odchod tradera: stránkování po výpadku, přeskočení starých transakcí,
převody/výměny tokenu mimo SOL/USDC a kontrola zůstatku tradera (reconcile)."""
import json

import pytest

import copytrader.bot as botmod
from copytrader.__main__ import print_scorecard
from copytrader.executor import Fill, PendingTx
from copytrader.parser import parse_swap, parse_token_outflow
from copytrader.rpc import RpcError
from copytrader.state import State
from fixtures import MINT, SOL, WALLET, buy_tx, make_tx, sell_tx, tb
from test_bot import NOW, FakeRpc, make_bot

FRIEND = "Friend11111111111111111111111111111111111111"
TOKENS = 5_000_000_000  # kolik tokenu trader koupil v buy_tx


class Rpc(FakeRpc):
    """FakeRpc se stránkováním (before), blockTime u podpisů, počítáním getTransaction
    a zůstatky tokenů tradera (getTokenAccountsByOwner)."""

    def __init__(self, history):
        super().__init__()
        self.history = history
        self.pages, self.fetched, self.balance_calls = [], [], 0
        self.balances: dict[str, int] = {}
        self.balance_error = None

    def signatures_for_address(self, address, limit=20, until=None, before=None):
        self.pages.append((limit, until, before))
        sigs = [s for s, _ in self.history]
        start = sigs.index(until) + 1 if until else 0
        newer = list(reversed(sigs[start:]))
        if before:
            newer = newer[newer.index(before) + 1:]
        txs = dict(self.history)
        return [{"signature": s, "err": None, "blockTime": txs[s].get("blockTime")} for s in newer[:limit]]

    def get_transaction(self, sig):
        self.fetched.append(sig)
        return super().get_transaction(sig)

    def get_token_balance(self, owner, mint, retries=None):
        self.balance_calls += 1
        if self.balance_error:
            raise self.balance_error
        return self.balances[mint]


def setup(tmp_path, **cfg):
    """Testy stránkování dávají desítkám podpisů stejný blockTime – to by byla záplava
    (flood_max_sig_per_min), proto ji vypínají; zahlcení má vlastní testy (test_traders.py)."""
    bot, old, state, jup, notes = make_bot(tmp_path, **cfg)
    rpc = Rpc(old.history)
    bot.rpc = rpc
    return bot, rpc, state, jup, notes


def noise_tx(sig, block_time=NOW):
    """Transakce tradera, která není obchod (např. jen poplatek)."""
    return make_tx(10 * SOL, 10 * SOL - 5000, sig=sig, block_time=block_time)


def transfer_tx(pre, moved, sig="t1", block_time=NOW):
    """Trader pošle `moved` tokenu jiné peněžence, nic nedostane."""
    return make_tx(10 * SOL, 10 * SOL - 5000,
                   pre_tokens=[tb(2, MINT, WALLET, pre)],
                   post_tokens=[tb(2, MINT, WALLET, pre - moved), tb(4, MINT, FRIEND, moved)],
                   sig=sig, block_time=block_time)


def copy_buy(bot, rpc, state):
    rpc.add(buy_tx(2.0, TOKENS, sig="b1"))
    bot.poll_once()
    return state.positions[MINT]


def later(bot, seconds=300):
    bot.now = lambda: NOW + seconds


# --- A: stránkování -----------------------------------------------------------

def test_catch_up_reads_all_pages_oldest_first(tmp_path, monkeypatch):
    monkeypatch.setattr(botmod, "SIGNATURE_PAGE", 25)
    bot, rpc, state, _, notes = setup(tmp_path, flood_max_sig_per_min=0)
    sigs = [f"n{i:02d}" for i in range(60)]
    for s in sigs:
        rpc.add(noise_tx(s))
    bot.poll_once()
    assert [p[2] for p in rpc.pages] == [None, "n35", "n10"]  # 25 + 25 + 10
    assert rpc.fetched == sigs  # od nejstarší
    assert state.last_signatures[WALLET] == "n59"
    assert not any("nedohledány" in m for m in notes.messages)


def test_catch_up_uses_large_pages_by_default(tmp_path):
    bot, rpc, state, _, _ = setup(tmp_path)
    rpc.add(noise_tx("n1"))
    bot.poll_once()
    assert rpc.pages == [(100, "old", None)]


def test_page_cap_notifies_and_reconciles(tmp_path, monkeypatch):
    monkeypatch.setattr(botmod, "SIGNATURE_PAGE", 25)
    bot, rpc, state, _, notes = setup(tmp_path, catchup_max_pages=2, flood_max_sig_per_min=0)
    copy_buy(bot, rpc, state)
    later(bot)
    for i in range(60):
        rpc.add(noise_tx(f"n{i:02d}", block_time=NOW + 300))
    rpc.balances[MINT] = 0  # prodej se ztratil v mezeře
    bot.poll_once()
    assert len(rpc.pages) == 1 + 2  # první kopie + 2 stránky (strop)
    assert rpc.fetched[-50:] == [f"n{i:02d}" for i in range(10, 60)]
    assert state.last_signatures[WALLET] == "n59"
    assert any("víc než 50 nových transakcí" in m and "Kontroluji" in m for m in notes.messages)
    assert MINT not in state.positions  # kontrola zůstatku pozici zavřela
    assert state.trader_stats["orangie"].missed_exits == 1


def test_page_cap_without_exposure_only_logs(tmp_path, monkeypatch):
    monkeypatch.setattr(botmod, "SIGNATURE_PAGE", 25)
    bot, rpc, state, _, notes = setup(tmp_path, catchup_max_pages=1)
    for i in range(30):
        rpc.add(noise_tx(f"n{i:02d}"))
    bot.poll_once()
    assert state.last_signatures[WALLET] == "n29"
    assert not any("nedohledány" in m for m in notes.messages)
    assert rpc.balance_calls == 0


# --- B: staré transakce bez naší pozice ----------------------------------------

def test_old_txs_without_exposure_are_not_fetched(tmp_path):
    bot, rpc, state, _, notes = setup(tmp_path)
    rpc.add(buy_tx(2.0, TOKENS, sig="b_old", block_time=NOW - 3600))
    rpc.add(noise_tx("n_old", block_time=NOW - 600))
    bot.poll_once()
    assert rpc.fetched == []
    assert bot.skipped_old == 2
    assert state.last_signatures[WALLET] == "n_old"
    assert state.positions == {}


def test_old_sell_with_exposure_is_still_copied(tmp_path):
    bot, rpc, state, _, _ = setup(tmp_path)
    copy_buy(bot, rpc, state)
    rpc.add(sell_tx(TOKENS, TOKENS, 2.0, sig="s_old", block_time=NOW - 3600))
    bot.poll_once()
    assert "s_old" in rpc.fetched
    assert MINT not in state.positions


# --- C: převod / výměna mimo SOL/USDC -----------------------------------------

def test_parse_token_outflow():
    tx = transfer_tx(1000, 400)
    assert parse_swap(tx, WALLET) is None
    assert parse_token_outflow(tx, WALLET, {MINT}) == [(MINT, pytest.approx(0.4), 600, 6)]
    assert parse_token_outflow(tx, WALLET, {"Jiny1111"}) == []
    assert parse_token_outflow(transfer_tx(1000, 400) | {"meta": dict(tx["meta"], err={"x": 1})},
                               WALLET, {MINT}) == []


def test_parse_swap_reports_trader_balance_after():
    assert parse_swap(buy_tx(2.0, 700, pre_tokens=300), WALLET).trader_balance_after == 1000
    assert parse_swap(sell_tx(1000, 400, 1.0), WALLET).trader_balance_after == 600


def test_transfer_out_of_everything_sells_everything(tmp_path):
    bot, rpc, state, _, notes = setup(tmp_path)
    copy_buy(bot, rpc, state)
    rpc.add(transfer_tx(TOKENS, TOKENS))
    bot.poll_once()
    assert MINT not in state.positions
    assert any("poslal 100 %" in m and "bez prodeje" in m for m in notes.messages)
    assert "přesunul/vyměnil mimo SOL/USDC" in (tmp_path / "trades.csv").read_text()


def test_transfer_out_of_part_sells_same_share_once(tmp_path):
    bot, rpc, state, _, notes = setup(tmp_path)
    pos = copy_buy(bot, rpc, state)
    before = pos.token_raw
    rpc.add(transfer_tx(TOKENS, TOKENS * 2 // 5))  # 40 %
    bot.poll_once()
    pos = state.positions[MINT]
    assert pos.token_raw == before - int(before * 0.4)
    assert pos.trader_token_raw == TOKENS * 3 // 5
    assert "t1" in pos.trader_sell_sigs
    # po restartu se stejná transakce přečte znovu – podruhé se neprodává
    state.last_signatures[WALLET] = "b1"
    bot.poll_once()
    assert state.positions[MINT].token_raw == before - int(before * 0.4)


def test_outflow_paper_price_never_uses_trader_price(tmp_path):
    bot, rpc, state, jup, _ = setup(tmp_path)
    copy_buy(bot, rpc, state)
    jup.down = True
    rpc.add(transfer_tx(TOKENS, TOKENS))
    bot.poll_once()
    row = (tmp_path / "trades.csv").read_text().splitlines()[-1]
    assert ",cost," in row  # zavřeno za nákupní cenu, ne za „cenu“ 0 SOL


def test_unrelated_token_moves_are_ignored(tmp_path):
    bot, rpc, state, _, _ = setup(tmp_path)
    copy_buy(bot, rpc, state)
    other = "Other11111111111111111111111111111111111pump"
    rpc.add(make_tx(10 * SOL, 10 * SOL - 5000, pre_tokens=[tb(2, other, WALLET, 100)],
                    post_tokens=[tb(4, other, FRIEND, 100)], sig="t_other"))
    bot.poll_once()
    assert state.positions[MINT].token_raw > 0
    assert state.positions[MINT].trader_sell_sigs == []


# --- D: kontrola zůstatku tradera ---------------------------------------------

def test_buy_stores_trader_balance(tmp_path):
    bot, rpc, state, _, _ = setup(tmp_path)
    assert copy_buy(bot, rpc, state).trader_token_raw == TOKENS


def test_reconcile_zero_balance_exits(tmp_path):
    bot, rpc, state, _, notes = setup(tmp_path)
    copy_buy(bot, rpc, state)
    later(bot)
    rpc.balances[MINT] = 0
    assert bot.reconcile_trader(bot.traders[0]) == 1
    assert MINT not in state.positions
    assert state.trader_stats["orangie"].missed_exits == 1
    assert any("už drží jen 0 %" in m and "prodávám stejný podíl" in m for m in notes.messages)
    assert "prodej jsme nezachytili" in (tmp_path / "trades.csv").read_text()


def test_reconcile_partial_drop_sells_same_share_and_late_sell_is_not_doubled(tmp_path):
    bot, rpc, state, _, _ = setup(tmp_path)
    pos = copy_buy(bot, rpc, state)
    before = pos.token_raw
    later(bot)
    rpc.balances[MINT] = TOKENS * 3 // 5  # o 40 % méně, prodej zatím v historii není
    bot.reconcile_trader(bot.traders[0])
    pos = state.positions[MINT]
    assert pos.token_raw == before - int(before * 0.4)
    # prodej se v historii objeví až teď – už je prodaný, podruhé ne
    rpc.add(sell_tx(TOKENS, TOKENS * 2 // 5, 1.0, sig="s_late", block_time=NOW + 290))
    bot.poll_once()
    assert state.positions[MINT].token_raw == before - int(before * 0.4)
    # další (nový) prodej se kopíruje normálně
    rpc.add(sell_tx(TOKENS * 3 // 5, TOKENS * 3 // 5, 1.0, sig="s_rest", block_time=NOW + 295))
    bot.poll_once()
    assert MINT not in state.positions


def test_small_drop_waits(tmp_path):
    bot, rpc, state, _, _ = setup(tmp_path)
    pos = copy_buy(bot, rpc, state)
    later(bot)
    rpc.balances[MINT] = TOKENS * 9 // 10
    assert bot.reconcile_trader(bot.traders[0]) == 0
    assert state.positions[MINT].token_raw == pos.token_raw
    assert state.trader_stats["orangie"].missed_exits == 0


def test_seen_sell_does_not_trigger_reconcile(tmp_path):
    bot, rpc, state, _, notes = setup(tmp_path)
    copy_buy(bot, rpc, state)
    rpc.add(sell_tx(TOKENS, TOKENS // 2, 1.0, sig="s1"))
    bot.poll_once()
    left = state.positions[MINT].token_raw
    later(bot)
    rpc.balances[MINT] = TOKENS // 2
    assert bot.reconcile_trader(bot.traders[0]) == 0
    assert state.positions[MINT].token_raw == left
    assert state.trader_stats["orangie"].missed_exits == 0
    assert not any("už drží jen" in m for m in notes.messages)


def test_reconcile_polls_trader_first(tmp_path):
    """Prodej, který už v historii je, se zkopíruje jako prodej – ne jako zmeškaný."""
    bot, rpc, state, _, _ = setup(tmp_path)
    copy_buy(bot, rpc, state)
    later(bot)
    rpc.add(sell_tx(TOKENS, TOKENS, 1.0, sig="s1", block_time=NOW + 200))
    rpc.balances[MINT] = 0
    assert bot.reconcile_trader(bot.traders[0]) == 0
    assert MINT not in state.positions
    assert state.trader_stats["orangie"].missed_exits == 0


def test_add_on_buy_refreshes_balance_before_skip(tmp_path):
    bot, rpc, state, _, _ = setup(tmp_path)
    pos = copy_buy(bot, rpc, state)
    before = pos.token_raw
    rpc.add(buy_tx(2.0, TOKENS, sig="b2", pre_tokens=TOKENS))  # přikoupil, „tento token už držíme“
    bot.poll_once()
    assert state.positions[MINT].trader_token_raw == 2 * TOKENS
    later(bot)
    rpc.balances[MINT] = TOKENS  # prodal přikoupené (polovinu) jinde
    assert bot.reconcile_trader(bot.traders[0]) == 1
    assert state.positions[MINT].token_raw == before - before // 2


def test_reconcile_skips_young_pending_and_exiting_positions(tmp_path):
    bot, rpc, state, _, _ = setup(tmp_path)
    pos = copy_buy(bot, rpc, state)
    rpc.balances[MINT] = 0
    assert bot.reconcile_trader(bot.traders[0]) == 0  # pozice je mladší než 120 s
    later(bot)
    pos.pending_sig = "sigP"
    assert bot.reconcile_trader(bot.traders[0]) == 0
    pos.pending_sig, pos.exit_requested = None, True
    assert bot.reconcile_trader(bot.traders[0]) == 0
    assert rpc.balance_calls == 0
    assert state.trader_stats["orangie"].missed_exits == 0


def test_reconcile_unsupported_rpc_is_quiet_and_backs_off(tmp_path):
    bot, rpc, state, _, notes = setup(tmp_path)
    copy_buy(bot, rpc, state)
    later(bot)
    rpc.balance_error = RpcError("getTokenAccountsByOwner selhalo: HTTP 403", unsupported=True)
    assert bot.reconcile_trader(bot.traders[0]) == 0
    assert bot.reconcile_trader(bot.traders[0]) == 0
    assert rpc.balance_calls == 1  # na hodinu vypnuto
    assert MINT in state.positions
    later(bot, 300 + 3601)
    bot.reconcile_trader(bot.traders[0])
    assert rpc.balance_calls == 2


def test_reconcile_transient_rpc_error_keeps_position(tmp_path):
    bot, rpc, state, _, _ = setup(tmp_path)
    copy_buy(bot, rpc, state)
    later(bot)
    rpc.balance_error = RpcError("HTTP 429")
    assert bot.reconcile_trader(bot.traders[0]) == 0
    assert MINT in state.positions


def test_reconcile_report_only(tmp_path):
    bot, rpc, state, _, notes = setup(tmp_path, sell_on_leader_exit=False)
    pos = copy_buy(bot, rpc, state)
    later(bot)
    rpc.balances[MINT] = 0
    assert bot.reconcile_trader(bot.traders[0]) == 1
    assert state.positions[MINT].token_raw == pos.token_raw
    assert state.trader_stats["orangie"].missed_exits == 1
    assert any("Neprodávám" in m for m in notes.messages)
    assert bot.reconcile_trader(bot.traders[0]) == 0  # ohlásí jen jednou


def test_reconcile_off(tmp_path):
    bot, rpc, state, _, _ = setup(tmp_path, trader_reconcile_min=0)
    copy_buy(bot, rpc, state)
    later(bot)
    rpc.balances[MINT] = 0
    assert bot.reconcile_trader(bot.traders[0]) == 0
    assert rpc.balance_calls == 0


def test_old_position_without_baseline(tmp_path):
    bot, rpc, state, _, _ = setup(tmp_path)
    pos = copy_buy(bot, rpc, state)
    pos.trader_token_raw = None  # pozice ze starší verze bota
    later(bot)
    rpc.balances[MINT] = 123
    assert bot.reconcile_trader(bot.traders[0]) == 0
    assert state.positions[MINT].trader_token_raw == 123
    rpc.balances[MINT] = 0
    assert bot.reconcile_trader(bot.traders[0]) == 1
    assert MINT not in state.positions


def test_pending_buy_keeps_trader_balance(tmp_path):
    bot, rpc, state, _, _ = setup(tmp_path)

    def pending_buy(signal, lamports):
        raise PendingTx("sigB", "nákup zatím nepotvrzen")
    bot.executor.buy = pending_buy
    rpc.add(buy_tx(2.0, TOKENS, sig="b1"))
    bot.poll_once()
    assert state.pending_buys["sigB"]["trader_balance_after"] == TOKENS
    rpc.add(buy_tx(2.0, TOKENS, sig="b2", pre_tokens=TOKENS))  # přikoupil, než se náš nákup potvrdil
    bot.poll_once()
    assert state.pending_buys["sigB"]["trader_balance_after"] == 2 * TOKENS
    bot.executor.resolve_pending_buy = lambda info: Fill(250_000_000, 0.1, "chain", "sigB")
    bot.resolve_pending_buys()
    assert state.positions[MINT].trader_token_raw == 2 * TOKENS


def test_old_state_without_new_fields_loads(tmp_path):
    (tmp_path / "state.json").write_text(json.dumps({
        "positions": {MINT: {"mint": MINT, "trader": "orangie", "token_raw": 10, "decimals": 6,
                             "cost_sol": 0.1, "opened_at": 1.0}},
        "trader_stats": {"orangie": {"copied": 1}},
    }))
    state = State.load(tmp_path, 1.0)
    assert state.positions[MINT].trader_token_raw is None
    assert state.positions[MINT].reconciled_balance is None
    assert state.trader_stats["orangie"].missed_exits == 0


def test_scorecard_shows_missed_exits(tmp_path, capsys):
    bot, rpc, state, _, _ = setup(tmp_path)
    state.score("orangie").missed_exits = 2
    print_scorecard(bot.cfg, state)
    out = capsys.readouterr().out
    assert "zmešk." in out
    assert out.strip().splitlines()[-1].split()[-2] == "2"


def test_run_loop_reconciles(tmp_path, monkeypatch):
    bot, rpc, state, _, _ = setup(tmp_path, use_websocket=False)
    calls = []
    monkeypatch.setattr(bot, "reconcile_all", lambda: calls.append(1) or bot.stop.set())
    monkeypatch.setattr(botmod.time, "sleep", lambda s: None)
    bot.run_forever()
    assert calls == [1]


# --- opravy z revize: kontrola zůstatku ----------------------------------------

def test_failed_partial_reconcile_sell_is_retried(tmp_path):
    """Částečný prodej po kontrole zůstatku selže: další kontrola ho zopakuje (bez nového
    hlášení a bez dalšího „zmešk.“) a hláška neslibuje nic, co se nestane."""
    bot, rpc, state, jup, notes = setup(tmp_path)
    pos = copy_buy(bot, rpc, state)
    before = pos.token_raw
    later(bot)
    rpc.balances[MINT] = TOKENS // 2  # prodal polovinu jinde
    jup.down = True
    assert bot.reconcile_trader(bot.traders[0]) == 1
    pos = state.positions[MINT]
    assert pos.token_raw == before
    assert pos.trader_token_raw == TOKENS  # základ se neposunul – prodej neproběhl
    assert any("se nepovedl" in m and "další kontrole zůstatku" in m for m in notes.messages)
    assert not any("Vlastní výstup" in m for m in notes.messages)
    jup.down = False
    later(bot, 300 + 3600)
    bot.check_exits()
    bot.reconcile_trader(bot.traders[0])
    pos = state.positions[MINT]
    assert pos.token_raw == before - before // 2
    assert pos.trader_token_raw == TOKENS // 2
    assert state.trader_stats["orangie"].missed_exits == 1  # opakovaný pokus se nepočítá znovu
    assert sum("už drží jen" in m for m in notes.messages) == 1


def test_failed_partial_reconcile_sell_lets_real_sell_through(tmp_path):
    """Když prodej po kontrole selže, skutečný prodej tradera, který dorazí později, se kopíruje."""
    bot, rpc, state, jup, _ = setup(tmp_path)
    pos = copy_buy(bot, rpc, state)
    before = pos.token_raw
    later(bot)
    rpc.balances[MINT] = TOKENS // 2
    jup.down = True
    bot.reconcile_trader(bot.traders[0])
    jup.down = False
    rpc.add(sell_tx(TOKENS, TOKENS // 2, 1.0, sig="s_late", block_time=NOW + 290))
    bot.poll_once()
    pos = state.positions[MINT]
    assert pos.token_raw == before - before // 2
    assert pos.trader_token_raw == TOKENS // 2
    assert pos.reconcile_retry_balance is None
    later(bot, 600)
    assert bot.reconcile_trader(bot.traders[0]) == 0  # už prodáno, podruhé ne
    assert state.positions[MINT].token_raw == before - before // 2


def test_partial_reconcile_unexpected_error_keeps_baseline(tmp_path):
    bot, rpc, state, _, notes = setup(tmp_path)
    pos = copy_buy(bot, rpc, state)
    before = pos.token_raw
    later(bot)
    rpc.balances[MINT] = TOKENS // 2

    def broken_sell(pos, amount, signal):
        raise RpcError("HTTP 500")
    real_sell, bot.executor.sell = bot.executor.sell, broken_sell
    assert bot.reconcile_trader(bot.traders[0]) == 1
    assert state.positions[MINT].trader_token_raw == TOKENS
    assert any("se nepovedl" in m for m in notes.messages)
    bot.executor.sell = real_sell
    later(bot, 300 + 3600)
    bot.reconcile_trader(bot.traders[0])
    assert state.positions[MINT].token_raw == before - before // 2


def test_page_cap_on_public_rpc_asks_for_manual_check(tmp_path, monkeypatch):
    monkeypatch.setattr(botmod, "SIGNATURE_PAGE", 25)
    bot, rpc, state, _, notes = setup(tmp_path, catchup_max_pages=2, flood_max_sig_per_min=0)
    copy_buy(bot, rpc, state)
    later(bot)
    for i in range(60):
        rpc.add(noise_tx(f"n{i:02d}", block_time=NOW + 300))
    rpc.balance_error = RpcError("getTokenAccountsByOwner selhalo: HTTP 403", unsupported=True)
    bot.poll_once()
    assert MINT in state.positions
    assert any("zkontroluj ručně" in m and "Helius" in m and "Meme…pump" in m for m in notes.messages)


def test_page_cap_with_reconcile_off_does_not_promise_check(tmp_path, monkeypatch):
    monkeypatch.setattr(botmod, "SIGNATURE_PAGE", 25)
    bot, rpc, state, _, notes = setup(tmp_path, catchup_max_pages=2, trader_reconcile_min=0, flood_max_sig_per_min=0)
    copy_buy(bot, rpc, state)
    later(bot)
    for i in range(60):
        rpc.add(noise_tx(f"n{i:02d}", block_time=NOW + 300))
    bot.poll_once()
    assert rpc.balance_calls == 0
    msg = next(m for m in notes.messages if "nedohledány" in m)
    assert "Kontroluji" not in msg
    assert "zkontroluj ručně" in msg and "trader_reconcile_min" in msg


def test_late_add_on_buy_and_sell_after_reconcile_are_not_sold_again(tmp_path):
    """Přikoupení i prodej proběhly před kontrolou zůstatku, v historii se objevily až po ní:
    zůstatek z kontroly je už obsahuje – nic dalšího neprodat."""
    bot, rpc, state, _, _ = setup(tmp_path)
    pos = copy_buy(bot, rpc, state)
    before = pos.token_raw
    later(bot)
    rpc.balances[MINT] = TOKENS // 2  # +T, pak -1.5T: drží 0.5T
    bot.reconcile_trader(bot.traders[0])
    assert state.positions[MINT].token_raw == before - before // 2
    rpc.add(buy_tx(2.0, TOKENS, sig="b_late", pre_tokens=TOKENS, block_time=NOW + 280))
    rpc.add(sell_tx(2 * TOKENS, TOKENS * 3 // 2, 1.0, sig="s_late", block_time=NOW + 285))
    bot.poll_once()
    pos = state.positions[MINT]
    assert pos.token_raw == before - before // 2
    assert pos.trader_token_raw == TOKENS // 2
    assert "s_late" in pos.trader_sell_sigs
    # nový prodej po kontrole se kopíruje normálně
    later(bot, 400)
    rpc.add(sell_tx(TOKENS // 2, TOKENS // 2, 1.0, sig="s_new", block_time=NOW + 390))
    bot.poll_once()
    assert MINT not in state.positions


def test_sell_after_reconcile_is_copied_even_above_reconciled_level(tmp_path):
    """Dedupe podle času, ne podle úrovně zůstatku: nový prodej po kontrole se kopíruje, i když
    trader mezitím (bez viditelného obchodu) tokeny dostal a skončí výš než při kontrole."""
    bot, rpc, state, _, _ = setup(tmp_path)
    pos = copy_buy(bot, rpc, state)
    before = pos.token_raw
    later(bot)
    rpc.balances[MINT] = TOKENS // 2
    bot.reconcile_trader(bot.traders[0])
    left = state.positions[MINT].token_raw
    assert left == before - before // 2
    later(bot, 400)
    rpc.add(sell_tx(2 * TOKENS, TOKENS, 1.0, sig="s_new", block_time=NOW + 390))  # 2T -> T, 50 %
    bot.poll_once()
    assert state.positions[MINT].token_raw == left - left // 2


def test_old_state_with_reconciled_balance_still_dedupes(tmp_path):
    """state.json ze starší verze (reconciled_balance bez času) – dedupe podle úrovně zůstává."""
    bot, rpc, state, _, _ = setup(tmp_path)
    pos = copy_buy(bot, rpc, state)
    pos.trader_token_raw, pos.reconciled_balance = TOKENS // 2, TOKENS // 2
    left = pos.token_raw
    rpc.add(sell_tx(TOKENS, TOKENS // 2, 1.0, sig="s_late"))
    bot.poll_once()
    assert state.positions[MINT].token_raw == left
