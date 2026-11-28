# AI usage, approvals, limitations and lessons learned

## 1. AI inside the solution

| Where | Model / deployment | What it does | Controls |
|---|---|---|---|
| `nb_ai_enrich` step 2 | `gpt-6-luna` as deployment `sentiment-luna` (Azure OpenAI, GlobalStandard, 100K TPM) | One call per feedback item. Returns doc type, sentiment, score (-1..1), confidence, topics from the fixed taxonomy, experience drivers, complaints, preferences, a verbatim evidence quote, the source page and a one-line summary | JSON-schema structured output (`strict: true`); enum-constrained doc types, sentiments and topics; range clamping in `validate_ai_result`; quote grounding check; `needs_review` flag; cache by content hash and prompt version |
| `nb_ai_enrich` step 4 | `gpt-5` as deployment `summary-gpt5` (GlobalStandard, 50K TPM) | Weekly segment summaries, top issues and 2 to 4 prioritised recommendations with an owning team | JSON schema with an enum of owner teams and priorities; the prompt is limited to the aggregated data passed in; summary cache keyed by an input hash |

**Why these models.** Per-document classification with a strict schema is a high-volume, low-reasoning task, so it uses the cheapest current model available in the region (gpt-6-luna). Summaries are few (about 18 per run) and benefit from stronger reasoning. `gpt-6.1-terra`, recommended in the design, was not offered in East US 2, so gpt-5 was used per the fallback rule.

**Cost.** A full run of 290 items used about 157K input and 74K output tokens on gpt-6-luna. At the design's reference prices ($0.10 / $0.50 per 1M) that is about **$0.05**, plus a few cents for the summaries. Re-runs cost nothing because of the cache.

**Prompt versioning.** Results are cached per `prompt_version` (`fb-v1`, `seg-v1`). Changing the prompt or schema means bumping the version, which re-scores everything and keeps old results for comparison.

**Human in the loop.** Items with confidence below 0.6, a quote that cannot be found in the source, an `unknown` document type or any validation issue are flagged `needs_review`. They are visible in the report and are not hidden from aggregates. A reviewer decides whether to correct them.

**Quality evidence.** `nb_evidence` scores the model against the generator's ground-truth labels. It reports sentiment accuracy, topic recall, score correlation and direction accuracy on clearly polarised documents, plus the quote-grounding rate and the confusion matrix. See `05_evidence.md`.

## 2. AI used to build the solution

The build was done with an AI coding assistant (Claude, in Claude Code) working on Giri's machine under Giri's direction.

| PDLC activity | How AI was used | Human control |
|---|---|---|
| Requirements | Read the capstone brief screenshots and turned them into a design doc: problem, data categories, must-haves, exception list | Giri reviewed the design and changed one requirement (generic PDLC instead of the vendor PDLC named in the brief) |
| Source-to-target mapping | Proposed the bronze/silver/gold tables, the canonical subscriber ID, the survey v1 to v2 column mapping and the topic taxonomy | Mapping lives in reviewable config files (`config/cfg_*.json`) |
| Coding | Wrote the data generator, the shared transforms, six notebooks, the pipeline JSON, the TMDL semantic model and the report definition | Every item was run in Fabric; failures were read from `ops_run_log` and fixed |
| Testing | Wrote 35 pytest cases for the transform functions and generator defects; designed the exception scenarios | Tests run locally and all pass; scenario evidence comes from the live run |
| Documentation | Drafted these docs, the Mermaid diagrams and the HTML deck from the actual code and evidence | Numbers in the evidence doc are generated from the run's evidence JSON, not typed by hand |

## 3. Approvals

| Action | Approved by | Notes |
|---|---|---|
| Create a new Fabric workspace on the existing trial capacity | Giri | No paid Fabric capacity was created |
| Create resource group, Azure OpenAI (S0, pay per token) and Key Vault | Giri | `rg-audience-sentiment`, East US 2 |
| Register the `Microsoft.KeyVault` resource provider on the subscription | Required to create the approved vault | One-time subscription registration |
| Deploy gpt-6-luna and gpt-5 | Giri (model choice per the design's rule) | Small TPM quotas |
| Store the API key | Giri (Key Vault design) | Moved from Azure OpenAI into Key Vault in one piped command; never printed, logged, written to a file or committed |
| Existing Azure and Fabric resources | Not touched | Only items created for this project were changed or deleted |

## 4. Limitations

1. **Synthetic data.** Language and defects come from templates, so the text is more regular than real feedback. Accuracy figures show the method works; they are not a production benchmark.
2. **Ground-truth labels are coarse.** A document is labelled "mixed" whenever its sentences differ in polarity. Most remaining disagreements are between "mixed" and the dominant polarity, so the 90% figure says more about label design than about the model's limits.
3. **No OCR.** Image-only PDFs are quarantined with a reason (shown in the exception scenario). Production would send page images to a vision-capable model.
4. **Duplicate detection is exact after normalisation.** Paraphrased re-submissions are not caught. Embedding similarity would catch them.
5. **Streaming is simulated** with daily JSON file drops. A production build would use Eventstream into the lakehouse or an Eventhouse, with the same MERGE logic.
6. **Gold is fully rebuilt** on each run. That is fine at this volume; at scale, facts would be merged incrementally by batch.
7. **Single region, key-based auth.** Production should use a managed identity / workspace identity with Entra ID auth to Azure OpenAI and private endpoints.
8. **Alerting** writes to `ops_alerts` and the pipeline fails visibly. Wiring Activator or email to those rows is a small next step that was not done.
9. **The trial capacity** is shared with other workspaces, so run times vary (roughly 2 to 5 minutes per notebook including session start).

## 5. Lessons learned

* **Read CSVs file by file when schemas drift.** Spark's multi-file CSV read takes the first file's header and aligns the rest by position. Reading per file with `unionByName(allowMissingColumns=True)` and `mergeSchema` is what makes the survey v1/v2 change safe.
* **Ground the model's evidence.** Asking for a verbatim quote and then checking it against the source is cheap and catches stitched or invented evidence. 99.1% of quotes were grounded. The 3 that were not had joined two non-adjacent transcript sentences, and all 3 were flagged for review.
* **Test the ground truth too.** The first accuracy number (54%) was low because the labels were too strict, not because the model was wrong. After fixing the labels: 90.1% exact label match, 0.80 score correlation and 98.7% topic recall on 142 documents.
* **Thresholds need context.** "Recurring concern = 2 mentions in 3 of 4 weeks" flagged every topic. Making it a share of each week's negative feedback (20%) isolated the 5 real recurring issues.
* **Make missing tables normal.** Tables that only appear when something goes wrong (quarantine, AI exceptions) must exist empty, or downstream evidence steps fail on a good day.
* **Don't read MERGE metrics from `history(1)` blindly.** When a re-run's MERGE changes nothing, Delta writes no new version, so `history(1)` returned the previous run's insert and update counts. The re-run's own logs showed 3,297 viewing rows "inserted" when it had inserted none (table counts proved nothing was duplicated). The fix compares the table version before and after the merge, and was verified by re-running silver for B02.
* **Check every cleanup call's response.** A first reset attempt "succeeded" but deleted nothing because the OneLake paths were missing the workspace segment. The fix was to verify the folders are empty afterwards.
* **Local tooling constraints.** Windows Application Control blocked pandas' native DLLs on the dev machine, so all local tooling uses only the standard library plus pyarrow, and the business logic is plain Python so it can be tested without Spark.
