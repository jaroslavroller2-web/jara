import json

import pytest

from copytrader.__main__ import main
from copytrader.jupiter import JupiterError
from copytrader.rugcheck import mint_risks
from copytrader.state import State
from fixtures import MINT, WALLET, buy_tx, sell_tx
from test_bot import NOW, FakeJupiter, make_bot

TOKENS = 5_000_000_000  # 5000 tokenů po 6 desetinných místech


def mint(info=None, extensions=None, type_="mint"):
    info = {"mintAuthority": None, "freezeAuthority": None, "decimals": 6, **(info or {})}
    if extensions is not None:
        info["extensions"] = extensions
    return {"data": {"parsed": {"type": type_, "info": info}, "program": "spl-token"}}


# --- rug check: mint účet ---------------------------------------------------

def test_clean_pumpfun_style_mint():
    assert mint_risks(mint()) == []


def test_mint_and_freeze_authority_flagged():
    r = mint_risks(mint({"mintAuthority": "Abc", "freezeAuthority": "Def"}))
    assert any("dotisknout" in x for x in r) and any("zmrazit" in x for x in r)


@pytest.mark.parametrize("ext,expected", [
    ({"extension": "transferFeeConfig", "state": {"newerTransferFee": {"transferFeeBasisPoints": 500},
                                                   "olderTransferFee": {"transferFeeBasisPoints": 0}}}, "daň z převodu 5 %"),
    ({"extension": "permanentDelegate", "state": {"delegate": "X"}}, "trvalý delegát"),
    ({"extension": "transferHook", "state": {"programId": "P", "authority": None}}, "transfer hook"),
    ({"extension": "nonTransferable"}, "nejde převést"),
    ({"extension": "defaultAccountState", "state": {"accountState": "frozen"}}, "zmrazené"),
])
def test_dangerous_token2022_extensions(ext, expected):
    assert any(expected in x for x in mint_risks(mint(extensions=[ext])))


@pytest.mark.parametrize("ext", [
    {"extension": "transferFeeConfig", "state": {"newerTransferFee": {"transferFeeBasisPoints": 0},
                                                 "olderTransferFee": {"transferFeeBasisPoints": 0}}},
    {"extension": "permanentDelegate", "state": {"delegate": None}},
    {"extension": "transferHook", "state": {"programId": None}},
    {"extension": "metadataPointer", "state": {"authority": None}},
])
def test_harmless_extensions_pass(ext):
    assert mint_risks(mint(extensions=[ext])) == []


def test_not_a_mint():
    assert mint_risks(None) and mint_risks(mint(type_="account"))


# --- rug check a prodejnost v botovi ---------------------------------------

def buy(bot, rpc, sig="b1", block_time=1_000_000):
    rpc.add(buy_tx(2.0, TOKENS, sig=sig, block_time=block_time))
    bot.poll_once()


def test_bot_skips_rug_token_and_counts_skip(tmp_path):
    bot, rpc, state, _, notes = make_bot(tmp_path)
    rpc.mint_info = {"mintAuthority": "Dev", "freezeAuthority": None}
    buy(bot, rpc)
    assert state.positions == {}
    assert any("riziko rug: tvůrce může dotisknout" in m for m in notes.messages)
    assert state.trader_stats["orangie"].skipped == 1


def test_rug_checks_can_be_disabled(tmp_path):
    bot, rpc, state, _, _ = make_bot(tmp_path, rug_checks=False)
    rpc.mint_info = {"mintAuthority": "Dev"}
    buy(bot, rpc)
    assert MINT in state.positions


class TaxedJupiter(FakeJupiter):
    """Prodej vrací jen `keep` z férové ceny (daň / honeypot)."""

    def __init__(self, keep=1.0, sell_down=False, **kw):
        super().__init__(**kw)
        self.keep, self.sell_down = keep, sell_down

    def quote_sell(self, mint, token_raw, slippage):
        if self.sell_down:
            raise JupiterError("no route", transient=self.sell_down == "transient")
        q = super().quote_sell(mint, token_raw, slippage)
        return {**q, "outAmount": str(int(int(q["outAmount"]) * self.keep))}


def test_honeypot_without_sell_route_skipped(tmp_path):
    bot, rpc, state, _, notes = make_bot(tmp_path, jup=TaxedJupiter(sell_down=True))
    buy(bot, rpc)
    assert state.positions == {}
    assert any("nejde prodat zpět" in m for m in notes.messages)


def test_jupiter_outage_on_sell_quote_is_not_honeypot(tmp_path):
    bot, rpc, state, _, _ = make_bot(tmp_path, jup=TaxedJupiter(sell_down="transient"))
    buy(bot, rpc)
    assert MINT in state.positions


def test_paper_does_not_simulate_untradable_token(tmp_path):
    class NoRoute(FakeJupiter):
        def quote_buy(self, mint, lamports, slippage):
            raise JupiterError("HTTP 400 Could not find any route", transient=False)

    bot, rpc, state, _, notes = make_bot(tmp_path, jup=NoRoute())
    buy(bot, rpc)
    assert state.positions == {}
    assert any("Jupiter token nekoupí" in m for m in notes.messages)


def test_roundtrip_loss_over_limit_skipped(tmp_path):
    bot, rpc, state, _, notes = make_bot(tmp_path, jup=TaxedJupiter(keep=0.7))
    buy(bot, rpc)
    assert state.positions == {}
    assert any("okamžitý prodej by ztratil 30 %" in m for m in notes.messages)


def test_roundtrip_loss_under_limit_bought(tmp_path):
    bot, rpc, state, _, _ = make_bot(tmp_path, jup=TaxedJupiter(keep=0.9))
    buy(bot, rpc)
    assert MINT in state.positions


# --- denní limit a skóre traderů -------------------------------------------

def lose(bot, rpc, jup, n, block_time=1_000_000):
    """Zkopíruje nákup za 0.1 SOL a prodej za čtvrtinu ceny (ztráta 0.075 SOL)."""
    jup.price = 0.0004
    rpc.add(buy_tx(2.0, TOKENS, sig=f"b{n}", block_time=block_time))
    bot.poll_once()
    jup.price = 0.0001
    rpc.add(sell_tx(TOKENS, TOKENS, 0.5, sig=f"s{n}", block_time=block_time + 1))
    bot.poll_once()


def test_daily_loss_limit_stops_buys_until_next_day(tmp_path):
    bot, rpc, state, jup, notes = make_bot(tmp_path, max_daily_loss_sol=0.05, trader_max_loss_sol=0)
    lose(bot, rpc, jup, 1)
    assert state.daily_pnl_sol[bot.day()] == pytest.approx(-0.075)
    assert sum("Denní limit ztráty" in m for m in notes.messages) == 1

    jup.price = 0.0004
    buy(bot, rpc, sig="b2")
    assert state.positions == {}
    assert any("dnes už nekupuji" in m for m in notes.messages)

    bot.now = lambda: NOW + 86_400  # další den
    buy(bot, rpc, sig="b3", block_time=NOW + 86_400 - 5)
    assert MINT in state.positions


def test_sells_still_copied_after_daily_limit(tmp_path):
    bot, rpc, state, jup, _ = make_bot(tmp_path, max_daily_loss_sol=0.05, trader_max_loss_sol=0)
    buy(bot, rpc, sig="open")  # otevřená pozice před ztrátou
    state.add_daily_pnl(bot.day(), -1.0)
    rpc.add(sell_tx(TOKENS, TOKENS, 2.0, sig="close"))
    bot.poll_once()
    assert state.positions == {}


def test_scorecard_counts_wins_and_losses(tmp_path):
    bot, rpc, state, jup, _ = make_bot(tmp_path, trader_max_loss_sol=0, max_daily_loss_sol=0)
    buy(bot, rpc, sig="w")
    jup.price = 0.0008  # 2x
    rpc.add(sell_tx(TOKENS, TOKENS // 2, 1.0, sig="half"))
    rpc.add(sell_tx(TOKENS // 2, TOKENS // 2, 1.0, sig="rest"))
    bot.poll_once()
    lose(bot, rpc, jup, 2)
    s = state.trader_stats["orangie"]
    assert (s.copied, s.closed, s.wins) == (2, 2, 1)
    assert s.winrate == 0.5
    assert s.pnl_sol == pytest.approx(0.1 - 0.075)


def test_losing_trader_paused_but_sells_continue(tmp_path):
    bot, rpc, state, jup, notes = make_bot(tmp_path, trader_max_loss_sol=0.1, max_daily_loss_sol=0)
    lose(bot, rpc, jup, 1)
    assert "orangie" not in state.paused_traders  # -0.075 > -0.1
    jup.price = 0.0004
    buy(bot, rpc, sig="open")  # pozice otevřená před pozastavením
    lose_mint_free = state.positions.copy()
    assert lose_mint_free
    jup.price = 0.0001
    rpc.add(sell_tx(TOKENS, TOKENS, 0.5, sig="close"))
    bot.poll_once()
    assert "orangie" in state.paused_traders
    assert state.positions == {}  # prodej proběhl i když je pozastavený
    assert sum("Pozastavuji kopírování orangie" in m for m in notes.messages) == 1

    jup.price = 0.0004
    buy(bot, rpc, sig="after")
    assert state.positions == {}
    assert any("trader je pozastavený" in m for m in notes.messages)


def test_state_roundtrip_and_old_state_file(tmp_path):
    bot, rpc, state, jup, _ = make_bot(tmp_path, trader_max_loss_sol=0.05, max_daily_loss_sol=0)
    lose(bot, rpc, jup, 1)
    again = State.load(tmp_path, 5)
    assert again.trader_stats["orangie"].closed == 1
    assert "orangie" in again.paused_traders and again.daily_pnl_sol

    old = tmp_path / "old"
    old.mkdir()
    (old / "state.json").write_text(json.dumps({
        "last_signatures": {}, "paper_sol_balance": 4.0, "realized_pnl_sol": 0.1,
        "positions": {MINT: {"mint": MINT, "trader": "x", "token_raw": 1, "decimals": 6,
                             "cost_sol": 0.1, "opened_at": 1.0}},
    }))
    s = State.load(old, 5)
    assert s.positions[MINT].realized_pnl_sol == 0 and s.trader_stats == {} and s.paused_traders == {}


def test_unpause_cli_keeps_history_and_resets_loss_counter(tmp_path, capsys):
    bot, rpc, state, jup, _ = make_bot(tmp_path, trader_max_loss_sol=0.05, max_daily_loss_sol=0)
    lose(bot, rpc, jup, 1)
    cfg = tmp_path / "config.yaml"
    cfg.write_text(f"state_dir: {tmp_path}\ntraders:\n  - name: orangie\n    wallet: {WALLET}\n")
    main(["--config", str(cfg), "status"])
    out = capsys.readouterr().out
    assert "POZASTAVEN" in out and "-0.0750" in out
    main(["--config", str(cfg), "unpause", "orangie"])
    assert "orangie" in State.load(tmp_path, 5).paused_traders  # zatím jen požadavek
    bot.apply_requests()
    s = State.load(tmp_path, 5)
    assert "orangie" not in s.paused_traders
    assert s.trader_stats["orangie"].pnl_sol == pytest.approx(-0.075)
    assert s.trader_stats["orangie"].loss_base_sol == pytest.approx(-0.075)
