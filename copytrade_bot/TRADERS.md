# Od koho se učit: memecoin traderi

> **Není to finanční rada.** Memecoiny a copy-trading můžou sebrat celý vklad. Stav k 10. 12. 2026.

**Jak číst značky:**
- **[vlastní slova]**: řekl to trader sám.
- **[třetí strana]**: článek, datový web nebo jiný uživatel.
- **[onchain]**: ověřili jsme to sami přes veřejné RPC.
- **[odvození]**: náš závěr.

Čísla, která trader hlásí sám, jsou tvrzení, ne fakt.

**Omezení výzkumu.** Webové vyhledávání se vyčerpalo hned na začátku. Většina zpravodajských webů a datových stránek z tohoto prostředí nešla otevřít. Skoro všechna ověřená fakta proto pocházejí z blockchainu. Veřejné RPC drží jen asi 1,5 dne historie ([README](README.md)), takže kontroly pokrývají hlavně 8.–10. 12. 2026. Na jednom dni a pár obchodech nejde stavět statistiku. Všechno ostatní je v sekci [Neověřené](#neověřené). Orangie je zpracovaný zvlášť v [ORANGIE.md](ORANGIE.md).

## Shrnutí

- Žádného z šesti zkoumaných traderů nedoporučujeme kopírovat naživo. **Euris a Gake** má smysl sledovat **jen v papírovém režimu** a podle vlastního měření (`status`, `trades.csv`, `replay`). Ostatní nekopírovat.
- Hlavní problém je čas. Cented a Cupsey drželi v našem vzorku sekundy až minuty ([onchain](https://solscan.io/tx/5Q28ZRX55YHDA6JhoKBwitLPPZU5FppnDGhxRQiozp4GCXGxSN43KYD8D7govbwBEshqLprGdJUCLLJHGtZaZ9MM), [onchain](https://solana-rpc.publicnode.com)). U dvou výherních obchodů Euris byli kupci, kteří přišli víc než 2 s po něm, ve většině skupin ve ztrátě. Vzorek jsou ale 2 obchody jednoho tradera (viz [Co říkají data](#co-říkají-data)).
- Slavné peněženky zahlcují cizí transakce. U Centeda je to při měřeních asi 1 300 až 6 500 podpisů za minutu. Při posledním měření (10. 12.) byly skoro všechny **úspěšné** cizí transakce, které Cented nepodepsal; 9. 12. bylo úspěšných jen 31 %, i tak ale asi 2 000 za minutu ([Solscan](https://solscan.io/account/CyaE1VxvBrahnPWkqm5VsdCvyS2QmNht2UFrKJHga54o)). Bot už stránkuje (až 8 × 100 podpisů), ale u zahlcené peněženky by stahoval každou z nich a zdržel by kopírování ostatních traderů. Proto teď zahlcenou peněženku pozná a nákupy z ní nekopíruje (`flood_max_sig_per_min`).
- Adresy z článků často vůbec neobchodují: Kimchi (Gs5F…), Ansem (GV6…) i stará adresa Cupseyho ([onchain](https://solana-rpc.publicnode.com)).
- Ze studie bot nově umí tři věci (10. 12. 2026): vidí nákupy, ke kterým terminál přidal prach jiného tokenu (dřív přehlédl i první nákupy Euris), kopíruje jen první nákup tradera v tokenu (`copy_first_buy_only`) a nekopíruje jeho rychlý návrat do tokenu, který celý prodal (`trader_reentry_block_min`). Přehled je v [Co z toho bot dělá](#co-z-toho-bot-dělá).

---

## Cented

**Peněženka.** CyaE1VxvBrahnPWkqm5VsdCvyS2QmNht2UFrKJHga54o. Solana Tracker ji označuje jako Cented [třetí strana] ([Solana Tracker](https://www.solanatracker.io/wallet/CyaE1VxvBrahnPWkqm5VsdCvyS2QmNht2UFrKJHga54o)). Toto přiřazení jsme nezávisle neověřili ([onchain kontrola](https://solscan.io/account/CyaE1VxvBrahnPWkqm5VsdCvyS2QmNht2UFrKJHga54o)).

**Obchoduje sám? Ano.** Peněženka je jediný podpisovatel a plátce poplatku svých nákupů i prodejů [onchain]. Obchoduje přes router FLASHX8DrLbgeR8FcfNV1F5krxYcYMUdBkrP1EPBtxB9, který volá pump.fun ([tx 3cETtG…](https://solscan.io/tx/3cETtGWyiCUp8LpKXuMo37KWkhdtfqhbagnJt87C2PsQc2GX9pkHLHsT5HXoWAJKHZVGY7T2btXJDkicP1PvuP4R)). Zůstatek byl 644,61 SOL ve 22:00 a 658,06 SOL ve 22:09 UTC 9. 12. [onchain] ([tx 3cETtG…](https://solscan.io/tx/3cETtGWyiCUp8LpKXuMo37KWkhdtfqhbagnJt87C2PsQc2GX9pkHLHsT5HXoWAJKHZVGY7T2btXJDkicP1PvuP4R)).

**Jde kopírovat? Ne.** Peněženku zahlcují cizí transakce a rychlost kolísá [onchain] ([Solscan](https://solscan.io/account/CyaE1VxvBrahnPWkqm5VsdCvyS2QmNht2UFrKJHga54o)):
- Měření ve studii (9. 12.): 20 000 podpisů za 183 s, tedy asi 109 za sekundu. Úspěšných bylo 6 205. Z 60 vzorků úspěšných transakcí jich 59 zaplatila cizí peněženka 5LaMVHes23NNwXJvsE4vCcysCzDnhh8qeTuw4NqfbRUM.
- Kontrola 10. 12. ve 02:34 UTC: 1 000 podpisů za 46 s (asi 22 za sekundu), z toho 999 úspěšných. Všech 15 náhodných vzorků zaplatila 5LaMVHes…. CyaE1 žádný z nich nepodepsal, jeho SOL se v nich nezměnil a parser bota v nich obchod nenašel.
- Podíl úspěšných transakcí kolísá: 9. 12. jich bylo 31 % (6 205 z 20 000, asi 2 000 za minutu), 10. 12. skoro všechny. Bot neúspěšné transakce nestahuje, takže 9. 12. by jich přeskočil asi 69 %. I samotné úspěšné cizí transakce jsou ale v obou měřeních daleko nad prahem 600 za minutu, takže peněženka zůstává zahlcená.
- `python -m copytrader inspect` (výchozí `--limit 30`) vypsal „Nalezeno 0 obchodů s tokeny.“ [onchain].
- Bot čte nové podpisy po stránkách (až `catchup_max_pages` × 100) a zpracuje je od nejstarší ([bot.py](copytrader/bot.py), `_new_signatures`). U takové peněženky by ale stahoval každou úspěšnou cizí transakci, ~22 za sekundu. To by zdrželo kopírování ostatních traderů a na RPC by to dělalo asi 1,9 mil. dotazů denně [odvození]. Od 10. 12. bot takovou peněženku označí za zahlcenou (`flood_max_sig_per_min`, výchozí 600 podpisů za minutu), její transakce nestahuje a nákupy z ní nekopíruje. Centeda tedy bot kopírovat nebude, dokud zahlcení trvá.

**Styl (pozorovaný 9. 12., asi 10 minut).** Nejdřív velký nákup, pak žebřík nákupů po 0,25 SOL během sekund, pak prodej z hlavní peněženky. Často následuje návrat do tokenu a pozdější prodej tokenů, které mezitím držely jiné peněženky [onchain] ([tx jq32B9…](https://solscan.io/tx/jq32B9EpHNg83YjMdV38dkkzZxwTKFvscBGQYW8cMHVGZVxBYNKRo5tuwgZ7dwb7qMqypT3kpazdHnpnojov1jc)).

**Obchod 1: „Gaberil“** (mint 6PJoe9o61UZJjpu6wUTCdTA1e91NwxWugCSZLL7vnncB) [onchain] ([tx 4bGb8s…](https://solscan.io/tx/4bGb8sLhaMF6oA42AyhhG8wL87zhz8evt9Y5saitr83Xtkkp5zC4cGgjARFJRnr8EwGDc5rQa4ZmJ7AfdP2zwut9)):
- 21:59:30 koupil za 5,0 SOL.
- 22:00:05–07 přidal 13 nákupů po 0,25 SOL.
- 22:00:10 poslal 13,59 mil. tokenů na 3P6etC8p… a 10,57 mil. na 5SvCHLjq….
- 22:01:35 se 24,19 mil. tokenů vrátilo. Tu transakci spolupodepsaly 3P6etC8p…, 5SvCHLjq… a dvě minuty stará peněženka 2e4rdtZN….
- 22:01:37 prodal 37,29 mil. tokenů za 8,777 SOL.
- Vložil asi 8,26 SOL, vydělal asi +0,52 SOL, držel 127 s.

**Obchod 2: jiný token se stejným jménem „Gaberil“** (7JX7dZ42uHvrdsbpv7iWyGuHbRLik1uqSXjWzWiNpump) [onchain] ([tx 5Q28ZR…](https://solscan.io/tx/5Q28ZRX55YHDA6JhoKBwitLPPZU5FppnDGhxRQiozp4GCXGxSN43KYD8D7govbwBEshqLprGdJUCLLJHGtZaZ9MM)):
- Koupil za 5,0 SOL a pak 6× po 0,25 SOL.
- Za 89 s prodal vše za 7,3355 SOL, tedy asi +0,83 SOL.

**Obchod 3: MAXX** (8e8DXn3NVWjgRsZwASp6u46ANii6BVuRLNUggvugpump) [onchain] ([tx 27bNtM…](https://solscan.io/tx/27bNtM5mMUiRw2r2mfLT8pppDpCtXFJ4EJq4woyxtENjxHSV4GJ6voEt5k9jMHZastvjDSUivJNN4v3UwQohooFs), [tx 4Uf251…](https://solscan.io/tx/4Uf251QVGEoDkWeBsu9YQbDyee9zdauHwiBUtJRM23ZCRydp2bCVpFeb16SRYrXZDBD24MV4GCm5PWd1VLmwWGtv)):
- 22:06:32 koupil za 4,0 SOL. Pool na DEX Screeneru vznikl ve 22:06:27.
- 22:06:38 poslal 28,07 mil., 20,35 mil. a 29,28 mil. tokenů na 5SvCHLjq…, Donr7v21… a 3P6etC8p….
- 22:08:21 prodal zbylých 27,04 mil. z hlavní peněženky za 9,851 SOL.
- 22:10:42 nakoupil znovu.
- 22:17:54, 22:20:55 a 22:25:20 prodal další tokeny. Část z nich mu předtím vrátily ostatní peněženky.
- Celkem vložil asi 12 SOL a z hlavní peněženky vybral asi 38,3 SOL, to vše během asi 19 minut.

**Velikost hýbe cenou.** U MAXX dostal při prvním nákupu asi 23,3 mil. tokenů za 1 SOL. O 2 s později u malých nákupů už jen asi 8,5 mil. za 1 SOL [onchain] ([tx 27bNtM…](https://solscan.io/tx/27bNtM5mMUiRw2r2mfLT8pppDpCtXFJ4EJq4woyxtENjxHSV4GJ6voEt5k9jMHZastvjDSUivJNN4v3UwQohooFs)). Ostatní kupce jsme od jeho nákupů neoddělili.

**Shluk peněženek.** Peněženky 3P6etC8p…, 5SvCHLjq… a Donr7v21… přijímají jeho tokeny sekundy po nákupu a vrací mu je těsně před prodejem [onchain] ([tx 4bGb8s…](https://solscan.io/tx/4bGb8sLhaMF6oA42AyhhG8wL87zhz8evt9Y5saitr83Xtkkp5zC4cGgjARFJRnr8EwGDc5rQa4ZmJ7AfdP2zwut9)).
- 3P6etC8p… podepsala ve svých posledních 1 000 podpisech 39 převodů a 11 vlastních swapů.
- Do CyaE1 poslala například 74,5 mil. tokenu 9sy6HK, 97,6 mil. tokenu 7rswpx a 124,2 mil. tokenu ATqFuu [onchain].
- Zůstatky těch tří peněženek byly asi 291, 309 a 173 SOL [onchain].
- Že je ovládá jeden člověk, je silné odvození ze společného podepisování, ne fakt [odvození]. Veřejně je nikdo Centedovi nepřiřadil.

**Proč to vadí kopírovači.** Prodej „100 %“ z hlavní peněženky ve 22:08:21 neznamenal, že je Cented z MAXX venku. Z peněženek ve shluku se mu vrátilo 64,95 mil. tokenů s nulovou cenou pořízení. Ty prodal o 12–17 minut později z hlavní peněženky za asi 18,6 SOL [onchain] ([tx 4Uf251…](https://solscan.io/tx/4Uf251QVGEoDkWeBsu9YQbDyee9zdauHwiBUtJRM23ZCRydp2bCVpFeb16SRYrXZDBD24MV4GCm5PWd1VLmwWGtv)). Kopírovač, který prodal hned s ním, tomu unikl. Kdo nakoupil kolem jeho druhého vstupu ve 22:10:42, tratil [odvození]. Tenhle návrat (a prodej zásoby shluku ve 22:20:55 a 22:25:20) je jediný doklad pro blok návratu tradera (`trader_reentry_block_min`). Trackery PnL to navíc zkreslují, protože vrácené tokeny mají nulovou cenu pořízení [odvození].

**Co říká sám, čísla.** Nic z jeho vlastních slov ani jeho čísel jsme neověřili, protože X nešlo načíst (viz [Neověřené](#neověřené)).

**Rizika a obvinění.**
- Ověřené: shluk peněženek drží zásobu, která přijde na trh až po jeho „výstupu“ [onchain].
- Obvinění z „cabalu“, z převodů na farmící peněženky a ze zakládání vlastních coinů existují, ale neověřili jsme je (viz [Neověřené](#neověřené)).

**Lekce.**
- Drží kratší dobu, než trvá kopie. Ber ho nanejvýš jako signál, ne jako peněženku ke kopírování.
- Jeho peněženka je zahlcená cizími transakcemi. Bot ji pozná a nákupy z ní nekopíruje.
- Prodej z hlavní peněženky neznamená, že je venku.
- Jeho žebřík nákupů po 0,25 SOL by kopírovač kopíroval opakovaně a pokaždé dráž. Bot proto kopíruje jen první nákup.
- Do 10 minut obchodoval dva různé tokeny se stejným jménem. Kopíruj podle mintu, nikdy podle jména.

---

## Cupsey

**Peněženka.** 2fg5QD1eD7rzNNCsvnhmXFm5hqNgwTTG8p7kQ6f3rx6f. Lookonchain a Solana Tracker ji přiřazují Cupseymu [třetí strana] ([Lookonchain](https://x.com/lookonchain/status/1994810002251681942), [Solana Tracker](https://www.solanatracker.io/wallet/2fg5QD1eD7rzNNCsvnhmXFm5hqNgwTTG8p7kQ6f3rx6f)). Nezávisle jsme to neověřili.

**Obchoduje sám? Ano, ale málo.** 9. 12. měla 370,73 SOL. Za 17,6 h podepsala sama 47 transakcí: 6 nákupů ve 4 tokenech a 41 prodejů. Nákupy byly 0,25–1,27 SOL, medián 0,27 SOL [onchain] ([publicnode RPC](https://solana-rpc.publicnode.com)). Ze 3 000 posledních podpisů bylo úspěšných jen 76 [onchain].

**Zahlcení.** 925 z posledních 1 000 podpisů jsou neúspěšné transakce cizích peněženek [onchain] ([RPC](https://solana-rpc.publicnode.com)). Dalších 29 úspěšných transakcí nepodepsal: 27 výplat pump.fun „DistributeFeeToHolders“ a 2 cizí nákupy. Parser bota je všechny správně ignoroval [onchain] ([RPC](https://solana-rpc.publicnode.com)). Neúspěšné transakce bot nestahuje.

**Styl (3 obchody).** Od prvního nákupu k prvnímu prodeji uběhlo 20 s, 1 s a 0 s [onchain] ([RPC](https://solana-rpc.publicnode.com)):
- 28Sddf…: vložil 0,263 SOL a během 5 s prodal ve 25 transakcích za asi 0,223 SOL (−15,2 %).
- 57Egg…: vložil 0,25 SOL a v 15 prodejích během 3 s dostal asi 0,214 SOL.
- 5Aaxj…: vložil 1,267 + 0,251 SOL a o 20 s později prodal jedním prodejem za 1,914 SOL (+26 %).

**Stará peněženka.** suqh5sHtr8HyJ7q8scBimULPkPpA557prMG47xCHQfK měla 2,195 SOL [onchain] ([RPC](https://solana-rpc.publicnode.com)):
- 15 000 podpisů za 28,2 min, všechny neúspěšné.
- Ve vzorku je podepsala cizí 2QYAjQo12423bL2ZKx9qPYNguERBvSCKJmLYK5QUWcFR.
- Sama v tom okně nic neobchodovala.

Že patřila Cupseymu, tvrdí jen třetí strany a neověřili jsme to ([StarPlatinumSOL](https://x.com/StarPlatinumSOL/status/1967994585734328681)).

**Jde kopírovat? Ne.** Bot obchod tradera přijme, když není starší než `max_copy_delay_sec`. To ale měří stáří obchodu, ne to, jak dlouho trader drží ([bot.py](copytrader/bot.py)). Bot navíc kopíruje každý dílčí prodej zvlášť. Prodeje sčítá jen tehdy, když náš nákup ještě čeká na potvrzení (`trader_remaining` v [bot.py](copytrader/bot.py)).

**Co říká sám, čísla, obvinění.** Nic jsme neověřili. Obvinění Bubblemaps, že vydělal na kopírovačích přes vedlejší peněženky, je v sekci [Neověřené](#neověřené).

**Lekce.**
- Drží 0–20 s. Bot by kupoval, zatímco on prodává.
- Rozkouskované prodeje (25 transakcí za 5 s) by u kopie 0,1 SOL sežraly poplatky.
- Peněženky se mění. Stará adresa už sama neobchoduje, takže adresy je potřeba pravidelně ověřovat.

---

## Gake

**Peněženka.** DNfuF1L62WWyW3pNakVkyGGFzVVhj4Yr52jSmdTyeBHm. PANews ji podle vyhledávače spojuje s účtem @Ga__ke [třetí strana, neověřeno] ([PANews](https://panewslab.com/en/articles/44e636fc-7462-4d75-aa94-85d1b537d089)).

**Obchoduje sám? Ano, zřídka.** Mezi 8. 12. 11:03 a 9. 12. 21:19 UTC podepsal 3 swapy. Zůstatek byl 108,76 SOL [onchain] ([RPC](https://solana-rpc.publicnode.com)).
- **Nákup „hug“:** 8. 12. v 16:29:33 UTC koupil za 10,109 SOL token 5TjMEzdd8RZhdA2UnGGkqbp9Qf47kGkjaRzMtCFyNza3 [onchain] ([tx 3KqVQny7…](https://solscan.io/tx/3KqVQny7Uxo3ZJVb3BBVZxPpwoML9RyrcVsXj7dqFYixLVwJETrDTBQ6gdKHD68AeHV1MN3nkVdYysZ4nw9rDMFS)).
  - Bylo to asi 28 minut po vzniku poolu, při FDV asi 1 198 SOL.
  - Drží všech 8 175 938 tokenů a je asi −97 % [onchain].
- **Dva prodeje „chomik“** (EngayhhahJGPZ4mqbnDQtVRnhjjf1uoEmbpevBVFJdLM):
  - 9. 12. ve 12:50:41 prodal 25 % pozice za +12,533 SOL ([tx 3LMUSn…](https://solscan.io/tx/3LMUSn6ibsT1JNp5nChJLVipmHoV2GYhXcZSZn2nNQJtGBUWLSgkAMk4QfaYtMWP8NYgzwt3b3KFm95APwiwKz44)).
  - Ve 13:42:11 prodal 15 % zbytku za +6,812 SOL [onchain] ([tx 4Bqtjj…](https://solscan.io/tx/4BqtjjrZYnkdppgRc3U5v1LFvnU1tiEfwT8CZozkxEejQY82R6259B16vZozmLnxfu6hoz6moz7kZpQkd6WxJxyV)).

**Styl.** Prodává po částech a staré tokeny drží dlouho. Pool chomiku vznikl 27. 5. 2025 ([DEX Screener API](https://api.dexscreener.com/latest/dex/tokens/EngayhhahJGPZ4mqbnDQtVRnhjjf1uoEmbpevBVFJdLM)). Jeho 22,97 mil. tokenů je asi 2,58 % nabídky. Prodej za 12,5 SOL byl asi 4,7 % SOL strany poolu [onchain]. Kdy chomik koupil, nevíme, nákup je mimo okno RPC. Na ztrátovém „hug“ nemá žádný stop-loss [onchain].

**Šum v peněžence.**
- Z asi 172 cizích transakcí je asi 164 výplat pump.fun „holder rewards“ a asi 8 jiných příchozích převodů [onchain] ([RPC](https://solana-rpc.publicnode.com)). Parser bota výplaty ignoruje a bot čte všechny nové podpisy, takže sledování to nevadí. Na zahlcení je to málo (asi 172 za 1,5 dne).
- `inspect` s výchozím `--limit 30` ukáže 0 obchodů, s `--limit 200` ukáže 3 [onchain]. U takové peněženky proto `inspect` spouštěj s vyšším `--limit`. Totéž platí pro `add-trader`, který se dívá jen na 20 posledních transakcí a může hlásit, že peněženka sama neobchoduje.
- Peněženka má asi 39,9 tis. token účtů, z toho 38,1 tis. nenulových [onchain] ([RPC](https://api.mainnet-beta.solana.com)). Nejspíš jde o airdropy [odvození].

**Údajná vedlejší peněženka.** EwTNPYTuwxMzrvL19nzBsSLXdAoEmVBKkisN87csKgtt má 6,08 SOL a v okně RPC žádnou aktivitu [onchain]. Že patří Gakeovi, není doložené ([OKX](https://web3.okx.com/portfolio/EwTNPYTuwxMzrvL19nzBsSLXdAoEmVBKkisN87csKgtt)).

**Jde kopírovat? Jen papírově.** Drží déle, takže zpoždění kopie u něj tolik nevadí [odvození]. Jeho jediný pozorovaný nákup ale odporuje popisu „nekupuje při startu“ a skončil asi −97 % [onchain]. Obchoduje zřídka, takže papír potřebuje týdny, než ukáže něco víc než šum. Třetí strana výslovně varuje před přímým kopírováním jeho peněženky (viz [Neověřené](#neověřené)).

**Co říká sám, čísla, obvinění.** Nic jsme neověřili. Statistiky z webů ($2,48M, 42 %, 75 %, 84 %, záporné PnL na kolexplorer) si odporují a jsou v sekci [Neověřené](#neověřené). Ověřené obvinění proti němu jsme nenašli.

**Lekce.**
- I velký „přesvědčený“ nákup může skončit −97 %. Gake stop nepoužívá, náš bot by prodal při −60 % (`stop_loss_pct`). Stop-loss bota proto nevypínej.
- Jeho prodeje jsou velké vůči poolu. Až začne prodávat, cena půjde dolů dřív, než prodá kopie. Plný prodej kopie hned při jeho prvním prodeji stojí za test v papírovém režimu.
- Prodává po částech. Bot každý jeho dílčí prodej kopíruje zvlášť a u malé pozice platí poplatek za každý.

---

## Ansem

**Peněženka GV6UUmNxz2RpKxmNAPadYKb7uQpszwqQAu3qLJxVdC52.** Zprávy ji podle trackerů spojují s Ansemem [třetí strana, neověřeno] ([Cryptotimes](https://www.cryptotimes.io/2026/11/24/ansem-wallet-dumps-70m-ansem-tokens-as-price-crashes-60-hack-or-not/)).
- 9. 12. měla 309,89 SOL [onchain] ([RPC](https://solana-rpc.publicnode.com)).
- Žádnou z 60 transakcí od 8. 12. 12:07 UTC nepodepsala sama [onchain].
- Dostala poplatky tvůrce z pump.fun [onchain]:
  - 182,245 SOL za $ANSEM (9cRCn9rGT8V2imeM2BaKs13yhMEais3ruM3rPvTGpump, metadata „The Black Bull“),
  - 51,008 SOL za NORMIE,
  - 69,301 SOL za MENSA.
- $ANSEM drží jen 4 733 kusů [onchain].
- Obchoduje sama? V okně ne. Ke kopírování je k ničemu.

**Peněženka AVAZvHLR2PcWpDf8BXY4rVxNHYRBytycHkcB5z5QNXYm.** Trackery ji označují „Ansem“. Podle zpráv to Ansem popřel. Obojí je neověřené ([OurCryptoTalk](https://ourcryptotalk.com/news/ansem-wallet-denial-ansem-token-frenzy)).
- Obchoduje sama [onchain] ([RPC](https://solana-rpc.publicnode.com)).
- 8. 12. ve 23:25:29–23:25:53 UTC prodala celých pět pozic za +0,06 až +0,14 SOL.
- Ve 23:26:42 koupila za 0,503 SOL.
- Zůstatek 0,0149 SOL.
- Velikosti neodpovídají Ansemovým známým pozicím [odvození]. Nekopírovat.

**Styl, co říká sám, čísla, obvinění.** Nic jsme neověřili. Výroky o držení coinů, filtru „starší než 6 měsíců“, obvinění od ZachXBT a spor o „hack“ z 24. 11. jsou v sekci [Neověřené](#neověřené).

**Lekce.**
- Neexistuje ověřená adresa, která by obchodovala. Kopírovat není koho.
- Kdo dostává poplatky tvůrce z tokenu, má na něm zájem. Takový token je reklama, ne obchod [odvození z onchain].
- Obecně platí: horký klíč bota drž jen s pracovním vkladem a zisky vybírej jinam.

---

## Euris

**Peněženka.** DfMxre4cKmvogbLrPigxmibVTTQDuzjdXojWzjCXXhzj. V [README](README.md) je vedená jako „euris“ z kolscan.io. Nezávisle jsme to neověřili. V `config.yaml` je zapnutá.

**Obchoduje sám? Ano.** Měla 238,21 SOL. V okně 8. 12. 21:02 až 9. 12. 21:38 UTC sama podepsala 18 úspěšných swapů a 1 neúspěšný [onchain] ([RPC](https://solana-rpc.publicnode.com)).

**Styl.**
- 15 nákupů ve 4 tokenech a 3 úplné prodeje [onchain] ([RPC](https://solana-rpc.publicnode.com)).
- První nákupy byly 1,512, 1,516 a 3,013 SOL (bez poplatku transakce). Pak dokupoval po 0,25 SOL (s poplatky terminálu 0,262, se síťovým poplatkem 0,263) a jednou za 1,012 SOL [onchain].
- Dokupoval za 1,08× až 6,03× cenu prvního nákupu. To je pyramidování do růstu, ne průměrování dolů [onchain].
- Každý výstup byl jeden prodej 100 % pozice [onchain].
- Držel 332 s, 793 s a 119 s, medián 5,5 min [onchain].
- Nákup za 5,01 SOL tokenu 52a6B3qp…pump byl dokup ke starší pozici asi 22,39 mil. tokenů. Asi 24,30 mil. tokenů držel ještě ve 22:50 UTC 9. 12. [onchain].
- Obchodoval ve 21:02, 00:09–00:28 a 21:36–21:38 UTC. Na pravidlo podle denní doby je to moc malý vzorek [onchain].

**Čísla (onchain, jeden den).** Uzavřené obchody včetně jeho poplatků [onchain] ([RPC](https://solana-rpc.publicnode.com)):
- DPGQ: −0,894 SOL (−34,9 %)
- Hqwd: −0,640 SOL (−20,7 %)
- B2Bw: +0,383 SOL (+9,5 %)
- Celkem: −1,151 SOL

Jen od prvního nákupu k prodeji to bylo −27,4 %, +31,5 % a +24,4 %. Dokupy dva dobré vstupy zhoršily [onchain]. Jeden den o jeho dlouhodobé výhodě nic neříká.

**Náklady.** Ke každému nákupu přes jeho terminál posílá 1 % na AVUCZyuT…, k tomu tip 0,012 SOL (6 střídajících se adres) a poplatek 0,001005 SOL. U dokupu 0,25 SOL to dělá asi 6,2 % [onchain] ([RPC](https://solana-rpc.publicnode.com)).

**Chyba v botovi (opraveno 10. 12.).** Parser přehlédl 3 z 15 nákupů, mezi nimi i první nákup DPGQ za 1,512 SOL ([tx 5PNjDefs…](https://solscan.io/tx/5PNjDefsXHX1R1H4SMxY5fg8E6YPf2E9iNm6UcrjVs65daKn6g4SbGEyRa6MpcEAGGd9U9LDDVyMS7Utnb2dmZyL), 9. 12. 00:09:23 UTC) [onchain].
- Ta transakce mu vedle 11 369 421,9 DPGQ přidala i 1 surovou jednotku tokenu Xs8S1uUs1zvS2p7iwtsG3b6fkhpvmwz4GYU3gWAmWHZ (xStock, 8 desetinných míst; zůstatek 1 → 2).
- `parse_swap` pak viděl dva tokeny a vracel None ([parser.py](copytrader/parser.py)).
- Příkaz `risk` kvůli tomu ukazoval úspěšnost 67 % (2 výhry, 1 ztráta). Se všemi nákupy je to 1 ze 3 [onchain].
- Oprava: když se v transakci pohne víc tokenů, změny do 1 000 surových jednotek (`DUST_RAW_MAX`) se nepočítají. Transakce je v testech (`tests/fixtures/euris_5PNj.json`). Opravené jsou i `stats`, `risk` a `replay`. Dokud RPC historii drží, stojí za to je pro Euris spustit znovu.

**Kdo kupuje a prodává kolem něj.**
- V první minutě po jeho prvním nákupu nakoupili jiní za 9,25 SOL (22 nákupů), 27,18 SOL (29) a 47,85 SOL (66) [onchain] (lokální měření euris_crowd2.txt, není v repu).
- Čtyři peněženky (5aSxybnZ…, 7Dv2Lpxm…, HZXdwRRw…, yMBRVpuV…) prodaly ve všech třech tokenech 100 % ve stejné sekundě jako on nebo 1–5 s před ním. U B2Bw prodaly všechny čtyři ve slotu 479550738, 13 slotů před ním [onchain] (lokální měření presell.txt).
- Kdo je ovládá, nevíme.
- Dvě peněženky (3mEdRSHz…, HcRg1KC9…) nakupovaly malé částky 0–25 s po něm. Že ho kopírují, je odvození [onchain].

**Jde kopírovat? Jen papírově.**
- Bot dřív kopíroval první nákup alespoň `min_trader_buy_sol` (0,5 SOL), **který uviděl**. Když první nákup přehlédl (parser, zpoždění, přirážka), koupil pozdější dokup za vyšší cenu. Teď kopíruje jen první nákup (`copy_first_buy_only`). Jeho dokupy po 0,25 SOL by navíc neprošly ani přes `min_trader_buy_sol`.
- Repo samo doporučuje scalpery vyřadit ([BUSINESS_REVIEW.md](BUSINESS_REVIEW.md)). Euris drží minuty, takže kopie s pollingem a zpožděním může přijít o většinu jeho výsledku (viz [Co říkají data](#co-říkají-data)).
- Než ho pustíš naživo, spusť `python -m copytrader replay` s Helius RPC a nech papír běžet týdny ([README](README.md)).

**Co říká sám, obvinění.** Žádná jeho vlastní slova jsme nenašli. Tvrzení o PnL a o „15+ peněženkách, které ho kopírují“ jsou v sekci [Neověřené](#neověřené).

**Lekce.**
- Kupci, kteří přišli víc než 2 s po něm, byli na jeho dvou výhrách ve většině skupin ve ztrátě (viz [Co říkají data](#co-říkají-data)).
- Dokupy do růstu byly nejhorší část jeho obchodů.
- Jeho prodej přichází po vlně prodejů jiných.

---

## Kimchi

**Peněženka.** Gs5FHwYLrDBmCmiv5VhBLCvyiBmBYfcPedZDqR88GYeX. Jediný zdroj je článek BTCC, jehož adresu repo nemá (`config.yaml`, git historie). Kimchiho skutečná peněženka není známá.

**Obchoduje sama? Ne.** Výsledky kontroly [onchain] ([RPC](https://solana-rpc.publicnode.com)):
- Zůstatek 667,80 SOL, běžný systémový účet.
- 1 000 podpisů za asi 10 h, tedy asi 100 za hodinu.
- Ani jednu ze 30 transakcí ve vzorku nepodepsala a její zůstatek se v nich nezměnil.
- `inspect` našel 0 obchodů.

Peněženka dostává poplatky tvůrce přes „ClaimFees“, například +914 891 lamportů 9. 12. ve 21:17 UTC [onchain]. Sbírá je od 21. 10. 2026 [onchain]. Má asi 700 token účtů, mezi nimi 23,567 wSOL a stovky nevyžádaných pump tokenů [onchain] ([mainnet-beta RPC](https://api.mainnet-beta.solana.com)).

V transakcích FOMO je přiložená jako vedlejší účet. Podepisuje je server FOMO FHpcNSe6tb2n15bAdq4BkeYWGyZKFD7yLYrH92ng7wCT nebo jiné peněženky [onchain] ([README](README.md)).

**Lekce.**
- Nechat vypnuté.
- Skutečnou peněženku musí najít člověk: přes captchu na fomowalletfinder.com, nebo z Kimchiho vlastního postu. Pak ji ověřit příkazem `inspect` ([README](README.md)).

---

## Další peněženky nalezené na chainu

Hledali jsme peněženky, které nakupovaly dřív než Euris ve stejných tokenech. Ze 82 kandidátů žádná nevypadá na pomalého a ziskového tradera [onchain] ([RPC](https://solana-rpc.publicnode.com)):

| Peněženka | Co jsme zjistili |
|---|---|
| BLM6RKXgwLX6qKsseewuQLbCZ3fji8rLcamtNUyyFMk9 | 89 nákupů (87 z nich 9. 12.) ve 29 tokenech, medián 0,35 SOL, medián držení 0 min. 33 uzavřených obchodů, úspěšnost 27 %, očekávaný výsledek −10,8 % na obchod. |
| 5aSxybnZWyzGJHmJPcYWtQNwMUDN8ukHuGyyPEKixqTW | 114 nákupů ve 32 tokenech, medián 1,16 SOL, držení 2 min. Úspěšnost 12 %, očekávaný výsledek −24,8 % na obchod. |
| HZXdwRRw27kfpYtTqc7bMfrRgK3LSUaiKDFtqoEihik8 | 15 000 podpisů za asi 2,5 min, úspěšný jen 1, chyba 0x3 programu BevFQ2LK…. Bot, který posílá neúspěšné transakce. |

Peněženky 5aSx…, HZXd…, 7Dv2Lpxm… a yMBRVpuV… nakupují ve stejné sekundě s podobnou velikostí a spolu i prodávají [onchain]. Jestli je ovládá jeden člověk, plyne jen z načasování [odvození]. Žádnou nekopírovat.

---

## Co říkají data

**Zpoždění u Euris.** Tabulka ukazuje medián výsledku jiných kupců podle toho, jak dlouho po Eurisově prvním nákupu koupili. Je to hrubý výsledek bez našich poplatků. Předpokládá prodej za Eurisovu cenu, takže je optimistický [onchain] (lokální měření latency_euris.json, není v repu). Uvádíme všechny skupiny i s počtem kupců (n):

| Zpoždění | B2Bw (Euris +24 %) | Hqwd (Euris +32 %) |
|---|---|---|
| 0–2 s | +7,4 % (n=6) | +1 484 % (n=1, chyba parsování, nepočítat) |
| 2–5 s | −13,6 % (n=12) | −8,8 % (n=4) |
| 5–15 s | −18,1 % (n=5) | +10,8 % (n=1) |
| 15–30 s | −27,4 % (n=38) | −3,0 % (n=7) |
| 30–60 s | −22,0 % (n=18) | −30,8 % (n=10) |
| 60–120 s | – | −64,0 % (n=53) |
| 120–300 s | – | −67,6 % (n=17) |

Výsledek se zpožděním neklesá rovnoměrně a skupiny jsou malé. Jsou to 2 obchody jednoho tradera za jeden den. Data naznačují, že rychlého tradera kopie s pollingem nestíhá. Pevný práh (třeba „drží aspoň 15 min“) z nich odvodit nejde.

**Přirážka k ceně tradera.** Medián přirážky rychle rostl [onchain] (latency_euris.json):
- B2Bw: +15,8 % do 2 s, +44 % za 2–5 s, +71 % za 15–30 s.
- Hqwd: +44 % za 2–5 s, +36 % za 15–30 s a +266 % za 60–120 s.

Limit bota `max_entry_premium_pct` je 30 %. To je zhruba tolik, kolik Euris na těch obchodech vydělal.

**Prodeje před traderem.** Před každým ze tří Eurisových prodejů prodalo v 15 s 11–13 jiných peněženek dohromady 16,6–20,5 SOL [onchain] (presell.txt). Kdo kopíruje jeho prodej, prodává až po nich. Okna jsou vybraná kolem jeho prodejů, takže část z nich může být náhoda.

**Zásoba ve shluku.** U Centeda přišla velká část prodejů až 12–17 minut po jeho „výstupu“ [onchain] ([tx 4Uf251…](https://solscan.io/tx/4Uf251QVGEoDkWeBsu9YQbDyee9zdauHwiBUtJRM23ZCRydp2bCVpFeb16SRYrXZDBD24MV4GCm5PWd1VLmwWGtv)).

**Obecné statistiky.** Čísla jako „jen ~6 % peněženek na FOMO v zisku“, „kopírovači ~3 % vs. smart money ~14 %“ nebo „74 % zisků nejde zkopírovat“ jsme ověřit nemohli. Jsou v sekci [Neověřené](#neověřené). Směr našich vlastních dat je stejný, ale vzorek je malý (1 trader, 3 tokeny, 1 den).

---

## Společné lekce

1. **Kopíruj jen ty, kdo drží déle, než trvá tvoje kopie.** Cented držel 89–127 s, Cupsey 0–20 s a Euris 2–13 min ([Solscan](https://solscan.io/tx/5Q28ZRX55YHDA6JhoKBwitLPPZU5FppnDGhxRQiozp4GCXGxSN43KYD8D7govbwBEshqLprGdJUCLLJHGtZaZ9MM), [RPC](https://solana-rpc.publicnode.com)). U Euris data naznačují, že kopie se zpožděním sekund až desítek sekund většinu jeho výsledku nedostane. Vzorek je malý. Svoje zpoždění uvidíš v `trades.csv` (`detect_delay_s`, `fill_delay_s`).
2. **Peněženka tradera je plná cizích transakcí.** Cented, Cupsey, Gake i Kimchi je mají ([RPC](https://solana-rpc.publicnode.com)). Kdo transakci podepsal, ověřuj při výběru tradera (Solscan, `inspect`). Bot podle podpisu nefiltruje a nebude: seznam podpisů (`getSignaturesForAddress`) podpisovatele neobsahuje, takže zátěž by to nesnížilo, a bot by ztratil prodeje, které za tradera podepsal někdo jiný (delegát). Plátce poplatku se navíc liší od podpisovatele: Orangieho FOMO peněženka 10. 12. sama podepisovala (index 1), poplatek ale platila AgmLJBMD… [onchain].
3. **Adresa z článku nemusí obchodovat.** Kimchi, Ansem (GV6) i stará adresa Cupseyho samy neobchodují ([RPC](https://solana-rpc.publicnode.com)). Ověř ji příkazem `inspect` (u rušné peněženky s vyšším `--limit`) a pak ji pravidelně kontroluj.
4. **Kopíruj první nákup, ne dokupy.** Dokupy Euris do růstu ztrácely. Žebřík Centeda by kopírovač platil čím dál dráž ([RPC](https://solana-rpc.publicnode.com), [tx jq32B9…](https://solscan.io/tx/jq32B9EpHNg83YjMdV38dkkzZxwTKFvscBGQYW8cMHVGZVxBYNKRo5tuwgZ7dwb7qMqypT3kpazdHnpnojov1jc)). Důkaz je slabý (3 tokeny, 1 den), pravidlo ale zmenšuje expozici. Bot ho má zapnuté (`copy_first_buy_only`).
5. **Prodej tradera není konec prodejů.** U Centeda prodával shluk peněženek po něm, u Euris jiné peněženky před ním ([tx 4Uf251…](https://solscan.io/tx/4Uf251QVGEoDkWeBsu9YQbDyee9zdauHwiBUtJRM23ZCRydp2bCVpFeb16SRYrXZDBD24MV4GCm5PWd1VLmwWGtv), presell.txt).
6. **Kopíruj podle mintu, ne podle jména.** Dva různé tokeny „Gaberil“ se obchodovaly ve stejných 10 minutách ([tx 4bGb8s…](https://solscan.io/tx/4bGb8sLhaMF6oA42AyhhG8wL87zhz8evt9Y5saitr83Xtkkp5zC4cGgjARFJRnr8EwGDc5rQa4ZmJ7AfdP2zwut9), [tx 5Q28ZR…](https://solscan.io/tx/5Q28ZRX55YHDA6JhoKBwitLPPZU5FppnDGhxRQiozp4GCXGxSN43KYD8D7govbwBEshqLprGdJUCLLJHGtZaZ9MM)).
7. **Stop-loss nech zapnutý.** I velký nákup zkušeného tradera skončil −97 %, protože trader stop nepoužívá ([tx 3KqVQny7…](https://solscan.io/tx/3KqVQny7Uxo3ZJVb3BBVZxPpwoML9RyrcVsXj7dqFYixLVwJETrDTBQ6gdKHD68AeHV1MN3nkVdYysZ4nw9rDMFS)). Bot by takovou pozici prodal při −60 % (`stop_loss_pct`).
8. **Čísla ze žebříčků nejsou tvoje čísla.** Převody mezi peněženkami zkreslují PnL ([tx 4Uf251…](https://solscan.io/tx/4Uf251QVGEoDkWeBsu9YQbDyee9zdauHwiBUtJRM23ZCRydp2bCVpFeb16SRYrXZDBD24MV4GCm5PWd1VLmwWGtv)). Euris měl ve sledovaném dni −1,15 SOL ([RPC](https://solana-rpc.publicnode.com)). Měř svoje kopie, nejdřív papírově.
9. **Obecně (bez důkazu z tohoto výzkumu):** nedokupuj ztrátu, drž v botovi jen pracovní vklad a nespoléhej na veřejné výroky traderů.

---

## Co z toho bot dělá

**Už umí** ([config.py](copytrader/config.py), [bot.py](copytrader/bot.py), [README](README.md)):
- nekoupit token, který už drží; `rebuy_cooldown_min` (240 min) po našem prodeji;
- pozastavit tradera, který 3× z 10 kopií prodá do 60 s a my proděláme (`quick_dump_sec`, `max_quick_dumps`); počítají se i tokeny, které trader poslal pryč bez prodeje;
- limit přirážky 30 %, `min_trader_buy_sol` (u USDC přepočtem přes cenu SOL), `max_copy_delay_sec`;
- rug checky, test prodejnosti, minimální likvidita;
- take-profit 2× a 50 %, stop-loss 60 %, maximální držení 72 h;
- denní limit ztráty a ztrátový limit na tradera;
- **čtení podpisů po stránkách:** nové transakce tradera čte po 100 až do `catchup_max_pages` stránek a zpracuje je od nejstarší. Když je jich po výpadku víc, ozve se a ověří zůstatek tradera;
- **převody a výměny tokenu:** když trader token, který od něj držíme, pošle jinam nebo vymění mimo SOL/USDC, bot prodá stejný podíl (`outflow`);
- **kontrola zůstatku tradera** (`trader_reconcile_min`, jen s Helius RPC): zachytí prodej v jiné peněžence nebo prodej, který proběhl, když bot neběžel;
- **websocket a úsporné dotazování** (`use_websocket`, `ws_poll_interval_sec`) a denní počet RPC dotazů (`rpc_daily_budget`);
- **hlídání provozu:** healthcheck, hlášení o zaseknutí a výpadku RPC, dohledání po výpadku, uptime ([README, Hlídání provozu](README.md#hlídání-provozu));
- **deník obchodů** `state/trades.csv` s přirážkou, skluzem a zpožděním detekce a plnění ([README, Deník obchodů](README.md#deník-obchodů-tradescsv));
- **replay historie** (`python -m copytrader replay --delays 5,15,60`): kolik z výnosu tradera by udržela kopie se zpožděním. Potřebuje Helius RPC.

**Nové ze studie (10. 12. 2026):**
1. **Oprava parseru (prach druhého tokenu).** Když se v transakci pohne víc tokenů, změny do 1 000 surových jednotek se nepočítají. Bot tak vidí i první nákupy Euris s prachem xStock. Opravené jsou i `stats`, `risk` a `replay`.
2. **Hlídání zahlcené peněženky** (`flood_max_sig_per_min`, výchozí 600 za minutu, 0 = vypnuto). Před stahováním transakcí bot spočítá, kolik podpisů za minutu peněženka dostává. Zahlcená je, když jich je víc než práh (posuzuje se od 20 nových podpisů), nebo když dvakrát za sebou nestačí `catchup_max_pages` stránek. U zahlceného tradera bot nestahuje žádnou transakci (jen posune kurzor), takže nezdrží ostatní tradery. Jeho nákupy nekopíruje. Jeho prodeje přitom nevidí: u pozic od něj ověřuje jeho zůstatek každých 30 s (jen s Helius RPC), jinak je chrání stop-loss, take-profit a `max_hold_hours`. Oznámí začátek i konec zahlcení. Zahlcení skončí, když je provoz 10 min pod polovinou prahu. Websocket kvůli zahlcené peněžence bota dál budí (nejvýš 2× za sekundu), takže při delším zahlcení tradera vypni. Orangie i Euris mají pod 1 podpis za minutu, práh se jich netýká.
3. **Jen první nákup tradera** (`copy_first_buy_only`, výchozí zapnuto, tolerance `first_buy_pre_tolerance_pct` 5 %). Když trader token už držel, nákup je dokup a bot ho nekopíruje. Týká se to i dokupu, když bot první nákup zmeškal. Tokeny vrácené ze sesterských peněženek nebo zbytek po částečném prodeji se počítají jako držené, takže ani takový nákup bot nekopíruje.
4. **Blok návratu tradera** (`trader_reentry_block_min`, výchozí 30 min, 0 = vypnuto). Když trader token celý prodal a do 30 min ho kupuje znovu, bot návrat nekopíruje. Zapisuje se i u tokenů, které bot nekopíroval, a vydrží restart. Opírá se o jediný případ (Cented, MAXX), proto jde snadno vypnout.

**Později / až budou data** (navržené, ale zatím nepostavené):
- **Víc kontextu v `trades.csv`:** stáří tokenu, market cap, bonding curve, hodina a doba držení u každé kopie. Bez těchto dat nejde vyhodnotit ostatní nápady níž. Nastavení pro jednotlivé tradery ne: při pár kopiích denně by to bylo jen přeladění.
- **Ztlumit websocket u zahlcené peněženky** a nebudit bota zprávami o neúspěšných transakcích (ušetří dotazy na RPC). Pro veřejné RPC levnější kontrola zůstatku tradera (přímý dotaz na jeho token účet).
- **Kontrola peněženky při `add-trader` a `inspect`:** nejdřív zahlcení podle rychlosti podpisů (bez stahování transakcí), pak „nikdy sama nepodepisuje“ = pasivní adresa (přidat vypnutou). Peněženka, která podepisuje, ale v okně nemá obchod, dostane jen varování. „0 obchodů“ samo o sobě pasivitu nedokazuje (zahlcená peněženka Centeda i občasný holder by tak vypadaly). `inspect` stránkovat, dokud nenajde N obchodů (Gake). Podpisovatel tady jen jako diagnostika.
- **Brána podle doby držení tradera:** nekopírovat jasné scalpery (návrh: medián držení pod 3 min z aspoň 5 obchodů). Pevných 15 min by vypnulo i Euris a data to nepodporují.
- **Stínový režim pro nové tradery:** bez nového kódu jde už teď, viz [Doporučení](#doporučení-pro-config). Chybí jen jméno instance v oznámeních, aby se papír a ostrý bot v Telegramu nepletly.
- **Nekopírovat drobné dílčí prodeje zvlášť:** sčítat je, dokud nedosáhnou rozumné částky (Orangie a Gake prodávají po částech, u malé pozice to stojí desítky procent na poplatcích).
- **Upozornění na neaktivní nebo vyměněnou peněženku:** trader sám neobchodoval třeba 72 h. U zahlceného tradera místo toho hlásit „zahlcený, obchody nevidím“.
- **Po take-profitu posunout stop na cenu nákupu,** volitelně trailing stop. Stop na zbytku je dnes jen −60 %, takže zbytek po 2× může vrátit celý zisk. Posun na cenu nákupu uzamkne zhruba +50 % ([ORANGIE.md](ORANGIE.md) doporučuje totéž). Že to zvedá očekávaný výsledek, doložené není. Zbytek po TP dnes chrání stop-loss, kopírování prodejů tradera, kontrola zůstatku i `max_hold_hours`.
- **X kontrola jen podle mintu a varování na duplicitní ticker** (dva různé „Gaberil“). Dnes se hledá „mint OR $symbol“, ale jen u tokenů s poolem (po graduaci), kde symbol zná DEX Screener. U nákupů na bonding curve se už teď hledá jen mint.

**Zamítnuté:**
- **Filtr „trader podepsal“ v parseru.** Zátěž zahlcené peněženky nesníží (podpisovatele zjistíš až stažením transakce) a ztratily by se prodeje, které za tradera podepsal delegát.
- **Delší blok opětovného nákupu po ztrátě.** Důkaz (Cented, MAXX) se týká návratu tradera a ten teď řeší `trader_reentry_block_min`. Kdo chce přísnější disciplínu, nastaví `rebuy_cooldown_min: 1440`.
- **Převod tokenů tradera jako signál prodeje do kopírovačů.** Už hotové (`outflow`, viz Už umí).
- **Detekce shluku co-traderů a sledování jejich předprodeje.** Důkaz je slabý a výběrový (3 tokeny, okna kolem prodejů Euris), skenování horkých mintů je na RPC drahé a jedna z kandidátních peněženek (HZXd…) je sama zahlcená.
- **Filtry stáří tokenu, market capu a denní doby.** Data pro ně nejsou. Vrátit se k nim, až `trades.csv` bude mít kontext a aspoň 100 uzavřených kopií.
- **Shoda více traderů.** Tytéž propojené peněženky by se počítaly jako nezávislá potvrzení a druhý trader kupuje později, tedy dráž.
- **Velikost kopie podle přesvědčení tradera.** Data spíš svědčí proti (Gake 10,1 SOL na −97 %) a u účtu ~1 SOL by to jen zvýšilo riziko.

### Doporučení pro config

- **Euris a Gake jen v papírovém režimu.** Euris je v `config.yaml` zapnutý. Dokud bot běží s `mode: paper`, je to v pořádku. Gakea přidáš příkazem `python -m copytrader add-trader gake DNfuF1L62WWyW3pNakVkyGGFzVVhj4Yr52jSmdTyeBHm`. Může hlásit, že peněženka sama neobchoduje: v posledních 20 transakcích jsou hlavně výplaty holder rewards.
- **Až bot poběží naživo,** Euris a Gake z hlavního configu vypni a nech je v druhé, papírové instanci: vlastní soubor (třeba `config.paper.yaml` s `mode: paper`, vlastním `state_dir` a `paper_start_sol` stejným jako skutečný účet) a spuštění `HEALTHCHECK_URL= python -m copytrader --config config.paper.yaml run`. Prázdné `HEALTHCHECK_URL=` je nutné: obě instance čtou stejný `.env`, a papírová by jinak pingala healthcheck živého bota a jeho pád by zakryla. Obě instance také používají stejný RPC klíč (`RPC_URL`), ale `rpc_daily_budget` počítá každá zvlášť – kvótu RPC hlídej podle součtu „RPC dotazů dnes“ z obou (`status` s každým configem), nebo dej papírové instanci vlastní klíč (`RPC_URL=… HEALTHCHECK_URL= python -m copytrader …`). Oznámení obou instancí zatím nejsou v Telegramu rozlišená.
- **Kimchi, Ansem, Cupsey a Cented nekopírovat.** Kimchi zůstává vypnutý.

---

## Neověřené

*Nic z tohoto jsme nemohli ověřit: X a zpravodajské weby nešly otevřít. Obvinění jsou jen obvinění.*

**Cented**
- Odaily/BlockBeats přes cielo: přes $10M zisku, 308 666 obchodů za 357 dní, 62,3 % úspěšnost, medián držení 7 s ([KuCoin](https://www.kucoin.com/news/flash/cented-the-7-second-trader-sparks-debate-over-meme-coin-ecosystem)). 308 666 / 357 je asi 865 obchodů denně, ne uváděných 845 ([TrenchWiki](https://trenchwiki.com/w/cented)).
- Simulace cookin.fun: kopírování s 10s zpožděním vrátilo −21,3 % ([KuCoin](https://www.kucoin.com/news/flash/cented-the-7-second-trader-sparks-debate-over-meme-coin-ecosystem)).
- Screenshot z Axiomu „$53M nakoupeno, $63M prodáno“ známe jen ze shrnutí stránky trendů X, ne z jeho postu. Proto ho nepoužíváme.
- **OBVINĚNÍ (PANews):** jeho adresa je součástí „cabalu“, který nafukuje zisk, aby přilákal kopírovače ([PANews](https://panewslab.com/en/articles/44e636fc-7462-4d75-aa94-85d1b537d089)).
- **OBVINĚNÍ (@ashxonchain):** $8,5M+ odchozích plateb a převody na stovky farmících peněženek ([X](https://x.com/ashxonchain/status/2041859197357461993)).
- **OBVINĚNÍ:** „extracted $10m+ from the trenches“ ([X](https://x.com/imperooterxbt/status/2063275846568177991)).
- Zakládá vlastní coiny, asi 1 000 tokenů ([TrenchWiki](https://trenchwiki.com/w/cented)).
- Partner Axiomu s referral odkazem ([X](https://x.com/Cented7/status/1954617256752594974)). „Greatest to find narratives“ ([X](https://x.com/Cented7/status/2076530811390644442)). Solana Tracker uvádí +$14,41M ([Solana Tracker](https://www.solanatracker.io/wallet/CyaE1VxvBrahnPWkqm5VsdCvyS2QmNht2UFrKJHga54o)).
- Stížnost „another 7 sol sell on your dometop“ ([X](https://x.com/exitliquid1ty/status/2070541703988047960)). Mechanismus, který popisuje, jsme ale onchain viděli (viz Cented).

**Cupsey**
- **OBVINĚNÍ (Bubblemaps, 9. 11. 2026):** vytáhl asi $1,7M přes vedlejší peněženky ([X](https://x.com/bubblemaps/status/2119823688673751416), [blog](https://blog.bubblemaps.io/bubblemaps-investigates-millions-of-dollars-extracted-from-followers/), [Crypto Briefing](https://cryptobriefing.com/bubblemaps-alleges-cupsey-solana-wallet-scheme/)). Údajné vazby na sériového deployera 3z4vj ([X](https://x.com/bubblemaps/status/2119823766905892990)).
- **OBVINĚNÍ (2024):** farmí kopírovače ([X](https://x.com/uhonyn/status/1870104683148403040)).
- Podle vlastních slov přišel o $500k při vykradení peněženky ([X](https://x.com/Cupseyy/status/1967955259512574345)). Lookonchain: VEIL a „profited over $606K“ ([X](https://x.com/lookonchain/status/1994810002251681942)).
- Statistiky trackerů a PANews (~910 obchodů denně, 95 000 za 30 dní) ([PANews](https://www.panewslab.com/en/articles/44e636fc-7462-4d75-aa94-85d1b537d089), [KOL Explorer](https://kolexplorer.com/kol/cupsey)).

**Gake**
- PANews: $2,48M za 3 měsíce, úspěšnost 42 %, 2 141 obchodů, kupuje nad $100k market cap ([PANews](https://panewslab.com/en/articles/44e636fc-7462-4d75-aa94-85d1b537d089), [OKX](https://www.okx.com/en-us/orbit/news/meme-whale-trading-password-high-frequency-gaming-and-covert-manipulation-with-high-profits-51457074034976)).
- uwuu (prodejce kopií): 75 % úspěšnost ([uwuu](https://uwuu.ai/trader/DNfuF1L62WWyW3pNakVkyGGFzVVhj4Yr52jSmdTyeBHm)). kolexplorer: záporné celkové PnL ([KOL Explorer](https://kolexplorer.com/)).
- **VAROVÁNÍ třetí strany:** „Never directly copy trade Gake's wallet“, protože do jeho nákupů prodávají raní držitelé ([Recapio](https://recapio.com/digest/900-day-trading-meme-coins-while-traveling-my-lazy-trading-strategy-by-fried-dev)).
- Přesun na BSC ([memecoin.wiki](https://memecoin.wiki/wiki/gake)). Vlastní slova o hledání „incentive alignment (not kols)“ ([X](https://x.com/Ga__ke/status/2100383142372925470)).

**Ansem**
- **OBVINĚNÍ (ZachXBT, 2024):** propagoval malé coiny a prodával do jimi vyvolaných skoků. Ansem to popírá ([Cointelegraph](https://cointelegraph.com/news/zachxbt-slams-crypto-influencer-over-memecoin-promotions), [TokenPost](https://www.tokenpost.com/news/people/52300)).
- **SPOR (24. 11. 2026):** prodej asi $2M včetně $ANSEM. Ansem mluví o hacku účtu Bullpen ([CoinDesk](https://www.coindesk.com/markets/2026/11/24/a-wallet-linked-to-popular-crypto-trader-ansem-sold-usd2-million-in-memecoins-as-his-namesake-token-cratered), [Decrypt](https://decrypt.co/383889/ansem-meme-coin-crashes-wallet-drain-bullpen-security-breach)). MLM tvrdí, že to hack nebyl ([X](https://x.com/mlmabc/status/2125163096754847775)).
- Studie volání: 33 ze 45 tokenů ve ztrátě ([ChainCatcher](https://www.chaincatcher.com/en/article/2146185)). NEIRO: 28 nákupů, asi −77 % ([TechFlow](https://www.techflowpost.com/en-US/article/19892)).

**Euris**
- Phineas: PnL $1,87M za měsíc a $5,39M celkem, prosinec 2024 ([X](https://x.com/Phineas_Sol/status/1873037960557293789)). Solana Tracker: +$12,15M ([Solana Tracker](https://www.solanatracker.io/wallet/DfMxre4cKmvogbLrPigxmibVTTQDuzjdXojWzjCXXhzj)). Subglow: úspěšnost asi 35 % ([Subglow](https://subglow.io/guide/best-solana-wallets-to-copy)).
- „15+ peněženek nakupuje hned po něm“ (jen shrnutí vyhledávače) ([X](https://x.com/Phineas_Sol/status/1873037960557293789)).

**Kimchi**
- Zisk $40–50M na TRUMP nikdy nebyl veřejně doložen ([Ave.ai](https://x.com/AveaiGlobal/status/2117707075430318296), [MEMECOIN_PLAYBOOK.md](MEMECOIN_PLAYBOOK.md)).
- **VYVRÁCENO:** stránka FOMO @kimchi1x nic nedokazuje. FOMO vrátí stejnou šablonu pro jakékoli jméno ([FOMO](https://fomo.family/profile/kimchi1x)).

**Obecné statistiky copy-tradingu**
- arXiv: smart money asi 14 %, kopírovači asi 3 % ([arXiv](https://arxiv.org/abs/2601.08641)).
- FOMO: v zisku jen asi 6 % z 292 531 peněženek ([Yellow](https://yellow.com/news/fomo-copy-trading-94-percent-wallet-losses)).
- Bitquery: asi 74 % velkých zisků nejde zkopírovat ([KuCoin](https://www.kucoin.com/news/flash/bitquery-study-reveals-74-of-pump-fun-gains-cannot-be-replicated-by-copy-traders)). 74 % kupců skončilo s méně SOL ([Bitquery](https://bitquery.io/investigations/solana-memecoin-traders-lose-money)).
- SBFC: mezi vítězi je 19,2 % tvůrců a 16,0 % sniperů ([SBFC](https://sbfc.sydney.edu.au/2025/papers/SBFC2025_4G3_P154.pdf)).
- Arkham: nejhůř dopadají influenceři s více než 200k sledujícími ([BeInCrypto](https://beincrypto.com/arkham-tracking-crypto-influencers-meme-coins)).
- Bankless o prodeji do sledujících na FOMO ([Bankless](https://www.bankless.com/read/the-lessons-of-fomo.md)).

---

## Zdroje

**Onchain a RPC**
- https://solana-rpc.publicnode.com
- https://api.mainnet-beta.solana.com
- https://api.dexscreener.com/latest/dex/tokens/EngayhhahJGPZ4mqbnDQtVRnhjjf1uoEmbpevBVFJdLM
- https://solscan.io/account/CyaE1VxvBrahnPWkqm5VsdCvyS2QmNht2UFrKJHga54o
- https://solscan.io/tx/3cETtGWyiCUp8LpKXuMo37KWkhdtfqhbagnJt87C2PsQc2GX9pkHLHsT5HXoWAJKHZVGY7T2btXJDkicP1PvuP4R
- https://solscan.io/tx/4bGb8sLhaMF6oA42AyhhG8wL87zhz8evt9Y5saitr83Xtkkp5zC4cGgjARFJRnr8EwGDc5rQa4ZmJ7AfdP2zwut9
- https://solscan.io/tx/5Q28ZRX55YHDA6JhoKBwitLPPZU5FppnDGhxRQiozp4GCXGxSN43KYD8D7govbwBEshqLprGdJUCLLJHGtZaZ9MM
- https://solscan.io/tx/27bNtM5mMUiRw2r2mfLT8pppDpCtXFJ4EJq4woyxtENjxHSV4GJ6voEt5k9jMHZastvjDSUivJNN4v3UwQohooFs
- https://solscan.io/tx/jq32B9EpHNg83YjMdV38dkkzZxwTKFvscBGQYW8cMHVGZVxBYNKRo5tuwgZ7dwb7qMqypT3kpazdHnpnojov1jc
- https://solscan.io/tx/4Uf251QVGEoDkWeBsu9YQbDyee9zdauHwiBUtJRM23ZCRydp2bCVpFeb16SRYrXZDBD24MV4GCm5PWd1VLmwWGtv
- https://solscan.io/tx/3KqVQny7Uxo3ZJVb3BBVZxPpwoML9RyrcVsXj7dqFYixLVwJETrDTBQ6gdKHD68AeHV1MN3nkVdYysZ4nw9rDMFS
- https://solscan.io/tx/3LMUSn6ibsT1JNp5nChJLVipmHoV2GYhXcZSZn2nNQJtGBUWLSgkAMk4QfaYtMWP8NYgzwt3b3KFm95APwiwKz44
- https://solscan.io/tx/4BqtjjrZYnkdppgRc3U5v1LFvnU1tiEfwT8CZozkxEejQY82R6259B16vZozmLnxfu6hoz6moz7kZpQkd6WxJxyV
- https://solscan.io/tx/5PNjDefsXHX1R1H4SMxY5fg8E6YPf2E9iNm6UcrjVs65daKn6g4SbGEyRa6MpcEAGGd9U9LDDVyMS7Utnb2dmZyL (uložená i v `tests/fixtures/euris_5PNj.json`)

**Lokální měření (nejsou v repu):** latency_euris.json, presell.txt, euris_crowd2.txt ze studie 9.–10. 12. 2026.

**Repo:** README.md, config.example.yaml, BUSINESS_REVIEW.md, MEMECOIN_PLAYBOOK.md, ORANGIE.md, copytrader/bot.py, copytrader/parser.py, copytrader/config.py

**Třetí strany (přiřazení peněženek, neověřené):**
- https://www.solanatracker.io/wallet/CyaE1VxvBrahnPWkqm5VsdCvyS2QmNht2UFrKJHga54o
- https://www.solanatracker.io/wallet/2fg5QD1eD7rzNNCsvnhmXFm5hqNgwTTG8p7kQ6f3rx6f
- https://www.solanatracker.io/wallet/DfMxre4cKmvogbLrPigxmibVTTQDuzjdXojWzjCXXhzj
- https://x.com/lookonchain/status/1994810002251681942
- https://x.com/StarPlatinumSOL/status/1967994585734328681
- https://panewslab.com/en/articles/44e636fc-7462-4d75-aa94-85d1b537d089
- https://web3.okx.com/portfolio/EwTNPYTuwxMzrvL19nzBsSLXdAoEmVBKkisN87csKgtt
- https://www.cryptotimes.io/2026/11/24/ansem-wallet-dumps-70m-ansem-tokens-as-price-crashes-60-hack-or-not/
- https://ourcryptotalk.com/news/ansem-wallet-denial-ansem-token-frenzy
- https://fomo.family/profile/kimchi1x

**Neověřené zdroje:**
- https://www.kucoin.com/news/flash/cented-the-7-second-trader-sparks-debate-over-meme-coin-ecosystem
- https://trenchwiki.com/w/cented
- https://x.com/ashxonchain/status/2041859197357461993
- https://x.com/imperooterxbt/status/2063275846568177991
- https://x.com/Cented7/status/1954617256752594974
- https://x.com/Cented7/status/2076530811390644442
- https://x.com/exitliquid1ty/status/2070541703988047960
- https://x.com/bubblemaps/status/2119823688673751416
- https://x.com/bubblemaps/status/2119823766905892990
- https://blog.bubblemaps.io/bubblemaps-investigates-millions-of-dollars-extracted-from-followers/
- https://cryptobriefing.com/bubblemaps-alleges-cupsey-solana-wallet-scheme/
- https://x.com/uhonyn/status/1870104683148403040
- https://x.com/Cupseyy/status/1967955259512574345
- https://www.panewslab.com/en/articles/44e636fc-7462-4d75-aa94-85d1b537d089
- https://kolexplorer.com/kol/cupsey
- https://www.okx.com/en-us/orbit/news/meme-whale-trading-password-high-frequency-gaming-and-covert-manipulation-with-high-profits-51457074034976
- https://uwuu.ai/trader/DNfuF1L62WWyW3pNakVkyGGFzVVhj4Yr52jSmdTyeBHm
- https://kolexplorer.com/
- https://recapio.com/digest/900-day-trading-meme-coins-while-traveling-my-lazy-trading-strategy-by-fried-dev
- https://memecoin.wiki/wiki/gake
- https://x.com/Ga__ke/status/2100383142372925470
- https://cointelegraph.com/news/zachxbt-slams-crypto-influencer-over-memecoin-promotions
- https://www.tokenpost.com/news/people/52300
- https://www.coindesk.com/markets/2026/11/24/a-wallet-linked-to-popular-crypto-trader-ansem-sold-usd2-million-in-memecoins-as-his-namesake-token-cratered
- https://decrypt.co/383889/ansem-meme-coin-crashes-wallet-drain-bullpen-security-breach
- https://x.com/mlmabc/status/2125163096754847775
- https://www.chaincatcher.com/en/article/2146185
- https://www.techflowpost.com/en-US/article/19892
- https://x.com/Phineas_Sol/status/1873037960557293789
- https://subglow.io/guide/best-solana-wallets-to-copy
- https://x.com/AveaiGlobal/status/2117707075430318296
- https://arxiv.org/abs/2601.08641
- https://yellow.com/news/fomo-copy-trading-94-percent-wallet-losses
- https://www.kucoin.com/news/flash/bitquery-study-reveals-74-of-pump-fun-gains-cannot-be-replicated-by-copy-traders
- https://bitquery.io/investigations/solana-memecoin-traders-lose-money
- https://sbfc.sydney.edu.au/2025/papers/SBFC2025_4G3_P154.pdf
- https://beincrypto.com/arkham-tracking-crypto-influencers-meme-coins
- https://www.bankless.com/read/the-lessons-of-fomo.md
