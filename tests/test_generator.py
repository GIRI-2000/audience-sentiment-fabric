"""Checks that the synthetic data really contains the defects the pipeline must handle."""
import csv
import json
import pathlib
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
OUT = ROOT / "data_generator" / "output"
sys.path.insert(0, str(ROOT / "notebooks" / "common"))
import transforms as t  # noqa: E402


@pytest.fixture(scope="module", autouse=True)
def generated():
    if not (OUT / "batch1").exists():
        subprocess.run([sys.executable, str(ROOT / "data_generator" / "generate.py")], check=True)


def test_inconsistent_ids_all_normalise():
    rows = list(csv.DictReader(open(next((OUT / "batch1" / "subscribers").glob("*.csv")), encoding="utf-8")))
    raw = {r["subscriber_id"] for r in rows}
    assert any(r.startswith(" ") for r in raw) and any(r.lower().startswith("sub0") for r in raw)
    assert all(t.normalize_subscriber_id(r) for r in raw)


def test_malformed_json_present():
    bad = 0
    for p in (OUT / "batch1" / "events").glob("*.json"):
        for line in p.read_text(encoding="utf-8").splitlines():
            try:
                json.loads(line)
            except json.JSONDecodeError:
                bad += 1
    assert bad > 20


def test_one_survey_week_missing_and_two_versions():
    names = sorted(p.name for p in (OUT / "batch1" / "surveys").glob("*.csv"))
    assert any("v1" in n for n in names) and any("v2" in n for n in names)
    assert not any("20261025" in n for n in names)


def test_batch2_has_new_layout_and_duplicates():
    pdfs = [p.name for p in (OUT / "batch2" / "feedback" / "feedback_pdfs").glob("*.pdf")]
    assert any(n.startswith("PARTNER-C") for n in pdfs)
    truth = json.loads((OUT / "ground_truth" / "feedback_ground_truth.json").read_text())
    assert sum(1 for x in truth if x["duplicate_of"]) >= 5
