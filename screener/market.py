"""Prezzi e capitalizzazioni di tutti i titoli NYSE/Nasdaq/AMEX (screener pubblico di nasdaq.com)."""
from __future__ import annotations

import requests

URL = "https://api.nasdaq.com/api/screener/stocks?tableonly=true&download=true"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
}


def _num(x) -> float | None:
    if x in (None, "", "NA", "N/A"):
        return None
    try:
        return float(str(x).replace("$", "").replace(",", "").replace("%", ""))
    except ValueError:
        return None


def normalize_ticker(t: str) -> str:
    return t.strip().upper().replace("/", "-").replace(".", "-").replace("^", "-P")


def fetch_quotes(session: requests.Session | None = None) -> dict[str, dict]:
    """{ticker: {name, price, market_cap, country, sector, industry}}"""
    s = session or requests.Session()
    r = s.get(URL, headers=HEADERS, timeout=60)
    r.raise_for_status()
    rows = r.json()["data"]["rows"]
    return parse_rows(rows)


def parse_rows(rows: list[dict]) -> dict[str, dict]:
    out = {}
    for row in rows:
        t = normalize_ticker(row.get("symbol", ""))
        if not t:
            continue
        out[t] = {
            "name": row.get("name", ""),
            "price": _num(row.get("lastsale")),
            "market_cap": _num(row.get("marketCap")),
            "country": row.get("country", "") or "",
            "sector": row.get("sector", "") or "",
            "industry": row.get("industry", "") or "",
        }
    return out
