"""Render docs/approvals.json into section 3 of docs/03_ai_usage_approvals_limitations.md."""
import json
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]
a = json.loads((ROOT / "docs" / "approvals.json").read_text(encoding="utf-8"))


def cell(x):
    return str(x).replace("|", "/").replace("\n", " ")


md = ["## 3. Approvals record", "",
      f"Every human approval and every decision Claude took on Giri's behalf, in time order. Times are {a['timezone']}. "
      "Rows marked *awaiting* were taken by Claude to keep the build moving and need Giri's confirmation; nothing here is "
      "presented as approved unless Giri said so.", "",
      "| When | Approver | Decision | Scope | Evidence | Status |", "|---|---|---|---|---|---|"]
md += [f"| {cell(r['when'])} | {cell(r['approver'])} | {cell(r['decision'])} | {cell(r['scope'])} | {cell(r['evidence'])} | {cell(r['status'])} |"
       for r in a["approvals"]]
md += ["", "### AI-generated artifact review log", "", "| Artifact | Produced by | Reviewed by | Outcome |", "|---|---|---|---|"]
md += [f"| {cell(r['artifact'])} | {cell(r['produced_by'])} | {cell(r['reviewed_by'])} | {cell(r['outcome'])} |" for r in a["ai_artifact_reviews"]]
md += ["", "### Sign-off", "", "| Role | Name | Date | Signature |", "|---|---|---|---|"]
md += [f"| {r['role']} | {r['name']} | {r['date'] or '__________'} | __________ |" for r in a["sign_off"]]
md += ["", "**Secrets.** The Azure OpenAI key and the email connection string exist only in Key Vault (`aoai-key`, `acs-connection-string`). "
       "Each was moved there in one piped command, is read at runtime with `notebookutils.credentials.getSecret`, and has never been "
       "printed, logged, written to a file or committed. `deploy/scan_secrets.py` checks the repo before every commit.", "",
       "**Existing resources.** No pre-existing Azure or Fabric resource was modified or deleted. Only items created for this project were changed.", ""]
p = ROOT / "docs" / "03_ai_usage_approvals_limitations.md"
s = p.read_text(encoding="utf-8")
s = re.sub(r"## 3\. Approvals.*?(?=## 4\. Limitations)", "\n".join(md) + "\n", s, flags=re.S)
p.write_text(s, encoding="utf-8")
print("approvals section rendered:", len(a["approvals"]), "approvals,", len(a["ai_artifact_reviews"]), "artifact reviews")
