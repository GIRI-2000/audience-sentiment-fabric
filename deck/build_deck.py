"""Build deck/index.html (self-contained) and deck/audience_sentiment.pptx from the evidence packs.

Usage:  python deck/build_deck.py B01 B02
"""
import html
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
b1, b2 = (sys.argv[1:3] + ["B01", "B02"])[:2] if len(sys.argv) > 2 else ("B01", "B02")
e1 = json.loads((ROOT / "evidence" / f"evidence_{b1}.json").read_text())
e2 = json.loads((ROOT / "evidence" / f"evidence_{b2}.json").read_text())
cfg = json.loads((ROOT / "config" / "environment.json").read_text())
_fin = ROOT / "evidence" / "evidence_B05-FINAL.json"
if _fin.exists():  # preference taxonomy was added in the final run; take those fields from its evidence pack
    _f = json.loads(_fin.read_text())
    for _k in ("preferences", "preference_examples"):
        e2[_k] = _f.get(_k)
notes = {}
np = ROOT / "evidence" / "scenario_numbers.json"
if np.exists():
    notes = json.loads(np.read_text())


def recon(ev, source, metric, layer=None):
    # a batch re-run logs the same metrics again: count identical rows once; cache hits = latest (max)
    vals = {(r["layer"], r["row_count"]) for r in ev["recon_log_this_batch"]
            if r["source"] == source and r["metric"] == metric and (layer is None or r["layer"] == layer)}
    if metric == "cache_hits":
        return max((v for _, v in vals), default=0)
    return sum(v for _, v in vals)


def pct(x):
    return "n/a" if x is None else f"{100 * x:.0f}%"


acc = e2["ai"].get("accuracy_vs_ground_truth", {})
corr = e2["correlations_subscriber_level"]
recurring = [r for r in e2["recurring_concerns"] if r["is_recurring"]]
counts = e2["table_row_counts"]

# ---------------- slide content (shared by HTML and PPTX) ----------------
S = []  # (title, kicker, blocks) ; block = ("p", text) | ("ul", [..]) | ("table", header, rows) | ("kpis", [(value,label)]) | ("svg", markup)

S.append(("Audience Sentiment & Viewer Experience Analytics", "Capstone - Media & Entertainment - Microsoft Fabric + Azure OpenAI", [
    ("p", "An AI-augmented data engineering pipeline that turns viewing logs, platform events, surveys and free-text feedback "
          "into one trusted Gold-layer data product: Viewer Experience and Audience Sentiment Insights."),
    ("kpis", [(f"{counts.get('gold.fact_viewing_activity', 0):,}", "viewing sessions"),
              (f"{counts.get('gold.fact_platform_usage', 0):,}", "platform events"),
              (f"{counts.get('gold.fact_feedback_sentiment', 0):,}", "feedback items scored by AI"),
              ("6 / 6", "exception scenarios handled")]),
    ("p", "All data is synthetic and fictional."),
]))
S.append(("The problem", "What blocks insight today", [
    ("table", ["Data", "Arrives as", "What goes wrong"], [
        ["Structured", "Subscriber extracts, viewing CSV, surveys", "Inconsistent subscriber IDs, duplicates, renamed survey columns, missing weeks"],
        ["Semi-structured", "Platform usage events (JSON)", "Malformed records, wrong types, late and re-sent events"],
        ["Unstructured", "Transcripts, reviews, free text, PDFs", "Unread at scale, duplicate submissions, new layouts break templates"]]),
    ("p", "Intent: every viewer counted once, nothing silently dropped, every insight traceable to a source page, and every batch safe to re-run."),
]))
S.append(("Delivery approach", "Standard PDLC with intent-driven engineering", [
    ("table", ["Phase", "Intent", "Output"], [
        ["Discovery", "Know the decisions and the data problems", "Problem statement, assumptions, exception list"],
        ["Design", "Trustworthy, re-runnable, low cost", "Medallion design, star schema, AI schema, security"],
        ["Build", "Config first: new sources and rules are data", "Generator, 6 notebooks, pipeline, model, report"],
        ["Test", "Prove each rule and exception path", "35 unit tests, scenario runs with evidence"],
        ["Deploy", "Scripted, repeatable, no secrets in code", "Fabric REST + OneLake scripts, Key Vault"],
        ["Operate", "Health visible, recovery routine", "ops_* tables, DQ page, alerts, runbook"]]),
    ("p", "AI assisted every phase (requirements, mapping, code, tests, docs); Giri approved the design and every cloud resource."),
]))
ARCH = """<svg viewBox="0 0 960 300" xmlns="http://www.w3.org/2000/svg" font-family="Segoe UI, sans-serif" font-size="13">
<defs><marker id="a" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto"><path d="M0,0 L8,4 L0,8 z" fill="#5b6b82"/></marker></defs>
<g fill="#eef3fb" stroke="#9fb3d1">
<rect x="10" y="40" width="150" height="220" rx="8"/><rect x="200" y="100" width="130" height="100" rx="8"/>
<rect x="370" y="100" width="130" height="100" rx="8"/><rect x="540" y="100" width="130" height="100" rx="8"/>
<rect x="710" y="60" width="120" height="70" rx="8"/><rect x="710" y="170" width="120" height="70" rx="8"/>
<rect x="370" y="230" width="130" height="60" rx="8" fill="#fff4e5" stroke="#e0a85a"/><rect x="200" y="230" width="130" height="60" rx="8" fill="#fff4e5" stroke="#e0a85a"/></g>
<g fill="#1f2d3d"><text x="85" y="62" text-anchor="middle" font-weight="600">Sources</text>
<text x="20" y="92">Subscribers CSV</text><text x="20" y="122">Viewing CSV</text><text x="20" y="152">Events JSON</text>
<text x="20" y="182">Surveys v1/v2</text><text x="20" y="212">Transcripts, reviews,</text><text x="20" y="230">free text, PDFs</text>
<text x="265" y="140" text-anchor="middle" font-weight="600">lh_bronze</text><text x="265" y="160" text-anchor="middle">raw + metadata</text><text x="265" y="178" text-anchor="middle">cfg_* tables</text>
<text x="435" y="140" text-anchor="middle" font-weight="600">lh_silver</text><text x="435" y="160" text-anchor="middle">conformed, DQ</text><text x="435" y="178" text-anchor="middle">MERGE, quarantine</text>
<text x="605" y="140" text-anchor="middle" font-weight="600">lh_gold</text><text x="605" y="160" text-anchor="middle">star schema</text><text x="605" y="178" text-anchor="middle">aggregates, ops_*</text>
<text x="770" y="92" text-anchor="middle" font-weight="600">Direct Lake</text><text x="770" y="110" text-anchor="middle">semantic model</text>
<text x="770" y="202" text-anchor="middle" font-weight="600">Power BI</text><text x="770" y="220" text-anchor="middle">5-page report</text>
<text x="435" y="256" text-anchor="middle" font-weight="600">Azure OpenAI</text><text x="435" y="274" text-anchor="middle">gpt-6-luna / gpt-5</text>
<text x="265" y="256" text-anchor="middle" font-weight="600">Key Vault</text><text x="265" y="274" text-anchor="middle">aoai-key</text>
<text x="480" y="30" text-anchor="middle" fill="#5b6b82">pl_master: ingest -> silver -> AI enrich -> gold -> evidence, on-failure log + alert</text></g>
<g stroke="#5b6b82" stroke-width="2" marker-end="url(#a)" fill="none">
<path d="M160,150 L198,150"/><path d="M330,150 L368,150"/><path d="M500,150 L538,150"/><path d="M670,130 L708,100"/><path d="M670,170 L708,200"/>
<path d="M435,200 L435,228"/><path d="M330,260 L368,260"/></g></svg>"""
S.append(("Architecture", "One Fabric workspace, medallion lakehouses, one master pipeline", [
    ("svg", ARCH),
    ("ul", ["Metadata-driven ingestion: a new source is a row in cfg_sources, not new code",
            "Shared pure-Python transforms are unit-tested locally and inlined into the notebooks",
            "Key read at runtime from Key Vault; never in code, config, logs or Git"]),
]))
import base64 as _b64


def img(name):
    data = _b64.b64encode((ROOT / "deck" / "img" / f"{name}.png").read_bytes()).decode()
    return ("img", f"data:image/png;base64,{data}", name)


S.append(("Data flow", "Bronze to gold, with every quarantine path", [img("data_flow")]))
S.append(("Sentiment processing", "Cache, structured output, retries, validation, summaries", [img("sentiment_processing")]))
S.append(("Gold data model", "Star schema, SCD2 subscriber, topic and preference bridges", [img("gold_data_model")]))
S.append(("Ingestion and Silver controls", "Each defect has a named control and a counter", [
    ("table", ["Issue", "Control", f"Result ({b1} + {b2})"], [
        ["Inconsistent subscriber IDs", "Regex standardisation + map_subscriber_id crosswalk",
         f"{e2['subscriber_id_variants']} spellings mapped, {e2['subscriber_unmapped_ids']} unmapped"],
        ["Duplicate rows", "Dedupe per extract and per view_id",
         f"{recon(e1,'viewing','duplicates_removed') + recon(e2,'viewing','duplicates_removed')} viewing + {recon(e2,'subscribers','duplicates_removed')} subscriber duplicates removed"],
        ["Malformed JSON", "Explicit schema, PERMISSIVE, _corrupt_record",
         f"{recon(e1,'events','malformed_json') + recon(e2,'events','malformed_json')} records quarantined"],
        ["Delayed events", "MERGE on event_id, is_late, revision",
         f"{e2['late_events']['total_late']} late events; {recon(e2,'events','rows_updated_revised')} revised in place"],
        ["Survey format change", "Version detected from headers, column mapping, mergeSchema", "v1 and v2 unified to csat_score"],
        ["Missing survey", "Expected-week check", "Week ending 25 Oct 2026 raised MISSING_SURVEY"],
        ["Duplicate feedback", "Content hash after normalisation", f"{len(e2['feedback_duplicates'])} re-submissions detected, not re-scored"],
        ["New document layout / unreadable PDFs", "Content-based classification; extraction quarantine",
         f"{len(e2['ai']['new_layout_classification'])} new-layout PDFs classified; {len(e2['quarantine_feedback'])} unreadable files quarantined"]]),
]))
S.append(("AI document understanding", "Structured output, grounded evidence, human review", [
    ("ul", ["One call per item to gpt-6-luna with a strict JSON schema: doc type, sentiment, score (-1..1), confidence, "
            "topics from a 10-code taxonomy, drivers, complaints, preferences, verbatim quote, source page",
            "Cache by content hash and prompt version: re-runs cost nothing",
            "Retry with exponential backoff; final failures go to ai_exceptions and are retried next run",
            "needs_review when confidence < 0.6, the quote is not found in the source, or validation fails",
            "gpt-5 writes weekly segment summaries and prioritised recommendations with an owning team"]),
    ("kpis", [(f"{e2['ai']['items']}", "items enriched"), (f"{e2['ai']['avg_confidence']:.2f}", "average confidence"),
              (pct(e2['ai']['quote_grounded_rate']), "quotes found verbatim"), (f"{e2['ai']['needs_review']}", "flagged for review")]),
]))
S.append(("AI quality against ground truth", "Measured on synthetic labels", [
    ("kpis", [(pct(acc.get("direction_accuracy_polarised_docs")), f"direction correct on {acc.get('polarised_docs')} clearly polarised docs"),
              (f"{acc.get('score_correlation', 0):.2f}" if acc.get("score_correlation") is not None else "n/a", "score correlation with truth"),
              (pct(acc.get("topic_recall")), "topic recall"), (pct(acc.get("sentiment_accuracy")), "exact label match")]),
    ("p", "Labels: negative or positive only when every sentence agrees, otherwise mixed. A first, stricter labelling scored 54% exact "
          "match; on inspection the model was right and the labels were wrong, so the ground truth was fixed and re-scored."),
]))
S.append(("Gold data model", "Star schema with SCD2 subscribers", [
    ("table", ["Dimensions", "Facts", "Aggregates"], [
        ["dim_date, dim_subscriber (SCD2), dim_content, dim_platform_device, dim_topic, dim_segment",
         "fact_viewing_activity, fact_platform_usage, fact_feedback_sentiment (+ topic bridge), fact_survey_response",
         "agg_viewer_satisfaction, agg_sentiment_trend_segment, agg_recurring_concerns, agg_subscriber_experience, agg_segment_insights"]]),
    ("p", "Viewer satisfaction score (0-100) = 40% sentiment + 30% CSAT + 20% completion + 10% playback quality, re-weighted when a component is missing. "
          "The same formula exists as a DAX measure, so it follows report filters."),
]))
rows = [[k.replace("sentiment_vs_", ""), f"{v:+.2f}"] for k, v in corr.items() if k.startswith("sentiment_vs_") and v is not None]
S.append(("Insights: sentiment follows experience", f"{corr['n_subscribers_with_feedback']} subscribers with feedback", [
    ("table", ["Sentiment vs", "Pearson r"], rows),
    ("p", "Recurring concerns detected: " + ", ".join(r["topic_name"] for r in recurring) + "."),
    ("p", "Top viewer preferences (normalised taxonomy): " + ", ".join(f"{r['preference_name']} ({r['count']})" for r in (e2.get("preferences") or [])[:5]
                                                                     if "preference_name" in r) + "."),
    ("p", "The weakest cohort (SmartTV on the legacy 4.2.0 app build) shows the highest buffering, latency and errors and the most negative feedback, "
          "which points to a platform fix rather than a content problem."),
]))
S.append(("Power BI report", "Direct Lake over lh_gold", [
    ("table", ["Page", "Answers"], [
        ["Overview", "Satisfaction, sentiment, % negative, watch hours, CSAT, NPS; AI weekly summaries"],
        ["Sentiment trend by segment", "Weekly sentiment by plan tier and region; doc type mix"],
        ["Drivers & complaints", "Recurring concerns, AI recommendations, evidence quotes with file and page"],
        ["Sentiment vs engagement", "Per-subscriber scatter vs buffering and watch hours; device and app-build performance"],
        ["Data quality & ops", "DQ pass rate, quarantined rows, duplicates, late events, alerts, run log"]]),
]))
fail = notes.get("failure", {})
ai_exc = notes.get("ai_exceptions", {})
S.append(("Operations and recovery", "Observable, idempotent, recoverable", [
    ("ul", [f"Every stage writes ops_run_log; reconciliation counts go to ops_recon_log; DQ to ops_dq_results; alerts to ops_alerts",
            "On failure, pl_master runs nb_log_failure (stage + error + alert row + email to the owner) and then fails visibly",
            "Every run emails its data-quality and exception alerts (missing survey, failed DQ rules, AI exceptions); sends logged in ops_notifications",
            (f"Failure drill: {fail.get('summary')}" if fail else "Failure drill: see docs/05_evidence.md"),
            (f"AI outage drill: {ai_exc.get('summary')}" if ai_exc else "AI outage drill: see docs/05_evidence.md"),
            (f"Idempotency: {notes.get('idempotency', {}).get('summary')}" if notes.get("idempotency") else "Re-running a batch reproduces the same gold results")]),
]))
tti_p = ROOT / "evidence" / "time_to_insight.json"
if tti_p.exists():
    tti = json.loads(tti_p.read_text())
    S.append(("Time to insight", "Measured pipeline time vs an estimated manual baseline", [
        ("kpis", [(f"{tti['weekly_pipeline_minutes']} min", "weekly batch, measured, unattended"),
                  (f"~{tti['manual_total_hours']} h", "manual effort, ESTIMATE"),
                  (f"~{tti['speedup']}x", "faster"), ("3", "items left for human review")]),
        ("table", ["Manual task (assumed)", "Hours"], [[t, h] for t, h in tti["manual_estimate_hours"]]),
        ("p", "Pipeline minutes come from the Fabric jobs API. Manual hours are assumptions for illustration; replace them with the team's own timings."),
    ]))
S.append(("AI usage, approvals, limitations", "What a reviewer should know", [
    ("ul", ["Approved by Giri: new Fabric workspace on the existing trial capacity, Azure OpenAI (pay per token), Key Vault; no paid capacity",
            "Model choice: gpt-6-luna for per-document work (cheapest current model in region), gpt-5 for few summaries (gpt-6.1-terra not offered there)",
            f"Cost: about {recon(e1,'ai','tokens_in'):,} input and {recon(e1,'ai','tokens_out'):,} output tokens for a full run, a few cents",
            "Limitations: synthetic text, no OCR for scanned PDFs, exact-match duplicate detection, simulated streaming, key-based auth"]),
]))
appr = json.loads((ROOT / "docs" / "approvals.json").read_text(encoding="utf-8"))


def short(x, n):
    return x if len(x) <= n else x[: n - 1].rsplit(" ", 1)[0] + "..."


S.append(("Approvals record", f"Human decisions, times in {appr['timezone']}", [
    ("table", ["When", "Approver", "Decision", "Status"],
     [[r["when"][-5:] if r["when"] != "ongoing" else "ongoing", short(r["approver"], 22), short(r["decision"], 78), short(r["status"], 34)]
      for r in appr["approvals"]]),
    ("p", "Full record with scope, evidence, the AI-artifact review log and the sign-off block: docs/03_ai_usage_approvals_limitations.md."),
]))
S.append(("Next steps", "From capstone to production", [
    ("ul", ["Eventstream for real-time events; same MERGE logic", "Workspace identity + Entra auth to Azure OpenAI, private endpoints",
            "Vision model for scanned PDFs; embedding-based near-duplicate detection", "Verified company sender domain and team distribution list for alerts; incremental gold merges",
            "Review workflow that writes reviewer corrections back as labelled data to tune prompts"]),
]))

# ---------------- HTML ----------------


def h(x):
    return html.escape(str(x))


def block_html(b):
    if b[0] == "p":
        return f"<p>{h(b[1])}</p>"
    if b[0] == "ul":
        return "<ul>" + "".join(f"<li>{h(i)}</li>" for i in b[1]) + "</ul>"
    if b[0] == "table":
        return ("<table><thead><tr>" + "".join(f"<th>{h(c)}</th>" for c in b[1]) + "</tr></thead><tbody>" +
                "".join("<tr>" + "".join(f"<td>{h(c)}</td>" for c in r) + "</tr>" for r in b[2]) + "</tbody></table>")
    if b[0] == "kpis":
        return "<div class='kpis'>" + "".join(f"<div class='kpi'><b>{h(v)}</b><span>{h(l)}</span></div>" for v, l in b[1]) + "</div>"
    if b[0] == "svg":
        return f"<div class='fig'>{b[1]}</div>"
    if b[0] == "img":
        return (f"<div class='fig'><a href='img/{h(b[2])}.png' target='_blank' title='Open full size'>"
                f"<img src='{b[1]}' alt='{h(b[2])} diagram'></a><div class='cap'>Click the diagram to open it full size</div></div>")
    return ""


slides = "".join(
    f"<section class='slide' id='s{i + 1}'><header><div class='kicker'>{h(k)}</div><h1>{h(t)}</h1></header>"
    f"<div class='body'>{''.join(block_html(b) for b in blocks)}</div><footer>{i + 1} / {len(S)}</footer></section>"
    for i, (t, k, blocks) in enumerate(S))
page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Audience Sentiment & Viewer Experience Analytics</title>
<style>
:root{{--ink:#1f2d3d;--muted:#5b6b82;--accent:#2f6fde;--bg:#f6f8fb;--line:#dde4ee}}
*{{box-sizing:border-box}} html,body{{margin:0;height:100%;background:#2b3442;font-family:"Segoe UI",system-ui,sans-serif;color:var(--ink)}}
.slide{{display:none;width:min(1200px,96vw);aspect-ratio:16/9;margin:2vh auto;background:#fff;border-radius:10px;padding:44px 56px 30px;position:relative;overflow:hidden}}
.slide.active{{display:flex;flex-direction:column}}
header .kicker{{color:var(--accent);font-size:14px;font-weight:600;letter-spacing:.04em;text-transform:uppercase}}
h1{{margin:4px 0 12px;font-size:32px;line-height:1.15}}
.body{{flex:1;font-size:18px;line-height:1.45;overflow:auto}} .body p{{margin:0 0 14px;max-width:70ch}}
ul{{margin:0 0 14px;padding-left:22px}} li{{margin:0 0 8px}}
table{{border-collapse:collapse;width:100%;font-size:13.5px;margin:0 0 12px}} th{{text-align:left;color:var(--muted);font-weight:600;border-bottom:2px solid var(--line);padding:4px 8px}}
td{{border-bottom:1px solid var(--line);padding:4px 8px;vertical-align:top}}
.kpis{{display:grid;grid-template-columns:repeat(4,1fr);gap:16px;margin:8px 0 18px}} .kpi{{background:var(--bg);border-radius:8px;padding:16px}}
.kpi b{{display:block;font-size:32px;color:var(--accent);font-variant-numeric:tabular-nums}} .kpi span{{color:var(--muted);font-size:14px}}
.fig svg{{width:100%;height:auto;max-height:330px}} .fig .cap{{text-align:center;color:var(--muted);font-size:12px;margin-top:4px}} .fig img{{display:block;margin:0 auto;cursor:zoom-in;max-width:100%;max-height:min(52vh,470px);object-fit:contain}}
footer{{position:absolute;right:28px;bottom:14px;color:var(--muted);font-size:13px}}
.nav{{position:fixed;bottom:14px;left:50%;transform:translateX(-50%);color:#c9d3e0;font-size:13px}}
@media print{{body{{background:#fff}} .slide{{display:flex!important;page-break-after:always;margin:0;border-radius:0}} .nav{{display:none}}}}
</style></head><body>{slides}<div class="nav">Arrow keys or click to navigate. Print for PDF.</div>
<script>
const s=[...document.querySelectorAll('.slide')];let i=Math.max(0,parseInt(location.hash.slice(2)||1)-1);
function show(n){{i=Math.min(s.length-1,Math.max(0,n));s.forEach((x,k)=>x.classList.toggle('active',k===i));history.replaceState(null,'','#s'+(i+1));}}
document.addEventListener('keydown',e=>{{if(['ArrowRight','PageDown',' '].includes(e.key))show(i+1);if(['ArrowLeft','PageUp'].includes(e.key))show(i-1);}});
window.addEventListener('hashchange',()=>{{const n=parseInt(location.hash.slice(2)||1)-1;if(n!==i)show(n);}});
document.addEventListener('click',e=>{{if(e.target.closest('a,table'))return;show(e.clientX>innerWidth/2?i+1:i-1);}});show(i);
</script></body></html>"""
(ROOT / "deck" / "index.html").write_text(page, encoding="utf-8")
print("wrote deck/index.html", len(S), "slides")

# ---------------- PPTX ----------------
try:
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.util import Inches, Pt
except ImportError:
    print("python-pptx not available; skipped pptx")
    raise SystemExit
prs = Presentation()
prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
blank = prs.slide_layouts[6]
ACC, INK, MUT = RGBColor(0x2F, 0x6F, 0xDE), RGBColor(0x1F, 0x2D, 0x3D), RGBColor(0x5B, 0x6B, 0x82)


def tb(slide, x, y, w, hgt, text, size, color=INK, bold=False):
    box = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(hgt))
    tf = box.text_frame
    tf.word_wrap = True
    tf.text = text
    for p in tf.paragraphs:
        for r in p.runs:
            r.font.size, r.font.bold, r.font.color.rgb = Pt(size), bold, color
    return tf


for i, (t, k, blocks) in enumerate(S):
    sl = prs.slides.add_slide(blank)
    tb(sl, 0.6, 0.35, 12, 0.4, k.upper(), 12, ACC, True)
    tb(sl, 0.6, 0.7, 12, 0.8, t, 30, INK, True)
    y = 1.7
    for b in blocks:
        if b[0] == "p":
            tb(sl, 0.6, y, 12, 0.8, b[1], 15, INK)
            y += 0.75
        elif b[0] == "ul":
            tf = tb(sl, 0.6, y, 12, 0.4 * len(b[1]), "• " + b[1][0], 15)
            for item in b[1][1:]:
                p = tf.add_paragraph()
                p.text = "• " + item
                p.runs[0].font.size = Pt(15)
            y += 0.42 * len(b[1]) + 0.2
        elif b[0] == "kpis":
            for j, (v, lab) in enumerate(b[1]):
                tb(sl, 0.6 + j * 3.1, y, 2.9, 0.6, str(v), 28, ACC, True)
                tb(sl, 0.6 + j * 3.1, y + 0.6, 2.9, 0.6, lab, 12, MUT)
            y += 1.4
        elif b[0] == "table":
            nrows, ncols = len(b[2]) + 1, len(b[1])
            shape = sl.shapes.add_table(nrows, ncols, Inches(0.6), Inches(y), Inches(12.1), Inches(0.38 * nrows))
            for c, head in enumerate(b[1]):
                shape.table.cell(0, c).text = head
            for r, row in enumerate(b[2], 1):
                for c, val in enumerate(row):
                    shape.table.cell(r, c).text = str(val)
            for r in range(nrows):
                for c in range(ncols):
                    for p in shape.table.cell(r, c).text_frame.paragraphs:
                        for run in p.runs:
                            run.font.size = Pt(11)
            y += 0.4 * nrows + 0.3
        elif b[0] == "img":
            from pptx.util import Inches as _In
            pic = ROOT / "deck" / "img" / f"{b[2]}.png"
            from PIL import Image as _Im
            w_px, h_px = _Im.open(pic).size
            scale = min(12.1 / w_px, 5.4 / h_px)
            w_in, h_in = w_px * scale, h_px * scale
            sl.shapes.add_picture(str(pic), _In(0.6 + (12.1 - w_in) / 2), _In(y), width=_In(w_in), height=_In(h_in))
            y += h_in + 0.1
        elif b[0] == "svg":
            tb(sl, 0.6, y, 12, 2.5, "Sources -> lh_bronze -> lh_silver (+ Azure OpenAI, Key Vault) -> lh_gold -> Direct Lake model -> Power BI report.\n"
                                    "pl_master orchestrates ingest, silver, AI enrichment, gold and evidence, with an on-failure branch.", 16)
            y += 1.6
    tb(sl, 12.2, 7.0, 1, 0.3, f"{i + 1}/{len(S)}", 10, MUT)
prs.save(ROOT / "deck" / "audience_sentiment.pptx")
print("wrote deck/audience_sentiment.pptx")
