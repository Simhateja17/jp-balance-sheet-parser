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
