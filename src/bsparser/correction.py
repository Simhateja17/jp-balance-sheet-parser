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
