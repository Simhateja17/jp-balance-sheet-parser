"""Correction notices (訂正): find the 訂正前 / 訂正後 balance sheet tables and diff them."""
import re
import unicodedata
from typing import Optional

# A marker is a whole line: an opening bracket, 訂正前 or 訂正後, a closing bracket.
_MARKER = re.compile(r"^[\[(<【〔《〈＜]訂正(前|後)[\])>】〕》〉＞]$")


def marker_kind(text: str) -> Optional[str]:
    """'before' for 訂正前, 'after' for 訂正後, None if the line is not a marker."""
    compact = unicodedata.normalize("NFKC", text or "").replace(" ", "")
    m = _MARKER.match(compact)
    if not m:
        return None
    return "before" if m.group(1) == "前" else "after"


from typing import Dict, List, Tuple

import pdfplumber
from bsparser.periods import find_unsupported_eras

from bsparser.pdf_lines import Line, extract_lines

_OTHER_STATEMENTS = ("損益計算書", "キャッシュ・フロー", "キャッシュフロー", "株主資本等変動計算書", "包括利益計算書",
                     "セグメント", "注記", "1株当たり", "サマリー", "財政状態", "経営成績", "概況")


_BS_HEADING = re.compile(r"貸借対照表[」】）)]?(\(続き\)|（続き）)?$")
MARKER_CARRY = 3  # a marker printed up to this many lines above a heading still applies to the section


def _norm(text: str) -> str:
    return unicodedata.normalize("NFKC", text or "").replace(" ", "").replace("　", "")


def _heading_context(line: Line) -> Optional[str]:
    """'bs' if the line opens the balance sheet section, 'other' if it opens another section, else None."""
    if line.amounts:
        return None
    text = _norm(line.label)
    if len(text) > 60:
        return None
    wrapped = text.startswith(("(", "（")) and text.endswith((")", "）")) and text.count("(") + text.count("（") == 1
    if _BS_HEADING.search(text) and not wrapped:
        return "bs"
    if any(word in text for word in _OTHER_STATEMENTS):
        return "other"
    return None


def balance_sheet_runs(pdf_path, keep_empty: bool = False) -> List[Dict]:
    """Balance sheet tables in reading order: [{'kind': 'before'|'after', 'heading': str, 'segments': [(page, lines)]}].
    A new run starts at every marker and at every balance sheet heading."""
    with pdfplumber.open(pdf_path) as pdf:
        pages = len(pdf.pages)
    runs: List[Dict] = []
    context, state, since_marker, heading_text = None, None, 99, ""
    current = None

    def close():
        nonlocal current
        if current and (keep_empty or any(l.amounts for _, ls in current["segments"] for l in ls)):
            runs.append(current)
        current = None

    for page in range(1, pages + 1):
        for line in extract_lines(pdf_path, page):
            kind = marker_kind(line.label)
            if kind:
                close()
                state, since_marker = kind, 0
                if keep_empty and context == "bs":
                    current = {"kind": state, "heading": heading_text, "segments": []}
                continue
            since_marker += 1
            heading = _heading_context(line)
            if heading:
                close()
                context = heading
                if heading == "bs":
                    heading_text = _norm(line.label)
                if since_marker > MARKER_CARRY:
                    state = None  # a new section without its own marker yet
                continue
            if context != "bs" or not state:
                continue
            if current is None:
                current = {"kind": state, "heading": heading_text, "segments": []}
            if not current["segments"] or current["segments"][-1][0] != page:
                current["segments"].append((page, []))
            current["segments"][-1][1].append(line)
    close()
    return runs


def balance_sheet_blocks(pdf_path) -> Dict[str, List[Tuple[int, List[Line]]]]:
    """All 訂正前 and 訂正後 balance sheet lines grouped by page."""
    blocks: Dict[str, List[Tuple[int, List[Line]]]] = {"before": [], "after": []}
    for run in balance_sheet_runs(pdf_path):
        for page, lines in run["segments"]:
            if any(l.amounts for l in lines):
                blocks[run["kind"]].append((page, lines))
    return blocks



from dataclasses import dataclass, field

from bsparser.page import parse_lines


@dataclass
class Change:
    label: str
    label_norm: str
    path: List[str]
    period: str
    before: Optional[int]
    after: Optional[int]
    page_before: int
    page_after: int
    table: int = 1
    kind: str = "changed"  # changed | added | removed


@dataclass
class CorrectionResult:
    status: str
    unit: Optional[str] = None
    periods: List[str] = field(default_factory=list)
    changes: List[Change] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)


def _cells(segments: List[Tuple[int, List[Line]]]):
    """{(path, label, occurrence, period): (value, page)} over all pages of one side, plus the unit."""
    cells, unit, periods = {}, None, []
    seen: Dict[Tuple, int] = {}
    for page_no, lines in segments:
        page = parse_lines(lines)
        unit = unit or page.unit
        page_periods = page.periods or periods
        periods = page_periods
        for row in page.rows:
            if not row.values:
                continue
            # Key on label + order of appearance, not on the section path: the same row can get a
            # slightly different path on the 訂正前 and 訂正後 pages when the indent differs by a point.
            label = _norm(row.label)
            seen[label] = seen.get(label, 0) + 1
            for period, amount in zip(page_periods, row.values):
                cells[(label, seen[label], period)] = (amount.value, page_no, row)
    return cells, unit, periods


def _pairs(runs: List[Dict]):
    """Pair each 訂正前 run with the next 訂正後 run (order in the document), in either order of printing."""
    pending, pairs = {"before": [], "after": []}, []
    for run in runs:
        other = "after" if run["kind"] == "before" else "before"
        if pending[other]:
            first = pending[other].pop(0)
            pairs.append((first, run) if first["kind"] == "before" else (run, first))
        else:
            pending[run["kind"]].append(run)
    return pairs, pending["before"] + pending["after"]


_CJK = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff]")


def _scan(pdf_path):
    """(has 訂正前 marker anywhere, has unreadable table pages): pages full of numbers but almost no Japanese text
    mean the font has no text mapping, so labels cannot be read (never match numbers without labels)."""
    has_before, unreadable = False, False
    with pdfplumber.open(pdf_path) as pdf:
        pages = len(pdf.pages)
    for page in range(1, pages + 1):
        lines = extract_lines(pdf_path, page)
        if any(marker_kind(l.label) == "before" for l in lines):
            has_before = True
        numeric = [l for l in lines if l.amounts]
        text = "".join(l.label for l in lines)
        if len(numeric) >= 10 and len(_CJK.findall(text)) < 20:
            unreadable = True
    return has_before, unreadable


def find_changes(pdf_path) -> CorrectionResult:
    runs = balance_sheet_runs(pdf_path)
    pairs, unpaired = _pairs(runs)
    result = CorrectionResult(status="changes_found")
    if not pairs:
        has_before, unreadable = _scan(pdf_path)
        empty = [r for r in balance_sheet_runs(pdf_path, keep_empty=True) if r["kind"] == "before"]
        if empty and not unreadable:
            result.status = "balance_sheet_not_read"
            result.notes.append("balance sheet 訂正前 table has no text (likely an image); check by hand")
            return result
        if unreadable:
            result.status = "unreadable"
        elif has_before:
            result.status = "no_balance_sheet_change"
        else:
            result.status = "no_before_after_table"
        for run in unpaired:
            result.notes.append(f"{run['kind']} table on pages {[p for p, _ in run['segments']]} has no partner")
        return result
    for index, (run_b, run_a) in enumerate(pairs, 1):
        before, unit_b, periods = _cells(run_b["segments"])
        after, unit_a, periods_a = _cells(run_a["segments"])
        result.unit = result.unit or unit_b or unit_a
        result.periods = result.periods or periods or periods_a
        for key in before.keys() & after.keys():
            (vb, pb, row), (va, pa, _) = before[key], after[key]
            if vb != va:
                result.changes.append(Change(row.label, key[0], list(row.path), key[2], vb, va, pb, pa, index))
        for key in sorted(before.keys() ^ after.keys()):
            # A line printed on one side only is a real change: added (訂正後 only) or removed (訂正前 only).
            if key in after:
                va, pa, row = after[key]
                if va is not None:
                    result.changes.append(Change(row.label, key[0], list(row.path), key[2], None, va, 0, pa, index, "added"))
            else:
                vb, pb, row = before[key]
                if vb is not None:
                    result.changes.append(Change(row.label, key[0], list(row.path), key[2], vb, None, pb, 0, index, "removed"))
    for run in unpaired:
        result.notes.append(f"{run['kind']} table on pages {[p for p, _ in run['segments']]} has no partner")
    if not result.changes:
        result.status = "no_balance_sheet_change"
        for run_b, run_a in pairs:
            has_rows = any(l.amounts for _, ls in run_b["segments"] for l in ls)
            if has_rows and not _cells(run_b["segments"])[0]:
                text = " ".join(l.label for _, ls in run_b["segments"] for l in ls)
                result.status = "balance_sheet_not_read"
                if find_unsupported_eras(text):
                    result.notes.append("column dates are in the 平成 or another pre-Reiwa era, which the parser does not convert")
                else:
                    result.notes.append("balance sheet rows found but no column dates; check by hand")
                break
    return result


_UNIT_MULT = {"million_yen": 1_000_000, "thousand_yen": 1_000, "yen": 1}
_MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def _fy_key(header) -> Optional[Tuple[int, int]]:
    """'FY Sep-2026' -> (2026, 9); '2026-09-30' -> (2026, 9)."""
    text = str(header or "")
    m = re.search(r"([A-Za-z]{3})[- ]?(\d{4})", text)
    if m and m.group(1).lower() in _MONTHS:
        return int(m.group(2)), _MONTHS[m.group(1).lower()]
    m = re.search(r"(\d{4})-(\d{2})-\d{2}", text)
    if m:
        return int(m.group(1)), int(m.group(2))
    return None


_LEGAL = re.compile(r"株式会社|\(株\)|㈱|\(statementpage\)|\(.*?\)$")


def company_core(name: str) -> str:
    """Company name without legal form, spaces and trailing notes: '(株)マミーマート… (statement page)' -> 'マミーマート…'."""
    return _LEGAL.sub("", _norm(name)).strip()


def correction_company(pdf_path) -> Optional[str]:
    """Company name printed after 会社名 on page 1 of a correction notice, or None."""
    with pdfplumber.open(pdf_path) as pdf:
        text = unicodedata.normalize("NFKC", pdf.pages[0].extract_text() or "")
    for line in text.splitlines():
        compact = line.replace(" ", "").replace("\u3000", "")
        m = re.match(r"^.*?会社名[:：]?(.+)$", compact)
        if m and "代表" not in m.group(1):
            core = company_core(m.group(1))
            return core or None
    return None


def baseline_company(xlsx_path) -> Optional[str]:
    """Entity of the primary document in Specter's 'Coverage' sheet, or None."""
    import openpyxl
    wb = openpyxl.load_workbook(xlsx_path, data_only=True)
    if "Coverage" not in wb.sheetnames:
        return None
    for row in wb["Coverage"].iter_rows(values_only=True):
        if row and len(row) > 4 and row[1] == "Primary" and row[4]:
            return company_core(str(row[4])) or None
    return None


def read_specter_baseline(xlsx_path, sheet: str = "Balance sheet"):
    """Rows of Specter's baseline export: [{'label', 'label_norm', 'row', 'values': {(year, month): yen}}]."""
    import openpyxl
    ws = openpyxl.load_workbook(xlsx_path, data_only=True)[sheet]
    header_row, columns = None, {}
    for r in range(1, min(ws.max_row, 15) + 1):
        cells = [ws.cell(r, c).value for c in range(1, ws.max_column + 1)]
        keys = {c: _fy_key(v) for c, v in enumerate(cells, 1) if _fy_key(v)}
        if keys and str(cells[0] or "").startswith("Line item"):
            header_row, columns = r, keys
            break
    if header_row is None:
        raise ValueError(f"no 'Line item' header with fiscal-year columns in sheet {sheet!r}")
    rows = []
    for r in range(header_row + 1, ws.max_row + 1):
        label = ws.cell(r, 1).value
        if not label:
            continue
        values = {fy: ws.cell(r, c).value for c, fy in columns.items() if isinstance(ws.cell(r, c).value, (int, float))}
        rows.append({"label": str(label), "label_norm": _norm(str(label)), "row": r, "values": values})
    return rows


def check_baseline(xlsx_path, correction_pdfs) -> Dict:
    """For every changed cell in the corrections: does the baseline still hold the 訂正前 figure?
    status: superseded (baseline = 訂正前), ok (baseline = 訂正後), differs (label found, neither figure),
    period_not_in_baseline (label found, but the baseline has no column for that period),
    not_in_baseline (no row with that label)."""
    baseline = read_specter_baseline(xlsx_path)
    target = baseline_company(xlsx_path)
    out_rows, files = [], []
    for pdf in correction_pdfs:
        company = correction_company(pdf)
        if target and company and company != target:
            files.append({"file": str(pdf), "status": "other_company", "company": company, "baseline_company": target})
            continue
        result = find_changes(pdf)
        files.append({"file": str(pdf), "status": result.status, "unit": result.unit, "changes": len(result.changes),
                      "company": company or "unknown"})
        mult = _UNIT_MULT.get(result.unit or "", None)
        for c in result.changes:
            fy = _fy_key(c.period)
            row_info = {"file": str(pdf), "table": c.table, "label": c.label, "period": c.period, "kind": c.kind,
                        "before": c.before, "after": c.after, "page_before": c.page_before, "page_after": c.page_after}
            if mult is None:
                out_rows.append(dict(row_info, status="unit_unknown", baseline=None, baseline_row=None))
                continue
            want_b = None if c.before is None else c.before * mult
            want_a = None if c.after is None else c.after * mult
            candidates = [r for r in baseline if r["label_norm"] == c.label_norm and fy in r["values"]]
            status, hit = "not_in_baseline", None
            for r in candidates:  # value decides which of several rows with the same label is meant
                if r["values"][fy] == want_b:
                    status, hit = "superseded", r
                    break
                if r["values"][fy] == want_a:
                    status, hit = "ok", r
            if status == "not_in_baseline" and want_b is None:
                # 訂正前 printed nil (－): a baseline that ignored the correction leaves the cell empty.
                empty = [r for r in baseline if r["label_norm"] == c.label_norm and fy not in r["values"]]
                if empty:
                    status, hit = "superseded", None
            if status == "not_in_baseline" and candidates:
                status, hit = "differs", candidates[0]
            elif status == "not_in_baseline" and any(r["label_norm"] == c.label_norm for r in baseline):
                status = "period_not_in_baseline"
            out_rows.append(dict(row_info, status=status,
                                 baseline=None if hit is None else hit["values"][fy],
                                 baseline_row=None if hit is None else hit["row"]))
    summary = {}
    for r in out_rows:
        summary[r["status"]] = summary.get(r["status"], 0) + 1
    return {"files": files, "rows": out_rows, "summary": summary}


def main(argv=None) -> int:
    """python -m bsparser.correction BASELINE.xlsx CORRECTION.pdf [...] --out DIR
    Exit code 1 if any baseline cell still holds a 訂正前 figure, else 0."""
    import argparse, csv, json, sys
    from pathlib import Path
    ap = argparse.ArgumentParser(prog="python -m bsparser.correction", description=main.__doc__)
    ap.add_argument("baseline", help="Specter baseline workbook (.xlsx, sheet 'Balance sheet')")
    ap.add_argument("corrections", nargs="+", help="correction notice PDFs (訂正)")
    ap.add_argument("--out", default="outputs/correction_check")
    args = ap.parse_args(argv)
    report = check_baseline(args.baseline, args.corrections)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "correction_check.json").write_text(json.dumps(report, ensure_ascii=False, indent=1))
    fields = ["status", "file", "table", "label", "period", "kind", "before", "after", "baseline", "baseline_row",
              "page_before", "page_after"]
    with open(out / "correction_check.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(report["rows"])
    s = report["summary"]
    parts = ", ".join(f"{v} {k}" for k, v in sorted(s.items())) or "no changed cells"
    print(f"{len(args.corrections)} correction file(s): {parts}")
    for f in report["files"]:
        if f["status"] != "changes_found":
            print(f"  {Path(f['file']).name}: {f['status']}")
    return 1 if s.get("superseded") else 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
