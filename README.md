# stock-screener

Screening notturno di livello 1 sulle società quotate USA, con le regole del progetto **Investments** (`valuation-rules.md`).

È un filtro per **scartare**, non per comprare. Chi passa va analizzato a mano: ponte GAAP → owner earnings sui bilanci originali, filtri di Munger, management, margine di sicurezza.

## Come funziona

1. **GitHub Actions** lo lancia dal lunedì al venerdì alle 22:17 UTC (o a mano: tab *Actions* → *Screening notturno* → *Run workflow*).
2. **Dati**
   - Bilanci: SEC EDGAR, API *frames* (gratuita, ~60 richieste per tutto il mercato USA). Ultimo anno solare completo per i flussi, ultimo trimestre per lo stato patrimoniale.
   - Prezzi e capitalizzazioni: screener pubblico di nasdaq.com.
3. **Universo**: chi deposita bilanci US GAAP in USD su EDGAR (anche con sede all'estero, es. Accenture), capitalizzazione > $1 mld, esclusi Finance e Real Estate.
   - **TTM**: per i candidati (OE yield annuale ≥ 3% o in watchlist) i flussi sono ricalcolati sugli ultimi 12 mesi dai *companyfacts* SEC (ultimo 10-K + YTD corrente − YTD dell'anno prima).
   - **Finanziarie captive** (`captive_finance` in `config.yaml`, es. Caterpillar, Deere): il debito coperto dai crediti verso i clienti non conta nel debito netto né nell'EV.
4. **Check** (`screener/checks.py`)
   - Owner earnings = cassa operativa − SBC − D&A (capex di mantenimento), con la cassa contata una volta sola (via gli interessi attivi se c'è cassa netta) e gli interessi passivi riaggiunti al netto delle tasse se il debito entra nell'EV.
   - **Knockout**: OE yield sull'EV ≥ 5%; cassa netta o debito netto < 1x OE.
   - **Qualità (5)**: copertura interessi ≥ 10x, margine lordo > 40%, ROIC > 15%, azioni in calo, buyback > SBC.
   - **Shortlist** = entrambi i knockout + almeno 4/5 di qualità.
   - **Segnali**: plusvalenze su partecipazioni > 5% dell'utile, capex > 2x ammortamenti, SBC > 20% della cassa operativa, dati mancanti.
5. **Watchlist**: alert quando un titolo scende sotto la zona d'acquisto in `config.yaml`.
6. **Risultati** in `results/` (`shortlist.md`, `latest.csv`, storico giornaliero). Se c'è qualcosa di **nuovo** (nuovo titolo in shortlist o alert scattato), il workflow apre una **issue**: GitHub ti avvisa via email/app.

## Impostazione (una volta)

- *Settings → Secrets and variables → Actions → Variables* → nuova variabile `SEC_USER_AGENT` = `Nome Cognome email@dominio` (la SEC lo richiede; senza, può bloccare le richieste).
- Soglie e watchlist: modifica `config.yaml`.

## Limiti noti (fase 1)

- Solo emittenti US GAAP: le società estere che depositano il 20-F in IFRS (ASML, Infosys…) non vengono valutate, ma gli alert di prezzo funzionano.
- TTM solo per i candidati; gli altri restano sull'ultimo anno solare completo.
- I tag XBRL variano da società a società: SBC, debito e D&A possono essere mancanti o classificati male. Per questo è solo un primo filtro.

## Prossimi passi

- Livello 2: la shortlist a Claude (API) per il ponte GAAP → owner earnings e i filtri di Munger.
- Europa/Asia con un fornitore di dati a pagamento.
- Storico in Supabase e dashboard.

## Sviluppo

```bash
pip install -r requirements.txt
python -m pytest -q
python -m screener.run --offline tests/fixtures --out /tmp/out   # prova con dati finti
```
