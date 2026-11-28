"""Pre-commit secret scan: fails if the Azure OpenAI key (or anything key-shaped) is in the repo.

The real key is fetched from Key Vault into memory only and compared byte-wise; it is never printed.
Usage:  python deploy/scan_secrets.py   (exit 1 on any finding)
"""
import json
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
cfg = json.loads((ROOT / "config" / "environment.json").read_text())
vault = cfg["key_vault_url"].split("//")[1].split(".")[0]
key = subprocess.run(["az", "keyvault", "secret", "show", "--vault-name", vault, "-n", cfg["key_vault_secret_name"],
                      "--query", "value", "-o", "tsv"], capture_output=True, text=True, shell=True, check=True).stdout.strip()
assert len(key) > 20, "could not load key for comparison"
files = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"], cwd=ROOT,
                       capture_output=True, text=True, check=True).stdout.splitlines()
pattern = re.compile(rb"(api[-_]?key\s*[\"':=]+\s*[\"']?[A-Za-z0-9]{32,})", re.IGNORECASE)
findings = []
for rel in files:
    data = (ROOT / rel).read_bytes()
    if key.encode() in data:
        findings.append((rel, "contains the Azure OpenAI key"))
    elif pattern.search(data):
        findings.append((rel, "key-like assignment"))
del key
print(f"scanned {len(files)} files")
for f, why in findings:
    print("FOUND:", f, "-", why)
sys.exit(1 if findings else 0)
