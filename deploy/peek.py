"""Read a (small) Delta table from OneLake locally for inspection.

Replays _delta_log JSON commits to find live parquet files, downloads them and prints rows.
Usage:  python peek.py gold ops_run_log [--where "status == 'FAILED'"] [--cols a,b] [--n 50]
"""
import argparse
import io
import json
import pathlib

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
import requests

import fabric as f

cfg = json.loads((pathlib.Path(__file__).resolve().parents[1] / "config" / "environment.json").read_text())


def _get(url):
    r = requests.get(url, headers={"Authorization": f"Bearer {f.token('https://storage.azure.com')}"})
    r.raise_for_status()
    return r.content


def read_table(layer, table):
    lh = cfg["lakehouses"][f"lh_{layer}"]
    base = f"{f.ONELAKE}/{cfg['workspace_id']}/{lh}/Tables/{table}"
    listing = requests.get(f"{f.ONELAKE}/{cfg['workspace_id']}?resource=filesystem&recursive=false&directory={lh}/Tables/{table}/_delta_log",
                           headers={"Authorization": f"Bearer {f.token('https://storage.azure.com')}"}).json()
    commits = sorted(p["name"] for p in listing.get("paths", []) if p["name"].endswith(".json"))
    live = {}
    for c in commits:
        for line in _get(f"{f.ONELAKE}/{c}" if c.startswith(cfg["workspace_id"]) else f"{base}/_delta_log/{c.split('/')[-1]}").decode().splitlines():
            a = json.loads(line)
            if "add" in a:
                live[a["add"]["path"]] = True
            elif "remove" in a:
                live.pop(a["remove"]["path"], None)
    tables = [pq.read_table(io.BytesIO(_get(f"{base}/{p}"))) for p in live]
    return pa.concat_tables(tables, promote_options="default") if tables else None


def read_schema(layer, table):
    """Column (name, spark_type) list from the latest Delta metaData action: no data files downloaded."""
    lh = cfg["lakehouses"][f"lh_{layer}"]
    base = f"{f.ONELAKE}/{cfg['workspace_id']}/{lh}/Tables/{table}"
    listing = requests.get(f"{f.ONELAKE}/{cfg['workspace_id']}?resource=filesystem&recursive=false&directory={lh}/Tables/{table}/_delta_log",
                           headers={"Authorization": f"Bearer {f.token('https://storage.azure.com')}"}).json()
    commits = sorted((p["name"] for p in listing.get("paths", []) if p["name"].endswith(".json")), reverse=True)
    for c in commits:
        for line in _get(f"{base}/_delta_log/{c.split('/')[-1]}").decode().splitlines():
            a = json.loads(line)
            if "metaData" in a:
                return [(fld["name"], fld["type"]) for fld in json.loads(a["metaData"]["schemaString"])["fields"]]
    raise RuntimeError(f"no metaData found for {table}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("layer")
    ap.add_argument("table")
    ap.add_argument("--cols")
    ap.add_argument("--n", type=int, default=40)
    ap.add_argument("--eq", help="col=value filter")
    a = ap.parse_args()
    t = read_table(a.layer, a.table)
    if t is None:
        print("empty")
        raise SystemExit
    if a.eq:
        k, v = a.eq.split("=", 1)
        t = t.filter(pc.equal(t[k], v))
    if a.cols:
        t = t.select(a.cols.split(","))
    print(f"rows={t.num_rows}")
    for r in t.slice(0, a.n).to_pylist():
        print(json.dumps(r, default=str)[:600])
