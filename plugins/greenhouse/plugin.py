"""Greenhouse plugin: public board jobs + Harvest candidates (with API key)."""
from __future__ import annotations

import base64


def _board(api) -> str:
    token = (api.config("board_token") or "").strip()
    if not token:
        raise RuntimeError("Greenhouse board token missing. Paste it in Plugins (slug from your jobs page URL).")
    return token


def _harvest_headers(api) -> dict:
    key = (api.config("api_key") or "").strip()
    if not key:
        raise RuntimeError("Harvest API key missing. Add it in Plugins to list candidates (jobs work without it).")
    basic = base64.b64encode(f"{key}:".encode()).decode()
    return {"Authorization": f"Basic {basic}", "Accept": "application/json"}


def jobs_list(ctx, args, api):
    data = api.http(ctx, "GET", f"https://boards-api.greenhouse.io/v1/boards/{_board(api)}/jobs?content=false",
                    headers={"Accept": "application/json"})
    return {"jobs": [{"id": j.get("id"), "title": j.get("title"), "location": (j.get("location") or {}).get("name"),
                      "url": j.get("absolute_url"), "updated_at": j.get("updated_at")} for j in (data or {}).get("jobs") or []]}


def candidates_list(ctx, args, api):
    job_id = str(args.get("job_id") or "").strip()
    per_page = max(1, min(100, int(args.get("per_page") or 25)))
    url = "https://harvest.greenhouse.io/v1/candidates"
    params = {"per_page": per_page}
    if job_id:
        url = f"https://harvest.greenhouse.io/v1/jobs/{job_id}/candidates"
    data = api.http(ctx, "GET", url, headers=_harvest_headers(api), params=params)
    return {"candidates": [{"id": c.get("id"), "name": c.get("first_name"), "last_name": c.get("last_name"),
                             "title": c.get("title"), "company": c.get("company"),
                             "emails": [e.get("value") for e in (c.get("email_addresses") or [])]} for c in (data or {}).get("candidates") or []]}


def register(api):
    return [
        {"name": "jobs_list", "description": "List public Greenhouse jobs for the configured board.",
         "input_schema": {"type": "object", "properties": {}},
         "handler": lambda ctx, a: jobs_list(ctx, a, api)},
        {"name": "candidates_list", "description": "List Greenhouse candidates (Harvest API key required), optionally for one job.",
         "input_schema": {"type": "object", "properties": {"job_id": {"type": "string"}, "per_page": {"type": "integer"}}},
         "handler": lambda ctx, a: candidates_list(ctx, a, api)},
    ]
