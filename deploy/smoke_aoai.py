"""Smoke-test the Azure OpenAI deployments with a structured-output call.

The key is read from Key Vault into memory via the az CLI and never printed.
"""
import json
import pathlib
import subprocess
import sys

import requests

cfg = json.loads((pathlib.Path(__file__).resolve().parents[1] / "config" / "environment.json").read_text())
vault = cfg["key_vault_url"].split("//")[1].split(".")[0]
key = subprocess.run(["az", "keyvault", "secret", "show", "--vault-name", vault, "-n", cfg["key_vault_secret_name"],
                      "--query", "value", "-o", "tsv"], capture_output=True, text=True, shell=True, check=True).stdout.strip()

schema = {"type": "object", "additionalProperties": False, "required": ["sentiment", "score"],
          "properties": {"sentiment": {"type": "string", "enum": ["positive", "negative", "neutral", "mixed"]},
                         "score": {"type": "number"}}}
for dep in sys.argv[1:] or [cfg["aoai_sentiment_deployment"], cfg["aoai_summary_deployment"]]:
    url = f"{cfg['aoai_endpoint']}openai/deployments/{dep}/chat/completions?api-version={cfg['aoai_api_version']}"
    body = {"messages": [{"role": "system", "content": "Classify sentiment."},
                         {"role": "user", "content": "The app crashes every night and support never answers."}],
            "response_format": {"type": "json_schema", "json_schema": {"name": "s", "strict": True, "schema": schema}},
            "max_completion_tokens": 2000}
    r = requests.post(url, headers={"api-key": key, "Content-Type": "application/json"}, json=body, timeout=120)
    if r.ok:
        j = r.json()
        print(dep, "OK", j["choices"][0]["message"]["content"], j.get("usage"))
    else:
        print(dep, r.status_code, r.text[:500])
del key
