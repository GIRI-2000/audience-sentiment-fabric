"""Refresh (frame) the Direct Lake model and run DAX queries via the Power BI REST API."""
import json, sys, time, requests, fabric as f
cfg = json.load(open(__file__.rsplit("\\", 1)[0].rsplit("/", 1)[0] + "/../config/environment.json"))
ws, sm = cfg["workspace_id"], cfg["semantic_model_id"]
H = lambda: {"Authorization": "Bearer " + f.token("https://analysis.windows.net/powerbi/api"), "Content-Type": "application/json"}
BASE = f"https://api.powerbi.com/v1.0/myorg/groups/{ws}/datasets/{sm}"

def refresh():
    requests.post(BASE + "/refreshes", headers=H(), json={"type": "full"})
    for _ in range(60):
        time.sleep(5)
        v = requests.get(BASE + "/refreshes?$top=1", headers=H()).json()["value"][0]
        if v["status"] in ("Completed", "Failed"):
            return v
    return v

def query(q):
    r = requests.post(BASE + "/executeQueries", headers=H(), json={"queries": [{"query": q}], "serializerSettings": {"includeNulls": True}})
    if not r.ok:
        return {"error": r.text[:800]}
    return r.json()["results"][0]["tables"][0]["rows"]

if __name__ == "__main__":
    if "refresh" in sys.argv:
        v = refresh(); print("refresh", v["status"], str(v.get("serviceExceptionJson", ""))[:800])
    for q in sys.argv[1:]:
        if q != "refresh":
            print(json.dumps(query(q), indent=0, default=str)[:3000])
