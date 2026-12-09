import pytest

from copytrader.parser import parse_swap
from fixtures import MINT, OTHER, SOL, USDC, WALLET, WSOL, buy_tx, make_tx, sell_tx, tb


def test_buy_with_native_sol():
    s = parse_swap(buy_tx(2.0, 5_000_000_000), WALLET)
    assert s.side == "buy"
    assert s.mint == MINT
    assert s.quote == "SOL"
    assert s.quote_amount == pytest.approx(2.0)  # poplatek se nepočítá
    assert s.token_amount_raw == 5_000_000_000
    assert s.token_amount == pytest.approx(5000)
    assert s.price_sol() == pytest.approx(2.0 / 5000)


def test_buy_through_wrapped_sol():
    # SOL se zabalí do WSOL a utratí; nativní SOL se změní jen o poplatek + rent
    tx = make_tx(
        10 * SOL,
        10 * SOL - 5000,
        pre_tokens=[tb(4, WSOL, WALLET, 3 * SOL, 9)],
        post_tokens=[tb(4, WSOL, WALLET, 0, 9), tb(2, MINT, WALLET, 1_000_000)],
    )
    s = parse_swap(tx, WALLET)
    assert s.side == "buy" and s.quote == "SOL"
    assert s.quote_amount == pytest.approx(3.0)


def test_partial_sell_fraction():
    s = parse_swap(sell_tx(pre_tokens=1000, sold=250, sol_received=0.8), WALLET)
    assert s.side == "sell"
    assert s.sell_fraction == pytest.approx(0.25)
    assert s.quote_amount == pytest.approx(0.8)


def test_full_sell():
    s = parse_swap(sell_tx(pre_tokens=1000, sold=1000, sol_received=3.0), WALLET)
    assert s.side == "sell" and s.sell_fraction == 1.0


def test_sell_into_usdc():
    tx = make_tx(
        10 * SOL,
        10 * SOL - 5000,
        pre_tokens=[tb(2, MINT, WALLET, 500), tb(5, USDC, WALLET, 0)],
        post_tokens=[tb(2, MINT, WALLET, 0), tb(5, USDC, WALLET, 120_000_000)],
    )
    s = parse_swap(tx, WALLET)
    assert s.side == "sell" and s.quote == "USDC"
    assert s.quote_amount == pytest.approx(120.0)
    assert s.sol_amount is None


def test_failed_transaction_ignored():
    tx = buy_tx(1.0, 100)
    tx["meta"]["err"] = {"InstructionError": [0, "Custom"]}
    assert parse_swap(tx, WALLET) is None


def test_token_transfer_without_payment_ignored():
    tx = make_tx(
        10 * SOL, 10 * SOL - 5000,
        pre_tokens=[tb(2, MINT, WALLET, 1000)],
        post_tokens=[tb(2, MINT, WALLET, 0), tb(3, MINT, OTHER, 1000)],
    )
    assert parse_swap(tx, WALLET) is None


def test_plain_sol_transfer_ignored():
    assert parse_swap(make_tx(10 * SOL, 5 * SOL), WALLET) is None


def test_wallet_not_in_transaction():
    assert parse_swap(buy_tx(1.0, 100), "SomeoneElse1111111111111111111111111111111") is None


def test_token_to_token_swap_ignored():
    other_mint = "Other11111111111111111111111111111111111pump"
    tx = make_tx(
        10 * SOL, 10 * SOL - 5000,
        pre_tokens=[tb(2, MINT, WALLET, 1000)],
        post_tokens=[tb(2, MINT, WALLET, 0), tb(3, other_mint, WALLET, 5000)],
    )
    assert parse_swap(tx, WALLET) is None


def test_usdc_sell_with_rent_refund_uses_usdc():
    # FOMO prodej za USDC zavře token účet a vrátí ~0.00134 SOL rentu – cena je USDC.
    tx = make_tx(
        10 * SOL,
        10 * SOL + 1_346_200,
        pre_tokens=[tb(2, MINT, WALLET, 9_684), tb(5, USDC, WALLET, 0)],
        post_tokens=[tb(5, USDC, WALLET, 554_728_000)],
        fee=0,
    )
    s = parse_swap(tx, WALLET)
    assert s.side == "sell" and s.quote == "USDC"
    assert abs(s.quote_amount - 554.728) < 1e-6 and s.sell_fraction == 1.0


def test_bonding_curve_trade_detected_from_program_key():
    tx = buy_tx(1.0, 1000)
    assert parse_swap(tx, WALLET).bonding_curve is False
    tx["meta"]["loadedAddresses"] = {"writable": [], "readonly": ["6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P"]}
    assert parse_swap(tx, WALLET).bonding_curve is True
