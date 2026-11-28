"""Time-to-insight: measured pl_master run times vs a clearly labelled ESTIMATE of manual effort.

Measured values come from the Fabric jobs API (pipeline start/end) and ops_run_log (stage durations).
The manual-effort figures are assumptions, not measurements; they are listed so a reviewer can change them.
Writes evidence/time_to_insight.json and evidence/time_to_insight.md.
"""
import datetime as dt
import json
import pathlib
from collections import defaultdict

import fabric as f
from peek import read_table

ROOT = pathlib.Path(__file__).resolve().parents[1]
cfg = json.loads((ROOT / "config" / "environment.json").read_text())
WS = cfg["workspace_id"]
RUNS = {  # job id prefix -> what the run was (from this project's run history)
    "836f4a33": ("B01", "standard run, weeks 1-5 (first full load)"),
    "6a9181c8": ("B02", "weekly batch, week 6, with simulated AI outage"),
    "df858871": ("B02", "re-run of the same batch (recovery)"),
    "49ba1cdf": ("B03-FAIL", "re-run after restoring config (recovery)"),
}

# ---- manual effort ESTIMATE for one weekly cycle (assumptions, one experienced analyst) ----
MANUAL = [
    ("Collect 7 daily viewing files and 7 event files; fix subscriber IDs and remove duplicates in spreadsheets", 3.0),
    ("Reconcile the weekly subscriber extract; map the survey format version; chase a missing survey file", 1.5),
    ("Read and tag ~58 feedback items (transcripts, reviews, PDFs, survey comments) at ~3 min each", 2.9),
    ("Find malformed or late platform events and correct earlier weeks' figures", 1.0),
    ("Build the weekly segment summary, recurring-issue list and recommendations", 2.0),
]


def parse(ts):
    return dt.datetime.fromisoformat(ts[:19])


jobs = f.get(f"/workspaces/{WS}/items/{cfg['pipeline_id']}/jobs/instances")["value"]
measured = []
for j in jobs:
    key = j["id"][:8]
    if key in RUNS and j.get("endTimeUtc"):
        mins = (parse(j["endTimeUtc"]) - parse(j["startTimeUtc"])).total_seconds() / 60
        measured.append({"job_id": j["id"], "batch": RUNS[key][0], "what": RUNS[key][1], "status": j["status"],
                         "start_utc": j["startTimeUtc"][:19], "minutes": round(mins, 1)})
measured.sort(key=lambda r: r["start_utc"])

rl = read_table("gold", "ops_run_log").to_pylist()
stage = defaultdict(float)
for r in rl:
    if r["batch_id"] == "B02" and r["status"] == "SUCCEEDED" and r["start_ts"] and str(r["start_ts"]) < "2026-11-28 16:10":
        stage[r["notebook"]] += r["duration_s"] or 0
weekly = next((m for m in measured if m["batch"] == "B02"), None)
manual_h = sum(h for _, h in MANUAL)
out = {"measured_pipeline_runs": measured, "b02_stage_seconds": {k: round(v, 1) for k, v in stage.items()},
       "manual_estimate_hours": MANUAL, "manual_total_hours": manual_h,
       "weekly_pipeline_minutes": weekly["minutes"] if weekly else None,
       "speedup": round(manual_h * 60 / weekly["minutes"], 1) if weekly else None}
(ROOT / "evidence" / "time_to_insight.json").write_text(json.dumps(out, indent=1))

md = ["## 2.10 Time to insight", "",
      "**Measured** (Fabric jobs API, wall clock including Spark session start-up on the shared trial capacity):", "",
      "| Run | Batch | What | Status | Minutes |", "|---|---|---|---|---|"]
md += [f"| {m['job_id'][:8]} | {m['batch']} | {m['what']} | {m['status']} | {m['minutes']} |" for m in measured]
md += ["", "Time inside each notebook for the weekly batch B02 (from `ops_run_log`, excludes session start-up):", "",
       "| Notebook | Seconds |", "|---|---|"] + [f"| {k} | {v:.0f} |" for k, v in sorted(stage.items())]
md += ["", "**Manual baseline: ESTIMATE, not measured.** Assumed effort for one experienced analyst to produce the same weekly output by hand:", "",
       "| Task | Hours (assumed) |", "|---|---|"] + [f"| {t} | {h} |" for t, h in MANUAL]
md += [f"| **Total** | **{manual_h:.1f}** |", "",
       f"**Result.** A weekly batch takes **{out['weekly_pipeline_minutes']} minutes** unattended, against an estimated **{manual_h:.1f} hours** "
       f"of manual work: about **{out['speedup']}x** faster. Analyst time moves to reviewing the {3} flagged items and acting on the recommendations. "
       "The manual figures are assumptions for illustration; replace them with timings from the team's current process to make the comparison exact.", ""]
(ROOT / "evidence" / "time_to_insight.md").write_text("\n".join(md), encoding="utf-8")
print(json.dumps({k: out[k] for k in ("manual_total_hours", "weekly_pipeline_minutes", "speedup")}))
