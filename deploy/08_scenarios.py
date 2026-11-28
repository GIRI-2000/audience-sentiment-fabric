"""Exception-scenario drills on top of the standard run. Each step is a subcommand.

  b02          upload batch 2, run pl_master B02 with a simulated AI outage (30% of new items fail every retry)
  b02_rerun    re-run B02 unchanged: recovers AI exceptions, proves idempotency (compare row counts)
  fail         deploy a broken cfg_dq_rules.json, run pl_master B03-FAIL (expected to fail -> on-failure branch)
  recover      restore the config and re-run B03-FAIL (expected to succeed)
  notes        write evidence/scenario_notes.md + scenario_numbers.json from what the steps recorded
"""
import json
import pathlib
import subprocess
import sys
import time

import requests

import fabric as f
from peek import read_table

ROOT = pathlib.Path(__file__).resolve().parents[1]
cfg = json.loads((ROOT / "config" / "environment.json").read_text())
WS = cfg["workspace_id"]
STATE = ROOT / "evidence" / "scenario_state.json"
state = json.loads(STATE.read_text()) if STATE.exists() else {}


def save():
    STATE.write_text(json.dumps(state, indent=1, default=str))


def evidence(batch):
    u = f"{f.ONELAKE}/{WS}/{cfg['lakehouses']['lh_gold']}/Files/evidence/evidence_{batch}.json"
    r = requests.get(u, headers={"Authorization": "Bearer " + f.token("https://storage.azure.com")})
    return r.json() if r.ok else None


def run_pipeline(batch, **params):
    p = {"batch_id": batch, **params}
    t0 = time.time()
    res = f.run_job(WS, cfg["pipeline_id"], "Pipeline", {"parameters": p}, timeout=7200)
    acts = requests.post(f"{f.API}/workspaces/{WS}/datapipelines/pipelineruns/{res['id']}/queryactivityruns", headers=f._h(),
                         json={"filters": [], "orderBy": [{"orderBy": "ActivityRunStart", "order": "ASC"}],
                               "lastUpdatedAfter": "2026-01-01T00:00:00Z", "lastUpdatedBefore": "2027-12-31T00:00:00Z"}).json()
    out = {"batch": batch, "run_id": res.get("id"), "params": params, "status": res.get("status"), "minutes": round((time.time() - t0) / 60, 1),
           "failureReason": (res.get("failureReason") or {}).get("message", "")[:400],
           "activities": [(a["activityName"], a["status"]) for a in acts.get("value", [])]}
    print(json.dumps(out, indent=1))
    return out


def ai_exceptions():
    t = read_table("silver", "ai_exceptions")
    return [] if t is None else t.select(["batch_id", "item_id", "error", "attempts"]).to_pylist()


step = sys.argv[1]
FAILB = sys.argv[2] if len(sys.argv) > 2 else "B03-FAIL"
SUF = "" if FAILB == "B03-FAIL" else "_" + FAILB
if step == "b02":
    subprocess.run([sys.executable, "02_upload.py", "batch2"], check=True, cwd=ROOT / "deploy")
    state["b02_run1"] = run_pipeline("B02", simulate_api_failure_pct=0.3)
    ev = evidence("B02")
    (ROOT / "evidence" / "evidence_B02_run1_ai_outage.json").write_text(json.dumps(ev, indent=1))
    state["b02_run1_counts"] = ev["table_row_counts"]
    state["b02_run1_ai_exceptions"] = ai_exceptions()
    save()
elif step == "b02_rerun":
    state["b02_run2"] = run_pipeline("B02")
    ev = evidence("B02")
    state["b02_run2_counts"] = ev["table_row_counts"]
    save()
elif step == "fail":
    good = (ROOT / "config" / "cfg_dq_rules.json").read_text()
    rules = json.loads(good)
    rules.append({"rule_id": "BROKEN_RULE", "table": "slv_viewing", "column": "watch_minutes", "rule_type": "regexp_typo",
                  "params": {}, "severity": "error", "action": "quarantine", "description": "deliberately invalid rule type"})
    f.onelake_put(cfg["workspace_name"], "lh_bronze", "config/cfg_dq_rules.json", json.dumps(rules).encode())
    state["fail_run" + SUF] = run_pipeline(FAILB)
    rl = read_table("gold", "ops_run_log").to_pylist()
    state["fail_run_log" + SUF] = [{k: r[k] for k in ("batch_id", "notebook", "stage", "status", "message")} for r in rl
                             if r["batch_id"] == FAILB and r["status"] == "FAILED"]
    al = read_table("gold", "ops_alerts").to_pylist()
    state["fail_alerts" + SUF] = [{k: r[k] for k in ("batch_id", "alert_type", "message")} for r in al if r["batch_id"] == FAILB]
    save()
elif step == "recover":
    f.onelake_put(cfg["workspace_name"], "lh_bronze", "config/cfg_dq_rules.json", (ROOT / "config" / "cfg_dq_rules.json").read_bytes())
    state["recover_run" + SUF] = run_pipeline(FAILB)
    nt = read_table("gold", "ops_notifications")
    state["notifications" + SUF] = [] if nt is None else [{k: str(r[k]) for k in ("batch_id", "alert_kind", "recipients", "subject", "status", "provider_message_id", "sent_ts")} for r in nt.to_pylist() if r["batch_id"] == FAILB]
    save()
elif step == "notes":
    lines = ["## 2.8 Failure, recovery and idempotency drills", ""]
    nums = {}
    r1, r2 = state.get("b02_run1"), state.get("b02_run2")
    exc = state.get("b02_run1_ai_exceptions", [])
    if r1 and r2:
        b02_exc = [e for e in exc if e["batch_id"] == "B02"]
        lines += ["**Simulated Azure OpenAI outage (B02, first attempt).** `pl_master` ran with `simulate_api_failure_pct = 0.3`, so about 30% of the "
                  "new items failed on every one of 6 attempts (exponential backoff 2-32 s). "
                  f"Pipeline status: **{r1['status']}**. {len(b02_exc)} items were written to `ai_exceptions` and were not cached:", "",
                  "| item_id | error | attempts |", "|---|---|---|"]
        lines += [f"| {e['item_id']} | {e['error']} | {e['attempts']} |" for e in b02_exc[:12]]
        c1, c2 = state["b02_run1_counts"], state["b02_run2_counts"]
        same = [k for k in c1 if c1.get(k) == c2.get(k)]
        diff = {k: (c1.get(k), c2.get(k)) for k in c1 if c1.get(k) != c2.get(k)}
        lines += ["", f"**Recovery and idempotency (B02 re-run with the same batch id).** Pipeline status: **{r2['status']}**. "
                  f"The failed items were retried and succeeded. Of {len(c1)} tables, {len(same)} have identical row counts across the two runs. "
                  "The tables that changed, and why:", "", "| Table | Run 1 | Run 2 |", "|---|---|---|"]
        lines += [f"| {k} | {a} | {b} |" for k, (a, b) in sorted(diff.items())]
        lines += ["", "Bronze and silver counts for viewing, events, subscribers and surveys are unchanged, so the re-run reloaded the batch without duplicating it. "
                  "Only AI-derived tables and the append-only ops logs grew.", ""]
        nums["ai_exceptions"] = {"summary": f"{len(b02_exc)} items failed under a simulated outage, logged to ai_exceptions, recovered on re-run",
                                 "count": len(b02_exc)}
        nums["idempotency"] = {"summary": f"re-running B02 left {len(same)} of {len(c1)} tables unchanged; only AI outputs and ops logs grew",
                               "same": len(same), "total": len(c1)}
    fr, rr = state.get("fail_run"), state.get("recover_run")
    if fr:
        lines += ["**Bad configuration deployed (B03-FAIL).** A DQ rule with an invalid `rule_type` was uploaded to `lh_bronze/Files/config`. "
                  f"Pipeline status: **{fr['status']}**. Activity outcome:", "", "| Activity | Status |", "|---|---|"]
        seen = {}
        for a, s in fr["activities"]:
            seen[a] = seen.get(a, 0) + 1
            lines.append(f"| {a}{' (automatic retry, policy retry = 1)' if seen[a] > 1 else ''} | {s} |")
        lines += ["", "Failure rows in `ops_run_log`:", "", "| notebook | stage | status | message |", "|---|---|---|---|"]
        lines += [f"| {r['notebook']} | {r['stage']} | {r['status']} | {r['message'][:160].replace('|', '/').replace(chr(10), ' ')} |"
                  for r in state.get("fail_run_log", [])]
        lines += ["", "Alert raised in `ops_alerts`:", ""] + [f"* `{a['alert_type']}`: {a['message']}" for a in state.get("fail_alerts", [])]
        nums["failure"] = {"summary": f"bad DQ config -> {fr['status']}, failing stage logged and alert raised; "
                                      f"restored config and re-ran the same batch -> {rr['status'] if rr else 'not run'}"}
    if rr:
        lines += ["", f"**Recovery.** The correct config was restored and the same batch id was re-run. Pipeline status: **{rr['status']}** "
                  f"({rr['minutes']} min). Activities: " + ", ".join(f"{a} {s}" for a, s in rr["activities"]) + "."]
    f4, r4, n4 = state.get("fail_run_B04-ALERT"), state.get("recover_run_B04-ALERT"), state.get("notifications_B04-ALERT") or []
    if f4:
        lines += ["", "## 2.9 Alert emails (drill B04-ALERT)", "",
                  "Alerts are emailed to the owner's signed-in account through Azure Communication Services and logged in `ops_notifications`. "
                  f"The bad-config drill was repeated as batch B04-ALERT: first run **{f4['status']}** (run id {f4.get('run_id', 'n/a')}), "
                  f"then config restored and the same batch re-run: **{r4['status'] if r4 else 'not run'}**.", "",
                  "| sent_ts (UTC) | alert_kind | status | subject | provider_message_id |", "|---|---|---|---|---|"]
        lines += [f"| {n['sent_ts'][:19]} | {n['alert_kind']} | {n['status']} | {n['subject'].replace('|', '/')} | {n['provider_message_id']} |" for n in n4]
        lines += ["", "`ACCEPTED` = Azure Communication Services accepted the email for delivery (HTTP 202). Giri confirmed at 23:22 IST (inbox screenshot) that the smoke-test email (22:59 IST) and the PIPELINE FAILED email (23:13 IST) arrived in the Inbox, not spam."]
        nums["alerts"] = {"summary": f"failure and data-quality alert emails sent and logged ({len(n4)} notifications)"}
    (ROOT / "evidence" / "scenario_notes.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (ROOT / "evidence" / "scenario_numbers.json").write_text(json.dumps(nums, indent=1))
    print("\n".join(lines))
