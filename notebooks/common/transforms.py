# ---- transforms.py : pure-Python transform logic shared by notebooks and unit tests ----
# Kept free of Spark imports so it runs under pytest locally; notebooks wrap these
# functions as UDFs or call them on the driver.
import datetime as _dt
import hashlib as _hashlib
import json as _json
import re as _re

_SUB_RE = _re.compile(r"^\s*sub[\s\-_]*0*(\d{1,7})\s*$", _re.IGNORECASE)


def normalize_subscriber_id(raw):
    """Map messy IDs ('sub00012', ' SUB_00012 ', 'Sub 12') to canonical 'SUB-00012'.

    Returns None when the value cannot be interpreted (sent to DQ, not guessed)."""
    if raw is None:
        return None
    m = _SUB_RE.match(str(raw))
    if not m:
        return None
    n = int(m.group(1))
    if n <= 0:
        return None
    return f"SUB-{n:05d}"


def normalize_text(text):
    """Lowercase and collapse all whitespace (incl. CRLF) for duplicate detection."""
    if text is None:
        return ""
    return _re.sub(r"\s+", " ", str(text)).strip().lower()


def content_hash(text):
    return _hashlib.sha256(normalize_text(text).encode("utf-8")).hexdigest()


def detect_survey_version(columns, mapping_cfg):
    """Pick the survey version whose signature columns are all present."""
    cols = {c.strip().lower() for c in columns}
    for version in sorted(mapping_cfg, reverse=True):
        if set(mapping_cfg[version]["signature"]).issubset(cols):
            return version
    return None


def survey_rename_map(version, mapping_cfg):
    """Source column -> canonical column for one survey version."""
    return dict(mapping_cfg[version]["rename"])


def expected_periods(start, end, step_days=7):
    """All expected period dates between start and end inclusive."""
    out, d = [], start
    while d <= end:
        out.append(d)
        d += _dt.timedelta(days=step_days)
    return out


def missing_periods(expected, received):
    got = set(received)
    return [d for d in expected if d not in got]


def lateness_days(event_ts, file_date):
    """Days between the event's date and the business date of the file it arrived in (>= 0)."""
    if event_ts is None or file_date is None:
        return None
    if isinstance(event_ts, str):
        event_ts = _dt.datetime.fromisoformat(event_ts.replace("Z", "+00:00")).replace(tzinfo=None)
    if isinstance(event_ts, _dt.datetime):
        event_ts = event_ts.date()
    return max(0, (file_date - event_ts).days)


def is_late(event_ts, file_date, threshold_days=0):
    """An event is late when it lands in a file dated after its own day (beyond the threshold)."""
    d = lateness_days(event_ts, file_date)
    return d is not None and d > threshold_days


def build_dq_expression(rule):
    """Turn a cfg_dq_rules row into a Spark SQL boolean expression (True = pass)."""
    col, rtype, p = rule["column"], rule["rule_type"], rule.get("params") or {}
    if isinstance(p, str):
        p = _json.loads(p) if p else {}
    if rtype == "not_null":
        return f"`{col}` IS NOT NULL"
    if rtype == "range":
        parts = []
        if p.get("min") is not None:
            parts.append(f"`{col}` >= {p['min']}")
        if p.get("max") is not None:
            parts.append(f"`{col}` <= {p['max']}")
        return "(" + " AND ".join(parts) + ")" if parts else "TRUE"
    if rtype == "in_set":
        vals = ", ".join("'" + str(v).replace("'", "''") + "'" for v in p["values"])
        return f"`{col}` IN ({vals})"
    if rtype == "regex":
        return f"`{col}` RLIKE '{p['pattern']}'"
    if rtype == "expression":
        return p["sql"]
    raise ValueError(f"unknown rule_type {rtype}")


def backoff_delays(retries=5, base=2.0, cap=60.0):
    return [min(cap, base ** i) for i in range(1, retries + 1)]


SENTIMENTS = ("positive", "neutral", "negative", "mixed")


def validate_ai_result(obj, taxonomy, review_threshold=0.6):
    """Clamp and clean a model response. Returns (clean_dict, list_of_issues)."""
    issues = []
    if not isinstance(obj, dict):
        return None, ["not_an_object"]
    out = dict(obj)
    if out.get("sentiment") not in SENTIMENTS:
        issues.append("bad_sentiment")
        out["sentiment"] = "neutral"
    try:
        s = float(out.get("sentiment_score", 0))
    except (TypeError, ValueError):
        issues.append("bad_score")
        s = 0.0
    out["sentiment_score"] = max(-1.0, min(1.0, s))
    try:
        c = float(out.get("confidence", 0))
    except (TypeError, ValueError):
        issues.append("bad_confidence")
        c = 0.0
    out["confidence"] = max(0.0, min(1.0, c))
    topics = out.get("topics") or []
    unknown = [t for t in topics if t not in taxonomy]
    if unknown:
        issues.append("unknown_topics:" + ",".join(unknown))
    out["topics"] = [t for t in topics if t in taxonomy]
    for k in ("experience_drivers", "complaints", "preferences"):
        v = out.get(k)
        out[k] = [str(x) for x in v] if isinstance(v, list) else []
    out["needs_review"] = out["confidence"] < review_threshold or bool(issues) or out.get("doc_type") == "unknown"
    return out, issues


_ID_PATTERNS = [
    r"Customer account:\s*(.+)", r"Reviewer:\s*(.+)", r"subscriber=(.+)", r"Subscriber ID:\s*(.+)",
    r"Re: my account\s*(.+)", r"Household acct\s*(.+)",
]
_DATE_PATTERNS = [
    (r"(\d{4}-\d{2}-\d{2})", "%Y-%m-%d"), (r"(\d{4}/\d{2}/\d{2})", "%Y/%m/%d"),
    (r"(\d{1,2} [A-Z][a-z]+ \d{4})", "%d %B %Y"),
]


def extract_doc_metadata(text):
    """Best-effort subscriber id and date from any known or unknown layout."""
    sub, date = None, None
    for pat in _ID_PATTERNS:
        m = _re.search(pat, text or "")
        if m:
            sub = normalize_subscriber_id(m.group(1).strip().split("  ")[0])
            if sub:
                break
    if not sub:
        m = _re.search(r"(sub[\s\-_]*\d{1,7})", text or "", _re.IGNORECASE)
        sub = normalize_subscriber_id(m.group(1)) if m else None
    for pat, fmt in _DATE_PATTERNS:
        m = _re.search(pat, text or "")
        if m:
            try:
                date = _dt.datetime.strptime(m.group(1), fmt).date()
                break
            except ValueError:
                continue
    return sub, date


def satisfaction_score(avg_sentiment, avg_csat, completion_rate, buffering_per_view):
    """0-100 viewer satisfaction index.

    40% feedback sentiment (-1..1), 30% survey CSAT (1..5), 20% completion rate (0..1),
    10% playback quality (buffering events per view, 0 best, >=10 worst).
    Missing components are dropped and the remaining weights re-normalised."""
    comps = []
    if avg_sentiment is not None:
        comps.append((0.4, (float(avg_sentiment) + 1) / 2))
    if avg_csat is not None:
        comps.append((0.3, (float(avg_csat) - 1) / 4))
    if completion_rate is not None:
        comps.append((0.2, float(completion_rate)))
    if buffering_per_view is not None:
        comps.append((0.1, 1 - min(float(buffering_per_view), 10.0) / 10))
    if not comps:
        return None
    w = sum(c[0] for c in comps)
    return round(100 * sum(c[0] * c[1] for c in comps) / w, 1)


def recurring_concerns(weekly_counts, min_weeks=3, window=4, min_mentions=2, week_totals=None, min_share=0.0):
    """Flag topics that are a material share of negative feedback in >= min_weeks of the last `window` weeks.

    weekly_counts: {topic: {week_start(date): negative_mentions}}
    week_totals:   optional {week_start: negative feedback items that week}; with min_share, a week only
                   counts when mentions / total >= min_share (so busy weeks do not flag every topic).
    Returns {topic: {"weeks_present": n, "trend": "rising|stable|falling", "total": m}}."""
    out = {}
    for topic, series in weekly_counts.items():
        weeks = sorted(series)[-window:]
        vals = [series[w] for w in weeks]

        def counts(w, v):
            if v < min_mentions:
                return False
            if week_totals and min_share:
                tot = week_totals.get(w) or 0
                return tot > 0 and v / tot >= min_share
            return True

        present = sum(1 for w, v in zip(weeks, vals) if counts(w, v))
        if present >= min_weeks:
            half = len(vals) // 2 or 1
            first, last = sum(vals[:half]) / half, sum(vals[half:]) / max(1, len(vals) - half)
            trend = "rising" if last > first * 1.15 else "falling" if last < first * 0.85 else "stable"
            out[topic] = {"weeks_present": present, "trend": trend, "total": sum(vals)}
    return out
def normalize_preference(text, taxonomy):
    """Map a free-text preference to one preference_code from the fixed taxonomy, or 'other'.

    taxonomy: list of {preference_code, keywords, priority}. The lowest priority number among matching
    categories wins, so 'short, non-intrusive adverts' maps to fewer_ads rather than picture quality."""
    t = " " + normalize_text(text) + " "
    hits = [c for c in taxonomy if any(k in t for k in c["keywords"])]
    if not hits:
        return "other"
    return min(hits, key=lambda c: c.get("priority", 100))["preference_code"]


def parse_acs_connection_string(conn):
    """'endpoint=https://x.communication.azure.com/;accesskey=...' -> (endpoint_host, access_key_b64)."""
    parts = dict(p.split("=", 1) for p in conn.strip().strip(";").split(";") if "=" in p)
    host = parts["endpoint"].split("//", 1)[-1].rstrip("/")
    return host, parts["accesskey"]


def acs_signed_headers(host, access_key_b64, path_and_query, body_bytes, date_str, method="POST"):
    """HMAC-SHA256 headers for the Azure Communication Services REST API (no SDK needed)."""
    import base64 as _b64
    import hmac as _hmac
    content_hash = _b64.b64encode(_hashlib.sha256(body_bytes).digest()).decode()
    to_sign = f"POST\n{path_and_query}\n{date_str};{host};{content_hash}"
    sig = _b64.b64encode(_hmac.new(_b64.b64decode(access_key_b64), to_sign.encode(), _hashlib.sha256).digest()).decode()
    return {"x-ms-date": date_str, "x-ms-content-sha256": content_hash, "host": host,
            "Authorization": f"HMAC-SHA256 SignedHeaders=x-ms-date;host;x-ms-content-sha256&Signature={sig}",
            "Content-Type": "application/json"}


def acs_send_email(conn, sender, recipients, subject, text, html=None, timeout=30):
    """Send an email through Azure Communication Services Email. Returns (ok, message_id_or_error)."""
    import email.utils as _eu
    import requests as _rq
    host, key = parse_acs_connection_string(conn)
    pq = "/emails:send?api-version=2023-03-31"
    body = _json.dumps({"senderAddress": sender, "recipients": {"to": [{"address": r} for r in recipients]},
                        "content": {"subject": subject, "plainText": text, **({"html": html} if html else {})}}).encode()
    headers = acs_signed_headers(host, key, pq, body, _eu.formatdate(usegmt=True))
    r = _rq.post(f"https://{host}{pq}", data=body, headers=headers, timeout=timeout)
    if r.status_code == 202:
        return True, r.json().get("id", "")
    return False, f"HTTP {r.status_code}: {r.text[:300]}"


def alert_email_content(batch_id, kind, items, workspace_name):
    """Subject and plain-text body for an alert email (pure, testable)."""
    subject = f"[Audience Sentiment] {kind} - batch {batch_id} ({len(items)} item{'s' if len(items) != 1 else ''})"
    lines = [f"Workspace: {workspace_name}", f"Batch: {batch_id}", f"Alert type: {kind}", ""]
    lines += [f"- {i}" for i in items]
    lines += ["", "Details: ops_alerts, ops_dq_results and ops_run_log in lh_gold, and the 'Data quality & ops' report page."]
    return subject, "\n".join(lines)
# ---- end transforms.py ----
