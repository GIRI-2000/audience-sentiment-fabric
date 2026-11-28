# ---- nb_common.py : Spark helpers shared by all notebooks (inlined at deploy time) ----
import datetime
import json
import time
import traceback
import uuid
from contextlib import contextmanager

from delta.tables import DeltaTable
from pyspark.sql import Window
from pyspark.sql import functions as F
from pyspark.sql import types as T

WS_ID = "{{WS_ID}}"
LH = {"bronze": "{{LH_BRONZE}}", "silver": "{{LH_SILVER}}", "gold": "{{LH_GOLD}}"}
CFG = json.loads('''{{ENV_JSON}}''')
OL = f"abfss://{WS_ID}@onelake.dfs.fabric.microsoft.com"


def tpath(layer, table):
    return f"{OL}/{LH[layer]}/Tables/{table}"


def fpath(layer, rel=""):
    return f"{OL}/{LH[layer]}/Files/{rel}".rstrip("/")


def exists(layer, table):
    try:
        return DeltaTable.isDeltaTable(spark, tpath(layer, table))
    except Exception:
        return False


def read(layer, table):
    return spark.read.format("delta").load(tpath(layer, table))


def write(df, layer, table, mode="overwrite", merge_schema=False):
    w = df.write.format("delta").mode(mode)
    if mode == "overwrite":
        w = w.option("overwriteSchema", "true")
    if merge_schema:
        w = w.option("mergeSchema", "true")
    w.save(tpath(layer, table))


def delete_batch(layer, table, batch_id):
    """Idempotency: remove rows a previous attempt of this batch wrote."""
    if exists(layer, table):
        DeltaTable.forPath(spark, tpath(layer, table)).delete(F.col("_batch_id") == batch_id)


def now():
    return datetime.datetime.utcnow()


RUN_LOG_SCHEMA = T.StructType([
    T.StructField("batch_id", T.StringType()), T.StructField("notebook", T.StringType()),
    T.StructField("stage", T.StringType()), T.StructField("status", T.StringType()),
    T.StructField("start_ts", T.TimestampType()), T.StructField("end_ts", T.TimestampType()),
    T.StructField("duration_s", T.DoubleType()), T.StructField("rows_out", T.LongType()),
    T.StructField("message", T.StringType())])
RECON_SCHEMA = T.StructType([
    T.StructField("batch_id", T.StringType()), T.StructField("source", T.StringType()),
    T.StructField("layer", T.StringType()), T.StructField("metric", T.StringType()),
    T.StructField("row_count", T.LongType()), T.StructField("logged_ts", T.TimestampType())])
DQ_SCHEMA = T.StructType([
    T.StructField("batch_id", T.StringType()), T.StructField("rule_id", T.StringType()),
    T.StructField("table_name", T.StringType()), T.StructField("column_name", T.StringType()),
    T.StructField("severity", T.StringType()), T.StructField("action", T.StringType()),
    T.StructField("rows_checked", T.LongType()), T.StructField("rows_failed", T.LongType()),
    T.StructField("pass_rate", T.DoubleType()), T.StructField("status", T.StringType()),
    T.StructField("detail", T.StringType()), T.StructField("logged_ts", T.TimestampType())])


def _log(table, schema, rows):
    if rows:
        write(spark.createDataFrame(rows, schema), "gold", table, mode="append")


def log_recon(batch_id, source, layer, metric, count):
    _log("ops_recon_log", RECON_SCHEMA, [(batch_id, source, layer, metric, int(count), now())])


def log_dq(batch_id, rule_id, table, column, severity, action, checked, failed, detail=""):
    rate = 1.0 if checked == 0 else round(1 - failed / checked, 4)
    status = "PASS" if failed == 0 else ("FAIL" if severity == "error" else "WARN")
    _log("ops_dq_results", DQ_SCHEMA, [(batch_id, rule_id, table, column, severity, action, int(checked),
                                         int(failed), float(rate), status, detail, now())])


@contextmanager
def stage(batch_id, notebook, name):
    """Write a run_log row on success or failure; failures re-raise so the pipeline fails."""
    start = now()
    ctx = {"rows": None, "message": ""}
    try:
        yield ctx
        status = "SUCCEEDED"
    except Exception as e:
        status = "FAILED"
        ctx["message"] = (f"{type(e).__name__}: {e}\n" + traceback.format_exc())[-3000:]
        raise
    finally:
        end = now()
        _log("ops_run_log", RUN_LOG_SCHEMA, [(batch_id, notebook, name, status, start, end,
                                              (end - start).total_seconds(),
                                              None if ctx["rows"] is None else int(ctx["rows"]),
                                              str(ctx["message"])[:3000])])
        print(f"[{status}] {notebook}.{name} {(end - start).total_seconds():.1f}s rows={ctx['rows']} {str(ctx['message'])[:200]}")


NOTIFY_SCHEMA = T.StructType([
    T.StructField("batch_id", T.StringType()), T.StructField("alert_kind", T.StringType()),
    T.StructField("recipients", T.StringType()), T.StructField("subject", T.StringType()),
    T.StructField("status", T.StringType()), T.StructField("provider_message_id", T.StringType()),
    T.StructField("sent_ts", T.TimestampType())])


def notify(batch_id, kind, items):
    """Email an alert to the configured recipients via Azure Communication Services and log it to ops_notifications.

    The ACS connection string is read from Key Vault at runtime and never printed. Never raises: a failed
    notification is logged as FAILED so it cannot mask the original pipeline outcome."""
    subject, text = alert_email_content(batch_id, kind, items, CFG.get("workspace_name", ""))
    try:
        conn = notebookutils.credentials.getSecret(CFG["key_vault_url"], CFG["acs_secret_name"])
        ok, res = acs_send_email(conn, CFG["acs_sender"], CFG["alert_recipients"], subject, text)
        del conn
        status, mid = ("ACCEPTED" if ok else "FAILED"), (res if ok else "")
        if not ok:
            subject = subject + " | " + res[:200]
    except Exception as ex:
        status, mid, subject = "FAILED", "", subject + f" | {type(ex).__name__}: {str(ex)[:200]}"
    _log("ops_notifications", NOTIFY_SCHEMA, [(batch_id, kind, ",".join(CFG.get("alert_recipients", [])), subject, status, mid, now())])
    print(f"notification {kind}: {status} {mid}")
    return status


def dq_rules_for(table):
    rules = read("bronze", "cfg_dq_rules").where(F.col("table") == table).collect()
    return [r.asDict() for r in rules]


def apply_dq(df, table, batch_id):
    """Evaluate cfg_dq_rules for `table`. Returns (passed_df, quarantined_df).

    Rules with action=quarantine and severity=error remove rows; others only flag."""
    rules = dq_rules_for(table)
    df = df.withColumn("_dq_failed", F.array().cast("array<string>"))
    for r in rules:
        expr = build_dq_expression(r)
        df = df.withColumn("_dq_failed", F.when(F.coalesce(F.expr(expr), F.lit(False)), F.col("_dq_failed"))
                           .otherwise(F.array_union(F.col("_dq_failed"), F.array(F.lit(r["rule_id"])))))
    df = df.cache()
    total = df.count()
    hard = [r["rule_id"] for r in rules if r["action"] == "quarantine" and r["severity"] == "error"]
    for r in rules:
        failed = df.where(F.array_contains("_dq_failed", r["rule_id"])).count()
        log_dq(batch_id, r["rule_id"], table, r["column"], r["severity"], r["action"], total, failed,
               r.get("description", ""))
    hard_arr = F.array(*[F.lit(h) for h in hard]) if hard else F.array().cast("array<string>")
    is_bad = F.size(F.array_intersect(F.col("_dq_failed"), hard_arr)) > 0
    return df.where(~is_bad), df.where(is_bad)


def table_version(dt):
    return dt.history(1).select("version").first()[0]


def merge_metrics(dt, version_before):
    """operationMetrics of the MERGE just run; {} when it committed nothing (a no-op MERGE writes no new version)."""
    h = dt.history(1).select("version", "operationMetrics").first()
    return {} if h[0] == version_before else dict(h[1])


normalize_subscriber_id_udf =F.udf(normalize_subscriber_id, T.StringType())
content_hash_udf = F.udf(content_hash, T.StringType())


def ls_recursive(path):
    out = []
    try:
        items = notebookutils.fs.ls(path)
    except Exception:
        return out
    for it in items:
        if it.isDir:
            out.extend(ls_recursive(it.path))
        else:
            out.append(it)
    return out
# ---- end nb_common.py ----
