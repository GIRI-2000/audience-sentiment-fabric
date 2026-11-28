"""Run a notebook or the master pipeline and wait for it.

Usage:  python 04_run.py notebook nb_ingest_bronze B20261128A [key=value ...]
        python 04_run.py pipeline [batch_id]
"""
import json
import pathlib
import sys
import time

import fabric as f

cfg = json.loads((pathlib.Path(__file__).resolve().parents[1] / "config" / "environment.json").read_text())
WS = cfg["workspace_id"]
kind = sys.argv[1]
t0 = time.time()
if kind == "notebook":
    name, batch = sys.argv[2], sys.argv[3]
    params = {"batch_id": {"value": batch, "type": "string"}}
    for kv in sys.argv[4:]:
        k, v = kv.split("=", 1)
        params[k] = {"value": v, "type": "string"}
    res = f.run_job(WS, cfg["notebooks"][name], "RunNotebook", {"parameters": params})
else:
    params = None
    if len(sys.argv) > 2:
        p = {"batch_id": sys.argv[2]}
        for kv in sys.argv[3:]:
            k, v = kv.split("=", 1)
            p[k] = float(v) if k == "simulate_api_failure_pct" else v
        params = {"parameters": p}
    res = f.run_job(WS, cfg["pipeline_id"], "Pipeline", params, timeout=7200)
print(json.dumps({"status": res.get("status"), "failureReason": res.get("failureReason"),
                  "minutes": round((time.time() - t0) / 60, 1), "id": res.get("id")}, indent=1))
