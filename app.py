"""Atlas Operations Intelligence Assistant - Gradio UI.  Run: python app.py"""
import html
import gradio as gr
import backend as bk

CSS = """
.gradio-container{max-width:1100px!important;margin:auto!important;padding-bottom:100px!important}
#hero{background:#12355B;border-radius:14px;padding:22px 26px;border-bottom:5px solid #F2A900}
#hero h1,#hero p{color:#fff!important;margin:0}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px}
.kpi{border:1px solid var(--border-color-primary);border-left:4px solid #F2A900;border-radius:8px;padding:10px 12px}
.kpi b{display:block;font-size:22px}
#report{background:#fff;border-radius:10px;padding:18px;max-height:520px;overflow:auto}
#report *:not(th){color:#1f2937}
#fab{position:fixed!important;left:22px;bottom:22px;width:62px!important;min-width:62px!important;height:62px;
 border-radius:50%!important;font-size:26px;z-index:1001;background:#12355B!important;color:#fff!important;
 border:3px solid #F2A900!important}
#chat{position:fixed!important;left:22px;bottom:96px;width:min(400px,calc(100vw - 44px))!important;
 min-width:0!important;max-height:calc(100vh - 120px);overflow:auto;z-index:1000;padding:12px;border-radius:16px;
 background:var(--background-fill-primary);border:1px solid var(--border-color-primary);
 box-shadow:0 12px 40px rgba(0,0,0,.3)}
"""
SUGGESTIONS = ["How many issues are unresolved?", "Average resolution time?",
               "What must happen for Critical issues?"]


def kpis(df):
    if df is None:
        return "<p>Upload the issue records to see the key metrics.</p>"
    m = bk.compute_metrics(df)
    avg = "n/a" if m["avg_resolution_hours"] is None else f"{m['avg_resolution_hours']} h"
    items = {"Total issues": m["total"], "Open": m["open"], "In Progress": m["in_progress"],
             "Resolved": m["resolved"], "Closed": m["closed"], "Unresolved": m["unresolved"],
             "Avg. resolution": avg, "Top category": m["top_category"][0], "Busiest team": m["top_team"][0]}
    return "<div class='kpis'>" + "".join(
        f"<div class='kpi'>{k}<b>{html.escape(str(v))}</b></div>" for k, v in items.items()) + "</div>"


def load_data(file):
    """Also clears any report built from the previous dataset."""
    df, status = None, "Upload a CSV or Excel file."
    if file:
        try:
            df, warns = bk.validate_and_prepare(bk.load_issues(getattr(file, "name", file)))
            status = "✅ Data loaded and validated.\n" + bk.overview(df, warns)
        except Exception as e:
            status = f"❌ {e}"
    return df, status, kpis(df), "", None, ""


def load_sop(file):
    if not file:
        bk._FAISS["store"] = None
        return "Upload a PDF or TXT document."
    try:
        return "✅ " + bk.build_vectorstore(getattr(file, "name", file))
    except Exception as e:
        return f"❌ Could not process the document: {e}"


def make_report(df):
    try:
        page = bk.generate_report_html(df)
        body = page.split("<body", 1)[1].split(">", 1)[1].rsplit("</body>", 1)[0]
        return body, bk.save_report_pdf(df), "✅ Report ready. Download the PDF or email it."
    except Exception as e:
        return "", None, f"❌ {e}"


def send(recipient, df):
    """Builds both formats from the current dataset, then calls n8n."""
    try:
        page, pdf = bk.generate_report_html(df), bk.generate_report_pdf(df)
    except Exception as e:
        return f"❌ {e}"
    ok, msg = bk.send_report_email(recipient, page, pdf_bytes=pdf)
    return ("✅ " if ok else "❌ ") + msg


def chat(question, history, df):
    history = history or []
    question = (question or "").strip()
    if not question:
        yield history, ""
        return
    history = history + [{"role": "user", "content": question},
                         {"role": "assistant", "content": "Thinking…"}]
    yield history, ""
    for partial in bk.stream_answer(question, df):
        history[-1] = {"role": "assistant", "content": partial}
        yield history, ""


with gr.Blocks(title="Atlas Operations Intelligence", css=CSS,
               theme=gr.themes.Soft(primary_hue="blue", neutral_hue="slate")) as demo:
    gr.HTML("<div id='hero'><h1>Atlas Operations Intelligence</h1>"
            "<p>Northstar Systems issue metrics, SOP answers and reports</p></div>")
    df_state = gr.State(None)
    opened = gr.State(False)

    with gr.Tab("Data and documents"):
        with gr.Row():
            with gr.Column():
                data_file = gr.File(label="Issue records (CSV/Excel)", file_types=[".csv", ".xlsx", ".xls"])
                data_status = gr.Textbox(label="Data status", lines=8)
            with gr.Column():
                sop_file = gr.File(label="SOP document (PDF/TXT)", file_types=[".pdf", ".txt"])
                sop_status = gr.Textbox(label="SOP status", lines=3)
        cards = gr.HTML(kpis(None))
    with gr.Tab("Report and email"):
        gen = gr.Button("Generate report", variant="primary")
        pdf_file = gr.File(label="Download PDF report", interactive=False)
        preview = gr.HTML(elem_id="report")
        with gr.Row():
            email = gr.Textbox(label="Recipient email", scale=4)
            send_btn = gr.Button("Send email with PDF", scale=1)
        feedback = gr.Textbox(label="Status")

    fab = gr.Button("💬", elem_id="fab")
    with gr.Column(visible=False, elem_id="chat") as panel:
        gr.Markdown("### Ask Atlas")
        bot = gr.Chatbot(type="messages", height=340, show_label=False,
                         placeholder="Ask about issue numbers or SOP procedures.")
        for text in SUGGESTIONS:
            chip = gr.Button(text, size="sm")
            chip.click(chat, [chip, bot, df_state], [bot, gr.State()])
        box = gr.Textbox(show_label=False, placeholder="Type a question and press Enter")
        with gr.Row():
            ask_btn = gr.Button("Send", variant="primary")
            clear = gr.Button("Clear chat")

    fab.click(lambda o: (not o, gr.update(visible=not o), "✕" if not o else "💬"),
              opened, [opened, panel, fab])
    box.submit(chat, [box, bot, df_state], [bot, box])
    ask_btn.click(chat, [box, bot, df_state], [bot, box])
    clear.click(lambda: [], None, bot)
    data_file.change(load_data, data_file, [df_state, data_status, cards, preview, pdf_file, feedback])
    sop_file.change(load_sop, sop_file, sop_status)
    gen.click(make_report, df_state, [preview, pdf_file, feedback])
    send_btn.click(send, [email, df_state], feedback)

if __name__ == "__main__":
    demo.queue().launch()
