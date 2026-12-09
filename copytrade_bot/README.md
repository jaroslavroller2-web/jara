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
1. **Helius RPC – nutné** (zdarma, https://www.helius.dev). Test 9. 12. 2026: veřejné RPC
   po pár stovkách dotazů přestalo odpovídat na víc než 5 transakcí najednou. Veřejné Solana RPC je pomalé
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

## Ověření peněženek (stav 9. 12. 2026)

| trader | adresa | stav |
|---|---|---|
| euris | `DfMxre4cKmvogbLrPigxmibVTTQDuzjdXojWzjCXXhzj` | ✅ z kolscan.io, obchoduje přímo, bot jeho obchody vidí. ~6 nákupů denně, medián 0,26 SOL, drží typicky 5 min |
| orangie | `83b2LMf12aLec92kur3duRA8VvUkLaXUtML31aCcZNCM` | ✅ FOMO peněženka z fomowalletfinder.com (verified). Sám podepisuje, obchoduje v USDC. Kolscan adresa `DuQab…` sama neobchoduje |
| kimchi | `Gs5FHwYLrDBmCmiv5VhBLCvyiBmBYfcPedZDqR88GYeX` | ❌ na kolscan.io není, adresa jen z článku BTCC. Drží ~668 SOL, sama nepodepisuje – stejný vzor jako Orangie. Vypnuto |

Dalšího tradera přidáš do `traders:` v `config.yaml`. Adresy najdeš na kolscan.io.
Před zapnutím ověř, že bot jeho obchody vidí:

```bash
python -m copytrader inspect ADRESA
```

### Traderi přes FOMO

Obchody v appce FOMO vypadají na blockchainu jinak než běžné obchody:
- transakci podepisuje a platí server FOMO (`FHpcNSe6tb2n15bAdq4BkeYWGyZKFD7yLYrH92ng7wCT`);
- tokeny drží samostatná peněženka uživatele v appce;
- platí se v USDC, ne v SOL.

Orangieho kolscan adresa (a stejně tak Kimchiho adresa z internetu) se v transakcích
FOMO objevuje jen jako přiložený údaj: nepodepisuje, nemění zůstatek, a to u desítek
cizích obchodů za hodinu. Ověřeno 9. 12. 2026: ti uživatelé Orangieho nekopírují,
každý obchoduje jiné tokeny v jinou dobu. Adresa je tam nejspíš kvůli referral
odměně (uživatelé se do FOMO registrovali přes jeho odkaz). Jejich obchody proto
o Orangieho obchodech nic neříkají.

Skutečnou obchodní peněženku tradera z FOMO najdeš na [fomowalletfinder.com](https://fomowalletfinder.com/):
zadej jeho FOMO přezdívku (např. `orangie`, `kimchi1x`). Hledání chrání ověření „nejsem
robot“, takže to musí udělat člověk v prohlížeči (2 nová hledání denně zdarma).
Nalezenou adresu ověř příkazem `inspect` a přidej do `config.yaml`.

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
| `max_entry_premium_pct` | nekupovat, když je cena už o víc % výš, než za kolik koupil trader (zbytek jeho růstu už je pryč). U traderů platících USDC se přepočítá přes cenu SOL |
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
