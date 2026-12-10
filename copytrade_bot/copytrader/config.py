"""Načtení konfigurace (config.yaml) a tajných klíčů (.env / proměnné prostředí)."""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

log = logging.getLogger(__name__)


@dataclass
class Trader:
    name: str
    wallet: str
    enabled: bool = True
    x: str | None = None  # X (Twitter) účet tradera, jen pro odkaz v oznámení


@dataclass
class Config:
    mode: str = "paper"  # "paper" = jen simulace, "live" = skutečné peníze
    rpc_url: str = "https://solana-rpc.publicnode.com"
    jupiter_url: str = "https://lite-api.jup.ag/swap/v1"
    dexscreener_url: str = "https://api.dexscreener.com"
    poll_interval_sec: float = 2.0
    ws_url: str | None = None  # websocket pro okamžité zachycení obchodu; None = odvodit z rpc_url
    use_websocket: bool = True
    # Websocket prokazatelně doručuje zprávy o obchodech -> záložní dotaz jen jednou za tolik s
    # (šetří kvótu RPC; probuzení websocketem dál hned). 0 = vždy poll_interval_sec
    ws_poll_interval_sec: float = 20.0
    rpc_daily_budget: int = 80_000  # víc RPC dotazů za den = upozornění v heartbeat a status, 0 = vypnuto
    catchup_max_pages: int = 8  # po výpadku dočíst nejvýš tolik stránek po 100 transakcích na tradera
    trader_reconcile_min: float = 5.0  # jak často ověřit, že trader naše tokeny ještě drží (jen Helius), 0 = vypnuto
    sell_on_leader_exit: bool = True  # trader token nedrží, ale prodej jsme neviděli: prodat stejný podíl (false = jen hlásit)
    # Peněženka tradera dostává víc podpisů za minutu (cizí transakce) = „zahlcená“: nákupy od něj
    # nekopírovat a jeho transakce nestahovat, ať nezdrží ostatní tradery. 0 = vypnuto
    flood_max_sig_per_min: float = 600.0

    # Velikost a filtry nákupů
    position_pct: float = 5.0  # nákup = tolik % aktuálního kapitálu (volné SOL + v pozicích), 0 = pevně buy_amount_sol
    buy_amount_sol: float = 0.1  # strop jednoho nákupu (při position_pct 0 pevná částka)
    min_buy_sol: float = 0.03  # menší nákup nedělat – poplatky (~0.002 SOL za nákup+prodej) by sežraly zisk
    min_trader_buy_sol: float = 0.5  # u nákupů za USDC/USDT se přepočítá cenou SOL
    copy_first_buy_only: bool = True  # kopírovat jen první nákup tradera v tokenu, ne jeho dokupy
    first_buy_pre_tolerance_pct: float = 5.0  # trader už držel víc než tolik % nákupu = dokup
    trader_reentry_block_min: float = 30.0  # návrat tradera do tokenu, který celý prodal, tolik min nekopírovat, 0 = vypnuto
    max_copy_delay_sec: float = 60.0
    max_price_impact_pct: float = 25.0
    max_entry_premium_pct: float = 30.0  # o kolik % dráž než trader ještě kupovat
    min_liquidity_usd: float = 10_000.0  # likvidita poolu podle DEX Screeneru, 0 = nekontrolovat
    require_liquidity_data: bool = False  # bez údaje o likviditě (nový pool, výpadek) nekupovat
    rug_checks: bool = True  # nekupovat tokeny s mint/freeze authority a nebezpečnými rozšířeními
    max_roundtrip_loss_pct: float = 20.0  # test prodejnosti: kolik % by se ztratilo okamžitým prodejem, 0 = vypnuto
    max_top10_holders_pct: float = 30.0  # top 10 skutečných držitelů (bez poolů) smí mít max tolik %, 0 = vypnuto
    slippage_bps: int = 1500
    priority_fee_lamports: int = 100_000  # pro priority_fee_mode "fixed"
    priority_fee_mode: str = "dynamic"  # "dynamic" (Jupiter odhadne podle sítě), "fixed", "jito"
    priority_fee_max_lamports: int = 2_000_000  # strop pro dynamic (0.002 SOL)
    jito_tip_lamports: int = 500_000  # tip pro Jito (mode "jito"), 0.0005 SOL
    jito_url: str = "https://mainnet.block-engine.jito.wtf/api/v1/transactions"

    # Řízení rizika
    max_open_positions: int = 5
    max_total_pct: float = 30.0  # v otevřených pozicích max tolik % kapitálu, zbytek vždy v SOL, 0 = vypnuto
    max_total_sol: float = 1.0  # a zároveň nikdy víc než tolik SOL celkem
    sol_reserve: float = 0.05  # na poplatky a prodeje, na nákupy se nesahá
    max_daily_loss_sol: float = 0.1  # po takové realizované ztrátě za den už nekupovat, 0 = vypnuto
    trader_max_loss_sol: float = 0.15  # tradera, na jehož kopiích ztratíme tolik, pozastavit, 0 = vypnuto
    rebuy_cooldown_min: float = 240.0  # token, který jsme prodali, tolik minut znovu nekupovat, 0 = vypnuto
    quick_dump_sec: float = 60.0  # trader prodal do tolika s po našem nákupu a my prodělali = „prodej do kopírovačů“
    max_drawdown_pct: float = 40.0  # kapitál klesl o tolik % od startu = nekupovat (pojistka), 0 = vypnuto
    heartbeat_hours: float = 24.0  # jednou za tolik hodin poslat „bot běží“ se souhrnem, 0 = vypnuto
    close_token_accounts: bool = True  # live: po prodeji zavřít prázdný token účet, vrátí ~0.002 SOL nájmu
    paper_tx_cost_sol: float = 0.002  # papír: poplatek za každou transakci (síť + priority fee), ať výsledky nejsou růžovější
    write_off_hours: float = 24.0  # token, který Jupiter tolik hodin neprodá (rug), odepsat jako ztrátu
    max_quick_dumps: int = 3  # tolik takových prodejů z posledních 10 kopií = tradera pozastavit, 0 = vypnuto

    # Vlastní výstupy (jako profíci) – navíc ke kopírování prodejů tradera
    take_profit_x: float = 2.0  # při kolikanásobku vybrat část zisku, 0 = vypnuto
    take_profit_sell_pct: float = 50.0  # kolik % pozice při take_profit_x prodat (50 % při 2x = vklad zpět)
    stop_loss_pct: float = 60.0  # pojistka: při ztrátě tolika % prodat vše, 0 = vypnuto
    max_hold_hours: float = 72.0  # pozici starší než tolik hodin prodat, 0 = vypnuto
    exit_check_sec: float = 15.0  # jak často kontrolovat ceny otevřených pozic

    # Hlídání, že bot žije (viz README, Hlídání provozu)
    healthcheck_ping_sec: float = 60.0  # jak často pingnout HEALTHCHECK_URL (z .env), když bot běží
    stall_alert_sec: float = 300.0  # tolik s bez postupu smyčky = „🧊 Bot se zasekl“, 0 = vypnuto
    rpc_down_alert_sec: float = 180.0  # RPC tolik s nefunguje u všech traderů = oznámení, 0 = vypnuto
    gap_alert_sec: float = 120.0  # bot tolik s nejel (spánek, zaseknutí, restart) = oznámení a dohledání
    max_clock_skew_sec: float = 10.0  # hodiny počítače se liší od blockchainu o víc = upozornit, 0 = vypnuto
    prevent_mac_sleep: bool = True  # na Macu spustit caffeinate, aby počítač neusnul, dokud bot běží

    # X (Twitter) – kolik se o tokenu píše, kontrola až po nákupu (placené API, ~0.05 $ za kontrolu)
    x_max_results: int = 10  # kolik příspěvků max načíst (10–100), každý stojí ~0.005 $
    x_lookback_min: int = 60  # za jak dlouhou dobu zpět hledat

    # Papírové obchodování
    paper_start_sol: float = 1.0  # stejně jako skutečný účet, ať papír ukáže reálné velikosti nákupů
    # Papír kotuje znovu po tolika s (jako reálné přistání transakce) a plní za tu pozdější cenu;
    # když cena mezitím utekla víc než slippage_bps, swap „selže“ a zaplatí se jen poplatek. 0 = vypnuto
    paper_fill_delay_sec: float = 3.0
    live_bankroll_sol: float = 1.0  # kolik SOL plánuješ dát naživo (jen pro upozornění, když papír běží s jinou částkou)

    state_dir: str = "state"
    traders: list[Trader] = field(default_factory=list)

    # Tajné hodnoty – jen z prostředí, nikdy ze souboru v gitu
    private_key: str | None = None
    telegram_token: str | None = None
    telegram_chat_id: str | None = None
    jupiter_api_key: str | None = None
    x_bearer_token: str | None = None
    healthcheck_url: str | None = None  # HEALTHCHECK_URL, např. https://hc-ping.com/<uuid>

    # Které položky config.yaml výslovně nastavuje (pro upozornění na odvážnější nastavení)
    explicit_keys: frozenset = field(default_factory=frozenset, repr=False)

    @property
    def is_live(self) -> bool:
        return self.mode == "live"


def load_dotenv(path: Path) -> None:
    """Minimalistický načítač .env (KLIC=hodnota), nepřepisuje existující proměnné."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def load_config(path: str | Path = "config.yaml") -> Config:
    path = Path(path)
    load_dotenv(path.parent / ".env")
    if not path.exists():
        raise SystemExit(
            f"Chybí {path}. Zkopíruj config.example.yaml na config.yaml a uprav ho."
        )
    raw = yaml.safe_load(path.read_text()) or {}

    traders = [
        Trader(name=str(t["name"]), wallet=t["wallet"].strip(), enabled=t.get("enabled", True),
               x=str(t["x"]).lstrip("@") if t.get("x") not in (None, "", False) else None)
        for t in raw.pop("traders", []) or []
    ]
    known = set(Config.__dataclass_fields__) - {"explicit_keys"}
    unknown = set(raw) - known
    if unknown:
        raise SystemExit(f"Neznámé položky v {path}: {', '.join(sorted(unknown))}")

    cfg = Config(**raw, traders=traders, explicit_keys=frozenset(raw))
    cfg.rpc_url = os.environ.get("RPC_URL") or cfg.rpc_url  # prázdné RPC_URL= v .env = výchozí
    cfg.private_key = os.environ.get("SOLANA_PRIVATE_KEY") or None
    cfg.telegram_token = os.environ.get("TELEGRAM_BOT_TOKEN") or None
    cfg.telegram_chat_id = os.environ.get("TELEGRAM_CHAT_ID") or None
    cfg.jupiter_api_key = os.environ.get("JUPITER_API_KEY") or None
    cfg.x_bearer_token = os.environ.get("X_BEARER_TOKEN") or None
    cfg.healthcheck_url = (os.environ.get("HEALTHCHECK_URL") or "").strip() or None
    if cfg.healthcheck_url and not cfg.healthcheck_url.startswith(("https://", "http://")):
        log.warning("HEALTHCHECK_URL musí začínat https:// – ping na healthcheck je vypnutý")
        cfg.healthcheck_url = None

    if cfg.priority_fee_mode not in ("dynamic", "fixed", "jito"):
        raise SystemExit("priority_fee_mode musí být 'dynamic', 'fixed' nebo 'jito'")
    if not 0 < cfg.take_profit_sell_pct <= 100:
        raise SystemExit("take_profit_sell_pct musí být mezi 0 a 100")
    if not 0 <= cfg.position_pct <= 25:
        raise SystemExit("position_pct musí být 0–25 (profíci dávají 1–5 % účtu na memecoin)")
    if not 0 <= cfg.max_total_pct <= 100:
        raise SystemExit("max_total_pct musí být 0–100")
    if cfg.buy_amount_sol <= 0:
        raise SystemExit("buy_amount_sol musí být kladné")
    if cfg.position_pct > 0 and cfg.buy_amount_sol < cfg.min_buy_sol:
        if "position_pct" not in raw:  # starší config s pevnou malou částkou – nechat, jak byl
            log.warning("buy_amount_sol %g je pod min_buy_sol %g a position_pct není nastavené – "
                        "kupuji pevně %g SOL jako dřív", cfg.buy_amount_sol, cfg.min_buy_sol, cfg.buy_amount_sol)
            cfg.position_pct = 0
        else:
            raise SystemExit(f"buy_amount_sol ({cfg.buy_amount_sol:g}) je strop nákupu a nesmí být menší než "
                             f"min_buy_sol ({cfg.min_buy_sol:g}) – bot by nekoupil nikdy")
    if cfg.paper_fill_delay_sec < 0 or cfg.paper_fill_delay_sec > 30:
        raise SystemExit("paper_fill_delay_sec musí být 0–30 (papír po tu dobu stojí, bot nic jiného nedělá)")
    if cfg.live_bankroll_sol <= 0:
        raise SystemExit("live_bankroll_sol musí být kladné")
    if not 0 <= cfg.ws_poll_interval_sec <= 60:
        raise SystemExit("ws_poll_interval_sec musí být 0–60 (záloha za websocket – s delší by obchod, který "
                         "websocket nedoručí, přišel pozdě na kopii, viz max_copy_delay_sec)")
    if cfg.rpc_daily_budget < 0:
        raise SystemExit("rpc_daily_budget nesmí být záporné (0 = vypnuto)")
    if cfg.catchup_max_pages < 1:
        raise SystemExit("catchup_max_pages musí být aspoň 1")
    if cfg.flood_max_sig_per_min != 0 and cfg.flood_max_sig_per_min < 60:
        raise SystemExit("flood_max_sig_per_min musí být 0 (vypnuto) nebo aspoň 60 – menší práh by za "
                         "zahlcenou označil i tradera, který jen rychle obchoduje")
    if not 0 <= cfg.first_buy_pre_tolerance_pct <= 100:
        raise SystemExit("first_buy_pre_tolerance_pct musí být 0–100")
    if cfg.trader_reentry_block_min < 0:
        raise SystemExit("trader_reentry_block_min nesmí být záporné (0 = vypnuto)")
    if cfg.max_clock_skew_sec != 0 and cfg.max_clock_skew_sec < 10:
        raise SystemExit("max_clock_skew_sec musí být 0 (vypnuto) nebo aspoň 10 – čas posledního bloku "
                         "je o 1–2 s pozadu, menší práh by hlásil planě")
    if cfg.healthcheck_ping_sec < 10:
        raise SystemExit("healthcheck_ping_sec musí být aspoň 10")
    for key in ("stall_alert_sec", "rpc_down_alert_sec", "gap_alert_sec"):
        if getattr(cfg, key) < 0:
            raise SystemExit(f"{key} nesmí být záporné")
    if cfg.mode not in ("paper", "live"):
        raise SystemExit("mode musí být 'paper' nebo 'live'")
    if cfg.is_live and not cfg.private_key:
        raise SystemExit("Režim live potřebuje SOLANA_PRIVATE_KEY v .env")
    if not any(t.enabled for t in cfg.traders):
        raise SystemExit("V config.yaml není žádný zapnutý trader")
    return cfg


# Pojistky, u kterých bot upozorní, když je config.yaml výslovně nastaví odvážněji než výchozí.
# "up" = vyšší číslo je riskantnější, "down" = nižší; u "up" je 0 navíc „vypnuto“.
RISK_KEYS = {
    "position_pct": "up",
    "max_total_pct": "up",
    "max_open_positions": "up",
    "max_daily_loss_sol": "up",
    "trader_max_loss_sol": "up",
    "sol_reserve": "down",
    "min_buy_sol": "down",
}


def risky_settings(cfg: Config) -> list[str]:
    """Položky, které config.yaml výslovně nastavuje odvážněji než výchozí hodnoty.
    Co v configu chybí (platí výchozí), se nehlásí."""
    out = []
    for key, direction in RISK_KEYS.items():
        if key not in cfg.explicit_keys:
            continue
        value, default = getattr(cfg, key), Config.__dataclass_fields__[key].default
        if direction == "up" and default > 0 and value <= 0:
            out.append(f"{key} {value:g} (vypnuto, doporučeno {default:g})")
        elif (direction == "up" and value > default) or (direction == "down" and value < default):
            out.append(f"{key} {value:g} (doporučeno {default:g})")
    # paper_start_sol jiný než live_bankroll_sol hlásí samostatná zpráva (bankroll_warning).
    return out


def bankroll_warning(cfg: Config) -> str:
    """Papír běží s jiným účtem, než jaký plánuješ naživo: velikosti nákupů (position_pct,
    strop buy_amount_sol) a podíl poplatků na obchodu nebudou srovnatelné. "" = v pořádku / live."""
    if cfg.is_live or abs(cfg.paper_start_sol - cfg.live_bankroll_sol) < 1e-9:
        return ""
    if not {"paper_start_sol", "live_bankroll_sol"} & cfg.explicit_keys:
        return ""  # jen výchozí hodnoty (Config bez souboru) – jako u risky_settings
    return (f"⚠️ Papír běží na {cfg.paper_start_sol:g} SOL, naživo plánuješ {cfg.live_bankroll_sol:g} SOL – "
            "velikosti nákupů a poměr poplatků nebudou srovnatelné. Doporučeno: paper_start_sol stejně "
            "jako live_bankroll_sol.")
