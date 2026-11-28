"""Thin helpers for the Fabric REST API and OneLake DFS API.

Auth uses the signed-in Azure CLI identity (no secrets stored anywhere).
"""
import base64
import json
import subprocess
import time

import requests

API = "https://api.fabric.microsoft.com/v1"
ONELAKE = "https://onelake.dfs.fabric.microsoft.com"
_tokens = {}


def token(resource="https://api.fabric.microsoft.com"):
    t = _tokens.get(resource)
    if t and t[1] > time.time() + 300:
        return t[0]
    out = subprocess.run(
        ["az", "account", "get-access-token", "--resource", resource, "-o", "json"],
        capture_output=True, text=True, shell=True, check=True).stdout
    d = json.loads(out)
    _tokens[resource] = (d["accessToken"], d.get("expires_on", time.time() + 3000))
    return d["accessToken"]


def _h():
    return {"Authorization": f"Bearer {token()}", "Content-Type": "application/json"}


def wait_lro(resp, timeout=900):
    """Follow a Fabric long-running operation until it finishes."""
    if resp.status_code not in (202,):
        resp.raise_for_status()
        return resp.json() if resp.content else {}
    loc = resp.headers.get("Location")
    start = time.time()
    while time.time() - start < timeout:
        time.sleep(int(resp.headers.get("Retry-After", 3)))
        r = requests.get(loc, headers=_h())
        r.raise_for_status()
        body = r.json() if r.content else {}
        status = body.get("status")
        if status == "Succeeded":
            rr = requests.get(loc.rstrip("/") + "/result", headers=_h())
            return rr.json() if rr.ok and rr.content else body
        if status in ("Failed", "Cancelled"):
            raise RuntimeError(json.dumps(body))
    raise TimeoutError(loc)


def get(path):
    r = requests.get(API + path, headers=_h())
    r.raise_for_status()
    return r.json()


def post(path, body=None):
    r = requests.post(API + path, headers=_h(), data=json.dumps(body or {}))
    if r.status_code >= 400:
        raise RuntimeError(f"{r.status_code} {r.text}")
    return wait_lro(r)


def find_workspace(name):
    for w in get("/workspaces")["value"]:
        if w["displayName"] == name:
            return w
    return None


def ensure_workspace(name, capacity_id, description=""):
    w = find_workspace(name)
    if w:
        return w
    return post("/workspaces", {"displayName": name, "capacityId": capacity_id,
                                "description": description})


def list_items(ws, item_type=None):
    q = f"?type={item_type}" if item_type else ""
    return get(f"/workspaces/{ws}/items{q}")["value"]


def find_item(ws, name, item_type):
    for i in list_items(ws, item_type):
        if i["displayName"] == name:
            return i
    return None


def b64(s):
    if isinstance(s, str):
        s = s.encode("utf-8")
    return base64.b64encode(s).decode()


def ensure_item(ws, name, item_type, parts=None, description="", update=True):
    """Create an item, or update its definition if it already exists."""
    existing = find_item(ws, name, item_type)
    definition = None
    if parts:
        definition = {"parts": [{"path": p, "payload": b64(c), "payloadType": "InlineBase64"}
                                for p, c in parts.items()]}
        if item_type == "Notebook":
            definition["format"] = "ipynb"
    if existing:
        if definition and update:
            post(f"/workspaces/{ws}/items/{existing['id']}/updateDefinition", {"definition": definition})
        return existing
    body = {"displayName": name, "type": item_type, "description": description}
    if definition:
        body["definition"] = definition
    res = post(f"/workspaces/{ws}/items", body)
    return res if res.get("id") else find_item(ws, name, item_type)


def run_job(ws, item_id, job_type, params=None, timeout=3600):
    body = {"executionData": params} if params else {}
    r = requests.post(f"{API}/workspaces/{ws}/items/{item_id}/jobs/instances?jobType={job_type}",
                      headers=_h(), data=json.dumps(body))
    if r.status_code >= 400:
        raise RuntimeError(f"{r.status_code} {r.text}")
    loc = r.headers["Location"]
    start = time.time()
    while time.time() - start < timeout:
        time.sleep(15)
        j = requests.get(loc, headers=_h()).json()
        if j.get("status") in ("Completed", "Failed", "Cancelled", "Deduped"):
            return j
    raise TimeoutError(loc)


# ---------------- OneLake ----------------
def onelake_put(ws_name, lakehouse, rel_path, data: bytes):
    h = {"Authorization": f"Bearer {token('https://storage.azure.com')}"}
    url = f"{ONELAKE}/{ws_name}/{lakehouse}.Lakehouse/Files/{rel_path}"
    r = requests.put(url + "?resource=file", headers=h)
    if r.status_code not in (201, 200):
        raise RuntimeError(f"create {rel_path}: {r.status_code} {r.text}")
    if data:
        r = requests.patch(url + "?action=append&position=0", headers=h, data=data)
        if r.status_code not in (202, 200):
            raise RuntimeError(f"append {rel_path}: {r.status_code} {r.text}")
    r = requests.patch(url + f"?action=flush&position={len(data)}", headers=h)
    if r.status_code not in (200, 201):
        raise RuntimeError(f"flush {rel_path}: {r.status_code} {r.text}")


def onelake_list(ws_name, lakehouse, directory="Files"):
    h = {"Authorization": f"Bearer {token('https://storage.azure.com')}"}
    url = f"{ONELAKE}/{ws_name}?resource=filesystem&recursive=true&directory={lakehouse}.Lakehouse/{directory}"
    r = requests.get(url, headers=h)
    r.raise_for_status()
    return r.json().get("paths", [])
