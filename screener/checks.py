"""Check di livello 1, presi da valuation-rules.md.

Sono filtri meccanici per SCARTARE, non per comprare: chi passa va analizzato a mano
(ponte GAAP → owner earnings, filtri di Munger, management, margine di sicurezza).
Tutti gli importi in USD.
"""
from __future__ import annotations

QUALITY_CHECKS = ["interest_coverage", "gross_margin", "roic", "shares_falling", "buybacks_gt_sbc"]


def _g(f: dict, k: str) -> float:
    v = f.get(k)
    return 0.0 if v is None else float(v)


def evaluate(f: dict, market_cap: float, t: dict) -> dict:
    """Calcola metriche e check per una società. `f` = fondamentali SEC, `t` = soglie da config."""
    tax = t["tax_rate"]
    cash = _g(f, "cash") + _g(f, "st_investments")
    gross_debt = _g(f, "debt") + _g(f, "st_debt")
    debt = gross_debt
    captive_note = None
    # Finanziaria captive (es. Cat Financial): il suo debito è coperto dai crediti verso i clienti,
    # quindi lo togliamo da debito netto ed EV (si guarda solo il business industriale).
    if f.get("captive_finance"):
        rec = _g(f, "finance_receivables")
        if rec > 0 and gross_debt > 0:
            debt = max(0.0, gross_debt - rec)
            captive_note = f"finanziaria captive: tolti ${min(rec, gross_debt) / 1e9:,.1f} mld di debito coperto da crediti"
        else:
            captive_note = "finanziaria captive: crediti non trovati, debito lordo (controlla a mano)"
    net_debt = debt - cash
    ev = market_cap + debt - cash

    # Owner earnings (proxy della regola 2): cassa operativa − SBC − capex di mantenimento (= D&A).
    oe = _g(f, "ocf") - _g(f, "sbc") - _g(f, "da")
    # Regola 1 — contare la cassa una volta sola: la cassa netta entra nell'EV, quindi togliamo i suoi interessi attivi.
    if net_debt < 0:
        oe -= _g(f, "interest_income") * (1 - tax)
    # Specchio per il debito: il debito entra nell'EV, quindi riaggiungiamo gli interessi passivi al netto delle tasse.
    if debt > 0 and gross_debt > 0:
        # Solo la quota di interessi del debito che resta nell'EV.
        oe += _g(f, "interest_expense") * (debt / gross_debt) * (1 - tax)

    m: dict = {
        "owner_earnings": oe,
        "ev": ev,
        "net_debt": net_debt,
        "oe_yield": oe / ev if ev > 0 else None,
        "net_debt_to_oe": (net_debt / oe) if oe > 0 else None,
    }

    rev, gp, op = f.get("revenue"), f.get("gross_profit"), f.get("op_income")
    if gp is None and rev and f.get("cost_of_revenue") is not None:
        gp = rev - f["cost_of_revenue"]
    ie = _g(f, "interest_expense")
    m["gross_margin"] = gp / rev if gp is not None and rev else None
    m["interest_coverage"] = (op / ie) if (op is not None and ie > 0) else (float("inf") if op and op > 0 else None)
    invested = _g(f, "equity") + debt - cash
    m["roic"] = (op * (1 - tax) / invested) if (op is not None and invested > 0) else None
    if f.get("shares") and f.get("shares_prev"):
        m["share_change"] = f["shares"] / f["shares_prev"] - 1
    else:
        m["share_change"] = None
    m["buybacks"] = _g(f, "buybacks")
    m["sbc"] = _g(f, "sbc")

    # --- Knockout ---
    c: dict[str, bool | None] = {}
    c["oe_yield"] = m["oe_yield"] is not None and m["oe_yield"] >= t["oe_yield_min"]
    c["financial_strength"] = oe > 0 and (net_debt <= 0 or net_debt / oe < t["net_debt_to_oe_max"])
    # Controllo di coerenza: interessi passivi alti ma debito (quasi) assente → debito probabilmente non trovato nei dati.
    ie_ = _g(f, "interest_expense")
    debt_suspect = ie_ > 0 and (gross_debt <= 0 or ie_ / gross_debt > 0.15)
    if debt_suspect:
        c["financial_strength"] = False
    # --- Qualità e capital allocation ---
    c["interest_coverage"] = None if m["interest_coverage"] is None else m["interest_coverage"] >= t["interest_coverage_min"]
    c["gross_margin"] = None if m["gross_margin"] is None else m["gross_margin"] >= t["gross_margin_min"]
    c["roic"] = None if m["roic"] is None else m["roic"] >= t["roic_min"]
    c["shares_falling"] = None if m["share_change"] is None else m["share_change"] < 0
    c["buybacks_gt_sbc"] = m["buybacks"] > m["sbc"] if m["sbc"] > 0 else (m["buybacks"] > 0 or None)

    # --- Segnali (non bloccanti) ---
    flags = []
    if captive_note:
        flags.append(captive_note)
    ni, gains = f.get("net_income"), f.get("investment_gains")
    if ni and gains and ni > 0 and gains / ni > t["investment_gains_flag"]:
        flags.append(f"plusvalenze su partecipazioni {gains / ni:.0%} dell'utile")
    da, capex = _g(f, "da"), _g(f, "capex")
    if da > 0 and capex / da > t["capex_to_da_flag"]:
        flags.append(f"capex {capex / da:.1f}x ammortamenti")
    if m["sbc"] and _g(f, "ocf") > 0 and m["sbc"] / _g(f, "ocf") > 0.2:
        flags.append(f"SBC {m['sbc'] / _g(f, 'ocf'):.0%} della cassa operativa")
    if debt_suspect:
        flags.append("debito non trovato o sottostimato (interessi passivi incoerenti)")
    missing = [k for k in ("ocf", "da", "op_income", "revenue") if f.get(k) is None]
    if missing:
        flags.append("dati mancanti: " + ", ".join(missing))

    quality = sum(1 for k in QUALITY_CHECKS if c[k])
    return {"metrics": m, "checks": c, "quality_score": quality, "flags": flags}


def is_shortlisted(ev: dict, min_quality: int) -> bool:
    c = ev["checks"]
    return bool(c["oe_yield"] and c["financial_strength"] and ev["quality_score"] >= min_quality)
