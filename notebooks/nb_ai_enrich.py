# %% [markdown]
# # nb_ai_enrich
# AI document understanding with Azure OpenAI (structured JSON-schema output).
# * Inputs: de-duplicated feedback documents (`slv_feedback`) + survey free-text comments (`slv_survey`).
# * One call per item -> doc_type, sentiment, score, confidence, topics (controlled taxonomy), drivers,
#   complaints, preferences, verbatim evidence quote, source page.
# * Cache keyed by content hash + prompt version (`ai_cache`): re-runs cost nothing.
# * Retry with exponential backoff; final failures -> `ai_exceptions`; low confidence / ungrounded quote ->
#   `needs_review`.
# * Step 2: weekly per-segment summaries and recommendations (`slv_segment_insights`).
# The API key is read at runtime from Azure Key Vault and is never printed or stored.

# %% [parameters]
batch_id = ""
max_workers = 8
review_threshold = 0.6
simulate_api_failure_pct = 0.0

# %% INCLUDE

# %%
import concurrent.futures as cf
import hashlib
import random

import requests

NB = "nb_ai_enrich"
assert batch_id, "batch_id is required"
PROMPT_VERSION = "fb-v1"
SUMMARY_PROMPT_VERSION = "seg-v1"
API_KEY = notebookutils.credentials.getSecret(CFG["key_vault_url"], CFG["key_vault_secret_name"])
ENDPOINT, API_VERSION = CFG["aoai_endpoint"], CFG["aoai_api_version"]
taxonomy = {r.topic_code: r.topic_name for r in read("bronze", "cfg_topic_taxonomy").collect()}
DOC_TYPES = ["call_transcript", "content_review", "survey_free_text", "feedback_form", "complaint_letter",
             "partner_report", "unknown"]

FEEDBACK_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["doc_type", "sentiment", "sentiment_score", "confidence", "topics", "experience_drivers",
                 "complaints", "preferences", "evidence_quote", "source_page", "summary"],
    "properties": {
        "doc_type": {"type": "string", "enum": DOC_TYPES},
        "sentiment": {"type": "string", "enum": ["positive", "neutral", "negative", "mixed"]},
        "sentiment_score": {"type": "number", "description": "-1 very negative .. 1 very positive"},
        "confidence": {"type": "number", "description": "0..1 confidence in the sentiment label"},
        "topics": {"type": "array", "items": {"type": "string", "enum": list(taxonomy)}},
        "experience_drivers": {"type": "array", "items": {"type": "string"}},
        "complaints": {"type": "array", "items": {"type": "string"}},
        "preferences": {"type": "array", "items": {"type": "string"}},
        "evidence_quote": {"type": "string"},
        "source_page": {"type": "integer"},
        "summary": {"type": "string"}}}

SYSTEM = f"""You analyse viewer feedback for a video streaming service.
Classify the document type from its content (layouts vary and new layouts appear; use "unknown" only if
it is not viewer feedback). Judge the viewer's overall sentiment, ignoring agent politeness in transcripts.
Use only these topic codes: {json.dumps(taxonomy)}.
experience_drivers = short noun phrases for what drives the experience (good or bad);
complaints = short phrases for concrete problems; preferences = stated likes or wishes.
evidence_quote = an exact, verbatim span (max 25 words) copied from the text that best supports the sentiment.
source_page = the page number the quote is on ([page N] markers; 1 if none).
confidence = your probability that the sentiment label is correct. summary = one sentence."""


def call_aoai(deployment, messages, schema, name, max_tokens=4000, force_fail=False):
    url = f"{ENDPOINT}openai/deployments/{deployment}/chat/completions?api-version={API_VERSION}"
    body = {"messages": messages, "max_completion_tokens": max_tokens,
            "response_format": {"type": "json_schema", "json_schema": {"name": name, "strict": True, "schema": schema}}}
    last = None
    delays = backoff_delays(5, base=2.0)
    for attempt in range(len(delays) + 1):
        try:
            if force_fail:  # exception-scenario test: this item fails on every attempt (simulated outage)
                raise RuntimeError("HTTP 503 (simulated outage for exception-scenario test)")
            t0 = time.time()
            r = requests.post(url, headers={"api-key": API_KEY, "Content-Type": "application/json"}, json=body, timeout=120)
            if r.status_code in (429, 500, 502, 503, 504):
                raise RuntimeError(f"HTTP {r.status_code}")
            if r.status_code >= 400:
                return None, {"error": f"HTTP {r.status_code}: {r.text[:300]}", "attempts": attempt + 1, "retryable": False}
            j = r.json()
            content = j["choices"][0]["message"].get("content")
            if not content:
                raise RuntimeError("empty content: " + str(j["choices"][0].get("finish_reason")))
            u = j.get("usage", {})
            return {"result": json.loads(content), "tokens_in": u.get("prompt_tokens", 0),
                    "tokens_out": u.get("completion_tokens", 0), "latency_ms": int((time.time() - t0) * 1000),
                    "attempts": attempt + 1}, None
        except Exception as ex:
            last = f"{type(ex).__name__}: {ex}"
            if attempt < len(delays):
                time.sleep(delays[attempt] + random.random())
    return None, {"error": last, "attempts": len(delays) + 1, "retryable": True}

# %% [markdown]
# ## 1. Build the work list and check the cache

# %%
fb = (read("silver", "slv_feedback").where("NOT is_duplicate")
      .select(F.col("doc_id").alias("item_id"), "text", "content_hash", F.col("file_path").alias("source_file"),
              F.col("source_folder").alias("source_kind"), "subscriber_id", F.col("doc_date").alias("item_date")))
sv = (read("silver", "slv_survey").where("comments IS NOT NULL AND length(trim(comments)) > 0")
      .select(F.concat(F.lit("SVY-"), "response_id").alias("item_id"), F.col("comments").alias("text"),
              content_hash_udf("comments").alias("content_hash"), F.col("_source_file").alias("source_file"),
              F.lit("survey_comment").alias("source_kind"), "subscriber_id", F.col("survey_date").alias("item_date")))
items = fb.unionByName(sv).withColumn("cache_key", F.sha2(F.concat_ws("|", "content_hash", F.lit(PROMPT_VERSION)), 256))
CACHE_SCHEMA = ("cache_key string, content_hash string, prompt_version string, model string, result_json string, "
                "tokens_in long, tokens_out long, latency_ms long, attempts int, created_ts timestamp, _batch_id string")
if not exists("silver", "ai_cache"):
    write(spark.createDataFrame([], CACHE_SCHEMA), "silver", "ai_cache")
cached = read("silver", "ai_cache").select("cache_key")
todo = items.join(cached, "cache_key", "left_anti").dropDuplicates(["cache_key"]).collect()
print(f"items={items.count()} to_call={len(todo)}")

# %% [markdown]
# ## 2. Call the model (parallel, cached, retried)

# %%
with stage(batch_id, NB, "feedback_enrichment") as st:
    dep = CFG["aoai_sentiment_deployment"]

    def work(row):
        msgs = [{"role": "system", "content": SYSTEM},
                {"role": "user", "content": f"Source: {row.source_kind}\n---\n{row.text[:12000]}"}]
        force = float(simulate_api_failure_pct or 0) > 0 and random.random() < float(simulate_api_failure_pct)
        return row, *call_aoai(dep, msgs, FEEDBACK_SCHEMA, "feedback_analysis", force_fail=force)

    ok_rows, err_rows = [], []
    with cf.ThreadPoolExecutor(max_workers=int(max_workers)) as pool:
        for row, res, err in pool.map(work, todo):
            if res:
                ok_rows.append((row.cache_key, row.content_hash, PROMPT_VERSION, dep, json.dumps(res["result"]),
                                res["tokens_in"], res["tokens_out"], res["latency_ms"], res["attempts"], now(), batch_id))
            else:
                err_rows.append((batch_id, row.item_id, row.source_file, row.source_kind, err["error"], err["attempts"],
                                 err["retryable"], now()))
    if ok_rows:
        write(spark.createDataFrame(ok_rows, CACHE_SCHEMA), "silver", "ai_cache", mode="append")
    if err_rows:
        write(spark.createDataFrame(err_rows, "batch_id string, item_id string, source_file string, source_kind string, "
                                              "error string, attempts int, retryable boolean, logged_ts timestamp"),
              "silver", "ai_exceptions", mode="append")
    tin = sum(r[5] for r in ok_rows)
    tout = sum(r[6] for r in ok_rows)
    log_recon(batch_id, "ai", "silver", "items_total", items.count())
    log_recon(batch_id, "ai", "silver", "cache_hits", items.count() - len(todo))
    log_recon(batch_id, "ai", "silver", "model_calls_ok", len(ok_rows))
    log_recon(batch_id, "ai", "silver", "model_calls_failed", len(err_rows))
    log_recon(batch_id, "ai", "silver", "tokens_in", tin)
    log_recon(batch_id, "ai", "silver", "tokens_out", tout)
    st["rows"] = len(ok_rows)
    st["message"] = f"calls_ok={len(ok_rows)} failed={len(err_rows)} cache_hits={items.count() - len(todo)} tokens_in={tin} tokens_out={tout}"

# %% [markdown]
# ## 3. Validate, ground the evidence quote, flag for review

# %%
with stage(batch_id, NB, "validate_results") as st:
    cache = read("silver", "ai_cache").where(F.col("prompt_version") == PROMPT_VERSION).dropDuplicates(["cache_key"])
    joined = items.join(cache.select("cache_key", "model", "result_json"), "cache_key", "left").collect()
    out = []
    for r in joined:
        if r.result_json is None:
            continue  # still failing -> lives in ai_exceptions, picked up again next run
        clean, issues = validate_ai_result(json.loads(r.result_json), taxonomy, float(review_threshold))
        quote = clean.get("evidence_quote") or ""
        grounded = bool(quote) and normalize_text(quote).strip(" .\"'") in normalize_text(r.text)
        if not grounded:
            issues.append("quote_not_found_in_source")
            clean["needs_review"] = True
        out.append((r.item_id, r.source_kind, r.source_file, int(clean.get("source_page") or 1), r.subscriber_id,
                    r.item_date, clean.get("doc_type"), clean["sentiment"], float(clean["sentiment_score"]),
                    float(clean["confidence"]), clean["topics"], clean["experience_drivers"], clean["complaints"],
                    clean["preferences"], quote, grounded, clean.get("summary", ""), bool(clean["needs_review"]),
                    issues, r.model, PROMPT_VERSION, r.content_hash))
    schema = ("item_id string, source_kind string, source_file string, source_page int, subscriber_id string, item_date date, "
              "doc_type string, sentiment string, sentiment_score double, confidence double, topics array<string>, "
              "experience_drivers array<string>, complaints array<string>, preferences array<string>, evidence_quote string, "
              "quote_grounded boolean, summary string, needs_review boolean, validation_issues array<string>, model string, "
              "prompt_version string, content_hash string")
    enriched = spark.createDataFrame(out, schema)
    write(enriched, "silver", "slv_feedback_enriched")
    nr = enriched.where("needs_review").count()
    log_recon(batch_id, "ai", "silver", "enriched_items", len(out))
    log_recon(batch_id, "ai", "silver", "needs_review", nr)
    st["rows"] = len(out)
    st["message"] = f"enriched={len(out)} needs_review={nr}"

display(enriched.select("item_id", "doc_type", "sentiment", "sentiment_score", "confidence", "topics", "evidence_quote",
                        "source_file", "source_page", "needs_review").limit(10))

# %% [markdown]
# ## 4. Agent-style weekly segment summaries and recommendations

# %%
SEG_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["summary", "top_issues", "recommendations"],
    "properties": {
        "summary": {"type": "string"},
        "top_issues": {"type": "array", "items": {"type": "string"}},
        "recommendations": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["action", "owner_team", "priority", "rationale"],
            "properties": {"action": {"type": "string"},
                           "owner_team": {"type": "string", "enum": ["Platform Engineering", "Content", "Product", "Pricing", "Customer Care", "Ad Sales"]},
                           "priority": {"type": "string", "enum": ["high", "medium", "low"]},
                           "rationale": {"type": "string"}}}}}}

with stage(batch_id, NB, "segment_summaries") as st:
    subs = (read("silver", "slv_subscriber")
            .withColumn("_rn", F.row_number().over(Window.partitionBy("subscriber_id").orderBy(F.col("extract_date").desc())))
            .where("_rn = 1").select("subscriber_id", "plan_tier"))
    e = (read("silver", "slv_feedback_enriched").join(subs, "subscriber_id", "left")
         .withColumn("plan_tier", F.coalesce("plan_tier", F.lit("Unknown")))
         .withColumn("week_start", F.date_trunc("week", "item_date").cast("date")))
    groups = (e.groupBy("week_start", "plan_tier")
               .agg(F.count("*").alias("n"), F.avg("sentiment_score").alias("avg_score"),
                    F.avg((F.col("sentiment") == "negative").cast("int")).alias("pct_negative"),
                    F.flatten(F.collect_list("complaints")).alias("complaints"),
                    F.flatten(F.collect_list("topics")).alias("topics"),
                    F.collect_list("evidence_quote").alias("quotes"))
               .where("n >= 3").collect())
    if not exists("silver", "ai_summary_cache"):
        write(spark.createDataFrame([], "cache_key string, result_json string, created_ts timestamp"), "silver", "ai_summary_cache")
    scache = {r.cache_key: r.result_json for r in read("silver", "ai_summary_cache").collect()}
    sdep = CFG["aoai_summary_deployment"]

    def seg_work(g):
        payload = {"week_start": g.week_start.isoformat(), "segment": f"{g.plan_tier} plan", "feedback_items": g.n,
                   "avg_sentiment": round(g.avg_score, 3), "pct_negative": round(g.pct_negative, 3),
                   "topic_mentions": {t: g.topics.count(t) for t in set(g.topics)},
                   "complaints": g.complaints[:60], "evidence_quotes": g.quotes[:15]}
        key = hashlib.sha256((SUMMARY_PROMPT_VERSION + json.dumps(payload, sort_keys=True)).encode()).hexdigest()
        if key in scache:
            return g, key, json.loads(scache[key]), None, False
        msgs = [{"role": "system", "content": "You are an audience-insights analyst for a streaming service. Summarise the week's "
                 "feedback for this segment in 2-3 sentences, list the top issues, and give 2-4 concrete, prioritised "
                 "recommendations with the owning team. Base everything only on the data given."},
                {"role": "user", "content": json.dumps(payload)}]
        res, err = call_aoai(sdep, msgs, SEG_SCHEMA, "segment_summary", max_tokens=6000)
        return g, key, (res or {}).get("result"), err, True

    seg_rows, new_cache = [], []
    with cf.ThreadPoolExecutor(max_workers=6) as pool:
        for g, key, res, err, fresh in pool.map(seg_work, groups):
            if res is None:
                print("segment summary failed", g.week_start, g.plan_tier, err)
                continue
            if fresh:
                new_cache.append((key, json.dumps(res), now()))
            seg_rows.append((g.week_start, g.plan_tier, int(g.n), float(g.avg_score), float(g.pct_negative), res["summary"],
                             res["top_issues"], json.dumps(res["recommendations"]), sdep))
    if new_cache:
        write(spark.createDataFrame(new_cache, "cache_key string, result_json string, created_ts timestamp"),
              "silver", "ai_summary_cache", mode="append")
    write(spark.createDataFrame(seg_rows, "week_start date, plan_tier string, feedback_items int, avg_sentiment double, "
                                          "pct_negative double, summary string, top_issues array<string>, "
                                          "recommendations_json string, model string"), "silver", "slv_segment_insights")
    st["rows"] = len(seg_rows)
    st["message"] = f"segments={len(seg_rows)} new_calls={len(new_cache)}"

# %%
del API_KEY
notebookutils.notebook.exit(json.dumps({"batch_id": batch_id}))
