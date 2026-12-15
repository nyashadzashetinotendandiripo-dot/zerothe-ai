"""Microsoft Power BI plugin (read-only).

Service-principal auth (client credentials) against the Power BI REST API:
list workspaces, datasets and reports, and run read-only DAX queries.
No write tools exist in this connector by design.
"""
from __future__ import annotations

import time
import urllib.parse

API = "https://api.powerbi.com/v1.0/myorg"
_cache: dict = {}


def _token(api) -> str:
    tenant = (api.config("tenant_id") or "").strip()
    cid = (api.config("client_id") or "").strip()
    csec = (api.config("client_secret") or "").strip()
    if not (tenant and cid and csec):
        raise RuntimeError("Power BI is not configured: paste Tenant ID, Client ID and Client secret in Plugins.")
    hit = _cache.get(cid)
    if hit and hit[1] > time.time() + 60:
        return hit[0]
    body = urllib.parse.urlencode({
        "grant_type": "client_credentials",
        "client_id": cid,
        "client_secret": csec,
        "scope": "https://analysis.windows.net/powerbi/api/.default",
    }).encode()
    import httpx
    resp = httpx.post(f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token",
                      data=body, headers={"Content-Type": "application/x-www-form-urlencoded"}, timeout=30)
    if resp.status_code != 200:
        raise RuntimeError(f"Power BI sign-in failed (HTTP {resp.status_code}). Check tenant/client/secret and service-principal access.")
    data = resp.json()
    token = data.get("access_token") or ""
    _cache[cid] = (token, time.time() + int(data.get("expires_in") or 3600))
    return token


def _headers(api) -> dict:
    return {"Authorization": f"Bearer {_token(api)}", "Accept": "application/json"}


def workspaces_list(ctx, args, api):
    data = api.http(ctx, "GET", f"{API}/groups", headers=_headers(api))
    return {"workspaces": [{"id": g.get("id"), "name": g.get("name"), "type": g.get("type")}
                            for g in (data or {}).get("value") or []]}


def datasets_list(ctx, args, api):
    gid = str(args.get("workspace_id") or "").strip()
    url = f"{API}/groups/{gid}/datasets" if gid else f"{API}/datasets"
    data = api.http(ctx, "GET", url, headers=_headers(api))
    return {"datasets": [{"id": d.get("id"), "name": d.get("name")} for d in (data or {}).get("value") or []]}


def reports_list(ctx, args, api):
    gid = str(args.get("workspace_id") or "").strip()
    url = f"{API}/groups/{gid}/reports" if gid else f"{API}/reports"
    data = api.http(ctx, "GET", url, headers=_headers(api))
    return {"reports": [{"id": r.get("id"), "name": r.get("name"), "embedUrl": r.get("embedUrl"),
                         "datasetId": r.get("datasetId")} for r in (data or {}).get("value") or []]}


def dataset_execute_query(ctx, args, api):
    did = str(args.get("dataset_id") or "").strip()
    gid = str(args.get("workspace_id") or "").strip()
    dax = str(args.get("dax") or "").strip()
    if not did or not dax:
        raise RuntimeError("dataset_id and a DAX query are required.")
    if len(dax) > 8000:
        raise RuntimeError("DAX query too long (max 8000 characters).")
    upper = dax.upper()
    for verb in ("DELETE", "INSERT", "UPDATE", "CREATE", "DROP", "ALTER"):
        if verb in upper:
            raise RuntimeError("Only read-only DAX queries (EVALUATE) are allowed in this connector.")
    url = f"{API}/groups/{gid}/datasets/{did}/ExecuteQueries" if gid else f"{API}/datasets/{did}/ExecuteQueries"
    body = {"queries": [{"query": dax}], "serializerSettings": {"includeNullValues": True}}
    data = api.http(ctx, "POST", url, headers=_headers(api), json_body=body)
    tables = (data or {}).get("results") or []
    out = []
    for t in tables[:5]:
        rows = (t or {}).get("tables") or []
        for tb in rows[:5]:
            out.append({"name": tb.get("name"), "rows": (tb.get("rows") or [])[:200]})
    return {"results": out}


def report_export_image(ctx, args, api):
    rid = str(args.get("report_id") or "").strip()
    gid = str(args.get("workspace_id") or "").strip()
    if not rid:
        raise RuntimeError("report_id is required.")
    base = f"{API}/groups/{gid}/reports/{rid}" if gid else f"{API}/reports/{rid}"
    body = {"format": "PNG", "powerBIReportConfiguration": {"pages": [], "visualContainer": {}}}
    started = api.http(ctx, "POST", f"{base}/ExportToFile", headers=_headers(api), json_body=body)
    export_id = (started or {}).get("id") or ""
    if not export_id:
        raise RuntimeError("Power BI did not return an export id.")
    import httpx
    import time as _time
    from pathlib import Path as _P
    status = (started or {}).get("status") or ""
    for _ in range(12):
        if str(status).lower() in ("succeeded", "completed", "success"):
            break
        _time.sleep(5)
        poll = api.http(ctx, "GET", f"{base}/ExportToFile({export_id})", headers=_headers(api))
        status = (poll or {}).get("status") or ""
        if str(status).lower() in ("failed", "error"):
            raise RuntimeError(f"Power BI export failed: {status}")
    if str(status).lower() not in ("succeeded", "completed", "success", ""):
        return {"export_id": export_id, "status": status, "note": "Export still running; check again later."}
    resp = httpx.get(f"{base}/ExportToFile({export_id})/file", headers=_headers(api), timeout=120)
    if resp.status_code != 200:
        raise RuntimeError(f"Power BI export download failed (HTTP {resp.status_code}). Export requires Premium capacity for PNG in many tenants.")
    bot_id = str(getattr(ctx.bot, "get", lambda k, d="": d)("id") or "bot") if isinstance(getattr(ctx, "bot", None), dict) else "bot"
    try:
        ws = ctx.engine.computer.workspace
    except Exception:
        ws = _P(".")
    out_dir = _P(ws) / "files" / bot_id
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"powerbi-report-{rid[:12]}.png"
    target.write_bytes(resp.content)
    return {"export_id": export_id, "status": status, "file": str(target), "bytes": len(resp.content)}


def register(api):
    return [
        {"name": "workspaces_list", "description": "List Power BI workspaces the service principal can access.",
         "input_schema": {"type": "object", "properties": {}},
         "handler": lambda ctx, a: workspaces_list(ctx, a, api)},
        {"name": "datasets_list", "description": "List datasets, optionally in one workspace.",
         "input_schema": {"type": "object", "properties": {"workspace_id": {"type": "string"}}},
         "handler": lambda ctx, a: datasets_list(ctx, a, api)},
        {"name": "reports_list", "description": "List reports with embed URLs, optionally in one workspace.",
         "input_schema": {"type": "object", "properties": {"workspace_id": {"type": "string"}}},
         "handler": lambda ctx, a: reports_list(ctx, a, api)},
        {"name": "dataset_execute_query", "description": "Run a read-only DAX EVALUATE query against a dataset. Write verbs are rejected.",
         "input_schema": {"type": "object", "properties": {"dataset_id": {"type": "string"}, "workspace_id": {"type": "string"}, "dax": {"type": "string"}}, "required": ["dataset_id", "dax"]},
         "handler": lambda ctx, a: dataset_execute_query(ctx, a, api)},
        {"name": "report_export_image", "description": "Export a report as PNG (waits for the export, then saves the image file into the workspace). Requires Premium capacity in many tenants.",
         "input_schema": {"type": "object", "properties": {"report_id": {"type": "string"}, "workspace_id": {"type": "string"}}, "required": ["report_id"]},
         "handler": lambda ctx, a: report_export_image(ctx, a, api), "risk": "write"},
    ]
