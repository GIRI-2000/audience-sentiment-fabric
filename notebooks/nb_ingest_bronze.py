# %% [markdown]
# # nb_ingest_bronze
# Metadata-driven ingestion. Reads `cfg_sources`, finds new files under `lh_bronze/Files/landing/...`,
# lands them as Delta tables with `_ingest_ts`, `_source_file`, `_file_date`, `_batch_id`.
# Malformed JSON is caught with PERMISSIVE mode + `_corrupt_record` and routed to `quarantine_events`.
# Idempotent: a re-run of the same `batch_id` deletes and reloads its own rows; files ingested by an
# earlier batch are skipped via `ingest_file_log`.

# %% [parameters]
batch_id = ""

# %% INCLUDE

# %%
import fnmatch
import re

if not batch_id:
    batch_id = "B" + now().strftime("%Y%m%d%H%M%S")
NB = "nb_ingest_bronze"
print("batch", batch_id)

# %% [markdown]
# ## 0. Load config files into control tables

# %%
with stage(batch_id, NB, "load_config") as st:
    for name in ["cfg_sources", "cfg_dq_rules", "cfg_topic_taxonomy", "cfg_preference_taxonomy"]:
        rows = json.loads(notebookutils.fs.head(fpath("bronze", f"config/{name}.json"), 10_000_000))
        for r in rows:
            for k, v in list(r.items()):
                if isinstance(v, (dict, list)):
                    r[k] = json.dumps(v)
        write(spark.createDataFrame(rows), "bronze", name)
    mapping = json.loads(notebookutils.fs.head(fpath("bronze", "config/cfg_survey_mapping.json"), 1_000_000))
    write(spark.createDataFrame([(k, json.dumps(v)) for k, v in mapping.items()], "version string, spec string"),
          "bronze", "cfg_survey_mapping")
    st["rows"] = read("bronze", "cfg_sources").count()

# %%
FILE_LOG_SCHEMA = "source_name string, file_path string, file_name string, size long, modified_ts long, batch_id string, logged_ts timestamp"
if not exists("bronze", "ingest_file_log"):
    write(spark.createDataFrame([], FILE_LOG_SCHEMA), "bronze", "ingest_file_log")
# idempotent re-run: forget files this batch logged in an earlier attempt
DeltaTable.forPath(spark, tpath("bronze", "ingest_file_log")).delete(F.col("batch_id") == batch_id)
already = {r.file_path for r in read("bronze", "ingest_file_log").select("file_path").collect()}
sources = [r.asDict() for r in read("bronze", "cfg_sources").where("active = true").collect()]


def file_date_col(regex):
    if not regex:
        return F.lit(None).cast("date")
    return F.to_date(F.regexp_extract(F.col("_source_file"), regex, 1), "yyyyMMdd")


def add_meta(df, regex):
    return (df.withColumn("_source_file", F.col("_metadata.file_path"))
              .withColumn("_file_date", file_date_col(regex))
              .withColumn("_ingest_ts", F.current_timestamp())
              .withColumn("_batch_id", F.lit(batch_id)))


EVENT_SCHEMA = T.StructType([
    T.StructField("event_id", T.StringType()), T.StructField("event_ts", T.StringType()),
    T.StructField("subscriber_id", T.StringType()), T.StructField("event_type", T.StringType()),
    T.StructField("session_id", T.StringType()),
    T.StructField("device", T.StructType([T.StructField("type", T.StringType()), T.StructField("os", T.StringType()),
                                          T.StructField("app_version", T.StringType())])),
    T.StructField("latency_ms", T.LongType()), T.StructField("error_code", T.StringType()),
    T.StructField("revision", T.IntegerType()), T.StructField("_corrupt_record", T.StringType())])

# %% [markdown]
# ## 1. Ingest every active source

# %%
summary = []
for src in sources:
    name = src["source_name"]
    with stage(batch_id, NB, f"ingest_{name}") as st:
        files = [f for f in ls_recursive(fpath("bronze", src["landing_path"]))
                 if fnmatch.fnmatch(f.name, src["file_pattern"]) and f.path not in already]
        log_recon(batch_id, name, "landing", "new_files", len(files))
        tbl = src["bronze_table"]
        delete_batch("bronze", tbl, batch_id)
        if not files:
            st["rows"] = 0
            st["message"] = "no new files"
            summary.append((name, 0, 0, 0))
            continue
        paths = [f.path for f in files]
        quarantined = 0
        if src["format"] == "csv":
            # read file by file so files with different headers (survey v1/v2) align by NAME, not position
            df = None
            for p in paths:
                one = spark.read.option("header", True).option("inferSchema", False).csv(p)
                one = add_meta(one, src["file_date_regex"]).withColumn("_schema_columns", F.lit(",".join(one.columns)))
                df = one if df is None else df.unionByName(one, allowMissingColumns=True)
            write(df, "bronze", tbl, mode="append", merge_schema=True)
            rows = df.count()
        elif src["format"] == "json":
            raw = (spark.read.schema(EVENT_SCHEMA).option("mode", "PERMISSIVE")
                   .option("columnNameOfCorruptRecord", "_corrupt_record").json(paths))
            raw = add_meta(raw, src["file_date_regex"]).cache()
            raw.count()
            good = raw.where(F.col("_corrupt_record").isNull()).drop("_corrupt_record")
            bad = (raw.where(F.col("_corrupt_record").isNotNull())
                      .select(F.col("_corrupt_record").alias("raw_record"), "_source_file", "_file_date", "_ingest_ts", "_batch_id")
                      .withColumn("reason", F.lit("malformed_json_or_type_mismatch")))
            write(good, "bronze", tbl, mode="append", merge_schema=True)
            delete_batch("silver", "quarantine_events", batch_id)
            write(bad, "silver", "quarantine_events", mode="append", merge_schema=True)
            rows, quarantined = good.count(), bad.count()
            log_recon(batch_id, name, "quarantine", "malformed_json", quarantined)
        else:  # binary documents
            df = (spark.read.format("binaryFile").load(paths)
                  .withColumnRenamed("path", "file_path")
                  .withColumn("_source_file", F.col("file_path"))
                  .withColumn("_file_date", file_date_col(src["file_date_regex"]))
                  .withColumn("_ingest_ts", F.current_timestamp()).withColumn("_batch_id", F.lit(batch_id)))
            write(df, "bronze", tbl, mode="append", merge_schema=True)
            rows = df.count()
        log_recon(batch_id, name, "bronze", "rows_landed", rows)
        log_df = spark.createDataFrame([(name, f.path, f.name, int(f.size), int(getattr(f, "modifyTime", 0) or 0),
                                         batch_id, now()) for f in files], FILE_LOG_SCHEMA)
        write(log_df, "bronze", "ingest_file_log", mode="append")
        st["rows"] = rows
        st["message"] = f"files={len(files)} quarantined={quarantined}"
        summary.append((name, len(files), rows, quarantined))

display(spark.createDataFrame(summary, "source string, files long, rows_landed long, quarantined long"))

# %%
notebookutils.notebook.exit(json.dumps({"batch_id": batch_id, "summary": summary}))
