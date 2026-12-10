import base64

import pytest

from copytrader.bot import CopyBot
from copytrader.config import Config, Trader
from copytrader.executor import LiveExecutor, PaperExecutor
from copytrader.jupiter import JupiterError
from copytrader.state import State
from fixtures import MINT, WALLET, buy_tx, sell_tx

NOW = 1_000_010


class FakeRpc:
    def __init__(self):
        self.history: list[tuple[str, dict]] = []  # (podpis, transakce), od nejstarší

    def add(self, tx):
        self.history.append((tx["transaction"]["signatures"][0], tx))

    def signatures_for_address(self, address, limit=20, until=None):
        sigs = [s for s, _ in self.history]
        start = sigs.index(until) + 1 if until else 0
        return [{"signature": s, "err": None} for s in reversed(sigs[start:])][:limit]

    def get_transaction(self, sig):
        return dict(self.history)[sig]

    mint_info: dict = {"mintAuthority": None, "freezeAuthority": None, "decimals": 6}

    def get_account_info(self, address, retries=None):
        return {"data": {"parsed": {"type": "mint", "info": self.mint_info}}}

    holders = None  # None = jako veřejné RPC: indexované dotazy nejdou

    def token_holders(self, mint):
        from copytrader.rpc import RpcError

        if self.holders is None:
            raise RpcError("getTokenLargestAccounts selhalo: HTTP 403", unsupported=True)
        return self.holders


class FakeJupiter:
    """Cena: 1 token (6 desetinných míst) = `price` SOL."""

    def __init__(self, price=0.0004, impact="0.01", down=False):
        self.price, self.impact, self.down = price, impact, down

    def quote_buy(self, mint, lamports, slippage):
        if self.down:
            raise JupiterError("down")
        tokens = lamports / 1e9 / self.price
        return {"outAmount": str(int(tokens * 1e6)), "priceImpactPct": self.impact}

    def sol_price_usd(self):
        if self.down:
            raise JupiterError("down")
        return 200.0

    def quote_sell(self, mint, token_raw, slippage):
        if self.down:
            raise JupiterError("down")
        return {"outAmount": str(int(token_raw / 1e6 * self.price * 1e9)), "priceImpactPct": "0"}


class Silent:
    def __init__(self):
        self.messages = []

    def send(self, text):
        self.messages.append(text)


def make_bot(tmp_path, jup=None, dex=None, **cfg_overrides):
    # starší testy kupují pořád stejný token – ochrany proti tomu mají vlastní testy (test_guards.py)
    cfg_overrides.setdefault("rebuy_cooldown_min", 0)
    cfg_overrides.setdefault("trader_reentry_block_min", 0)
    cfg_overrides.setdefault("max_quick_dumps", 0)
    cfg_overrides.setdefault("paper_tx_cost_sol", 0)  # přesné P/L ve starších testech
    cfg_overrides.setdefault("paper_fill_delay_sec", 0)  # zpožděné plnění papíru má vlastní testy (test_ledger.py)
    cfg_overrides.setdefault("max_drawdown_pct", 0)
    # starší testy počítají s pevnými 0.1 SOL na nákup a 5 SOL na papíře; procenta mají test_sizing.py
    cfg_overrides.setdefault("position_pct", 0)
    cfg_overrides.setdefault("max_total_pct", 0)
    cfg_overrides.setdefault("paper_start_sol", 5.0)
    cfg_overrides.setdefault("max_open_positions", 10)
    cfg_overrides.setdefault("sol_reserve", 0.02)
    cfg_overrides.setdefault("max_daily_loss_sol", 0.3)
    cfg_overrides.setdefault("trader_max_loss_sol", 0.3)
    cfg = Config(
        traders=[Trader("orangie", WALLET)],
        state_dir=str(tmp_path),
        buy_amount_sol=0.1,
        min_trader_buy_sol=0.5,
        **cfg_overrides,
    )
    rpc = FakeRpc()
    state = State.load(tmp_path, cfg.paper_start_sol)
    jup = jup or FakeJupiter()
    notifier = Silent()
    bot = CopyBot(cfg, rpc, PaperExecutor(cfg, jup, state), state, notifier, now=lambda: NOW, dex=dex)
    rpc.add(sell_tx(10, 10, 0.01, sig="old"))  # stará historie – nesmí se kopírovat
    bot.poll_once()
    return bot, rpc, state, jup, notifier


def test_first_poll_does_not_replay_history(tmp_path):
    bot, rpc, state, _, _ = make_bot(tmp_path)
    assert state.last_signatures[WALLET] == "old"
    assert state.positions == {}


def test_copy_buy_then_partial_and_full_sell(tmp_path):
    bot, rpc, state, jup, notes = make_bot(tmp_path)

    rpc.add(buy_tx(2.0, 5_000_000_000, sig="b1"))
    bot.poll_once()
    pos = state.positions[MINT]
    assert pos.trader == "orangie"
    assert pos.cost_sol == pytest.approx(0.1)
    assert pos.token_amount == pytest.approx(250)  # 0.1 SOL / 0.0004
    assert state.paper_sol_balance == pytest.approx(4.9)

    jup.price = 0.0008  # cena se zdvojnásobila
    rpc.add(sell_tx(5_000_000_000, 2_500_000_000, 2.0, sig="s1"))  # trader prodal 50 %
    bot.poll_once()
    pos = state.positions[MINT]
    assert pos.token_amount == pytest.approx(125)
    assert pos.cost_sol == pytest.approx(0.05)
    assert state.realized_pnl_sol == pytest.approx(0.05)

    rpc.add(sell_tx(2_500_000_000, 2_500_000_000, 2.0, sig="s2"))  # zbytek
    bot.poll_once()
    assert MINT not in state.positions
    assert state.realized_pnl_sol == pytest.approx(0.1)
    assert state.paper_sol_balance == pytest.approx(5.1)
    assert (tmp_path / "trades.csv").read_text().count("\n") == 4  # hlavička + 3 obchody

    # stav přežije restart
    again = State.load(tmp_path, 5.0)
    assert again.realized_pnl_sol == pytest.approx(0.1)
    assert again.last_signatures[WALLET] == "s2"


def test_small_trader_buy_skipped(tmp_path):
    bot, rpc, state, _, notes = make_bot(tmp_path)
    rpc.add(buy_tx(0.2, 1000, sig="tiny"))
    bot.poll_once()
    assert state.positions == {}
    assert any("Nekopíruji" in m for m in notes.messages)


def test_stale_buy_skipped(tmp_path):
    bot, rpc, state, _, _ = make_bot(tmp_path)
    rpc.add(buy_tx(2.0, 1000, sig="late", block_time=NOW - 300))
    bot.poll_once()
    assert state.positions == {}


def test_high_price_impact_skipped(tmp_path):
    bot, rpc, state, _, _ = make_bot(tmp_path, jup=FakeJupiter(impact="0.4"))
    rpc.add(buy_tx(2.0, 1000, sig="b1"))
    bot.poll_once()
    assert state.positions == {}


def test_exposure_limits(tmp_path):
    bot, rpc, state, _, _ = make_bot(tmp_path, max_total_sol=0.15)
    rpc.add(buy_tx(2.0, 1000, sig="b1"))
    bot.poll_once()
    assert len(state.positions) == 1
    rpc.add(buy_tx(2.0, 1000, sig="b2", pre_tokens=1000))  # stejný token znovu
    bot.poll_once()
    assert len(state.positions) == 1
    assert state.paper_sol_balance == pytest.approx(4.9)


def test_sell_of_token_we_dont_hold_is_ignored(tmp_path):
    bot, rpc, state, _, notes = make_bot(tmp_path)
    rpc.add(sell_tx(1000, 1000, 1.0, sig="s1"))
    bot.poll_once()
    assert state.realized_pnl_sol == 0
    assert notes.messages == []


def test_paper_falls_back_to_trader_price_when_jupiter_down(tmp_path):
    bot, rpc, state, _, _ = make_bot(tmp_path, jup=FakeJupiter(down=True))
    rpc.add(buy_tx(2.0, 5_000_000_000, sig="b1"))  # trader: 0.0004 SOL/token
    bot.poll_once()
    assert state.positions[MINT].token_amount == pytest.approx(250)


def test_live_executor_signs_jupiter_transaction():
    """Ověří, že podepisování transakce ze Jupiteru funguje (bez sítě)."""
    from solders.hash import Hash
    from solders.keypair import Keypair
    from solders.message import MessageV0
    from solders.signature import Signature
    from solders.system_program import TransferParams, transfer
    from solders.transaction import VersionedTransaction

    kp = Keypair()
    ix = transfer(TransferParams(from_pubkey=kp.pubkey(), to_pubkey=Keypair().pubkey(), lamports=1))
    msg = MessageV0.try_compile(kp.pubkey(), [ix], [], Hash.default())
    unsigned = VersionedTransaction.populate(msg, [Signature.default()])
    sent = {}

    class Jup:
        def swap_transaction(self, quote, pubkey, fee):
            assert pubkey == str(kp.pubkey())
            return base64.b64encode(bytes(unsigned)).decode()

    class Rpc:
        def send_transaction(self, b64):
            sent["tx"] = VersionedTransaction.from_bytes(base64.b64decode(b64))
            return "sigX"

        def wait_for_status(self, sig):
            return "ok"

    cfg = Config(mode="live", private_key=str(kp))
    ex = LiveExecutor(cfg, Jup(), Rpc())
    assert ex.pubkey == str(kp.pubkey())
    sig, confirmed = ex._execute({})
    assert confirmed and sig == str(sent["tx"].signatures[0])  # podpis známe i bez odpovědi RPC
    assert all(sent["tx"].verify_with_results())


def test_live_execute_survives_rpc_errors_after_signing():
    """RPC chyba po odeslání nesmí ztratit podpis – transakce mohla projít."""
    from solders.hash import Hash
    from solders.keypair import Keypair
    from solders.message import MessageV0
    from solders.signature import Signature
    from solders.system_program import TransferParams, transfer
    from solders.transaction import VersionedTransaction
    from copytrader.rpc import RpcError

    kp = Keypair()
    ix = transfer(TransferParams(from_pubkey=kp.pubkey(), to_pubkey=Keypair().pubkey(), lamports=1))
    unsigned = VersionedTransaction.populate(MessageV0.try_compile(kp.pubkey(), [ix], [], Hash.default()),
                                             [Signature.default()])

    class Jup:
        def swap_transaction(self, quote, pubkey, fee):
            return base64.b64encode(bytes(unsigned)).decode()

    class Rpc:
        def send_transaction(self, b64):
            raise RpcError("sendTransaction selhalo: HTTP 503")

        def wait_for_status(self, sig):
            raise RpcError("getSignatureStatuses selhalo: HTTP 429")

    sig, confirmed = LiveExecutor(Config(mode="live", private_key=str(kp)), Jup(), Rpc())._execute({})
    assert len(sig) > 60 and confirmed is False


def test_skip_when_price_ran_far_above_trader(tmp_path):
    # trader koupil za 0.0004 SOL/token, teď stojí 0.0006 (+50 %) -> nad limitem 30 %
    bot, rpc, state, jup, notes = make_bot(tmp_path, jup=FakeJupiter(price=0.0006))
    rpc.add(buy_tx(2.0, 5_000_000_000, sig="b1"))
    bot.poll_once()
    assert state.positions == {}
    assert any("o 50 % výš" in m for m in notes.messages)


def test_buy_when_premium_small_and_reported(tmp_path):
    bot, rpc, state, jup, notes = make_bot(tmp_path, jup=FakeJupiter(price=0.00044))  # +10 %
    rpc.add(buy_tx(2.0, 5_000_000_000, sig="b1"))
    bot.poll_once()
    assert MINT in state.positions
    assert any("+10 % oproti traderovi" in m for m in notes.messages)


def test_premium_for_trader_paying_usdc(tmp_path):
    """Trader platí USDC: 400 USDC za 5000 tokenů = 0.08 $/token = 0.0004 SOL při SOL=200 $."""
    from copytrader.executor import PaperExecutor
    from copytrader.parser import SwapSignal

    cfg = Config(state_dir=str(tmp_path))
    ex = PaperExecutor(cfg, FakeJupiter(price=0.0005), State.load(tmp_path, 5))
    sig = SwapSignal(side="buy", wallet=WALLET, mint=MINT, signature="x", block_time=NOW,
                     token_amount_raw=5_000_000_000, decimals=6, quote="USDC", quote_amount=400.0)
    assert ex.trader_price_sol(sig) == pytest.approx(0.0004)
    quote = FakeJupiter(price=0.0005).quote_buy(MINT, 100_000_000, 100)
    assert ex.entry_premium_pct(sig, 100_000_000, quote) == pytest.approx(25, abs=0.1)
