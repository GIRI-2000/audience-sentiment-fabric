# %% [markdown]
# # nb_silver
# Cleans and conforms bronze data into `lh_silver`:
# * subscriber ID standardisation + crosswalk `map_subscriber_id`
# * de-duplication (subscriber extracts, viewing rows, feedback documents)
# * DQ rules from `cfg_dq_rules` -> `ops_dq_results`, failing rows -> `quarantine_*`
# * late / revised platform events via Delta MERGE with `is_late` flag
# * survey column mapping per version + missing-week check
# * text extraction from PDFs and text files (pypdf)
#
# Idempotent per batch: incremental tables use MERGE on business keys; full-rebuild tables overwrite.

# %% [parameters]
batch_id = ""

# %%
# pypdf for PDF text extraction (pure Python). Inline install; falls back to a wheel stored in OneLake.
try:
    get_ipython().run_line_magic("pip", "install -q pypdf==5.1.0")
except Exception as e:
    print("inline pip unavailable:", e)

# %% INCLUDE

# %%
import io
import sys

NB = "nb_silver"
assert batch_id, "batch_id is required"
try:
    import pypdf
except ImportError:
    local = "/tmp/pypdf.whl"
    notebookutils.fs.cp(fpath("bronze", "libs/pypdf-5.1.0-py3-none-any.whl"), "file://" + local)
    sys.path.insert(0, local)
    import pypdf
print("pypdf", pypdf.__version__)

# %% [markdown]
# ## Subscribers: standardise IDs, crosswalk, dedupe per extract

# %%
with stage(batch_id, NB, "subscribers") as st:
    b = read("bronze", "brz_subscribers")
    s = (b.withColumn("subscriber_id_raw", F.col("subscriber_id"))
          .withColumn("subscriber_id", normalize_subscriber_id_udf("subscriber_id_raw"))
          .withColumn("extract_date", F.to_date("extract_date"))
          .withColumn("signup_date", F.to_date("signup_date")))
    xwalk = (s.groupBy("subscriber_id_raw").agg(F.first("subscriber_id").alias("subscriber_id"),
                                                 F.min("_ingest_ts").alias("first_seen_ts"),
                                                 F.count("*").alias("occurrences"))
               .withColumn("is_mapped", F.col("subscriber_id").isNotNull()))
    write(xwalk, "silver", "map_subscriber_id")
    good, bad = apply_dq(s, "slv_subscriber", batch_id)
    w = Window.partitionBy("subscriber_id", "extract_date").orderBy(F.col("_ingest_ts").desc(), "subscriber_id_raw")
    ranked = good.withColumn("_rn", F.row_number().over(w))
    dups = ranked.where("_rn > 1").count()
    clean = ranked.where("_rn = 1").drop("_rn", "_dq_failed")
    write(clean, "silver", "slv_subscriber")
    write(bad, "silver", "quarantine_subscribers")
    log_recon(batch_id, "subscribers", "silver", "raw_id_variants", xwalk.count())
    log_recon(batch_id, "subscribers", "silver", "duplicates_removed", dups)
    log_recon(batch_id, "subscribers", "silver", "rows", clean.count())
    log_recon(batch_id, "subscribers", "quarantine", "dq_failed", bad.count())
    st["rows"] = clean.count()
    st["message"] = f"duplicates_removed={dups}"

# %% [markdown]
# ## Content catalogue

# %%
with stage(batch_id, NB, "content") as st:
    c = (read("bronze", "brz_content")
         .withColumn("release_year", F.col("release_year").cast("int"))
         .withColumn("duration_min", F.col("duration_min").cast("int"))
         .withColumn("is_original", F.lower("is_original") == "true"))
    c = c.withColumn("_rn", F.row_number().over(Window.partitionBy("content_id").orderBy(F.col("_ingest_ts").desc())))
    c = c.where("_rn = 1").drop("_rn")
    write(c, "silver", "slv_content")
    st["rows"] = c.count()

# %% [markdown]
# ## Viewing activity: dedupe + DQ + MERGE (incremental)

# %%
with stage(batch_id, NB, "viewing") as st:
    v = read("bronze", "brz_viewing").where(F.col("_batch_id") == batch_id)
    raw_rows = v.count()
    content_ids = read("silver", "slv_content").select("content_id").withColumn("content_known", F.lit(True))
    v = (v.withColumn("subscriber_id_raw", F.col("subscriber_id"))
          .withColumn("subscriber_id", normalize_subscriber_id_udf("subscriber_id_raw"))
          .withColumn("start_ts", F.to_timestamp("start_ts"))
          .withColumn("view_date", F.to_date("start_ts"))
          .withColumn("watch_minutes", F.col("watch_minutes").cast("double"))
          .withColumn("completed", F.col("completed") == "Y")
          .withColumn("bitrate_kbps", F.col("bitrate_kbps").cast("int"))
          .withColumn("buffering_events", F.col("buffering_events").cast("int"))
          .join(content_ids, "content_id", "left")
          .withColumn("content_known", F.coalesce("content_known", F.lit(False))))
    deduped = v.dropDuplicates(["view_id"])
    dup_in_batch = raw_rows - deduped.count()
    good, bad = apply_dq(deduped, "slv_viewing", batch_id)
    good = good.withColumnRenamed("_dq_failed", "dq_flags")
    if not exists("silver", "slv_viewing"):
        write(good.limit(0), "silver", "slv_viewing")
    tgt = DeltaTable.forPath(spark, tpath("silver", "slv_viewing"))
    tgt.alias("t").merge(good.alias("s"), "t.view_id = s.view_id").whenNotMatchedInsertAll().execute()
    m = tgt.history(1).select("operationMetrics").first()[0]
    delete_batch("silver", "quarantine_viewing", batch_id)
    write(bad, "silver", "quarantine_viewing", mode="append", merge_schema=True)
    log_recon(batch_id, "viewing", "bronze", "rows_in_batch", raw_rows)
    log_recon(batch_id, "viewing", "silver", "duplicates_removed", dup_in_batch)
    log_recon(batch_id, "viewing", "silver", "rows_inserted", int(m.get("numTargetRowsInserted", 0)))
    log_recon(batch_id, "viewing", "quarantine", "dq_failed", bad.count())
    st["rows"] = int(m.get("numTargetRowsInserted", 0))
    st["message"] = f"in={raw_rows} dup={dup_in_batch} quarantined={bad.count()}"

# %% [markdown]
# ## Platform events: late-arriving and revised events via MERGE

# %%
with stage(batch_id, NB, "platform_events") as st:
    e = read("bronze", "brz_platform_events").where(F.col("_batch_id") == batch_id)
    raw_rows = e.count()
    e = (e.withColumn("subscriber_id_raw", F.col("subscriber_id"))
          .withColumn("subscriber_id", normalize_subscriber_id_udf("subscriber_id_raw"))
          .withColumn("event_ts", F.to_timestamp("event_ts"))
          .withColumn("event_date", F.to_date("event_ts"))
          .withColumn("revision", F.coalesce("revision", F.lit(1)))
          .withColumn("device_type", F.col("device.type")).withColumn("os", F.col("device.os"))
          .withColumn("app_version", F.col("device.app_version")).drop("device")
          .withColumn("late_days", F.greatest(F.lit(0), F.datediff("_file_date", "event_date")))
          .withColumn("is_late", F.col("late_days") > 0)
          .withColumn("is_error", F.col("event_type").isin("playback_error", "crash")))
    good, bad = apply_dq(e, "slv_platform_events", batch_id)
    good = good.withColumnRenamed("_dq_failed", "dq_flags")
    # within the batch keep the highest revision per event
    good = (good.withColumn("_rn", F.row_number().over(Window.partitionBy("event_id").orderBy(F.col("revision").desc(), F.col("_ingest_ts").desc())))
                .where("_rn = 1").drop("_rn"))
    late_in_batch = good.where("is_late").count()
    if not exists("silver", "slv_platform_events"):
        write(good.limit(0).withColumn("was_revised", F.lit(False)), "silver", "slv_platform_events")
    tgt = DeltaTable.forPath(spark, tpath("silver", "slv_platform_events"))
    upd = {c: f"s.{c}" for c in good.columns}
    upd["was_revised"] = "true"
    ins = dict(upd, was_revised="false")
    (tgt.alias("t").merge(good.alias("s"), "t.event_id = s.event_id")
        .whenMatchedUpdate(condition="s.revision > t.revision", set=upd)
        .whenNotMatchedInsert(values=ins).execute())
    m = tgt.history(1).select("operationMetrics").first()[0]
    delete_batch("silver", "quarantine_events_dq", batch_id)
    write(bad, "silver", "quarantine_events_dq", mode="append", merge_schema=True)
    ins_n, upd_n = int(m.get("numTargetRowsInserted", 0)), int(m.get("numTargetRowsUpdated", 0))
    log_recon(batch_id, "events", "bronze", "rows_in_batch", raw_rows)
    log_recon(batch_id, "events", "silver", "late_events_in_batch", late_in_batch)
    log_recon(batch_id, "events", "silver", "rows_inserted", ins_n)
    log_recon(batch_id, "events", "silver", "rows_updated_revised", upd_n)
    log_recon(batch_id, "events", "quarantine", "dq_failed", bad.count())
    st["rows"] = ins_n + upd_n
    st["message"] = f"in={raw_rows} late={late_in_batch} inserted={ins_n} updated={upd_n} dq_quarantined={bad.count()}"

# %% [markdown]
# ## Surveys: map columns per version, mergeSchema, missing-week check

# %%
with stage(batch_id, NB, "surveys") as st:
    mapping = {r.version: json.loads(r.spec) for r in read("bronze", "cfg_survey_mapping").collect()}
    b = read("bronze", "brz_surveys")
    versions = {r._source_file: detect_survey_version(r._schema_columns.split(","), mapping)
                for r in b.select("_source_file", "_schema_columns").distinct().collect()}
    unknown = [f for f, v in versions.items() if v is None]
    vmap = spark.createDataFrame(list(versions.items()), "_source_file string, survey_version string")
    s = b.join(vmap, "_source_file")
    # each version's rename map -> canonical columns (v1 satisfaction_1to5 becomes csat_score)
    for ver, spec in mapping.items():
        for src_col, dst_col in survey_rename_map(ver, mapping).items():
            if src_col in s.columns:
                s = s.withColumn(dst_col, F.when(F.col("survey_version") == ver, F.col(src_col))
                                 .otherwise(F.col(dst_col) if dst_col in s.columns else F.lit(None)))
    if "would_recommend" not in s.columns:
        s = s.withColumn("would_recommend", F.lit(None).cast("string"))
    s = (s.withColumn("subscriber_id_raw", F.col("subscriber_id"))
          .withColumn("subscriber_id", normalize_subscriber_id_udf("subscriber_id_raw"))
          .withColumn("survey_date", F.to_date("survey_date"))
          .withColumn("nps_score", F.col("nps_score").cast("int"))
          .withColumn("csat_score", F.col("csat_score").cast("int"))
          .withColumn("content_rating", F.col("content_rating").cast("int"))
          .withColumn("streaming_quality_rating", F.col("streaming_quality_rating").cast("int"))
          .withColumn("would_recommend", F.col("would_recommend") == "Y")
          .select("response_id", "subscriber_id", "subscriber_id_raw", "survey_date", "survey_version", "nps_score",
                  "csat_score", "content_rating", "streaming_quality_rating", "would_recommend", "comments",
                  "_source_file", "_ingest_ts", "_batch_id")
          .dropDuplicates(["response_id"]))
    good, bad = apply_dq(s, "slv_survey", batch_id)
    write(good.drop("_dq_failed"), "silver", "slv_survey")
    write(bad, "silver", "quarantine_survey")
    # expected weekly survey drops (Sundays) up to the latest data date seen in any landed file
    horizon = read("bronze", "brz_viewing").agg(F.max("_file_date")).first()[0]
    first = datetime.date(2026, 10, 11)
    expected = expected_periods(first, horizon - datetime.timedelta(days=(horizon.weekday() + 1) % 7))
    received = [r.survey_date for r in good.select("survey_date").distinct().collect()]
    missing = missing_periods(expected, received)
    log_dq(batch_id, "SURVEY_WEEK_PRESENT", "slv_survey", "survey_date", "error", "alert", len(expected), len(missing),
           "missing weeks: " + ",".join(d.isoformat() for d in missing))
    alerts = [(batch_id, "MISSING_SURVEY", f"Weekly survey file not received for week ending {d.isoformat()}", "high", now())
              for d in missing]
    alerts += [(batch_id, "UNKNOWN_SURVEY_LAYOUT", f"No column mapping matches {f}", "high", now()) for f in unknown]
    if alerts:
        write(spark.createDataFrame(alerts, "batch_id string, alert_type string, message string, severity string, raised_ts timestamp"),
              "gold", "ops_alerts", mode="append")
    log_recon(batch_id, "surveys", "silver", "rows", good.count())
    st["rows"] = good.count()
    st["message"] = f"versions={sorted(set(v for v in versions.values() if v))} missing_weeks={[d.isoformat() for d in missing]}"

# %% [markdown]
# ## Feedback documents: text extraction + duplicate detection

# %%
def extract(path, content):
    name = path.rsplit("/", 1)[-1]
    if name.lower().endswith(".pdf"):
        reader = pypdf.PdfReader(io.BytesIO(bytes(content)))
        pages = [(p.extract_text() or "").strip() for p in reader.pages]
        return pages
    return [bytes(content).decode("utf-8", errors="replace")]


with stage(batch_id, NB, "feedback_docs") as st:
    docs = read("bronze", "brz_feedback_docs").where(F.col("_batch_id") == batch_id).select(
        "file_path", "content", "length", "_file_date", "_ingest_ts", "_batch_id").collect()
    rows, failures = [], []
    for d in docs:
        folder = d.file_path.split("/landing/feedback/")[-1].split("/")[0]
        try:
            pages = extract(d.file_path, d.content)
            text = "\n".join(f"[page {i + 1}]\n{p}" for i, p in enumerate(pages)) if d.file_path.lower().endswith(".pdf") else pages[0]
            body = "\n".join(pages)
            sub, ddate = extract_doc_metadata(body)
            rows.append((content_hash(body)[:16], d.file_path, d.file_path.rsplit("/", 1)[-1], folder, text, len(body.strip()),
                         len(pages), content_hash(body), sub, ddate or d._file_date, d._ingest_ts, d._batch_id))
        except Exception as ex:
            failures.append((d.file_path, f"extraction_failed: {type(ex).__name__}: {ex}"[:500], d._batch_id, now()))
    schema = ("doc_id string, file_path string, file_name string, source_folder string, text string, text_length int, "
              "page_count int, content_hash string, subscriber_id string, doc_date date, _ingest_ts timestamp, _batch_id string")
    new = spark.createDataFrame(rows, schema)
    good, bad = apply_dq(new, "slv_feedback", batch_id)
    good = (good.drop("_dq_failed").withColumn("is_duplicate", F.lit(False))
                .withColumn("duplicate_of", F.lit(None).cast("string")))
    delete_batch("silver", "quarantine_feedback", batch_id)
    qrows = [(r.file_path, "dq_failed:" + ",".join(r._dq_failed), r._batch_id, now()) for r in bad.collect()] + failures
    if qrows or not exists("silver", "quarantine_feedback"):
        write(spark.createDataFrame(qrows, "file_path string, reason string, _batch_id string, quarantined_ts timestamp"),
              "silver", "quarantine_feedback", mode="append")
    # MERGE new docs by file path, then recompute duplicate flags over the whole corpus
    if not exists("silver", "slv_feedback"):
        write(good.limit(0), "silver", "slv_feedback")
    tgt = DeltaTable.forPath(spark, tpath("silver", "slv_feedback"))
    tgt.alias("t").merge(good.alias("s"), "t.file_path = s.file_path").whenNotMatchedInsertAll().execute()
    allfb = read("silver", "slv_feedback")
    w = Window.partitionBy("content_hash").orderBy("_ingest_ts", "file_path")
    allfb = (allfb.withColumn("_rn", F.row_number().over(w))
                  .withColumn("_first", F.first("file_path").over(w.rowsBetween(Window.unboundedPreceding, Window.unboundedFollowing)))
                  .withColumn("is_duplicate", F.col("_rn") > 1)
                  .withColumn("duplicate_of", F.when(F.col("_rn") > 1, F.col("_first")))
                  .drop("_rn", "_first"))
    allfb = allfb.withColumn("doc_id", F.substring(F.sha2("file_path", 256), 1, 16)).cache()
    allfb.count()
    write(allfb, "silver", "slv_feedback")
    dup_total = allfb.where("is_duplicate").count()
    log_recon(batch_id, "feedback", "bronze", "docs_in_batch", len(docs))
    log_recon(batch_id, "feedback", "silver", "docs_extracted", len(rows))
    log_recon(batch_id, "feedback", "silver", "duplicates_total", dup_total)
    log_recon(batch_id, "feedback", "quarantine", "extraction_or_dq_failed", len(qrows))
    st["rows"] = len(rows)
    st["message"] = f"docs={len(docs)} extracted={len(rows)} quarantined={len(qrows)} duplicates_total={dup_total}"

# %%
notebookutils.notebook.exit(json.dumps({"batch_id": batch_id}))
