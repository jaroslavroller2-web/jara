"""Bezpečné načtení stavu (záloha, neznámé položky), zámek proti dvojímu spuštění,
skrývání tajných údajů, upozornění na odvážné nastavení a zastavení nákupů (halt)."""
import json
import logging
import multiprocessing
import os
import sys

import pytest

from copytrader.__main__ import main
from copytrader.config import Config, Trader, load_config, risky_settings
from copytrader.notify import Notifier
from copytrader.redact import MASK, RedactingFilter, install_log_redaction, redact
from copytrader.state import Position, State, acquire_lock
from fixtures import MINT, WALLET, buy_tx, sell_tx
from test_bot import NOW, make_bot

SIG88 = "5" * 6 + "Kj3sQx9" * 11 + "AbCd5"  # 88 znaků base58 jako podpis / privátní klíč


def write_cfg(tmp_path, extra=""):
    cfg = tmp_path / "config.yaml"
    cfg.write_text(f"state_dir: {tmp_path}\n{extra}traders:\n  - name: orangie\n    wallet: {WALLET}\n")
    return cfg


def position(**extra):
    return dict(mint=MINT, trader="orangie", token_raw=5, decimals=6, cost_sol=0.1, opened_at=1.0, **extra)


# --- načtení stavu ----------------------------------------------------------

def test_unknown_keys_from_other_version_are_ignored(tmp_path, caplog):
    (tmp_path / "state.json").write_text(json.dumps({
        "positions": {MINT: position(future_field=1)},
        "trader_stats": {"orangie": {"copied": 2, "new_score": 3}},
        "something_new": True,
    }))
    with caplog.at_level(logging.WARNING, logger="copytrader"):
        s = State.load(tmp_path, 5)
    assert s.positions[MINT].cost_sol == 0.1 and s.trader_stats["orangie"].copied == 2
    assert not s.recovery_note
    assert "positions.future_field" in caplog.text and "trader_stats.new_score" in caplog.text


def test_save_keeps_previous_version_as_backup(tmp_path):
    s = State.load(tmp_path, 5)
    s.realized_pnl_sol = 1.0
    s.save()
    assert not (tmp_path / "state.json.bak").exists()
    s.realized_pnl_sol = 2.0
    s.save()
    assert json.loads((tmp_path / "state.json.bak").read_text())["realized_pnl_sol"] == 1.0
    assert json.loads((tmp_path / "state.json").read_text())["realized_pnl_sol"] == 2.0
    assert not (tmp_path / "state.tmp").exists()


def test_corrupt_state_falls_back_to_backup_and_notifies_once(tmp_path):
    s = State.load(tmp_path, 5)
    s.positions[MINT] = Position(**position())
    s.save()
    s.save()  # záloha = dobrá verze
    (tmp_path / "state.json").write_text('{"positions": {"Meme')  # useknutý zápis
    s = State.load(tmp_path, 5)
    assert MINT in s.positions
    assert "state.json je poškozený" in s.recovery_note and "state.json.bak" in s.recovery_note

    s.save()  # poškozený soubor nesmí přepsat dobrou zálohu
    assert MINT in json.loads((tmp_path / "state.json.bak").read_text())["positions"]
    s.save()
    assert MINT in json.loads((tmp_path / "state.json.bak").read_text())["positions"]



def test_recovery_is_announced_once_at_startup(tmp_path):
    bot, *_ = make_bot(tmp_path)
    bot.state.recovery_note = "⚠️ obnoveno"
    assert bot.startup_notices() == ["⚠️ obnoveno"]
    assert bot.startup_notices() == []  # jen jednou


def test_missing_state_with_backup_recovers(tmp_path):
    s = State.load(tmp_path, 5)
    s.realized_pnl_sol = 0.5
    s.save()
    s.save()
    os.remove(tmp_path / "state.json")  # pád mezi dvěma přejmenováními
    s = State.load(tmp_path, 5)
    assert s.realized_pnl_sol == 0.5 and "state.json chybí" in s.recovery_note


def test_wrong_shape_counts_as_corrupt(tmp_path):
    (tmp_path / "state.json").write_text(json.dumps({"positions": {MINT: {"mint": MINT}}}))  # chybí povinné
    (tmp_path / "state.json.bak").write_text(json.dumps({"positions": {MINT: position()}}))
    assert MINT in State.load(tmp_path, 5).positions


def test_both_broken_refuses_to_start(tmp_path):
    (tmp_path / "state.json").write_text("{nic")
    (tmp_path / "state.json.bak").write_text("[1, 2")
    with pytest.raises(SystemExit) as e:
        State.load(tmp_path, 5)
    assert "Bot nespouštím" in str(e.value) and "otevřené pozice" in str(e.value)


def test_corrupt_without_backup_refuses_to_start(tmp_path):
    (tmp_path / "state.json").write_text("")
    with pytest.raises(SystemExit) as e:
        State.load(tmp_path, 5)
    assert "neexistuje" in str(e.value)


def test_old_state_without_halted_loads(tmp_path):
    (tmp_path / "state.json").write_text(json.dumps({"paper_sol_balance": 3.0}))
    s = State.load(tmp_path, 5)
    assert s.halted is None and s.paper_sol_balance == 3.0


# --- zámek ------------------------------------------------------------------

def _try_lock(path, queue):
    try:
        acquire_lock(path)
        queue.put("ok")
    except SystemExit as exc:
        queue.put(str(exc))


@pytest.mark.skipif(sys.platform == "win32", reason="potřebuje fcntl a fork")
def test_second_instance_is_refused(tmp_path):
    lock = acquire_lock(tmp_path)
    assert lock is not None and (tmp_path / "bot.lock").read_text() == str(os.getpid())
    ctx = multiprocessing.get_context("fork")
    q = ctx.Queue()
    p = ctx.Process(target=_try_lock, args=(tmp_path, q))
    p.start()
    p.join(10)
    msg = q.get(timeout=5)
    assert "Bot už běží" in msg and str(os.getpid()) in msg
    lock.close()  # po skončení prvního jde spustit znovu
    p = ctx.Process(target=_try_lock, args=(tmp_path, q))
    p.start()
    p.join(10)
    assert q.get(timeout=5) == "ok"


def test_lock_skipped_without_fcntl(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "fcntl", None)  # import fcntl -> ImportError
    assert acquire_lock(tmp_path) is None


# --- skrývání tajných údajů ---------------------------------------------------

def test_redact_masks_secrets(monkeypatch):
    monkeypatch.setenv("JUPITER_API_KEY", "jup-secret-12345")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "")
    text = (
        "HTTPSConnectionPool: https://mainnet.helius-rpc.com/?api-key=abcd-1234-efgh&x=1 failed; "
        "Authorization: Bearer AAAAxyz.123_abc; key jup-secret-12345; "
        "https://api.telegram.org/bot123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw/sendMessage; "
        f"pk {SIG88}"
    )
    out = redact(text)
    for secret in ("abcd-1234-efgh", "AAAAxyz", "jup-secret-12345", "AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw", SIG88):
        assert secret not in out
    assert "api-key=" + MASK in out and "&x=1" in out
    assert SIG88[:6] + "…" + MASK in out
    assert redact(out) == out  # opakovaně bezpečné


def test_redact_keeps_normal_text():
    text = f"🟢 orangie KOUPIL {MINT} https://dexscreener.com/solana/{MINT} wallet {WALLET} 0.100 SOL"
    assert redact(text) == text


def test_notifier_redacts_log_and_telegram(monkeypatch, caplog):
    sent = []

    class Resp:
        pass

    monkeypatch.setattr("copytrader.notify.requests.post", lambda url, json, timeout: sent.append(json) or Resp())
    n = Notifier("123:tok", "42")
    with caplog.at_level(logging.INFO, logger="copytrader"):
        n.send("⏭️ Nekopíruji: rug check nešel ověřit (RPC: https://x.helius-rpc.com/?api-key=SECRETKEY1)")
    assert "SECRETKEY1" not in sent[0]["text"] and "SECRETKEY1" not in caplog.text


def test_log_filter_masks_message_args_and_traceback():
    records = []

    class Keep(logging.Handler):
        def emit(self, record):
            records.append(self.format(record))

    logger = logging.getLogger("redact-test")
    logger.propagate = False
    handler = Keep()
    logger.addHandler(handler)
    install_log_redaction(logger)
    install_log_redaction(logger)
    assert sum(isinstance(f, RedactingFilter) for f in handler.filters) == 1
    logger.warning("RPC chyba: %s", "https://h/?api-key=TOPSECRET9")
    try:
        raise RuntimeError("Bearer abc.def.ghi")
    except RuntimeError:
        logger.exception("pád")
    logger.removeHandler(handler)
    assert "TOPSECRET9" not in records[0] and "api-key=" + MASK in records[0]
    assert "abc.def.ghi" not in records[1] and "RuntimeError" in records[1]


# --- odvážné nastavení --------------------------------------------------------

def test_defaults_and_missing_keys_give_no_warning(tmp_path):
    assert risky_settings(load_config(write_cfg(tmp_path))) == []
    safer = "max_open_positions: 3\nmax_daily_loss_sol: 0.05\nsol_reserve: 0.1\nposition_pct: 2\npaper_start_sol: 1\n"
    assert risky_settings(load_config(write_cfg(tmp_path, safer))) == []


def test_riskier_explicit_settings_are_listed(tmp_path):
    owner = ("max_open_positions: 10\nmax_daily_loss_sol: 0.3\nsol_reserve: 0.02\n"
             "trader_max_loss_sol: 0\npaper_start_sol: 5.0\n")
    cfg = load_config(write_cfg(tmp_path, owner))
    risky = " | ".join(risky_settings(cfg))
    for part in ("max_open_positions 10 (doporučeno 5)", "max_daily_loss_sol 0.3 (doporučeno 0.1)",
                 "sol_reserve 0.02 (doporučeno 0.05)", "trader_max_loss_sol 0 (vypnuto"):
        assert part in risky
    assert "paper_start_sol" not in risky  # má vlastní zprávu (bankroll_warning)
    bot, *_ = make_bot(tmp_path)
    bot.cfg = cfg
    notes = bot.startup_notices()
    assert len(notes) == 2 and notes[0].startswith("⚠️ Tvoje nastavení je odvážnější než doporučené: ")
    assert notes[1].startswith("⚠️ Papír běží na 5 SOL, naživo plánuješ 1 SOL – ")


def test_explicit_keys_is_not_a_config_option(tmp_path):
    with pytest.raises(SystemExit):
        load_config(write_cfg(tmp_path, "explicit_keys: [a]\n"))


def test_test_configs_without_file_warn_nothing():
    assert risky_settings(Config(max_open_positions=50, traders=[Trader("a", WALLET)])) == []


# --- halt / resume -------------------------------------------------------------

def test_halt_blocks_buys_but_not_sells_and_survives_restart(tmp_path, capsys):
    bot, rpc, state, jup, notes = make_bot(tmp_path)
    rpc.add(buy_tx(2.0, 5_000_000_000, sig="b1", block_time=NOW))
    bot.poll_once()
    assert MINT in state.positions

    cfg = write_cfg(tmp_path)
    main(["--config", str(cfg), "halt", "prověřuji", "dvojitý", "nákup"])
    assert "Nákupy se zastaví" in capsys.readouterr().out
    assert state.halted is None  # zatím jen požadavek
    bot.apply_requests()
    assert state.halted == "prověřuji dvojitý nákup"
    assert any(m.startswith("⛔ Nákupy zastaveny: prověřuji dvojitý nákup") for m in notes.messages)
    assert State.load(tmp_path, 5).halted == "prověřuji dvojitý nákup"

    main(["--config", str(cfg), "status"])
    assert "NÁKUPY ZASTAVENY: prověřuji dvojitý nákup" in capsys.readouterr().out
    assert "Nákupy zastavené" in bot.heartbeat()
    assert any("Nákupy jsou zastavené" in n for n in bot.startup_notices())

    # prodej tradera se kopíruje dál
    rpc.add(sell_tx(5_000_000_000, 5_000_000_000, 2.0, sig="s1"))
    bot.poll_once()
    assert MINT not in state.positions

    # nový nákup ne
    rpc.add(buy_tx(2.0, 5_000_000_000, sig="b2", block_time=NOW))
    bot.poll_once()
    assert MINT not in state.positions
    assert any("nákupy jsou zastavené (prověřuji dvojitý nákup)" in m for m in notes.messages)

    main(["--config", str(cfg), "resume"])
    bot.apply_requests()
    assert state.halted is None and State.load(tmp_path, 5).halted is None
    assert any(m.startswith("▶️ Nákupy znovu povolené") for m in notes.messages)
    rpc.add(buy_tx(2.0, 5_000_000_000, sig="b3", block_time=NOW))
    bot.poll_once()
    assert MINT in state.positions


def test_halt_twice_and_resume_when_not_halted(tmp_path):
    bot, rpc, state, jup, notes = make_bot(tmp_path)
    assert bot.halt("duplicate") is True
    assert bot.halt("jiný důvod") is False and state.halted == "duplicate"
    cfg = write_cfg(tmp_path)
    main(["--config", str(cfg), "halt"])
    bot.apply_requests()
    assert state.halted == "duplicate" and "⛔ Nákupy už jsou zastavené (duplicate)." in notes.messages
    main(["--config", str(cfg), "resume"])
    main(["--config", str(cfg), "resume"])
    bot.apply_requests()
    assert state.halted is None
    assert "▶️ Nákupy nebyly zastavené, není co obnovit." in notes.messages


def test_halt_after_resume_wins_regardless_of_file_names(tmp_path, monkeypatch):
    """Oba požadavky čekají naráz (bot stojí / jedno kolo): halt-* se podle názvu řadí před
    resume-*, ale platit musí poslední zadaný příkaz – halt."""
    clock = iter(range(10**18, 10**18 + 100))
    monkeypatch.setattr("time.time_ns", lambda: next(clock))
    bot, rpc, state, jup, notes = make_bot(tmp_path)
    bot.halt("původní důvod")
    cfg = write_cfg(tmp_path)
    main(["--config", str(cfg), "resume"])
    main(["--config", str(cfg), "halt", "dvojitý", "nákup"])
    names = sorted(p.name for p in (tmp_path / "requests").glob("*.json"))
    assert names[0].startswith("halt-")  # podle názvu by halt šel první
    bot.apply_requests()
    assert state.halted == "dvojitý nákup"
    assert State.load(tmp_path, 5).halted == "dvojitý nákup"
    assert list((tmp_path / "requests").glob("*.json")) == []


def test_resume_after_halt_wins(tmp_path, monkeypatch):
    clock = iter(range(10**18, 10**18 + 100))
    monkeypatch.setattr("time.time_ns", lambda: next(clock))
    bot, rpc, state, jup, notes = make_bot(tmp_path)
    cfg = write_cfg(tmp_path)
    main(["--config", str(cfg), "halt"])
    main(["--config", str(cfg), "resume"])
    bot.apply_requests()
    assert state.halted is None


def test_requests_from_older_cli_are_ordered_by_time(tmp_path):
    """Požadavky bez "seq" (starší verze) se řadí podle "at", bez něj podle času souboru."""
    bot, rpc, state, jup, notes = make_bot(tmp_path)
    folder = tmp_path / "requests"
    folder.mkdir()
    (folder / "resume-a.json").write_text(json.dumps({"id": "a", "action": "resume", "at": "2026-01-01T10:00:00"}))
    (folder / "halt-b.json").write_text(json.dumps({"id": "b", "action": "halt", "reason": "staré",
                                                    "at": "2026-01-01T10:00:05"}))
    bot.apply_requests()
    assert state.halted == "staré"

    (folder / "halt-c.json").write_text(json.dumps({"id": "c", "action": "halt", "reason": "x"}))
    (folder / "resume-d.json").write_text(json.dumps({"id": "d", "action": "resume"}))
    os.utime(folder / "resume-d.json", ns=(1, 10**18))
    os.utime(folder / "halt-c.json", ns=(1, 10**18 + 1))  # halt zadán později
    bot.apply_requests()
    assert state.halted == "x"


def test_halt_default_reason(tmp_path):
    bot, rpc, state, jup, notes = make_bot(tmp_path)
    main(["--config", str(write_cfg(tmp_path)), "halt"])
    bot.apply_requests()
    assert state.halted == "ručně (příkaz halt)"


@pytest.mark.skipif(sys.platform == "win32", reason="potřebuje fcntl")
def test_run_refuses_when_lock_is_held(tmp_path):
    held = acquire_lock(tmp_path)  # jiný otevřený soubor = jako druhý proces
    try:
        with pytest.raises(SystemExit) as e:
            main(["--config", str(write_cfg(tmp_path)), "run"])
        assert "Bot už běží" in str(e.value)
        assert not (tmp_path / "state.json").exists()  # stav se ani nenačetl
    finally:
        held.close()


def test_run_forever_sends_startup_notices(tmp_path):
    bot, rpc, state, jup, notes = make_bot(tmp_path, use_websocket=False)
    state.halted = "test"
    state.recovery_note = "⚠️ obnoveno ze zálohy"
    bot.stop.set()  # jen start a hned konec
    bot.run_forever()
    starts = [i for i, m in enumerate(notes.messages) if m.startswith("🤖 Copytrader běží")]
    assert starts and notes.messages[starts[0] + 1] == "⚠️ obnoveno ze zálohy"
    assert notes.messages[starts[0] + 2].startswith("⛔ Nákupy jsou zastavené (test)")
