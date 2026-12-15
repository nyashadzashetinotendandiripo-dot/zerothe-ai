"""Facebook Page plugin (Graph API): page posts, comments, publish, reply."""
from __future__ import annotations

API = "https://graph.facebook.com/v21.0"


def _page(api) -> tuple[str, str]:
    pid = (api.config("page_id") or "").strip()
    token = (api.config("page_access_token") or "").strip()
    if not pid or not token:
        raise RuntimeError("Facebook Page is not configured: paste Page ID + Page Access Token in Plugins.")
    return pid, token


def page_posts(ctx, args, api):
    pid, token = _page(api)
    limit = max(1, min(50, int(args.get("limit") or 10)))
    data = api.http(ctx, "GET", f"{API}/{pid}/posts",
                    params={"access_token": token, "fields": "id,message,created_time,comments.summary(true)",
                            "limit": limit})
    return {"posts": [{"id": p.get("id"), "message": str(p.get("message") or "")[:500],
                       "created_time": p.get("created_time"),
                       "comments": ((p.get("comments") or {}).get("summary") or {}).get("total_count")}
                      for p in (data or {}).get("data") or []]}


def post_comments(ctx, args, api):
    post_id = str(args.get("post_id") or "").strip()
    if not post_id:
        raise RuntimeError("post_id is required (see page_posts).")
    _, token = _page(api)
    data = api.http(ctx, "GET", f"{API}/{post_id}/comments",
                    params={"access_token": token, "fields": "id,message,from,created_time", "limit": 50, "order": "reverse_chronological"})
    return {"comments": [{"id": c.get("id"), "from": (c.get("from") or {}).get("name"),
                           "message": str(c.get("message") or "")[:800], "created_time": c.get("created_time")}
                          for c in (data or {}).get("data") or []]}


def post_create(ctx, args, api):
    pid, token = _page(api)
    message = str(args.get("text") or args.get("message") or "").strip()
    if not message:
        raise RuntimeError("Empty post text.")
    body = {"message": message[:10000], "access_token": token}
    if args.get("link"):
        body["link"] = str(args["link"])[:2000]
    data = api.http(ctx, "POST", f"{API}/{pid}/feed", json_body=body)
    return {"post_id": (data or {}).get("id")}


def comment_reply(ctx, args, api):
    cid = str(args.get("comment_id") or "").strip()
    message = str(args.get("text") or args.get("message") or "").strip()
    if not cid or not message:
        raise RuntimeError("comment_id and text are required.")
    _, token = _page(api)
    data = api.http(ctx, "POST", f"{API}/{cid}/comments",
                    json_body={"message": message[:10000], "access_token": token})
    return {"comment_id": (data or {}).get("id")}


def register(api):
    return [
        {"name": "page_posts", "description": "List recent posts on the configured Facebook Page.",
         "input_schema": {"type": "object", "properties": {"limit": {"type": "integer"}}},
         "handler": lambda ctx, a: page_posts(ctx, a, api)},
        {"name": "post_comments", "description": "List comments on one Page post.",
         "input_schema": {"type": "object", "properties": {"post_id": {"type": "string"}}, "required": ["post_id"]},
         "handler": lambda ctx, a: post_comments(ctx, a, api)},
        {"name": "post_create", "description": "Publish a post to the Facebook Page. Requires approval.",
         "input_schema": {"type": "object", "properties": {"text": {"type": "string"}, "link": {"type": "string"}}, "required": ["text"]},
         "handler": lambda ctx, a: post_create(ctx, a, api), "risk": "send"},
        {"name": "comment_reply", "description": "Reply to a comment on the Page. Requires approval.",
         "input_schema": {"type": "object", "properties": {"comment_id": {"type": "string"}, "text": {"type": "string"}}, "required": ["comment_id", "text"]},
         "handler": lambda ctx, a: comment_reply(ctx, a, api), "risk": "send"},
    ]
