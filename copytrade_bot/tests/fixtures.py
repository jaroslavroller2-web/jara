"""Syntetické transakce ve formátu getTransaction (jsonParsed) pro testy."""
from __future__ import annotations

WALLET = "Trader1111111111111111111111111111111111111"
OTHER = "Pool111111111111111111111111111111111111111"
MINT = "Meme111111111111111111111111111111111111pump"
WSOL = "So11111111111111111111111111111111111111112"
USDC = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
SOL = 1_000_000_000


def tb(index: int, mint: str, owner: str, amount: int, decimals: int = 6) -> dict:
    return {
        "accountIndex": index,
        "mint": mint,
        "owner": owner,
        "uiTokenAmount": {"amount": str(amount), "decimals": decimals},
    }


def make_tx(
    sol_pre: int,
    sol_post: int,
    pre_tokens: list[dict] | None = None,
    post_tokens: list[dict] | None = None,
    fee: int = 5000,
    err=None,
    sig: str = "sig1",
    block_time: int = 1_000_000,
    wallet: str = WALLET,
) -> dict:
    return {
        "blockTime": block_time,
        "transaction": {
            "signatures": [sig],
            "message": {
                "accountKeys": [
                    {"pubkey": wallet, "signer": True, "writable": True, "source": "transaction"},
                    {"pubkey": OTHER, "signer": False, "writable": True, "source": "lookupTable"},
                ]
            },
        },
        "meta": {
            "err": err,
            "fee": fee,
            "preBalances": [sol_pre, 50 * SOL],
            "postBalances": [sol_post, 50 * SOL],
            "preTokenBalances": pre_tokens or [],
            "postTokenBalances": post_tokens or [],
        },
    }


def buy_tx(sol_spent: float, tokens: int, sig: str = "buy1", block_time: int = 1_000_000, pre_tokens: int = 0):
    fee = 5000
    pre = [tb(2, MINT, WALLET, pre_tokens)] if pre_tokens else []
    return make_tx(
        10 * SOL,
        10 * SOL - int(sol_spent * SOL) - fee,
        pre_tokens=pre + [tb(3, MINT, OTHER, 10**15)],
        post_tokens=[tb(2, MINT, WALLET, pre_tokens + tokens), tb(3, MINT, OTHER, 10**15 - tokens)],
        fee=fee,
        sig=sig,
        block_time=block_time,
    )


def sell_tx(pre_tokens: int, sold: int, sol_received: float, sig: str = "sell1", block_time: int = 1_000_100):
    fee = 5000
    return make_tx(
        10 * SOL,
        10 * SOL + int(sol_received * SOL) - fee,
        pre_tokens=[tb(2, MINT, WALLET, pre_tokens)],
        post_tokens=[tb(2, MINT, WALLET, pre_tokens - sold)],
        fee=fee,
        sig=sig,
        block_time=block_time,
    )
