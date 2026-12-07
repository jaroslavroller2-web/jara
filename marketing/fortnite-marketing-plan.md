# Marketingový plán – Fortnite aim training mapa

Verze 3 · prosinec 2026 · organicky + placené boosty postů · stav: mapa ještě neexistuje, publikum 0

Vstupy: organický marketing + vlastní peníze na boosty postů (orientačně do 2 000 Kč/měsíc), 5–15 hodin týdně (mapa i marketing dohromady), jeden člověk, start od nuly, cílový trh globálně anglicky. Detaily produktu viz `FORTNITE_NAPADY.md`.

---

## 1. Shrnutí (přečteš za minutu)

**Produkt:** aim training mapa, kde se boti hýbou jako skuteční hráči – hlavně crouch spam (přikrčení a zase nahoru), strafe a skákání. Ostatní aim mapy mají statické nebo předvídatelné terče.

**Tři hlavní sázky:**
1. **Ukázat problém ve videu.** Jedno 10sekundové video „na aim mapě trefíš 30/30, proti crouch spamu 9/30" prodá mapu líp než jakýkoli popis. Krátká videa (TikTok, YouTube Shorts) jsou hlavní kanál.
2. **Stavět veřejně od prvního dne.** Bez publika nemá smysl čekat na hotovou mapu. Dev log (vývojový deník) na TikToku buduje sledující už během vývoje.
3. **Data z Fortnitu rozhodují.** Discover (doporučování map ve Fortnitu) odměňuje mapy, které hráče udrží. Proto se první 3 měsíce po spuštění optimalizuje hlavně retence a čas hraní, ne reklama.

**Priority na 90 dní:** ověřit, že crouch botů v UEFN funguje → hotová první verze mapy → 20 testerů → spuštění → první týdenní data.

**Cíl za 12 měsíců:** mapa s pravidelnými hráči (orientačně stovky hráčů denně, ověřit podle srovnatelných map na fortnite.gg), 2–5 tisíc sledujících na TikToku, první výplaty od Epicu.

**Rozpočet:** organicky + boosty postů z vlastních peněz (orientačně do 2 000 Kč/měsíc). Boostovat jen videa, která už organicky fungují – viz pravidla v §4.

---

## 2. Strategický rámec

**Kategorie:** „realistický aim trénink" – ne další aim mapa, ale jediná, kde se terč chová jako hráč.

**Cílový hráč (ICP):**
- Hráč Fortnitu, který hraje ranked / Zero Build / boxfighty a prohrává souboje, protože netrefí soupeře, který spamuje crouch.
- Věk spíš 13–24, anglicky mluvící, sleduje Fortnite tipy na TikToku a YouTube.
- Už zná aim mapy, ale cítí, že trénink na statické terče se nepřenáší do hry.

**Proč by si ji vybral:** „Trénuj na to, co tě ve hře skutečně zabíjí."

**Test velikosti problému:**
- Velikost: střední – prohraný souboj bolí, ale není to existenční problém.
- Frekvence: vysoká – crouch spam vidí hráč několikrát za každý zápas.
- Kvadrant: malý až střední problém × vysoká frekvence → dobrý pro návyk, ale snadno se odchází. **Retence (důvod se vracet) je proto nejdůležitější část produktu.**

**Tón a hlas:**
- Krátce, sebevědomě, herně. Anglicky.
- Bez slibů typu „staneš se pro hráčem za týden".
- Nikdy nezmiňovat „free V-Bucks" ani nic podobného – je to zakázané a vypadá jako scam.

**Konkurence:** existující aim mapy (např. Hero Aiming, Aim Trainer UEFN, Sentry Aim Course, bot lobby mapy). Při rychlém hledání se nenašla žádná, která by inzerovala crouch-spam boty. Před spuštěním ověřit znovu – viz §13.

---

## 3. Současný stav

| Oblast | Stav | Skóre 0–5 |
|---|---|---|
| Produkt (mapa) | Jen nápad, technická proveditelnost částečně ověřená (`guard_actions_component.Crouch()` / `StandUp()`) | 1 |
| Publikum | Žádné | 0 |
| Obsah | Žádný | 0 |
| Značka (název, thumbnail) | Neexistuje | 0 |
| Měření | Creator Portal od Epicu + fortnite.gg, zatím nenastaveno | 0 |
| Rozpočet | Boosty postů z vlastních peněz, orientačně do 2 000 Kč/měsíc | 1 |
| Tým | 1 člověk, 5–15 h týdně | 1 |
| Nástroje | Claude + marketingové skilly; UEFN a Windows PC je potřeba ověřit | 1 |

**Hlavní omezení:** čas. 5–15 hodin týdně musí pokrýt vývoj mapy i marketing. Proto plán spojuje obojí: **každá hodina vývoje má vyprodukovat i kus obsahu** (nahrávka obrazovky z UEFN = dev log video).

---

## 4. Získávání hráčů (Acquisition)

### Kanály – teď

| Kanál | Proč | Co konkrétně | Skill |
|---|---|---|---|
| **TikTok** | Největší dosah pro Fortnite obsah, algoritmus ukazuje i nováčkům bez sledujících | 3–4 videa týdně: dev log, „aim mapy lžou", výzvy | `social`, `video` |
| **YouTube Shorts** | Stejná videa znovu, téměř zadarmo | Přepostovat všechna TikTok videa | `social` |
| **Fortnite Discover** | Hlavní zdroj hráčů po spuštění | Silný název, thumbnail, popis, tagy; udržet hráče (retence) | – |
| **Reddit** | r/FortniteCreative, r/FortniteCompetitive | Příspěvek při spuštění a u velkých updatů. Nejdřív si přečíst pravidla subredditu ohledně sebepropagace | `community-marketing` |

### Kanály – později (měsíc 3+)

| Kanál | Kdy | Podmínka |
|---|---|---|
| **Mikro-streameři** (100–2 000 diváků) | Po spuštění | Bez placení: nabídnout exkluzivní první přístup, jejich jméno v mapě (např. „streamer's high score“) nebo vlastní obtížnost |
| **Discord servery** (Fortnite trénink, komunity) | Po spuštění | Jen kde to pravidla dovolují |

### Placené boosty postů (TikTok Promote / YouTube)

Pravidla:
1. **Boostovat jen vítěze.** Video musí mít organicky nadprůměrná zhlédnutí a komentáře (např. 2× víc než tvůj průměr). Boost slabého videa jsou vyhozené peníze.
2. **Malé testy.** První boost 100–200 Kč na jedno video. Teprve když přinese sledující nebo hráče, dát víc.
3. **Cíl boostu:** sledující nebo zhlédnutí profilu, ne „lajky“. Sledující jsou publikum na další videa a spuštění mapy.
4. **Kdy:** nejdřív boostovat dev log videa (buduje publikum před spuštěním), největší část rozpočtu nechat na týden spuštění mapy.
5. **Měřit:** cena za nového sledujícího (Kč ÷ noví sledující). Zapisovat každý boost do tabulky. Když je cena za sledujícího po 3 boostech pořád vysoká, přestat a dát peníze jinam.
6. **Podmínky:** TikTok Promote vyžaduje účet 18+. Cílení na nezletilé je omezené, proto cílit na 18+ hráče Fortnitu (zájmy gaming / Fortnite).

### Kanály – teď ne

| Kanál | Proč ne |
|---|---|
| Klasické reklamní kampaně (Google Ads, Meta Ads) | Malý rozpočet; boost už funkčních postů je levnější a jednodušší |
| Placené spolupráce se streamery | Rozpočet 0 Kč |
| SEO / web | Hráči hledají mapy ve Fortnitu, ne na Googlu. Jednoduchá stránka může přijít později |

### Obsahové pilíře na TikTok / Shorts

1. **„Aim mapy lžou"** – srovnání: statický terč vs. crouch-spam bot, skóre před a po. Hlavní typ videa.
2. **Dev log** – „Day 12 of building the most realistic aim map in Fortnite." Ukázka, jak bot poprvé dřepne. Lidi rádi sledují vznik věcí.
3. **Výzvy** – „Hit 20/30 on hard mode and comment your score." Podporuje komentáře, a tím dosah.
4. **Tipy** – „How to hit crouch spammers" + odkaz na mapu jako místo k tréninku.

Každé video musí mít v prvních 2 sekundách háček a na konci kód mapy (ostrov má kód ve tvaru `XXXX-XXXX-XXXX`).

---

## 5. Aktivace (první zážitek)

Cíl: hráč do **15 sekund** po načtení střílí na prvního crouch-spam bota.

- Žádná dlouhá lobby. Hráč se objeví přímo před tréninkovou zónou.
- Jasný HUD: přesnost (%), zásahy / pokusy, rekord.
- Výběr obtížnosti podlahou nebo tlačítky: Easy (pomalý crouch) → Normal → Hard → Pro (crouch + strafe + skok).
- První kolo je krátké (30 sekund), aby hráč rychle viděl výsledek a chtěl zkusit znovu.
- Thumbnail a název mapy musí slibovat přesně to, co hráč uvidí – jinak hned odejde a Discover mapu potrestá.

**Měření:** průměrný čas hraní za návštěvu, podíl hráčů, kteří dohrají první kolo (pokud to půjde měřit přes Verse nebo Creator Portal).

---

## 6. Retence (důvod se vracet)

Nejdůležitější sekce – Discover a výplaty závisí hlavně na tom, kolik času hráči na mapě stráví a jestli se vracejí.

- **Osobní rekord** uložený mezi návštěvami (perzistence ve Verse – ověřit možnosti).
- **Žebříček** – denní/týdenní.
- **Denní výzva** – jiný vzor pohybu bota každý den.
- **Ranky** – Bronze → Champion podle přesnosti na Hard/Pro.
- **Pravidelné updaty** – každé 2 týdny nový vzor pohybu nebo režim. Každý update = nové video.

---

## 7. Doporučení (Referral)

- **Sdílení skóre:** konec kola ukáže velké skóre vhodné na screenshot nebo klip.
- **Režim pro dva:** souboj „kdo trefí víc za 60 sekund" – hráči přivedou kamarády.
- **Výzvy v komentářích:** „Beat my score" videa vyzývají diváky.
- **Pozor:** neodměňovat hráče v mapě za lajky, oblíbené nebo doporučení mapy. Epic má pravidla proti umělému nafukování zapojení – před spuštěním si přečíst aktuální pravidla pro tvůrce ostrovů.

---

## 8. Příjmy (Revenue)

| Zdroj | Kdy | Poznámka |
|---|---|---|
| **Výplaty za zapojení (engagement payouts)** | Od spuštění | Hlavní příjem. Podíl z fondu podle času hráčů a dalších metrik |
| **Prodej v mapě (in-island transactions)** | Až mapa má pravidelné hráče | Jen kosmetika nebo pohodlí (barvy terčů, efekty zásahu, extra režimy). Žádné pay-to-win. Do konce 2026 dostávají tvůrci 100 % z V-Bucks, pak méně |

**Podmínky výplat:** účet tvůrce u Epicu, věk 18+, ověření identity a daňové údaje. Pokud ti ještě není 18, je potřeba to řešit přes dospělého – viz §13.

**Realistické očekávání:** většina map vydělá málo. Peníze jsou silně soustředěné u top map. Ber první rok jako investici do dovedností a publika.

---

## 9. Plán na 90 dní

Vlastník všech úkolů: ty. Claude pomáhá s kódem (Verse), scénáři videí, texty a analýzou.

### Týdny 1–2 – Odblokovat
- [ ] Rozjet UEFN na Windows PC, založit projekt. *(Acquisition: předpoklad všeho)*
- [ ] Prototyp: jeden bot, který opakovaně dělá crouch spam (`Crouch()` → `race` se `Sleep` → `StandUp()`). Ověřit rychlost, hitbox a střelbu. *(Activation)*
- [ ] Založit TikTok + YouTube účet se jménem mapy (pracovní název). *(Acquisition)*
- [ ] Natočit první dev log: „I'm building an aim map where bots crouch spam like real players." *(Acquisition)*

### Týdny 3–4 – Základ
- [ ] První verze mapy: 1 tréninková zóna, 3 obtížnosti, HUD se skóre. *(Activation)*
- [ ] Název, thumbnail, popis mapy – udělat 3 varianty a zeptat se 10 lidí. *(Acquisition)*
- [ ] 2–3 videa týdně: dev log + první „aim mapy lžou" srovnání. *(Acquisition)*

### Týdny 5–8 – Spuštění
- [ ] Uzavřený test: 10–20 hráčů (kamarádi, Discord, komentáře pod videi). Sbírat zpětnou vazbu. *(Activation)*
- [ ] Opravit hlavní problémy, přidat osobní rekord. *(Retention)*
- [ ] Publikovat mapu. Video „It's finally out" + kód mapy. Příspěvek na Redditu. *(Acquisition)*
- [ ] Napsat 10–20 mikro-streamerům: první přístup k mapě zdarma, výzva „porazíš můj rekord?“, jejich jméno na žebříčku. *(Acquisition)*

### Týdny 9–12 – Znásobit
- [ ] Každý týden zkontrolovat data (viz §13) a zapsat do tabulky. *(Retention)*
- [ ] První update: nový vzor pohybu nebo režim pro dva. *(Retention, Referral)*
- [ ] Zdvojnásobit typ videa, který měl nejvíc zhlédnutí. Ostatní typy omezit. *(Acquisition)*
- [ ] Test thumbnailu: vyměnit thumbnail a porovnat týden před a po. *(Acquisition)* – skill `ab-testing`

---

## 10. Výhled na 12 měsíců

| Čtvrtletí | Cíl | Měřítko úspěchu |
|---|---|---|
| **Q1** (měsíce 1–3) | Mapa venku, první hráči | Mapa publikovaná, 10+ videí, prvních 500 sledujících |
| **Q2** (měsíce 4–6) | Retence a pravidelné updaty | Stabilní denní hráči (cíl podle srovnatelných map na fortnite.gg), updaty každé 2 týdny |
| **Q3** (měsíce 7–9) | Růst přes streamery a výzvy | 2+ spolupráce se streamery měsíčně, první prodeje v mapě |
| **Q4** (měsíce 10–12) | Druhá mapa nebo velký update | Rozhodnout: rozšířit tuhle mapu, nebo použít publikum na další mapu |

**Kdy začít platit za propagaci:** až přijdou první výplaty od Epicu. Pak reinvestovat jejich část do mikro-streamerů nebo podpory videí, která už organicky fungují.

---

## 11. Nástroje a skilly

| Fáze | Úkol | Skill / nástroj |
|---|---|---|
| Acquisition | Scénáře a plán videí | `social`, `video` |
| Acquisition | Spuštění mapy | `launch` |
| Acquisition | Oslovení streamerů, brief, ceny | `influencer-marketing` |
| Acquisition | Boosty postů: výběr videa, cílení, vyhodnocení | `ads`, `ad-creative` |
| Acquisition | Reddit a Discord | `community-marketing` |
| Activation | Názvy, popis mapy, texty v mapě | `copywriting` |
| Retention | Co měřit a jak číst čísla | `analytics` |
| Všechno | Test thumbnailu a názvu | `ab-testing` |
| Vývoj | Mapa a Verse kód | UEFN, Unreal MCP + Claude Code (na tvém PC) |
| Videa | Nahrávání a střih | OBS (nahrávání obrazovky), CapCut (střih) |
| Data | Statistiky mapy | Creator Portal od Epicu, fortnite.gg |

---

## 12. Banka nápadů

| Nápad | Fáze | Stav |
|---|---|---|
| Dev log od prvního dne | Acquisition | **Teď** |
| Srovnávací videa „statický terč vs. crouch spam" | Acquisition | **Teď** |
| Výzvy se skóre v komentářích | Acquisition, Referral | **Teď** |
| Reddit příspěvek při spuštění | Acquisition | **Teď** |
| Mikro-streameři | Acquisition | Q1–Q2 |
| Režim pro dva hráče | Referral | Q2 |
| Žebříček a ranky | Retention | Q2 |
| Denní výzva | Retention | Q2 |
| Prodej kosmetiky v mapě | Revenue | Q3 |
| Spolupráce s jinými tvůrci map (vzájemná propagace) | Acquisition | Q3 |
| Turnaj o nejlepší skóre s malou cenou | Acquisition, Retention | Q3+ – ověřit pravidla Epicu i zákony o soutěžích |
| Vlastní web / landing page | Acquisition | Q4+ – teď nepotřeba |
| Boost nejlepších videí | Acquisition | **Teď** – jen vítězná videa, malé testy |
| Klasické reklamní kampaně | Acquisition | Vynechat – malý rozpočet |
| E-mail / newsletter | Retention | Vynechat – hráči Fortnitu e-maily nečtou |

---

## 13. Měření a otevřená rozhodnutí

### Hlavní metrika
**Minuty hraní týdně** na mapě. Promítá se do Discover i do výplat.

### Vedoucí ukazatele (sledovat každý týden)

| Fáze | Ukazatel | Kde |
|---|---|---|
| Acquisition | Zhlédnutí videí, noví sledující, kliky/hledání kódu mapy | TikTok/YouTube statistiky |
| Acquisition | Počet nových hráčů | Creator Portal |
| Activation | Průměrná délka návštěvy | Creator Portal |
| Retention | Podíl hráčů, kteří se vrátí další den / týden | Creator Portal |
| Revenue | Výplaty, prodeje v mapě | Creator Portal |

Pravidlo pro počítání: retenci počítat jen za skupiny hráčů, u kterých už sledované období skončilo.

### Otevřená rozhodnutí (blokují plán)

1. **Funguje crouch botů dost rychle a mění se hitbox?** Bez toho padá hlavní prodejní argument. Ověřit v týdnu 1–2. Záloha: terč, který jezdí nahoru a dolů.
2. **Věk 18+.** Výplaty od Epicu i boosty na TikToku vyžadují dospělého. Pokud ti 18 ještě není, kdo bude držet účet tvůrce?
3. **Máš Windows PC na UEFN?**
4. **Název mapy.** Pracovní návrhy: „Realistic Aim Trainer", „Crouch Spam Aim", „Real Player Aim". Před výběrem zkontrolovat, že ho nikdo nepoužívá.
5. **Konkurence.** Těsně před spuštěním znovu projít aim mapy na fortnite.gg a ověřit, že nikdo nepřidal crouch-spam boty.
6. **Pravidla Epicu.** Přečíst aktuální pravidla pro tvůrce ostrovů (thumbnaily, popisy, motivování k lajkům, prodej v mapě).
7. **Kolik reálně vydělávají podobné mapy?** Neznámé. Po spuštění porovnat vlastní data s výplatami.
