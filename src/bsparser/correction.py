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


def balance_sheet_blocks(pdf_path) -> Dict[str, List[Tuple[int, List[Line]]]]:
    """Lines of the 訂正前 and 訂正後 balance sheet tables, grouped by page: {'before': [(page, lines)], 'after': [...]}."""
    with pdfplumber.open(pdf_path) as pdf:
        pages = len(pdf.pages)
    blocks: Dict[str, List[Tuple[int, List[Line]]]] = {"before": [], "after": []}
    context, state, since_marker = None, None, 99
    for page in range(1, pages + 1):
        current: Dict[str, List[Line]] = {"before": [], "after": []}
        for line in extract_lines(pdf_path, page):
            kind = marker_kind(line.label)
            if kind:
                state, since_marker = kind, 0
                continue
            since_marker += 1
            heading = _heading_context(line)
            if heading:
                context = heading
                if since_marker > MARKER_CARRY:
                    state = None  # a new section without its own marker yet
                continue
            if context == "bs" and state:
                current[state].append(line)
        for kind in ("before", "after"):
            if any(l.amounts for l in current[kind]):
                blocks[kind].append((page, current[kind]))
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
            key = (tuple(_norm(p) for p in row.path), _norm(row.label))
            seen[key] = seen.get(key, 0) + 1
            for period, amount in zip(page_periods, row.values):
                cells[key + (seen[key], period)] = (amount.value, page_no, row)
    return cells, unit, periods


def find_changes(pdf_path) -> CorrectionResult:
    blocks = balance_sheet_blocks(pdf_path)
    before, unit_b, periods = _cells(blocks["before"])
    after, unit_a, periods_a = _cells(blocks["after"])
    result = CorrectionResult(status="ok", unit=unit_b or unit_a, periods=periods or periods_a)
    for key in before.keys() & after.keys():
        (vb, pb, row), (va, pa, _) = before[key], after[key]
        if vb != va:
            result.changes.append(Change(row.label, key[1], list(row.path), key[3], vb, va, pb, pa))
    for key in sorted(before.keys() ^ after.keys()):
        side = "before" if key in before else "after"
        result.notes.append(f"line only in {side}: {key[1]} {key[3]}")
    return result
