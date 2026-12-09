"""Rychlá kontrola tokenu proti nejčastějším „rug“ pastem (z dat mintu na chainu).

Kontroluje jen to, co jde poznat z jednoho dotazu na mint účet:
- mint authority: tvůrce může dotisknout tokeny a rozředit tě,
- freeze authority: tvůrce může zmrazit tvoje tokeny, takže je neprodáš,
- nebezpečná Token-2022 rozšíření: daň z převodu, trvalý delegát (může tokeny vzít),
  transfer hook (vlastní kód při každém převodu), nepřevoditelný token, účty zmrazené
  od začátku, pozastavitelný token.

Pump.fun a podobné launchpady obě authority hned odebírají, takže běžné memecoiny projdou.
"""
from __future__ import annotations


def mint_risks(account: dict | None) -> list[str]:
    """Vrátí seznam problémů (prázdný = v pořádku). account = výsledek getAccountInfo jsonParsed."""
    if not account:
        return ["mint účet neexistuje"]
    data = account.get("data")
    if not isinstance(data, dict) or (data.get("parsed") or {}).get("type") != "mint":
        return ["účet není SPL token mint"]
    info = data["parsed"].get("info") or {}
    risks = []
    if info.get("mintAuthority"):
        risks.append("tvůrce může dotisknout tokeny (mint authority)")
    if info.get("freezeAuthority"):
        risks.append("tvůrce může zmrazit tokeny (freeze authority)")
    for ext in info.get("extensions") or []:
        name, state = ext.get("extension"), ext.get("state") or {}
        if name == "transferFeeConfig":
            bps = max(
                int((state.get(k) or {}).get("transferFeeBasisPoints") or 0)
                for k in ("newerTransferFee", "olderTransferFee")
            )
            if bps > 0:
                risks.append(f"daň z převodu {bps / 100:g} %")
        elif name == "permanentDelegate" and state.get("delegate"):
            risks.append("trvalý delegát může tokeny komukoli vzít")
        elif name == "transferHook" and state.get("programId"):
            risks.append("transfer hook (při převodu běží cizí kód)")
        elif name == "nonTransferable":
            risks.append("token nejde převést")
        elif name == "defaultAccountState" and state.get("accountState") == "frozen":
            risks.append("nové účty jsou zmrazené")
        elif name == "pausableConfig" and state.get("authority"):
            risks.append("tvůrce může token pozastavit")
    return risks
