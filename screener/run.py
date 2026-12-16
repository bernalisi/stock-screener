"""Esegue lo screening notturno.

    python -m screener.run            # dati live (SEC EDGAR + nasdaq.com)
    python -m screener.run --offline tests/fixtures   # dati di prova

Scrive in results/:
  latest.csv           tutte le società valutate
  YYYY-MM-DD.csv       storico
  shortlist.md         chi passa i filtri, ordinato per OE yield
  state.json           shortlist e alert già notificati (per non ripetere le notifiche)
  notify.md            solo se c'è qualcosa di NUOVO da notificare (usato dal workflow per aprire una issue)
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from datetime import date
from pathlib import Path

import yaml

from .checks import QUALITY_CHECKS, evaluate, is_shortlisted

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "results"


def load_config() -> dict:
    return yaml.safe_load((ROOT / "config.yaml").read_text())


def load_data(offline: str | None):
    """(quotes, tickers, fondamentali annuali, funzione che dà i TTM per una lista di CIK)."""
    if offline:
        d = Path(offline)
        quotes = json.loads((d / "quotes.json").read_text())
        tickers = json.loads((d / "tickers.json").read_text())
        fund = {int(k): v for k, v in json.loads((d / "fundamentals.json").read_text()).items()}
        ttm_path = d / "ttm.json"
        ttm_all = {int(k): v for k, v in json.loads(ttm_path.read_text()).items()} if ttm_path.exists() else {}
        return quotes, tickers, fund, lambda ciks: {c: ttm_all[c] for c in ciks if c in ttm_all}
    from .market import fetch_quotes
    from .sec import SecClient, fetch_fundamentals
    from .ttm import fetch_ttm
    client = SecClient()
    fund = fetch_fundamentals(client)
    return fetch_quotes(), client.tickers(), fund, lambda ciks: fetch_ttm(client, ciks, fund)


def fmt_bn(x) -> str:
    return "" if x is None else f"{x / 1e9:,.1f}"


def fmt_pct(x) -> str:
    if x is None or (isinstance(x, float) and math.isinf(x)):
        return ""
    return f"{x:.1%}"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", help="cartella con quotes.json, tickers.json, fundamentals.json")
    ap.add_argument("--out", default=str(RESULTS))
    args = ap.parse_args(argv)
    cfg = load_config()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    today = date.today().isoformat()

    quotes, tickers, fund, get_ttm = load_data(args.offline)
    u, th = cfg["universe"], cfg["thresholds"]
    captive = {t.upper() for t in cfg.get("captive_finance", [])}
    watch = {w["ticker"].upper() for w in cfg.get("watchlist", [])}

    # Solo azioni ordinarie: via obbligazioni quotate, preferred, depositary shares, warrant, unit, rights.
    bad = ("depositary", "notes due", " notes", "preferred", "debenture", "warrant", " unit", " right", "zones", "%")
    best: dict = {}   # una sola riga per società (CIK): la classe con capitalizzazione maggiore
    for ticker, q in quotes.items():
        name = (q.get("name") or "").lower()
        if any(b in name for b in bad):
            continue
        cik = tickers.get(ticker)
        if cik is None:
            continue
        if cik not in best or (q.get("market_cap") or 0) > (quotes[best[cik]].get("market_cap") or 0):
            best[cik] = ticker

    # Universo: chi ha bilanci US GAAP in USD su EDGAR (anche se ha sede fuori dagli USA, es. Accenture).
    universe = []
    for cik, ticker in best.items():
        q = quotes[ticker]
        mc = q.get("market_cap")
        if not mc or mc < u["min_market_cap_usd"]:
            continue
        if q.get("sector") in u["exclude_sectors"]:
            continue
        if u.get("countries") and q.get("country") not in u["countries"]:
            continue
        f = fund.get(cik)
        if not f or f.get("ocf") is None:
            continue
        f = dict(f)
        if ticker in captive:
            f["captive_finance"] = True
        universe.append((cik, ticker, q, mc, f))

    # TTM per i candidati: OE yield annuale vicino alla soglia, o titoli in watchlist.
    tcfg = cfg.get("ttm", {})
    if tcfg.get("enabled"):
        cands = [(evaluate(f, mc, th)["metrics"]["oe_yield"] or -1, cik, ticker)
                 for cik, ticker, q, mc, f in universe]
        pick = sorted(((y, c) for y, c, t in cands if y >= tcfg.get("min_annual_oe_yield", 0.03) or t in watch),
                      reverse=True)[: tcfg.get("max_companies", 500)]
        ttm = get_ttm([c for _, c in pick])
        universe = [(cik, ticker, q, mc, {**f, **ttm[cik]} if cik in ttm else f)
                    for cik, ticker, q, mc, f in universe]
        print(f"TTM: {len(ttm)} società aggiornate su {len(pick)} candidati")

    rows, shortlist = [], []
    for cik, ticker, q, mc, f in universe:
        ev = evaluate(f, mc, th)
        m, c = ev["metrics"], ev["checks"]
        row = {
            "ticker": ticker, "name": q.get("name", ""), "sector": q.get("sector", ""),
            "price": q.get("price"), "market_cap_bn": fmt_bn(mc),
            "fiscal_period": f.get("fiscal_period", ""),
            "owner_earnings_bn": fmt_bn(m["owner_earnings"]), "ev_bn": fmt_bn(m["ev"]),
            "oe_yield": fmt_pct(m["oe_yield"]),
            "net_debt_bn": fmt_bn(m["net_debt"]),
            "net_debt_to_oe": "cassa netta" if m["net_debt"] <= 0 else ("" if m["net_debt_to_oe"] is None else f"{m['net_debt_to_oe']:.2f}"),
            "interest_coverage": "" if m["interest_coverage"] in (None, float("inf")) else f"{m['interest_coverage']:.1f}",
            "gross_margin": fmt_pct(m["gross_margin"]), "roic": fmt_pct(m["roic"]),
            "share_change": fmt_pct(m["share_change"]),
            "ko_oe_yield": c["oe_yield"], "ko_financial_strength": c["financial_strength"],
            **{f"q_{k}": c[k] for k in QUALITY_CHECKS},
            "quality_score": ev["quality_score"],
            "shortlist": is_shortlisted(ev, cfg["shortlist"]["min_quality_checks"]),
            "flags": "; ".join(ev["flags"]),
            "_oe_yield": m["oe_yield"] or -1,
        }
        rows.append(row)
        if row["shortlist"]:
            shortlist.append(row)

    rows.sort(key=lambda r: r["_oe_yield"], reverse=True)
    shortlist.sort(key=lambda r: r["_oe_yield"], reverse=True)
    fields = [k for k in rows[0] if not k.startswith("_")] if rows else []
    for path in (out / "latest.csv", out / f"{today}.csv"):
        with path.open("w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
            w.writeheader()
            w.writerows(rows)

    # Alert watchlist
    alerts = []
    for item in cfg.get("watchlist", []):
        q = quotes.get(item["ticker"].upper())
        if q and q.get("price") and q["price"] <= item["buy_below"]:
            alerts.append({**item, "price": q["price"]})

    # Shortlist in markdown
    lines = [f"# Screening del {today}", "",
             f"Universo valutato: {len(rows)} società con bilanci US GAAP (cap. > ${u['min_market_cap_usd'] / 1e9:.0f} mld, esclusi {', '.join(u['exclude_sectors'])}).",
             f"In shortlist: **{len(shortlist)}** (OE yield ≥ {th['oe_yield_min']:.0%}, debito netto < {th['net_debt_to_oe_max']:.0f}x OE, ≥ {cfg['shortlist']['min_quality_checks']}/5 check di qualità).",
             f"Dati: ultimi 12 mesi (TTM) per {sum(1 for r in rows if str(r['fiscal_period']).startswith('TTM'))} società vicine alla soglia o in watchlist; anno solare per le altre.",
             "", "> Livello 1 = filtro per scartare. Prima di comprare: ponte GAAP → owner earnings sui bilanci originali, filtri di Munger, management, margine di sicurezza.", ""]
    if alerts:
        lines += ["## Alert watchlist", "", "| Ticker | Prezzo | Compra sotto | Nota |", "|---|---|---|---|"]
        lines += [f"| {a['ticker']} | ${a['price']:,.2f} | ${a['buy_below']:,} | {a.get('note', '')} |" for a in alerts]
        lines.append("")
    lines += ["## Shortlist", "", "| Ticker | Nome | OE yield | OE ($mld) | Debito netto/OE | ROIC | Margine lordo | Qualità | Segnali |",
              "|---|---|---|---|---|---|---|---|---|"]
    lines += [f"| {r['ticker']} | {r['name'][:40]} | {r['oe_yield']} | {r['owner_earnings_bn']} | {r['net_debt_to_oe'] or 'n/d'} | {r['roic']} | {r['gross_margin']} | {r['quality_score']}/5 | {r['flags']} |"
              for r in shortlist]
    (out / "shortlist.md").write_text("\n".join(lines) + "\n")

    # Notifiche solo per novità
    state_path = out / "state.json"
    state = json.loads(state_path.read_text()) if state_path.exists() else {"shortlist": [], "alerts": []}
    new_short = [r for r in shortlist if r["ticker"] not in state["shortlist"]]
    new_alerts = [a for a in alerts if a["ticker"] not in state["alerts"]]
    notify = out / "notify.md"
    if new_short or new_alerts:
        body = [f"Screening del {today}.", ""]
        if new_alerts:
            body += ["**Entrati in zona d'acquisto:**"] + [f"- {a['ticker']}: ${a['price']:,.2f} (sotto ${a['buy_below']:,}) — {a.get('note', '')}" for a in new_alerts] + [""]
        if new_short:
            body += ["**Nuovi in shortlist:**"] + [f"- {r['ticker']} — {r['name'][:40]}: OE yield {r['oe_yield']}, qualità {r['quality_score']}/5 {('— ' + r['flags']) if r['flags'] else ''}" for r in new_short] + [""]
        body.append("Dettagli: results/shortlist.md")
        notify.write_text("\n".join(body) + "\n")
    elif notify.exists():
        notify.unlink()
    state_path.write_text(json.dumps({"shortlist": sorted(r["ticker"] for r in shortlist),
                                      "alerts": sorted(a["ticker"] for a in alerts),
                                      "updated": today}, indent=2) + "\n")
    print(f"Valutate {len(rows)} società; shortlist {len(shortlist)}; alert {len(alerts)}; novità {len(new_short) + len(new_alerts)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
