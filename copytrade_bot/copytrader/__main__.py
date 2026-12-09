"""Příkazová řádka:

    python -m copytrader run              # spustí bota
    python -m copytrader status           # otevřené pozice a zisk/ztráta
    python -m copytrader inspect WALLET   # ukáže poslední obchody peněženky (ověření)
    python -m copytrader stats            # kolik obchodů denně traderi dělají
"""
from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime

from .bot import CopyBot, short
from .config import load_config
from .dexscreener import DexScreener
from .executor import LiveExecutor, PaperExecutor
from .jupiter import Jupiter, JupiterError
from .notify import Notifier
from .parser import LAMPORTS_PER_SOL, parse_swap
from .rpc import SolanaRpc
from .state import State
from .stats import collect_signals, format_stats, summarize


def cmd_run(args) -> None:
    cfg = load_config(args.config)
    rpc = SolanaRpc(cfg.rpc_url)
    jup = Jupiter(cfg.jupiter_url, cfg.jupiter_api_key)
    state = State.load(cfg.state_dir, cfg.paper_start_sol)
    if cfg.is_live:
        executor = LiveExecutor(cfg, jup, rpc)
        logging.warning("REŽIM LIVE – obchoduje se se skutečnými penězi z %s", executor.pubkey)
    else:
        executor = PaperExecutor(cfg, jup, state)
    bot = CopyBot(
        cfg, rpc, executor, state, Notifier(cfg.telegram_token, cfg.telegram_chat_id),
        dex=DexScreener(cfg.dexscreener_url),
    )
    try:
        bot.run_forever()
    except KeyboardInterrupt:
        state.save()
        print("\nUkončeno.")


def cmd_status(args) -> None:
    cfg = load_config(args.config)
    state = State.load(cfg.state_dir, cfg.paper_start_sol)
    jup = Jupiter(cfg.jupiter_url, cfg.jupiter_api_key)
    print(f"Režim: {cfg.mode}")
    if cfg.mode == "paper":
        print(f"Papírový zůstatek: {state.paper_sol_balance:.4f} SOL (start {cfg.paper_start_sol})")
    print(f"Realizovaný zisk/ztráta: {state.realized_pnl_sol:+.4f} SOL")
    if not state.positions:
        print("Žádné otevřené pozice.")
        return
    total_cost = total_value = 0.0
    print(f"\n{'token':<12}{'trader':<12}{'vloženo SOL':>12}{'hodnota SOL':>13}{'P/L %':>9}")
    for pos in state.positions.values():
        try:
            q = jup.quote_sell(pos.mint, pos.token_raw, cfg.slippage_bps)
            value = int(q["outAmount"]) / LAMPORTS_PER_SOL
            value_s = f"{value:.4f}"
            pnl_s = f"{(value / pos.cost_sol - 1) * 100:+.0f}" if pos.cost_sol else "-"
        except JupiterError:
            value, value_s, pnl_s = pos.cost_sol, "?", "?"
        total_cost += pos.cost_sol
        total_value += value
        print(f"{short(pos.mint):<12}{pos.trader:<12}{pos.cost_sol:>12.4f}{value_s:>13}{pnl_s:>9}")
    print(f"\nCelkem vloženo {total_cost:.4f} SOL, aktuální hodnota ~{total_value:.4f} SOL")


def cmd_inspect(args) -> None:
    rpc_url = args.rpc
    if not rpc_url:
        try:
            rpc_url = load_config(args.config).rpc_url
        except SystemExit:
            rpc_url = "https://api.mainnet-beta.solana.com"
    rpc = SolanaRpc(rpc_url)
    sigs = rpc.signatures_for_address(args.wallet, limit=args.limit)
    print(f"Posledních {len(sigs)} transakcí peněženky {args.wallet}:\n")
    swaps = 0
    for item in sigs:
        if item.get("err") is not None:
            continue
        tx = rpc.get_transaction(item["signature"])
        s = parse_swap(tx, args.wallet, item["signature"]) if tx else None
        if not s:
            continue
        swaps += 1
        when = datetime.fromtimestamp(s.block_time).strftime("%d.%m. %H:%M") if s.block_time else "?"
        extra = f" ({s.sell_fraction * 100:.0f} % pozice)" if s.side == "sell" else ""
        print(f"{when}  {s.side.upper():<5} {s.mint}  {s.quote_amount:.3f} {s.quote}{extra}")
    print(f"\nNalezeno {swaps} obchodů s tokeny.")


def cmd_stats(args) -> None:
    cfg = load_config(args.config)
    rpc = SolanaRpc(args.rpc or cfg.rpc_url)
    targets = [(args.wallet[:8], args.wallet)] if args.wallet else [
        (t.name, t.wallet) for t in cfg.traders if t.enabled
    ]
    for name, wallet in targets:
        print(f"Stahuji transakce {name} (může to pár minut trvat)…", flush=True)
        signals, covered = collect_signals(
            rpc, wallet, args.days, args.max_tx,
            progress=lambda n: print(f"  {n} transakcí…", flush=True),
        )
        if covered < args.days - 0.01:
            print(f"  Pozor: limit --max-tx {args.max_tx} pokryl jen {covered:.1f} dne.")
        print(format_stats(name, summarize(signals, covered)) + "\n")


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S"
    )
    p = argparse.ArgumentParser(prog="copytrader", description="Kopírování Solana memecoin traderů")
    p.add_argument("--config", default="config.yaml")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run", help="spustit bota").set_defaults(func=cmd_run)
    sub.add_parser("status", help="pozice a zisk/ztráta").set_defaults(func=cmd_status)
    ins = sub.add_parser("inspect", help="poslední obchody peněženky")
    ins.add_argument("wallet")
    ins.add_argument("--limit", type=int, default=30)
    ins.add_argument("--rpc")
    ins.set_defaults(func=cmd_inspect)
    st = sub.add_parser("stats", help="kolik obchodů denně traderi dělají")
    st.add_argument("wallet", nargs="?", help="jen tahle peněženka (jinak všichni z configu)")
    st.add_argument("--days", type=float, default=7)
    st.add_argument("--max-tx", type=int, default=3000, help="max. transakcí na tradera")
    st.add_argument("--rpc")
    st.set_defaults(func=cmd_stats)
    args = p.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    sys.exit(main())
