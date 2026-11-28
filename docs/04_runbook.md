# Runbook

## Prerequisites

* Azure CLI signed in (`az login`) with access to `rg-audience-sentiment` and **Key Vault Secrets Officer** (or User) on `kv-audsent-sqayl5`.
* Python 3.11 with `requests pypdf reportlab python-pptx pytest pyarrow`.
* Fabric workspace `WS_Audience_Sentiment_Analytics` on an active capacity.

All IDs live in `config/environment.json`. It holds no secrets.

## First-time setup

```powershell
cd deploy
python 01_workspace.py          # workspace + 3 lakehouses (idempotent)
python ..\data_generator\generate.py
python -m pip download pypdf==5.1.0 --no-deps -d libs
python 02_upload.py config      # cfg_*.json, pypdf wheel, ground truth
python 03_deploy_items.py       # 6 notebooks + pl_master
python 04_run.py pipeline B01   # first run creates the gold tables
python 05_semantic_model.py     # syncs the SQL endpoint metadata, then deploys the Direct Lake model
python 06_report.py             # 5-page report bound to the model
python dax.py refresh "EVALUATE ROW(\"sat\", [Satisfaction Score])"   # smoke-test the model
```

If the model refresh fails with `Invalid object name 'dbo.<table>'`, a new gold table has not reached the SQL analytics endpoint yet. Re-run `05_semantic_model.py`: it calls `refreshMetadata` on the endpoint before deploying.

## Normal run

1. Drop new files into `lh_bronze/Files/landing/<source>/` (or `python 02_upload.py batch2` for the demo).
2. Run `pl_master` (Fabric UI, or `python 04_run.py pipeline [batch_id]`).
3. Check the **Data quality & ops** report page, or `ops_run_log` / `ops_dq_results` / `ops_alerts`.
4. The evidence pack is written to `lh_gold/Files/evidence/evidence_<batch>.json`.

## Re-running and recovery

| Situation | What to do | Why it is safe |
|---|---|---|
| A stage failed | Fix the cause, then re-run `pl_master` with the **same** `batch_id` parameter | Bronze deletes and reloads the batch's own rows; silver uses MERGE; gold is rebuilt; AI results are cached |
| AI calls failed (rate limits, outage) | Re-run `nb_ai_enrich` or the pipeline | Failed items are in `ai_exceptions` and are not cached, so they are retried; successful items are cache hits |
| Bad config deployed (e.g. invalid DQ rule) | Restore the file in `lh_bronze/Files/config/`, re-run the batch | Config is reloaded at the start of every run |
| A survey week is missing | It shows in `ops_alerts` as `MISSING_SURVEY`; ask the survey vendor; when the file arrives, drop it in landing and run | Surveys are rebuilt from all bronze rows, so the late week slots in |
| Malformed events | Inspect `quarantine_events` (raw record, file, batch). Fix upstream; corrected events can be re-sent | MERGE on `event_id` inserts or updates; no duplicates |
| New PDF layout | Nothing to change. The model classifies type from content; check `needs_review` rows | Metadata parsing falls back to a generic subscriber-ID pattern |
| New survey version | Add a `vN` entry with its signature and renames to `cfg_survey_mapping.json`, upload, run | Unknown layouts raise `UNKNOWN_SURVEY_LAYOUT` alerts until mapped |
| New source | Add a row to `cfg_sources.json` (format, path, pattern, table), upload, run | Generic ingestion handles csv / json / binary |

## Monitoring checklist

* `ops_run_log`: every stage writes start, end, duration, rows and status. A `FAILED` row carries the error and traceback tail.
* `ops_recon_log`: per batch and source, new files, rows landed, duplicates removed, quarantined, inserted and updated rows, AI calls, cache hits and tokens.
* `ops_dq_results`: per rule, rows checked and failed, pass rate and status (`PASS` / `WARN` / `FAIL`).
* `ops_alerts`: missing survey weeks, unknown survey layouts, pipeline failures.

## Secrets

The Azure OpenAI key is only in Key Vault (`aoai-key`). To rotate it:

```powershell
$k = az cognitiveservices account keys regenerate -n aoai-audsent-giri -g rg-audience-sentiment --key-name key1 --query key1 -o tsv; az keyvault secret set --vault-name kv-audsent-sqayl5 -n aoai-key --value $k | Out-Null; Remove-Variable k
```

Notebooks read the latest version at runtime, so nothing else changes.

## Tests

```powershell
python -m pytest -q tests
```

## Clean up (when the capstone is over)

```powershell
az group delete -n rg-audience-sentiment
```

Then delete the Fabric workspace `WS_Audience_Sentiment_Analytics` from the Fabric portal.
