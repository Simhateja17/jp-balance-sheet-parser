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


def balance_sheet_runs(pdf_path) -> List[Dict]:
    """Balance sheet tables in reading order: [{'kind': 'before'|'after', 'heading': str, 'segments': [(page, lines)]}].
    A new run starts at every marker and at every balance sheet heading."""
    with pdfplumber.open(pdf_path) as pdf:
        pages = len(pdf.pages)
    runs: List[Dict] = []
    context, state, since_marker, heading_text = None, None, 99, ""
    current = None

    def close():
        nonlocal current
        if current and any(l.amounts for _, ls in current["segments"] for l in ls):
            runs.append(current)
        current = None

    for page in range(1, pages + 1):
        for line in extract_lines(pdf_path, page):
            kind = marker_kind(line.label)
            if kind:
                close()
                state, since_marker = kind, 0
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
    return result
