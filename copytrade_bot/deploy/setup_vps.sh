#!/usr/bin/env bash
# Instalace bota na čistý server (Ubuntu 24.04). Spusť jako root:
#   curl -fsSL https://raw.githubusercontent.com/jaroslavroller2-web/jara/claude/gallant-mccarthy-wodm4w/copytrade_bot/deploy/setup_vps.sh | bash
# Znovu spuštěný skript bota aktualizuje (config.yaml, .env a state/ nechá být).
set -euo pipefail

REPO="${REPO:-https://github.com/jaroslavroller2-web/jara.git}"
BRANCH="${BRANCH:-claude/gallant-mccarthy-wodm4w}"
APP=/opt/copytrader
BOT="$APP/copytrade_bot"

if [ "$(id -u)" -ne 0 ]; then
  echo "Spusť jako root (nebo přes sudo)." >&2
  exit 1
fi

echo "==> Balíčky systému"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -y -q python3-venv python3-pip git ufw unattended-upgrades

echo "==> Uživatel copytrader (bot neběží jako root)"
id -u copytrader >/dev/null 2>&1 || useradd --system --create-home --home-dir /home/copytrader \
  --shell /usr/sbin/nologin copytrader

echo "==> Stažení bota ($BRANCH)"
if [ -d "$APP/.git" ]; then
  sudo -u copytrader git -C "$APP" fetch -q origin "$BRANCH"
  sudo -u copytrader git -C "$APP" checkout -q -B "$BRANCH" FETCH_HEAD
else
  install -d -o copytrader -g copytrader "$APP"
  sudo -u copytrader git clone -q --branch "$BRANCH" --single-branch "$REPO" "$APP"
fi

echo "==> Python prostředí"
[ -d "$APP/.venv" ] || sudo -u copytrader python3 -m venv "$APP/.venv"
sudo -u copytrader "$APP/.venv/bin/pip" install -q --upgrade pip
sudo -u copytrader "$APP/.venv/bin/pip" install -q -r "$BOT/requirements.txt"

echo "==> Nastavení (existující soubory se nepřepisují)"
cd "$BOT"
[ -f config.yaml ] || sudo -u copytrader cp config.example.yaml config.yaml
[ -f .env ] || sudo -u copytrader cp .env.example .env
chmod 600 .env
install -d -o copytrader -g copytrader state

echo "==> Kontrola: testy"
sudo -u copytrader "$APP/.venv/bin/python" -m pytest -q -p no:cacheprovider tests | tail -1

echo "==> Služba (běží pořád, po pádu nebo restartu serveru se sama spustí)"
install -m 644 "$BOT/deploy/copytrader.service" /etc/systemd/system/copytrader.service
systemctl daemon-reload
systemctl enable -q copytrader
if systemctl is-active -q copytrader; then
  systemctl restart copytrader
  echo "Bot restartován s novou verzí."
fi

echo "==> Firewall: dovnitř jen SSH"
ufw allow OpenSSH >/dev/null
ufw --force enable >/dev/null

cat <<MSG

Hotovo. Další kroky:
  1) nano $BOT/.env          – doplň RPC_URL (Helius) a Telegram (TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID)
     Privátní klíč NEDÁVEJ – bot je v papírovém režimu (mode: paper v config.yaml).
     Doporučeno: HEALTHCHECK_URL z healthchecks.io (zdarma) – ozve se, když bot spadne (README: Hlídání provozu).
  2) systemctl start copytrader
  3) journalctl -u copytrader -f      – co bot dělá (Ctrl+C ukončí jen výpis, bot běží dál)
  4) cd $BOT && sudo -u copytrader $APP/.venv/bin/python -m copytrader status
MSG
