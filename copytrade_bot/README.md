# Copytrader – kopírování memecoin traderů (Kimchi, Orangie…)

Bot sleduje Solana peněženky vybraných traderů. Jakmile trader nakoupí memecoin,
pošle ti oznámení a obchod zkopíruje pevnou částkou v SOL. Když trader prodá,
bot prodá stejný podíl své pozice: 50 % → 50 %, všechno → všechno.

**Výchozí režim je papírový (`mode: paper`).** Bot nic skutečně nekupuje, jen simuluje
obchody za reálné ceny z Jupiteru a počítá, kolik bys vydělal nebo prodělal.

## Jak to funguje

Appka FOMO nemá veřejné API, takže bot notifikace z ní nečte. Kouká přímo na
blockchain, kam obchody traderů stejně dorazí. Vidí je proto dřív než appka
a pozná je, ať trader obchoduje přes FOMO, pump.fun, Photon nebo cokoli jiného.

```
peněženka tradera ──(každé 2 s)──► bot pozná NÁKUP/PRODEJ ──► oznámení (konzole + Telegram)
                                                          └─► kopie obchodu (paper / live přes Jupiter)
```

## Instalace

Potřebuješ Python 3.10 nebo novější.

```bash
cd copytrade_bot
```

```bash
python -m venv .venv && source .venv/bin/activate
```

```bash
pip install -r requirements.txt
```

```bash
cp config.example.yaml config.yaml && cp .env.example .env
```

V `config.yaml` nastavíš tradery a limity, do `.env` patří klíče.

Doporučené nastavení:
1. **Helius RPC** (zdarma, https://www.helius.dev). Veřejné Solana RPC je pomalé
   a rychle tě zablokuje. URL s klíčem dej do `.env` jako `RPC_URL`.
2. **Telegram oznámení.** U @BotFather založ bota a token dej do `TELEGRAM_BOT_TOKEN`.
   Napiš botovi zprávu a svoje chat id zjisti u @userinfobot (`TELEGRAM_CHAT_ID`).

## Spuštění

```bash
python -m copytrader run
```

Stav pozic a zisk/ztráta (v druhém terminálu):

```bash
python -m copytrader status
```

Všechny obchody se zapisují do `state/trades.csv`, otevírá se v Excelu.

Kolik obchodů traderi dělají (nákupy denně, velikosti, doba držení):

```bash
python -m copytrader stats --days 7
```

Podle výsledku nastav filtry. Postup je v [MEMECOIN_PLAYBOOK.md](MEMECOIN_PLAYBOOK.md),
kapitola 8. Tamtéž najdeš základy memecoinů a případové studie.

Při prvním spuštění bot starou historii nekopíruje a začne až od nových obchodů.
Bot musí běžet pořád. Na notebooku to stačí na zkoušku, na ostrý provoz je lepší
levný VPS (cca 100–150 Kč/měsíc).

## Ověření peněženek ⚠️

Adresy v `config.example.yaml` **nejsou ověřené**. Pocházejí z veřejných seznamů
na internetu:

| trader  | adresa | zdroj |
|---------|--------|-------|
| orangie | `96sErVjEN7LNJ6Uvj63bdRWZxNuBngj56fnT9biHLKBf` | komunitní seznam z Kolscan žebříčku |
| kimchi  | `Gs5FHwYLrDBmCmiv5VhBLCvyiBmBYfcPedZDqR88GYeX` | článek BTCC, sám Kimchi ji nikdy nepotvrdil |

Než pustíš ostré peníze:
1. Najdi tradera na [kolscan.io](https://kolscan.io) nebo [gmgn.ai](https://gmgn.ai)
   a porovnej adresu. Ve FOMO appce bývá adresa vidět na profilu tradera.
2. Podívej se, jestli peněženka opravdu obchoduje memecoiny:

   ```bash
   python -m copytrader inspect 96sErVjEN7LNJ6Uvj63bdRWZxNuBngj56fnT9biHLKBf
   ```
3. Velcí traderi mívají víc peněženek a hlavní občas schovávají. Sledovaná peněženka
   nemusí být ta, přes kterou dělají největší obchody.

Dalšího tradera přidáš do `traders:` v `config.yaml` (jméno + adresa).

## Přepnutí na skutečné peníze

Až budeš mít aspoň pár týdnů papírových výsledků a budou kladné:

1. Založ **novou samostatnou peněženku jen pro bota** (např. nový účet v Phantomu)
   a pošli na ni jen tolik SOL, kolik jsi ochotný ztratit.
2. Exportuj z ní privátní klíč do `.env` jako `SOLANA_PRIVATE_KEY`.
   Nikdy ho nikomu neposílej a nedávej do gitu (`.env` je v `.gitignore`).
3. V `config.yaml` nastav `mode: live`.

## Nastavení (config.yaml)

| položka | význam |
|---|---|
| `buy_amount_sol` | kolik SOL dát do každého zkopírovaného nákupu |
| `min_trader_buy_sol` | kopírovat jen nákupy, kde trader dal aspoň tolik (odfiltruje jeho "testovací" mini nákupy) |
| `max_copy_delay_sec` | starší obchod už nekopírovat, cena mezitím mohla vyletět |
| `max_price_impact_pct` | nekupovat, když by náš nákup moc pohnul cenou (mrtvá likvidita) |
| `slippage_bps` | povolený skluz, 1500 = 15 % |
| `max_open_positions`, `max_total_sol` | strop na počet pozic a na celkem vložené SOL |
| `sol_reserve` | kolik SOL nechat vždy na poplatky |

## Na co si dát pozor

- **Vždycky kupuješ dráž než trader.** Kupuješ až po něm, takže kus růstu mu
  zaplatíš ty. U velkých jmen je navíc za ním stovky dalších kopírovacích botů.
  Papírový režim ukáže, kolik tě to reálně stojí.
- **Trader může tokeny přesunout do jiné peněženky a prodat tam.** Bot takový prodej
  neuvidí a pozice zůstane otevřená. Kontroluj `status` a staré pozice prodej ručně.
- **Trader prodávající za USDC:** prodej se zkopíruje (bot prodá za SOL), ale filtr
  `min_trader_buy_sol` platí jen pro nákupy za SOL.
- **Rug pully:** token může jít během vteřin na nulu a trader to nemusí stihnout taky.
- Na sledování 2–5 traderů stačí Helius zdarma. Pro rychlejší reakci jde přejít
  z dotazování na websocket nebo Helius webhooky.

## Testy

```bash
python -m pytest -q
```
