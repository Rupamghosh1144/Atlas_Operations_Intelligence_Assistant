"""Atlas Operations Intelligence - backend logic.

Sections: 1) data loading/validation  2) pandas metrics  3) HTML report
          4) RAG over the SOP          5) question routing  6) n8n email
Rule: ALL numbers come from pandas. The LLM only explains SOP text.
"""
from __future__ import annotations
import os, re, html, io, base64, time, tempfile
from datetime import datetime
import pandas as pd
import requests
from dotenv import load_dotenv

load_dotenv()

REQUIRED_COLUMNS = ["issue_id", "reported_at", "region", "team", "issue_category",
                    "priority", "status", "resolution_time_hours", "issue_description"]
VALID_STATUS = ["Open", "In Progress", "Resolved", "Closed"]
VALID_PRIORITY = ["Low", "Medium", "High", "Critical"]
UNRESOLVED = ["Open", "In Progress"]
COMPLETED = ["Resolved", "Closed"]


class DataError(Exception):
    """Raised with a user-friendly message when data cannot be used."""


# ---------------------------------------------------------------- 1. LOAD + VALIDATE
def load_issues(path: str | None) -> pd.DataFrame:
    if not path:
        raise DataError("No issue file uploaded. Please upload a CSV or Excel file.")
    try:
        if path.lower().endswith((".xlsx", ".xls")):
            df = pd.read_excel(path)
        elif path.lower().endswith(".csv"):
            df = pd.read_csv(path)
        else:
            raise DataError("Unsupported file type. Upload a .csv, .xlsx or .xls file.")
    except DataError:
        raise
    except Exception as e:
        raise DataError(f"Could not read the file: {e}")
    if df.empty:
        raise DataError("The uploaded file contains no rows.")
    return df


def validate_and_prepare(df: pd.DataFrame):
    """Returns (clean_df, warnings). Raises DataError for fatal problems."""
    df = df.copy()
    df.columns = [str(c).strip() for c in df.columns]
    missing = [c for c in REQUIRED_COLUMNS if c not in df.columns]
    if missing:
        raise DataError(f"Missing required column(s): {', '.join(missing)}")
    warnings = []
    for c in ["issue_id", "region", "team", "issue_category", "priority", "status"]:
        df[c] = df[c].astype("string").str.strip()

    # issue_id: drop blanks, drop duplicates (one row = one issue)
    blank = df["issue_id"].isna() | (df["issue_id"] == "")
    if blank.any():
        warnings.append(f"{int(blank.sum())} row(s) with missing issue_id were excluded.")
        df = df[~blank]
    dups = df["issue_id"].duplicated(keep="first")
    if dups.any():
        warnings.append(f"{int(dups.sum())} duplicate issue_id row(s) removed: "
                        f"{', '.join(df.loc[dups, 'issue_id'].tolist()[:5])}")
        df = df[~dups]

    # dates
    df["reported_at"] = pd.to_datetime(df["reported_at"], errors="coerce")
    bad_date = df["reported_at"].isna()
    if bad_date.any():
        warnings.append(f"{int(bad_date.sum())} row(s) with invalid reported_at were excluded.")
        df = df[~bad_date]

    # status / priority validity
    bad_status = ~df["status"].isin(VALID_STATUS)
    if bad_status.any():
        warnings.append(f"{int(bad_status.sum())} row(s) with invalid status were excluded.")
        df = df[~bad_status]
    bad_pri = ~df["priority"].isin(VALID_PRIORITY)
    if bad_pri.any():
        warnings.append(f"{int(bad_pri.sum())} row(s) with invalid priority were excluded.")
        df = df[~bad_pri]

    # resolution time: numeric, keep NaN for blanks (never fill with 0)
    raw = df["resolution_time_hours"]
    num = pd.to_numeric(raw, errors="coerce")
    malformed = raw.notna() & num.isna()
    negative = num < 0
    if malformed.any():
        warnings.append(f"{int(malformed.sum())} non-numeric resolution_time_hours value(s) ignored.")
    if negative.any():
        warnings.append(f"{int(negative.sum())} negative resolution_time_hours value(s) ignored.")
        num = num.mask(negative)
    df["resolution_time_hours"] = num

    comp_missing = df["status"].isin(COMPLETED) & df["resolution_time_hours"].isna()
    if comp_missing.any():
        warnings.append(f"{int(comp_missing.sum())} completed issue(s) have no valid resolution time "
                        "and are excluded from the average.")
    if df.empty:
        raise DataError("No valid rows remain after validation.")
    return df.reset_index(drop=True), warnings


def overview(df: pd.DataFrame, warnings: list[str]) -> str:
    lines = [f"Rows: {len(df)} | Columns: {', '.join(df.columns)}",
             f"Reporting period: {df.reported_at.min():%Y-%m-%d} to {df.reported_at.max():%Y-%m-%d}",
             f"Categories: {', '.join(sorted(df.issue_category.unique()))}",
             f"Teams: {', '.join(sorted(df.team.unique()))}",
             f"Regions: {', '.join(sorted(df.region.unique()))}",
             f"Priorities: {', '.join(sorted(df.priority.unique()))}",
             f"Statuses: {', '.join(sorted(df.status.unique()))}",
             f"Blank resolution times: {int(df.resolution_time_hours.isna().sum())} (expected for unresolved)"]
    lines += [f"WARNING: {w}" for w in warnings]
    return "\n".join(lines)


# ---------------------------------------------------------------- 2. METRICS (pandas)
def compute_metrics(df: pd.DataFrame) -> dict:
    status = df["status"].value_counts()
    cat = df["issue_category"].value_counts()
    team = df["team"].value_counts()
    done = df[df["status"].isin(COMPLETED) & df["resolution_time_hours"].notna()]
    avg = round(float(done["resolution_time_hours"].mean()), 2) if len(done) else None
    monthly = df.groupby(df["reported_at"].dt.to_period("M")).size()
    monthly.index = monthly.index.astype(str)
    region = df["region"].value_counts()
    return {
        "period_start": df["reported_at"].min().strftime("%Y-%m-%d"),
        "period_end": df["reported_at"].max().strftime("%Y-%m-%d"),
        "total": int(df["issue_id"].nunique()),
        "open": int(status.get("Open", 0)),
        "in_progress": int(status.get("In Progress", 0)),
        "resolved": int(status.get("Resolved", 0)),
        "closed": int(status.get("Closed", 0)),
        "unresolved": int(status.get("Open", 0) + status.get("In Progress", 0)),
        "top_category": (cat.idxmax(), int(cat.max())),
        "top_team": (team.idxmax(), int(team.max())),
        "avg_resolution_hours": avg,
        "avg_basis_count": int(len(done)),
        "monthly": {k: int(v) for k, v in monthly.items()},
        "region": {k: int(v) for k, v in region.items()},
        "categories": {k: int(v) for k, v in cat.items()},
        "teams": {k: int(v) for k, v in team.items()},
    }


def fmt_avg(m: dict) -> str:
    return (f"{m['avg_resolution_hours']} hours" if m["avg_resolution_hours"] is not None
            else "Unavailable (no completed issues with valid resolution times)")


# ---------------------------------------------------------------- 3. HTML REPORT
def build_findings(m: dict) -> list[str]:
    f = []
    cat, cn = m["top_category"]; team, tn = m["top_team"]
    f.append(f"{cat} was the most frequently reported category with {cn} of {m['total']} issues "
             f"({cn / m['total']:.1%}).")
    f.append(f"{team} is associated with the highest recorded workload ({tn} issues). "
             "This reflects volume, not lower efficiency.")
    f.append(f"{m['unresolved']} issues ({m['unresolved'] / m['total']:.1%}) remain unresolved "
             f"({m['open']} Open, {m['in_progress']} In Progress).")
    if m["avg_resolution_hours"] is not None:
        f.append(f"Average resolution time is {m['avg_resolution_hours']} hours across "
                 f"{m['avg_basis_count']} completed issues; unresolved issues are excluded.")
    if len(m["monthly"]) > 1:
        peak = max(m["monthly"], key=m["monthly"].get)
        f.append(f"Issue volume peaked in {peak} ({m['monthly'][peak]} issues).")
    top_region = max(m["region"], key=m["region"].get)
    f.append(f"{top_region} region recorded the most issues ({m['region'][top_region]}).")
    return f


def generate_report_html(df: pd.DataFrame | None) -> str:
    """Independent of chat history: uses only the current dataset."""
    if df is None or len(df) == 0:
        raise DataError("Cannot generate a report: no valid operational data loaded.")
    m = compute_metrics(df)
    e = html.escape
    rows = lambda d: "".join(f"<tr><td style='padding:6px;border:1px solid #ddd'>{e(str(k))}</td>"
                             f"<td style='padding:6px;border:1px solid #ddd;text-align:right'>{v}</td></tr>"
                             for k, v in d.items())
    th = "style='padding:6px;border:1px solid #ddd;background:#1f3a5f;color:#fff;text-align:left'"
    findings = "".join(f"<li style='margin-bottom:6px'>{e(x)}</li>" for x in build_findings(m))
    return f"""<html><body style="font-family:Arial,sans-serif;color:#222;max-width:700px;margin:auto">
<h1 style="color:#1f3a5f">Atlas Operations Performance Report</h1>
<p><b>Reporting Period:</b> {m['period_start']} to {m['period_end']}<br>
<b>Generated:</b> {datetime.now():%Y-%m-%d %H:%M}</p>
<h2>Total Reported Issues</h2><p style="font-size:28px;margin:0"><b>{m['total']}</b></p>
<h2>Issue Status Summary</h2>
<table style="border-collapse:collapse;width:100%"><tr><th {th}>Status</th><th {th}>Count</th></tr>
{rows({'Open': m['open'], 'In Progress': m['in_progress'], 'Resolved': m['resolved'], 'Closed': m['closed'], 'Total Unresolved (Open + In Progress)': m['unresolved']})}
</table>
<h2>Leading Issue Category</h2><p>{e(m['top_category'][0])} ({m['top_category'][1]} issues)</p>
<h2>Team Workload</h2><p>{e(m['top_team'][0])} has the highest number of reported issues ({m['top_team'][1]})</p>
<h2>Average Resolution Time</h2><p>{e(fmt_avg(m))} <br><small>Calculated only from Resolved and Closed issues with valid resolution times.</small></p>
<h2>Monthly Issue Counts</h2>
<table style="border-collapse:collapse;width:100%"><tr><th {th}>Month</th><th {th}>Issues</th></tr>{rows(m['monthly'])}</table>
<h2>Region-wise Issue Counts</h2>
<table style="border-collapse:collapse;width:100%"><tr><th {th}>Region</th><th {th}>Issues</th></tr>{rows(m['region'])}</table>
<h2>Business Findings</h2><ul>{findings}</ul>
<hr><small>Fictional Northstar Systems data. Generated by Atlas Operations Intelligence Assistant.</small>
</body></html>"""


# ---------------------------------------------------------------- 4. RAG
_FAISS = {"store": None}


def extract_text(path: str) -> str:
    if path.lower().endswith(".pdf"):
        from pypdf import PdfReader
        return "\n".join((p.extract_text() or "") for p in PdfReader(path).pages)
    if path.lower().endswith(".txt"):
        with open(path, encoding="utf-8", errors="ignore") as fh:
            return fh.read()
    raise DataError("Unsupported document type. Upload a .pdf or .txt file.")


_EMB = {}


def build_vectorstore(path: str) -> str:
    _FAISS["store"] = None  # never answer from a previous document
    if not path:
        raise DataError("No SOP document uploaded. Please upload a PDF or TXT file.")
    text = extract_text(path).strip()
    if not text:
        raise DataError("No text could be extracted from the document (scanned PDF?).")
    from langchain_text_splitters import RecursiveCharacterTextSplitter
    from langchain_community.vectorstores import FAISS
    from langchain_huggingface import HuggingFaceEmbeddings
    chunks = RecursiveCharacterTextSplitter(chunk_size=700, chunk_overlap=120).split_text(text)
    emb = _EMB.get("m") or HuggingFaceEmbeddings(model_name="sentence-transformers/all-MiniLM-L6-v2")  # local
    _EMB["m"] = emb
    _FAISS["store"] = FAISS.from_texts(chunks, emb)
    return f"SOP processed: {len(chunks)} chunks embedded and stored in FAISS."


RAG_PROMPT = """You are the Atlas Operations assistant. Answer ONLY using the SOP context below.
If the answer is not in the context, reply exactly: "I cannot verify this from the uploaded SOP."
Never invent escalation rules, phone numbers, deadlines or procedures. Do not state issue counts.

SOP context:
{context}

Question: {question}
Answer:"""


def stream_sop_answer(question: str):
    """Yields the answer piece by piece."""
    if _FAISS["store"] is None:
        yield "Please upload the SOP document first."
        return
    key = os.getenv("DEEPSEEK_API_KEY")
    if not key:
        yield "DEEPSEEK_API_KEY is not configured. Add it to your .env file."
        return
    try:
        docs = _FAISS["store"].similarity_search(question, k=4)
        context = "\n---\n".join(d.page_content for d in docs)
        from langchain_openai import ChatOpenAI
        llm = ChatOpenAI(model=os.getenv("DEEPSEEK_MODEL", "deepseek-chat"), api_key=key,
                         base_url=os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com"),
                         temperature=0, timeout=60)
        for chunk in llm.stream(RAG_PROMPT.format(context=context, question=question)):
            yield chunk.content
    except Exception as e:
        yield f"\n\nThe language model request failed: {e}"


# ---------------------------------------------------------------- 5. ROUTING
SOP_WORDS = r"sop|escalat|procedure|policy|responsib|who owns|owner|own[s]? |priority (level|definition|guidance)|define|definition|routing|route|respons(e)? target|phone|contact|24/7|handled by|which team is responsible|must happen|what should|how (do|should)"
DATA_WORDS = r"how many|count|total|number of|average|mean|resolution time|most frequent|most common|highest|which team (received|has|got)|month|region|unresolved|open|in progress|resolved|closed|breakdown|trend|compare"


def route_question(q: str) -> str:
    ql = q.lower()
    if re.search(r"which team (handles|should|owns)|who (handles|should)|response (time|target)|what (should|happens)|how (do|should)|defin", ql):
        return "sop"
    sop = bool(re.search(SOP_WORDS, ql))
    data = bool(re.search(DATA_WORDS, ql))
    if re.search(r"responsible|owns?\b|owner|escalat|procedure|policy|sop|phone|24/7|priority (level|definition)", ql):
        return "sop"
    if data:
        return "data"
    return "sop" if sop else "data"


def answer_data_question(q: str, df: pd.DataFrame | None) -> str:
    if df is None:
        return "Please upload a valid operations issue file first."
    m = compute_metrics(df); ql = q.lower()
    if re.search(r"how many|count|number of", ql):
        sub, used = df, []
        for col in ["priority", "region", "team", "issue_category", "status"]:
            hit = [v for v in df[col].unique() if re.search(rf"\b{re.escape(v.lower())}\b", ql)]
            if hit:
                sub = sub[sub[col].isin(hit)]
                used.append((col, " or ".join(hit)))
        # status-only questions are handled by the rules below
        if any(c != "status" for c, _ in used):
            if "unresolved" in ql:
                sub = sub[sub["status"].isin(UNRESOLVED)]
                used.append(("status", "unresolved"))
            return f"{len(sub)} issue(s) match " + ", ".join(f"{c} = {v}" for c, v in used) + "."
    if "average" in ql or "resolution time" in ql or "mean" in ql:
        return (f"Average resolution time: {fmt_avg(m)}. Based on {m['avg_basis_count']} Resolved/Closed issues "
                "with valid values; unresolved issues are excluded because they have no resolution time yet.")
    if "unresolved" in ql:
        return f"Unresolved issues: {m['unresolved']} ({m['open']} Open + {m['in_progress']} In Progress)."
    if "in progress" in ql:
        return f"In Progress issues: {m['in_progress']}."
    if re.search(r"\bopen\b", ql):
        return f"Open issues: {m['open']}."
    if "resolved or closed" in ql or "completed" in ql:
        return f"Completed issues: {m['resolved'] + m['closed']} ({m['resolved']} Resolved + {m['closed']} Closed)."
    if "resolved" in ql:
        return f"Resolved issues: {m['resolved']}."
    if "closed" in ql:
        return f"Closed issues: {m['closed']}."
    if "categor" in ql:
        return f"Most frequent category: {m['top_category'][0]} ({m['top_category'][1]} issues). All: {m['categories']}"
    if "team" in ql:
        return (f"Team with the highest issue count: {m['top_team'][0]} ({m['top_team'][1]} issues). "
                f"All: {m['teams']}. (This is workload volume, not efficiency.)")
    if "month" in ql or "trend" in ql:
        return f"Monthly issue counts: {m['monthly']}"
    if "region" in ql:
        return f"Region-wise issue counts: {m['region']}"
    if "status" in ql or "breakdown" in ql:
        return (f"Open {m['open']}, In Progress {m['in_progress']}, Resolved {m['resolved']}, "
                f"Closed {m['closed']}; unresolved {m['unresolved']}.")
    return (f"Total reported issues: {m['total']} ({m['period_start']} to {m['period_end']}). "
            f"Status: Open {m['open']}, In Progress {m['in_progress']}, Resolved {m['resolved']}, Closed {m['closed']}.")


def stream_answer(q: str, df: pd.DataFrame | None):
    """Routes the question and yields the growing answer for the chat window."""
    if route_question(q) == "sop":
        text, source = "", "Source: operations SOP"
        for piece in stream_sop_answer(q):
            text += piece
            yield text
    else:
        text, source = "", "Source: issue records (pandas)"
        for piece in re.split(r"(\s+)", answer_data_question(q, df)):
            text += piece
            time.sleep(0.01)
            yield text
    yield f"{text}\n\n*{source}*"


# ---------------------------------------------------------------- 6. PDF REPORT
def generate_report_pdf(df: pd.DataFrame | None) -> bytes:
    """Same pandas metrics as the HTML report, laid out as an A4 PDF."""
    if df is None or len(df) == 0:
        raise DataError("Cannot generate a PDF: no valid operational data loaded.")
    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Table, TableStyle
    m, css, e = compute_metrics(df), getSampleStyleSheet(), html.escape
    P = lambda t, st="BodyText": Paragraph(t, css[st])

    def table(head, data):
        t = Table([head] + [[k, str(v)] for k, v in data.items()], colWidths=[330, 120])
        t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#12355B")),
                               ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                               ("GRID", (0, 0), (-1, -1), .5, colors.HexColor("#CBD5E1"))]))
        return t

    story = [P("Atlas Operations Performance Report", "Title"),
             P(f"Reporting period: {m['period_start']} to {m['period_end']}"),
             P("Summary", "Heading2"),
             table(["Metric", "Value"], {
                 "Total reported issues": m["total"], "Open": m["open"],
                 "In Progress": m["in_progress"], "Resolved": m["resolved"], "Closed": m["closed"],
                 "Total unresolved": m["unresolved"],
                 "Leading category": f"{m['top_category'][0]} ({m['top_category'][1]})",
                 "Highest team workload": f"{m['top_team'][0]} ({m['top_team'][1]})",
                 "Avg. resolution time": fmt_avg(m) if m["avg_resolution_hours"] is not None else "Unavailable"}),
             P("Monthly issue counts", "Heading2"), table(["Month", "Issues"], m["monthly"]),
             P("Region-wise issue counts", "Heading2"), table(["Region", "Issues"], m["region"]),
             P("Business findings", "Heading2")]
    story += [P("• " + e(x)) for x in build_findings(m)]
    buf = io.BytesIO()
    SimpleDocTemplate(buf, title="Atlas Operations Performance Report").build(story)
    return buf.getvalue()


def save_report_pdf(df) -> str:
    path = os.path.join(tempfile.mkdtemp(), "Atlas_Operations_Report.pdf")
    with open(path, "wb") as fh:
        fh.write(generate_report_pdf(df))
    return path


# ---------------------------------------------------------------- 7. n8n EMAIL
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")


def send_report_email(recipient: str, report_html: str | None, title="Atlas Operations Performance Report",
                      pdf_bytes: bytes | None = None):
    """Returns (ok, message). Validates locally too, then trusts n8n's real response."""
    if not report_html or not report_html.strip():
        return False, "Report is empty. Generate the report first."
    if not recipient or not EMAIL_RE.match(recipient.strip()):
        return False, "Invalid recipient email address."
    url = os.getenv("N8N_WEBHOOK_URL")
    if not url:
        return False, "N8N_WEBHOOK_URL is not configured in .env."
    headers = {"X-Atlas-Token": os.getenv("N8N_WEBHOOK_TOKEN", "")}
    payload = {"recipient": recipient.strip(), "report_title": title, "html_report": report_html}
    if pdf_bytes:
        payload["pdf_base64"] = base64.b64encode(pdf_bytes).decode()
        payload["pdf_filename"] = "Atlas_Operations_Report.pdf"
    try:
        r = requests.post(url, json=payload, headers=headers, timeout=30)
    except requests.RequestException as e:
        return False, f"Could not reach n8n: {e}"
    try:
        body = r.json()
    except ValueError:
        body = {"message": r.text[:200]}
    if not isinstance(body, dict):
        body = {}
    if r.ok and body.get("status") == "success":
        return True, body.get("message", f"Report sent to {recipient}.")
    return False, body.get("message", f"n8n did not confirm delivery (HTTP {r.status_code}).")
