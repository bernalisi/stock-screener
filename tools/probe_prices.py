"""Diagnostica: le fonti dei prezzi rispondono dai server di GitHub Actions?"""
import time
import requests
from screener.market import HEADERS, URL

def probe(name, url, timeout=60):
    t = time.time()
    try:
        r = requests.get(url, headers=HEADERS, timeout=timeout)
        print(f"{name}: HTTP {r.status_code} in {time.time()-t:.1f}s, {len(r.content)} byte — {r.text[:300]!r}")
    except requests.RequestException as e:
        print(f"{name}: {type(e).__name__} dopo {time.time()-t:.1f}s")

if __name__ == "__main__":
    for i in range(3):
        probe(f"nasdaq #{i+1}", URL)
    for s in ("MONC.MI", "MC.PA", "RMS.PA", "ASML"):
        probe(f"yahoo {s}", f"https://query1.finance.yahoo.com/v8/finance/chart/{s}?range=5d&interval=1d", 20)
