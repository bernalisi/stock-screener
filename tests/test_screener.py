import json
from datetime import date
from pathlib import Path

from screener.checks import evaluate, is_shortlisted
from screener import run, sec
from screener.market import parse_rows

B = 1e9
TH = {"tax_rate": 0.21, "oe_yield_min": 0.05, "net_debt_to_oe_max": 1.0, "interest_coverage_min": 10,
      "gross_margin_min": 0.40, "roic_min": 0.15, "investment_gains_flag": 0.05, "capex_to_da_flag": 2.0}
FIX = Path(__file__).parent / "fixtures"


def test_owner_earnings_counts_cash_once():
    f = {"ocf": 6 * B, "sbc": 0.5 * B, "da": 1 * B, "interest_income": 0.2 * B, "cash": 8 * B}
    ev = evaluate(f, 50 * B, TH)
    # 6 - 0.5 - 1 - 0.2*(1-0.21) = 4.342
    assert abs(ev["metrics"]["owner_earnings"] - 4.342 * B) < 1e6
    assert ev["metrics"]["ev"] == 42 * B
    assert ev["checks"]["financial_strength"]


def test_debt_knockout_and_interest_addback():
    f = {"ocf": 2 * B, "sbc": 0.1 * B, "da": 0.8 * B, "interest_expense": 0.4 * B,
         "debt": 9 * B, "cash": 1 * B}
    ev = evaluate(f, 20 * B, TH)
    assert abs(ev["metrics"]["owner_earnings"] - (1.1 + 0.316) * B) < 1e6
    assert ev["checks"]["financial_strength"] is False
    assert not is_shortlisted(ev, 4)


def test_missing_debt_with_interest_fails():
    f = {"ocf": 5 * B, "da": 1 * B, "interest_expense": 2 * B, "cash": 3 * B}
    ev = evaluate(f, 30 * B, TH)
    assert ev["checks"]["financial_strength"] is False
    assert any("debito" in x for x in ev["flags"])


def test_gross_margin_from_cost_of_revenue():
    f = {"ocf": 1 * B, "revenue": 10 * B, "cost_of_revenue": 4 * B}
    assert abs(evaluate(f, 10 * B, TH)["metrics"]["gross_margin"] - 0.6) < 1e-9


def test_flags_investment_gains_and_capex():
    f = {"ocf": 10 * B, "da": 2 * B, "capex": 6 * B, "net_income": 10 * B, "investment_gains": 3 * B,
         "revenue": 20 * B, "op_income": 5 * B}
    flags = " ".join(evaluate(f, 100 * B, TH)["flags"])
    assert "plusvalenze" in flags and "capex 3.0x" in flags


def test_periods():
    assert sec.annual_periods(date(2026, 12, 13)) == ["CY2025", "CY2024"]
    assert sec.annual_periods(date(2026, 2, 1)) == ["CY2024", "CY2023"]
    assert sec.instant_periods(date(2026, 12, 13))[:3] == ["CY2026Q3I", "CY2026Q2I", "CY2026Q1I"]
    assert sec.instant_periods(date(2026, 2, 1))[:2] == ["CY2025Q4I", "CY2025Q3I"]


def test_fetch_fundamentals_with_fake_client():
    class Fake:
        def frame(self, tag, unit, period):
            table = {
                ("NetCashProvidedByUsedInOperatingActivities", "CY2025"): {1: 100},
                ("NetCashProvidedByUsedInOperatingActivities", "CY2024"): {1: 90, 2: 50},
                ("DepreciationAndAmortization", "CY2025"): {1: 10},
                ("Depreciation", "CY2024"): {2: 5},
                ("LongTermDebt", "CY2026Q2I"): {1: 30},
                ("LongTermDebt", "CY2026Q3I"): {1: 40},
                ("LongTermDebt", "CY2025Q4I"): {2: 50},
                ("LongTermDebtAndCapitalLeaseObligations", "CY2026Q3I"): {2: 20},
                ("DebtCurrent", "CY2026Q3I"): {2: 3},
                ("WeightedAverageNumberOfDilutedSharesOutstanding", "CY2025"): {1: 9},
                ("WeightedAverageNumberOfDilutedSharesOutstanding", "CY2024"): {1: 10, 2: 7},
                ("WeightedAverageNumberOfDilutedSharesOutstanding", "CY2023"): {2: 8},
            }
            return {cik: {"val": v} for cik, v in table.get((tag, period), {}).items()}

    d = sec.fetch_fundamentals(Fake(), date(2026, 12, 13))
    assert d[1]["ocf"] == 100 and d[1]["fiscal_period"] == "CY2025" and d[1]["da"] == 10
    assert d[1]["debt"] == 40                   # trimestre più recente
    assert d[2]["debt"] == 23                   # non corrente + corrente, più recenti del totale
    assert d[1]["shares"] == 9 and d[1]["shares_prev"] == 10
    assert d[2]["ocf"] == 50 and d[2]["da"] == 5  # società con solo l'anno precedente
    assert d[2]["shares"] == 7 and d[2]["shares_prev"] == 8


def test_parse_nasdaq_rows():
    q = parse_rows([{"symbol": "BRK/B", "name": "Berkshire", "lastsale": "$480.10", "marketCap": "1,000,000,000.00",
                     "country": "United States", "sector": "Finance"}])
    assert q["BRK-B"]["price"] == 480.10 and q["BRK-B"]["market_cap"] == 1e9


def test_run_offline(tmp_path):
    assert run.main(["--offline", str(FIX), "--out", str(tmp_path)]) == 0
    md = (tmp_path / "shortlist.md").read_text()
    assert "GOOD" in md and "BANK" not in md and "TINY" not in md
    assert "ACN" in (tmp_path / "notify.md").read_text()
    # secondo giro: niente di nuovo → nessuna notifica
    run.main(["--offline", str(FIX), "--out", str(tmp_path)])
    assert not (tmp_path / "notify.md").exists()
    assert json.loads((tmp_path / "state.json").read_text())["shortlist"] == ["GOOD"]
