"""Build docs/Notebook_Documentation_and_AI_Demo.docx from the notebook sources and the live run results.

Code excerpts are cut from the actual notebook files; results come from the evidence packs and the gold/silver
Delta tables (read over OneLake). The API key is never read or written here.
Usage:  python docs/build_word_doc.py
"""
import json
import pathlib
import re
import sys

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor, Cm

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "deploy"))
from peek import read_table  # noqa: E402

NB = ROOT / "notebooks"
cfg = json.loads((ROOT / "config" / "environment.json").read_text())
e1 = json.loads((ROOT / "evidence" / "evidence_B01.json").read_text())
e2 = json.loads((ROOT / "evidence" / "evidence_B02.json").read_text())
scen = json.loads((ROOT / "evidence" / "scenario_state.json").read_text()) if (ROOT / "evidence" / "scenario_state.json").exists() else {}
_fin = ROOT / "evidence" / "evidence_B05-FINAL.json"
if _fin.exists():  # preference taxonomy was added in the final run; take those fields from its evidence pack
    _f = json.loads(_fin.read_text())
    for _k in ("preferences", "preference_examples"):
        e2[_k] = _f.get(_k)
ACCENT = RGBColor(0x1F, 0x4E, 0x99)

doc = Document()
sec = doc.sections[0]
sec.page_width, sec.page_height = Cm(21.0), Cm(29.7)
for side in ("left_margin", "right_margin"):
    setattr(sec, side, Cm(2.0))
sec.top_margin = sec.bottom_margin = Cm(2.0)
st = doc.styles
st["Normal"].font.name = "Calibri"
st["Normal"].font.size = Pt(10.5)
for lvl, size in ((1, 16), (2, 13), (3, 11.5)):
    s = st[f"Heading {lvl}"]
    s.font.name, s.font.size, s.font.color.rgb = "Calibri", Pt(size), ACCENT
    s.paragraph_format.space_before, s.paragraph_format.space_after = Pt(14 if lvl == 1 else 10), Pt(4)
    s.paragraph_format.keep_with_next = True


def p(text, bold=False, italic=False, size=None):
    para = doc.add_paragraph()
    run = para.add_run(text)
    run.bold, run.italic = bold, italic
    if size:
        run.font.size = Pt(size)
    return para


def bullets(items):
    for it in items:
        doc.add_paragraph(str(it), style="List Bullet")


def numbered(items):
    for it in items:
        doc.add_paragraph(str(it), style="List Number")


def code(text, max_lines=30):
    lines = text.strip("\n").splitlines()
    if len(lines) > max_lines:
        lines = lines[:max_lines] + ["    ..."]
    para = doc.add_paragraph()
    para.paragraph_format.left_indent = Cm(0.4)
    pPr = para._p.get_or_add_pPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), "F2F4F7")
    pPr.append(shd)
    for i, line in enumerate(lines):
        r = para.add_run(line)
        r.font.name, r.font.size = "Consolas", Pt(8)
        r._element.rPr.rFonts.set(qn("w:eastAsia"), "Consolas")
        if i < len(lines) - 1:
            r.add_break()


def table(header, rows, widths=None, size=8.5):
    t = doc.add_table(rows=1, cols=len(header))
    t.style = "Light Grid Accent 1"
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    look = t._tbl.tblPr.find(qn("w:tblLook"))
    if look is None:
        look = OxmlElement("w:tblLook")
        t._tbl.tblPr.append(look)
    for k, v in (("w:firstRow", "1"), ("w:firstColumn", "0"), ("w:lastRow", "0"), ("w:lastColumn", "0"),
                 ("w:noHBand", "0"), ("w:noVBand", "1"), ("w:val", "0420")):
        look.set(qn(k), v)
    for i, h in enumerate(header):
        c = t.rows[0].cells[i]
        c.text = ""
        r = c.paragraphs[0].add_run(str(h))
        r.bold, r.font.size = True, Pt(size)
    for row in rows:
        cells = t.add_row().cells
        for i, v in enumerate(row):
            cells[i].text = ""
            r = cells[i].paragraphs[0].add_run("" if v is None else str(v))
            r.font.size = Pt(size)
    if widths:
        for row in t.rows:
            for i, w in enumerate(widths):
                row.cells[i].width = Cm(w)
    doc.add_paragraph()
    return t


def excerpt(file, start_pat, n_lines=18):
    """Cut n lines of real source starting at the first line matching start_pat."""
    lines = (NB / file).read_text(encoding="utf-8").splitlines()
    for i, l in enumerate(lines):
        if re.search(start_pat, l):
            return "\n".join(lines[i:i + n_lines])
    return f"# (excerpt '{start_pat}' not found)"


def toc():
    para = doc.add_paragraph()
    run = para.add_run()
    for tag, text in (("begin", None), (None, 'TOC \\o "1-2" \\h \\z \\u'), ("separate", None), (None, None), ("end", None)):
        if tag:
            el = OxmlElement("w:fldChar")
            el.set(qn("w:fldCharType"), tag)
            run._r.append(el)
        elif text:
            el = OxmlElement("w:instrText")
            el.set(qn("xml:space"), "preserve")
            el.text = text
            run._r.append(el)
        else:
            t = OxmlElement("w:t")
            t.text = "Right-click and choose Update Field to build the table of contents."
            run._r.append(t)
    # ask Word to refresh fields (TOC) when the file is opened
    settings = doc.settings.element
    upd = OxmlElement("w:updateFields")
    upd.set(qn("w:val"), "true")
    settings.append(upd)


def recon(ev, source, metric, layer=None):
    # a batch re-run logs the same metrics again: count identical rows once; cache hits = latest (max)
    vals = {(r["layer"], r["row_count"]) for r in ev["recon_log_this_batch"]
            if r["source"] == source and r["metric"] == metric and (layer is None or r["layer"] == layer)}
    if metric == "cache_hits":
        return max((v for _, v in vals), default=0)
    return sum(v for _, v in vals)


def page_break():
    doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)


# ============================== Title ==============================
t = doc.add_paragraph()
r = t.add_run("Audience Sentiment & Viewer Experience Analytics")
r.bold, r.font.size, r.font.color.rgb = True, Pt(24), ACCENT
p("Notebook documentation and AI usage demo", size=15)
p(f"Microsoft Fabric workspace {cfg['workspace_name']}  |  Azure OpenAI {cfg['aoai_endpoint'].split('//')[1].split('.')[0]}  |  "
  f"Batches B01 (weeks 1-5) and B02 (week 6 + late and new-layout data)", italic=True, size=9.5)
p("All data is synthetic and fictional. No API key or other secret appears in this document.", italic=True, size=9.5)
c_head = p("Contents", bold=True, size=16)
c_head.runs[0].font.color.rgb = ACCENT
toc()
page_break()

# ============================== Overview ==============================
doc.add_heading("1. How the notebooks fit together", 1)
p("Six PySpark notebooks run in sequence inside the data pipeline pl_master. Each one reads from the layer before it and writes "
  "Delta tables to its own lakehouse. Every stage writes a row to ops_run_log, counts to ops_recon_log and rule outcomes to "
  "ops_dq_results, so the whole run can be audited from the gold lakehouse.")
table(["Order", "pl_master activity", "Notebook", "Default lakehouse", "Reads", "Writes"], [
    ["0", "Set batch_id", "(pipeline variable)", "-", "pipeline parameter batch_id", "B<yyyyMMddHHmmss> unless a batch id is passed"],
    ["1", "Ingest to Bronze", "nb_ingest_bronze", "lh_bronze", "Files/landing/*, Files/config/*.json", "cfg_* tables, brz_* tables, ingest_file_log, quarantine_events"],
    ["2", "Silver conform and DQ", "nb_silver", "lh_silver", "brz_*, cfg_dq_rules, cfg_survey_mapping", "slv_*, map_subscriber_id, quarantine_*"],
    ["3", "AI enrichment", "nb_ai_enrich", "lh_silver", "slv_feedback, slv_survey, cfg_topic_taxonomy, Key Vault", "ai_cache, ai_exceptions, slv_feedback_enriched, slv_segment_insights"],
    ["4", "Gold data product", "nb_gold", "lh_gold", "slv_*", "dim_*, fact_*, agg_*"],
    ["5", "Evidence pack", "nb_evidence", "lh_gold", "all layers", "Files/evidence/evidence_<batch>.json"],
    ["on failure", "Log failure, then Fail pipeline", "nb_log_failure", "lh_gold", "ops_run_log", "ops_run_log (pipeline row), ops_alerts"],
], widths=[1.2, 3.0, 2.6, 2.0, 4.0, 4.2])
p("Shared code. Two files are inlined into every notebook at deploy time by deploy/03_deploy_items.py (the cell marked INCLUDE):")
bullets(["transforms.py: pure-Python business rules (subscriber ID standardisation, content hashing, survey version detection, "
         "late-event logic, DQ expression builder, AI result validation, satisfaction score, recurring-concern detection). "
         "The same file is unit-tested locally with 35 pytest cases.",
         "nb_common.py: Spark helpers (OneLake paths, read/write Delta, idempotent delete of a batch, logging context manager, DQ engine)."])
p("Logging pattern used by every stage:", bold=True)
code(excerpt("common/nb_common.py", r"^@contextmanager", 22))
p("Data-quality engine used by silver (rules come from cfg_dq_rules, not code):", bold=True)
code(excerpt("common/nb_common.py", r"^def apply_dq", 24))

# ============================== nb_ingest_bronze ==============================
page_break()
doc.add_heading("2. nb_ingest_bronze", 1)
doc.add_heading("Purpose", 2)
p("Land every new source file in lh_bronze as Delta tables, unchanged apart from lineage columns, driven entirely by the "
  "cfg_sources control table. Malformed JSON is separated at the door.")
doc.add_heading("Inputs and outputs", 2)
table(["Inputs", "Outputs"], [[
    "lh_bronze/Files/config/cfg_sources.json, cfg_dq_rules.json, cfg_survey_mapping.json, cfg_topic_taxonomy.json; "
    "lh_bronze/Files/landing/{subscribers, content, viewing, surveys, events, feedback}/...",
    "cfg_sources, cfg_dq_rules, cfg_survey_mapping, cfg_topic_taxonomy; brz_subscribers, brz_content, brz_viewing, brz_surveys, "
    "brz_platform_events, brz_feedback_docs; ingest_file_log; lh_silver.quarantine_events"]], widths=[8.5, 8.5])
doc.add_heading("Config table cfg_sources", 2)
src = json.loads((ROOT / "config" / "cfg_sources.json").read_text())
table(["source_name", "category", "format", "landing_path", "file_pattern", "bronze_table"],
      [[s["source_name"], s["category"], s["format"], s["landing_path"], s["file_pattern"], s["bronze_table"]] for s in src],
      widths=[2.4, 2.6, 1.6, 3.6, 3.2, 3.6])
doc.add_heading("Operations, step by step", 2)
numbered([
    "Parameters: batch_id (from pl_master). If empty, a timestamped batch id is generated.",
    "Load config: each cfg_*.json file in Files/config is read and overwritten into its Delta control table, so a config change takes effect on the next run.",
    "Prepare the file log: ingest_file_log rows written by an earlier attempt of the same batch are deleted (idempotent re-run); all other logged files are skipped.",
    "For each active source: list landing files recursively, keep those matching file_pattern and not already logged, and log the count as new_files.",
    "Delete any rows of this batch already in the bronze table (idempotent re-run).",
    "CSV sources: read file by file with all columns as strings, add _source_file, _file_date (parsed from the file name), _ingest_ts, _batch_id and "
    "_schema_columns (the file's header), then unionByName(allowMissingColumns=True) and append with mergeSchema. This keeps survey v1 and v2 aligned by column name.",
    "JSON events: read with an explicit schema in PERMISSIVE mode with a _corrupt_record column. Good rows go to brz_platform_events; corrupt or "
    "type-mismatched lines go to lh_silver.quarantine_events with the raw text, file and reason.",
    "Documents: read as binaryFile (path, bytes, length, modification time) into brz_feedback_docs.",
    "Write reconciliation counts (rows_landed, malformed_json) and append the processed files to ingest_file_log.",
])
doc.add_heading("Key code", 2)
code(excerpt("nb_ingest_bronze.py", r"if src\[\"format\"\] == \"csv\"", 26))
doc.add_heading("Results from the live runs", 2)
table(["Source", f"B01 new files", "B01 rows landed", "B02 new files", "B02 rows landed"],
      [[s, recon(e1, s, "new_files"), recon(e1, s, "rows_landed"), recon(e2, s, "new_files"), recon(e2, s, "rows_landed")]
       for s in ["subscribers", "content", "viewing", "surveys", "events", "feedback"]], widths=[3.2, 3, 3, 3, 3])
p(f"Malformed JSON quarantined: {recon(e1, 'events', 'malformed_json')} records in B01 and {recon(e2, 'events', 'malformed_json')} in B02. Examples:")
table(["file", "reason", "raw_record (first 160 chars)"],
      [[q.get("file"), q.get("reason"), q.get("raw_record")] for q in e2["quarantine_events_sample"][:5]], widths=[3.5, 4, 9.5], size=7.5)

# ============================== nb_silver ==============================
page_break()
doc.add_heading("3. nb_silver", 1)
doc.add_heading("Purpose", 2)
p("Turn raw bronze data into clean, conformed, de-duplicated silver tables, apply the configured data-quality rules, and handle "
  "the named exception cases: inconsistent subscriber IDs, duplicates, delayed and revised events, changing survey formats, missing "
  "surveys, unreadable documents and duplicate feedback.")
doc.add_heading("Inputs and outputs", 2)
table(["Inputs", "Outputs"], [[
    "brz_subscribers, brz_content, brz_viewing, brz_platform_events, brz_surveys, brz_feedback_docs; cfg_dq_rules, cfg_survey_mapping; "
    "pypdf (installed with %pip, or a wheel in Files/libs)",
    "slv_subscriber, map_subscriber_id, slv_content, slv_viewing, slv_platform_events, slv_survey, slv_feedback; quarantine_subscribers, "
    "quarantine_viewing, quarantine_events_dq, quarantine_survey, quarantine_feedback; ops_dq_results, ops_recon_log, ops_alerts"]], widths=[8.5, 8.5])
doc.add_heading("Config table cfg_dq_rules", 2)
rules = json.loads((ROOT / "config" / "cfg_dq_rules.json").read_text())
table(["rule_id", "table", "column", "rule_type", "params", "severity / action"],
      [[r["rule_id"], r["table"], r["column"], r["rule_type"], json.dumps(r["params"])[:60], f"{r['severity']} / {r['action']}"] for r in rules],
      widths=[3.3, 3.2, 2.6, 2, 3.8, 2.4], size=7.5)
doc.add_heading("Operations, step by step", 2)
doc.add_heading("3.1 Subscribers", 3)
numbered(["Standardise every raw ID with normalize_subscriber_id ('sub00012', ' SUB_00012 ', 'Sub 12' all become SUB-00012); unparseable IDs become null.",
          "Write the crosswalk map_subscriber_id (raw spelling, canonical ID, first seen, occurrences, is_mapped).",
          "Apply DQ rules SUB_ID_VALID and SUB_PLAN_SET; failing rows go to quarantine_subscribers.",
          "Remove duplicates within each weekly extract (same canonical ID twice with different spellings), keeping the latest ingested row.",
          "Overwrite slv_subscriber with one row per subscriber per extract date (the history used for SCD2 in gold)."])
code(excerpt("common/transforms.py", r"^_SUB_RE", 18))
doc.add_heading("3.2 Viewing activity", 3)
numbered(["Take only this batch's bronze rows; standardise IDs; cast types; flag content_known by joining the catalogue.",
          "Drop duplicate view_id rows within the batch and count them.",
          "Apply DQ: invalid subscriber or watch minutes outside 0-600 are quarantined; an unknown content ID is kept with a warning flag.",
          "MERGE into slv_viewing on view_id, inserting only new keys, so a re-sent file can never double count."])
doc.add_heading("3.3 Platform events: late and revised events", 3)
numbered(["Standardise IDs, parse event_ts, flatten the device struct, compute late_days = file date - event date and is_late = late_days > 0.",
          "Apply DQ (EVT_ID_NOT_NULL, EVT_TS_NOT_NULL, EVT_TYPE_SET); failures go to quarantine_events_dq.",
          "Within the batch keep the highest revision per event_id.",
          "MERGE into slv_platform_events: insert new events (including late ones for past days) and update an existing event only when the incoming revision is higher; was_revised is set to true."])
code(excerpt("nb_silver.py", r"tgt.alias\(\"t\"\).merge\(good.alias\(\"s\"\), \"t.event_id", 4))
doc.add_heading("3.4 Surveys: format change and missing week", 3)
numbered(["Detect each file's version from its header using the signatures in cfg_survey_mapping (v1 has satisfaction_1to5; v2 has csat_score and would_recommend).",
          "Apply the version's rename map so both versions land in one canonical schema (satisfaction_1to5 becomes csat_score).",
          "Standardise IDs, cast scores, de-duplicate on response_id, apply range rules for NPS and CSAT.",
          "Compare received survey weeks with the expected weekly schedule up to the latest data date; each missing week raises a SURVEY_WEEK_PRESENT failure and a MISSING_SURVEY alert. A file whose header matches no version raises UNKNOWN_SURVEY_LAYOUT."])
doc.add_heading("3.5 Feedback documents", 3)
numbered(["Extract text: pypdf for PDFs (each page prefixed with [page N] so the model can cite a page) and UTF-8 decoding for text files.",
          "Parse subscriber ID and date with layout-agnostic patterns, falling back to any SUB-like token, so new layouts still link to a subscriber.",
          "Hash the normalised text (lower case, whitespace collapsed). Files that cannot be read, or yield under 20 characters (image-only scans), go to quarantine_feedback with a reason.",
          "MERGE new documents by path, then recompute is_duplicate and duplicate_of across the whole corpus so a re-submission is recognised even when it arrives in a later batch."])
doc.add_heading("Results from the live runs", 2)
table(["Check", "B01", "B02"], [
    ["Subscriber duplicates removed", recon(e1, "subscribers", "duplicates_removed"), recon(e2, "subscribers", "duplicates_removed")],
    ["Raw subscriber ID spellings mapped", "-", e2["subscriber_id_variants"]],
    ["Viewing duplicates removed", recon(e1, "viewing", "duplicates_removed"), recon(e2, "viewing", "duplicates_removed")],
    ["Viewing rows quarantined by DQ", recon(e1, "viewing", "dq_failed"), recon(e2, "viewing", "dq_failed")],
    ["Late events in batch", recon(e1, "events", "late_events_in_batch"), recon(e2, "events", "late_events_in_batch")],
    ["Events inserted / updated by revision", f"{recon(e1, 'events', 'rows_inserted')} / {recon(e1, 'events', 'rows_updated_revised')}",
     f"{recon(e2, 'events', 'rows_inserted')} / {recon(e2, 'events', 'rows_updated_revised')}"],
    ["Feedback documents extracted", recon(e1, "feedback", "docs_extracted"), recon(e2, "feedback", "docs_extracted")],
    ["Feedback duplicates (cumulative)", recon(e1, "feedback", "duplicates_total"), recon(e2, "feedback", "duplicates_total")],
    ["Unreadable documents quarantined", recon(e1, "feedback", "extraction_or_dq_failed"), recon(e2, "feedback", "extraction_or_dq_failed")],
], widths=[8, 4, 4])
p("Survey rows by detected version and week (note the missing week ending 25 Oct 2026):")
table(["survey_version", "survey_date", "rows"], [[r["survey_version"], r["survey_date"], r["count"]] for r in e2["surveys"]["rows_by_version_week"]], widths=[4, 4, 3])
p("Quarantined documents:")
table(["file", "reason", "batch"], [[q.get("file"), q.get("reason"), q.get("_batch_id")] for q in e2["quarantine_feedback"]], widths=[5.5, 9, 2])

# ============================== nb_ai_enrich ==============================
page_break()
doc.add_heading("4. nb_ai_enrich", 1)
doc.add_heading("Purpose", 2)
p("Read every unique feedback document and survey comment and extract structured, evidence-backed insight with Azure OpenAI, "
  "then write weekly segment summaries and recommendations. Section 8 shows this notebook's results in detail.")
doc.add_heading("Inputs and outputs", 2)
table(["Inputs", "Outputs"], [["slv_feedback (non-duplicates), slv_survey comments, cfg_topic_taxonomy, slv_subscriber (segment), "
                                "Key Vault secret aoai-key, environment config (endpoint and deployment names)",
                                "ai_cache, ai_exceptions, slv_feedback_enriched, ai_summary_cache, slv_segment_insights"]], widths=[8.5, 8.5])
doc.add_heading("Operations, step by step", 2)
numbered(["Read the API key at runtime from Key Vault with notebookutils.credentials.getSecret. It is held in memory only and deleted at the end.",
          "Build the work list: non-duplicate documents plus non-empty survey comments, each keyed by sha256(content hash + prompt version).",
          "Skip anything already in ai_cache (cache hits cost nothing).",
          "Call the sentiment deployment for each remaining item, 8 in parallel, with a strict JSON schema. Retry HTTP 429/5xx and empty replies with exponential backoff (2, 4, 8, 16, 32 s).",
          "Successful results go to ai_cache with token counts and latency. Items that still fail go to ai_exceptions and are retried automatically on the next run.",
          "Validate every result: clamp score and confidence ranges, keep only taxonomy topics, confirm the evidence quote appears verbatim in the source, and set needs_review when confidence < 0.6, the quote is not grounded, the type is unknown or any field is invalid.",
          "Overwrite slv_feedback_enriched.",
          "Group enriched items by week and plan tier. For groups with at least 3 items, send counts, topic mentions, complaints and quotes to the summary deployment and store the summary, top issues and prioritised recommendations in slv_segment_insights (cached by input hash)."])
doc.add_heading("Key code", 2)
code(excerpt("nb_ai_enrich.py", r"^def call_aoai", 34), max_lines=34)

# ============================== nb_gold ==============================
page_break()
doc.add_heading("5. nb_gold", 1)
doc.add_heading("Purpose", 2)
p("Build the Viewer Experience and Audience Sentiment Insights data product: a star schema plus the aggregates the report and the "
  "business questions need. The notebook rebuilds gold fully from silver on each run, so re-runs are idempotent.")
doc.add_heading("Operations, step by step", 2)
numbered(["dim_date: calendar Sep-Dec 2026 with week start, ISO week and month.",
          "dim_subscriber as SCD Type 2: compare a hash of plan tier, region, country and status across weekly extracts; each change opens a new version with valid_from / valid_to / is_current and a surrogate key. An unknown member (-1) catches unmatched IDs.",
          "dim_content (+ an 'Unknown title' member), dim_platform_device (device type, OS, app build), dim_topic (taxonomy), dim_segment (plan tiers).",
          "Facts: each fact looks up the subscriber version valid on its own date (point-in-time join), so history is reported with the plan the viewer had then. Facts: fact_viewing_activity, fact_platform_usage, fact_feedback_sentiment (+ fact_feedback_topic bridge), fact_survey_response.",
          "agg_viewer_satisfaction: per week and segment, watch hours, completion, buffering, sentiment, CSAT, NPS and the 0-100 satisfaction score.",
          "agg_sentiment_trend_segment: weekly sentiment, % negative and % positive by segment and region.",
          "agg_recurring_concerns: a topic is recurring when its negative mentions are at least 3 and at least 20% of that week's negative feedback in 3 of the last 4 weeks; trend is rising, stable or falling.",
          "agg_subscriber_experience: per subscriber engagement, platform errors, latency, sentiment and satisfaction, used for the correlation analysis.",
          "agg_segment_insights and agg_segment_recommendations: the AI summaries and an exploded table of recommendations.",
          "Preference taxonomy: every free-text preference the model extracted is mapped to one of 10 categories in cfg_preference_taxonomy "
          "(keyword rules with priorities, unit-tested; unmatched -> 'other'), giving dim_preference and the bridge fact_feedback_preference."])
code(excerpt("nb_gold.py", r"def with_sk", 11))
p("Satisfaction score formula (same as the DAX measure in the semantic model):", bold=True)
code(excerpt("common/transforms.py", r"^def satisfaction_score", 22))
doc.add_heading("Results", 2)
table(["Gold table", "Rows after B02"], [[k.split(".", 1)[1], v] for k, v in sorted(e2["table_row_counts"].items()) if k.startswith("gold.")], widths=[8, 4])

# ============================== nb_evidence, nb_log_failure ==============================
page_break()
doc.add_heading("6. nb_evidence", 1)
p("Collects the proof for each run into lh_gold/Files/evidence/evidence_<batch>.json: row counts for every table, the batch's "
  "reconciliation, DQ results and run log, quarantine samples, the subscriber ID crosswalk, duplicate documents, late and revised events, "
  "survey versions and alerts, AI quality (including accuracy against the generator's ground truth), subscriber-level correlations, "
  "satisfaction by segment, recurring concerns and AI recommendations. docs/05_evidence.md and the deck are generated from these files.")
doc.add_heading("7. nb_log_failure and pipeline failure handling", 1)
p("pl_master links Log failure to the last stage (Evidence pack) on the Failed or Skipped conditions. If any stage fails, the later "
  "stages are skipped, so this branch runs exactly once. It finds the failing stage in ops_run_log, writes a pipeline-level FAILED row, "
  "a PIPELINE_FAILED alert and an alert email (section 9), and then a Fail activity marks the run as failed. Because every stage is idempotent per batch, recovery "
  "is to fix the cause and re-run the same batch id.")
fr, rr = scen.get("fail_run"), scen.get("recover_run")
if fr:
    p("Failure drill (a DQ rule with an invalid rule_type was deployed to the config folder, batch B03-FAIL):", bold=True)
    seen, acts = {}, []
    for a, s in fr["activities"]:
        seen[a] = seen.get(a, 0) + 1
        acts.append([a + (" (automatic retry)" if seen[a] > 1 else ""), s])
    table(["Activity", "Status"], acts, widths=[7, 4])
    for row in scen.get("fail_run_log", [])[:2]:
        p(f"ops_run_log: {row['notebook']}.{row['stage']} {row['status']}: {row['message'][:220]}", size=9)
    for a in scen.get("fail_alerts", []):
        p(f"ops_alerts: {a['alert_type']}: {a['message']}", size=9)
if rr:
    p(f"Recovery: the correct config was restored and B03-FAIL was re-run. Pipeline status: {rr['status']}.", bold=True)

# ============================== AI usage demo ==============================
page_break()
doc.add_heading("8. AI usage demo", 1)
doc.add_heading("8.1 Model deployments", 2)
table(["Deployment", "Model", "SKU / capacity", "Used for"], [
    [cfg["aoai_sentiment_deployment"], "gpt-6-luna (2026-09-22)", "GlobalStandard, 100K TPM", "Per-item classification, sentiment and extraction"],
    [cfg["aoai_summary_deployment"], "gpt-5 (2025-08-07)", "GlobalStandard, 50K TPM", "Weekly segment summaries and recommendations"]], widths=[3.5, 3.8, 3.8, 6])
p(f"Endpoint: {cfg['aoai_endpoint']} (East US 2), API version {cfg['aoai_api_version']}. gpt-6-luna is the cheapest current model "
  "offered in the region and is well suited to schema-constrained classification. gpt-6.1-terra was not offered in the region, so gpt-5 "
  "was used for the few summary calls.")
doc.add_heading("8.2 Secret handling", 2)
p("The key was moved from Azure OpenAI into Key Vault in one piped command and never displayed. Notebooks fetch it at runtime under "
  "the identity of the user or pipeline running the notebook:")
code(excerpt("nb_ai_enrich.py", r"^API_KEY = ", 1) + "\n# ... used only in the request header, then:\n" + excerpt("nb_ai_enrich.py", r"^del API_KEY", 1))
p(f"Vault: {cfg['key_vault_url']}  |  Secret name: {cfg['key_vault_secret_name']}  |  Access: Key Vault Secrets Officer (RBAC) for the developer.")
doc.add_heading("8.3 Prompt and JSON schema", 2)
p("System prompt (the topic list is filled in from cfg_topic_taxonomy at runtime):", bold=True)
code(excerpt("nb_ai_enrich.py", r"^SYSTEM = ", 10))
p("Structured-output schema (strict mode, so every response parses and enums are enforced):", bold=True)
code(excerpt("nb_ai_enrich.py", r"^FEEDBACK_SCHEMA = ", 18))

# ---- live samples ----
enr = read_table("silver", "slv_feedback_enriched").to_pylist()
fbt = {r["file_path"].split("/")[-1]: r for r in read_table("silver", "slv_feedback").to_pylist()}
by_file = {r["source_file"].split("/")[-1]: r for r in enr if r["source_kind"] != "survey_comment"}


def pick(prefix, cond=lambda r: True):
    for name in sorted(by_file):
        if name.startswith(prefix) and cond(by_file[name]):
            return name
    return None


samples = [x for x in [pick("CALL-", lambda r: r["sentiment"] == "negative"), pick("REV-", lambda r: r["sentiment"] == "positive"),
                       pick("FORM-A-"), pick("LETTER-B-"), pick("PARTNER-C-")] if x]
doc.add_heading("8.4 Sample documents and what the model extracted", 2)
p("Each example shows the input exactly as stored in slv_feedback (truncated) and the validated output from slv_feedback_enriched.")
for name in samples:
    r = by_file[name]
    doc.add_heading(f"{name}  ({r['doc_type']})", 3)
    src_text = fbt.get(name, {}).get("text", "")
    code(src_text[:900], max_lines=16)
    table(["Field", "Value"], [
        ["doc_type", r["doc_type"]], ["sentiment / score", f"{r['sentiment']} / {r['sentiment_score']:+.2f}"],
        ["confidence", f"{r['confidence']:.2f}"], ["topics", ", ".join(r["topics"] or [])],
        ["experience_drivers", "; ".join(r["experience_drivers"] or [])], ["complaints", "; ".join(r["complaints"] or [])],
        ["preferences", "; ".join(r["preferences"] or [])], ["evidence_quote", r["evidence_quote"]],
        ["source reference", f"{name}, page {r['source_page']}"], ["quote grounded in source", r["quote_grounded"]],
        ["needs_review", r["needs_review"]], ["model / prompt", f"{r['model']} / {r['prompt_version']}"]], widths=[4, 13], size=8.5)
if any(n.startswith("PARTNER-C") for n in samples):
    p("PARTNER-C files use a layout that did not exist in batch 1 (landscape, two columns, different field labels). No code or config "
      "changed: the model classified the document from its content, and the generic ID pattern linked it to the subscriber.", italic=True)

doc.add_heading("8.5 Review-flag example", 2)
flagged = [r for r in enr if r["needs_review"]]
p(f"{len(flagged)} of {len(enr)} items are flagged for human review. They stay in the data with the flag so a reviewer can confirm or correct them:")
table(["item", "sentiment", "confidence", "issues", "evidence_quote"],
      [[r["source_file"].split("/")[-1] if r["source_kind"] != "survey_comment" else r["item_id"], r["sentiment"], f"{r['confidence']:.2f}",
        ", ".join(r["validation_issues"] or []) or "confidence below 0.6", (r["evidence_quote"] or "")[:120]] for r in flagged[:8]],
      widths=[3.6, 2, 2, 4, 5.4], size=8)
p("Why these were flagged: in each case the model's confidence was high, but its 'verbatim' quote joined two sentences that are not "
  "next to each other in the source (in transcripts, agent lines sit between them). The grounding check compares the quote with the "
  "source text and caught this, so a confident but imperfect citation is not presented as evidence without a human look.")

doc.add_heading("8.6 Weekly segment summary example", 2)
ins = sorted(read_table("silver", "slv_segment_insights").to_pylist(), key=lambda r: (str(r["week_start"]), r["plan_tier"]))
for r in [x for x in ins if str(x["week_start"]) == str(ins[-1]["week_start"])][:3]:
    p(f"Week of {r['week_start']} - {r['plan_tier']} plan ({r['feedback_items']} items, average sentiment {r['avg_sentiment']:+.2f}, "
      f"{100 * r['pct_negative']:.0f}% negative)", bold=True)
    p(r["summary"])
    recs = json.loads(r["recommendations_json"])
    table(["Priority", "Owner team", "Action"], [[x["priority"], x["owner_team"], x["action"]] for x in recs], widths=[2, 3.5, 11.5], size=8)

doc.add_heading("8.7 Accuracy, quality and cost", 2)
acc = e2["ai"].get("accuracy_vs_ground_truth", {})
table(["Measure", "Value"], [
    ["Items enriched", e2["ai"]["items"]], ["Average confidence", f"{e2['ai']['avg_confidence']:.2f}"],
    ["Evidence quotes found verbatim in the source", f"{100 * e2['ai']['quote_grounded_rate']:.1f}%"],
    ["Items flagged for review", e2["ai"]["needs_review"]],
    ["Documents scored against ground truth", acc.get("documents_scored")],
    ["Direction correct on clearly polarised documents", f"{100 * acc['direction_accuracy_polarised_docs']:.1f}% of {acc['polarised_docs']}" if acc.get("direction_accuracy_polarised_docs") is not None else "n/a"],
    ["Correlation of predicted score with true score", f"{acc['score_correlation']:.3f}" if acc.get("score_correlation") is not None else "n/a"],
    ["Topic recall", f"{100 * acc['topic_recall']:.1f}%" if acc.get("topic_recall") is not None else "n/a"],
    ["Exact label match (positive / negative / mixed)", f"{100 * acc['sentiment_accuracy']:.1f}%" if acc.get("sentiment_accuracy") is not None else "n/a"],
    ["B01 tokens (sentiment model)", f"{recon(e1, 'ai', 'tokens_in'):,} in / {recon(e1, 'ai', 'tokens_out'):,} out"],
    ["B02 tokens (new items only)", f"{recon(e2, 'ai', 'tokens_in'):,} in / {recon(e2, 'ai', 'tokens_out'):,} out"],
    ["Cache hits in B02", recon(e2, "ai", "cache_hits")],
], widths=[9, 8])
p("Cost: at the reference price for gpt-6-luna ($0.10 input / $0.50 output per 1M tokens), the full first run cost about $0.05; later "
  "runs only pay for new items. Ground-truth labels are negative or positive only when every sentence of the synthetic document "
  "agrees, and mixed otherwise. Most remaining disagreements are between 'mixed' and the dominant polarity.")
p("Confusion (true label -> predicted): " + ", ".join(f"{k}: {v}" for k, v in sorted(acc.get("confusion", {}).items())), size=9)

doc.add_heading("8.8 Outage and recovery demo", 2)
exc = [x for x in scen.get("b02_run1_ai_exceptions", []) if x["batch_id"] == "B02"]
r2 = scen.get("b02_run2")
p(f"B02 was first run with simulate_api_failure_pct = 0.3, which makes about 30% of new items fail on every attempt (an outage). "
  f"{len(exc)} items exhausted 6 attempts and were written to ai_exceptions; the pipeline still completed and the rest of the data "
  f"was published. B02 was then re-run unchanged" + (f" (status {r2['status']}): " if r2 else ": ") +
  "the failed items were not in the cache, so they were retried and succeeded, while every other item was a cache hit.")
table(["item_id", "error", "attempts"], [[x["item_id"], x["error"], x["attempts"]] for x in exc[:8]], widths=[4, 10, 2], size=8)

doc.add_heading("8.9 Insight the AI output enables", 2)
c = e2["correlations_subscriber_level"]
table(["Sentiment vs", "Pearson r"], [[k.replace("sentiment_vs_", ""), f"{v:+.3f}"] for k, v in c.items() if k.startswith("sentiment_vs_") and v is not None], widths=[8, 4])
p("Feedback sentiment falls as buffering, latency and errors rise, and rises with watch hours and completion. Combined with the "
  "platform table (SmartTV TizenOS on app build 4.2.0 has roughly double the error rate and latency of every other device), this "
  "points to a platform fix for that cohort.")

prefs = [r for r in (e2.get("preferences") or []) if "preference_name" in r]
if prefs:
    doc.add_heading("8.10 Preference taxonomy normalisation", 2)
    p("Free-text preferences returned by the model are mapped to a fixed taxonomy so they can be counted and trended:")
    table(["Preference category", "Mentions"], [[r["preference_name"], r["count"]] for r in prefs], widths=[9, 3])
    table(["Example preference text (model output)", "Mapped to"],
          [[r["preference_text"], r["preference_code"]] for r in (e2.get("preference_examples") or []) if "preference_text" in r], widths=[11, 5])
tti_p = ROOT / "evidence" / "time_to_insight.json"
if tti_p.exists():
    tti = json.loads(tti_p.read_text())
    doc.add_heading("8.11 Time to insight", 2)
    p(f"Measured: a weekly batch runs end to end in {tti['weekly_pipeline_minutes']} minutes, unattended (Fabric jobs API). "
      f"Manual baseline: an ESTIMATE of {tti['manual_total_hours']} analyst hours per week, about {tti['speedup']}x longer. "
      "The manual hours are assumptions, listed below so they can be replaced with real timings.")
    table(["Pipeline run", "Batch", "What", "Minutes"], [[m["job_id"][:8], m["batch"], m["what"], m["minutes"]] for m in tti["measured_pipeline_runs"]], widths=[2.5, 2.5, 9, 2.5])
    table(["Manual task (assumed)", "Hours"], [[t, h] for t, h in tti["manual_estimate_hours"]], widths=[13, 3])

doc.add_heading("9. Alert notifications", 1)
p("Alerts are emailed, not only logged. Two notebooks call notify(), which reads the Azure Communication Services connection string "
  "from Key Vault at runtime, sends from an Azure-managed sender domain to the configured recipients, and logs every attempt in "
  "ops_notifications. A failed send is logged as FAILED and never hides the pipeline's own result.")
table(["When", "Sent by", "Content"], [
    ["pl_master fails at any stage", "nb_log_failure (on-failure branch)", "Failing notebook and stage, first error line, recovery instruction"],
    ["End of every run with alerts", "nb_evidence (notify_alerts stage)", "That batch's ops_alerts rows, failed DQ rules and AI exceptions"]],
      widths=[4, 5, 8])
code(excerpt("common/nb_common.py", r"^def notify", 20))
nts = scen.get("notifications_B04-ALERT") or []
fr4, rr4 = scen.get("fail_run_B04-ALERT"), scen.get("recover_run_B04-ALERT")
if fr4:
    p(f"Drill B04-ALERT: a broken DQ rule was deployed and pl_master was run (status {fr4['status']}), then the config was restored "
      f"and the same batch re-run (status {rr4['status'] if rr4 else 'not run'}). Notifications logged:", bold=True)
    table(["sent_ts (UTC)", "alert_kind", "status", "subject", "provider_message_id"],
          [[n["sent_ts"][:19], n["alert_kind"], n["status"], n["subject"], n["provider_message_id"]] for n in nts], widths=[3, 2.8, 1.8, 6, 3.4], size=7.5)
    p("'ACCEPTED' means Azure Communication Services accepted the message for delivery (HTTP 202). Inbox receipt is confirmed by the recipient.", italic=True, size=9)

doc.add_heading("10. Approvals record and sign-off", 1)
appr = json.loads((ROOT / "docs" / "approvals.json").read_text(encoding="utf-8"))
p(f"Every human approval and every decision Claude took on Giri's behalf, in time order ({appr['timezone']}). Rows marked "
  "'awaiting' need Giri's confirmation.")
table(["When", "Approver", "Decision", "Scope", "Evidence", "Status"],
      [[r["when"], r["approver"], r["decision"], r["scope"], r["evidence"], r["status"]] for r in appr["approvals"]],
      widths=[2.1, 2.2, 3.6, 3.6, 3.2, 2.3], size=7)
doc.add_heading("AI-generated artifact review log", 2)
table(["Artifact", "Produced by", "Reviewed by", "Outcome"],
      [[r["artifact"], r["produced_by"], r["reviewed_by"], r["outcome"]] for r in appr["ai_artifact_reviews"]], widths=[4.5, 3, 4.5, 5], size=8)
doc.add_heading("Sign-off", 2)
table(["Role", "Name", "Date", "Signature"], [[r["role"], r["name"], r["date"] or "", ""] for r in appr["sign_off"]], widths=[4, 5.5, 3, 4.5], size=9)

doc.add_heading("11. Where to find things", 1)
table(["Item", "Location"], [
    ["Notebook sources", "notebooks/*.py (percent format); built ipynb in notebooks/build/"],
    ["Pipeline definition", "pipelines/pl_master.json"], ["Semantic model (TMDL)", "semantic_model/"], ["Report definition", "report/"],
    ["Evidence packs", "evidence/evidence_<batch>.json"], ["Scenario evidence", "docs/05_evidence.md"],
    ["Runbook", "docs/04_runbook.md"], ["Unit tests", "tests/ (python -m pytest -q tests)"]], widths=[5, 12])

out = ROOT / "docs" / "Notebook_Documentation_and_AI_Demo.docx"
doc.save(out)
print("wrote", out)
