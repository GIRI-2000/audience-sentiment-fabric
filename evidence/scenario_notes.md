## 2.8 Failure, recovery and idempotency drills

**Simulated Azure OpenAI outage (B02, first attempt).** `pl_master` ran with `simulate_api_failure_pct = 0.3`, so about 30% of the new items failed on every one of 6 attempts (exponential backoff 2-32 s). Pipeline status: **Completed**. 18 items were written to `ai_exceptions` and were not cached:

| item_id | error | attempts |
|---|---|---|
| SVY-R000339 | RuntimeError: HTTP 503 (simulated outage for exception-scenario test) | 6 |
| SVY-R000359 | RuntimeError: HTTP 503 (simulated outage for exception-scenario test) | 6 |
| 04c1db2dbecd8b26 | RuntimeError: HTTP 503 (simulated outage for exception-scenario test) | 6 |
| SVY-R000400 | RuntimeError: HTTP 503 (simulated outage for exception-scenario test) | 6 |
| SVY-R000342 | RuntimeError: HTTP 503 (simulated outage for exception-scenario test) | 6 |
| SVY-R000329 | RuntimeError: HTTP 503 (simulated outage for exception-scenario test) | 6 |
| SVY-R000363 | RuntimeError: HTTP 503 (simulated outage for exception-scenario test) | 6 |
| SVY-R000364 | RuntimeError: HTTP 503 (simulated outage for exception-scenario test) | 6 |
| SVY-R000321 | RuntimeError: HTTP 503 (simulated outage for exception-scenario test) | 6 |
| bd0d7f7fb385b5ec | RuntimeError: HTTP 503 (simulated outage for exception-scenario test) | 6 |
| SVY-R000361 | RuntimeError: HTTP 503 (simulated outage for exception-scenario test) | 6 |
| SVY-R000372 | RuntimeError: HTTP 503 (simulated outage for exception-scenario test) | 6 |

**Recovery and idempotency (B02 re-run with the same batch id).** Pipeline status: **Completed**. The failed items were retried and succeeded. Of 50 tables, 41 have identical row counts across the two runs. The tables that changed, and why:

| Table | Run 1 | Run 2 |
|---|---|---|
| gold.fact_feedback_sentiment | 324 | 342 |
| gold.fact_feedback_topic | 680 | 714 |
| gold.ops_alerts | 2 | 3 |
| gold.ops_dq_results | 24 | 36 |
| gold.ops_recon_log | 87 | 130 |
| gold.ops_run_log | 57 | 86 |
| silver.ai_cache | 322 | 340 |
| silver.ai_summary_cache | 32 | 47 |
| silver.slv_feedback_enriched | 324 | 342 |

Bronze and silver counts for viewing, events, subscribers and surveys are unchanged, so the re-run reloaded the batch without duplicating it. Only AI-derived tables and the append-only ops logs grew.

**Bad configuration deployed (B03-FAIL).** A DQ rule with an invalid `rule_type` was uploaded to `lh_bronze/Files/config`. Pipeline status: **Failed**. Activity outcome:

| Activity | Status |
|---|---|
| Set batch_id | Succeeded |
| Ingest to Bronze | Succeeded |
| Silver conform and DQ | Failed |
| Silver conform and DQ (automatic retry, policy retry = 1) | Failed |
| Log failure | Succeeded |
| Fail pipeline | Failed |

Failure rows in `ops_run_log`:

| notebook | stage | status | message |
|---|---|---|---|
| nb_silver | viewing | FAILED | ValueError: unknown rule_type regexp_typo Traceback (most recent call last):   File "/tmp/ipykernel_7444/463989031.py", line 329, in stage     yield ctx   File  |
| nb_silver | viewing | FAILED | ValueError: unknown rule_type regexp_typo Traceback (most recent call last):   File "/tmp/ipykernel_6441/463989031.py", line 329, in stage     yield ctx   File  |
| pl_master | pipeline | FAILED | pl_master run 8d0c1245-8479-40cd-8021-4c4a66e7d931 failed at nb_silver.viewing, nb_silver.viewing / ValueError: unknown rule_type regexp_typo Traceback (most re |

Alert raised in `ops_alerts`:

* `PIPELINE_FAILED`: pl_master run 8d0c1245-8479-40cd-8021-4c4a66e7d931 failed at nb_silver.viewing, nb_silver.viewing

**Recovery.** The correct config was restored and the same batch id was re-run. Pipeline status: **Completed** (13.1 min). Activities: Set batch_id Succeeded, Ingest to Bronze Succeeded, Silver conform and DQ Succeeded, AI enrichment Succeeded, Gold data product Succeeded, Evidence pack Succeeded.

## 2.9 Alert emails (drill B04-ALERT)

Alerts are emailed to the owner's signed-in account through Azure Communication Services and logged in `ops_notifications`. The bad-config drill was repeated as batch B04-ALERT: first run **Failed** (run id c82f05c1-78b0-4d06-b428-a978f324a268), then config restored and the same batch re-run: **Completed**.

| sent_ts (UTC) | alert_kind | status | subject | provider_message_id |
|---|---|---|---|---|
| 2026-11-28 17:43:06 | PIPELINE FAILED | ACCEPTED | [Audience Sentiment] PIPELINE FAILED - batch B04-ALERT (3 items) | 9c14d256-4324-4ae2-a139-471a2e795b70 |
| 2026-11-28 17:58:34 | Data quality alerts | ACCEPTED | [Audience Sentiment] Data quality alerts - batch B04-ALERT (3 items) | 0a8e79a9-77c8-4d8d-874c-0fb80929f693 |

`ACCEPTED` = Azure Communication Services accepted the email for delivery (HTTP 202). Giri confirmed at 23:22 IST (inbox screenshot) that the smoke-test email (22:59 IST) and the PIPELINE FAILED email (23:13 IST) arrived in the Inbox, not spam.
