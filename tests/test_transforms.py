import datetime as dt
import json
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "notebooks" / "common"))
import transforms as t  # noqa: E402

MAPPING = json.loads((ROOT / "config" / "cfg_survey_mapping.json").read_text())
TAXONOMY = {r["topic_code"] for r in json.loads((ROOT / "config" / "cfg_topic_taxonomy.json").read_text())}
DQ_RULES = json.loads((ROOT / "config" / "cfg_dq_rules.json").read_text())


@pytest.mark.parametrize("raw,expected", [
    ("SUB-00012", "SUB-00012"), ("sub00012", "SUB-00012"), (" SUB_00012 ", "SUB-00012"),
    ("Sub 12", "SUB-00012"), ("sub-00012", "SUB-00012"), ("SUB-0", None), ("CUST-12", None),
    ("", None), (None, None), ("SUB-12a", None),
])
def test_normalize_subscriber_id(raw, expected):
    assert t.normalize_subscriber_id(raw) == expected


def test_content_hash_ignores_whitespace_and_case():
    a = "Customer: The app crashes.\nAgent: Sorry"
    b = "customer:  the APP crashes.\r\nAgent:   sorry  "
    assert t.content_hash(a) == t.content_hash(b)
    assert t.content_hash(a) != t.content_hash(a + " extra")


def test_survey_version_detection_and_rename():
    v1_cols = ["response_id", "subscriber_id", "survey_date", "nps_score", "satisfaction_1to5", "comments"]
    v2_cols = ["response_id", "subscriber_id", "survey_date", "nps_score", "csat_score", "would_recommend", "comments"]
    assert t.detect_survey_version(v1_cols, MAPPING) == "v1"
    assert t.detect_survey_version(v2_cols, MAPPING) == "v2"
    assert t.detect_survey_version(["foo", "bar"], MAPPING) is None
    assert t.survey_rename_map("v1", MAPPING) == {"satisfaction_1to5": "csat_score"}


def test_missing_survey_week_detected():
    expected = t.expected_periods(dt.date(2026, 10, 11), dt.date(2026, 11, 8))
    assert len(expected) == 5
    received = [dt.date(2026, 10, 11), dt.date(2026, 10, 18), dt.date(2026, 11, 1), dt.date(2026, 11, 8)]
    assert t.missing_periods(expected, received) == [dt.date(2026, 10, 25)]


@pytest.mark.parametrize("ts,file_date,late,days", [
    ("2026-11-02T10:00:00Z", dt.date(2026, 11, 2), False, 0),
    ("2026-11-01T23:59:00Z", dt.date(2026, 11, 2), True, 1),
    ("2026-10-28T08:00:00Z", dt.date(2026, 11, 12), True, 15),
    (dt.datetime(2026, 11, 12, 1), dt.date(2026, 11, 12), False, 0),
])
def test_late_events(ts, file_date, late, days):
    assert t.is_late(ts, file_date) is late
    assert t.lateness_days(ts, file_date) == days


def test_late_threshold():
    assert t.is_late("2026-11-01T10:00:00Z", dt.date(2026, 11, 2), threshold_days=1) is False


def test_dq_expressions_for_every_configured_rule():
    for rule in DQ_RULES:
        expr = t.build_dq_expression(rule)
        assert isinstance(expr, str) and expr
    rng = t.build_dq_expression({"column": "watch_minutes", "rule_type": "range", "params": {"min": 0, "max": 600}})
    assert rng == "(`watch_minutes` >= 0 AND `watch_minutes` <= 600)"
    s = t.build_dq_expression({"column": "plan", "rule_type": "in_set", "params": json.dumps({"values": ["A", "O'B"]})})
    assert s == "`plan` IN ('A', 'O''B')"
    with pytest.raises(ValueError):
        t.build_dq_expression({"column": "x", "rule_type": "nope"})


def test_backoff_is_exponential_and_capped():
    assert t.backoff_delays(5, base=2.0, cap=10) == [2.0, 4.0, 8.0, 10, 10]


def test_validate_ai_result_clamps_and_flags():
    raw = {"doc_type": "call_transcript", "sentiment": "negative", "sentiment_score": -3, "confidence": 0.4,
           "topics": ["streaming_quality", "made_up_topic"], "complaints": ["buffering"], "experience_drivers": None}
    clean, issues = t.validate_ai_result(raw, TAXONOMY)
    assert clean["sentiment_score"] == -1.0
    assert clean["topics"] == ["streaming_quality"]
    assert clean["experience_drivers"] == []
    assert clean["needs_review"] is True
    assert any(i.startswith("unknown_topics") for i in issues)


def test_validate_ai_result_good_case_not_flagged():
    raw = {"doc_type": "content_review", "sentiment": "positive", "sentiment_score": 0.8, "confidence": 0.93,
           "topics": ["content_library"], "complaints": [], "experience_drivers": ["originals"], "preferences": []}
    clean, issues = t.validate_ai_result(raw, TAXONOMY)
    assert issues == [] and clean["needs_review"] is False


def test_validate_ai_result_rejects_non_object():
    assert t.validate_ai_result("oops", TAXONOMY) == (None, ["not_an_object"])


@pytest.mark.parametrize("text,sub,date", [
    ("Call ID: CALL-1\nDate: 2026-11-04\nCustomer account: sub00077\n", "SUB-00077", dt.date(2026, 11, 4)),
    ("Re: my account  SUB_00012 \n 04 November 2026", "SUB-00012", dt.date(2026, 11, 4)),
    ("Household acct Sub 91\nObserved 2026/11/11", "SUB-00091", dt.date(2026, 11, 11)),
    ("A brand new layout mentioning sub-00450 somewhere", "SUB-00450", None),
    ("nothing useful", None, None),
])
def test_extract_doc_metadata_across_layouts(text, sub, date):
    assert t.extract_doc_metadata(text) == (sub, date)


def test_satisfaction_score_bounds_and_reweighting():
    assert t.satisfaction_score(1, 5, 1, 0) == 100.0
    assert t.satisfaction_score(-1, 1, 0, 10) == 0.0
    assert t.satisfaction_score(None, None, None, None) is None
    # only sentiment available -> weight renormalised to 100%
    assert t.satisfaction_score(0, None, None, None) == 50.0
    # 0.4*0.6 + 0.3*0.75 + 0.2*0.5 + 0.1*0.8 = 0.645
    assert t.satisfaction_score(0.2, 4, 0.5, 2) == pytest.approx(64.5, abs=0.05)


def test_recurring_concerns():
    w = [dt.date(2026, 10, 5) + dt.timedelta(days=7 * i) for i in range(5)]
    counts = {"ads": dict(zip(w, [1, 3, 4, 5, 8])), "subtitles_audio": dict(zip(w, [0, 0, 3, 0, 1]))}
    out = t.recurring_concerns(counts, min_weeks=3, window=4, min_mentions=2)
    assert set(out) == {"ads"}
    assert out["ads"]["trend"] == "rising" and out["ads"]["weeks_present"] == 4


def test_recurring_concerns_share_threshold():
    w = [dt.date(2026, 10, 5) + dt.timedelta(days=7 * i) for i in range(4)]
    counts = {"ads": dict(zip(w, [5, 5, 5, 5])), "live_events": dict(zip(w, [3, 3, 3, 3]))}
    totals = dict(zip(w, [20, 20, 20, 20]))
    out = t.recurring_concerns(counts, min_mentions=3, week_totals=totals, min_share=0.2)
    assert set(out) == {"ads"}


def test_acs_connection_string_parsing():
    host, key = t.parse_acs_connection_string("endpoint=https://acs-x.unitedstates.communication.azure.com/;accesskey=QUJDRA==")
    assert host == "acs-x.unitedstates.communication.azure.com" and key == "QUJDRA=="


def test_acs_signature_is_deterministic_and_signs_host_date_and_body():
    import base64, hashlib, hmac
    key = base64.b64encode(b"secret-key-for-test").decode()
    body = b'{"a":1}'
    h = t.acs_signed_headers("acs-x.communication.azure.com", key, "/emails:send?api-version=2023-03-31", body,
                             "Sat, 28 Nov 2026 17:00:00 GMT")
    content_hash = base64.b64encode(hashlib.sha256(body).digest()).decode()
    expected = base64.b64encode(hmac.new(b"secret-key-for-test",
                                         ("POST\n/emails:send?api-version=2023-03-31\nSat, 28 Nov 2026 17:00:00 GMT;"
                                          f"acs-x.communication.azure.com;{content_hash}").encode(), hashlib.sha256).digest()).decode()
    assert h["x-ms-content-sha256"] == content_hash
    assert h["Authorization"].endswith("Signature=" + expected)
    assert "SignedHeaders=x-ms-date;host;x-ms-content-sha256" in h["Authorization"]


def test_alert_email_content():
    subject, body = t.alert_email_content("B03", "PIPELINE FAILED", ["stage nb_silver.viewing failed"], "WS")
    assert subject == "[Audience Sentiment] PIPELINE FAILED - batch B03 (1 item)"
    assert "- stage nb_silver.viewing failed" in body and "Batch: B03" in body


PREF_TAX = json.loads((ROOT / "config" / "cfg_preference_taxonomy.json").read_text())


@pytest.mark.parametrize("text,code", [
    ("short, non-intrusive adverts", "fewer_ads"),
    ("4K picture quality", "picture_quality"),
    ("Stunning HDR on my TV", "picture_quality"),
    ("live football coverage", "live_sports"),
    ("more original documentaries", "original_new_content"),
    ("personalised rows on the home page", "personalised_recommendations"),
    ("subtitle options", "subtitles_audio"),
    ("clear and simple billing", "fair_price"),
    ("friendly support agent", "helpful_support"),
    ("works on all my devices", "multi_device"),
    ("streams start instantly", "reliable_playback"),
    ("a purple logo", "other"),
])
def test_normalize_preference(text, code):
    assert t.normalize_preference(text, PREF_TAX) == code


def test_preference_taxonomy_codes_unique():
    codes = [c["preference_code"] for c in PREF_TAX]
    assert len(codes) == len(set(codes)) == 10
