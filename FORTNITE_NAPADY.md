# Nápady – Fortnite mapa

Průběžný seznam nápadů. Zatím nic se nestaví, jen sbíráme.

## Hlavní nápad: realistický aim trénink
- Aim training mapa, kde se boti hýbou jako skuteční hráči.
- Klíčová věc: boti dělají **crouch spam** (přikrčení a zase nahoru), aby se hůř trefovali – ve hře je to hodně populární, ale žádná aim mapa to nemá.
- Inspirace: mapa „Hero Aiming“ (líbí se, ale chybí jí realistický pohyb botů).
- Mezera v trhu: při rychlém hledání se nenašla žádná aim mapa s crouch-spam boty.
- Prodejní argument: „Jediná aim mapa, kde se boti hýbou jako skuteční hráči – crouch spam, strafe, nepředvídatelný pohyb.“

## Technika
- Nástroj: UEFN (Unreal Editor for Fortnite, jen Windows) + Verse kód.
- Pomoc od AI: Unreal MCP v UEFN – Claude Code se napojí přímo do editoru.
- Zbraně: přes Item Granter / Item Spawner (aktuální sezóna většinou dostupná, mýtické a kolaborační věci nemusí).
- **Crouch botů – zjištěno: JDE to.** Verse má `guard_actions_component` s funkcemi `Crouch()` a `StandUp()` (pro NPC typu Guard).
  - `Crouch()` běží, dokud ho něco nepřeruší → v kódu ho ukončit přes `race` s `Sleep` (např. 0,3 s), pak `StandUp()`, a opakovat ve smyčce.
  - Pozor (test komunity): `StandUp()` během běžícího `Crouch()` nefungoval; samotný `Crouch()` někdy nefungoval bez předchozího `Idle()`/`RoamAround()`.
  - Ještě ověřit v UEFN: jak rychle to jde, jestli se mění hitbox, jestli bot u toho může střílet.
  - Záloha, kdyby to nefungovalo dobře: terč ve tvaru postavy, který rychle jezdí nahoru/dolů.

## Vydělávání
- Výplaty za hraní (podíl z fondu podle času hráčů na mapě).
- Prodej věcí přímo na mapě (od 1/2026; do konce 2026 100 % z V-Bucks pro tvůrce, pak méně).
- Rozhoduje propagace: TikTok, YouTube, streameři.

## Náklady
- UEFN a Unreal MCP: zdarma.
- Claude: Pro cca 20 $/měs, Max cca 100–200 $/měs.
- Potřeba: počítač s Windows, Fortnite účet, 18+ a ověřený účet pro výplaty.

## Ostatní
