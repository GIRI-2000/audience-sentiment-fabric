"""Create the Fabric workspace and medallion lakehouses (idempotent)."""
import json
import pathlib

import fabric as f

CFG = pathlib.Path(__file__).resolve().parents[1] / "config" / "environment.json"
cfg = json.loads(CFG.read_text())

ws = f.ensure_workspace(cfg["workspace_name"], cfg["fabric_capacity_id"],
                        "Audience Sentiment & Viewer Experience Analytics capstone")
print("workspace", ws["id"])
cfg["workspace_id"] = ws["id"]
for lh in ("lh_bronze", "lh_silver", "lh_gold"):
    item = f.ensure_item(ws["id"], lh, "Lakehouse", description=f"{lh} medallion layer")
    cfg.setdefault("lakehouses", {})[lh] = item["id"]
    print(lh, item["id"])
CFG.write_text(json.dumps(cfg, indent=2))
