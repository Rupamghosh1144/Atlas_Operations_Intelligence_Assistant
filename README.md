# Atlas Operations Intelligence Assistant (Northstar Systems – fictional)

AI assistant that (1) answers SOP questions with RAG (LangChain + DeepSeek + FAISS + local embeddings),
(2) calculates issue metrics with pandas, (3) builds a fixed-format HTML report, and (4) emails it via an n8n webhook.

## 15-Minute Video Explanation
<PASTE YOUR YOUTUBE / DRIVE LINK HERE>

## Business Problem
Northstar Operations managers keep issue records in CSV/Excel and procedures in PDFs. They calculate metrics by hand,
search documents manually, and risk wrong numbers or invented procedures from generic chatbots. Atlas combines pandas
(accurate numbers), RAG (SOP-grounded answers) and n8n (automatic report email) to solve this.
Target users: Operations Manager, IT Support Manager, Team Leads, Analysts, Regional Managers, Stakeholders.

## Architecture
```
Gradio ─► Question router ─► pandas (counts, averages)   ─► Answer
                         └─► RAG: PDF→chunks→embeddings→FAISS→DeepSeek ─► Answer
Uploaded CSV ─► validate ─► HTML report ─► POST JSON ─► n8n Webhook ─► IF valid? ─► Send Email ─► Respond OK
                                                                          └ else ─► Respond error
```
Files: `app.py` (UI) · `backend.py` (validation, pandas, report, RAG, routing, webhook) · `tests/` · `sample_data/`

## Setup
1. Python 3.10–3.12: `python -m venv venv` then activate it (`venv\Scripts\activate` on Windows, `source venv/bin/activate` on Mac/Linux)
2. `pip install -r requirements.txt`
3. Copy `.env.example` to `.env`; add your DeepSeek key (https://platform.deepseek.com) and the n8n webhook URL
4. `python app.py` → open http://127.0.0.1:7860
5. Tests: `pytest -q tests`

## n8n configuration
Install: `npx n8n` (needs Node 18+) → open http://localhost:5678. Create workflow with 4 nodes:
1. **Webhook**: Method POST, Path `atlas-send-report`, Response = "Using 'Respond to Webhook' node".
   Test URL: `/webhook-test/atlas-send-report`; Production URL (workflow Active): `/webhook/atlas-send-report`.
2. **IF** (all conditions AND), reading `{{$json.body...}}`:
   - `{{ $json.body.recipient }}` matches regex `^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$`
   - `{{ $json.body.html_report }}` is not empty
   - (optional) `{{ $json.headers['x-atlas-token'] }}` equals your token
3. **Send Email** (true branch): SMTP credential (Gmail: smtp.gmail.com, port 465, SSL, App Password).
   To: `{{ $json.body.recipient }}` · Subject: `{{ $json.body.report_title }}` · Email format: HTML · HTML: `{{ $json.body.html_report }}`
4. **Respond to Webhook** ×2: after Send Email → JSON `{"status":"success","message":"Report emailed successfully."}`;
   on the false branch → code 400, JSON `{"status":"error","message":"Invalid recipient or empty report."}`.

### PDF attachment (required for the PDF email)
Insert a **Convert to File** node between IF (true) and Send Email:
- Operation: *Move Base64 String to File*; Base64 Input Field: `body.pdf_base64`
- Put Output File in Field: `data`; option File Name: `{{ $json.body.pdf_filename }}`; MIME Type: `application/pdf`

In **Send Email**, add option *Attachments* = `data`, and change To / Subject / HTML to read from the Webhook node, e.g.
`{{ $('Webhook').item.json.body.recipient }}` (same pattern for `report_title` and `html_report`).
In the IF node also check that `{{ $json.body.pdf_base64 }}` is not empty.

## Features
Floating chat (bottom-left) with streaming replies and session history, KPI cards, PDF download, HTML email with PDF attached.
Chat history is cleared when the page is reloaded.

## Example questions
Data: How many issues are unresolved? · Which category was most frequent? · Which team received the most issues? · Average resolution time? · Issues by month?
SOP: What must happen for Critical-priority issues? · Who owns a Data Quality issue? · Does the SOP give a 24/7 support number? (answer: cannot be verified)

## Expected results (sample data)
84 issues · Open 5 / In Progress 7 / Resolved 60 / Closed 12 · Unresolved 12 · Top category Access & Login (24) ·
Top team IT Support (34) · Avg resolution 22.23 h (72 completed issues) · Aug 25 / Sep 30 / Oct 29 · North 28, West 19, East 19, South 18.

## Screenshots (in `screenshots/`)
01_app_interface.png · 02_sop_answer.png · 03_operations_analysis.png · 04_html_report.png ·
05_n8n_workflow.png · 06_n8n_execution.png · 07_email_received.png · 08_error_handling.png

## Test cases (all verified)
SOP routing/priority answer · Critical escalation · 24/7 number → "cannot verify" · total count 84 · status breakdown ·
top category/team · average 22.23 h · monthly/region counts · valid email sent · invalid email blocked ·
empty report blocked · missing column → validation error (see `pytest -q tests` for the automated ones).

## Security
No secrets in code. `.env` is git-ignored; only `.env.example` is committed.

## Known limitations
Keyword-based router; one SOP at a time; vector store in memory; n8n must be running locally; no forecasting or ticket editing.


## Demo Video
Watch the project demo here: https://drive.google.com/file/d/1iOrW-vwy_EF4tDkaL0VIWqBHajxPbXFl/view?usp=drive_link

## Language model used
This project calls its language model through an OpenAI-compatible API, configured in `.env`.
Model used in the demo: [write the real one, e.g. DeepSeek, or the OpenRouter model name]