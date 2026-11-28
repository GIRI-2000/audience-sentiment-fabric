# Audience Sentiment & Viewer Experience Analytics (Microsoft Fabric + Azure OpenAI)

Capstone, Media & Entertainment domain: AI-augmented data engineering that turns structured, semi-structured and unstructured audience data into a trusted Gold-layer data product, **Viewer Experience and Audience Sentiment Insights**.

All data is synthetic and fictional (streaming service "LumaStream", invented titles and first names).

## What is built

| Layer | Items |
|---|---|
| Azure (`rg-audience-sentiment`, East US 2) | Azure OpenAI `aoai-audsent-giri` with deployments `sentiment-luna` (gpt-6-luna) and `summary-gpt5` (gpt-5); Key Vault `kv-audsent-sqayl5` holding secrets `aoai-key` and `acs-connection-string`; Azure Communication Services email for alerts |
| Fabric workspace `WS_Audience_Sentiment_Analytics` | Lakehouses `lh_bronze`, `lh_silver`, `lh_gold`; notebooks `nb_ingest_bronze`, `nb_silver`, `nb_ai_enrich`, `nb_gold`, `nb_evidence`, `nb_log_failure`; pipeline `pl_master`; Direct Lake semantic model `sm_audience_sentiment`; report `rpt_audience_sentiment` |

## Highlights

* Three data categories (structured CSV, semi-structured JSON events, unstructured transcripts, reviews and PDFs) into one star-schema Gold layer with SCD2 subscribers.
* Every named exception handled and evidenced: inconsistent IDs, duplicates, malformed JSON, late and revised events, survey format change, missing survey, new PDF layout, unreadable files, AI outage, bad config.
* Azure OpenAI with strict JSON-schema output: sentiment, score, confidence, topics, complaints, preferences (normalised to a 10-category taxonomy), verbatim evidence quote with source page; 99% of quotes grounded in the source.
* Direct Lake semantic model and a five-page Power BI report; email alerts on failures and data-quality issues; idempotent re-runs; 51 unit tests.
* **Start here:** [`docs/Notebook_Documentation_and_AI_Demo.docx`](docs/Notebook_Documentation_and_AI_Demo.docx) (how each notebook works, with an AI usage demo) and [`deck/index.html`](deck/index.html).

## Repository map

| Path | Contents |
|---|---|
| `data_generator/` | Synthetic data generator with injected defects (`generate.py`) |
| `config/` | `cfg_sources`, `cfg_dq_rules`, `cfg_survey_mapping`, `cfg_topic_taxonomy` (metadata that drives the pipeline) and `environment.json` (IDs and endpoints, **no secrets**) |
| `notebooks/` | Notebook sources (percent format). `common/transforms.py` holds the pure-Python business rules shared with the tests; `common/nb_common.py` holds Spark helpers. Both are inlined into each notebook at deploy time |
| `pipelines/` | `pl_master.json` as deployed |
| `semantic_model/` | Generated TMDL of the Direct Lake model |
| `report/` | Generated report definition |
| `deploy/` | Scripts that create everything through the Fabric REST and OneLake DFS APIs, run jobs and collect evidence |
| `tests/` | `pytest` unit tests |
| `evidence/` | Evidence packs (JSON) from the live runs |
| `docs/` | PDLC approach, problem and assumptions, architecture and diagrams, AI usage, approvals record and limitations, runbook, evidence, Word notebook guide |
| `deck/` | HTML presentation (`index.html`) and PowerPoint (`audience_sentiment.pptx`) |

## Quick start

See `docs/04_runbook.md`. In short:

```powershell
python -m pytest -q tests
cd deploy
python 01_workspace.py; python 02_upload.py config; python 02_upload.py batch1; python 03_deploy_items.py
python 04_run.py pipeline B01
```

## Security

The Azure OpenAI key and the email connection string exist only in Key Vault and are read at runtime with `notebookutils.credentials.getSecret`. They are not in this repository, the notebooks, the config or any log. Personal settings (alert recipients) live in `config/environment.local.json`, which is not committed. `.gitignore` excludes `.env` and secret files, and every commit is scanned for the key first.
