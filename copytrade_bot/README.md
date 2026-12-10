# Copytrader – kopírování memecoin traderů (Kimchi, Orangie…)

Bot sleduje Solana peněženky vybraných traderů. Jakmile trader nakoupí memecoin,
pošle ti oznámení a obchod zkopíruje částkou podle velikosti účtu (výchozí 5 %). Kopíruje jen jeho
první nákup v tokenu, dokupy ne (`copy_first_buy_only`). Když trader prodá,
bot prodá stejný podíl své pozice: 50 % → 50 %, všechno → všechno.

**Výchozí režim je papírový (`mode: paper`).** Bot nic skutečně nekupuje, jen simuluje
obchody za reálné ceny z Jupiteru a počítá, kolik bys vydělal nebo prodělal. Aby papír nebyl
růžovější než realita, plní každý obchod až za `paper_fill_delay_sec` (výchozí 3 s) za tehdejší
cenu a strhne poplatek `paper_tx_cost_sol` (výchozí 0.002 SOL) – viz [Deník obchodů](#deník-obchodů-tradescsv).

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
1. **RPC.** Výchozí je zdarma `solana-rpc.publicnode.com`: odpovídá rychle, ale drží jen
   ~1,5 dne historie (botovi to stačí, `stats` pak vidí jen poslední den a půl).
   Oficiální `api.mainnet-beta.solana.com` na historii peněženek padá na timeout (test 9. 12. 2026).
   Nejrychlejší a s plnou historií je Helius (zdarma, https://www.helius.dev) – URL s klíčem dej
   do `.env` jako `RPC_URL`.
2. **Telegram oznámení.** U @BotFather založ bota a token dej do `TELEGRAM_BOT_TOKEN`.
   Napiš botovi zprávu a svoje chat id zjisti u @userinfobot (`TELEGRAM_CHAT_ID`).

## Spuštění

```bash
python -m copytrader run
```

Stav pozic, zisk/ztráta za dnešek a skóre traderů (v druhém terminálu):

```bash
python -m copytrader status
```

Skóre ukazuje pro každého tradera: kolik nákupů bot zkopíroval, kolik filtry přeskočily,
kolik pozic je uzavřených, úspěšnost a zisk/ztráta z kopií. Když kopie jednoho tradera
ztratí víc než `trader_max_loss_sol`, bot ho pozastaví (přijde oznámení) a jeho nákupy
už nekopíruje; prodeje otevřených pozic dál ano. Znovu zapnout (bot může běžet):

```bash
python -m copytrader unpause orangie
```

Běžící bot to převezme do pár sekund a pošle oznámení (když neběží, hned po spuštění).
Limit ztráty se pak počítá od nuly, historie zůstane.

Zastavit nové nákupy (třeba když se děje něco nevysvětlitelného) a zase je povolit:

```bash
python -m copytrader halt prověřuji dvojitý nákup
```

```bash
python -m copytrader resume
```

Důvod je nepovinný. Prodeje, take profit a stop loss běží dál. Zastavení vydrží restart,
`status` a denní „💓 Bot běží“ ho ukazují. Stejně jako `unpause` to provede běžící bot do pár
sekund (když neběží, hned po spuštění) a pošle oznámení.

Všechny obchody se zapisují do `state/trades.csv`, otevírá se v Excelu. Co znamenají sloupce,
je v [Deník obchodů](#deník-obchodů-tradescsv).

Kolik obchodů traderi dělají (nákupy denně, velikosti, doba držení):

```bash
python -m copytrader stats --days 7
```

Jak trader řídí riziko – kolik % hotovosti dává do jednoho obchodu, poměr risk/reward
(průměrná výhra : průměrná ztráta), úspěšnost, očekávaný výsledek na obchod a kde seká ztráty:

```bash
python -m copytrader risk --days 30
```

Měří se ze skutečných obchodů na blockchainu, ne z toho, co trader říká. Veřejné RPC drží
jen ~1,5 dne historie – na 30 dní potřebuješ Helius (zdarma). Pod 30 uzavřených obchodů jsou
čísla jen orientační.

Kolik z výnosu tradera by udržela kopie, která přijde o 5, 15 nebo 60 s později (replay
historie, bez jediného obchodu – na bota nesahá):

```bash
python -m copytrader replay --days 30 --delays 5,15,60
```

Pro každý uzavřený obchod tradera se z cizích swapů ve stejném poolu zjistí, za kolik se dalo
koupit d sekund po jeho nákupu a prodat d sekund po jeho prodejích (medián prvních 3 swapů;
cena starší než d + 30 s se nepoužije a obchod je „nedostupné“). Kopie kupuje jen jednou jako
bot (dokupy tradera ne), prodává stejné podíly jako on, platí `paper_tx_cost_sol` za transakci
a přeskočí nákupy dražší o víc než `max_entry_premium_pct`. Jako bot přeskočí každý nákup pod
`min_trader_buy_sol` (jen nákupy za SOL), dokup tradera při `copy_first_buy_only` („jen dokupy“ –
s `copy_first_buy_only: false` kopie vstoupí až u prvního většího dokupu), návrat tradera do tokenu
do `trader_reentry_block_min` po jeho prodeji a nákup tokenu, který
kopie prodala před méně než `rebuy_cooldown_min` („blokováno cooldownem“). Výnos tradera se
pro srovnání počítá taky jen z nákupu, který kopie zkopírovala. Výpis ukáže:
- jak cena vyletí 5/15/30 s po jeho nákupu (dav kopírovačů),
- pro každé zpoždění: Ø výnos tradera a kopie, medián kopie, 95% interval spolehlivosti
  (bootstrap), kolik % jeho výnosu kopie udrží, výsledek bez nejlepšího obchodu,
- VERDIKT podle [BUSINESS_REVIEW.md](BUSINESS_REVIEW.md): kopie udrží pod 50 % = nevyplatí se
  kopírovat. Pod 30 obchodů je to jen orientační.

Potřebuje Helius RPC (zdarma) – veřejné RPC drží jen ~1,5 dne historie. Stažené transakce se
ukládají do `state/replay_cache/`, další běh (třeba s jinými zpožděními) je nestahuje znovu.
Další volby: `--max-trades` (výchozí 200 posledních obchodů), `--max-pages` (stránek historie
poolu na jedno okno, výchozí 20), `--bankroll` (účet pro výpočet nákupu, výchozí
`paper_start_sol`). Take profit a stop loss se nesimulují; obchody, které trader ještě drží,
se nepočítají. Kladný výsledek je jen hrubé síto – pak ještě papírový režim.

Podle výsledku nastav filtry. Postup je v [MEMECOIN_PLAYBOOK.md](MEMECOIN_PLAYBOOK.md),
kapitola 8. Tamtéž najdeš základy memecoinů a případové studie.

Při prvním spuštění bot starou historii nekopíruje a začne až od nových obchodů.
Bot musí běžet pořád. Na notebooku to stačí na zkoušku (viz [Bot na Macu](#bot-na-macu)),
na ostrý provoz je lepší levný VPS (cca 100–150 Kč/měsíc).

### Bot na Macu

Když Mac usne, bot stojí: nekopíruje prodeje traderů, nehlídá stop loss ani take profit.
Proto `run` na Macu sám spustí `caffeinate` (`prevent_mac_sleep: true`, výchozí) a v logu
napíše „Mac neusne, dokud bot běží“. Platí jen, dokud bot běží, a jen v zásuvce: **zavřené víko
na baterii Mac uspí i tak**. Nech ho tedy zapojený a víko otevřené (nebo s externím monitorem).
Ručně to jde i bez bota: `caffeinate -i -m -s` v dalším terminálu (Ctrl+C ukončí).

Když Mac přesto usnul, bot to po probuzení pozná („😴 Bot 47 min nejel (počítač spal).
Dohledávám zmeškané obchody…“), hned zkontroluje stop lossy, dočte zmeškané transakce
traderů, ověří jejich zůstatky a pošle „✅ Dohledáno: …“. Výpadek zapíše do `state/outages.csv`.

Log se mimo server ukládá i do `state/bot.log` (s datem, max. 5 souborů po 5 MB), takže
nezmizí se zavřeným terminálem.

## Provoz na serveru (VPS)

Bot musí běžet pořád – i v noci, jinak zmešká prodeje a stop lossy. Místo zapnutého Macu
stačí levný server, např. Hetzner Cloud CX22 (~4–6 € měsíčně, Ubuntu 24.04, lokace Německo).

1. Založ server (Ubuntu 24.04) a připoj se k němu: z Macu `ssh root@IP_SERVERU`
   (nebo přes webovou konzoli poskytovatele).
2. Jeden příkaz nainstaluje všechno (Python, bota, službu, firewall) a spustí testy:

   ```bash
   curl -fsSL https://raw.githubusercontent.com/jaroslavroller2-web/jara/claude/gallant-mccarthy-wodm4w/copytrade_bot/deploy/setup_vps.sh | bash
   ```

3. Doplň nastavení (Helius RPC, Telegram). Privátní klíč nedávej – bot je v papírovém režimu:

   ```bash
   nano /opt/copytrader/copytrade_bot/.env
   ```

4. Spusť bota:

   ```bash
   systemctl start copytrader
   ```

5. Co dělá (Ctrl+C ukončí jen výpis):

   ```bash
   journalctl -u copytrader -f
   ```

   Všechno od půlnoci: `journalctl -u copytrader --since today`.

Stav a skóre:

```bash
cd /opt/copytrader/copytrade_bot && sudo -u copytrader ../.venv/bin/python -m copytrader status
```

Aktualizace na novou verzi: spusť znovu příkaz z bodu 2 (nastavení a historie zůstanou).
Bot běží pod vlastním uživatelem bez práv roota a smí zapisovat jen do `state/`. Když spadne
nebo se server restartuje, systemd ho za 10 s spustí znovu. Když se zasekne (15 min bez
jediného kroku), systemd watchdog ho zabije a spustí znovu. Každý den pošle na Telegram
„💓 Bot běží“ se souhrnem provozu. Rychleji se o pádu dozvíš přes healthchecks.io – viz
[Hlídání provozu](#hlídání-provozu).

### Hlídání provozu

Mrtvý bot sám nic neoznámí. Proto:

- **Dead-man's switch (healthchecks.io, zdarma).** Na https://healthchecks.io založ check
  (Period 5 min, Grace 10 min), v Integrations zapni Telegram nebo e-mail a Ping URL dej do
  `.env` jako `HEALTHCHECK_URL=https://hc-ping.com/…`. Bot ji pingne každých
  `healthcheck_ping_sec` (60 s), ale jen když smyčka opravdu běží: první ping až po prvním
  celém kole (bot, který padá hned po startu a systemd ho dokola restartuje, nepingne nikdy)
  a nikdy, když smyčka stojí déle než `stall_alert_sec` (při `stall_alert_sec: 0` aspoň 5 min).
  Když bot spadne, zasekne se, server vypadne nebo Mac usne, pingy přestanou a do ~10 min ti
  napíše healthchecks.io.
  Když nejde RPC, bot posílá `/fail` (check zčervená hned). Služba dostane jen náhodné UUID,
  žádná data o obchodech. Výpadek healthchecks.io bota neohrozí.
- **Zaseknutí.** Když smyčka 5 min (`stall_alert_sec`) nepokročí (visící síťové volání),
  přijde „🧊 Bot se zasekl: 5 min bez průchodu smyčkou (poslední krok: …). Stop lossy teď
  nefungují.“ a do logu výpis, kde která část programu stojí. Po rozjetí „✅ Bot zase běží“.
  Na serveru ho po 15 min restartuje systemd watchdog.
- **Výpadek RPC.** Když 3 min (`rpc_down_alert_sec`) nejde načíst žádného tradera: „📡 RPC
  3 min nefunguje (…). Obchody traderů teď nevidím; prodeje podle ceny (Jupiter) běží.“, po
  návratu „📡 RPC zase funguje“. Stejně tak „💱 Jupiter … nedává ceny“, když 10 min nedá cenu
  žádné otevřené pozici (stop loss a take profit pak nefungují).
- **Spánek, zaseknutí, restart.** Když bot nejel déle než `gap_alert_sec` (2 min), napíše
  proč (počítač spal / zaseknutí / restart / pád; pád hlásí vždy, i když ho systemd za 10 s
  znovu spustil – „😴 Bot 15 s nejel (pád nebo vypnutí bez ukončení)“), hned zkontroluje výstupy a zůstatky
  traderů, dočte zmeškané obchody a pošle souhrn „✅ Dohledáno: 12 transakcí, 1 prodejů
  tradera zkopírováno, 9 starých přeskočeno.“ Každý výpadek je řádek v `state/outages.csv`
  (začátek, konec, minuty, příčina `restart` = řádně ukončený, `crash` = pád nebo vypnutí,
  `sleep` = spánek počítače, `stall` = zaseknutí).
- **Uptime.** Minuty, kdy bot běžel a viděl obchody (a kdy nešlo RPC), se ukládají do
  `state/uptime.json` (120 dní). `status` a denní „💓 Bot běží“ ukazují „Uptime 7 dní: 98,7 %
  (nejdelší výpadek 47 min), zmeškané výstupy: 1, duplicity: 0“ – to jsou čísla pro kritérium
  spolehlivosti v [BUSINESS_REVIEW.md](BUSINESS_REVIEW.md) (≥ 99 % uptime, žádný zmeškaný
  prodej, žádný dvojitý nákup).
- **Dvojitý nákup.** Když bot koupí podruhé na stejný obchod tradera (otevřená pozice nebo
  uzavřená za 24 h), napíše „❗ Dvojitý nákup na stejný signál – zastav bota a prověř“
  a zastaví nové nákupy (jako `halt`, pokračovat `resume`).
- **Hodiny.** Při startu a každých 6 h bot porovná hodiny počítače s časem posledního bloku.
  Rozdíl nad `max_clock_skew_sec` (10 s) rozbije kontrolu stáří obchodu – přijde „⏰ Hodiny
  počítače se liší od blockchainu…“ s návodem (Mac: Nastavení › Obecné › Datum a čas ›
  nastavit automaticky; VPS: `timedatectl set-ntp true`).

Restart je bezpečný i uprostřed obchodu: každou transakci si bot zapíše do `state/state.json`
ještě před odesláním. Po startu ji dohledá na blockchainu – nekoupí podruhé a prodej
nezaúčtuje jako ztrátu. Při `systemctl stop` nejdřív dokončí rozdělaný obchod (max. 3 min).

Další pojistky stavu:
- **Záloha stavu.** Předchozí verze `state.json` zůstává jako `state/state.json.bak`. Když je
  `state.json` poškozený (výpadek proudu, plný disk), bot načte zálohu a po startu napíše
  „⚠️ … načetl jsem zálohu“. Když nejde přečíst ani záloha, bot se nespustí: s prázdným stavem
  by zapomněl otevřené pozice. Položky, které tahle verze nezná (návrat ke starší verzi),
  se ignorují a zapíšou do logu.
- **Jen jeden bot.** `run` si zamkne `state/bot.lock`. Druhé spuštění nad stejným `state/`
  (třeba na Macu, když už běží služba) hned skončí s hláškou „Bot už běží“.
- **Žádné klíče v logu ani na Telegramu.** Chybové hlášky obsahují URL i s klíčem (Helius
  `?api-key=…`, token Telegram bota). Bot je před zápisem do logu i před odesláním skryje,
  stejně jako hodnoty `SOLANA_PRIVATE_KEY`, `TELEGRAM_BOT_TOKEN`, `JUPITER_API_KEY`,
  `X_BEARER_TOKEN` a `HEALTHCHECK_URL` a dlouhé base58 řetězce (privátní klíč; z podpisu transakce zůstane začátek).
- **Odvážné nastavení.** Když `config.yaml` výslovně nastaví pojistky riskantněji než výchozí
  hodnoty (`position_pct`, `max_total_pct`, `max_open_positions`, `sol_reserve`,
  `max_daily_loss_sol`, `trader_max_loss_sol`, `min_buy_sol`), bot je při startu vypíše jednou
  zprávou „⚠️ Tvoje nastavení je odvážnější než doporučené: …“. Co v configu chybí, platí výchozí
  a nehlásí se. Když papír běží s jiným účtem, než jaký plánuješ naživo (`paper_start_sol` jiné než
  `live_bankroll_sol`), přijde zvlášť „⚠️ Papír běží na 5 SOL, naživo plánuješ 1 SOL – …“: s 5 SOL
  by papír kupoval za strop 0.1 SOL (2 % účtu) místo 0.05 SOL a poplatky by vážily polovičně.

## Ověření peněženek (stav 9. 12. 2026)

| trader | adresa | stav |
|---|---|---|
| euris | `DfMxre4cKmvogbLrPigxmibVTTQDuzjdXojWzjCXXhzj` | ✅ z kolscan.io, obchoduje přímo, bot jeho obchody vidí. ~6 nákupů denně, medián 0,26 SOL, drží typicky 5 min. Do 10. 12. bot přehlížel jeho nákupy, ke kterým terminál přidal 1 jednotku tokenu xStock (opraveno). Kopírovat jen papírově, viz [TRADERS.md](TRADERS.md) |
| orangie | `83b2LMf12aLec92kur3duRA8VvUkLaXUtML31aCcZNCM` | ✅ FOMO peněženka z fomowalletfinder.com (verified). Sám podepisuje, obchoduje v USDC. Kolscan adresa `DuQab…` sama neobchoduje |
| kimchi | `Gs5FHwYLrDBmCmiv5VhBLCvyiBmBYfcPedZDqR88GYeX` | ❌ na kolscan.io není, adresa jen z článku BTCC. Drží ~668 SOL, sama nepodepisuje – stejný vzor jako Orangie. Vypnuto |

Dalšího tradera přidáš příkazem (postup výběru je níž v části Kolscan):

```bash
python -m copytrader add-trader cupsey ADRESA --x jeho_ucet_na_x
```

Příkaz ověří, že adresa je platná, podívá se na posledních 20 transakcí a upozorní,
když peněženka sama neobchoduje. Pak tradera připíše do `config.yaml`. Běžící bot
změnu načte až po restartu. Podrobnější kontrola:

```bash
python -m copytrader inspect ADRESA
```

### Výběr traderů na Kolscan

[kolscan.io](https://kolscan.io/leaderboard) má žebříček KOL traderů s jejich adresami.
Bot ho sám nestahuje: podmínky webu výslovně zakazují boty, automatizaci a scraping.
Vybíráš tedy ručně v prohlížeči (pár minut týdně) a adresu zkopíruješ do `add-trader`.

Na co se dívat:
- **zisk za 30 dní, ne za den.** Denní žebříček je hlavně štěstí;
- **úspěšnost (win rate) kolem 40–60 %** s velkými výhrami je běžná. 90 % u stovek
  obchodů bývá podezřelé (prodej vlastních tokenů, wash trading);
- **počet obchodů za den.** Při 50+ denně a držení pár sekund je kopírování marné: než
  bot koupí, trader už prodává. Hodí se ti ti, co drží minuty až hodiny;
- **velikost nákupů.** Když dává 0,1 SOL, tvůj nákup 0,1 SOL hýbe cenou stejně jako jeho;
- adresa na Kolscanu nemusí být ta, ze které obchoduje (viz Orangie výš). Vždycky
  ověř `add-trader`/`inspect`. Pak nech bota běžet papírově a po týdnu se podívej
  do `status` na skóre – špatné tradery vypni (`enabled: false`).

### Signály z X (Twitteru)

Každé oznámení o nákupu tradera obsahuje zdarma odkaz na živé hledání tokenu na X
(a na profil tradera, když má v configu `x:`). Stačí kliknout.

Volitelně bot po každém zkopírovaném nákupu sám zjistí, kolik se o tokenu za poslední
hodinu píše, kolik to má reakcí a kdo s kolika sledujícími o něm píše. Pošle to jako
oznámení `𝕏 $TICKER: …` a zapíše do `state/x_signals.csv`. Po pár týdnech se dá
porovnat, jestli tokeny s větším hypem dopadají líp.

- Děje se to až **po** nákupu a na pozadí. Trader nakupuje dřív, než se o tokenu píše,
  takže čekat na X by kopii jen zdrželo.
- X API je od roku 2026 placené za použití: [~0,005 $ za přečtený příspěvek](https://docs.x.com/x-api/getting-started/pricing),
  jedna kontrola s 10 příspěvky tedy ~0,05 $. Při 10 nákupech denně ~15 $ měsíčně.
- Zapnutí: účet na [console.x.com](https://console.x.com), dobít kredit, vytvořit
  aplikaci a její Bearer token dát do `.env` jako `X_BEARER_TOKEN`. Bez tokenu se nic
  neplatí a fungují jen odkazy.

### Traderi přes FOMO

Obchody v appce FOMO vypadají na blockchainu jinak než běžné obchody:
- transakci podepisuje a platí server FOMO (`FHpcNSe6tb2n15bAdq4BkeYWGyZKFD7yLYrH92ng7wCT`). Plátce se ale mění: u Orangieho vlastních obchodů 10. 12. podepisoval on sám a poplatek platila adresa `AgmLJBMD…`;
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

### Jak Orangie vstupuje a vystupuje (on-chain, 8.–9. 12. 2026)

Celá studie (jeho vlastní slova, rizika, obvinění, lekce pro bota): [ORANGIE.md](ORANGIE.md).
Studie dalších známých traderů (Cented, Cupsey, Gake, Ansem, Euris, Kimchi) – kdo sám obchoduje,
kdo jde kopírovat a co z toho bot dělá: [TRADERS.md](TRADERS.md).

Okno ~29 hodin (víc historie veřejné RPC nedrží), 34 transakcí:

| token | vstup | výstup | výsledek |
|---|---|---|---|
| `51zsXE…` | 1× 500 USDC (09.12. 02:13) | 1× 100 % za 554,73 USDC po 13,7 h | +11 % |
| `B8bkqf…pump` | před oknem | 1× 100 % za 28 USDC | ? |
| `3NZ9JM…` | žádný nákup: dostával ho jako odměnu holderům (pump.fun `DistributeFeeToHolders`, 28×) | 1× 100 % za 16 283 USDC | odměna, ne obchod |

Co z toho plyne:
- Žádné postupné vybírání zisku (TP žebřík) ani přikupování: jeden nákup, jeden prodej celé pozice.
- Stop-loss na chainu nejde poznat. Kdyby FOMO spustil SL/TP příkaz, vypadá to jako obyčejný prodej.
  Oba prodeje přišly 2 minuty po sobě a hned potom odešlo 6000 USDC z peněženky – spíš ruční
  „vybrání“ než automatický příkaz.
- Obchoduje málo (1 nový memecoin za den a půl), drží hodiny, ne minuty. Filtr na frekvenci
  u něj není potřeba; kopírovat poměrný prodej sedí na jeho styl.
- Vzorek je malý. S Helius RPC (plná historie) spusť `python -m copytrader stats` za 30 dní.

## Přepnutí na skutečné peníze

Až budeš mít aspoň pár týdnů papírových výsledků a budou kladné:

1. Založ **novou samostatnou peněženku jen pro bota** (např. nový účet v Phantomu)
   a pošli na ni jen tolik SOL, kolik jsi ochotný ztratit.
2. Exportuj z ní privátní klíč do `.env` jako `SOLANA_PRIVATE_KEY`.
   Nikdy ho nikomu neposílej a nedávej do gitu (`.env` je v `.gitignore`).
3. V `config.yaml` nastav `mode: live`.

## Velikost pozic: kolik dát do jednoho obchodu

Nejdůležitější nastavení celého bota. Ne „který token“, ale „kolik“ rozhoduje, jestli účet přežije.

**Pravidlo:** u memecoinu počítej s tím, že každá pozice může jít na nulu (rug, dump). Velikost
pozice je proto zároveň maximální ztráta z ní. Proto bot dává do jednoho obchodu jen **5 % účtu**:

| účet | jeden nákup (5 %) | normální ztráta (stop loss 60 %) | nejhorší případ (rug) |
|---|---|---|---|
| 1 SOL | 0.05 SOL | 0.03 SOL = 3 % účtu | 0.05 SOL = 5 % účtu |
| 0.8 SOL (po ztrátách) | 0.04 SOL | 0.024 SOL | 0.04 SOL |
| 3 SOL | 0.1 SOL (strop `buy_amount_sol`) | 0.06 SOL = 2 % | 0.1 SOL = 3,3 % |

Pojistky nad tím:
- **max 30 % účtu v pozicích** (`max_total_pct`), aspoň 70 % je vždy v SOL. Ani 5 rugů najednou účet nezničí.
- **max 5 pozic** (`max_open_positions`).
- **denní limit** 0.1 SOL ztráty (`max_daily_loss_sol`) – pak do půlnoci nekupuje.
- **pojistka účtu** 40 % propadu (`max_drawdown_pct`) – pak nekupuje vůbec, dokud to nevyhodnotíš.
- Pod ~0.6 SOL by nákup byl menší než `min_buy_sol` (0.03) a poplatky by ho sežraly – bot přestane
  kupovat a řekne proč. Malý účet se dorovnává vkladem, ne většími sázkami.

Proč procenta a ne pevná částka: po sérii ztrát se sázky samy zmenší (5 % ze 0.8 je méně než
5 % z 1), takže propad zpomaluje. Pevná částka by naopak se zmenšujícím se účtem riskovala
čím dál větší kus. Tohle dělají všichni, kdo v tradingu přežívají roky.

Proč ne víc, i když top tradeři „dávají velké“: trader s 500 SOL, který dá 5 SOL, riskuje 1 %
účtu. Když ty dáš 0.5 SOL z 1 SOL, riskuješ 50 %. Kopíruj jeho rozhodnutí, ne jeho částky.
Kolik dává konkrétní trader v % svého účtu, ukáže `python -m copytrader risk JMÉNO`.

Hodnota účtu se počítá z toho, co jsi do pozic vložil (ne z jejich aktuální ceny). Když jsou
otevřené pozice v minusu, nákup je tedy trochu větší, než by byl podle tržní ceny – proto stop loss
a strop 30 %.

## Deník obchodů (trades.csv)

Každý nákup a prodej je jeden řádek. Kromě času, částky (`sol`, včetně poplatku), tokenů,
zisku (`pnl_sol`), podpisů a poznámky má deník tyhle sloupce:

| sloupec | význam |
|---|---|
| `position_id` | 8 znaků, stejné pro nákup a všechny prodeje jedné pozice (i když se stejný token později koupí znovu) |
| `reason` | proč: `copy` (kopie nákupu / celého prodeje), `partial_copy` (část), `outflow` (trader tokeny poslal pryč), `missed_exit` (kontrola zůstatku – prodej jsme nezachytili), `retry` (opakovaný prodej po chybě), `take_profit`, `stop_loss`, `max_hold`, `write_off` (odpis neprodejného), `pending_late` (live transakce potvrzená až dodatečně), `failed_swap` (papírový swap by naživo selhal – `sol` 0, `pnl_sol` = minus zaplacený poplatek) |
| `trader_price_sol`, `our_price_sol`, `premium_pct` | cena tradera při vstupu, naše cena (bez poplatku) a o kolik % jsme koupili dráž. Papír: podle skutečného (zpožděného) plnění – stejné číslo je v poznámce a ve zprávě o nákupu, i když filtr `max_entry_premium_pct` viděl první nabídku |
| `quoted_out`, `filled_out`, `slippage_pct` | co slibovala nabídka Jupiteru, co jsme dostali (nákup v tokenech, prodej v SOL) a o kolik % méně. Papír: první nabídka proti nabídce po `paper_fill_delay_sec` (prázdné, když druhá nabídka nešla nebo je `paper_fill_delay_sec: 0` – skluz se nezměřil); live: nabídka proti transakci na chainu |
| `detect_delay_s`, `fill_delay_s` | za kolik s po obchodu tradera ho bot zpracoval a za kolik byl náš obchod hotový (live: blockTime naší transakce minus jeho) |
| `sol_usd` | cena SOL v USD v tu chvíli (pro daně; prázdné, když Jupiter neodpověděl) |
| `fee_sol` | poplatek transakce: papír `paper_tx_cost_sol`, live skutečný poplatek z chainu (základ + priority fee) |
| `trader_exit_price_sol`, `exit_gap_pct` | u kopie prodeje: za kolik prodal trader a o kolik % hůř (záporné) nebo líp jsme prodali my |

**Starý formát.** Když `trades.csv` ze starší verze bota má jiné sloupce, bot ho při startu
(nebo při prvním obchodu) přejmenuje na `trades_v1.csv` a začne nový – žádný řádek se neztratí
(když `trades_v1.csv` už existuje, vezme `trades_v1_2.csv` atd.). Přijde zpráva „📒 trades.csv má
starý formát – přesunut do trades_v1.csv“.

**Měření papíru začíná znovu.** Od této verze papír plní za zpožděnou kotaci a platí poplatek
0.002 SOL místo 0.001 SOL za transakci, takže výsledky jsou horší než dřív – a realističtější.
Starší papírové výsledky (`trades_v1.csv`, `status`) s novými nesrovnávej: 8 týdnů a 150 obchodů
z [Než dáš skutečné peníze](#než-dáš-skutečné-peníze) se počítá od přechodu. Poznamenej si datum
a „Realizovaný zisk/ztráta“ ze `status` v den přechodu – nové výsledky počítej od nich (nebo jen
z nového `trades.csv`). Obojí obsahuje i poplatky swapů, které by naživo selhaly (řádky
`failed_swap`), takže sedí s papírovým zůstatkem.

**Zpožděné plnění papíru.** Skutečná transakce přistane na chainu za pár sekund a cena se mezitím
pohne. Papír proto po kontrole filtrů (ty vidí první nabídku) počká `paper_fill_delay_sec`, zeptá
se Jupiteru znovu a plní za tu pozdější nabídku. Když cena mezitím utekla víc, než dovolí skluz
(`slippage_bps`, u prodeje aspoň 30 %), skutečný swap by na chainu selhal – papír obchod neprovede,
strhne jen poplatek a hlásí „naživo by transakce selhala“. Poplatek se počítá jako realizovaná
ztráta (denní limit, limit ztráty tradera, `status`) a v deníku je řádek `failed_swap`. Prodej po
traderovi pak zkusí znovu jako naživo – celý i částečný: když trader prodal třeba 50 % a náš prodej
selhal, prodá stejný podíl další kontrola výstupů (`reason` `retry`). Když druhá nabídka nejde, plní za první s poznámkou „bez zpožděné kotace“.
**Čekání blokuje celou smyčku bota:** po dobu 3 s nesleduje tradery ani nekontroluje ostatní pozice.
S 1–2 tradery, kteří drží minuty až hodiny, to nevadí. U skalperů, kteří obchodují každých pár
sekund, bot přijde o další signály – to je ale samo o sobě důvod je nekopírovat. Až poběží live,
nastav `paper_fill_delay_sec` podle mediánu `fill_delay_s` z live řádků deníku.

## Nastavení (config.yaml)

| položka | význam |
|---|---|
| `position_pct` | velikost nákupu jako % aktuálního účtu (volné SOL + vložené v pozicích), výchozí 5. Viz [Velikost pozic](#velikost-pozic-kolik-dát-do-jednoho-obchodu). 0 = pevně `buy_amount_sol` |
| `buy_amount_sol` | strop jednoho nákupu (výchozí 0.1 SOL); při `position_pct: 0` pevná částka |
| `min_buy_sol` | menší nákup bot neudělá (výchozí 0.03 SOL): poplatky za nákup a prodej (~0.002 SOL) by z něj sežraly přes 5 % |
| `min_trader_buy_sol` | kopírovat jen nákupy, kde trader dal aspoň tolik (odfiltruje jeho "testovací" mini nákupy). Nákup za USDC/USDT se přepočítá aktuální cenou SOL (když ji Jupiter nedá, nákup projde) |
| `copy_first_buy_only` | `true` (výchozí): kopírovat jen první nákup tradera v tokenu. Když trader token už držel (víc než `first_buy_pre_tolerance_pct` z toho, co teď kupuje), je to dokup a bot ho nekopíruje („⏭️ … trader token už držel – dokupuje, kopíruji jen jeho první nákup“). Platí i tehdy, když bot první nákup zmeškal nebo přeskočil (malý pod `min_trader_buy_sol`, přirážka, limit pozic): pozdější dokup je dražší a přirážka by se měřila k němu. Důvod a slabá místa důkazu: [TRADERS.md](TRADERS.md). `false` = jako dřív, kopírovat první nákup, který projde filtry |
| `first_buy_pre_tolerance_pct` | kolik % z nového nákupu smí trader držet předem, aby to byl pořád „první nákup“ (výchozí 5: zbytky a prach dokupem nejsou) |
| `trader_reentry_block_min` | trader token celý prodal (aspoň 99 %) a do tolika minut (výchozí 30) ho kupuje znovu = návrat nekopírovat („⏭️ … trader token celý prodal před N min a vrací se“). Hlídá se i u tokenů, které bot nekopíroval; po restartu platí dál (`state.json`). Opírá se o jediný pozorovaný případ (Cented, MAXX v [TRADERS.md](TRADERS.md)). Doplňuje `rebuy_cooldown_min`, který blokuje token, který jsme prodali my. 0 = vypnuto |
| `max_copy_delay_sec` | starší obchod už nekopírovat, cena mezitím mohla vyletět |
| `max_price_impact_pct` | nekupovat, když by náš nákup moc pohnul cenou (mrtvá likvidita) |
| `max_entry_premium_pct` | nekupovat, když je cena už o víc % výš, než za kolik koupil trader (zbytek jeho růstu už je pryč). U traderů platících USDC se přepočítá přes cenu SOL |
| `min_liquidity_usd` | nekupovat token, který má podle DEX Screeneru ve všech poolech dohromady méně než tolik $ (výchozí 10 000). Malá likvidita = při prodeji ztratíš hodně na skluzu, nebo pool někdo vytáhne. Když trader kupuje na bonding curve (pump.fun, Meteora DBC, LaunchLab, Moonshot, boop – pozná se z jeho transakce), nekontroluje se: křivka tokeny vždy vykoupí. 0 = vypnuto |
| `require_liquidity_data` | `false`: když DEX Screener nejde nebo token ještě nezná (úplně nový pool), nákup projde a hlídá ho jen test prodejnosti. `true`: takové nákupy přeskočit |
| `max_top10_holders_pct` | nekupovat, když 10 největších skutečných peněženek drží víc než tolik % (výchozí 30). Pooly, bonding curve a lockery se nepočítají (jsou to adresy programů, ne peněženky). Funguje jen s Helius RPC – veřejné RPC tyhle dotazy odmítá, kontrola se pak přeskočí |
| `rug_checks` | přeskočit token, kde tvůrce může dotisknout tokeny (mint authority), zmrazit je (freeze authority), nebo má Token-2022 past: daň z převodu, trvalý delegát (může tokeny vzít), transfer hook, nepřevoditelnost, pozastavení. Pump.fun tokeny projdou, authority odebírá. Koncentraci držitelů zatím nekontroluje (veřejné RPC to nedá, s Helius jde přidat) |
| `max_roundtrip_loss_pct` | test prodejnosti: před nákupem se Jupiter zeptá, za kolik by šlo koupené hned prodat. Když prodat nejde (honeypot) nebo by se ztratilo víc než tolik % (daň, mizerná likvidita), nekupuje. Výchozí 20 |
| `slippage_bps` | povolený skluz, 1500 = 15 % |
| `max_open_positions`, `max_total_pct`, `max_total_sol` | strop na počet pozic (výchozí 5), na podíl účtu v pozicích (výchozí 30 %) a na celkem vložené SOL |
| `sol_reserve` | kolik SOL nechat vždy na poplatky a prodeje (výchozí 0.05) |
| `take_profit_x`, `take_profit_sell_pct` | profi „vybrat vklad“: při 2x prodat 50 % pozice, zbytek jede zdarma. Pak dál kopíruje prodeje tradera |
| `stop_loss_pct` | pojistka: při ztrátě tolika % (výchozí 60) prodat vše. Hlavně pro případ, že trader prodá jinde a bot to neuvidí (bez Helius RPC nejde `trader_reconcile_min`) |
| `max_hold_hours` | pozici starší než tolik hodin (výchozí 72) prodat |
| `write_off_hours` | když Jupiter token vůbec neprodá (po rugu nemá kam), bot to zkouší s rostoucí prodlevou (1 min … 1 h) a ozve se jen jednou. Po tolika hodinách (výchozí 24) pozici odepíše jako ztrátu, ať neblokuje limity. Tokeny zůstanou v peněžence |
| `catchup_max_pages` | po výpadku (spánek Macu, restart, nasazení) bot dočte všechny nové transakce tradera po stránkách po 100, nejvýš tolik stránek (výchozí 8 = 800 transakcí). Staré transakce traderů, od kterých nic nedržíme, ani nestahuje (na kopii nákupu je pozdě). Když je jich víc, ozve se a hned ověří zůstatek tradera (`trader_reconcile_min`, jen s Helius RPC). Když to nejde (veřejné RPC, `trader_reconcile_min: 0`), napíše, které pozice máš zkontrolovat ručně |
| `flood_max_sig_per_min` | když peněženka tradera dostává víc podpisů za minutu (výchozí 600; měří se za poslední minutu podle času bloku a posuzuje se až od 20 podpisů v ní, takže záplavu pozná i websocket, který se ptá každou půl sekundu), nebo dvakrát za sebou víc nových transakcí, než `catchup_max_pages` dočte, je „zahlcená“ cizími transakcemi (u Centeda ~22 až ~109 za sekundu, viz [TRADERS.md](TRADERS.md)). Bot pak jeho transakce nestahuje (každá je dotaz na RPC a zdržela by kopírování ostatních traderů), jen posouvá kurzor, a jeho nákupy nekopíruje. Jeho prodeje tím nevidí: pozice od něj chrání kontrola zůstatku (`trader_reconcile_min`) každých 30 s místo pár minut – jen s Helius RPC – a stop-loss, take-profit a `max_hold_hours`. Oznámí „🌊 … peněženku zahlcují cizí transakce“ a až je provoz 10 min pod polovinou prahu, „✅ … zahlcení skončilo“. `status` ho ukáže jako ZAHLCENÝ. Websocket kvůli němu bota dál budí (nejvýš 2× za sekundu) a každé probuzení stojí dotazy na RPC – když zahlcení trvá, tradera vypni (`enabled: false`). Vypnutému nebo z configu odebranému traderovi bot zahlcení zapomene; když ho zase zapneš, posoudí ho znovu. 0 = vypnuto |
| `trader_reconcile_min` | jednou za tolik minut (výchozí 5) a hned po výpadku bot ověří na chainu, kolik tokenu trader ještě drží. Když drží nejvýš 10 % toho, co podle jeho posledního obchodu měl, prodá vše; když mu ubylo aspoň 25 %, prodá stejný podíl (když prodej selže, zkusí ho znovu při další kontrole). Zachytí prodej v jiné peněžence, přesun tokenů nebo prodej, který proběhl, když bot neběžel. Počet je ve `status` ve sloupci „zmešk.“. Funguje jen s Helius RPC – veřejné RPC tenhle dotaz odmítá, kontrola pak spí (v logu jednou „potřebuje Helius RPC“). 0 = vypnuto |
| `sell_on_leader_exit` | `true` (výchozí): při zmeškaném odchodu tradera (viz `trader_reconcile_min`) prodat stejný podíl. `false`: jen ohlásit, prodej nechat na tobě |
| `use_websocket` | obchod tradera zachytit hned přes websocket (~0.5 s), ne až při další kontrole. Funguje jen s RPC, které zprávy opravdu posílá (Helius). Veřejné publicnode odběr nepotvrdí – pak bot jede dotazováním každé 2 s a napíše to do logu |
| `ws_poll_interval_sec` | když je websocket připojený a prokazatelně doručuje zprávy o obchodech (přišla aspoň jedna), obchod ohlásí hned on a dotaz na peněženky je jen záloha – bot se pak ptá jen jednou za tolik s (výchozí 20) místo `poll_interval_sec`. Šetří kvótu RPC: 2 tradeři po 2 s = ~86 000 dotazů za den, po 20 s ~9 000. Probuzení websocketem dál načte obchod hned (a když ho RPC ještě nevrací, bot se dalších až 10 s ptá po `poll_interval_sec`, než ho najde), kontrola cen pozic (`exit_check_sec`) běží beze změny. Když websocket vypadne, bot se hned vrátí k `poll_interval_sec`. Max 60 (obchod, který websocket nedoručí, musí přijít včas na kopii, viz `max_copy_delay_sec`), 0 = vždy `poll_interval_sec` |
| `rpc_daily_budget` | bot počítá RPC dotazy za den (místní čas, včetně opakování; jen běžící bot, ne `stats`/`replay`). „💓 Bot běží“ i `status` ukazují „RPC dotazů dnes: N“ a nad tímto počtem (výchozí 80 000) upozornění, v logu jednou za den. Nastav podle kvóty svého RPC (měsíční kvóta / 30). Počet se ukládá do `state/rpc_usage.json` (každou minutu) a přežije restart. 0 = upozornění vypnuto |
| `priority_fee_mode` | `dynamic` (výchozí): poplatek odhadne Jupiter podle aktuálního provozu, se stropem `priority_fee_max_lamports`. `jito`: tip validátorům přes Jito, transakce jde i do Jito block engine (rychlejší při návalu). `fixed`: pevný `priority_fee_lamports` |
| `max_daily_loss_sol` | denní limit ztráty: když realizovaná ztráta za dnešek (místní čas) dosáhne tolika SOL, bot do půlnoci nekupuje. Prodeje kopíruje dál. Počítá jen uzavřené obchody, ne propad otevřených pozic |
| `trader_max_loss_sol` | když kopie jednoho tradera ztratí tolik SOL, bot ho pozastaví (viz `status` a `unpause`) |
| `rebuy_cooldown_min` | prodaný token tolik minut (výchozí 240) znovu nekupovat, ani když ho trader koupí znovu. Orangie sám přiznal, že ztrácí právě opakovaným nákupem coinu, na kterém už vydělal ([X](https://x.com/orangie/status/1841682922987831606)) |
| `quick_dump_sec`, `max_quick_dumps` | když trader z naší kopie poprvé prodá do 60 s po našem nákupu a my na tom proděláme, je to „rychlý prodej“. 3 z posledních 10 kopií = bot ho pozastaví (může prodávat do kopírovačů, nebo je na kopírování moc rychlý). Počet je ve `status` ve sloupci „rychlé“ |
| `max_drawdown_pct` | pojistka celého účtu: když kapitál (volné SOL + vložené v pozicích) klesne o tolik % od prvního nákupu (výchozí 40), bot přestane kupovat a ozve se. Prodeje běží dál. Pokračovat (nebo po vkladu/výběru): `python -m copytrader reset-equity` (bot může běžet, převezme to sám) |
| `heartbeat_hours` | jednou za tolik hodin (výchozí 24) zpráva „💓 Bot běží“ se souhrnem a uptime. Když nepřijde, bot nejede |
| `healthcheck_ping_sec` | jak často (výchozí 60 s) pingnout `HEALTHCHECK_URL` z `.env` (healthchecks.io). Pinguje jen běžící smyčka; při výpadku RPC `/fail`. Bez `HEALTHCHECK_URL` nic. Viz [Hlídání provozu](#hlídání-provozu) |
| `stall_alert_sec` | smyčka tolik s (výchozí 300) nepokročí = „🧊 Bot se zasekl“ a výpis vláken do logu, po rozjetí „✅ Bot zase běží“, a healthcheck se přestane pingat. Spánek počítače se nepočítá. 0 = zpráva vypnutá (healthcheck se pak přestane pingat po 5 min bez postupu) |
| `rpc_down_alert_sec` | RPC tolik s (výchozí 180) nejde u žádného tradera = „📡 RPC nefunguje“, po návratu „📡 RPC zase funguje“. 0 = vypnuto |
| `gap_alert_sec` | bot nejel déle než tolik s (výchozí 120: spánek, zaseknutí, restart; pád bez řádného ukončení vždy, i kratší) = oznámení, řádek v `state/outages.csv`, hned kontrola výstupů a zůstatků traderů a souhrn dohledaných obchodů. 0 = vypnuto |
| `max_clock_skew_sec` | hodiny počítače se od času posledního bloku liší o víc (výchozí 10 s, menší nejde – blok je 1–2 s pozadu) = upozornění. Kontroluje se při startu a každých 6 h. 0 = vypnuto |
| `prevent_mac_sleep` | `true` (výchozí): na Macu `run` spustí `caffeinate`, aby počítač neusnul, dokud bot běží. Zavřené víko na baterii ho uspí i tak. Viz [Bot na Macu](#bot-na-macu) |
| `close_token_accounts` | live: po prodeji celé pozice zavřít prázdný token účet. Vrátí ~0.002 SOL nájmu, u obchodu za 0.1 SOL je to ~2 % |
| `paper_tx_cost_sol` | papír: kolik SOL odečíst za každou simulovanou transakci (poplatek sítě a priority fee, výchozí 0.002 – review odhaduje 0.003–0.006 SOL za nákup i prodej dohromady). Papírové výsledky pak nejsou lepší, než by byly naživo. Strhne se i u swapu, který by naživo selhal (počítá se do zisku/ztráty, v deníku řádek `failed_swap`) |
| `paper_fill_delay_sec` | papír: po kolika s (výchozí 3) se Jupiter zeptá znovu a obchod se vyplní za tu pozdější cenu, jako když skutečná transakce přistane na chainu. Cena utekla víc než skluz = swap „selže“, zaplatí se jen poplatek. Po tu dobu bot stojí (viz [Deník obchodů](#deník-obchodů-tradescsv)). 0 = vypnuto, max 30 |
| `live_bankroll_sol` | kolik SOL plánuješ dát naživo (výchozí 1). Jen pro porovnání: když `paper_start_sol` je jiný, bot při startu upozorní, že papír kupuje jinými částkami a poplatky váží jinak |
| `x_max_results`, `x_lookback_min` | kontrola na X po nákupu (jen s `X_BEARER_TOKEN`): kolik příspěvků načíst (10–100) a za kolik minut zpět |

## Co používají profíci a co z toho bot umí

| profi nástroj | v botovi |
|---|---|
| okamžité zachycení obchodu (websocket) | ano, `use_websocket` |
| priority fee podle provozu, Jito tipy (Axiom, Photon, BullX) | ano, `priority_fee_mode` |
| rychlé soukromé RPC | připraveno – stačí Helius URL do `.env` |
| kontrola mint/freeze authority a Token-2022 pastí (RugCheck) | ano, `rug_checks` |
| test prodejnosti / honeypot | ano, `max_roundtrip_loss_pct` |
| likvidita poolu (DEX Screener) | ano, `min_liquidity_usd` |
| koncentrace držitelů (GMGN, Bubblemaps) | ano, `max_top10_holders_pct` (s Helius) |
| vybrat vklad při 2x, stop loss, max. doba držení | ano, `take_profit_x`, `stop_loss_pct`, `max_hold_hours` |
| velikost pozice jako % účtu, strop expozice | ano, `position_pct`, `max_total_pct` |
| denní limit ztráty, skóre traderů | ano, `max_daily_loss_sol`, `trader_max_loss_sol`, `status` |
| pojistka celého účtu, heartbeat, vrácení nájmu token účtů | ano, `max_drawdown_pct`, `heartbeat_hours`, `close_token_accounts` |
| hlídání provozu: dead-man's switch, watchdog, uptime | ano, `HEALTHCHECK_URL` (healthchecks.io zdarma), systemd watchdog, `state/outages.csv`, `state/uptime.json` |
| nekupovat znovu po prodeji, odhalit tradera, který prodává do kopírovačů | ano, `rebuy_cooldown_min`, `max_quick_dumps` |
| kopírovat jen první nákup, ne dokupy a návrat tradera | ano, `copy_first_buy_only`, `trader_reentry_block_min` |
| zahlcená peněženka nezdrží ostatní tradery | ano, `flood_max_sig_per_min` |
| sociální signály z X | ano: odkaz na hledání v každém oznámení zdarma; s `X_BEARER_TOKEN` po nákupu i počet příspěvků, reakcí a autorů (~0,05 $ za kontrolu) |
| žebříček traderů (Kolscan, GMGN) | ručně: vybereš na webu, přidáš `add-trader` (Kolscan automatizaci zakazuje) |
| Geyser/gRPC stream, vlastní node, co-location | ne: stovky $ měsíčně, pro malý kapitál se nevyplatí |
| bundly/snipe při spuštění tokenu | ne: to není kopírování, jiná (riskantní) hra |

## Než dáš skutečné peníze

Nezávislá kritika celého plánu je v [BUSINESS_REVIEW.md](BUSINESS_REVIEW.md) (anglicky).
Hodnocení 2,5/10 jako způsob, jak vydělat: kopírování se zpožděním za traderem, kterého
sledují tisíce lidí, má nejspíš záporné očekávání. Smysl to má hlavně jako levné učení.

Doporučená pravidla odtud:
- **Papír aspoň 8 týdnů a 150 uzavřených obchodů**, max. 2 tradeři, žádný, kdo drží méně než hodinu.
- **Naživo jen když** papír vydělává po všech poplatcích aspoň +15 % na obchod v průměru, a to
  i bez jednoho nejlepšího obchodu; průměrný vstup max. 5 % nad traderem.
- **První ostrý test**: 0,05 SOL na obchod, max. 0,3 SOL v pozicích, 50 obchodů – to je přesně
  výchozí nastavení pro účet 1 SOL (`position_pct: 5`, `max_total_pct: 30`).
- **Okamžitě skonči**, když peněženka klesne na 0,6 SOL, 2 týdny po sobě ztráta, nebo se naživo
  děje něco nevysvětlitelného (chybějící prodej, dvojitý nákup). Nové nákupy zastaví
  `python -m copytrader halt DŮVOD`, otevřené pozice bot dál prodává.
- **Nikdy nedoplňuj** peníze ani nezvyšuj sázku v prvních 3 měsících.
- **Daně (ČR)**: osvobození do 100 000 Kč se počítá z hrubých příjmů z převodů, ne ze zisku, a
  swapy krypto↔krypto se nejspíš počítají taky. `state/trades.csv` si schovej a ověř s daňovým poradcem.

## Na co si dát pozor

- **Vždycky kupuješ dráž než trader.** Kupuješ až po něm, takže kus růstu mu
  zaplatíš ty. U velkých jmen je navíc za ním stovky dalších kopírovacích botů.
  Papírový režim ukáže, kolik tě to reálně stojí.
- **Trader může tokeny přesunout do jiné peněženky a prodat tam.** Bot pozná, že tokeny
  z jeho peněženky odešly bez prodeje (převod, výměna za jiný token, prodej, kde peníze
  dorazily jinam), a prodá stejný podíl („🔴 … poslal … pryč bez prodeje“). Může to být
  i falešný poplach (přesun do lockeru nebo do jeho druhé peněženky) – bot radši prodá.
  S Helius RPC navíc každých 5 min ověří, že trader token pořád drží (`trader_reconcile_min`),
  a tak chytí i prodej, který proběhl, když bot neběžel. S veřejným RPC tahle kontrola nejde –
  kontroluj `status` a staré pozice prodej ručně.
- **Trader prodávající za USDC:** prodej se zkopíruje (bot prodá za SOL); filtr
  `min_trader_buy_sol` přepočítá jeho nákup aktuální cenou SOL.
- **Rug pully:** token může jít během vteřin na nulu a trader to nemusí stihnout taky.
- Na sledování 2–5 traderů stačí Helius zdarma: když websocket doručuje, bot se na peněženky
  ptá jen každých `ws_poll_interval_sec` (20 s). Kolik dotazů za den spotřebuje, ukazuje
  `status` a „💓 Bot běží“ („RPC dotazů dnes“, upozornění nad `rpc_daily_budget`).

## Testy

```bash
python -m pytest -q
```
