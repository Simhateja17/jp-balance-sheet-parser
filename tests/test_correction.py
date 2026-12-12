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


import openpyxl

from bsparser.correction import check_baseline, balance_sheet_runs, _cells

MULT = {"million_yen": 1_000_000, "thousand_yen": 1_000}


def _baseline_like_specter(tmp_path, pdf_name, fix=()):
    """A workbook laid out like Specter's 'Balance sheet' export (yen, two FY columns), filled with the 訂正前
    figures, i.e. what a baseline that ignored the correction shows. Labels in `fix` get the 訂正後 figure."""
    pdf = DATA / pdf_name
    runs = balance_sheet_runs(pdf)
    before, unit, periods = _cells([s for r in runs if r["kind"] == "before" for s in r["segments"]][:2])
    after, _, _ = _cells([s for r in runs if r["kind"] == "after" for s in r["segments"]][:2])
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Balance sheet"
    ws.append(["Balance sheet (as in the source)"]); ws.append(["Amounts in JPY."]); ws.append([])
    months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    ws.append(["Line item (as printed)", "Row type"] + [f"FY {months[int(p[5:7]) - 1]}-{p[:4]}" for p in periods] + ["Notes"])
    labels = []
    for (label, n, period) in before:
        if (label, n) not in labels:
            labels.append((label, n))
    for label, n in labels:
        values = []
        for period in periods:
            source = after if label in fix else before
            v = source.get((label, n, period), (None,))[0]
            values.append(None if v is None else v * MULT[unit])
        ws.append([label, "Line"] + values + [None])
    path = tmp_path / "baseline.xlsx"
    wb.save(path)
    return path


def test_check_baseline_flags_every_mamimart_change_as_superseded(tmp_path):
    xlsx = _baseline_like_specter(tmp_path, "9823_mamimart.pdf", fix={"資産合計"})
    report = check_baseline(xlsx, [DATA / "9823_mamimart.pdf"])
    status = {(r["label"], r["before"]): r["status"] for r in report["rows"]}
    assert status[("資産合計", 103785)] == "ok"                 # already corrected in this baseline
    assert status[("負債純資産合計", 103785)] == "superseded"
    assert status[("その他", 5654)] == "superseded"              # the current-assets その他, not the other four
    assert sum(1 for s in status.values() if s == "superseded") == 15
    assert report["summary"]["superseded"] == 15


from bsparser.correction import main as correction_main


def test_cli_writes_json_and_csv_and_returns_1_when_superseded(tmp_path, capsys):
    xlsx = _baseline_like_specter(tmp_path, "9823_mamimart.pdf")
    code = correction_main([str(xlsx), str(DATA / "9823_mamimart.pdf"), "--out", str(tmp_path / "out")])
    assert code == 1  # non-zero so a pipeline can fail on outdated figures
    data = json.loads((tmp_path / "out" / "correction_check.json").read_text())
    assert data["summary"]["superseded"] == 16
    assert (tmp_path / "out" / "correction_check.csv").read_text().count("superseded") == 16
    assert "16 superseded" in capsys.readouterr().out


from bsparser.correction import correction_company, company_core


@pytest.mark.parametrize("name,core", [
    ("9823_mamimart.pdf", "マミーマートホールディングス"),
    ("6753_sharp.pdf", "シャープ"),
    ("652A_toggle.pdf", "トグルホールディングス"),
    ("6762_tdk_fulltext.pdf", "TDK"),
])
def test_correction_company(name, core):
    assert correction_company(DATA / name) == core


def test_company_core_strips_legal_forms():
    assert company_core("(株)マミーマートホールディングス (statement page)") == "マミーマートホールディングス"
    assert company_core("株 式 会 社 コ メ 兵") == "コメ兵"


def test_other_company_corrections_are_skipped_not_compared(tmp_path):
    xlsx = _baseline_like_specter(tmp_path, "9823_mamimart.pdf")
    wb = openpyxl.load_workbook(xlsx)
    cov = wb.create_sheet("Coverage")
    cov.append(["File", "Role", "Status", "Basis", "Entity (found on)"])
    cov.append(["x.pdf", "Primary", "Transcribed", "Unknown", "(株)マミーマートホールディングス (statement page)"])
    wb.save(xlsx)
    report = check_baseline(xlsx, [DATA / "9823_mamimart.pdf", DATA / "6753_sharp.pdf"])
    assert {f["status"] for f in report["files"] if "sharp" in f["file"]} == {"other_company"}
    assert report["summary"] == {"superseded": 16}


@pytest.mark.parametrize("name", POSITIVE + CROSS_CHECKED)
def test_end_to_end_every_company_every_change_flagged(tmp_path, name):
    xlsx = _baseline_like_specter(tmp_path, name)
    report = check_baseline(xlsx, [DATA / name])
    rows = [r for r in report["rows"] if r["table"] == 1]          # the stand-in baseline holds table 1
    assert rows, "no changes found"
    wrong = [(r["label"], r["status"]) for r in rows if r["status"] != "superseded" and r["kind"] == "changed"]
    assert wrong == []


# Found in the 300-notice random sample: a balance sheet the check cannot read must never be reported as unchanged.
def test_heisei_dated_balance_sheet_is_not_reported_as_unchanged():
    result = find_changes(DATA / "3878_heisei_dates.pdf")
    assert result.status == "balance_sheet_not_read"
    assert any("平成" in note for note in result.notes)


def test_image_only_balance_sheet_is_not_reported_as_unchanged():
    result = find_changes(DATA / "4206_image_tables.pdf")
    assert result.status == "balance_sheet_not_read"
    assert any("no text" in note for note in result.notes)
