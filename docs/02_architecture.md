# Architecture and rationale

The solution is a medallion lakehouse in one Microsoft Fabric workspace (`WS_Audience_Sentiment_Analytics`), orchestrated by one data pipeline (`pl_master`), with Azure OpenAI for document understanding and a Direct Lake semantic model for reporting.

## 1. Solution architecture

```mermaid
flowchart LR
    subgraph SRC[Sources - synthetic, fictional]
        S1[Subscriber master<br/>weekly CSV]
        S2[Viewing activity<br/>daily CSV]
        S3[Platform usage events<br/>JSON lines]
        S4[Surveys<br/>weekly CSV v1/v2]
        S5[Feedback docs<br/>transcripts, reviews,<br/>free text, PDFs]
    end
    subgraph FAB[Microsoft Fabric - WS_Audience_Sentiment_Analytics]
        direction LR
        L[lh_bronze/Files/landing<br/>OneLake]
        B[(lh_bronze<br/>raw Delta + cfg_* tables<br/>ingest_file_log)]
        SV[(lh_silver<br/>conformed, deduped<br/>quarantine_*, ai_cache)]
        G[(lh_gold<br/>star schema + aggregates<br/>ops_* tables)]
        SM[sm_audience_sentiment<br/>Direct Lake model]
        R[rpt_audience_sentiment<br/>5-page report]
        P{{pl_master pipeline}}
    end
    subgraph AZ[Azure - rg-audience-sentiment]
        KV[Key Vault<br/>kv-audsent-sqayl5<br/>secret aoai-key]
        AO[Azure OpenAI<br/>sentiment-luna = gpt-6-luna<br/>summary-gpt5 = gpt-5]
    end
    SRC -->|OneLake DFS upload| L --> B --> SV --> G --> SM --> R
    P -.runs.-> B & SV & G
    SV <-->|structured JSON calls| AO
    KV -.getSecret at runtime.-> SV
```

**Why these choices**

| Decision | Rationale |
|---|---|
| Medallion (bronze / silver / gold) lakehouses | Raw data stays replayable; every fix happens in silver; gold is a stable contract for BI. Three lakehouses keep permissions and lineage per layer simple. |
| Metadata-driven ingestion (`cfg_sources`) | A new source is a new config row, not new code. One generic notebook handles CSV, JSON and binary documents. |
| File-level `ingest_file_log` + `_batch_id` | Exactly-once landing per file, and any batch can be re-run safely (its rows are deleted and reloaded). |
| Delta MERGE in silver | Late-arriving and revised events update the right rows instead of duplicating them; duplicates in later files are no-ops. |
| Shared pure-Python `transforms.py` | The same logic runs in notebooks (as UDFs or driver code) and in local `pytest`, so business rules are unit-tested without a Spark cluster. |
| Azure OpenAI with JSON-schema structured output | Guarantees parseable, typed results (sentiment, score, confidence, topics from a fixed taxonomy, evidence quote, page). |
| Key Vault + `notebookutils.credentials.getSecret` | The API key never appears in code, notebooks, config, logs or Git. |
| Direct Lake semantic model | No import refresh copies; the report reads the gold Delta tables directly. |
| Ops tables in gold (`ops_run_log`, `ops_recon_log`, `ops_dq_results`, `ops_alerts`) | Observability lives next to the data product, so the report has a data-quality and operations page. |

## 2. Data flow

```mermaid
flowchart TB
    subgraph Bronze[nb_ingest_bronze]
        C0[cfg_*.json -> cfg_sources, cfg_dq_rules,<br/>cfg_survey_mapping, cfg_topic_taxonomy]
        C1[List landing files, skip files in ingest_file_log]
        C2[CSV: read per file, unionByName,<br/>mergeSchema, keep header list]
        C3[JSON: explicit schema, PERMISSIVE,<br/>_corrupt_record]
        C4[Docs: binaryFile]
        C3 -->|malformed| Q1[(quarantine_events)]
    end
    subgraph Silver[nb_silver]
        D1[Subscriber IDs -> SUB-nnnnn<br/>map_subscriber_id crosswalk]
        D2[Dedupe: per extract, per view_id,<br/>per content hash of documents]
        D3[DQ rules from cfg_dq_rules<br/>-> ops_dq_results]
        D4[Events MERGE on event_id:<br/>insert late, update higher revision,<br/>is_late + late_days]
        D5[Surveys: detect version, rename<br/>satisfaction_1to5 -> csat_score,<br/>expected-week check -> ops_alerts]
        D6[pypdf text extraction,<br/>layout-agnostic metadata parsing]
        D3 -->|errors| Q2[(quarantine_viewing / _subscribers /<br/>_survey / _events_dq / _feedback)]
    end
    subgraph AI[nb_ai_enrich]
        E1[Feedback + survey comments]
        E2[ai_cache lookup by content hash]
        E3[Azure OpenAI calls, retry + backoff]
        E4[Validate, ground quote, needs_review]
        E5[Weekly segment summaries + recommendations]
        E3 -->|final failure| Q3[(ai_exceptions)]
    end
    subgraph Gold[nb_gold + nb_evidence]
        F1[dim_* incl. SCD2 dim_subscriber]
        F2[fact_* with point-in-time subscriber_sk]
        F3[agg_* satisfaction, trends, recurring concerns]
        F4[evidence JSON pack]
    end
    Bronze --> Silver --> AI --> Gold
```

## 3. Sentiment processing

```mermaid
sequenceDiagram
    participant S as nb_silver
    participant A as nb_ai_enrich
    participant KV as Key Vault
    participant C as ai_cache (Delta)
    participant M as Azure OpenAI (gpt-6-luna)
    participant G as Summary model (gpt-5)
    S->>S: extract text (pypdf, [page N] markers), content hash, dedupe
    A->>KV: getSecret(aoai-key) at runtime
    A->>C: which content hashes are already analysed for prompt fb-v1?
    loop each uncached item (8 in parallel)
        A->>M: system prompt + taxonomy + text, response_format = JSON schema
        alt 429 / 5xx / empty
            A->>A: exponential backoff, up to 5 retries
        end
        M-->>A: doc_type, sentiment, score, confidence, topics, drivers, complaints, preferences, evidence_quote, source_page
        A->>C: store result + tokens + latency
    end
    A->>A: validate (clamp ranges, taxonomy only), check quote appears verbatim in source
    A->>A: needs_review if confidence < 0.6, quote not grounded, unknown type or invalid fields
    A->>G: per week x segment: stats, complaints, quotes
    G-->>A: summary, top issues, prioritised recommendations with owner team
```

## 4. Gold data model

```mermaid
erDiagram
    dim_date ||--o{ fact_viewing_activity : date_key
    dim_date ||--o{ fact_platform_usage : date_key
    dim_date ||--o{ fact_feedback_sentiment : date_key
    dim_date ||--o{ fact_survey_response : date_key
    dim_date ||--o{ fact_feedback_topic : date_key
    dim_subscriber ||--o{ fact_viewing_activity : subscriber_sk
    dim_subscriber ||--o{ fact_platform_usage : subscriber_sk
    dim_subscriber ||--o{ fact_feedback_sentiment : subscriber_sk
    dim_subscriber ||--o{ fact_survey_response : subscriber_sk
    dim_segment ||--o{ fact_viewing_activity : segment_key
    dim_segment ||--o{ fact_feedback_sentiment : segment_key
    dim_segment ||--o{ agg_viewer_satisfaction : segment_key
    dim_segment ||--o{ agg_sentiment_trend_segment : segment_key
    dim_content ||--o{ fact_viewing_activity : content_id
    dim_platform_device ||--o{ fact_viewing_activity : device_key
    dim_platform_device ||--o{ fact_platform_usage : device_key
    dim_topic ||--o{ fact_feedback_topic : topic_code
    dim_topic ||--o{ fact_feedback_sentiment : primary_topic
    dim_topic ||--o{ agg_recurring_concerns : topic_code
    dim_preference ||--o{ fact_feedback_preference : preference_code
    dim_date ||--o{ fact_feedback_preference : date_key

    dim_subscriber {
        bigint subscriber_sk PK
        string subscriber_id
        string plan_tier
        string region
        date valid_from
        date valid_to
        bool is_current
    }
    fact_feedback_sentiment {
        string item_id PK
        int date_key FK
        bigint subscriber_sk FK
        string doc_type
        string sentiment
        double sentiment_score
        double confidence
        string evidence_quote
        string source_file
        int source_page
        bool needs_review
    }
    fact_viewing_activity {
        string view_id PK
        int date_key FK
        bigint subscriber_sk FK
        string content_id FK
        bigint device_key FK
        double watch_hours
        int completed
        int buffering_events
    }
    fact_platform_usage {
        string event_id PK
        int date_key FK
        bigint subscriber_sk FK
        string event_type
        bigint latency_ms
        int is_error
        int is_late
        int revision
    }
    fact_survey_response {
        string response_id PK
        string survey_version
        int csat_score
        int nps_score
    }
    agg_viewer_satisfaction {
        date week_start
        string segment_key
        double satisfaction_score
    }
```

**Viewer satisfaction score (0 to 100).** 40% feedback sentiment (rescaled from -1..1), 30% survey CSAT (1..5), 20% completion rate, 10% playback quality (buffering events per view, capped at 10). Missing components are dropped and the weights re-normalised. The same formula is implemented in `transforms.satisfaction_score` (gold tables) and as the `Satisfaction Score` DAX measure (so it responds to report filters).

**Preference taxonomy.** Free-text preferences from the model are mapped to 10 fixed categories (`cfg_preference_taxonomy`, keyword rules with priorities, unit-tested) in `dim_preference` and the bridge `fact_feedback_preference`; anything unmatched is `other`.

**SCD2.** `dim_subscriber` tracks plan tier, region, country and status across weekly extracts. Facts get the surrogate key of the version valid on the fact's date. An unknown member (`-1`) catches unmatched IDs instead of dropping rows.

## 5. Fabric items

| Item | Type | Purpose |
|---|---|---|
| lh_bronze, lh_silver, lh_gold | Lakehouse | Medallion layers |
| nb_ingest_bronze | Notebook | Metadata-driven landing, JSON quarantine |
| nb_silver | Notebook | Standardise, dedupe, DQ, MERGE, surveys, text extraction |
| nb_ai_enrich | Notebook | Azure OpenAI enrichment, cache, exceptions, segment summaries |
| nb_gold | Notebook | Dimensions, facts, aggregates |
| nb_evidence | Notebook | Evidence pack JSON per batch; emails the batch's DQ and exception alerts |
| nb_log_failure | Notebook | On-failure branch: run log, alert row and alert email |
| pl_master | Data pipeline | Set batch, run stages in order, on-failure logging, Fail activity |
| sm_audience_sentiment | Semantic model | Direct Lake over lh_gold, 23 tables, measures |
| rpt_audience_sentiment | Report | Overview, Sentiment trend by segment, Drivers & complaints, Sentiment vs engagement, Data quality & ops |
