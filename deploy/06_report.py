"""Generate and deploy the Power BI report `rpt_audience_sentiment` in PBIR folder format (definition/pages/visuals).

Five pages: Overview; Sentiment trend by segment; Drivers & complaints; Sentiment vs engagement;
Data quality & ops. Bound to sm_audience_sentiment.
"""
import json
import pathlib
import sys

import fabric as f

ROOT = pathlib.Path(__file__).resolve().parents[1]
cfg = json.loads((ROOT / "config" / "environment.json").read_text())
WS, SM = cfg["workspace_id"], cfg["semantic_model_id"]
_vid = [0]


def M(t, m):
    return ("m", t, m)


def C(t, c):
    return ("c", t, c)


def A(t, c, fn=0):  # 0 sum, 1 avg
    return ("a", t, c, fn)


def lit(v):
    return {"expr": {"Literal": {"Value": v}}}


def visual(vtype, x, y, w, h, roles, title=None, extra_objects=None):
    """One PBIR visual container (definition/pages/<page>/visuals/<name>/visual.json)."""
    _vid[0] += 1
    name = f"v{_vid[0]:03d}"
    qs = {}
    for role, fields in roles.items():
        projs = []
        for fld in fields:
            t = fld[1]
            src = {"SourceRef": {"Entity": t}}
            if fld[0] == "m":
                field, qref, nref = {"Measure": {"Expression": src, "Property": fld[2]}}, f"{t}.{fld[2]}", fld[2]
            elif fld[0] == "c":
                field, qref, nref = {"Column": {"Expression": src, "Property": fld[2]}}, f"{t}.{fld[2]}", fld[2]
            else:
                fn = "Sum" if fld[3] == 0 else "Average"
                field = {"Aggregation": {"Expression": {"Column": {"Expression": src, "Property": fld[2]}}, "Function": fld[3]}}
                qref, nref = f"{'Sum' if fld[3] == 0 else 'Avg'}({t}.{fld[2]})", f"{fn} of {fld[2]}"
            projs.append({"field": field, "queryRef": qref, "nativeQueryRef": nref})
        qs[role] = {"projections": projs}
    v = {"visualType": vtype, "query": {"queryState": qs}}
    if title:
        v["visualContainerObjects"] = {"title": [{"properties": {"show": lit("true"), "text": lit(f"'{title}'")}}]}
    if extra_objects:
        v["objects"] = extra_objects
    return {"$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/visualContainer/2.4.0/schema.json",
            "name": name, "position": {"x": x, "y": y, "z": _vid[0], "height": h, "width": w, "tabOrder": _vid[0]}, "visual": v}


def textbox(*_args, **_kw):
    return None  # page titles are shown by the page tabs; plain text boxes are omitted in PBIR


def cards(y, measures, x0=20, w=150, h=90, gap=8):
    return [visual("card", x0 + i * (w + gap), y, w, h, {"Values": [m]}) for i, m in enumerate(measures)]


FS, FV, FT, SR, FP = "fact_feedback_sentiment", "fact_viewing_activity", "fact_feedback_topic", "fact_survey_response", "fact_platform_usage"
week = C("dim_date", "week_start")
seg = C("dim_segment", "segment_name")

pages = []
pages.append(("Overview", [
    textbox(20, 5, 900, 40, "Viewer Experience & Audience Sentiment - Overview"),
    visual("slicer", 1060, 5, 200, 80, {"Values": [seg]}, "Segment"),
    *cards(95, [M(FS, "Satisfaction Score"), M(FS, "Avg Sentiment"), M(FS, "% Negative"), M(FV, "Watch Hours"),
                M(SR, "Avg CSAT"), M(SR, "NPS"), M(FS, "Feedback Items"), M(FS, "Needs Review")]),
    visual("lineChart", 20, 200, 620, 250, {"Category": [week], "Y": [M(FS, "Satisfaction Score")], "Series": [seg]},
           "Satisfaction score by week and segment"),
    visual("clusteredBarChart", 660, 200, 600, 250, {"Category": [C("dim_topic", "topic_name")], "Y": [M(FT, "Negative Topic Mentions")]},
           "Negative mentions by topic"),
    visual("tableEx", 20, 465, 1240, 240, {"Values": [C("agg_segment_insights", "week_start"), C("agg_segment_insights", "segment_key"),
                                                     C("agg_segment_insights", "summary"), C("agg_segment_insights", "top_issues_text")]},
           "AI weekly segment summaries"),
]))
pages.append(("Sentiment trend by segment", [
    textbox(20, 5, 900, 40, "Sentiment trend by segment"),
    visual("slicer", 1060, 5, 200, 80, {"Values": [C("dim_subscriber", "region")]}, "Region"),
    visual("lineChart", 20, 95, 820, 300, {"Category": [week], "Y": [M(FS, "Avg Sentiment")], "Series": [seg]},
           "Average sentiment score (-1..1) by week"),
    visual("clusteredColumnChart", 860, 95, 400, 300, {"Category": [seg], "Y": [M(FS, "% Negative"), M(FS, "% Positive")]},
           "% negative vs % positive by segment"),
    visual("clusteredColumnChart", 20, 410, 620, 290, {"Category": [C("dim_subscriber", "region")], "Y": [M(FS, "Avg Sentiment")], "Series": [seg]},
           "Average sentiment by region and segment"),
    visual("clusteredBarChart", 660, 410, 600, 290, {"Category": [C(FS, "doc_type")], "Y": [M(FS, "Feedback Items")], "Series": [C(FS, "sentiment")]},
           "Feedback by document type and sentiment"),
]))
pages.append(("Drivers & complaints", [
    textbox(20, 5, 900, 40, "Experience drivers, complaints and recurring concerns"),
    visual("clusteredBarChart", 440, 55, 400, 260, {"Category": [C("dim_preference", "preference_name")], "Y": [M("fact_feedback_preference", "Preference Mentions")]},
           "Viewer preferences (normalised taxonomy)"),
    visual("tableEx", 20, 55, 410, 260, {"Values": [C("agg_recurring_concerns", "topic_name"), A("agg_recurring_concerns", "negative_mentions_total"),
                                                   A("agg_recurring_concerns", "weeks_present_last4"), C("agg_recurring_concerns", "trend"),
                                                   C("agg_recurring_concerns", "is_recurring")]}, "Recurring concerns (auto-detected)"),
    visual("tableEx", 860, 55, 400, 260, {"Values": [C("agg_segment_recommendations", "priority"), C("agg_segment_recommendations", "owner_team"),
                                                    C("agg_segment_recommendations", "segment_key"), C("agg_segment_recommendations", "action")]},
           "AI recommendations"),
    visual("tableEx", 20, 330, 1240, 375, {"Values": [C(FS, "item_date"), C(FS, "doc_type"), C(FS, "sentiment"), A(FS, "sentiment_score", 1),
                                                     A(FS, "confidence", 1), C(FS, "primary_topic"), C(FS, "complaints_text"),
                                                     C(FS, "evidence_quote"), C(FS, "source_file_name"), A(FS, "source_page", 0),
                                                     C(FS, "needs_review")]}, "Feedback evidence with source references"),
]))
pages.append(("Sentiment vs engagement", [
    textbox(20, 5, 900, 40, "Sentiment vs viewing behaviour and platform performance"),
    visual("scatterChart", 20, 55, 620, 330, {"Category": [C("agg_subscriber_experience", "subscriber_id")],
                                             "X": [A("agg_subscriber_experience", "buffering_per_view")],
                                             "Y": [A("agg_subscriber_experience", "avg_sentiment")]},
           "Per subscriber: buffering per view (x) vs sentiment (y)"),
    visual("scatterChart", 660, 55, 600, 330, {"Category": [C("agg_subscriber_experience", "subscriber_id")],
                                              "X": [A("agg_subscriber_experience", "watch_hours")],
                                              "Y": [A("agg_subscriber_experience", "avg_sentiment")]},
           "Per subscriber: watch hours (x) vs sentiment (y)"),
    visual("tableEx", 20, 400, 620, 300, {"Values": [C("dim_platform_device", "device_type"), C("dim_platform_device", "os"),
                                                    C("dim_platform_device", "app_version"), M(FP, "Platform Events"), M(FP, "Error Rate"),
                                                    M(FP, "Avg Latency ms")]}, "Platform performance by device and app build"),
    visual("lineChart", 660, 400, 600, 300, {"Category": [week], "Y": [M(FV, "Buffering per View"), M(FS, "Avg Sentiment")]},
           "Buffering per view and sentiment by week"),
]))
pages.append(("Data quality & ops", [
    textbox(20, 5, 900, 40, "Data quality, reconciliation and operations"),
    visual("slicer", 1060, 5, 200, 80, {"Values": [C("ops_run_log", "batch_id")]}, "Batch"),
    *cards(95, [M("ops_dq_results", "DQ Pass Rate"), M("ops_dq_results", "DQ Rules Failed"), M("ops_recon_log", "Quarantined Rows"),
                M("ops_recon_log", "Duplicates Removed"), M(FP, "Late Events"), M("ops_run_log", "Failed Stages"), M("ops_alerts", "Open Alerts")]),
    visual("tableEx", 20, 200, 700, 250, {"Values": [C("ops_dq_results", "batch_id"), C("ops_dq_results", "rule_id"), C("ops_dq_results", "table_name"),
                                                    A("ops_dq_results", "rows_checked"), A("ops_dq_results", "rows_failed"), C("ops_dq_results", "status")]},
           "DQ rule results"),
    visual("tableEx", 740, 200, 520, 250, {"Values": [C("ops_alerts", "batch_id"), C("ops_alerts", "alert_type"), C("ops_alerts", "message")]}, "Alerts"),
    visual("tableEx", 20, 465, 700, 240, {"Values": [C("ops_recon_log", "batch_id"), C("ops_recon_log", "source"), C("ops_recon_log", "layer"),
                                                    C("ops_recon_log", "metric"), A("ops_recon_log", "row_count")]}, "Reconciliation log"),
    visual("tableEx", 740, 465, 520, 240, {"Values": [C("ops_run_log", "batch_id"), C("ops_run_log", "notebook"), C("ops_run_log", "stage"),
                                                     C("ops_run_log", "status"), A("ops_run_log", "duration_s")]}, "Run log"),
]))

SCHEMA = "https://developer.microsoft.com/json-schemas/fabric/item/report/definition"
THEME = "CY24SU10"
ws_name = cfg["workspace_name"]
parts = {
    "definition.pbir": json.dumps({
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definitionProperties/2.0.0/schema.json",
        "version": "4.0",
        "datasetReference": {"byConnection": {"connectionString":
            f"Data Source=powerbi://api.powerbi.com/v1.0/myorg/{ws_name};initial catalog=\"sm_audience_sentiment\";"
            f"integrated security=ClaimsToken;semanticmodelid={SM}"}}}, indent=2),
    f"StaticResources/SharedResources/BaseThemes/{THEME}.json": json.dumps({
        "name": THEME, "dataColors": ["#118DFF", "#12239E", "#E66C37", "#6B007B", "#E044A7", "#744EC2"],
        "foreground": "#252423", "background": "#FFFFFF", "tableAccent": "#118DFF"}, indent=2),
    "definition/version.json": json.dumps({"$schema": f"{SCHEMA}/versionMetadata/1.0.0/schema.json", "version": "2.0.0"}, indent=2),
    "definition/report.json": json.dumps({
        "$schema": f"{SCHEMA}/report/3.0.0/schema.json",
        "themeCollection": {"baseTheme": {"name": THEME, "reportVersionAtImport": {"visual": "1.8.93", "page": "1.3.20", "report": "2.0.43"},
                                          "type": "SharedResources"}},
        "resourcePackages": [{"name": "SharedResources", "type": "RegisteredResources",
                              "items": [{"name": THEME, "path": f"BaseThemes/{THEME}.json", "type": "BaseTheme"}]}],
        "settings": {"useStylableVisualContainerHeader": True}}, indent=2),
}
page_ids = []
for i, (pname, vis) in enumerate(pages):
    pid = f"ReportSection{i}"
    page_ids.append(pid)
    parts[f"definition/pages/{pid}/page.json"] = json.dumps({
        "$schema": f"{SCHEMA}/page/2.0.0/schema.json", "name": pid, "displayName": pname,
        "displayOption": "FitToPage", "height": 720, "width": 1280}, indent=2)
    for v in vis:
        if v is None:
            continue
        parts[f"definition/pages/{pid}/visuals/{v['name']}/visual.json"] = json.dumps(v, indent=2)
parts["definition/pages/pages.json"] = json.dumps({"$schema": f"{SCHEMA}/pagesMetadata/1.0.0/schema.json",
                                                   "pageOrder": page_ids, "activePageName": page_ids[0]}, indent=2)
out = ROOT / "report"
import shutil
if out.exists():
    shutil.rmtree(out)
for path, content in parts.items():
    fp = out / path
    fp.parent.mkdir(parents=True, exist_ok=True)
    fp.write_text(content, encoding="utf-8")
NAME = sys.argv[1] if len(sys.argv) > 1 else "rpt_audience_sentiment"
item = f.ensure_item(WS, NAME, "Report", parts, description="Audience sentiment & viewer experience report (PBIR)")
print("report", item["id"])
cfg["report_id"] = item["id"]
(ROOT / "config" / "environment.json").write_text(json.dumps(cfg, indent=2))
