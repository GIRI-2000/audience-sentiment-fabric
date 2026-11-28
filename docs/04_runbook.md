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
* **Email alerts** go to the addresses in `config/environment.json` (`alert_recipients`) from the Azure Communication Services sender `acs_sender`: one email when `pl_master` fails (from `nb_log_failure`) and one per run listing that batch's alerts, failed DQ rules and AI exceptions (from `nb_evidence`). Every attempt is logged in `ops_notifications` with status and provider message id.
* To change recipients: edit `alert_recipients`, then run `python 03_deploy_items.py`.

## Secrets

The Azure OpenAI key (`aoai-key`) and the email connection string (`acs-connection-string`) are only in Key Vault. To rotate the OpenAI key:

```powershell
$k = az cognitiveservices account keys regenerate -n aoai-audsent-giri -g rg-audience-sentiment --key-name key1 --query key1 -o tsv; az keyvault secret set --vault-name kv-audsent-sqayl5 -n aoai-key --value $k | Out-Null; Remove-Variable k
```

Notebooks read the latest version at runtime, so nothing else changes.

## Source control

* Code repository: `https://github.com/GIRI-2000/audience-sentiment-fabric` (private). Push from this folder with `git push`; run `python deploy/scan_secrets.py` first (it checks the working tree and the full history for the real keys and key-like strings).
* **Fabric Git integration (manual, one time).** Fabric connects to GitHub with a fine-grained personal access token that only the repo owner should create and enter. Steps:
  1. GitHub > Settings > Developer settings > Fine-grained tokens: create a token for `audience-sentiment-fabric` with *Contents: Read and write*.
  2. Fabric > `WS_Audience_Sentiment_Analytics` > Workspace settings > Git integration > GitHub: add the account with that token, choose repo `audience-sentiment-fabric`, branch `main`, folder `/fabric`.
  3. Choose **Commit to Git** (workspace to repo) for the first sync, so Fabric writes the notebooks, pipeline, semantic model and report as item folders under `/fabric`.
  The script-based deployment in `deploy/` keeps working alongside it; the `notebooks/*.py` sources remain the reviewed source of truth.

## Tests

```powershell
python -m pytest -q tests
```

## Clean up (when the capstone is over)

```powershell
az group delete -n rg-audience-sentiment
```

Then delete the Fabric workspace `WS_Audience_Sentiment_Analytics` from the Fabric portal.
