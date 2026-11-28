## 2.10 Time to insight

**Measured** (Fabric jobs API, wall clock including Spark session start-up on the shared trial capacity):

| Run | Batch | What | Status | Minutes |
|---|---|---|---|---|
| 836f4a33 | B01 | standard run, weeks 1-5 (first full load) | Completed | 17.8 |
| 6a9181c8 | B02 | weekly batch, week 6, with simulated AI outage | Completed | 19.1 |
| df858871 | B02 | re-run of the same batch (recovery) | Completed | 15.9 |
| 49ba1cdf | B03-FAIL | re-run after restoring config (recovery) | Completed | 13.1 |

Time inside each notebook for the weekly batch B02 (from `ops_run_log`, excludes session start-up):

| Notebook | Seconds |
|---|---|
| nb_ai_enrich | 359 |
| nb_evidence | 90 |
| nb_gold | 108 |
| nb_ingest_bronze | 61 |
| nb_silver | 153 |

**Manual baseline: ESTIMATE, not measured.** Assumed effort for one experienced analyst to produce the same weekly output by hand:

| Task | Hours (assumed) |
|---|---|
| Collect 7 daily viewing files and 7 event files; fix subscriber IDs and remove duplicates in spreadsheets | 3.0 |
| Reconcile the weekly subscriber extract; map the survey format version; chase a missing survey file | 1.5 |
| Read and tag ~58 feedback items (transcripts, reviews, PDFs, survey comments) at ~3 min each | 2.9 |
| Find malformed or late platform events and correct earlier weeks' figures | 1.0 |
| Build the weekly segment summary, recurring-issue list and recommendations | 2.0 |
| **Total** | **10.4** |

**Result.** A weekly batch takes **19.1 minutes** unattended, against an estimated **10.4 hours** of manual work: about **32.7x** faster. Analyst time moves to reviewing the 3 flagged items and acting on the recommendations. The manual figures are assumptions for illustration; replace them with timings from the team's current process to make the comparison exact.
