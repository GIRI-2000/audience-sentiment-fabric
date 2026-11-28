"""Generate and deploy the Direct Lake semantic model `sm_audience_sentiment` over lh_gold.

Columns come from the live Delta schemas (read via OneLake), so the model always matches gold.
TMDL is also written to semantic_model/ in the repo for review.
"""
import json
import pathlib
import uuid

import fabric as f
from peek import read_schema

ROOT = pathlib.Path(__file__).resolve().parents[1]
cfg_path = ROOT / "config" / "environment.json"
cfg = json.loads(cfg_path.read_text())
WS, GOLD = cfg["workspace_id"], cfg["lakehouses"]["lh_gold"]
OUT = ROOT / "semantic_model" / "definition"

TABLES = ["dim_date", "dim_subscriber", "dim_content", "dim_platform_device", "dim_topic", "dim_segment",
          "fact_viewing_activity", "fact_platform_usage", "fact_feedback_sentiment", "fact_feedback_topic",
          "fact_survey_response", "dim_preference", "fact_feedback_preference", "agg_viewer_satisfaction", "agg_sentiment_trend_segment", "agg_recurring_concerns",
          "agg_subscriber_experience", "agg_segment_insights", "agg_segment_recommendations",
          "ops_run_log", "ops_recon_log", "ops_dq_results", "ops_alerts"]

RELATIONSHIPS = [
    ("fact_viewing_activity", "date_key", "dim_date", "date_key"),
    ("fact_viewing_activity", "subscriber_sk", "dim_subscriber", "subscriber_sk"),
    ("fact_viewing_activity", "content_id", "dim_content", "content_id"),
    ("fact_viewing_activity", "device_key", "dim_platform_device", "device_key"),
    ("fact_viewing_activity", "segment_key", "dim_segment", "segment_key"),
    ("fact_platform_usage", "date_key", "dim_date", "date_key"),
    ("fact_platform_usage", "subscriber_sk", "dim_subscriber", "subscriber_sk"),
    ("fact_platform_usage", "device_key", "dim_platform_device", "device_key"),
    ("fact_platform_usage", "segment_key", "dim_segment", "segment_key"),
    ("fact_feedback_sentiment", "date_key", "dim_date", "date_key"),
    ("fact_feedback_sentiment", "subscriber_sk", "dim_subscriber", "subscriber_sk"),
    ("fact_feedback_sentiment", "segment_key", "dim_segment", "segment_key"),
    ("fact_feedback_sentiment", "primary_topic", "dim_topic", "topic_code"),
    ("fact_feedback_topic", "topic_code", "dim_topic", "topic_code"),
    ("fact_feedback_topic", "date_key", "dim_date", "date_key"),
    ("fact_survey_response", "date_key", "dim_date", "date_key"),
    ("fact_survey_response", "subscriber_sk", "dim_subscriber", "subscriber_sk"),
    ("fact_survey_response", "segment_key", "dim_segment", "segment_key"),
    ("agg_viewer_satisfaction", "date_key", "dim_date", "date_key"),
    ("agg_viewer_satisfaction", "segment_key", "dim_segment", "segment_key"),
    ("agg_sentiment_trend_segment", "date_key", "dim_date", "date_key"),
    ("agg_sentiment_trend_segment", "segment_key", "dim_segment", "segment_key"),
    ("agg_subscriber_experience", "subscriber_sk", "dim_subscriber", "subscriber_sk"),
    ("agg_segment_insights", "date_key", "dim_date", "date_key"),
    ("agg_segment_insights", "segment_key", "dim_segment", "segment_key"),
    ("agg_segment_recommendations", "date_key", "dim_date", "date_key"),
    ("agg_segment_recommendations", "segment_key", "dim_segment", "segment_key"),
    ("agg_recurring_concerns", "topic_code", "dim_topic", "topic_code"),
    ("fact_feedback_preference", "preference_code", "dim_preference", "preference_code"),
    ("fact_feedback_preference", "date_key", "dim_date", "date_key"),
    ("fact_feedback_preference", "segment_key", "dim_segment", "segment_key"),
]

MEASURES = {
    "fact_viewing_activity": [
        ("Watch Hours", "SUM(fact_viewing_activity[watch_hours])", "#,0"),
        ("Views", "COUNTROWS(fact_viewing_activity)", "#,0"),
        ("Active Viewers", "DISTINCTCOUNT(fact_viewing_activity[subscriber_id])", "#,0"),
        ("Completion Rate", "AVERAGE(fact_viewing_activity[completed])", "0.0%"),
        ("Buffering per View", "AVERAGE(fact_viewing_activity[buffering_events])", "0.00"),
    ],
    "fact_platform_usage": [
        ("Platform Events", "COUNTROWS(fact_platform_usage)", "#,0"),
        ("Error Events", "SUM(fact_platform_usage[is_error])", "#,0"),
        ("Error Rate", "DIVIDE(SUM(fact_platform_usage[is_error]), COUNTROWS(fact_platform_usage))", "0.0%"),
        ("Late Events", "SUM(fact_platform_usage[is_late])", "#,0"),
        ("Avg Latency ms", "AVERAGE(fact_platform_usage[latency_ms])", "#,0"),
    ],
    "fact_feedback_sentiment": [
        ("Feedback Items", "COUNTROWS(fact_feedback_sentiment)", "#,0"),
        ("Avg Sentiment", "AVERAGE(fact_feedback_sentiment[sentiment_score])", "0.00"),
        ("% Negative", "DIVIDE(SUM(fact_feedback_sentiment[is_negative]), COUNTROWS(fact_feedback_sentiment))", "0.0%"),
        ("% Positive", "DIVIDE(SUM(fact_feedback_sentiment[is_positive]), COUNTROWS(fact_feedback_sentiment))", "0.0%"),
        ("Avg Confidence", "AVERAGE(fact_feedback_sentiment[confidence])", "0.00"),
        ("Needs Review", "CALCULATE(COUNTROWS(fact_feedback_sentiment), fact_feedback_sentiment[needs_review] = TRUE())", "#,0"),
        ("Satisfaction Score",
         "VAR s = [Avg Sentiment] VAR c = [Avg CSAT] VAR r = [Completion Rate] VAR b = [Buffering per View] "
         "VAR num = IF(ISBLANK(s), 0, 0.4 * (s + 1) / 2) + IF(ISBLANK(c), 0, 0.3 * (c - 1) / 4) + IF(ISBLANK(r), 0, 0.2 * r) "
         "+ IF(ISBLANK(b), 0, 0.1 * (1 - MIN(b, 10) / 10)) "
         "VAR w = IF(ISBLANK(s), 0, 0.4) + IF(ISBLANK(c), 0, 0.3) + IF(ISBLANK(r), 0, 0.2) + IF(ISBLANK(b), 0, 0.1) "
         "RETURN IF(w = 0, BLANK(), 100 * num / w)", "0.0"),
    ],
    "fact_feedback_topic": [
        ("Topic Mentions", "COUNTROWS(fact_feedback_topic)", "#,0"),
        ("Negative Topic Mentions", "SUM(fact_feedback_topic[is_negative])", "#,0"),
    ],
    "fact_feedback_preference": [
        ("Preference Mentions", "COUNTROWS(fact_feedback_preference)", "#,0"),
        ("% Preferences Mapped", "DIVIDE(CALCULATE(COUNTROWS(fact_feedback_preference), fact_feedback_preference[preference_code] <> \"other\"), COUNTROWS(fact_feedback_preference))", "0.0%"),
    ],
    "fact_survey_response": [
        ("Survey Responses", "COUNTROWS(fact_survey_response)", "#,0"),
        ("Avg CSAT", "AVERAGE(fact_survey_response[csat_score])", "0.00"),
        ("NPS", "100 * AVERAGE(fact_survey_response[nps_bucket])", "0"),
    ],
    "ops_dq_results": [
        ("DQ Pass Rate", "AVERAGE(ops_dq_results[pass_rate])", "0.0%"),
        ("DQ Rules Failed", "CALCULATE(COUNTROWS(ops_dq_results), ops_dq_results[status] = \"FAIL\")", "#,0"),
        ("DQ Rows Failed", "SUM(ops_dq_results[rows_failed])", "#,0"),
    ],
    "ops_recon_log": [
        ("Quarantined Rows", "CALCULATE(SUM(ops_recon_log[row_count]), ops_recon_log[layer] = \"quarantine\")", "#,0"),
        ("Duplicates Removed", "CALCULATE(SUM(ops_recon_log[row_count]), ops_recon_log[metric] = \"duplicates_removed\")", "#,0"),
    ],
    "ops_run_log": [
        ("Stage Runs", "COUNTROWS(ops_run_log)", "#,0"),
        ("Failed Stages", "CALCULATE(COUNTROWS(ops_run_log), ops_run_log[status] = \"FAILED\")", "#,0"),
    ],
    "ops_alerts": [("Open Alerts", "COUNTROWS(ops_alerts)", "#,0")],
}


def tmdl_type(t):
    if not isinstance(t, str):
        return None  # arrays / structs / maps are not supported in Direct Lake
    if t in ("integer", "long", "short", "byte"):
        return "int64"
    if t in ("double", "float") or t.startswith("decimal"):
        return "double"
    if t == "boolean":
        return "boolean"
    if t in ("date", "timestamp", "timestamp_ntz"):
        return "dateTime"
    if t == "string":
        return "string"
    return None


def q(name):
    return f"'{name}'" if any(c in name for c in " %-") else name


def table_tmdl(name, schema):
    lines = [f"table {name}", f"\tlineageTag: {uuid.uuid5(uuid.NAMESPACE_URL, name)}", f"\tsourceLineageTag: [dbo].[{name}]", ""]
    for mname, expr, fmt in MEASURES.get(name, []):
        lines += [f"\tmeasure {q(mname)} = {expr}", f"\t\tformatString: {fmt}",
                  f"\t\tlineageTag: {uuid.uuid5(uuid.NAMESPACE_URL, name + mname)}", ""]
    for fname, ftype in schema:
        dt = tmdl_type(ftype)
        if dt is None:
            continue
        summ = "sum" if dt in ("int64", "double") and not fname.endswith(("_key", "_sk", "_id")) else "none"
        lines += [f"\tcolumn {q(fname)}", f"\t\tdataType: {dt}",
                  f"\t\tlineageTag: {uuid.uuid5(uuid.NAMESPACE_URL, name + '.' + fname)}",
                  f"\t\tsourceLineageTag: {fname}", f"\t\tsummarizeBy: {summ}", f"\t\tsourceColumn: {fname}"]
        if dt == "dateTime":
            lines.append("\t\tformatString: yyyy-mm-dd")
        lines += ["", f"\t\tannotation SummarizationSetBy = Automatic", ""]
    lines += [f"\tpartition {name} = entity", "\t\tmode: directLake", "\t\tsource",
              f"\t\t\tentityName: {name}", "\t\t\tschemaName: dbo", "\t\t\texpressionSource: DatabaseQuery", ""]
    return "\n".join(lines)


def main():
    lh = f.get(f"/workspaces/{WS}/lakehouses/{GOLD}")
    sql = lh["properties"]["sqlEndpointProperties"]
    # Direct Lake reads through the SQL endpoint's metadata: sync it so newly created gold tables are visible
    f.post(f"/workspaces/{WS}/sqlEndpoints/{sql['id']}/refreshMetadata", {})
    parts = {"definition.pbism": json.dumps({"version": "4.0", "settings": {}})}
    parts["definition/database.tmdl"] = "database\n\tcompatibilityLevel: 1604\n"
    model = ["model Model", "\tculture: en-US", "\tdefaultPowerBIDataSourceVersion: powerBI_V3",
             "\tsourceQueryCulture: en-US", "\tdataAccessOptions", "\t\tlegacyRedirects", "\t\treturnErrorValuesAsNull", ""]
    model += [f"ref table {t}" for t in TABLES]
    parts["definition/model.tmdl"] = "\n".join(model) + "\n"
    parts["definition/expressions.tmdl"] = (
        "expression DatabaseQuery =\n\t\tlet\n"
        f"\t\t    database = Sql.Database(\"{sql['connectionString']}\", \"{sql['id']}\")\n"
        "\t\tin\n\t\t    database\n"
        f"\tlineageTag: {uuid.uuid5(uuid.NAMESPACE_URL, 'DatabaseQuery')}\n\n"
        "\tannotation PBI_IncludeFutureArtifacts = False\n")
    schemas = {}
    for t in TABLES:
        sch = read_schema("gold", t)
        schemas[t] = {n for n, _ in sch}
        parts[f"definition/tables/{t}.tmdl"] = table_tmdl(t, sch)
    rel = []
    for ft, fc, tt, tc in RELATIONSHIPS:
        assert fc in schemas[ft] and tc in schemas[tt], (ft, fc, tt, tc)
        rel += [f"relationship {uuid.uuid5(uuid.NAMESPACE_URL, ft + fc + tt)}", f"\tfromColumn: {ft}.{fc}", f"\ttoColumn: {tt}.{tc}", ""]
    parts["definition/relationships.tmdl"] = "\n".join(rel)
    for p, c in parts.items():
        out = ROOT / "semantic_model" / p
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(c, encoding="utf-8")
    item = f.ensure_item(WS, "sm_audience_sentiment", "SemanticModel", parts,
                         description="Direct Lake model over lh_gold: viewer experience and audience sentiment")
    cfg["semantic_model_id"] = item["id"]
    cfg_path.write_text(json.dumps(cfg, indent=2))
    print("semantic model", item["id"])


if __name__ == "__main__":
    main()
