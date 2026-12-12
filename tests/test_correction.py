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
