"""Dati di bilancio da SEC EDGAR (gratuiti) tramite l'API "frames".

Una richiesta "frame" restituisce UN valore (es. flusso di cassa operativo) per
TUTTE le società per un dato periodo: con ~60 richieste copriamo l'intero mercato USA.
Docs: https://www.sec.gov/edgar/sec-api-documentation
"""
from __future__ import annotations

import os
import time
from datetime import date

import requests

BASE = "https://data.sec.gov/api/xbrl/frames"
# La SEC richiede uno User-Agent con un contatto (nome + email).
USER_AGENT = os.environ.get("SEC_USER_AGENT", "stock-screener github.com/bernalisi/stock-screener")

# Concetti di conto economico / flussi (periodo annuale). Per ognuno: tag alternativi in ordine di preferenza.
DURATION = {
    "ocf": ["NetCashProvidedByUsedInOperatingActivities",
            "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations"],
    "sbc": ["ShareBasedCompensation", "AllocatedShareBasedCompensationExpense"],
    "da": ["DepreciationDepletionAndAmortization", "DepreciationAmortizationAndAccretionNet",
           "DepreciationAndAmortization", "Depreciation"],
    "capex": ["PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets"],
    "revenue": ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax",
                "SalesRevenueNet"],
    "gross_profit": ["GrossProfit"],
    "cost_of_revenue": ["CostOfRevenue", "CostOfGoodsAndServicesSold", "CostOfGoodsSold"],
    "op_income": ["OperatingIncomeLoss"],
    "net_income": ["NetIncomeLoss", "ProfitLoss"],
    "interest_expense": ["InterestExpense", "InterestExpenseNonoperating", "InterestExpenseDebt"],
    "interest_income": ["InvestmentIncomeInterest", "InterestIncomeOther",
                        "InvestmentIncomeInterestAndDividend"],
    "buybacks": ["PaymentsForRepurchaseOfCommonStock"],
    "investment_gains": ["EquitySecuritiesFvNiGainLoss", "GainLossOnInvestments",
                         "EquitySecuritiesFvNiUnrealizedGainLoss"],
}
# Concetti di stato patrimoniale (istantanei, ultimo trimestre disponibile).
INSTANT = {
    "cash": ["CashAndCashEquivalentsAtCarryingValue",
             "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents"],
    "st_investments": ["ShortTermInvestments", "MarketableSecuritiesCurrent",
                       "AvailableForSaleSecuritiesDebtSecuritiesCurrent"],
    # Debito totale (quota corrente inclusa)
    "debt_total": ["DebtAndCapitalLeaseObligations",
                   "LongTermDebtAndCapitalLeaseObligationsIncludingCurrentMaturities",
                   "LongTermDebt", "DebtLongtermAndShorttermCombinedAmount"],
    # In alternativa: quota non corrente + quota corrente
    "debt_noncurrent": ["LongTermDebtNoncurrent", "LongTermDebtAndCapitalLeaseObligations"],
    "debt_current": ["LongTermDebtCurrent", "LongTermDebtAndCapitalLeaseObligationsCurrent", "DebtCurrent"],
    "st_debt": ["ShortTermBorrowings", "CommercialPaper"],
    "equity": ["StockholdersEquity",
               "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"],
    # Crediti delle finanziarie captive (Caterpillar, Deere…): usati solo per le società in `captive_finance`.
    "fin_rec_total": ["FinancingReceivableExcludingAccruedInterestAfterAllowanceForCreditLoss",
                      "NotesAndLoansReceivableNetNoncurrentAndCurrent",
                      "LoansAndLeasesReceivableNetReportedAmount"],
    "fin_rec_noncurrent": ["FinancingReceivableExcludingAccruedInterestAfterAllowanceForCreditLossNoncurrent",
                           "NotesAndLoansReceivableNetNoncurrent", "LongTermNotesAndLoansReceivableNet"],
    "fin_rec_current": ["FinancingReceivableExcludingAccruedInterestAfterAllowanceForCreditLossCurrent",
                        "NotesAndLoansReceivableNetCurrent"],
}
SHARES = ["WeightedAverageNumberOfDilutedSharesOutstanding"]


class SecClient:
    def __init__(self, session: requests.Session | None = None, pause: float = 0.15):
        self.s = session or requests.Session()
        self.s.headers.update({"User-Agent": USER_AGENT, "Accept-Encoding": "gzip, deflate"})
        self.pause = pause

    def frame(self, tag: str, unit: str, period: str) -> dict[int, dict]:
        """{cik: {"val", "end", "entityName"}} per un tag/periodo; {} se il frame non esiste."""
        url = f"{BASE}/us-gaap/{tag}/{unit}/{period}.json"
        for attempt in range(3):
            r = self.s.get(url, timeout=60)
            time.sleep(self.pause)
            if r.status_code == 404:
                return {}
            if r.status_code == 429 or r.status_code >= 500:
                time.sleep(2 * (attempt + 1))
                continue
            r.raise_for_status()
            return {d["cik"]: d for d in r.json().get("data", [])}
        return {}

    def tickers(self) -> dict[str, int]:
        """Mappa ticker → CIK."""
        r = self.s.get("https://www.sec.gov/files/company_tickers.json", timeout=60)
        r.raise_for_status()
        return {v["ticker"].upper(): int(v["cik_str"]) for v in r.json().values()}


def annual_periods(today: date) -> list[str]:
    """Ultimo anno solare completo (e il precedente come riserva). Prima di aprile molti non hanno ancora depositato il 10-K."""
    last = today.year - 1 if today.month >= 4 else today.year - 2
    return [f"CY{last}", f"CY{last - 1}"]


def instant_periods(today: date) -> list[str]:
    """Trimestri di bilancio più recenti, dal più nuovo (ritardo di deposito ~45–60 giorni)."""
    out, y, q = [], today.year, (today.month - 1) // 3  # trimestre appena concluso
    for _ in range(6):
        if q == 0:
            y, q = y - 1, 4
        out.append(f"CY{y}Q{q}I")
        q -= 1
    return out


def _merge(client: SecClient, tags: list[str], unit: str, periods: list[str],
           age: dict[int, int] | None = None, ends: dict[int, str] | None = None) -> dict[int, float]:
    """Per ogni CIK prende il periodo più recente con un valore (e, a parità, il primo tag).
    Se `age` è passato, vi annota l'indice del periodo usato (0 = più recente); `ends`, la data di fine."""
    result: dict[int, float] = {}
    for i, period in enumerate(periods):
        for tag in tags:
            for cik, d in client.frame(tag, unit, period).items():
                if cik not in result:
                    result[cik] = float(d["val"])
                    if age is not None:
                        age[cik] = i
                    if ends is not None and d.get("end"):
                        ends[cik] = d["end"]
    return result


def fetch_fundamentals(client: SecClient, today: date | None = None) -> dict[int, dict]:
    """{cik: {campo: valore in USD}} per tutte le società US GAAP."""
    today = today or date.today()
    ann = annual_periods(today)
    inst = instant_periods(today)[:5]   # fino a ~15 mesi indietro: alcune voci si trovano solo nel 10-K
    data: dict[int, dict] = {}

    def put(field: str, values: dict[int, float]):
        for cik, v in values.items():
            data.setdefault(cik, {})[field] = v

    # Annuali: usiamo un solo anno coerente per società (il più recente in cui c'è il flusso di cassa operativo).
    ocf_ends: dict[str, dict[int, str]] = {p: {} for p in ann}
    ocf_by_year = {p: _merge(client, DURATION["ocf"], "USD", [p], ends=ocf_ends[p]) for p in ann}
    year_of: dict[int, str] = {}
    for p in ann:
        for cik in ocf_by_year[p]:
            year_of.setdefault(cik, p)
    for cik, p in year_of.items():
        data.setdefault(cik, {})["ocf"] = ocf_by_year[p][cik]
        data[cik]["fiscal_period"] = p
        if cik in ocf_ends[p]:
            data[cik]["_annual_end"] = ocf_ends[p][cik]

    for field, tags in DURATION.items():
        if field == "ocf":
            continue
        per_year = {p: _merge(client, tags, "USD", [p]) for p in ann}
        for cik, p in year_of.items():
            if cik in per_year[p]:
                data[cik][field] = per_year[p][cik]

    ages: dict[str, dict[int, int]] = {}
    for field, tags in INSTANT.items():
        ages[field] = {}
        put(field, _merge(client, tags, "USD", inst, ages[field]))

    # Debito: usa il totale, oppure non corrente + corrente se è più recente del totale.
    for cik, f in data.items():
        tot_age = ages["debt_total"].get(cik, 99)
        nc_age = ages["debt_noncurrent"].get(cik, 99)
        if nc_age < 99 and nc_age <= tot_age:
            f["debt"] = f["debt_noncurrent"] + f.get("debt_current", 0.0)
        elif tot_age < 99:
            f["debt"] = f["debt_total"]
        elif "debt_current" in f:
            f["debt"] = f["debt_current"]
        split = f.get("fin_rec_noncurrent", 0.0) + f.get("fin_rec_current", 0.0)
        if split or "fin_rec_total" in f:
            f["finance_receivables"] = max(split, f.get("fin_rec_total", 0.0))

    # Azioni diluite medie: anno corrente vs precedente, per vedere se il numero di azioni scende.
    prev = f"CY{int(ann[0][2:]) - 1}"
    prev2 = f"CY{int(ann[0][2:]) - 2}"
    sh = {p: _merge(client, SHARES, "shares", [p]) for p in (ann[0], prev, prev2)}
    for cik, p in year_of.items():
        before = prev if p == ann[0] else prev2
        if cik in sh.get(p, {}) and cik in sh.get(before, {}):
            data[cik]["shares"] = sh[p][cik]
            data[cik]["shares_prev"] = sh[before][cik]
    return data
