import unicodedata
import json
from pathlib import Path

import pytest

from bsparser.correction import marker_kind

DATA = Path(__file__).resolve().parent.parent / "data" / "corrections"
GOLD = json.loads((Path(__file__).parent / "data" / "correction_gold.json").read_text())


@pytest.mark.parametrize("text,kind", [
    ("【訂正前】", "before"), ("【訂正後】", "after"),
    ("(訂正前)", "before"), ("（訂正後）", "after"),
    ("〔訂正前〕", "before"), ("[訂正後]", "after"),
    ("<訂正前>", "before"), ("《訂正後》", "after"),
    ("【 訂正前 】", "before"),
])
def test_marker_kind_recognises_bracket_styles(text, kind):
    assert marker_kind(text) == kind


@pytest.mark.parametrize("text", [
    "訂正前の数値", "当連結会計年度", "で訂正後の全文を添付", "（訂正後）全文", ""])
def test_marker_kind_ignores_other_lines(text):
    assert marker_kind(text) is None


from bsparser.correction import balance_sheet_blocks


def _pages(blocks, kind):
    return sorted({page for page, _ in blocks[kind]})


@pytest.mark.parametrize("name,before,after", [
    ("6753_sharp.pdf", [2], [2]),            # both on one page, (訂正前)
    ("652A_toggle.pdf", [2], [2]),           # partial tables with （略）
    ("8881_nisshin.pdf", [3, 4], [5, 6]),    # summary and equity tables before/after are not the balance sheet
    ("9823_mamimart.pdf", [5, 6], [7, 8]),
    ("7677_yashima.pdf", [3, 4], [5, 6]),
    ("8038_tohto.pdf", [4], [5]),
])
def test_balance_sheet_blocks_finds_the_right_pages(name, before, after):
    blocks = balance_sheet_blocks(DATA / name)
    assert _pages(blocks, "before") == before
    assert _pages(blocks, "after") == after


from bsparser.correction import find_changes

POSITIVE = [n for n, g in GOLD.items() if not n.startswith("_") and g.get("changes")]


@pytest.mark.parametrize("name", POSITIVE)
def test_find_changes_matches_the_answer_key(name):
    gold = GOLD[name]
    result = find_changes(DATA / name)
    got = sorted((c.label_norm, c.before, c.after) for c in result.changes if c.period == gold["period"])
    want = sorted((unicodedata.normalize("NFKC", l).replace(" ", ""), b, a) for l, b, a in gold["changes"])
    assert got == want
    assert result.unit == gold["unit"]
    assert all(c.period == gold["period"] for c in result.changes)  # the prior-year column did not change in these files


CROSS_CHECKED = [n for n, g in GOLD.items() if not n.startswith("_") and "changes_full" in g]


@pytest.mark.parametrize("name", CROSS_CHECKED)
def test_find_changes_matches_cross_checked_key(name):
    gold = GOLD[name]
    result = find_changes(DATA / name)
    got = sorted([c.table, c.label, c.period, c.before, c.after, c.kind] for c in result.changes)
    assert got == sorted(gold["changes_full"])
    assert result.unit == gold["unit"]


STATUS = {n: g["status"] for n, g in GOLD.items() if not n.startswith("_") and "status" in g}


@pytest.mark.parametrize("name", sorted(STATUS))
def test_status_for_files_without_a_usable_table(name):
    result = find_changes(DATA / name)
    assert result.status == STATUS[name]
    assert result.changes == []


@pytest.mark.parametrize("name", POSITIVE + CROSS_CHECKED)
def test_status_ok_when_changes_found(name):
    assert find_changes(DATA / name).status == "changes_found"
