"""Upload config, helper libs, ground truth and one landing batch to lh_bronze/Files via OneLake DFS.

Usage:  python 02_upload.py config      # config/*.json, libs, ground truth
        python 02_upload.py batch1      # data_generator/output/batch1 -> Files/landing/
        python 02_upload.py batch2
"""
import concurrent.futures as cf
import json
import pathlib
import sys

import fabric as f

ROOT = pathlib.Path(__file__).resolve().parents[1]
cfg = json.loads((ROOT / "config" / "environment.json").read_text())
WS = cfg["workspace_name"]


def upload(pairs):
    def one(p):
        local, remote = p
        f.onelake_put(WS, "lh_bronze", remote, local.read_bytes())
        return remote
    with cf.ThreadPoolExecutor(8) as pool:
        done = list(pool.map(one, pairs))
    print(f"uploaded {len(done)} files")


what = sys.argv[1]
if what == "config":
    pairs = [(p, f"config/{p.name}") for p in (ROOT / "config").glob("cfg_*.json")]
    pairs += [(p, f"libs/{p.name}") for p in (ROOT / "deploy" / "libs").glob("*.whl")]
    gt = ROOT / "data_generator" / "output" / "ground_truth" / "feedback_ground_truth.json"
    pairs.append((gt, "ground_truth/feedback_ground_truth.json"))
else:
    base = ROOT / "data_generator" / "output" / what
    pairs = [(p, "landing/" + p.relative_to(base).as_posix()) for p in base.rglob("*") if p.is_file()]
upload(pairs)
