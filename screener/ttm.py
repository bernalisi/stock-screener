"""Flussi degli ultimi 12 mesi (TTM) dai "companyfacts" della SEC.

L'API frames dà solo anni solari interi; i 10-Q riportano i flussi di cassa
dall'inizio dell'esercizio (YTD). Quindi, per ogni voce:

    TTM = ultimo esercizio (10-K) + YTD dell'anno in corso − YTD dello stesso periodo dell'anno prima

Si usa solo per i candidati (OE yield annuale vicino alla soglia, watchlist):
una richiesta per società. Se una voce essenziale non torna alla stessa data,
la società resta sui dati annuali.
"""
from __future__ import annotations

import time
from datetime import date, timedelta

from .sec import DURATION

FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
# Senza queste voci alla stessa data il TTM non è affidabile (se nell'annuale c'erano).
CORE = ("ocf", "sbc", "da", "interest_expense", "interest_income")


def _d(s: str) -> date:
    return date.fromisoformat(s)


def _dedupe(facts: list[dict]) -> list[dict]:
    """Un fatto per periodo (start, end): il più recente depositato. Solo voci di durata da 10-K/10-Q."""
    best: dict[tuple, dict] = {}
    for f in facts:
        if not f.get("start") or f.get("form") not in ("10-K", "10-Q", "10-K/A", "10-Q/A"):
            continue
        k = (f["start"], f["end"])
        if k not in best or f.get("filed", "") > best[k].get("filed", ""):
            best[k] = f
    return list(best.values())


def ttm_value(facts: list[dict], max_age_days: int = 400) -> tuple[float, str] | None:
    """(valore TTM, data di fine) per una voce, oppure None se i pezzi non tornano."""
    facts = _dedupe(facts)
    if not facts:
        return None
    dur = lambda f: (_d(f["end"]) - _d(f["start"])).days
    annual = [f for f in facts if 350 <= dur(f) <= 380]
    if not annual:
        return None
    a = max(annual, key=lambda f: f["end"])
    a_end = _d(a["end"])
    latest_end = max(_d(f["end"]) for f in facts)
    if latest_end <= a_end:
        return float(a["val"]), a["end"]
    if (latest_end - a_end).days > max_age_days:
        return None
    # YTD corrente: parte dal giorno dopo la fine dell'esercizio, finisce all'ultima data disponibile.
    cur = [f for f in facts if _d(f["end"]) == latest_end
           and abs((_d(f["start"]) - (a_end + timedelta(days=1))).days) <= 5 and dur(f) < 350]
    if not cur:
        return None
    c = cur[0]
    target_end = latest_end - timedelta(days=365)
    prev = [f for f in facts if abs((_d(f["end"]) - target_end).days) <= 10 and abs(dur(f) - dur(c)) <= 7]
    if not prev:
        return None
    p = max(prev, key=lambda f: f.get("filed", ""))
    return float(a["val"]) + float(c["val"]) - float(p["val"]), c["end"]


def ttm_fields(us_gaap: dict, annual: dict) -> dict | None:
    """Voci TTM coerenti (stessa data di fine del flusso di cassa operativo) per una società.
    `us_gaap` = facts["us-gaap"] dei companyfacts, `annual` = fondamentali annuali già trovati.
    Ritorna {campo: valore, "fiscal_period": "TTM al ..."} oppure None."""
    def best(tags: list[str]) -> dict[str, float]:
        out: dict[str, float] = {}   # data di fine → valore (primo tag che la copre)
        for tag in tags:
            facts = us_gaap.get(tag, {}).get("units", {}).get("USD")
            if not facts:
                continue
            r = ttm_value(facts)
            if r and r[1] not in out:
                out[r[1]] = r[0]
        return out

    ocf = best(DURATION["ocf"])
    if not ocf:
        return None
    end = max(ocf)
    if end <= annual.get("_annual_end", ""):
        return None   # niente di più recente dell'annuale
    res: dict = {"ocf": ocf[end]}
    for field, tags in DURATION.items():
        if field == "ocf":
            continue
        vals = best(tags)
        if end in vals:
            res[field] = vals[end]
        elif field in CORE and annual.get(field):
            return None   # voce essenziale mancante alla stessa data: meglio restare sull'annuale
    res["fiscal_period"] = f"TTM al {end}"
    return res


def fetch_ttm(client, ciks: list[int], annual: dict[int, dict], pause: float = 0.12) -> dict[int, dict]:
    """{cik: voci TTM} per i CIK richiesti (una richiesta companyfacts ciascuno)."""
    out: dict[int, dict] = {}
    for cik in ciks:
        try:
            r = client.s.get(FACTS_URL.format(cik=cik), timeout=60)
            time.sleep(pause)
            if r.status_code == 429:
                time.sleep(5)
                r = client.s.get(FACTS_URL.format(cik=cik), timeout=60)
            if r.status_code != 200:
                continue
            us_gaap = r.json().get("facts", {}).get("us-gaap", {})
        except Exception:
            continue
        t = ttm_fields(us_gaap, annual.get(cik, {}))
        if t:
            out[cik] = t
    return out
