# %% [markdown]
# # nb_log_failure
# On-failure branch of `pl_master`. Records the pipeline failure, the stage that failed (from
# `ops_run_log`), and raises an alert row in `ops_alerts`. Re-running `pl_master` with the same
# batch is safe because every stage is idempotent per batch.

# %% [parameters]
batch_id = ""
pipeline_run_id = ""

# %% INCLUDE

# %%
failed = []
if exists("gold", "ops_run_log"):
    failed = [r.asDict() for r in read("gold", "ops_run_log").where((F.col("batch_id") == batch_id) & (F.col("status") == "FAILED"))
              .select("notebook", "stage", "message").collect()]
where = ", ".join(f"{f['notebook']}.{f['stage']}" for f in failed) or "unknown stage (failed before logging)"
msg = f"pl_master run {pipeline_run_id} failed at {where}"
_log("ops_run_log", RUN_LOG_SCHEMA, [(batch_id, "pl_master", "pipeline", "FAILED", now(), now(), 0.0, None,
                                      (msg + " | " + (failed[0]["message"][:1500] if failed else ""))[:3000])])
write(spark.createDataFrame([(batch_id, "PIPELINE_FAILED", msg, "critical", now())],
                            "batch_id string, alert_type string, message string, severity string, raised_ts timestamp"),
      "gold", "ops_alerts", mode="append")
print(msg)

# %%
first_error = (failed[0]["message"].splitlines()[0][:300] if failed else "no stage logged an error")
notify(batch_id, "PIPELINE FAILED", [msg, f"First error: {first_error}",
                                     "Recovery: fix the cause, then re-run pl_master with the same batch_id."])
