"""Stampa i tag XBRL relativi al debito per alcune società (diagnostica)."""
import os, sys, requests
UA = os.environ.get("SEC_USER_AGENT", "Bernardo Lisi bernardo@tryendpoint.com")
s = requests.Session(); s.headers["User-Agent"] = UA
tick = {v["ticker"]: v["cik_str"] for v in s.get("https://www.sec.gov/files/company_tickers.json").json().values()}
KEYS = ("debt", "borrow", "notes", "lease", "grossprofit", "costofrevenue", "costofgoods")
for t in sys.argv[1:]:
    cik = tick[t]
    facts = s.get(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json").json()["facts"].get("us-gaap", {})
    print(f"===== {t} ({cik})")
    for tag, d in facts.items():
        if not any(k in tag.lower() for k in KEYS):
            continue
        vals = [v for u in d["units"].values() for v in u if v.get("end", "") >= "2025-09-30" and v.get("form") in ("10-K", "10-Q")]
        if not vals:
            continue
        last = max(vals, key=lambda v: v["end"])
        print(f"{tag:75s} {last['end']} {last['val']/1e9:10.2f} frame={last.get('frame','')}")
