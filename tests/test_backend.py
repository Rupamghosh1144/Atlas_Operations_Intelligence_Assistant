import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import pandas as pd, pytest
import backend as bk

CSV = os.path.join(os.path.dirname(__file__), "..", "sample_data", "operations_issues.csv")

def clean():
    return bk.validate_and_prepare(bk.load_issues(CSV))[0]

def test_core_metrics():
    m = bk.compute_metrics(clean())
    assert m["total"] == 84
    assert (m["open"], m["in_progress"], m["resolved"], m["closed"], m["unresolved"]) == (5, 7, 60, 12, 12)
    assert m["top_category"] == ("Access & Login", 24)
    assert m["top_team"] == ("IT Support", 34)
    assert m["avg_resolution_hours"] == 22.23
    assert m["monthly"] == {"2026-08": 25, "2026-09": 30, "2026-10": 29}
    assert m["region"]["North"] == 28

def test_missing_column():
    with pytest.raises(bk.DataError):
        bk.validate_and_prepare(pd.read_csv(CSV).drop(columns=["status"]))

def test_duplicates_removed():
    df = pd.read_csv(CSV); df = pd.concat([df, df.iloc[[0]]])
    out, w = bk.validate_and_prepare(df)
    assert len(out) == 84 and any("duplicate" in x for x in w)

def test_no_completed_avg_unavailable():
    df = clean(); df["resolution_time_hours"] = float("nan")
    assert bk.compute_metrics(df)["avg_resolution_hours"] is None

def test_report_contents():
    h = bk.generate_report_html(clean())
    for s in ["Atlas Operations Performance Report", "2026-08-02", "2026-10-31", "84", "Access & Login".replace("&", "&amp;"), "22.23", "IT Support"]:
        assert s in h

def test_empty_report_and_bad_email():
    assert bk.send_report_email("a@b.com", "")[0] is False
    assert bk.send_report_email("not-an-email", "<html>x</html>")[0] is False
    with pytest.raises(bk.DataError):
        bk.generate_report_html(None)

def test_routing():
    assert bk.route_question("How many issues are unresolved?") == "data"
    assert bk.route_question("What must happen for Critical-priority issues?") == "sop"
    assert bk.route_question("Does the SOP provide a 24/7 customer support phone number?") == "sop"
    assert bk.route_question("Who owns a Data Quality issue according to the SOP?") == "sop"
    assert bk.route_question("Which team received the most issues?") == "data"

def test_pdf_and_filtered_count():
    assert bk.generate_report_pdf(clean()).startswith(b"%PDF")
    df = clean()
    n = int((df.priority == "Critical").sum())
    assert bk.answer_data_question("How many Critical issues?", df).startswith(f"{n} issue")
    assert bk.route_question("Which team handles Data Quality issues?") == "sop"
