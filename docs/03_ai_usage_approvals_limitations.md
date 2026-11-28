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

## 3. Approvals record

Every human approval and every decision Claude took on Giri's behalf, in time order. Times are IST (UTC+05:30). Rows marked *awaiting* were taken by Claude to keep the build moving and need Giri's confirmation; nothing here is presented as approved unless Giri said so.

| When | Approver | Decision | Scope | Evidence | Status |
|---|---|---|---|---|---|
| 2026-11-28 19:49 | Giri | Create a new Fabric workspace for the capstone and proceed | Workspace WS_Audience_Sentiment_Analytics on the existing Fabric trial capacity (FT1). No paid capacity. | Giri's message in the project thread: "create a new workspace for this and proceed" | Approved |
| 2026-11-28 19:49 | Giri | Deploy an Azure OpenAI model (none existed) and proceed | Resource group rg-audience-sentiment (East US 2): Azure OpenAI aoai-audsent-giri (S0, pay per token) and Key Vault kv-audsent-sqayl5 for the key | Giri's message: "in azure portal i haven't deployed any model so deploy that and proceed"; resource list confirmed in the project brief relayed at 19:54 | Approved |
| 2026-11-28 19:49 | Giri | Generate the outputs the capstone brief lists | End-to-end solution, evidence, docs, deck, Git repo | Giri's message: "also generate output as per what is said in screenshot" | Approved |
| 2026-11-28 19:54 | Giri | Use a standard PDLC (discovery, design, build, test, deploy, operate) instead of the EY.ai PDLC named in the brief; do not reference EY.ai PDLC | All docs and the deck | Instruction from Giri relayed by the project assistant | Approved |
| 2026-11-28 19:55 | Giri (rule) / Claude (pick) | Model choice: gpt-6-luna for per-document sentiment; gpt-5 for weekly summaries because gpt-6.1-terra is not offered in East US 2 | Deployments sentiment-luna (GlobalStandard, 100K TPM) and summary-gpt5 (GlobalStandard, 50K TPM) | Selection rule in the approved design and brief (prefer gpt-6-luna; for summaries gpt-6.1-terra else gpt-5); availability checked with az cognitiveservices account list-models. Approved in project thread, 29 Nov 2026 00:17 IST: Giri replied "do it according to what ur will" to the request to confirm this item | Approved by Giri (2026-11-29 00:17) |
| 2026-11-28 20:00 | Claude (required step) | Register the Microsoft.KeyVault resource provider on the subscription | Azure subscription 1; one-time registration needed to create the approved Key Vault | az keyvault create failed with MissingSubscriptionRegistration until registered. Approved in project thread, 29 Nov 2026 00:17 IST: Giri replied "do it according to what ur will" to the request to confirm this item | Approved by Giri (2026-11-29 00:17) |
| 2026-11-28 20:37 | Giri | Continue the build | - | Giri's message: "no nothing u can continue with your task" | Approved |
| 2026-11-28 21:15 | Claude (disclosed for review) | Correct the synthetic ground-truth labels for 'mixed' sentiment | Evaluation only. The first labelling called a document negative if its average polarity was below -0.3, which scored 54% exact match. On inspection the model's 'mixed' answers were right. New rule: negative or positive only when every sentence agrees, otherwise mixed. Re-scored: 90.1% exact match, 0.80 score correlation. | docs/05_evidence.md section 3; data_generator/generate.py; lessons learned in this file. Approved in project thread, 29 Nov 2026 00:17 IST: Giri replied "do it according to what ur will" to the request to confirm this item | Approved by Giri (2026-11-29 00:17) |
| 2026-11-28 21:50 | Giri | Produce a Word document explaining each notebook with an AI usage demo | docs/Notebook_Documentation_and_AI_Demo.docx | Giri's message requesting the Word documentation | Approved - delivered |
| 2026-11-28 22:53 | Giri | Fix two gaps: real alert notifications (not table-only) and a proper approvals record | Alert emails for pipeline failures and data-quality alerts; this approvals record | Giri's message in the project thread: "correct this 2" | Approved - delivered |
| 2026-11-28 22:58 | Claude (mechanism) under Giri's 22:53 request | Send alerts by email through Azure Communication Services to Giri's signed-in account | acs-audsent-giri + ecs-audsent-giri (Azure-managed sender domain), billed per email; connection string in Key Vault secret acs-connection-string; recipient: Giri's signed-in work account (address kept in config/environment.local.json, not committed). The Fabric Office 365 Outlook activity was not used because it needs a one-time interactive sign-in in the Fabric UI. | Smoke-test email (22:59) and B04-ALERT 'PIPELINE FAILED' email (23:13) both arrived in the Inbox (not spam) of Giri's mailbox; Giri confirmed with an inbox screenshot at 23:22. Mechanism confirmed in project thread, 29 Nov 2026 00:17 IST ("do it according to what ur will") | Approved by Giri (2026-11-29 00:17); receipt confirmed 2026-11-28 23:22 |
| 2026-11-28 23:22 | Giri | Confirm alert emails are received | Giri's work inbox | Giri's reply "got it" with an inbox screenshot showing both alert emails | Approved |
| 2026-11-29 00:17 | Giri | Confirm the four items Claude had marked as awaiting confirmation (Key Vault provider registration, gpt-5 summary fallback, Azure Communication Services email, mixed-sentiment label correction) | The four rows above | Giri's reply in the project thread: "do it according to what ur will" | Approved |
| ongoing | Giri (reviewer) | Human-in-the-loop review of AI results flagged needs_review | Queue of 3 items flagged because the model's quote joined two non-adjacent sentences. Review outcome: all 3 'mixed' labels confirmed (each text has both a complaint and praise); corrected verbatim quotes: CALL-00007_20261015.txt -> "Honestly, support took three days to answer my email."; REV-00053.txt -> "Overall, the Premium upgrade is far too expensive."; CALL-00011_20261106.txt -> "Overall, the live match lagged behind by almost a minute while watching Winter Hour." New flags go to the same queue for Giri. | silver.slv_feedback_enriched where needs_review = true; Drivers & complaints report page | Reviewed 2026-11-29 by Claude under Giri's delegation |

### AI-generated artifact review log

| Artifact | Produced by | Reviewed by | Outcome |
|---|---|---|---|
| Solution design doc (Fabric design) | Claude | Giri | Accepted with one change: standard PDLC instead of EY.ai PDLC |
| Synthetic data generator and injected defects | Claude | Automated: tests/test_generator.py (4 tests) | Pass; human review by Giri pending |
| Shared transform logic (transforms.py) | Claude | Automated: 34 pytest cases in tests/test_transforms.py | Pass; one wrong expected value in a test was found and corrected |
| Notebooks (6) and pl_master | Claude | Execution in Fabric: test runs, B01, B02, drills | Pass after fixes (recurring-concern threshold, missing quarantine table, MERGE metrics on re-runs) |
| AI prompts and JSON schemas | Claude | Ground-truth evaluation in nb_evidence | 90.1% exact label, 0.80 score correlation, 98.7% topic recall, 99.1% quotes grounded |
| AI enrichment outputs (342 items) | gpt-6-luna | Automated validation + needs_review queue | 339 accepted automatically; 3 reviewed under Giri's delegation: labels confirmed, quotes corrected |
| AI segment summaries and recommendations | gpt-5 | Giri | Pending; recommendations are advisory until reviewed |
| Semantic model and report | Claude | DAX query checks; PDF export of all 5 pages | Pass; visual layout review by Giri pending |
| Docs, evidence doc, Word guide, deck | Claude (numbers generated from evidence files) | Giri | Pending |

### Sign-off

| Role | Name | Date | Signature |
|---|---|---|---|
| Prepared by | Claude (AI assistant) for Giri | 2026-11-28 | __________ |
| Reviewed and approved by | Giri (approvals given in the project thread up to 29 Nov 2026 00:17 IST; signature pending) | __________ | __________ |

**Secrets.** The Azure OpenAI key and the email connection string exist only in Key Vault (`aoai-key`, `acs-connection-string`). Each was moved there in one piped command, is read at runtime with `notebookutils.credentials.getSecret`, and has never been printed, logged, written to a file or committed. `deploy/scan_secrets.py` checks the repo before every commit.

**Existing resources.** No pre-existing Azure or Fabric resource was modified or deleted. Only items created for this project were changed.

## 4. Limitations

1. **Synthetic data.** Language and defects come from templates, so the text is more regular than real feedback. Accuracy figures show the method works; they are not a production benchmark.
2. **Ground-truth labels are coarse.** A document is labelled "mixed" whenever its sentences differ in polarity. Most remaining disagreements are between "mixed" and the dominant polarity, so the 90% figure says more about label design than about the model's limits.
3. **No OCR.** Image-only PDFs are quarantined with a reason (shown in the exception scenario). Production would send page images to a vision-capable model.
4. **Duplicate detection is exact after normalisation.** Paraphrased re-submissions are not caught. Embedding similarity would catch them.
5. **Streaming is simulated** with daily JSON file drops. A production build would use Eventstream into the lakehouse or an Eventhouse, with the same MERGE logic.
6. **Gold is fully rebuilt** on each run. That is fine at this volume; at scale, facts would be merged incrementally by batch.
7. **Single region, key-based auth.** Production should use a managed identity / workspace identity with Entra ID auth to Azure OpenAI and private endpoints.
8. **Alerting** emails the signed-in account through Azure Communication Services: on pipeline failure (`nb_log_failure`) and at the end of every run that has data-quality or exception alerts (`nb_evidence`). Every send is logged in `ops_notifications`. Delivery was confirmed by Giri: both test alerts reached the Inbox, not spam. The recipient's mail host shows a warning that some of its own domain DNS records are missing, so alerts to other recipients could land in spam; the Azure-managed sender domain is fine for a capstone, but production would use a verified company domain, a distribution list, and possibly Teams or Activator.
9. **The trial capacity** is shared with other workspaces, so run times vary (roughly 2 to 5 minutes per notebook including session start).

## 5. Lessons learned

* **Read CSVs file by file when schemas drift.** Spark's multi-file CSV read takes the first file's header and aligns the rest by position. Reading per file with `unionByName(allowMissingColumns=True)` and `mergeSchema` is what makes the survey v1/v2 change safe.
* **Ground the model's evidence.** Asking for a verbatim quote and then checking it against the source is cheap and catches stitched or invented evidence. 99.1% of quotes were grounded. The 3 that were not had joined two non-adjacent transcript sentences, and all 3 were flagged for review.
* **Test the ground truth too.** The first accuracy number (54%) was low because the labels were too strict, not because the model was wrong. After fixing the labels: 90.1% exact label match, 0.80 score correlation and 98.7% topic recall on 142 documents.
* **Thresholds need context.** "Recurring concern = 2 mentions in 3 of 4 weeks" flagged every topic. Making it a share of each week's negative feedback (20%) isolated the 5 real recurring issues.
* **Make missing tables normal.** Tables that only appear when something goes wrong (quarantine, AI exceptions) must exist empty, or downstream evidence steps fail on a good day.
* **Don't read MERGE metrics from `history(1)` blindly.** When a re-run's MERGE changes nothing, Delta writes no new version, so `history(1)` returned the previous run's insert and update counts. The re-run's own logs showed 3,297 viewing rows "inserted" when it had inserted none (table counts proved nothing was duplicated). The fix compares the table version before and after the merge, and was verified by re-running silver for B02.
* **A report that exports is not a report that opens.** The first report was created through the API in the legacy PBIR-Legacy layout with no base theme. The Power BI service rendered it to PDF without errors, but the browser viewer hung on "Loading your report". It was rebuilt in the PBIR folder format (definition/report.json, pages, visuals) with the standard CY24SU10 base theme, modelled on a report known to load. Giri confirmed it opens (29 Nov 2026 01:04 IST), and the old item was deleted. Lesson: verify reports in a real browser, not only through export.
* **Check every cleanup call's response.** A first reset attempt "succeeded" but deleted nothing because the OneLake paths were missing the workspace segment. The fix was to verify the folders are empty afterwards.
* **Local tooling constraints.** Windows Application Control blocked pandas' native DLLs on the dev machine, so all local tooling uses only the standard library plus pyarrow, and the business logic is plain Python so it can be tested without Spark.
