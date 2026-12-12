"""Run the correction check over a folder of correction notices and report what needs a human look.

    PYTHONPATH=src python scripts/run_corrections.py data/corrections [--out outputs/corrections_run.csv]

No answer keys at this scale, so each file checks itself: the 訂正前 and the 訂正後 table must each balance
(資産合計 = 負債純資産合計 for every period that prints both) and every change must have a partner value.
"""
import argparse
import csv
import sys
import unicodedata
from pathlib import Path

from bsparser.correction import _cells, _pairs, balance_sheet_runs, find_changes

ASSETS, LIAB_NA = "資産合計", "負債純資産合計"


def _balances(cells):
    """[(period, assets, liabilities + net assets)] for periods that print both totals."""
    by_period = {}
    for (label, _n, period), (value, _p, _r) in cells.items():
        if label in (ASSETS, LIAB_NA) and value is not None:
            by_period.setdefault(period, {})[label] = value
    return [(p, v[ASSETS], v[LIAB_NA]) for p, v in sorted(by_period.items()) if len(v) == 2]


def check_file(pdf):
    result = find_changes(pdf)
    row = {"file": Path(pdf).name, "status": result.status, "unit": result.unit or "",
           "changes": len(result.changes), "tables": 0, "balance": "n/a", "review": ""}
    if result.status != "changes_found":
        return row
    pairs, _ = _pairs(balance_sheet_runs(pdf))
    row["tables"] = len(pairs)
    problems, checked = [], 0
    for index, (run_b, run_a) in enumerate(pairs, 1):
        for side, run in (("before", run_b), ("after", run_a)):
            cells, _, _ = _cells(run["segments"])
            for period, a, b in _balances(cells):
                checked += 1
                if a != b:
                    problems.append(f"table {index} {side} {period}: assets {a} != L+NA {b}")
    row["balance"] = "ok" if checked and not problems else ("not printed" if not checked else "FAIL")
    if problems:
        row["review"] = "; ".join(problems)
    elif not checked:
        row["review"] = "totals not printed (partial table); spot-check by hand"
    return row


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("--out", default="outputs/corrections_run.csv")
    args = ap.parse_args(argv)
    rows = []
    for pdf in sorted(Path(args.folder).glob("*.pdf")):
        try:
            rows.append(check_file(pdf))
        except Exception as exc:  # one broken PDF must not stop a batch of hundreds
            rows.append({"file": pdf.name, "status": "error", "unit": "", "changes": 0, "tables": 0,
                         "balance": "n/a", "review": f"{type(exc).__name__}: {exc}"})
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    counts = {}
    for r in rows:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    review = [r for r in rows if r["review"]]
    print(f"{len(rows)} files: " + ", ".join(f"{v} {k}" for k, v in sorted(counts.items())))
    print(f"balance check: {sum(r['balance'] == 'ok' for r in rows)} ok, {sum(r['balance'] == 'FAIL' for r in rows)} fail")
    for r in review:
        print(f"  review {r['file']}: {r['review']}")
    return 1 if any(r["balance"] == "FAIL" or r["status"] == "error" for r in rows) else 0


if __name__ == "__main__":
    sys.exit(main())
