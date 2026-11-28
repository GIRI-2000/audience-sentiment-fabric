# %% [markdown]
# # nb_gold
# Builds the **Viewer Experience and Audience Sentiment Insights** data product in `lh_gold`.
# Dimensions: dim_date, dim_subscriber (SCD2), dim_content, dim_platform_device, dim_topic, dim_segment.
# Facts: fact_viewing_activity, fact_platform_usage, fact_feedback_sentiment (+ fact_feedback_topic bridge),
# fact_survey_response. Aggregates: agg_viewer_satisfaction, agg_recurring_concerns,
# agg_sentiment_trend_segment, agg_subscriber_experience, agg_segment_insights.
# Full rebuild from silver on every run, so it is idempotent.

# %% [parameters]
batch_id = ""

# %% INCLUDE

# %%
NB = "nb_gold"
assert batch_id, "batch_id is required"
UNKNOWN_SK = -1


def date_key(col):
    return F.date_format(col, "yyyyMMdd").cast("int")


# %%
with stage(batch_id, NB, "dim_date") as st:
    d = spark.sql("SELECT explode(sequence(to_date('2026-09-01'), to_date('2026-12-31'), interval 1 day)) AS date")
    d = (d.withColumn("date_key", date_key("date")).withColumn("week_start", F.date_trunc("week", "date").cast("date"))
          .withColumn("week_label", F.concat(F.lit("Wk "), F.date_format("week_start", "dd MMM")))
          .withColumn("iso_week", F.weekofyear("date")).withColumn("month", F.date_format("date", "yyyy-MM"))
          .withColumn("month_name", F.date_format("date", "MMM yyyy")).withColumn("day_name", F.date_format("date", "EEE"))
          .withColumn("is_weekend", F.dayofweek("date").isin(1, 7)))
    write(d, "gold", "dim_date")
    st["rows"] = d.count()

# %% [markdown]
# ## dim_subscriber as SCD Type 2 (tracked: plan_tier, region, country, status)

# %%
with stage(batch_id, NB, "dim_subscriber_scd2") as st:
    s = read("silver", "slv_subscriber").select("subscriber_id", "first_name", "region", "country", "plan_tier",
                                                "age_band", "signup_date", "status", "extract_date")
    s = s.withColumn("_attr_hash", F.sha2(F.concat_ws("|", "plan_tier", "region", "country", "status"), 256))
    w = Window.partitionBy("subscriber_id").orderBy("extract_date")
    s = s.withColumn("_prev", F.lag("_attr_hash").over(w)).where(F.col("_prev").isNull() | (F.col("_prev") != F.col("_attr_hash")))
    s = (s.withColumn("_next_from", F.lead("extract_date").over(w))
          .withColumn("_rank", F.row_number().over(w))
          .withColumn("valid_from", F.when(F.col("_rank") == 1, F.lit("1900-01-01").cast("date")).otherwise(F.col("extract_date")))
          .withColumn("valid_to", F.coalesce(F.date_sub("_next_from", 1), F.lit("9999-12-31").cast("date")))
          .withColumn("is_current", F.col("_next_from").isNull())
          .withColumn("version", F.col("_rank"))
          .withColumn("subscriber_sk", F.xxhash64("subscriber_id", "valid_from"))
          .withColumn("segment_key", F.col("plan_tier"))
          .drop("_prev", "_next_from", "_rank", "_attr_hash", "extract_date"))
    unknown = spark.createDataFrame([(UNKNOWN_SK, "UNKNOWN", "Unknown", "Unknown", "Unknown", "Unknown", "Unknown", None, "unknown",
                                      datetime.date(1900, 1, 1), datetime.date(9999, 12, 31), True, 1, "Unknown")],
                                    "subscriber_sk long, subscriber_id string, first_name string, region string, country string, "
                                    "plan_tier string, age_band string, signup_date date, status string, valid_from date, "
                                    "valid_to date, is_current boolean, version int, segment_key string")
    dim_sub = s.unionByName(unknown).cache()
    write(dim_sub, "gold", "dim_subscriber")
    changed = dim_sub.where("version > 1").select("subscriber_id").distinct().count()
    log_recon(batch_id, "subscribers", "gold", "scd2_rows", dim_sub.count())
    log_recon(batch_id, "subscribers", "gold", "subscribers_with_history", changed)
    st["rows"] = dim_sub.count()
    st["message"] = f"subscribers_with_changes={changed}"


def with_sk(df, date_col):
    """Point-in-time SCD2 lookup: the subscriber version valid on the fact's date."""
    ds = read("gold", "dim_subscriber").select(F.col("subscriber_id").alias("_sid"), "subscriber_sk", "valid_from",
                                              "valid_to", "segment_key")
    j = df.join(ds, (df.subscriber_id == ds._sid) & (F.col(date_col) >= ds.valid_from) & (F.col(date_col) <= ds.valid_to), "left")
    return (j.withColumn("subscriber_sk", F.coalesce("subscriber_sk", F.lit(UNKNOWN_SK)))
             .withColumn("segment_key", F.coalesce("segment_key", F.lit("Unknown")))
             .drop("_sid", "valid_from", "valid_to"))


# %%
with stage(batch_id, NB, "small_dims") as st:
    c = read("silver", "slv_content").select("content_id", "title", "genre", "content_type", "release_year", "duration_min", "is_original")
    c = c.unionByName(spark.createDataFrame([("C9999", "Unknown title", "Unknown", "Unknown", None, None, False)], c.schema))
    write(c, "gold", "dim_content")
    v = read("silver", "slv_viewing").select("device_type", "os").withColumn("app_version", F.lit("n/a"))
    e = read("silver", "slv_platform_events").select("device_type", "os", "app_version")
    dev = (v.unionByName(e).na.fill({"device_type": "Unknown", "os": "Unknown", "app_version": "n/a"}).distinct()
             .withColumn("device_key", F.xxhash64("device_type", "os", "app_version"))
             .withColumn("is_legacy_build", F.col("app_version") == "4.2.0"))
    write(dev, "gold", "dim_platform_device")
    tax = read("bronze", "cfg_topic_taxonomy").select("topic_code", "topic_name", "topic_group", "synonyms")
    write(tax, "gold", "dim_topic")
    seg = spark.createDataFrame([("Basic", "Basic plan", "Ad-supported entry tier", 1), ("Standard", "Standard plan", "HD, no ads", 2),
                                 ("Premium", "Premium plan", "4K, 4 screens", 3), ("Unknown", "Unknown", "Unmatched subscriber", 9)],
                                "segment_key string, segment_name string, segment_description string, sort_order int")
    write(seg, "gold", "dim_segment")
    st["rows"] = c.count() + dev.count() + tax.count()

# %% [markdown]
# ## Facts

# %%
with stage(batch_id, NB, "fact_viewing_activity") as st:
    v = read("silver", "slv_viewing")
    v = with_sk(v, "view_date")
    f = (v.withColumn("date_key", date_key("view_date"))
          .withColumn("device_key", F.xxhash64(F.coalesce("device_type", F.lit("Unknown")), F.coalesce("os", F.lit("Unknown")), F.lit("n/a")))
          .withColumn("content_id", F.when(F.col("content_known"), F.col("content_id")).otherwise(F.lit("C9999")))
          .select("view_id", "date_key", "view_date", "start_ts", "subscriber_sk", "subscriber_id", "segment_key", "content_id",
                  "device_key", "watch_minutes", (F.col("watch_minutes") / 60).alias("watch_hours"),
                  F.col("completed").cast("int").alias("completed"), "bitrate_kbps", "buffering_events"))
    write(f, "gold", "fact_viewing_activity")
    st["rows"] = f.count()
    log_recon(batch_id, "viewing", "gold", "rows", st["rows"])

# %%
with stage(batch_id, NB, "fact_platform_usage") as st:
    e = with_sk(read("silver", "slv_platform_events"), "event_date")
    f = (e.withColumn("date_key", date_key("event_date"))
          .withColumn("device_key", F.xxhash64(F.coalesce("device_type", F.lit("Unknown")), F.coalesce("os", F.lit("Unknown")),
                                               F.coalesce("app_version", F.lit("n/a"))))
          .select("event_id", "date_key", "event_date", "event_ts", "subscriber_sk", "subscriber_id", "segment_key", "device_key",
                  "event_type", "session_id", "latency_ms", "error_code", F.col("is_error").cast("int").alias("is_error"),
                  F.col("is_late").cast("int").alias("is_late"), "late_days", "revision", "was_revised"))
    write(f, "gold", "fact_platform_usage")
    st["rows"] = f.count()
    log_recon(batch_id, "events", "gold", "rows", st["rows"])

# %%
with stage(batch_id, NB, "fact_feedback_sentiment") as st:
    fb = read("silver", "slv_feedback_enriched")
    fb = with_sk(fb.withColumn("subscriber_id", F.coalesce("subscriber_id", F.lit("UNKNOWN"))), "item_date")
    f = (fb.withColumn("date_key", date_key("item_date"))
           .withColumn("primary_topic", F.coalesce(F.element_at("topics", 1), F.lit("none")))
           .withColumn("is_negative", (F.col("sentiment") == "negative").cast("int"))
           .withColumn("is_positive", (F.col("sentiment") == "positive").cast("int"))
           .withColumn("source_file_name", F.element_at(F.split("source_file", "/"), -1))
           .withColumn("complaints_text", F.concat_ws("; ", "complaints"))
           .withColumn("drivers_text", F.concat_ws("; ", "experience_drivers"))
           .withColumn("preferences_text", F.concat_ws("; ", "preferences"))
           .select("item_id", "date_key", "item_date", "subscriber_sk", "subscriber_id", "segment_key", "source_kind", "doc_type",
                   "sentiment", "sentiment_score", "confidence", "is_negative", "is_positive", "needs_review", "quote_grounded",
                   "primary_topic", "evidence_quote", "summary", "complaints_text", "drivers_text", "preferences_text",
                   "source_file_name", "source_file", "source_page", "model", "prompt_version"))
    write(f, "gold", "fact_feedback_sentiment")
    bridge = fb.select("item_id", "item_date", "sentiment", "sentiment_score", F.explode("topics").alias("topic_code")) \
               .withColumn("date_key", date_key("item_date")).withColumn("is_negative", (F.col("sentiment") == "negative").cast("int"))
    write(bridge, "gold", "fact_feedback_topic")
    st["rows"] = f.count()
    log_recon(batch_id, "feedback", "gold", "rows", st["rows"])

# %% [markdown]
# ## Preference taxonomy: free-text preferences -> fixed categories (dim_preference + bridge)

# %%
with stage(batch_id, NB, "preference_taxonomy") as st:
    ptax = [r.asDict() for r in read("bronze", "cfg_preference_taxonomy").collect()]
    for r in ptax:
        r["keywords"] = json.loads(r["keywords"]) if isinstance(r["keywords"], str) else r["keywords"]
    dim_pref = spark.createDataFrame([(r["preference_code"], r["preference_name"], r["preference_group"], ", ".join(r["keywords"]))
                                      for r in ptax] + [("other", "Other / unmapped", "Other", "")],
                                     "preference_code string, preference_name string, preference_group string, keywords string")
    write(dim_pref, "gold", "dim_preference")
    map_udf = F.udf(lambda txt: normalize_preference(txt, ptax), T.StringType())
    fp = (read("silver", "slv_feedback_enriched")
          .select("item_id", "item_date", "sentiment", F.explode("preferences").alias("preference_text"))
          .where(F.length(F.trim("preference_text")) > 0)
          .withColumn("preference_code", map_udf("preference_text"))
          .withColumn("date_key", date_key("item_date")))
    fp = fp.join(read("gold", "fact_feedback_sentiment").select("item_id", "segment_key"), "item_id", "left")
    write(fp, "gold", "fact_feedback_preference")
    total, other = fp.count(), fp.where("preference_code = 'other'").count()
    log_recon(batch_id, "feedback", "gold", "preferences_total", total)
    log_recon(batch_id, "feedback", "gold", "preferences_unmapped", other)
    st["rows"] = total
    st["message"] = f"preferences={total} mapped={total - other} unmapped={other}"

# %%
with stage(batch_id, NB, "fact_survey_response") as st:
    s = with_sk(read("silver", "slv_survey"), "survey_date")
    f = (s.withColumn("date_key", date_key("survey_date"))
          .select("response_id", "date_key", "survey_date", "subscriber_sk", "subscriber_id", "segment_key", "survey_version",
                  "nps_score", "csat_score", "content_rating", "streaming_quality_rating",
                  F.col("would_recommend").cast("int").alias("would_recommend"),
                  F.when(F.col("nps_score") >= 9, 1).when(F.col("nps_score") <= 6, -1).otherwise(0).alias("nps_bucket")))
    write(f, "gold", "fact_survey_response")
    st["rows"] = f.count()

# %% [markdown]
# ## Aggregates

# %%
with stage(batch_id, NB, "agg_viewer_satisfaction") as st:
    fv = read("gold", "fact_viewing_activity").withColumn("week_start", F.date_trunc("week", "view_date").cast("date"))
    ff = read("gold", "fact_feedback_sentiment").withColumn("week_start", F.date_trunc("week", "item_date").cast("date"))
    fs = read("gold", "fact_survey_response").withColumn("week_start", F.date_trunc("week", "survey_date").cast("date"))
    keys = ["week_start", "segment_key"]
    a = (fv.groupBy(*keys).agg(F.sum("watch_hours").alias("watch_hours"), F.count("*").alias("views"),
                               F.avg("completed").alias("completion_rate"), F.avg("buffering_events").alias("buffering_per_view"))
           .join(ff.groupBy(*keys).agg(F.count("*").alias("feedback_items"), F.avg("sentiment_score").alias("avg_sentiment"),
                                      F.avg("is_negative").alias("pct_negative")), keys, "full")
           .join(fs.groupBy(*keys).agg(F.avg("csat_score").alias("avg_csat"), F.avg("nps_bucket").alias("nps_ratio"),
                                      F.count("*").alias("survey_responses")), keys, "full"))
    rows = []
    for r in a.collect():
        d = r.asDict()
        d["satisfaction_score"] = satisfaction_score(d["avg_sentiment"], d["avg_csat"], d["completion_rate"], d["buffering_per_view"])
        d["nps"] = None if d["nps_ratio"] is None else round(100 * d["nps_ratio"], 1)
        rows.append(d)
    out = spark.createDataFrame(rows, a.schema.add("satisfaction_score", T.DoubleType()).add("nps", T.DoubleType()))
    out = out.withColumn("date_key", date_key("week_start"))
    write(out, "gold", "agg_viewer_satisfaction")
    st["rows"] = out.count()

# %%
with stage(batch_id, NB, "agg_sentiment_trend_segment") as st:
    ff = read("gold", "fact_feedback_sentiment").withColumn("week_start", F.date_trunc("week", "item_date").cast("date"))
    ds = read("gold", "dim_subscriber").select("subscriber_sk", "region", "age_band")
    t = (ff.join(ds, "subscriber_sk", "left").groupBy("week_start", "segment_key", "region")
           .agg(F.count("*").alias("feedback_items"), F.avg("sentiment_score").alias("avg_sentiment"),
                F.avg("is_negative").alias("pct_negative"), F.avg("is_positive").alias("pct_positive"),
                F.avg("confidence").alias("avg_confidence"))
           .withColumn("date_key", date_key("week_start")))
    write(t, "gold", "agg_sentiment_trend_segment")
    st["rows"] = t.count()

# %%
with stage(batch_id, NB, "agg_recurring_concerns") as st:
    b = (read("gold", "fact_feedback_topic").where(F.col("sentiment").isin("negative", "mixed"))
         .withColumn("week_start", F.date_trunc("week", "item_date").cast("date")))
    weekly = b.groupBy("topic_code", "week_start").agg(F.count("*").alias("n")).collect()
    all_weeks = sorted({r.week_start for r in weekly})
    series = {}
    for r in weekly:
        series.setdefault(r.topic_code, {w: 0 for w in all_weeks})[r.week_start] = r.n
    week_totals = {r.week_start: r.n for r in b.groupBy("week_start").agg(F.countDistinct("item_id").alias("n")).collect()}
    flagged = recurring_concerns(series, min_weeks=3, window=4, min_mentions=3, week_totals=week_totals, min_share=0.2)
    quotes = {r.topic_code: r.q for r in read("gold", "fact_feedback_sentiment").where("is_negative = 1")
              .select(F.col("primary_topic").alias("topic_code"), "evidence_quote")
              .groupBy("topic_code").agg(F.first("evidence_quote").alias("q")).collect()}
    names = {r.topic_code: r.topic_name for r in read("gold", "dim_topic").collect()}
    rows = []
    for topic, s in series.items():
        weeks = sorted(s)
        info = flagged.get(topic)
        rows.append((topic, names.get(topic, topic), sum(s.values()), s[weeks[-1]] if weeks else 0,
                     info["weeks_present"] if info else sum(1 for w in weeks[-4:] if s[w] >= 2),
                     info["trend"] if info else "n/a", bool(info), quotes.get(topic)))
    out = spark.createDataFrame(rows, "topic_code string, topic_name string, negative_mentions_total long, "
                                      "negative_mentions_last_week long, weeks_present_last4 int, trend string, "
                                      "is_recurring boolean, sample_evidence string")
    write(out, "gold", "agg_recurring_concerns")
    st["rows"] = out.count()
    st["message"] = "recurring=" + ",".join(sorted(flagged))

# %%
with stage(batch_id, NB, "agg_subscriber_experience") as st:
    fv = read("gold", "fact_viewing_activity").groupBy("subscriber_id").agg(
        F.sum("watch_hours").alias("watch_hours"), F.count("*").alias("views"), F.avg("completed").alias("completion_rate"),
        F.avg("buffering_events").alias("buffering_per_view"))
    fp = read("gold", "fact_platform_usage").groupBy("subscriber_id").agg(
        F.sum("is_error").alias("error_events"), F.avg("latency_ms").alias("avg_latency_ms"), F.count("*").alias("events"))
    ff = read("gold", "fact_feedback_sentiment").groupBy("subscriber_id").agg(
        F.count("*").alias("feedback_items"), F.avg("sentiment_score").alias("avg_sentiment"))
    fs = read("gold", "fact_survey_response").groupBy("subscriber_id").agg(F.avg("csat_score").alias("avg_csat"))
    cur = read("gold", "dim_subscriber").where("is_current AND subscriber_sk <> -1").select("subscriber_id", "subscriber_sk", "plan_tier", "region", "segment_key")
    x = cur.join(fv, "subscriber_id", "left").join(fp, "subscriber_id", "left").join(ff, "subscriber_id", "left").join(fs, "subscriber_id", "left")
    rows = []
    for r in x.collect():
        d = r.asDict()
        d["satisfaction_score"] = satisfaction_score(d["avg_sentiment"], d["avg_csat"], d["completion_rate"], d["buffering_per_view"])
        rows.append(d)
    out = spark.createDataFrame(rows, x.schema.add("satisfaction_score", T.DoubleType()))
    write(out, "gold", "agg_subscriber_experience")
    st["rows"] = out.count()

# %%
with stage(batch_id, NB, "agg_segment_insights") as st:
    si = (read("silver", "slv_segment_insights").withColumnRenamed("plan_tier", "segment_key")
          .withColumn("date_key", date_key("week_start"))
          .withColumn("top_issues_text", F.concat_ws("; ", "top_issues")))
    recs = (si.select("week_start", "segment_key", "date_key",
                      F.explode(F.from_json("recommendations_json", "array<struct<action:string,owner_team:string,priority:string,rationale:string>>")).alias("r"))
              .select("week_start", "segment_key", "date_key", "r.*"))
    write(si.drop("top_issues"), "gold", "agg_segment_insights")
    write(recs, "gold", "agg_segment_recommendations")
    st["rows"] = si.count()

# %%
notebookutils.notebook.exit(json.dumps({"batch_id": batch_id}))
