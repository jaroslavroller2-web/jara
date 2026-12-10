"""Adaptivní dotazování (websocket doručuje -> záložní dotaz jen po ws_poll_interval_sec)
a počítání RPC dotazů za den (heartbeat, status, rpc_daily_budget)."""
import logging
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

import copytrader.__main__ as cli
import copytrader.bot as botmod
from copytrader.config import Config, Trader, load_config
from copytrader.executor import PaperExecutor
from copytrader.rpc import USAGE_FILE, RpcUsage, SolanaRpc, local_day, read_usage, usage_text
from copytrader.state import State
from fixtures import WALLET
from test_bot import NOW, FakeJupiter, Silent
from test_liveness import clocked
from test_prereq import write_cfg


class FakeWatcher:
    def __init__(self, connected=True, delivering=True):
        self.connected, self.delivering = connected, delivering


def polling_bot(tmp_path, **cfg):
    cfg.setdefault("poll_interval_sec", 2)
    cfg.setdefault("exit_check_sec", 15)
    return clocked(tmp_path, **cfg)


# --- tempo dotazování --------------------------------------------------------------

def test_poll_interval_slows_only_while_websocket_delivers(tmp_path):
    bot, _, _, _, _ = polling_bot(tmp_path)
    assert bot.cfg.ws_poll_interval_sec == 20  # výchozí
    assert bot.poll_interval() == 2  # bez websocketu
    bot.watcher = FakeWatcher(connected=True, delivering=False)  # publicnode: odběr bez zpráv
    assert bot.poll_interval() == 2
    bot.watcher = FakeWatcher(connected=True, delivering=True)
    assert bot.poll_interval() == 20 and bot.ws_delivering()
    bot.watcher.connected = False  # spojení spadlo – hned zpátky na rychlé dotazování
    assert bot.poll_interval() == 2 and not bot.ws_delivering()


def test_ws_poll_interval_off_or_smaller_never_polls_faster(tmp_path):
    bot, _, _, _, _ = polling_bot(tmp_path, ws_poll_interval_sec=0)
    bot.watcher = FakeWatcher()
    assert bot.poll_interval() == 2
    bot.cfg.poll_interval_sec, bot.cfg.ws_poll_interval_sec = 30, 20
    assert bot.poll_interval() == 30


class FakeEvent:
    """threading.Event pro run_forever: wait() posune řízené hodiny místo čekání."""

    def __init__(self, loop):
        self.loop, self.flag = loop, False

    def is_set(self):
        return self.flag

    def set(self):
        self.flag = True

    def clear(self):
        self.flag = False

    def wait(self, timeout=None):
        return self.loop.waited(self, timeout)


class Loop:
    """run_forever s řízenými hodinami, falešným websocketem a počítáním dotazů a výstupů."""

    def __init__(self, tmp_path, monkeypatch, until, actions=None, delivering=True, trades=(), **cfg):
        cfg.setdefault("trader_reconcile_min", 0)
        cfg.setdefault("stall_alert_sec", 0)
        bot, rpc, state, notes, clock = polling_bot(tmp_path, use_websocket=True, **cfg)
        state.last_alive = None  # první start – bez hlášení o výpadku
        self.bot, self.notes, self.clock = bot, notes, clock
        self.until, self.actions = until, dict(actions or {})
        self.polls, self.exits, self.reconciles, self.waits = [], [], [], []
        self.trades = sorted(trades)  # kdy RPC začne vracet obchod tradera (s od startu)
        self.seen = []  # kdy ho dotaz načetl
        self.watcher = None
        loop = self

        class Watcher(FakeWatcher):
            def __init__(self, url, wallets, wake):
                super().__init__(connected=True, delivering=delivering)
                self.wake = wake
                loop.watcher = self

            def start(self):
                pass

            def stop(self):
                pass

        ns = SimpleNamespace(Event=lambda: FakeEvent(self), current_thread=threading.current_thread,
                             main_thread=threading.main_thread, Thread=threading.Thread)
        monkeypatch.setattr(botmod, "threading", ns)
        monkeypatch.setattr(botmod, "TradeWatcher", Watcher)
        monkeypatch.setattr(botmod.time, "sleep", lambda s: None)

        def poll():
            t = round(clock.mono() - 1000.0, 3)
            self.polls.append(t)
            while self.trades and self.trades[0] <= t:
                self.trades.pop(0)
                self.seen.append(t)
                bot.tx_processed += 1
            return (1, 0)

        monkeypatch.setattr(bot, "poll_once", poll)
        monkeypatch.setattr(bot, "check_exits", lambda: self.exits.append(round(clock.mono() - 1000.0, 3)))
        monkeypatch.setattr(bot, "reconcile_all", lambda: self.reconciles.append(clock.mono() - 1000.0))

    def waited(self, event, timeout):
        if event is not self.watcher.wake:  # vlákna hlídače (tady vypnutá)
            return False
        self.waits.append(timeout)
        assert timeout is not None and timeout >= 0
        if event.flag:  # jako threading.Event: už nastavené = vrátit hned
            return True
        self.clock.run(timeout)
        t = self.clock.mono() - 1000.0
        for at in sorted(self.actions):
            if at <= t:
                self.actions.pop(at)(self)
        if t > self.until:
            self.bot.stop.set()
        return event.flag

    def run(self):
        self.bot.run_forever()
        return self


def test_delivering_websocket_polls_every_ws_interval_exits_unchanged(tmp_path, monkeypatch):
    loop = Loop(tmp_path, monkeypatch, until=120).run()
    assert loop.polls == [0, 20, 40, 60, 80, 100, 120]  # ne každé 2 s
    assert loop.exits == [0, 15, 30, 45, 60, 75, 90, 105, 120]  # kontrola cen beze změny
    assert max(loop.waits) <= 15


def test_websocket_wakeup_polls_immediately(tmp_path, monkeypatch):
    def notify(loop):
        loop.clock.run(1)  # zpráva o obchodu 1 s po kontrole cen
        loop.watcher.wake.set()

    loop = Loop(tmp_path, monkeypatch, until=60, actions={30: notify}, trades=[31]).run()
    assert 31 in loop.polls  # hned po probuzení, ne až v 40
    assert loop.seen == [31]
    assert loop.polls == [0, 20, 31, 51]  # obchod načtený -> další záloha zase za 20 s


def test_websocket_wakeup_keeps_fast_polling_until_rpc_has_the_trade(tmp_path, monkeypatch):
    """Websocket ohlásí obchod dřív, než ho getSignaturesForAddress vrátí (zpoždění indexu RPC):
    dotaz hned po probuzení nic nenajde -> dál po poll_interval_sec, ne až za 20 s."""
    def notify(loop):
        loop.clock.run(1)
        loop.watcher.wake.set()

    loop = Loop(tmp_path, monkeypatch, until=60, actions={30: notify}, trades=[32]).run()
    assert loop.seen == [33]  # 2 s po zprávě, ne 20 s
    assert loop.polls == [0, 20, 31, 33, 53]  # po načtení zase jen záloha


def test_websocket_wakeup_fast_polling_ends_after_window(tmp_path, monkeypatch):
    """Probuzení bez nové transakce (třeba znovupřipojení): rychle jen WS_WAKE_FAST_SEC."""
    def notify(loop):
        loop.clock.run(1)
        loop.watcher.wake.set()

    loop = Loop(tmp_path, monkeypatch, until=70, actions={30: notify}).run()
    assert botmod.WS_WAKE_FAST_SEC == 10
    assert loop.polls == [0, 20, 31, 33, 35, 37, 39, 59]
    assert loop.bot.poll_interval() == 20


def test_wake_set_between_check_and_clear_is_not_lost(tmp_path, monkeypatch):
    """Vlákno websocketu nastaví wake hned po wake.is_set() (ještě před clear) – probuzení se
    nesmí smazat, dotaz musí proběhnout hned, ne až v další záloze."""
    fired = []
    orig_is_set = FakeEvent.is_set

    def is_set(self):
        r = orig_is_set(self)
        t = loop.clock.mono() - 1000.0
        if loop.watcher is not None and self is loop.watcher.wake and t >= 30 and not fired:
            fired.append(t)
            self.flag = True  # zpráva z websocketu přesně mezi is_set() a clear()
        return r

    loop = Loop(tmp_path, monkeypatch, until=45, trades=[30])
    monkeypatch.setattr(FakeEvent, "is_set", is_set)
    loop.run()
    assert fired == [30]
    assert loop.polls == [0, 20, 30]  # v 30, ne až ve 40


def test_websocket_drop_returns_to_fast_polling(tmp_path, monkeypatch):
    def drop(loop):
        loop.watcher.connected = False

    loop = Loop(tmp_path, monkeypatch, until=50, actions={40: drop}).run()
    assert loop.polls[:3] == [0, 20, 40]
    assert loop.polls[3:] == [42, 44, 46, 48, 50]  # bez websocketu zase poll_interval_sec


def test_no_websocket_keeps_poll_interval(tmp_path, monkeypatch):
    # veřejné RPC: odběr potvrdí, zprávy nepošle
    loop = Loop(tmp_path, monkeypatch, until=10, delivering=False).run()
    assert loop.polls == [0, 2, 4, 6, 8, 10]


def test_sleep_gap_polls_and_reconciles_right_away_in_websocket_mode(tmp_path, monkeypatch):
    """Po spánku počítače (monotónní čas stál) dohledat hned, i když by záloha nebyla na řadě."""
    def sleep(loop):
        loop.clock.sleep(30 * 60)

    loop = Loop(tmp_path, monkeypatch, until=40, actions={5: sleep}).run()
    assert loop.polls[:2] == [0, 15]  # 15 = kolo po probuzení (ne až ve 20)
    assert len(loop.reconciles) == 1  # zůstatky traderů po výpadku
    msgs = loop.notes.messages
    i = next(i for i, m in enumerate(msgs) if m.startswith("😴"))
    assert msgs[i + 1].startswith("✅ Dohledáno:")


def test_ping_stale_limit_covers_slow_websocket_polling(tmp_path):
    bot, _, _, _, _ = polling_bot(tmp_path, stall_alert_sec=0, exit_check_sec=600, ws_poll_interval_sec=60,
                                  poll_interval_sec=2)
    assert bot.ping_stale_sec() == 300  # 3 × 60 s < 300 s
    bot.cfg.poll_interval_sec, bot.cfg.ws_poll_interval_sec = 200, 0
    assert bot.ping_stale_sec() == 600


# --- počítání RPC dotazů -------------------------------------------------------------

class Resp:
    def __init__(self, code, data=None):
        self.status_code, self.data = code, data or {}

    def raise_for_status(self):
        pass

    def json(self):
        return self.data


def test_solana_rpc_counts_every_attempt(monkeypatch):
    rpc = SolanaRpc("https://rpc.example", retries=3)
    answers = [Resp(429), Resp(200, {"result": 7}), Resp(200, {"result": 8})]
    monkeypatch.setattr(rpc.session, "post", lambda *a, **k: answers.pop(0))
    monkeypatch.setattr("copytrader.rpc.time.sleep", lambda s: None)
    assert rpc.call("getSlot") == 7
    assert rpc.usage.today() == 2  # i opakování po 429 se účtuje
    rpc.call("getSlot")
    assert rpc.usage.today() == 3


def test_usage_resets_at_local_midnight_and_survives_restart(tmp_path):
    now = [NOW]
    usage = RpcUsage(now=lambda: now[0])
    usage.add(5)
    usage.save(tmp_path)
    assert read_usage(tmp_path, now[0]) == 5
    again = RpcUsage(now=lambda: now[0])
    again.add(1)  # dotazy před načtením se neztratí
    again.restore(tmp_path)
    assert again.today() == 6
    now[0] += 86400
    assert again.today() == 0 and read_usage(tmp_path, now[0]) == 0  # soubor ze včerejška
    fresh = RpcUsage(now=lambda: now[0])
    fresh.restore(tmp_path)
    assert fresh.today() == 0


def test_read_usage_fails_softly(tmp_path):
    assert read_usage(tmp_path, NOW) is None  # bot ještě neměřil
    (tmp_path / USAGE_FILE).write_text("{rozbité")
    assert read_usage(tmp_path, NOW) is None
    RpcUsage().save(tmp_path / "neexistuje")  # chyba zápisu bota neshodí


def test_usage_text_budget():
    assert usage_text(None, 80000) == "RPC dotazů dnes: zatím neměřeno"
    assert usage_text(1200, 80000) == "RPC dotazů dnes: 1200 (rozpočet 80000)"
    assert "⚠️ nad denním rozpočtem 80000" in usage_text(80001, 80000)
    assert usage_text(10**6, 0) == "RPC dotazů dnes: 1000000"  # 0 = vypnuto


def usage_bot(tmp_path, **cfg):
    bot, rpc, state, notes, clock = polling_bot(tmp_path, **cfg)
    rpc.usage = RpcUsage(now=clock.now)
    return bot, rpc, notes, clock


def test_heartbeat_shows_rpc_calls_and_polling(tmp_path):
    bot, rpc, notes, _ = usage_bot(tmp_path, rpc_daily_budget=100)
    rpc.usage.add(42)
    msg = bot.heartbeat()
    assert "RPC dotazů dnes: 42 (rozpočet 100). Dotazování každých 2 s." in msg
    bot.watcher = FakeWatcher()
    rpc.usage.add(100)
    msg = bot.heartbeat()
    assert "RPC dotazů dnes: 142 ⚠️ nad denním rozpočtem 100" in msg
    assert "Dotazování každých 20 s (websocket doručuje)." in msg
    assert read_usage(tmp_path, NOW) == 142  # heartbeat zároveň uloží počet pro status


def test_heartbeat_without_counter(tmp_path):
    bot, _, _, _, _ = polling_bot(tmp_path)  # FakeRpc bez počítadla
    assert "RPC dotazů dnes: zatím neměřeno" in bot.heartbeat()


def test_budget_logged_once_a_day(tmp_path, caplog):
    bot, rpc, notes, clock = usage_bot(tmp_path, rpc_daily_budget=10)
    rpc.usage.add(10)
    assert not bot.check_rpc_budget()
    rpc.usage.add(1)
    with caplog.at_level(logging.WARNING):
        assert bot.check_rpc_budget()
        assert not bot.check_rpc_budget()
    assert "nad denním rozpočtem 10" in caplog.text
    clock.run(86400)
    rpc.usage.add(11)
    assert bot.check_rpc_budget()  # další den znovu
    bot.cfg.rpc_daily_budget = 0
    clock.run(86400)
    rpc.usage.add(10**6)
    assert not bot.check_rpc_budget()
    assert not any("rozpočt" in m for m in notes.messages)  # Telegram jen přes heartbeat


def test_bot_continues_todays_count_after_restart(tmp_path):
    usage = RpcUsage(now=lambda: NOW)
    usage.add(500)
    usage.save(tmp_path)
    cfg = Config(traders=[Trader("orangie", WALLET)], state_dir=str(tmp_path))
    rpc = SimpleNamespace(usage=RpcUsage(now=lambda: NOW))
    state = State.load(tmp_path, cfg.paper_start_sol)
    bot = botmod.CopyBot(cfg, rpc, PaperExecutor(cfg, FakeJupiter(), state), state, Silent(), now=lambda: NOW)
    assert bot.rpc_usage.today() == 500
    rpc.usage.add(1)
    bot.mark_clean_shutdown()
    assert read_usage(tmp_path, NOW) == 501


def test_status_shows_rpc_calls(tmp_path, capsys):
    cfg = write_cfg(tmp_path, "rpc_daily_budget: 1000\n")
    print_status = lambda: (cli.cmd_status(SimpleNamespace(config=str(cfg))), capsys.readouterr().out)[1]
    assert "RPC dotazů dnes: zatím neměřeno" in print_status()
    usage = RpcUsage()
    usage.add(1500)
    usage.save(tmp_path)
    assert "RPC dotazů dnes: 1500 ⚠️ nad denním rozpočtem 1000" in print_status()


# --- konfigurace -----------------------------------------------------------------

def test_config_keys_and_validation(tmp_path):
    cfg = load_config(write_cfg(tmp_path))
    assert cfg.ws_poll_interval_sec == 20 and cfg.rpc_daily_budget == 80000
    cfg = load_config(write_cfg(tmp_path, "ws_poll_interval_sec: 0\nrpc_daily_budget: 0\n"))
    assert cfg.ws_poll_interval_sec == 0 and cfg.rpc_daily_budget == 0
    with pytest.raises(SystemExit, match="ws_poll_interval_sec"):
        load_config(write_cfg(tmp_path, "ws_poll_interval_sec: 61\n"))
    with pytest.raises(SystemExit, match="rpc_daily_budget"):
        load_config(write_cfg(tmp_path, "rpc_daily_budget: -1\n"))


def test_example_config_has_new_keys():
    raw = yaml.safe_load((Path(__file__).parent.parent / "config.example.yaml").read_text())
    assert raw["ws_poll_interval_sec"] == 20 and raw["rpc_daily_budget"] == 80000


def test_local_day_matches_bot_day(tmp_path):
    bot, _, _, _, clock = polling_bot(tmp_path)
    assert local_day(clock.now()) == bot.day() == time.strftime("%Y-%m-%d", time.localtime(NOW))
