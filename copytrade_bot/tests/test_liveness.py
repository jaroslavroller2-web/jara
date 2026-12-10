"""Hlídání, že bot žije: zaseknutí, healthcheck ping, systemd watchdog, výpadek RPC a Jupiteru,
spánek/restart (outages.csv), uptime.json, dvojitý nákup, hodiny, log s datem, caffeinate."""
import csv
import json
import logging
import os
import socket
import time

import pytest

import copytrader.bot as botmod
from copytrader import liveness
from copytrader.config import Config, load_config
from copytrader.executor import Fill
from copytrader.liveness import (UptimeLog, add_file_log, keep_mac_awake, ping_healthcheck, record_outage,
                                 sd_notify, uptime_summary)
from copytrader.parser import parse_swap
from copytrader.redact import LOG_DATEFMT, LOG_FORMAT, MASK, redact
from copytrader.rpc import RpcError
from copytrader.state import Position, State
from fixtures import MINT, WALLET, buy_tx, sell_tx
from test_bot import NOW, FakeRpc, make_bot
from test_prereq import write_cfg

TOKENS = 5_000_000_000
HC = "https://hc-ping.com/1234abcd-0000-1111-2222-333344445555"


class Clock:
    """Řízené hodiny: wall = time.time(), mono = time.monotonic() (při spánku stojí)."""

    def __init__(self, wall=NOW, mono=1000.0):
        self.wall, self.mono_t = float(wall), float(mono)

    def now(self):
        return self.wall

    def mono(self):
        return self.mono_t

    def run(self, sec):  # bot běží
        self.wall += sec
        self.mono_t += sec

    def sleep(self, sec):  # počítač spí: monotónní čas stojí
        self.wall += sec


def clocked(tmp_path, **cfg):
    bot, rpc, state, jup, notes = make_bot(tmp_path, **cfg)
    clock = Clock()
    bot.now, bot.mono = clock.now, clock.mono
    bot.beat_wall, bot.beat_mono = clock.now(), clock.mono()
    bot._watchdog_at = -1e18
    return bot, rpc, state, notes, clock


# --- zaseknutí ----------------------------------------------------------------

def test_stall_alert_fires_once_and_recovers(tmp_path, caplog):
    bot, _, _, notes, clock = clocked(tmp_path, gap_alert_sec=1000)  # souhrn po výpadku má vlastní test
    bot._beat("sledování orangie")
    clock.run(200)
    assert not bot.check_stall()
    clock.run(150)  # 350 s bez postupu
    with caplog.at_level(logging.ERROR, logger="copytrader"):
        assert bot.check_stall()
    assert not bot.check_stall()  # jen jednou
    stalls = [m for m in notes.messages if m.startswith("🧊")]
    assert stalls == ["🧊 Bot se zasekl: 6 min bez průchodu smyčkou (poslední krok: sledování orangie). "
                      "Stop lossy teď nefungují."]
    assert "Kde stojí vlákna" in caplog.text and "Vlákno" in caplog.text
    bot._beat("smyčka")  # rozjel se
    assert notes.messages[-1].startswith("✅ Bot zase běží (zaseknutí 6 min)")
    assert not bot.check_stall()


def test_stall_does_not_fire_while_computer_sleeps(tmp_path):
    bot, _, _, notes, clock = clocked(tmp_path)
    bot._beat("smyčka")
    clock.sleep(3600)  # monotónní čas stojí
    assert not bot.check_stall()


def test_stall_alert_off(tmp_path):
    bot, _, _, _, clock = clocked(tmp_path, stall_alert_sec=0)
    clock.run(10_000)
    assert not bot.check_stall()


# --- healthcheck (dead-man's switch) --------------------------------------------

def test_healthcheck_pings_only_while_loop_runs(tmp_path):
    bot, _, _, _, clock = clocked(tmp_path)
    bot.cfg.healthcheck_url = HC
    calls = []
    bot.http_get = lambda url, timeout: calls.append((url, timeout))
    bot._loop_done()
    bot._beat("smyčka")
    assert bot.ping_healthcheck()
    assert calls == [(HC, 5)]
    clock.run(400)  # zaseknutý – pingy přestanou, healthchecks.io se ozve samo
    assert not bot.ping_healthcheck()
    assert len(calls) == 1


def test_healthcheck_sends_fail_while_rpc_down(tmp_path):
    bot, _, _, _, clock = clocked(tmp_path)
    bot.cfg.healthcheck_url = HC + "/"
    calls = []
    bot.http_get = lambda url, timeout: calls.append(url)
    bot.rpc_fail_since = clock.now()
    clock.run(200)
    bot._loop_done()
    bot._beat("smyčka")
    bot.ping_healthcheck()
    assert calls == [HC + "/fail"]


def test_healthcheck_stops_on_hang_with_stall_alert_off(tmp_path):
    """stall_alert_sec: 0 vypne jen zprávu „🧊“ – zaseknutá smyčka pingovat nesmí ani tak."""
    bot, _, _, notes, clock = clocked(tmp_path, stall_alert_sec=0, poll_interval_sec=30, exit_check_sec=20)
    bot.cfg.healthcheck_url = HC
    calls = []
    bot.http_get = lambda url, timeout: calls.append(url)
    bot._loop_done()
    bot._beat("smyčka")
    clock.run(200)
    assert bot.ping_healthcheck()
    clock.run(3600)  # hlavní vlákno visí hodinu na síťovém volání
    assert not bot.ping_healthcheck()
    assert calls == [HC]
    assert not any(m.startswith("🧊") for m in notes.messages)  # zpráva o zaseknutí zůstává vypnutá


def test_healthcheck_stale_limit_follows_slow_loop(tmp_path):
    bot, _, _, _, clock = clocked(tmp_path, stall_alert_sec=0, poll_interval_sec=600, exit_check_sec=600)
    bot.cfg.healthcheck_url = HC
    bot.http_get = lambda url, timeout: None
    bot._loop_done()
    bot._beat("smyčka")
    clock.run(1000)  # kolo trvá 10 min – to není zaseknutí
    assert bot.ping_healthcheck()
    clock.run(1000)
    assert not bot.ping_healthcheck()


def test_no_healthcheck_ping_until_first_full_loop(tmp_path, monkeypatch):
    """Pád v prvním kole (systemd restartuje každých ~10 s) nesmí držet healthchecks.io zelené."""
    bot, rpc, state, notes, clock = clocked(tmp_path, use_websocket=False, poll_interval_sec=0)
    monkeypatch.setattr(botmod.time, "sleep", lambda s: None)
    bot.cfg.healthcheck_url = HC
    calls = []
    bot.http_get = lambda url, timeout: calls.append(url)

    def boom():
        raise OSError("trades.csv: Permission denied")

    monkeypatch.setattr(bot, "check_exits", boom)
    with pytest.raises(OSError):
        bot.run_forever()
    assert calls == []
    assert not bot.ping_healthcheck()  # ani vlákno pingů


def test_healthcheck_ping_starts_after_first_full_loop(tmp_path, monkeypatch):
    seen = []

    def ping(bot, clock):
        seen.append(bot.ping_healthcheck())

    bot, state, notes, clock, calls = loop_bot(tmp_path, monkeypatch, [ping, ping])
    bot.cfg.healthcheck_url = HC
    pings = []
    bot.http_get = lambda url, timeout: pings.append(url)
    bot.run_forever()
    assert seen == [False, True]  # v prvním kole ještě ne, po jeho dokončení ano
    assert pings == [HC, HC]  # hned po prvním celém kole, pak z druhého kola


def test_healthcheck_errors_never_raise():
    def boom(url, timeout):
        raise OSError(f"spojení selhalo {url}")
    assert ping_healthcheck(HC, http_get=boom) is False
    assert ping_healthcheck("", http_get=boom) is False


def test_healthcheck_url_from_env_and_redacted(tmp_path, monkeypatch):
    monkeypatch.setenv("HEALTHCHECK_URL", HC)
    assert load_config(write_cfg(tmp_path)).healthcheck_url == HC
    assert HC not in redact(f"chyba {HC}/fail") and MASK in redact(f"chyba {HC}/fail")
    monkeypatch.setenv("HEALTHCHECK_URL", "hc-ping.com/x")  # bez https:// – ignorovat
    assert load_config(write_cfg(tmp_path)).healthcheck_url is None
    monkeypatch.delenv("HEALTHCHECK_URL")
    assert load_config(write_cfg(tmp_path)).healthcheck_url is None


# --- systemd watchdog -----------------------------------------------------------

@pytest.mark.skipif(not hasattr(socket, "AF_UNIX"), reason="unix socket")
def test_sd_notify_writes_to_socket(tmp_path):
    path = str(tmp_path / "notify.sock")
    server = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    server.bind(path)
    server.settimeout(2)
    try:
        assert sd_notify("WATCHDOG=1", env={"NOTIFY_SOCKET": path})
        assert server.recv(100) == b"WATCHDOG=1"
    finally:
        server.close()


def test_sd_notify_noop_without_socket(tmp_path):
    assert sd_notify("WATCHDOG=1", env={}) is False
    assert sd_notify("WATCHDOG=1", env={"NOTIFY_SOCKET": "relative/path"}) is False
    assert sd_notify("WATCHDOG=1", env={"NOTIFY_SOCKET": str(tmp_path / "nikdo.sock")}) is False  # chyba se spolkne


def test_beat_pings_watchdog(tmp_path, monkeypatch):
    bot, _, _, _, clock = clocked(tmp_path)
    sent = []
    monkeypatch.setattr(botmod, "sd_notify", lambda msg: sent.append(msg))
    bot._beat("a")
    bot._beat("b")  # do sekundy podruhé ne
    clock.run(2)
    bot._beat("c")
    assert sent == ["WATCHDOG=1", "WATCHDOG=1"]


# --- výpadek RPC ------------------------------------------------------------------

class DownRpc(FakeRpc):
    down = True

    def signatures_for_address(self, address, limit=20, until=None, before=None):
        if self.down:
            raise RpcError("getSignaturesForAddress selhalo: HTTP 429 https://rpc.example/?api-key=tajne123456")
        return super().signatures_for_address(address, limit, until)


def test_poll_once_returns_counts(tmp_path):
    bot, rpc, *_ = make_bot(tmp_path)
    assert bot.poll_once() == (1, 0)
    down = DownRpc()
    down.history = rpc.history
    bot.rpc = down
    assert bot.poll_once() == (0, 1)


def test_rpc_down_alert_once_and_recovery(tmp_path):
    bot, rpc, state, notes, clock = clocked(tmp_path)
    down = DownRpc()
    down.history = rpc.history
    bot.rpc = down
    for _ in range(5):  # 4 min výpadku po minutě
        bot._after_poll(*bot.poll_once())
        clock.run(60)
    alerts = [m for m in notes.messages if m.startswith("📡 RPC") and "nefunguje" in m]
    assert len(alerts) == 1
    assert "Obchody traderů teď nevidím" in alerts[0] and "tajne123456" not in alerts[0]
    assert bot.rpc_down()
    down.down = False
    bot._after_poll(*bot.poll_once())
    bot._after_poll(*bot.poll_once())
    assert [m for m in notes.messages if "RPC zase funguje" in m] == ["📡 RPC zase funguje (výpadek 5 min)."]
    assert bot.rpc_fail_since is None


def test_short_rpc_blip_is_quiet(tmp_path):
    bot, rpc, state, notes, clock = clocked(tmp_path)
    bot._after_poll(0, 1)
    clock.run(60)
    bot._after_poll(1, 0)
    assert not [m for m in notes.messages if "📡" in m]


# --- výpadek Jupiteru ---------------------------------------------------------

def test_jupiter_down_alert_once_and_recovery(tmp_path):
    bot, rpc, state, notes, clock = clocked(tmp_path, exit_check_sec=0)
    rpc.add(buy_tx(2.0, TOKENS, sig="b1"))
    bot.poll_once()
    assert MINT in state.positions
    bot.executor.jup.down = True
    for _ in range(12):
        bot.check_exits()
        clock.run(60)
    assert len([m for m in notes.messages if m.startswith("💱 Jupiter") and "nedává ceny" in m]) == 1
    bot.executor.jup.down = False
    bot.check_exits()
    bot.check_exits()
    assert len([m for m in notes.messages if "Jupiter zase dává ceny" in m]) == 1


# --- spánek, zaseknutí, restart --------------------------------------------------

def loop_bot(tmp_path, monkeypatch, events):
    """run_forever s řízenými hodinami; events[i] se zavolá v i-tém kole místo sledování."""
    bot, rpc, state, notes, clock = clocked(tmp_path, use_websocket=False, exit_check_sec=1e6,
                                            poll_interval_sec=0, trader_reconcile_min=0)
    monkeypatch.setattr(botmod.time, "sleep", lambda s: None)
    state.last_alive = None  # jako první start (make_bot už jednou sledoval)
    calls = {"exits": 0, "reconcile": 0, "poll": 0}

    def poll():
        i = calls["poll"]
        calls["poll"] += 1
        if i < len(events):
            events[i](bot, clock)
        else:
            bot.stop.set()
        bot._beat("sledování")
        return (1, 0)

    def exits():
        calls["exits"] += 1

    def reconcile():
        calls["reconcile"] += 1

    monkeypatch.setattr(bot, "poll_once", poll)
    monkeypatch.setattr(bot, "check_exits", exits)
    monkeypatch.setattr(bot, "reconcile_all", reconcile)
    return bot, state, notes, clock, calls


def outages(tmp_path):
    with open(tmp_path / "outages.csv", newline="") as f:
        return list(csv.DictReader(f))


def test_sleep_gap_forces_exits_reconcile_and_summary(tmp_path, monkeypatch):
    def sleep(bot, clock):
        clock.sleep(30 * 60)
        bot.tx_processed += 7
        bot.trader_sells_copied += 1
        bot.skipped_old += 5

    bot, state, notes, clock, calls = loop_bot(tmp_path, monkeypatch, [lambda b, c: None, sleep])
    bot.run_forever()
    assert calls["exits"] == 2  # po startu a hned po probuzení (exit_check_sec je obří)
    assert calls["reconcile"] == 1  # jen po výpadku (trader_reconcile_min 0)
    i = next(i for i, m in enumerate(notes.messages) if m.startswith("😴"))
    assert notes.messages[i] == "😴 Bot 30 min nejel (počítač spal). Dohledávám zmeškané obchody…"
    assert notes.messages[i + 1] == "✅ Dohledáno: 7 transakcí, 1 prodejů tradera zkopírováno, 5 starých přeskočeno."
    rows = outages(tmp_path)
    assert len(rows) == 1 and rows[0]["cause"] == "sleep" and float(rows[0]["minutes"]) == 30.0


def test_hang_gap_is_reported_as_stall(tmp_path, monkeypatch):
    def hang(bot, clock):
        clock.run(200)  # síť visela 200 s, monotónní čas běžel

    bot, state, notes, clock, calls = loop_bot(tmp_path, monkeypatch, [lambda b, c: None, hang])
    bot.run_forever()
    assert any(m.startswith("😴 Bot 3 min nejel (zaseknutí/výpadek)") for m in notes.messages)
    assert outages(tmp_path)[0]["cause"] == "stall"


def test_stall_then_gap_sends_one_combined_message(tmp_path, monkeypatch):
    def hang(bot, clock):
        clock.run(400)
        assert bot.check_stall()

    bot, state, notes, clock, calls = loop_bot(tmp_path, monkeypatch, [lambda b, c: None, hang])
    bot.run_forever()
    assert [m for m in notes.messages if m.startswith("✅ Bot zase běží")] == [
        "✅ Bot zase běží (zaseknutí 7 min). Dohledávám zmeškané obchody…"]
    assert not any(m.startswith("😴") for m in notes.messages)


def test_restart_after_ten_minutes_writes_outage(tmp_path, monkeypatch):
    bot, state, notes, clock, calls = loop_bot(tmp_path, monkeypatch, [lambda b, c: None])
    state.last_alive, state.clean_shutdown = NOW - 600, True
    bot.run_forever()
    rows = outages(tmp_path)
    assert len(rows) == 1 and rows[0]["cause"] == "restart" and float(rows[0]["minutes"]) == 10.0
    assert "😴 Bot 10 min nejel (restart). Dohledávám zmeškané obchody…" in notes.messages
    assert any(m.startswith("✅ Dohledáno: 0 transakcí") for m in notes.messages)
    assert calls["reconcile"] == 1
    saved = State.load(tmp_path, 5)
    assert saved.clean_shutdown and saved.last_alive == NOW


def test_crash_is_told_from_restart(tmp_path, monkeypatch):
    bot, state, notes, clock, calls = loop_bot(tmp_path, monkeypatch, [])
    state.last_alive, state.clean_shutdown = NOW - 900, False  # bez řádného ukončení
    bot.run_forever()
    assert outages(tmp_path)[0]["cause"] == "crash"
    assert any("pád nebo vypnutí" in m for m in notes.messages)


def test_quick_crash_restart_is_recorded(tmp_path, monkeypatch):
    """Smyčka pádů pod systemd (restart za ~15 s): každý pád do outages.csv a oznámit."""
    bot, state, notes, clock, calls = loop_bot(tmp_path, monkeypatch, [])
    state.last_alive, state.clean_shutdown = NOW - 15, False
    bot.run_forever()
    rows = outages(tmp_path)
    assert len(rows) == 1 and rows[0]["cause"] == "crash"
    assert "😴 Bot 15 s nejel (pád nebo vypnutí bez ukončení). Dohledávám zmeškané obchody…" in notes.messages
    assert calls["reconcile"] == 1


def test_crash_alert_respects_gap_alert_off(tmp_path, monkeypatch):
    bot, state, notes, clock, calls = loop_bot(tmp_path, monkeypatch, [])
    bot.cfg.gap_alert_sec = 0
    state.last_alive, state.clean_shutdown = NOW - 15, False
    bot.run_forever()
    assert not (tmp_path / "outages.csv").exists()


def test_quick_restart_is_quiet(tmp_path, monkeypatch):
    bot, state, notes, clock, calls = loop_bot(tmp_path, monkeypatch, [])
    state.last_alive, state.clean_shutdown = NOW - 30, True
    bot.run_forever()
    assert not (tmp_path / "outages.csv").exists()
    assert not any(m.startswith("😴") for m in notes.messages)


def test_startup_marks_unclean_until_stopped(tmp_path, monkeypatch):
    seen = []

    def check(bot, clock):
        seen.append(State.load(tmp_path, 5).clean_shutdown)

    bot, state, notes, clock, calls = loop_bot(tmp_path, monkeypatch, [check])
    state.clean_shutdown = True
    bot.run_forever()
    assert seen == [False]  # pád za běhu = crash
    assert State.load(tmp_path, 5).clean_shutdown


def test_old_state_without_liveness_fields_loads(tmp_path):
    (tmp_path / "state.json").write_text(json.dumps({"last_signatures": {}, "positions": {}}))
    s = State.load(tmp_path, 1.0)
    assert s.last_alive is None and not s.clean_shutdown and s.duplicates == 0 and s.recent_entry_sigs == {}
    s.last_alive, s.duplicates, s.recent_entry_sigs = 5.0, 2, {"x": 1.0}
    s.save()
    s2 = State.load(tmp_path, 1.0)
    assert (s2.last_alive, s2.duplicates, s2.recent_entry_sigs) == (5.0, 2, {"x": 1.0})


# --- uptime -----------------------------------------------------------------------

def test_uptime_counts_minutes_once_and_trims_to_120_days(tmp_path):
    up = UptimeLog(tmp_path)
    base = 1_700_000_000 - 1_700_000_000 % 86400 + 12 * 3600
    old = base - 200 * 86400
    up.mark(old)
    for s in range(0, 180, 10):  # 3 minuty, každá jednou
        up.mark(base + s)
    up.mark(base, "rpc_error_min")
    up.flush(base + 200)
    up.mark(base + 200)  # stejná minuta jako před uložením? ne – 4. minuta
    up.flush(base + 260)
    data = json.loads((tmp_path / "uptime.json").read_text())
    day = time.strftime("%Y-%m-%d", time.localtime(base))
    assert data["days"][day] == {"alive_min": 4, "rpc_error_min": 1}
    assert time.strftime("%Y-%m-%d", time.localtime(old)) not in data["days"]


def test_uptime_summary(tmp_path):
    now = time.time()
    up = UptimeLog(tmp_path)
    for m in range(0, 100):
        if m != 50:  # jedna minuta výpadek
            up.mark(now - 100 * 60 + m * 60 + 1)
    up.flush(now)
    data = json.loads((tmp_path / "uptime.json").read_text())
    data["since"] = now - 100 * 60
    (tmp_path / "uptime.json").write_text(json.dumps(data))
    record_outage(tmp_path, now - 3000, now - 3000 + 47 * 60, "sleep")
    text = uptime_summary(tmp_path, 1, 0, now=now)
    assert text == "Uptime 7 dní: 99,0 % (nejdelší výpadek 47 min), zmeškané výstupy: 1, duplicity: 0"
    assert "zatím neměřeno" in uptime_summary(tmp_path / "nic", 0, 0, now=now)


def test_poll_marks_uptime_and_heartbeat_shows_it(tmp_path):
    bot, rpc, state, notes, clock = clocked(tmp_path)
    clock.wall = time.time()
    bot._after_poll(1, 0)
    clock.run(60)
    bot._after_poll(0, 1)
    bot.flush_uptime()
    data = json.loads((tmp_path / "uptime.json").read_text())
    days = data["days"].values()  # (přes půlnoc dva dny)
    assert sum(d.get("alive_min", 0) for d in days) == 1 and sum(d.get("rpc_error_min", 0) for d in days) == 1
    assert "Uptime 7 dní:" in bot.heartbeat()


def test_status_shows_uptime(tmp_path, capsys):
    from copytrader.__main__ import main
    cfg = write_cfg(tmp_path)
    main(["--config", str(cfg), "status"])
    assert "Uptime 7 dní:" in capsys.readouterr().out


# --- dvojitý nákup ----------------------------------------------------------------

def test_duplicate_buy_on_same_signal_halts(tmp_path):
    bot, rpc, state, jup, notes = make_bot(tmp_path)
    tx = buy_tx(2.0, TOKENS, sig="b1", block_time=NOW - 5)
    rpc.add(tx)
    bot.poll_once()
    rpc.add(sell_tx(TOKENS, TOKENS, 2.0, sig="s1", block_time=NOW - 4))
    bot.poll_once()
    assert MINT not in state.positions and "b1" in state.recent_entry_sigs
    # stejný obchod tradera dorazí znovu (např. po obnově stavu ze zálohy)
    bot.handle(bot.traders[0], parse_swap(tx, WALLET, "b1"))
    assert MINT in state.positions
    assert state.duplicates == 1 and state.halted and "dvojitý nákup" in state.halted
    assert any(m.startswith("❗ Dvojitý nákup na stejný signál") for m in notes.messages)
    assert State.load(tmp_path, 5).duplicates == 1


def test_duplicate_into_open_position_keeps_both_buys(tmp_path):
    bot, rpc, state, jup, notes = make_bot(tmp_path)
    rpc.add(buy_tx(2.0, TOKENS, sig="b1"))
    bot.poll_once()
    pos = state.positions[MINT]
    tokens, cost = pos.token_raw, pos.cost_sol
    bot.open_position("orangie", MINT, 6, Fill(token_raw=1000, sol=0.05, price_source="jupiter"), "b1")
    pos = state.positions[MINT]
    assert pos.token_raw == tokens + 1000 and abs(pos.cost_sol - cost - 0.05) < 1e-9
    assert state.duplicates == 1 and state.halted


def test_empty_trader_signature_is_never_a_duplicate(tmp_path):
    bot, rpc, state, jup, notes = make_bot(tmp_path)
    state.positions["X"] = Position(mint="X", trader="orangie", token_raw=1, decimals=6, cost_sol=0.1,
                                    opened_at=NOW, trader_entry_signature="")
    state.recent_entry_sigs[""] = NOW
    bot.open_position("orangie", MINT, 6, Fill(token_raw=1000, sol=0.05, price_source="jupiter"), "")
    assert state.duplicates == 0 and not state.halted


def test_closed_signature_forgotten_after_24h(tmp_path):
    bot, rpc, state, jup, notes = make_bot(tmp_path)
    state.recent_entry_sigs["b1"] = NOW - 25 * 3600
    assert not bot._is_duplicate("b1")
    bot.remember_closed("OTHER", "b2")
    assert state.recent_entry_sigs == {"b2": NOW}


# --- hodiny ------------------------------------------------------------------------

class ClockRpc:
    def __init__(self, block_time, missing=0):
        self.block_time, self.missing, self.asked = block_time, missing, []

    def get_slot(self):
        return 1000

    def get_block_time(self, slot):
        self.asked.append(slot)
        if len(self.asked) <= self.missing:
            raise RpcError("Block not available for slot")
        return self.block_time


def test_clock_skew_warns(tmp_path):
    bot, rpc, state, jup, notes = make_bot(tmp_path)
    bot.rpc = ClockRpc(NOW - 30, missing=1)
    assert bot.check_clock() == 30
    assert bot.rpc.asked == [1000, 998]
    assert notes.messages[-1].startswith("⏰ Hodiny počítače se liší od blockchainu o +30 s")


def test_small_skew_and_errors_are_quiet(tmp_path):
    bot, rpc, state, jup, notes = make_bot(tmp_path)
    before = len(notes.messages)
    bot.rpc = ClockRpc(NOW - 3)
    assert bot.check_clock() == 3
    bot.rpc = ClockRpc(NOW, missing=5)
    assert bot.check_clock() is None
    bot.rpc = FakeRpc()  # RPC bez getSlot
    assert bot.check_clock() is None
    assert len(notes.messages) == before


def test_clock_threshold_cannot_be_below_10(tmp_path):
    with pytest.raises(SystemExit):
        load_config(write_cfg(tmp_path, "max_clock_skew_sec: 5\n"))
    assert load_config(write_cfg(tmp_path, "max_clock_skew_sec: 0\n")).max_clock_skew_sec == 0


# --- log, Mac ---------------------------------------------------------------------

def test_log_format_contains_date():
    line = logging.Formatter(LOG_FORMAT, LOG_DATEFMT).format(
        logging.LogRecord("copytrader", logging.INFO, __file__, 1, "ahoj", None, None))
    assert time.strftime("%Y-%m-%d") in line


def test_file_log_only_outside_systemd_and_redacted(tmp_path, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "tajny-token-123456")
    assert add_file_log(tmp_path, env={"INVOCATION_ID": "abc"}) is None
    handler = add_file_log(tmp_path, env={})
    try:
        assert handler.maxBytes == 5 * 1024 * 1024 and handler.backupCount == 5
        logging.getLogger("copytrader").warning("chyba tajny-token-123456")
        handler.flush()
        text = (tmp_path / "bot.log").read_text()
        assert "tajny-token-123456" not in text and MASK in text and time.strftime("%Y-%m-%d") in text
    finally:
        logging.getLogger().removeHandler(handler)
        handler.close()


def test_caffeinate_on_mac_only():
    started = []

    def popen(args):
        started.append(args)
        return "proc"

    assert keep_mac_awake(True, platform="linux", popen=popen) is None
    assert keep_mac_awake(False, platform="darwin", popen=popen) is None
    assert keep_mac_awake(True, platform="darwin", popen=popen) == "proc"
    assert started == [["caffeinate", "-i", "-m", "-s", "-w", str(os.getpid())]]

    def missing(args):
        raise FileNotFoundError("caffeinate")
    assert keep_mac_awake(True, platform="darwin", popen=missing) is None


def test_config_defaults():
    cfg = Config()
    assert (cfg.healthcheck_ping_sec, cfg.stall_alert_sec, cfg.rpc_down_alert_sec, cfg.gap_alert_sec,
            cfg.max_clock_skew_sec, cfg.prevent_mac_sleep) == (60, 300, 180, 120, 10, True)
    assert liveness.MIN_CLOCK_SKEW_SEC == 10
