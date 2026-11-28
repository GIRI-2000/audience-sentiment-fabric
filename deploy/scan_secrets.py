"""Pre-commit / pre-push secret scan. Exit 1 on any finding.

Checks the working tree AND the full Git history for:
  * the real Azure OpenAI key and the real ACS access key (fetched from Key Vault into memory, never printed)
  * key-like assignments (api-key / accesskey / connection strings / bearer tokens)
Usage:  python deploy/scan_secrets.py
"""
import json
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
cfg = json.loads((ROOT / "config" / "environment.json").read_text())
vault = cfg["key_vault_url"].split("//")[1].split(".")[0]


def kv(name):
    return subprocess.run(["az", "keyvault", "secret", "show", "--vault-name", vault, "-n", name, "--query", "value", "-o", "tsv"],
                          capture_output=True, text=True, shell=True, check=True).stdout.strip()


secrets = {"Azure OpenAI key": kv(cfg["key_vault_secret_name"])}
acs = kv(cfg["acs_secret_name"])
secrets["ACS access key"] = acs.split("accesskey=", 1)[-1].strip(";")
secrets["ACS connection string"] = acs
del acs
assert all(len(v) > 20 for v in secrets.values()), "could not load secrets for comparison"
patterns = [re.compile(p, re.IGNORECASE) for p in (
    rb"api[-_]?key\s*[\"':=]+\s*[\"']?[A-Za-z0-9]{32,}",
    rb"accesskey=[A-Za-z0-9+/=]{20,}",
    rb"DefaultEndpoints" + rb"Protocol=https;AccountName=",  # split so this file never matches itself
    rb"Bearer\s+eyJ[A-Za-z0-9_\-]{20,}",
    rb"gh[pousr]_[A-Za-z0-9]{30,}")]
findings = []

files = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"], cwd=ROOT,
                       capture_output=True, text=True, check=True).stdout.splitlines()
for rel in files:
    if not (ROOT / rel).exists():  # deleted in the working tree; its history is scanned below
        continue
    data = (ROOT / rel).read_bytes()
    for name, val in secrets.items():
        if val.encode() in data:
            findings.append((rel, f"contains the {name}"))
    if rel == "deploy/scan_secrets.py":  # its own pattern literals; still checked for real secret values above
        continue
    for p in patterns:
        if p.search(data):
            findings.append((rel, f"matches {p.pattern[:30]!r}"))

history = subprocess.run(["git", "log", "-p", "--all", "--no-color"], cwd=ROOT, capture_output=True, check=True).stdout
commits = subprocess.run(["git", "rev-list", "--all", "--count"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
for name, val in secrets.items():
    if val.encode() in history:
        findings.append(("git history", f"contains the {name}"))
for p in patterns:
    if p.search(history):
        findings.append(("git history", f"matches {p.pattern[:30]!r}"))
secrets.clear()
print(f"scanned {len(files)} files and {commits} commits of history")
for f, why in findings:
    print("FOUND:", f, "-", why)
sys.exit(1 if findings else 0)
