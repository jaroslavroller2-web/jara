import csv
import threading

import pytest
import requests

from copytrader import __main__ as cli
from copytrader.config import load_config
from copytrader.xsignal import XBuzz, XClient, XError, build_query, parse_search
from fixtures import MINT, buy_tx
from test_bot import make_bot

ORANGIE = "83b2LMf12aLec92kur3duRA8VvUkLaXUtML31aCcZNCM"
NOW = 1_800_000_000  # 2027-01-15T08:00:00Z


def search_payload():
    return {
        "data": [
            {"id": "1", "author_id": "a", "created_at": "2027-01-15T07:50:00.000Z",
             "public_metrics": {"like_count": 10, "retweet_count": 2, "reply_count": 1, "quote_count": 0}},
            {"id": "2", "author_id": "b", "created_at": "2027-01-15T07:30:00.000Z",
             "public_metrics": {"like_count": 5}},
        ],
        "includes": {"users": [
            {"id": "a", "username": "small", "public_metrics": {"followers_count": 300}},
            {"id": "b", "username": "big", "public_metrics": {"followers_count": 45_000}},
        ]},
        "meta": {"result_count": 2},
    }


def test_build_query_uses_ticker_only_when_safe():
    assert build_query(MINT, "BONK") == f'("{MINT}" OR $BONK) -is:retweet'
    assert build_query(MINT, None) == f'"{MINT}" -is:retweet'
    assert build_query(MINT, "a b\"") == f'"{MINT}" -is:retweet'


def test_parse_search_counts_engagement_authors_and_age():
    b = parse_search(search_payload(), NOW)
    assert b.posts == 2 and b.engagement == 18
    assert b.top_authors == [("big", 45_000), ("small", 300)]
    assert b.newest_age_min == pytest.approx(10)  # časy jsou v UTC
    assert "@big (45k)" in b.summary() and "2 příspěvků" in b.summary() and not b.more
    full = dict(search_payload(), meta={"result_count": 2, "next_token": "abc"})
    assert "2+ příspěvků" in parse_search(full, NOW).summary()


def test_empty_search():
    b = parse_search({"meta": {"result_count": 0}}, NOW)
    assert b.posts == 0 and "za poslední hodinu nikdo nepíše" in b.summary()
    assert "za poslední 15 min" in parse_search({}, NOW, lookback_min=15).summary()


class FakeResponse:
    def __init__(self, status, data):
        self.status_code, self._data = status, data

    def json(self):
        return self._data


def test_client_sends_query_and_handles_errors(monkeypatch):
    c = XClient("tok", max_results=500, lookback_min=30)
    assert c.max_results == 100 and c.session.headers["Authorization"] == "Bearer tok"
    seen = {}

    def get(url, params, timeout):
        seen.update(params)
        return FakeResponse(200, search_payload())

    monkeypatch.setattr(c.session, "get", get)
    assert c.buzz(MINT, "BONK", now=NOW).posts == 2
    assert seen["start_time"] == "2027-01-15T07:30:00Z" and "$BONK" in seen["query"]

    monkeypatch.setattr(c.session, "get", lambda *a, **k: FakeResponse(402, {"title": "CreditsDepleted"}))
    with pytest.raises(XError, match="402"):
        c.buzz(MINT)

    def boom(*a, **k):
        raise requests.ConnectionError("down")

    monkeypatch.setattr(c.session, "get", boom)
    with pytest.raises(XError):
        c.buzz(MINT)


class FakeX:
    def __init__(self, fail=False):
        self.fail, self.calls, self.done = fail, [], threading.Event()

    def buzz(self, mint, symbol=None):
        self.calls.append((mint, symbol))
        self.done.set()
        if self.fail:
            raise XError("HTTP 429")
        return XBuzz(12, 340, [("caller", 120_000)], 3, more=True)


def test_buy_notification_has_x_links_and_report_logs(tmp_path):
    bot, rpc, state, _, notes = make_bot(tmp_path)
    bot.cfg.traders[0].x = "orangie"
    rpc.add(buy_tx(2.0, 5_000_000_000, sig="b1"))
    bot.poll_once()
    assert any(f"https://x.com/search?q={MINT}&f=live · https://x.com/orangie" in m for m in notes.messages)

    bot.x = FakeX()
    bot._symbols[MINT] = "MEME"
    bot.report_x("orangie", MINT)
    assert bot.x.calls == [(MINT, "MEME")]
    assert any("𝕏 $MEME: 12+ příspěvků, 340 reakcí" in m and "@caller (120k)" in m for m in notes.messages)
    rows = list(csv.DictReader(open(tmp_path / "x_signals.csv")))
    assert rows[0]["mint"] == MINT and rows[0]["posts"] == "12" and rows[0]["top_author"] == "caller"


def test_buy_runs_x_check_in_background_and_survives_x_errors(tmp_path):
    bot, rpc, state, _, notes = make_bot(tmp_path)
    bot.x = FakeX(fail=True)
    rpc.add(buy_tx(2.0, 5_000_000_000, sig="b1"))
    bot.poll_once()
    assert MINT in state.positions  # nákup proběhl
    assert bot.x.done.wait(2)
    assert not (tmp_path / "x_signals.csv").exists()


def test_config_reads_x_handle_and_token(tmp_path, monkeypatch):
    monkeypatch.setenv("X_BEARER_TOKEN", "secret")
    p = tmp_path / "c.yaml"
    p.write_text(f"traders:\n  - name: o\n    wallet: {ORANGIE}\n    x: '@orangie'\n")
    cfg = load_config(p)
    assert cfg.traders[0].x == "orangie" and cfg.x_bearer_token == "secret"


class QuietRpc:
    def __init__(self, url, retries=4):
        self.url = url

    def signatures_for_address(self, wallet, limit=20):
        return [{"signature": "s1", "err": None}]

    def get_transaction(self, sig, attempts=5):
        return {"meta": None, "transaction": {"message": {"accountKeys": []}}}


def test_add_trader_appends_and_rejects_duplicates(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "SolanaRpc", QuietRpc)
    p = tmp_path / "config.yaml"
    p.write_text("mode: paper\ntraders:\n  - name: euris\n    wallet: DfMxre4cKmvogbLrPigxmibVTTQDuzjdXojWzjCXXhzj\n")
    cli.main(["--config", str(p), "add-trader", "orangie", ORANGIE, "--x", "@orangie"])
    out = capsys.readouterr().out
    assert "z toho 0 obchodů" in out and "Pozor" in out
    cfg = load_config(p)
    assert [t.name for t in cfg.traders] == ["euris", "orangie"]
    assert cfg.traders[1].wallet == ORANGIE and cfg.traders[1].x == "orangie" and cfg.traders[1].enabled
    with pytest.raises(SystemExit, match="Už v configu"):
        cli.main(["--config", str(p), "add-trader", "dup", ORANGIE])
    with pytest.raises(SystemExit, match="není platná"):
        cli.main(["--config", str(p), "add-trader", "bad", "123"])


def test_add_trader_to_empty_list_and_rpc_down(tmp_path, monkeypatch, capsys):
    class DownRpc(QuietRpc):
        def signatures_for_address(self, wallet, limit=20):
            raise RuntimeError("timeout")

    monkeypatch.setattr(cli, "SolanaRpc", DownRpc)
    p = tmp_path / "config.yaml"
    p.write_text("mode: paper\ntraders: []\n")
    cli.main(["--config", str(p), "add-trader", "orangie", ORANGIE])
    assert "nejde ověřit" in capsys.readouterr().out
    assert [t.name for t in load_config(p).traders] == ["orangie"]


OTHER = "DfMxre4cKmvogbLrPigxmibVTTQDuzjdXojWzjCXXhzj"


@pytest.mark.parametrize("text", [
    "traders: []\nstate_dir: state\n",
    f"traders:\n  - name: euris\n    wallet: {OTHER}\nstate_dir: state  # komentář\n",
    f"traders:\n- name: euris\n  wallet: {OTHER}\n\n# konec\nmode: paper\n",
    f"traders:\n    - name: euris\n      wallet: {OTHER}\n      # x: euris\nmode: paper\n",
    "# traders: tady budou\nstate_dir: state\n",
    "state_dir: state\n",
    "traders:\nmode: paper\n",
])
def test_add_trader_keeps_config_valid_in_any_layout(tmp_path, monkeypatch, text):
    monkeypatch.setattr(cli, "SolanaRpc", QuietRpc)
    p = tmp_path / "config.yaml"
    p.write_text(text)
    import yaml
    before = yaml.safe_load(text) or {}
    cli.main(["--config", str(p), "add-trader", "orangie", ORANGIE, "--x", "12345678"])
    after = yaml.safe_load(p.read_text())
    assert {k: v for k, v in after.items() if k != "traders"} == {k: v for k, v in before.items() if k != "traders"}
    assert after["traders"][-1] == {"name": "orangie", "wallet": ORANGIE, "enabled": True, "x": "12345678"}
    assert load_config(p).traders[-1].x == "12345678"  # čistě číselný účet nesmí shodit config
    assert "# " in p.read_text() or "#" not in text  # komentáře zůstaly


def test_add_trader_refuses_flow_style_and_bad_names(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "SolanaRpc", QuietRpc)
    p = tmp_path / "config.yaml"
    original = f"traders: [{{name: euris, wallet: {OTHER}}}]\n"
    p.write_text(original)
    with pytest.raises(SystemExit, match="nic jsem nezměnil|ručně"):
        cli.main(["--config", str(p), "add-trader", "orangie", ORANGIE])
    assert p.read_text() == original
    for bad in ("a: b", "yes no", "foo #x", "", "@x"):
        with pytest.raises(SystemExit, match="Jméno tradera"):
            cli.main(["--config", str(p), "add-trader", bad, ORANGIE])
    with pytest.raises(SystemExit, match="Účet na X"):
        cli.main(["--config", str(p), "add-trader", "ok", ORANGIE, "--x", "https://x.com/foo"])
    assert p.read_text() == original


def test_add_trader_uses_rpc_url_from_env_file(tmp_path, monkeypatch):
    seen = []

    class Spy(QuietRpc):
        def __init__(self, url, retries=4):
            seen.append(url)

    monkeypatch.setattr(cli, "SolanaRpc", Spy)
    monkeypatch.delenv("RPC_URL", raising=False)
    (tmp_path / ".env").write_text("RPC_URL=https://example-helius.invalid/?api-key=x\n")
    p = tmp_path / "config.yaml"
    p.write_text("traders: []\n")
    cli.main(["--config", str(p), "add-trader", "orangie", ORANGIE])
    assert seen == ["https://example-helius.invalid/?api-key=x"]
    monkeypatch.delenv("RPC_URL", raising=False)


def test_unfetchable_history_does_not_claim_wallet_is_idle(tmp_path, monkeypatch, capsys):
    class Missing(QuietRpc):
        def get_transaction(self, sig, attempts=5):
            return None

    monkeypatch.setattr(cli, "SolanaRpc", Missing)
    p = tmp_path / "config.yaml"
    p.write_text("traders: []\n")
    cli.main(["--config", str(p), "add-trader", "orangie", ORANGIE])
    out = capsys.readouterr().out
    assert "1 nešlo načíst" in out and "Pozor" not in out


def test_empty_rpc_url_in_env_file_keeps_default(tmp_path, monkeypatch):
    monkeypatch.delenv("RPC_URL", raising=False)
    (tmp_path / ".env").write_text("RPC_URL=\nTELEGRAM_BOT_TOKEN=\n")  # jak ho vytvoří cp .env.example .env
    p = tmp_path / "config.yaml"
    p.write_text(f"traders:\n  - name: o\n    wallet: {ORANGIE}\n")
    cfg = load_config(p)
    assert cfg.rpc_url == "https://solana-rpc.publicnode.com" and cfg.telegram_token is None
    monkeypatch.delenv("RPC_URL", raising=False)
