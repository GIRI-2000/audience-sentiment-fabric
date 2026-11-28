# Problem interpretation and assumptions

## The problem as I read it

A streaming company receives audience data in three shapes and stitches it together by hand:

| Category | What arrives | What goes wrong today |
|---|---|---|
| Structured | Weekly subscriber master extracts, daily viewing activity, weekly survey CSVs | Subscriber IDs typed differently by each system; duplicate rows; survey columns renamed between versions; survey weeks that never arrive |
| Semi-structured | Platform usage events as JSON (app starts, plays, buffering, errors, crashes) | Malformed records, wrong data types, events that arrive days late or are re-sent with corrections |
| Unstructured | Call-centre transcripts, content reviews, survey free text, PDF feedback forms and letters | Nobody reads them at scale; duplicate submissions; new PDF layouts break template-based parsing |

The ask is a trusted Gold-layer data product, **Viewer Experience and Audience Sentiment Insights**. It turns all three categories into one model that answers:

1. How satisfied is each segment of viewers, and is that changing week to week?
2. What drives positive and negative experience, and which complaints keep coming back?
3. Does sentiment move with viewing behaviour (watch time, completion) and platform performance (buffering, errors, latency)?
4. Can every insight be traced back to its source document and page, with a confidence score?
5. Can the operations team see data quality, reconciliation and failures without opening notebooks?

## Scope delivered

* End-to-end Fabric implementation: bronze, silver and gold lakehouses, six notebooks, one master pipeline, a Direct Lake semantic model and a five-page report.
* AI document understanding with Azure OpenAI: classification, sentiment, topics, drivers, complaints, preferences, evidence quote and page reference, confidence, and a review flag.
* Agent-style weekly segment summaries and prioritised recommendations.
* Every exception scenario named in the brief, run and evidenced (see `05_evidence.md`).

## Assumptions

| # | Assumption | Why it is reasonable | What changes if wrong |
|---|---|---|---|
| A1 | No real data was supplied, so all data is **synthetic and fictional** (service "LumaStream", invented titles and first names, no real people). | Lets every defect be injected on purpose and measured against known ground truth. | Swap the landing files; nothing in the pipeline is tied to the generator. |
| A2 | Canonical subscriber ID is `SUB-` + 5 digits. Any `sub`/`SUB` prefix with `-`, `_`, space or nothing, any case, padded or not, maps to it. Anything else is quarantined, not guessed. | Matches the variants seen in the extracts. | Extend the regex in `transforms.normalize_subscriber_id` and its tests. |
| A3 | An event is **late** when it lands in a file dated after the event's own day. Late events are still accepted; a later `revision` of the same `event_id` replaces the earlier one. | Common at-least-once delivery semantics for app telemetry. | Change `threshold_days` or the MERGE condition. |
| A4 | Survey files are expected every Sunday from 11 Oct 2026. A missing week is a data-quality failure and an alert, not a pipeline failure. | Missing survey data should not block viewing and sentiment insights. | Set the rule's action to fail the pipeline instead. |
| A5 | Survey v2 renamed `satisfaction_1to5` to `csat_score` and added `would_recommend`. Versions are detected from header signatures in `cfg_survey_mapping`. | Detecting from headers works even when file names are wrong. | Add a v3 entry to the mapping file; no code change. |
| A6 | Duplicate feedback means the same text after lower-casing and collapsing whitespace, wherever it came from. The first copy is kept. | Re-submissions through another channel are the common case. | Near-duplicate detection (embeddings) is a listed enhancement. |
| A7 | Segment = plan tier (Basic, Standard, Premium); region and age band are available as further slicers. | Plan tier is the main commercial lever and is tracked with SCD2. | `dim_segment` is a table, so segments can be redefined. |
| A8 | Satisfaction score weights: 40% sentiment, 30% CSAT, 20% completion, 10% playback quality. | Puts the voice of the customer first and still reflects behaviour. | Weights live in one function and one DAX measure. |
| A9 | A pay-per-token Azure OpenAI deployment and the existing Fabric trial capacity are enough. No new Fabric capacity was bought. | About 300 calls per full run cost cents. | Move the deployments to provisioned throughput at production volume. |
| A10 | Scanned image-only PDFs are out of scope for text extraction. They are quarantined with a reason. | The brief's PDFs are digital. | Send page images to a vision-capable model (see limitations). |
| A11 | The PDLC used is a standard one: discovery, design, build, test, deploy, operate. | Per Giri's instruction. | — |

## Success criteria I set

* Every injected defect is detected, quarantined or corrected, and counted in `ops_recon_log` / `ops_dq_results`.
* Re-running any batch gives the same gold results (idempotency).
* At least 95% of AI evidence quotes appear verbatim in their source.
* Sentiment scores point the right way on clearly polarised documents, measured against the generator's ground truth.
* All transform logic is unit-tested locally and the tests pass.
