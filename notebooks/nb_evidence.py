# %% [markdown]
# # nb_evidence
# Collects run evidence (row counts, reconciliation, DQ, quarantine, dedupe, late events, AI quality,
# correlations) into `lh_gold/Files/evidence/evidence_<batch>.json` and `ops_evidence_kpis`.
# AI accuracy is measured against the generator's ground-truth manifest (synthetic labels).

# %% [parameters]
batch_id = ""

# %% INCLUDE

# %%
NB = "nb_evidence"
assert batch_id, "batch_id is required"


def rows(df, n=20):
    if callable(df):  # lazily built: tolerate tables that do not exist yet (e.g. no AI exceptions so far)
        try:
            df = df()
        except Exception as ex:
            return [{"note": f"not available: {type(ex).__name__}"}]
    return [{k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in r.asDict().items()} for r in df.limit(n).collect()]


ev = {"batch_id": batch_id, "generated_utc": now().isoformat()}
with stage(batch_id, NB, "collect_evidence") as st:
    counts = {}
    for layer in ("bronze", "silver", "gold"):
        for it in notebookutils.fs.ls(f"{OL}/{LH[layer]}/Tables"):
            try:
                counts[f"{layer}.{it.name}"] = read(layer, it.name).count()
            except Exception as ex:
                counts[f"{layer}.{it.name}"] = f"error: {ex}"[:100]
    ev["table_row_counts"] = counts
    ev["recon_log_this_batch"] = rows(read("gold", "ops_recon_log").where(F.col("batch_id") == batch_id)
                                      .select("source", "layer", "metric", "row_count").orderBy("source", "layer"), 200)
    ev["dq_results_this_batch"] = rows(read("gold", "ops_dq_results").where(F.col("batch_id") == batch_id)
                                       .select("rule_id", "table_name", "severity", "rows_checked", "rows_failed", "pass_rate", "status", "detail"), 100)
    ev["run_log_this_batch"] = rows(read("gold", "ops_run_log").where(F.col("batch_id") == batch_id)
                                    .select("notebook", "stage", "status", "duration_s", "rows_out", "message").orderBy("start_ts"), 100)
    ev["quarantine_events_sample"] = rows(lambda: read("silver", "quarantine_events").select(F.substring("raw_record", 1, 160).alias("raw_record"),
                                          "reason", F.element_at(F.split("_source_file", "/"), -1).alias("file"), "_batch_id"), 8)
    ev["quarantine_events_by_batch"] = rows(lambda: read("silver", "quarantine_events").groupBy("_batch_id").count(), 20)
    ev["quarantine_events_dq"] = rows(lambda: read("silver", "quarantine_events_dq").groupBy("_batch_id", F.concat_ws(",", "_dq_failed").alias("rules")).count(), 20)
    ev["quarantine_viewing"] = rows(lambda: read("silver", "quarantine_viewing").groupBy(F.concat_ws(",", "_dq_failed").alias("rules")).count(), 20)
    ev["quarantine_feedback"] = rows(lambda: read("silver", "quarantine_feedback").select(F.element_at(F.split("file_path", "/"), -1).alias("file"), "reason", "_batch_id"), 20)
    ev["subscriber_id_crosswalk_sample"] = rows(read("silver", "map_subscriber_id").where("subscriber_id = 'SUB-00012' OR subscriber_id = 'SUB-00101'"), 20)
    ev["subscriber_id_variants"] = read("silver", "map_subscriber_id").count()
    ev["subscriber_unmapped_ids"] = read("silver", "map_subscriber_id").where("NOT is_mapped").count()
    ev["feedback_duplicates"] = rows(read("silver", "slv_feedback").where("is_duplicate")
                                     .select(F.element_at(F.split("file_path", "/"), -1).alias("duplicate_file"),
                                             F.element_at(F.split("duplicate_of", "/"), -1).alias("original_file"), "_batch_id"), 30)
    pe = read("silver", "slv_platform_events")
    ev["late_events"] = {"total_late": pe.where("is_late").count(),
                         "by_late_days": rows(pe.where("is_late").groupBy("late_days").count().orderBy("late_days"), 40),
                         "revised_events": pe.where("was_revised").count(),
                         "late_by_batch": rows(pe.where("is_late").groupBy("_batch_id").count(), 10),
                         "sample_revised": rows(pe.where("was_revised").select("event_id", "event_ts", "_file_date", "late_days", "revision", "latency_ms", "event_type"), 5)}
    sv = read("silver", "slv_survey")
    ev["surveys"] = {"rows_by_version_week": rows(sv.groupBy("survey_version", "survey_date").count().orderBy("survey_date"), 20),
                     "alerts": rows(read("gold", "ops_alerts").select("batch_id", "alert_type", "message").distinct(), 20)}
    enr = read("silver", "slv_feedback_enriched")
    ev["ai"] = {
        "items": enr.count(), "needs_review": enr.where("needs_review").count(),
        "quote_grounded_rate": enr.agg(F.avg(F.col("quote_grounded").cast("int"))).first()[0],
        "avg_confidence": enr.agg(F.avg("confidence")).first()[0],
        "sentiment_distribution": rows(enr.groupBy("sentiment").count(), 10),
        "doc_type_by_source": rows(enr.groupBy("source_kind", "doc_type").count().orderBy("source_kind"), 40),
        "new_layout_classification": rows(enr.where(F.col("source_file").contains("PARTNER-C")).select(
            F.element_at(F.split("source_file", "/"), -1).alias("file"), "doc_type", "sentiment", "confidence", "topics", "evidence_quote", "source_page"), 10),
        "exceptions": rows(lambda: read("silver", "ai_exceptions").groupBy("batch_id", "error").count(), 20),
        "sample_outputs": rows(enr.where("source_kind <> 'survey_comment'").select(
            F.element_at(F.split("source_file", "/"), -1).alias("file"), "source_page", "doc_type", "sentiment", "sentiment_score",
            "confidence", "topics", "complaints", "evidence_quote", "needs_review", "validation_issues").orderBy("item_id"), 8),
        "tokens": rows(read("gold", "ops_recon_log").where("source = 'ai' AND metric IN ('tokens_in','tokens_out','model_calls_ok','cache_hits')")
                       .groupBy("batch_id", "metric").agg(F.sum("row_count").alias("n")), 20),
    }
    # accuracy vs synthetic ground truth
    try:
        gt = json.loads(notebookutils.fs.head(fpath("bronze", "ground_truth/feedback_ground_truth.json"), 50_000_000))
        truth = {t["file"].split("/")[-1]: t for t in gt}
        pred = enr.where("source_kind <> 'survey_comment'").select("source_file", "sentiment", "sentiment_score", "topics").collect()
        n = agree = topic_hits = topic_total = 0
        confusion = {}
        pairs, polar_n, polar_ok = [], 0, 0
        for p in pred:
            t = truth.get(p.source_file.split("/")[-1])
            if not t:
                continue
            n += 1
            pairs.append((t["true_score"], p.sentiment_score))
            if abs(t["true_score"]) >= 0.5:  # clearly polarised documents: does the score point the right way?
                polar_n += 1
                polar_ok += int((t["true_score"] > 0) == (p.sentiment_score > 0))
            ps = "mixed" if p.sentiment == "neutral" else p.sentiment
            agree += int(ps == t["true_sentiment"])
            confusion[f"{t['true_sentiment']}->{p.sentiment}"] = confusion.get(f"{t['true_sentiment']}->{p.sentiment}", 0) + 1
            topic_total += len(t["true_topics"])
            topic_hits += len(set(t["true_topics"]) & set(p.topics or []))
        ev["ai"]["accuracy_vs_ground_truth"] = {"documents_scored": n, "sentiment_accuracy": round(agree / n, 3) if n else None,
                                                "topic_recall": round(topic_hits / topic_total, 3) if topic_total else None,
                                                "confusion": confusion,
                                                "score_correlation": spark.createDataFrame(pairs, "t double, p double").stat.corr("t", "p") if pairs else None,
                                                "direction_accuracy_polarised_docs": round(polar_ok / polar_n, 3) if polar_n else None,
                                                "polarised_docs": polar_n,
                                                "note": "neutral predictions are counted as mixed; labels are synthetic"}
    except Exception as ex:
        ev["ai"]["accuracy_vs_ground_truth"] = {"error": str(ex)[:300]}
    se = read("gold", "agg_subscriber_experience").where("feedback_items > 0")
    ev["correlations_subscriber_level"] = {
        "n_subscribers_with_feedback": se.count(),
        "sentiment_vs_buffering_per_view": se.stat.corr("avg_sentiment", "buffering_per_view"),
        "sentiment_vs_watch_hours": se.stat.corr("avg_sentiment", "watch_hours"),
        "sentiment_vs_completion_rate": se.stat.corr("avg_sentiment", "completion_rate"),
        "sentiment_vs_error_events": se.stat.corr("avg_sentiment", "error_events"),
        "sentiment_vs_avg_latency_ms": se.stat.corr("avg_sentiment", "avg_latency_ms")}
    ev["satisfaction_by_segment_week"] = rows(read("gold", "agg_viewer_satisfaction").select(
        "week_start", "segment_key", "satisfaction_score", "avg_sentiment", "avg_csat", "completion_rate", "buffering_per_view", "nps")
        .orderBy("week_start", "segment_key"), 40)
    ev["preferences"] = rows(lambda: read("gold", "fact_feedback_preference").join(read("gold", "dim_preference"), "preference_code")
                             .groupBy("preference_code", "preference_name").count().orderBy(F.col("count").desc()), 20)
    ev["preference_examples"] = rows(lambda: read("gold", "fact_feedback_preference").select("preference_text", "preference_code")
                                     .dropDuplicates(["preference_code"]).orderBy("preference_code"), 20)
    ev["recurring_concerns"] = rows(read("gold", "agg_recurring_concerns").orderBy(F.col("negative_mentions_total").desc()), 20)
    ev["segment_insights_sample"] = rows(read("gold", "agg_segment_insights").orderBy(F.col("week_start").desc()).select(
        "week_start", "segment_key", "feedback_items", "avg_sentiment", "summary", "top_issues_text"), 6)
    ev["recommendations_sample"] = rows(read("gold", "agg_segment_recommendations").orderBy(F.col("week_start").desc()), 8)
    payload = json.dumps(ev, indent=1, default=str)
    notebookutils.fs.put(fpath("gold", f"evidence/evidence_{batch_id}.json"), payload, True)
    notebookutils.fs.put(fpath("gold", "evidence/evidence_latest.json"), payload, True)
    st["rows"] = len(counts)

print(payload[:3000])

# %% [markdown]
# ## Alert notification
# Email the batch's data-quality and exception alerts (ops_alerts, failed DQ rules, AI exceptions) to the
# configured recipients. Every attempt is logged to ops_notifications.

# %%
with stage(batch_id, NB, "notify_alerts") as st:
    items = [f"{r.alert_type}: {r.message}" for r in read("gold", "ops_alerts").where(F.col("batch_id") == batch_id)
             .select("alert_type", "message").distinct().collect()]
    items += [f"DQ rule {r.rule_id} on {r.table_name}: {r.rows_failed} of {r.rows_checked} rows failed"
              for r in read("gold", "ops_dq_results").where((F.col("batch_id") == batch_id) & (F.col("status") == "FAIL"))
              .select("rule_id", "table_name", "rows_failed", "rows_checked").dropDuplicates(["rule_id"]).collect()]
    if exists("silver", "ai_exceptions"):
        n_exc = read("silver", "ai_exceptions").where(F.col("batch_id") == batch_id).select("item_id").distinct().count()
        if n_exc:
            items.append(f"AI enrichment: {n_exc} items failed after retries (logged in ai_exceptions; retried next run)")
    st["rows"] = len(items)
    st["message"] = notify(batch_id, "Data quality alerts", items) if items else "nothing to notify"
notebookutils.notebook.exit(json.dumps({"batch_id": batch_id}))
