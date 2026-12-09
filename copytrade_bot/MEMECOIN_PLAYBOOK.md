# Memecoin playbook

Základ znalostí pro kopírování memecoin traderů: jak trh funguje, co dělá token
virálním, poučení z velkých případů a z toho odvozená pravidla pro bota.

Stav k prosinci 2026. Čísla pocházejí z novinových článků, on-chain analýz a dvou
akademických prací. Zdroje se často liší, proto jsou čísla uvedená jako přibližná.
Odkazy jsou na konci.

---

## 1. Deset věcí, které musíš vědět

1. **Memecoiny jsou loterie s mírně ovlivnitelnými kurzy.** Na pump.fun vzniká
   desítky tisíc tokenů denně. Na DEX se z nich dostane (graduuje) zhruba 0,6–1,4 %.
2. **Většina lidí prodělává.** Podle různých měření je ve ztrátě 60–74 % obchodníků.
   Jen asi 3 % vydělala přes 1 000 $ a pod 1 % přes 10 000 $.
3. **Vydělávají hlavně ti, kdo jsou první.** Tvůrci tokenu a sniper boti kupují
   v prvních sekundách za nejnižší cenu. Běžní obchodníci kupují až po nich.
4. **Kopírování má zabudovanou nevýhodu.** Kupuješ až po traderovi, takže kus růstu
   mu zaplatíš ty. Bitquery zjistil, že jen asi 26 % velkých memecoin zisků vzniklo
   způsobem, který jde zkopírovat.
5. **Virální token potřebuje příběh, který lidé už znají.** Musí jít o existující
   meme, aktuální událost, celebritu nebo zvíře z internetu. Token „z ničeho“ má
   výrazně menší šanci.
6. **Pozornost rychle vyprchá.** Asi 8 z 10 tokenů z pump.fun přestane obchodovat
   po prvním dni. I obří tokeny jako TRUMP nebo LIBRA spadly o 90–98 %.
7. **Insideři a influenceři často prodávají do tvého nákupu.** LIBRA: 8 insider
   peněženek vybralo asi 107 mil. $. Podle Arkhamu platí, že čím víc má influencer
   followerů, tím hůř jeho tipy dopadají.
8. **Bezpečnostní kontrola je nutná, ale nestačí.** Zrušené mint a freeze authority
   a spálená likvidita odfiltrují hrubé podvody. Token ale stejně může spadnout o 90 %.
9. **Velikost pozice je jediná pojistka, která opravdu funguje.** Profíci dávají
   do jednoho memecoinu 1–2 % kapitálu. Počítají s tím, že každá pozice může jít na nulu.
10. **Zisky se vybírají postupně.** Nejdřív vytáhni vklad, pak prodávej po částech
    a nech si malý zbytek pro případ dalšího růstu („moonbag“). Trefit vrchol
    je skoro nemožné.

---

## 2. Jak trh funguje

### Životní cyklus tokenu na pump.fun

1. **Vytvoření.** Kdokoli za pár centů založí token. Prodává se po „bonding curve“
   (vzorec, kde cena roste s každým nákupem).
2. **Snipeři.** V prvních ~1,3 sekundy kupuje cizí peněženka zhruba u poloviny
   nových tokenů. Jde většinou o boty.
3. **Graduace.** Když token nasbírá dost peněz, přesune se na DEX (PumpSwap
   nebo Raydium). Zvládne to asi 0,6–1,4 % tokenů. Studie z února 2026 našla
   z 655 770 tokenů jen 4 338 graduovaných (0,63 %).
4. **Výprodej raných kupců.** Po graduaci raní kupci prodávají levně nakoupené
   tokeny do nových kupců.
5. **Buď příběh, nebo smrt.** Asi 79 % tokenů po prvním dni přestane obchodovat.
   Solidus Labs uvádí, že 98,6 % tokenů skončí s likviditou pod 1 000 $.

### Kdo vydělává

Studie ~6 000 projektů na pump.fun (Sydney 2025) porovnala, kdo jsou nejúspěšnější
obchodníci:

| skupina obchodníků | z toho tvůrci tokenu | z toho snipeři |
|---|---|---|
| vítězové | 19,2 % | 16,0 % |
| průměrní | 4,4 % | 3,3 % |
| poražení | 0,8 % | 1,0 % |

Mezi vítězi je tedy tvůrců a sniperů 4–5× víc než mezi průměrnými obchodníky.

Bitquery analyzoval 2,9 mil. kupců: 74 % skončilo s méně SOL, medián kupce prodělal
13 $ a 1 % kupců si odneslo přes polovinu všech zisků.

**Co z toho plyne pro kopírování:** Kimchi a Orangie patří k malé skupině, která
vydělává. My ale vždycky kupujeme pozdě, takže jejich výsledky nikdy nezopakujeme
v plné výši. Cílem je kopírovat jen obchody, kde je pořád dost prostoru k růstu.

---

## 3. Co dělá memecoin virálním

Nic z tohoto není vědecky prokázané. Jsou to vzorce, které se opakují u úspěšných
tokenů.

| faktor | proč funguje | příklad |
|---|---|---|
| **Existující meme / příběh** | lidé ho už znají a sdílejí, token zdědí pozornost | WIF (pes s čepicí), PEPE |
| **Aktuální událost** | zprávy a sociální sítě dělají marketing zadarmo | PNUT (veverka Peanut utracená úřady, Musk o ní psal) |
| **Celebrita / politika** | obrovský dosah, ale nejvyšší riziko insiderů | TRUMP, MELANIA, LIBRA |
| **Nová „meta“** | první token nové kategorie bere většinu pozornosti | GOAT (AI chatbot Truth Terminal ho propagoval), Fartcoin (AI absurdní humor) |
| **Komunita a „kult“** | držitelé dělají marketing sami, drží i přes propady | BONK (airdrop celé Solana komunitě), SPX6900 (Murad) |
| **Absurdita a humor** | snadno se sdílí, nikdo to nebere vážně | Fartcoin („hot air rises“) |
| **Reklamní kousky** | média o tom píšou | BONK komunita dala ~700 000 $ na reklamu na Las Vegas Sphere |
| **Listing na burze** | nový přístup pro velké množství kupců | WIF na Binance (březen 2024), MEME na Upbit (prosinec 2026) |

### „Meta“ a rotace

Pozornost na trhu se přelévá mezi kategoriemi: psi → kočky → politika → AI agenti
→ celebrity zvířata → influencer tokeny (2026, např. $ANSEM). Kdo pozná novou
metu brzy, vydělá nejvíc. Druhý a třetí token stejné kategorie obvykle dopadne
výrazně hůř než první.

### Teorie „kultu“ (Murad, 2024)

Murad Mahmudov tvrdí, že dlouhodobě přežijí jen memecoiny se silnou komunitou
(„kultem“). Takové komunity dělají marketing zadarmo a drží i přes propady.
Doporučuje staré, prověřené memy místo nových tokenů. Kritici namítají, že většina
nových tokenů z této vlny nepřekonala svá maxima. Pro náš bot to je spíš kontext:
kopírujeme krátkodobé obchody, ne dlouhodobé držení.

---

## 4. Případové studie

### TRUMP – leden 2025: celebrita a insideři

- **Co se stalo:** Token spuštěn 17. 1. 2025, tři dny před inaugurací. Za pár hodin
  vyletěl ze ~7 $ na ~75 $, kapitalizace oběhu se dostala až kolem 13–15 mld. $.
  Po inauguraci spadl o ~60 %, do tří měsíců o 90 %. V červnu 2026 byl ~98 % pod maximem.
- **Proč vyletěl:** Úřadující prezident, žádné varování předem, obrovský mediální dosah.
- **Kdo vydělal:** Hrstka velmi rychlých kupců v prvních minutách. Asi 80 % zásoby
  měli insideři s postupným odemykáním. Chainalysis odhaduje ztráty investorů na více než 2 mld. $.
- **Lekce pro bota:** U celebrity tokenů kupuj jen v prvních minutách a rychle vyber
  zisk. Pozdní nákup je skoro jistá ztráta. Kimchiho údajný zisk 40–50 mil. $
  na TRUMPovi nikdy nebyl veřejně doložen.

### LIBRA a MELANIA – únor 2025: řízený rug pull

- **Co se stalo:** Argentinský prezident Milei sdílel token LIBRA. Kapitalizace
  vystřelila na ~4,5 mld. $ a pak spadla o 94 %. Bubblemaps zjistil, že 8 insider
  peněženek vybralo ~107 mil. $. Vybírat začaly 3 hodiny po spuštění.
- **Klíčový detail:** Hayden Davis, který token „zprostředkoval“, přiznal, že jeho
  tým snipoval LIBRA i MELANIA hned při spuštění. Mezi snipery obou tokenů byla
  společná adresa.
- **Lekce pro bota:** Když v prvních sekundách nakoupí pár propojených peněženek
  velkou část zásoby, je to varování. Politický token s neznámým týmem je extrémní riziko.

### PNUT – listopad 2024: aktuální událost

- **Co se stalo:** Úřady v New Yorku utratily veverku Peanut. Příběh se stal virálním
  a psaly o něm celebrity včetně Elona Muska. Token během pár dní patřil k největším
  memecoinům roku.
- **Proč vyletěl:** Emoce, politický rozměr a obrovský dosah. Token vznikl rychle
  po události.
- **Lekce pro bota:** Rychlost rozhoduje. První token k virální události bere většinu
  pozornosti. Traderi jako Orangie (podle vlastních slov používá FOMO a AI nástroje
  na průzkum) loví přesně takové chvíle.

### GOAT a Fartcoin – podzim 2024: nová AI meta

- **Co se stalo:** AI chatbot Truth Terminal začal propagovat token GOAT, který
  vyrostl na ~1,3 mld. $. Spustil vlnu „AI memecoinů“. Fartcoin na ni navázal
  absurdním humorem a krátce se dostal ke ~2 mld. $, pak spadl o 82 %.
- **Lekce pro bota:** První token nové kategorie vydělá nejvíc. Když velcí traderi
  začnou houfně kupovat jeden typ tokenů, je to signál nové mety.

### WIF a BONK – 2023: komunita a burzy

- **BONK:** Airdrop celé Solana komunitě v prosinci 2022 po krachu FTX. Lidé token
  dostali zdarma a stali se z nich propagátoři.
- **WIF:** Jednoduchý obrázek psa s čepicí. Komunita z něj udělala marketing
  a token se dostal na Binance.
- **Lekce pro bota:** Tyhle tokeny rostly měsíce, ne minuty. Náš bot kopíruje rychlé
  obchody, takže takovou příležitost neodliší. Velký trader ale může takový token
  držet dlouho a my s ním.

### Influencer tokeny a KOLové – 2025–2026

- ZachXBT odhalil 16 influencer účtů, které koordinovaly pump-and-dump na své followery.
- Arkham zjistil, že tipy influencerů s více než 200 000 followery dopadají nejhůř.
  Čím větší dosah, tím horší výsledek.
- Jeden zdokumentovaný případ: boční peněženky influencera prodaly 4 minuty
  po jeho doporučení.
- **Lekce pro bota:** Když slavný trader koupí a hned to sdílí, sledující nakoupí
  po něm a on může prodat do jejich nákupu. Pozor hlavně na tokeny, které trader
  sám veřejně propaguje.

---

## 5. Jak profíci hledají memecoiny

### Nástroje

| nástroj | k čemu |
|---|---|
| **GMGN**, **Axiom**, **Photon**, **BullX** | trading terminály: nové tokeny, holdeři, snipeři, bundly, rychlý nákup |
| **DEX Screener**, **Birdeye** | grafy, objem, trendující tokeny |
| **Kolscan**, **GMGN smart money** | sledování peněženek top traderů a KOLů (Kolscan v roce 2025 koupila firma pump.fun) |
| **Bubblemaps** | vizualizace propojených peněženek (insiderské clustery) |
| **RugCheck** | rychlá bezpečnostní kontrola tokenu |
| **X (Twitter)**, **FOMO app**, Telegram skupiny | příběh, nálada, co se právě šíří |

### Typický postup profíka

1. **Najdi příběh:** sleduj X, zprávy a trendy. Hledej to, o čem se mluví teď.
2. **Najdi token:** hledej podle jména a hlavně podle data vzniku. Existuje-li
   víc kopií, obvykle vyhrává první nebo ten s největším objemem.
3. **Rychlá bezpečnostní kontrola** (kapitola 6).
4. **Kdo kupuje:** chytré peněženky a známí traderi = dobrý signál. Insideři
   a bundly = špatný signál.
5. **Vstup malou částkou** a výstup po částech (kapitola 7).

---

## 6. Bezpečnostní checklist tokenu

| kontrola | dobré | varování | okamžitě odmítnout |
|---|---|---|---|
| Mint authority | zrušená | – | aktivní (tvůrce může dotisknout libovolně tokenů) |
| Freeze authority | zrušená | – | aktivní (tvůrce může zmrazit tvůj účet = honeypot) |
| Likvidita (LP) | spálená | uzamčená | drží ji tvůrce |
| Top 10 holderů (bez poolu) | < 25 % | > 50 % | jedna peněženka drží většinu |
| Tvůrce (dev) | drží málo nebo nic | prodává | předchozí rug pully |
| Snipeři / bundly | nízký podíl | vysoký podíl | propojené peněženky s velkou částí zásoby |
| Holdeři | stejně staré peněženky z různých zdrojů | – | spousta nových peněženek financovaných z jedné adresy |

Pozor: zrušené authority nestačí. V jednom vzorku 10 trendujících tokenů s oběma
authority zrušenými spadly 4 během 24 hodin o 57–91 %.

---

## 7. Řízení pozice a výstupy

- **Velikost pozice:** 1–2 % kapitálu na jeden memecoin. Jen peníze, které jsi
  ochotný ztratit celé.
- **Výstup po částech** (příklad jednoho průvodce):
  - +100 % → prodej 25 % (tím je vklad skoro venku)
  - +500 % → prodej dalších 50 %
  - +1000 % → prodej 75 % zbytku
  - malý zbytek nech běžet („moonbag“)
- **Nezkoušej trefit vrchol.** Prodávej po částech.
- **Nevracej zisky trhu.** Častá chyba: token udělá 10×, nikdo neprodá a za týden je na nule.

---

## 8. Filtry pro bota

Rozhodnutí, jestli kopírovat všechno, nebo filtrovat, závisí na tom, kolik obchodů
traderi denně dělají. Data z Kolscanu a GMGN nešlo stáhnout, proto bot umí
statistiku spočítat sám:

```bash
python -m copytrader stats --days 7
```

Vypíše nákupy a prodeje za den, medián velikosti nákupu, počty nákupů nad 0,5 / 1 / 2 / 5 / 10 SOL
a medián doby držení.

### Rozhodovací pravidlo

Příklad: kapitál 1 SOL, 0,05 SOL na obchod = max. ~20 současných pozic.

| nákupů za den (všichni traderi dohromady) | co dělat |
|---|---|
| **do ~10** | kopírovat všechno nad `min_trader_buy_sol` (už v botu) |
| **10–50** | zvednout `min_trader_buy_sol` tak, aby zbylo ~10 denně (podle výstupu `stats`) |
| **nad 50** | zvednout práh a přidat další filtry z tabulky níže |

### Filtry seřazené podle užitečnosti

| # | filtr | proč | v botu |
|---|---|---|---|
| 1 | **velikost nákupu tradera** | velký nákup = přesvědčení, malé jsou testy | ✅ `min_trader_buy_sol` |
| 2 | **zpoždění** | po 60 s je cena často jinde | ✅ `max_copy_delay_sec` |
| 3 | **dopad na cenu** | mrtvá likvidita = nedá se prodat | ✅ `max_price_impact_pct` |
| 4 | **bezpečnost tokenu** | mint/freeze authority aktivní = podvod | ❌ zatím ne |
| 5 | **potvrzení víc traderů** | 2+ sledovaní koupili stejný token do X minut = silný signál | ❌ zatím ne |
| 6 | **rychlé otočky** | když trader obvykle prodá do 2 minut, kopie nestihne zisk | ❌ zatím ne (`stats` ukazuje dobu držení) |
| 7 | **kapitalizace tokenu** | při vysoké kapitalizaci je méně prostoru k růstu | ❌ zatím ne |
| 8 | **holdeři / snipeři / bundly** | odfiltruje insider tokeny typu LIBRA | ❌ zatím ne (potřebuje další API) |

Další krok: pustit `stats` na skutečné peněženky. Podle čísel se rozhodne, které
filtry 4–7 doplnit jako první.

---

## Zdroje

**Trh a statistiky**
- [Bitquery – Solana memecoin traders lose money](https://bitquery.io/investigations/solana-memecoin-traders-lose-money)
- [KuCoin – Bitquery: 74 % zisků nejde zkopírovat](https://www.kucoin.com/news/flash/bitquery-study-reveals-74-of-pump-fun-gains-cannot-be-replicated-by-copy-traders)
- [Blofin – Pump.fun a reálné šance](https://blofin.com/en/academy/education/solana/solana-memecoins-and-pump-fun-explained)
- [Cointelegraph – většina pump.fun traderů nerealizuje zisk](https://cointelegraph.com/news/pump-fun-crypto-traders-majority-do-not-realize-profits-dune-data)
- [The Defiant – jen 3 % traderů nad 1 000 $](https://thedefiant.io/just-3-of-pump-fun-traders-have-made-over-usd1000)
- [CoinGecko – návrat pump.fun traderů](https://www.coingecko.com/research/publications/pump-fun-traders-are-making-a-comeback)
- [KuCoin – 79 % tokenů skončí po prvním dni](https://www.kucoin.com/news/flash/solana-memecoin-frenzy-leaves-79-of-tokens-stopped-after-day-one)
- [CryptoSlate – snipeři na pump.fun](https://cryptoslate.com/solana-study-finds-rapid-pump-fun-buying-persisted-as-blocks-sped-up/)
- [arXiv 2602.14860 – Predicting the success of new crypto-tokens (Pump.fun)](https://arxiv.org/abs/2602.14860)
- [Diario Bitcoin – shrnutí studie (0,63 % graduuje)](https://www.diariobitcoin.com/memecoins/estudio-revela-que-senales-anticipan-el-exito-de-los-tokens-lanzados-en-pump-fun/)
- [SBFC 2025 – kdo vydělává na pump.fun](https://sbfc.sydney.edu.au/2025/papers/SBFC2025_4G3_P154.pdf)
- [arXiv 2602.13480 – MemeTrans dataset](https://arxiv.org/html/2602.13480)
- [CoinDesk – rekordní objem PumpSwap 2026](https://www.coindesk.com/markets/2026/01/06/solana-memecoin-frenzy-sends-pumpswap-trading-volume-to-record-usd1-2-billion)
- [CoinGecko 2025 State of Memecoins Report](https://assets.coingecko.com/reports/2025/CoinGecko-2025-State-of-Memecoins-Report.pdf)
- [KuCoin – memecoin kapitalizace 2026 −48 %](https://www.kucoin.com/news/flash/memecoin-market-cap-drops-48-in-2026-as-pump-fun-hits-10m-launches)

**Případové studie**
- [Fortune – TRUMP memecoin](https://fortune.com/crypto/2025/01/18/trump-memecoin-crypto-7-billion-solana-president-inauguration/)
- [Bloomberg – TRUMP a limity demokratizace](https://www.bloomberg.com/graphics/2025-trump-token-memecoin-crypto-finance/)
- [The Block – TRUMP](https://www.theblock.co/news/ecosystems/2025-01-18-trump-launched-his-own-memecoin-what-is-going-on-335541)
- [Decrypt – první rok TRUMP](https://decrypt.co/354984/trump-meme-coins-first-year-leaves-crypto-policy-in-limbo)
- [Blockworks – LIBRA](https://blockworks.co/news/libra-memecoin-sausage-gross)
- [The Block – Davis přiznal snipování](https://theblock.co/post/341251/libra-memecoin-facilitator-hayden-davis-admits-team-sniped-token-at-launch)
- [Cointelegraph – LIBRA 107 mil. $](https://cointelegraph.com/news/milei-libra-token-scandal-107m-rug-pull)
- [Blockworks – Solana memes 2024](https://blockworks.co/news/solana-2024-memes-and-madness)
- [Cointelegraph – Fartcoin, PNUT](https://cointelegraph.com/news/fartcoin-pnut-wyac-silliest-memecoins-2024)
- [Nasdaq – 6 virálních memecoinů](https://www.nasdaq.com/articles/6-meme-coins-broke-internet-did-they-hold-their-value)
- [Bitcoin Magazine – Murad supercycle](https://bitcoinmagazine.com/culture/murads-memecoin-supercycle-bitcoin-aligned)
- [Nansen – memecoin supercycle](https://research.nansen.ai/articles/the-intricacies-of-a-potential-memecoin-supercycle)
- [Cryptorank – MEME prosinec 2026](https://cryptorank.io/news/feed/93df2-memecoin-price-binance-deposits)
- [Ave.ai – záhada Kimchiho 40 mil. $](https://x.com/AveaiGlobal/status/2117707075430318296)
- [SozAI – Orangie: 450 000 $ za 30 dní](https://sozai.app/transcript/made-450000-trading-memecoins-30-days/index.md)

**Virálnost**
- [CreateMyCoin – What makes a memecoin go viral](https://createmycoin.app/articles/what-makes-memecoin-go-viral)
- [Medium – Solana meme coins 2026](https://artiz.medium.com/the-rise-of-solana-meme-coins-in-2026-why-communities-and-culture-still-drive-crypto-01c860df4935)

**KOLové a manipulace**
- [BeInCrypto – Arkham sleduje influencery](https://beincrypto.com/arkham-tracking-crypto-influencers-meme-coins)
- [arXiv 2507.01963 – manipulace v memecoin ekosystému](https://arxiv.org/html/2507.01963v2)
- [Dextools – influencer token meta 2026](https://www.dextools.io/news/influencer-token-meta-2026-onchain-reality-creator-coins)

**Nástroje a bezpečnost**
- [CoinGecko – jak traderi hledají memecoiny](https://www.coingecko.com/learn/how-traders-find-memecoins)
- [Mobula – detekce sniperů a bundlerů](https://docs.mobula.io/almanac/detecting-snipers-bundlers)
- [Dextools – jak najít memecoiny brzy 2026](https://dev.to/dextools/how-to-find-new-memecoins-early-in-2026-anti-rug-playbook-4me6)
- [Blofin – rug pull bezpečnost](https://blofin.com/en/academy/education/solana-memecoin-rug-pull-safety/)
- [Dextools – freeze a update authority podvody](https://www.dextools.io/tutorials/freeze-authority-and-update-authority-scams)
- [Viblo – zrušená mint authority nestačí](https://viblo.asia/p/memecoin-solana-vi-sao-da-thu-hoi-mint-authority-van-chua-du-an-toan-du-lieu-that-ngay-28112026-3RL1BbNpVao)
- [Dextools – take profit strategie](https://www.dextools.io/tutorials/memecoin-trading-strategy-take-profits)
- [Trojan – řízení rizika](https://trojan.com/blog/solana-memecoin-risk-management)
