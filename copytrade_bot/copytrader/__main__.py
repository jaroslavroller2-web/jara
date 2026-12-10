"""Příkazová řádka:

    python -m copytrader run              # spustí bota
    python -m copytrader status           # pozice, zisk/ztráta, skóre traderů
    python -m copytrader unpause JMENO    # znovu kopírovat pozastaveného tradera
    python -m copytrader add-trader JMENO ADRESA [--x UCET]  # přidat tradera (např. z kolscan.io)
    python -m copytrader reset-equity     # po vkladu/výběru nebo po vyhodnocení pojistky kapitálu
    python -m copytrader halt [DŮVOD]     # zastavit nové nákupy (prodeje běží dál)
    python -m copytrader resume           # znovu povolit nákupy po halt
    python -m copytrader risk [ADRESA]    # % účtu na obchod, risk/reward, kde trader seká ztráty
    python -m copytrader inspect WALLET   # ukáže poslední obchody peněženky (ověření)
    python -m copytrader stats            # kolik obchodů denně traderi dělají
    python -m copytrader replay [ADRESA]  # kolik z výnosu tradera udrží kopie se zpožděním 5/15/60 s
"""
from __future__ import annotations

import argparse
import json
import logging
import re
import sys
from datetime import datetime
from pathlib import Path

from .bot import CopyBot, buy_size, short
from .config import load_config
from .dexscreener import DexScreener
from .xsignal import XClient
from .executor import LiveExecutor, PaperExecutor, SkipTrade
from .jupiter import Jupiter, JupiterError
from .liveness import add_file_log, keep_mac_awake, uptime_summary
from .notify import Notifier
from .redact import LOG_DATEFMT, LOG_FORMAT, install_log_redaction
from .parser import LAMPORTS_PER_SOL, parse_swap
from .rpc import SolanaRpc, read_usage, usage_text
from .state import State, acquire_lock
from .stats import collect_signals, format_stats, summarize


def cmd_run(args) -> None:
    install_log_redaction()  # klíče z URL (Helius ?api-key=, Telegram) nesmí do logu
    cfg = load_config(args.config)
    lock = acquire_lock(cfg.state_dir)  # druhý bot nad stejným stavem skončí hned tady
    # Log i do state/bot.log (mimo systemd) – jen tady: status/stats jsou samostatné procesy
    # a rotovaly by stejný soubor současně. Až po zámku: zapisuje jen jeden bot.
    add_file_log(cfg.state_dir)
    caffeinate = keep_mac_awake(cfg.prevent_mac_sleep)
    rpc = SolanaRpc(cfg.rpc_url)
    jup = Jupiter(cfg.jupiter_url, cfg.jupiter_api_key)
    state = State.load(cfg.state_dir, cfg.paper_start_sol)
    if cfg.is_live:
        executor = LiveExecutor(cfg, jup, rpc)
        executor.check_rpc()  # bez zůstatků tokenů (veřejné RPC) live nejde
        logging.warning("REŽIM LIVE – obchoduje se se skutečnými penězi z %s", executor.pubkey)
    else:
        executor = PaperExecutor(cfg, jup, state)
    bot = CopyBot(
        cfg, rpc, executor, state, Notifier(cfg.telegram_token, cfg.telegram_chat_id),
        dex=DexScreener(cfg.dexscreener_url),
        x=XClient(cfg.x_bearer_token, cfg.x_max_results, cfg.x_lookback_min) if cfg.x_bearer_token else None,
    )
    try:
        bot.run_forever()
    except KeyboardInterrupt:
        bot.mark_clean_shutdown()  # Ctrl+C = řádné ukončení, výpadek do dalšího startu je restart
        print("\nUkončeno.")
    finally:
        if caffeinate is not None:
            caffeinate.terminate()
        if lock is not None:
            lock.close()


def cmd_status(args) -> None:
    cfg = load_config(args.config)
    state = State.load(cfg.state_dir, cfg.paper_start_sol)
    jup = Jupiter(cfg.jupiter_url, cfg.jupiter_api_key)
    print(f"Režim: {cfg.mode}")
    if cfg.mode == "paper":
        print(f"Papírový zůstatek: {state.paper_sol_balance:.4f} SOL (start {cfg.paper_start_sol})")
        try:
            size = buy_size(cfg, state.paper_sol_balance, state.invested_sol)
            print(f"Příští nákup: {size:.4f} SOL")
        except SkipTrade as exc:
            print(f"Příští nákup: žádný – {exc}")
    print(f"Realizovaný zisk/ztráta: {state.realized_pnl_sol:+.4f} SOL")
    requests = sorted(p.name.rsplit("-", 1)[0] for p in (Path(cfg.state_dir) / "requests").glob("*.json"))
    if requests:
        print(f"Čeká na provedení botem: {', '.join(requests)}")
    if state.pending_buys:
        print(f"Nepotvrzené nákupy: {len(state.pending_buys)} (bot je ověřuje)")
    if state.halted:
        print(f"NÁKUPY ZASTAVENY: {state.halted} – prodeje běží. Pokračovat: python -m copytrader resume")
    if state.drawdown_notified:
        print(f"POJISTKA KAPITÁLU AKTIVNÍ (start {state.start_equity:.3f} SOL) – nové nákupy stojí")
    today = state.daily_pnl_sol.get(datetime.now().strftime("%Y-%m-%d"), 0.0)
    limit = f" (denní limit -{cfg.max_daily_loss_sol} SOL)" if cfg.max_daily_loss_sol > 0 else ""
    print(f"Dnes: {today:+.4f} SOL{limit}")
    print(uptime_summary(cfg.state_dir, sum(s.missed_exits for s in state.trader_stats.values()),
                         state.duplicates))
    print(usage_text(read_usage(cfg.state_dir), cfg.rpc_daily_budget))
    print_scorecard(cfg, state)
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


def print_scorecard(cfg, state) -> None:
    names = [t.name for t in cfg.traders] + [n for n in state.trader_stats if n not in {t.name for t in cfg.traders}]
    print(f"\n{'trader':<12}{'kopií':>7}{'přeskoč.':>9}{'uzavř.':>8}{'úspěš.':>8}{'P/L SOL':>10}{'rychlé':>8}{'zmešk.':>8}  stav")
    for name in names:
        s = state.trader_stats.get(name)
        if s is None:
            s_copied = s_skipped = s_closed = dumps = missed = 0
            win, pnl = "-", 0.0
        else:
            s_copied, s_skipped, s_closed = s.copied, s.skipped, s.closed
            win = "-" if s.winrate is None else f"{s.winrate * 100:.0f} %"
            pnl = s.pnl_sol
            dumps = s.quick_dumps
            missed = s.missed_exits
        enabled = next((t.enabled for t in cfg.traders if t.name == name), False)
        status = ("POZASTAVEN: " + state.paused_traders[name]) if name in state.paused_traders else (
            "sleduji" if enabled else "vypnutý v configu")
        if enabled and name in state.flooded_traders:
            status += " – ZAHLCENÝ cizími transakcemi, nákupy nekopíruji"
        print(f"{name:<12}{s_copied:>7}{s_skipped:>9}{s_closed:>8}{win:>8}{pnl:>+10.4f}{dumps:>8}{missed:>8}  {status}")


def write_request(cfg, action: str, **data) -> Path:
    """Požadavek pro běžícího bota (provede ho do pár sekund, nebo hned po startu).
    Stav nezapisujeme přímo: běžící bot by ho při dalším uložení přepsal zpět."""
    import os
    import time
    import uuid

    state_dir = Path(cfg.state_dir)
    if hasattr(os, "geteuid") and os.geteuid() == 0 and state_dir.exists() and state_dir.stat().st_uid != 0:
        raise SystemExit("Spouštíš jako root, ale bot běží pod jiným uživatelem – soubor by nešel smazat. "
                         "Použij: sudo -u copytrader ../.venv/bin/python -m copytrader …")
    folder = state_dir / "requests"
    folder.mkdir(parents=True, exist_ok=True)
    rid = uuid.uuid4().hex
    tmp = folder / f".{rid}.tmp"
    # "seq" určuje pořadí provedení (halt po resume musí vyhrát), název souboru ne
    tmp.write_text(json.dumps({"id": rid, "action": action, "seq": time.time_ns(),
                               "at": datetime.now().isoformat(), **data}))
    path = folder / f"{action}-{rid}.json"
    tmp.replace(path)  # bot nikdy neuvidí napůl zapsaný soubor
    return path


def cmd_unpause(args) -> None:
    cfg = load_config(args.config)
    state = State.load(cfg.state_dir, cfg.paper_start_sol)  # jen čtení
    if args.trader not in state.paused_traders:
        print(f"{args.trader} není pozastavený. Pozastavení: {', '.join(state.paused_traders) or 'nikdo'}")
        return
    write_request(cfg, "unpause", trader=args.trader)
    print(f"{args.trader}: znovu kopírovat – bot to provede do pár sekund (když neběží, hned po spuštění). "
          "Limit ztráty a rychlé prodeje se počítají od té chvíle. Přijde oznámení.")


NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,31}$")
X_HANDLE_RE = re.compile(r"^[A-Za-z0-9_]{1,15}$")


def add_trader_text(text: str, entry: dict) -> str:
    """Vloží tradera do textu config.yaml na konec seznamu `traders:`.

    Komentáře a zbytek souboru nechá být. Výsledek se před zápisem ověří (viz
    cmd_add_trader), takže neobvyklý zápis souboru skončí chybou, ne rozbitým configem."""
    lines = text.splitlines()
    key = next((i for i, ln in enumerate(lines) if re.match(r"^traders:\s*(\[\s*\])?\s*(#.*)?$", ln)), None)
    if key is None and any(re.match(r"^traders:", ln) for ln in lines):
        raise ValueError("seznam traders: je v configu zapsaný na jednom řádku – doplň tradera ručně")
    if key is None:
        lines += ["traders:"]
        key = len(lines) - 1
    else:
        lines[key] = "traders:"  # i z "traders: []"
    # konec bloku: první další řádek bez odsazení, který není komentář ani položka "- " na nule
    end, indent = key + 1, None
    for i in range(key + 1, len(lines)):
        ln = lines[i]
        if not ln.strip() or ln.lstrip().startswith("#"):
            continue
        if ln[0] not in " -":
            break
        if indent is None and ln.lstrip().startswith("- "):
            indent = len(ln) - len(ln.lstrip())
        end = i + 1
    pad = " " * (2 if indent is None else indent)
    item = [f"{pad}- {k}: {json.dumps(v, ensure_ascii=False)}" if n == 0 else f"{pad}  {k}: {json.dumps(v, ensure_ascii=False)}"
            for n, (k, v) in enumerate(entry.items())]
    return "\n".join(lines[:end] + item + lines[end:]) + "\n"


def cmd_reset_equity(args) -> None:
    cfg = load_config(args.config)
    write_request(cfg, "reset-equity")
    print("Pojistka kapitálu se bude počítat znovu od dalšího nákupu (např. po vkladu nebo výběru). "
          "Bot to provede do pár sekund (když neběží, hned po spuštění). Přijde oznámení.")


def cmd_halt(args) -> None:
    cfg = load_config(args.config)
    reason = " ".join(args.reason).strip() or "ručně (příkaz halt)"
    write_request(cfg, "halt", reason=reason)
    print(f"Nákupy se zastaví ({reason}) – bot to provede do pár sekund (když neběží, hned po spuštění). "
          "Prodeje a výstupy běží dál. Pokračovat: python -m copytrader resume")


def cmd_resume(args) -> None:
    cfg = load_config(args.config)
    write_request(cfg, "resume")
    print("Nákupy se znovu povolí – bot to provede do pár sekund (když neběží, hned po spuštění). "
          "Přijde oznámení.")


def cmd_add_trader(args) -> None:
    """Přidá tradera (např. z kolscan.io – adresu zkopíruješ ručně) do config.yaml."""
    import os
    from pathlib import Path

    import yaml
    from solders.pubkey import Pubkey

    from .config import load_dotenv

    path = Path(args.config)
    if not path.exists():
        raise SystemExit(f"Chybí {path}. Nejdřív: cp config.example.yaml {path}")
    if not NAME_RE.match(args.name):
        raise SystemExit("Jméno tradera: jen písmena, číslice, _ . - (max 32 znaků), např. cupsey")
    handle = (args.x or "").lstrip("@") or None
    if handle and not X_HANDLE_RE.match(handle):
        raise SystemExit("Účet na X: 1–15 znaků, jen písmena, číslice a _ (bez https://x.com/)")
    wallet = args.wallet.strip()
    try:
        key = Pubkey.from_string(wallet)
    except ValueError:
        raise SystemExit(f"'{wallet}' není platná Solana adresa")
    if not key.is_on_curve():
        print("Pozor: tahle adresa je účet programu (pool, token…), ne peněženka tradera.")

    text = path.read_text()
    raw = yaml.safe_load(text) or {}
    traders = raw.get("traders") or []
    for t in traders:
        if str(t.get("wallet", "")).strip() == wallet or str(t.get("name")) == args.name:
            raise SystemExit(f"Už v configu je: {t.get('name')} {t.get('wallet')}")

    load_dotenv(path.parent / ".env")
    rpc = SolanaRpc(args.rpc or os.environ.get("RPC_URL") or raw.get("rpc_url")
                    or "https://solana-rpc.publicnode.com", retries=1)
    swaps = None
    try:
        sigs = [s for s in rpc.signatures_for_address(wallet, limit=20) if s.get("err") is None]
        swaps = missing = 0
        for s in sigs:
            tx = rpc.get_transaction(s["signature"], attempts=1)
            if tx is None:
                missing += 1
            elif parse_swap(tx, wallet, s["signature"]):
                swaps += 1
        extra = f" ({missing} nešlo načíst)" if missing else ""
        print(f"Posledních {len(sigs)} úspěšných transakcí{extra}, z toho {swaps} obchodů s tokeny.")
        if swaps == 0 and missing:
            swaps = None  # neznámé – nevarovat zbytečně
    except Exception as exc:  # kontrola je jen orientační – přidat jde i bez ní
        print(f"Historii peněženky teď nejde ověřit ({exc}).")
    if swaps == 0:
        print("Pozor: peněženka teď sama neobchoduje (může to být jen „výkladní“ adresa). "
              "Ověř ji: python -m copytrader inspect " + wallet)

    entry = {"name": args.name, "wallet": wallet, "enabled": True}
    if handle:
        entry["x"] = handle
    try:
        new_text = add_trader_text(text, entry)
        parsed = yaml.safe_load(new_text) or {}
    except (ValueError, yaml.YAMLError) as exc:
        raise SystemExit(f"config.yaml se nepodařilo upravit ({exc}). Přidej tradera ručně, nic jsem nezměnil.")
    expected = {k: v for k, v in raw.items() if k != "traders"}
    if ({k: v for k, v in parsed.items() if k != "traders"} != expected
            or (parsed.get("traders") or []) != list(traders) + [entry]):
        raise SystemExit("config.yaml má neobvyklý tvar, úprava by ho změnila jinak, než má. "
                         "Přidej tradera ručně, nic jsem nezměnil.")
    tmp = path.with_suffix(".yaml.tmp")
    tmp.write_text(new_text)
    os.replace(tmp, path)
    print(f"Přidán {args.name}. Když bot běží, restartuj ho.")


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


def cmd_risk(args) -> None:
    from .riskstats import format_risk, risk_profile

    cfg = load_config(args.config)
    rpc = SolanaRpc(args.rpc or cfg.rpc_url)
    targets = [(args.wallet[:8], args.wallet)] if args.wallet else [
        (t.name, t.wallet) for t in cfg.traders if t.enabled
    ]
    for name, wallet in targets:
        print(f"Stahuji transakce {name} (může to pár minut trvat)…", flush=True)
        signals, covered = collect_signals(rpc, wallet, args.days, args.max_tx,
                                           progress=lambda n: print(f"  {n} transakcí…", flush=True))
        print(format_risk(name, risk_profile(signals), covered) + "\n")


def cmd_replay(args) -> None:
    """Historický replay kopií se zpožděním. Na bota nesahá – jen čte chain a píše do
    state/replay_cache."""
    from .redact import redact
    from .replay import HELIUS_NOTE, CachedRpc, format_replay, is_public_rpc, parse_delays, replay_trader
    from .rpc import RpcError

    import requests

    cfg = load_config(args.config)
    delays = parse_delays(args.delays)
    url = args.rpc or cfg.rpc_url
    bankroll = args.bankroll if args.bankroll is not None else cfg.paper_start_sol
    if bankroll <= 0:
        raise SystemExit("--bankroll musí být kladné")
    public = is_public_rpc(url)
    if public:
        print(HELIUS_NOTE + "\n")
    crpc = CachedRpc(SolanaRpc(url, retries=2), Path(cfg.state_dir) / "replay_cache")
    jup = Jupiter(cfg.jupiter_url, cfg.jupiter_api_key)
    rate_cache: list = []

    def current_rate():
        if not rate_cache:
            try:
                rate_cache.append(jup.sol_price_usd())
            except (JupiterError, KeyError, ValueError, TypeError):
                rate_cache.append(None)
        return rate_cache[0]

    targets = [(args.wallet[:8], args.wallet)] if args.wallet else [
        (t.name, t.wallet) for t in cfg.traders if t.enabled
    ]
    for name, wallet in targets:
        try:
            print(f"Stahuji transakce {name} (může to pár minut trvat)…", flush=True)
            signals, covered = collect_signals(crpc, wallet, args.days, args.max_tx,
                                               progress=lambda n: print(f"  {n} transakcí…", flush=True))
            if covered < args.days - 0.01:
                print(f"  Pozor: historie pokrývá jen {covered:.1f} dne (limit --max-tx nebo RPC).")
                if not public:
                    print("  " + HELIUS_NOTE)
            print("Přehrávám obchody (ceny ostatních v poolu po jeho nákupu a prodeji)…", flush=True)
            res = replay_trader(
                crpc, wallet, signals, cfg, delays, bankroll, max_pages=args.max_pages,
                max_trades=args.max_trades, current_rate=current_rate,
                progress=lambda i, n: print(f"  {i}/{n} obchodů…", flush=True) if i % 10 == 0 else None,
            )
            print(format_replay(name, res, covered) + "\n")
        except (RpcError, requests.RequestException, OSError) as exc:
            print(f"Replay {name} teď nejde: {redact(exc)}")
            print("  " + HELIUS_NOTE + "\n")
    print(f"RPC dotazů: {crpc.calls} (stažené transakce jsou v {Path(cfg.state_dir) / 'replay_cache'}, "
          "další běh je nestahuje znovu).")


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format=LOG_FORMAT, datefmt=LOG_DATEFMT)
    install_log_redaction()
    p = argparse.ArgumentParser(prog="copytrader", description="Kopírování Solana memecoin traderů")
    p.add_argument("--config", default="config.yaml")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run", help="spustit bota").set_defaults(func=cmd_run)
    sub.add_parser("status", help="pozice a zisk/ztráta").set_defaults(func=cmd_status)
    re_ = sub.add_parser("reset-equity", help="pojistku kapitálu (max_drawdown_pct) počítat znovu od teď")
    re_.set_defaults(func=cmd_reset_equity)
    ha = sub.add_parser("halt", help="zastavit nové nákupy (prodeje běží dál, vydrží restart)")
    ha.add_argument("reason", nargs="*", help="důvod (uvidíš ho ve status a v oznámení)")
    ha.set_defaults(func=cmd_halt)
    sub.add_parser("resume", help="znovu povolit nákupy po halt").set_defaults(func=cmd_resume)
    ad = sub.add_parser("add-trader", help="přidat tradera (adresu z kolscan.io apod.) do config.yaml")
    ad.add_argument("name")
    ad.add_argument("wallet")
    ad.add_argument("--x", help="jeho účet na X, např. orangie")
    ad.add_argument("--rpc")
    ad.set_defaults(func=cmd_add_trader)
    un = sub.add_parser("unpause", help="znovu zapnout pozastaveného tradera (běžící bot to převezme)")
    un.add_argument("trader")
    un.set_defaults(func=cmd_unpause)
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
    rk = sub.add_parser("risk", help="jak trader řídí riziko: %% účtu na obchod, risk/reward, kde seká ztráty")
    rk.add_argument("wallet", nargs="?", help="jen tahle peněženka (jinak všichni z configu)")
    rk.add_argument("--days", type=float, default=30)
    rk.add_argument("--max-tx", type=int, default=5000, help="max. transakcí na tradera")
    rk.add_argument("--rpc")
    rk.set_defaults(func=cmd_risk)
    rp = sub.add_parser("replay", help="kolik z výnosu tradera udrží kopie se zpožděním (historie z chainu)")
    rp.add_argument("wallet", nargs="?", help="jen tahle peněženka (jinak všichni zapnutí z configu)")
    rp.add_argument("--days", type=float, default=30)
    rp.add_argument("--delays", default="5,15,60", help="zpoždění kopie v sekundách, např. 5,15,60")
    rp.add_argument("--max-tx", type=int, default=5000, help="max. transakcí tradera")
    rp.add_argument("--max-trades", type=int, default=200, help="přehrát nejvýš tolik posledních obchodů")
    rp.add_argument("--max-pages", type=int, default=20, help="max. stránek historie poolu na jedno okno")
    rp.add_argument("--bankroll", type=float, help="velikost účtu pro výpočet nákupu (výchozí paper_start_sol)")
    rp.add_argument("--rpc")
    rp.set_defaults(func=cmd_replay)
    args = p.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    sys.exit(main())
