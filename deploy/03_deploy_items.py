"""Build ipynb definitions from notebooks/*.py, deploy them to Fabric, and deploy pl_master.

Notebook source convention (percent format):
  # %% [markdown]   -> markdown cell (leading '# ' stripped)
  # %% [parameters] -> code cell tagged 'parameters' (pipeline overrides these)
  # %% INCLUDE      -> replaced by notebooks/common/transforms.py + nb_common.py
"""
import json
import pathlib

import fabric as f

ROOT = pathlib.Path(__file__).resolve().parents[1]
NBDIR = ROOT / "notebooks"
cfg_path = ROOT / "config" / "environment.json"
cfg = json.loads(cfg_path.read_text())
_local = ROOT / "config" / "environment.local.json"  # personal settings (alert recipients) kept out of Git
if _local.exists():
    cfg.update(json.loads(_local.read_text()))
WS = cfg["workspace_id"]
LHS = cfg["lakehouses"]

NOTEBOOKS = {  # name -> default lakehouse
    "nb_ingest_bronze": "lh_bronze", "nb_silver": "lh_silver", "nb_ai_enrich": "lh_silver",
    "nb_gold": "lh_gold", "nb_evidence": "lh_gold", "nb_log_failure": "lh_gold"}

PUBLIC_ENV = {k: cfg[k] for k in ("aoai_endpoint", "aoai_api_version", "aoai_sentiment_deployment",
                                  "aoai_summary_deployment", "key_vault_url", "key_vault_secret_name",
                                  "acs_secret_name", "acs_sender", "alert_recipients", "workspace_name")}


def include_source():
    src = (NBDIR / "common" / "transforms.py").read_text() + "\n\n" + (NBDIR / "common" / "nb_common.py").read_text()
    return (src.replace("{{WS_ID}}", WS).replace("{{LH_BRONZE}}", LHS["lh_bronze"])
               .replace("{{LH_SILVER}}", LHS["lh_silver"]).replace("{{LH_GOLD}}", LHS["lh_gold"])
               .replace("{{ENV_JSON}}", json.dumps(PUBLIC_ENV)))


def to_ipynb(py_text, default_lh):
    cells, cur, kind = [], [], None

    def flush():
        if kind is None:
            return
        text = "\n".join(cur).strip("\n")
        if kind == "markdown":
            text = "\n".join(l[2:] if l.startswith("# ") else l.lstrip("#") for l in text.splitlines())
            cells.append({"cell_type": "markdown", "metadata": {}, "source": text.splitlines(True)})
        else:
            if kind == "include":
                text = include_source()
            meta = {"tags": ["parameters"]} if kind == "parameters" else {}
            cells.append({"cell_type": "code", "metadata": meta, "source": text.splitlines(True),
                          "execution_count": None, "outputs": []})

    for line in py_text.splitlines():
        if line.startswith("# %%"):
            flush()
            tag = line[4:].strip()
            kind = {"[markdown]": "markdown", "[parameters]": "parameters", "INCLUDE": "include"}.get(tag, "code")
            cur = []
        else:
            cur.append(line)
    flush()
    return {
        "nbformat": 4, "nbformat_minor": 5, "cells": cells,
        "metadata": {
            "language_info": {"name": "python"},
            "kernel_info": {"name": "synapse_pyspark"},
            "kernelspec": {"name": "synapse_pyspark", "display_name": "Synapse PySpark", "language": "Python"},
            "microsoft": {"language": "python", "language_group": "synapse_pyspark"},
            "dependencies": {"lakehouse": {
                "default_lakehouse": LHS[default_lh], "default_lakehouse_name": default_lh,
                "default_lakehouse_workspace_id": WS,
                "known_lakehouses": [{"id": i} for i in LHS.values()]}}}}


def deploy_notebooks():
    ids = {}
    build = ROOT / "notebooks" / "build"
    build.mkdir(exist_ok=True)
    for name, lh in NOTEBOOKS.items():
        nb = to_ipynb((NBDIR / f"{name}.py").read_text(), lh)
        text = json.dumps(nb, indent=1)
        (build / f"{name}.ipynb").write_text(text)
        item = f.ensure_item(WS, name, "Notebook", {"notebook-content.ipynb": text}, description=f"{name} ({lh})")
        ids[name] = item["id"]
        print("notebook", name, item["id"])
    return ids


def nb_activity(name, nb_id, depends, params=None, timeout="0.02:00:00"):
    p = {"batch_id": {"value": {"value": "@variables('batch_id')", "type": "Expression"}, "type": "string"}}
    p.update(params or {})
    return {"name": name, "type": "TridentNotebook", "dependsOn": depends,
            "policy": {"timeout": timeout, "retry": 1, "retryIntervalInSeconds": 60, "secureOutput": False, "secureInput": False},
            "typeProperties": {"notebookId": nb_id, "workspaceId": WS, "parameters": p}}


def ok(a):
    return [{"activity": a, "dependencyConditions": ["Succeeded"]}]


def deploy_pipeline(ids):
    inline = {"_inlineInstallationEnabled": {"value": "true", "type": "bool"}}
    acts = [
        {"name": "Set batch_id", "type": "SetVariable", "dependsOn": [], "policy": {"secureOutput": False, "secureInput": False},
         "typeProperties": {"variableName": "batch_id", "value": {
             "value": "@if(empty(pipeline().parameters.batch_id), concat('B', formatDateTime(utcnow(), 'yyyyMMddHHmmss')), pipeline().parameters.batch_id)",
             "type": "Expression"}}},
        nb_activity("Ingest to Bronze", ids["nb_ingest_bronze"], ok("Set batch_id")),
        nb_activity("Silver conform and DQ", ids["nb_silver"], ok("Ingest to Bronze"), inline),
        nb_activity("AI enrichment", ids["nb_ai_enrich"], ok("Silver conform and DQ"),
                    {"simulate_api_failure_pct": {"value": {"value": "@pipeline().parameters.simulate_api_failure_pct",
                                                            "type": "Expression"}, "type": "float"}}),
        nb_activity("Gold data product", ids["nb_gold"], ok("AI enrichment")),
        nb_activity("Evidence pack", ids["nb_evidence"], ok("Gold data product")),
        nb_activity("Log failure", ids["nb_log_failure"],
                    [{"activity": "Evidence pack", "dependencyConditions": ["Failed", "Skipped"]}],
                    {"pipeline_run_id": {"value": {"value": "@pipeline().RunId", "type": "Expression"}, "type": "string"}}),
        {"name": "Fail pipeline", "type": "Fail", "dependsOn": ok("Log failure"),
         "typeProperties": {"message": {"value": "@concat('pl_master failed for batch ', variables('batch_id'), '; see ops_run_log')", "type": "Expression"},
                            "errorCode": "500"}},
    ]
    content = {"properties": {"description": "Master pipeline: ingest -> silver -> AI -> gold -> evidence, with on-failure logging",
                              "activities": acts,
                              "parameters": {"batch_id": {"type": "string", "defaultValue": ""},
                                             "simulate_api_failure_pct": {"type": "float", "defaultValue": 0}},
                              "variables": {"batch_id": {"type": "String"}}}}
    (ROOT / "pipelines" / "pl_master.json").write_text(json.dumps(content, indent=1))
    item = f.ensure_item(WS, "pl_master", "DataPipeline", {"pipeline-content.json": json.dumps(content)},
                         description="Audience sentiment master pipeline")
    print("pipeline pl_master", item["id"])
    return item["id"]


if __name__ == "__main__":
    ids = deploy_notebooks()
    cfg["notebooks"] = ids
    cfg["pipeline_id"] = deploy_pipeline(ids)
    saved = json.loads(cfg_path.read_text())
    saved.update({"notebooks": ids, "pipeline_id": cfg["pipeline_id"]})
    cfg_path.write_text(json.dumps(saved, indent=2))
