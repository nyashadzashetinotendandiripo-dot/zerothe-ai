"""LinkedIn plugin: personal profile + posting via user access token.

Uses LinkedIn's v2 APIs with a user OAuth token (openid/profile/w_member_social):
  GET  /v2/userinfo                       -> profile (sub = member id)
  POST /v2/ugcPosts                       -> personal post
Company-page posting needs the Marketing Developer Platform approval and is
intentionally not offered here. For anything beyond posting (jobs, search,
messaging), use the Bot browser on linkedin.com with takeover sign-in.
"""
from __future__ import annotations

API = "https://api.linkedin.com/v2"


def _headers(api) -> dict:
    token = (api.config("access_token") or "").strip()
    if not token:
        raise RuntimeError("LinkedIn is not configured: paste a user access token in Plugins (see help).")
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


def _member_id(ctx, api) -> str:
    configured = (api.config("member_id") or "").strip()
    if configured:
        return configured
    me = profile_me(ctx, {}, api)
    mid = str(me.get("sub") or "")
    if not mid:
        raise RuntimeError("Could not determine your LinkedIn member ID from the token (userinfo). Paste it in Plugins.")
    return mid


def profile_me(ctx, args, api):
    data = api.http(ctx, "GET", f"{API}/userinfo", headers=_headers(api))
    d = data or {}
    return {"sub": d.get("sub"), "name": d.get("name"), "given_name": d.get("given_name"),
            "family_name": d.get("family_name"), "email": d.get("email"), "picture": d.get("picture")}


def post_create(ctx, args, api):
    text = str(args.get("text") or "").strip()
    if not text:
        raise RuntimeError("Empty post.")
    member = _member_id(ctx, api)
    body = {
        "author": f"urn:li:person:{member}",
        "lifecycleState": "PUBLISHED",
        "specificContent": {
            "com.linkedin.ugc.ShareContent": {
                "shareCommentary": {"text": text[:3000]},
                "shareMediaCategory": "NONE",
            }
        },
        "visibility": {"com.linkedin.ugc.MemberNetworkVisibility": "PUBLIC"},
    }
    data = api.http(ctx, "POST", f"{API}/ugcPosts", headers=_headers(api), json_body=body)
    d = data or {}
    return {"id": d.get("id"), "status": d.get("status")}


def my_posts(ctx, args, api):
    member = _member_id(ctx, api)
    data = api.http(ctx, "GET", f"{API}/ugcPosts",
                    headers=_headers(api), params={"q": "authors", "authors": f"urn:li:person:{member}", "count": min(20, int(args.get("count") or 10))})
    out = []
    for el in (data or {}).get("elements") or []:
        sc = ((el.get("specificContent") or {}).get("com.linkedin.ugc.ShareContent") or {})
        commentary = ((sc.get("shareCommentary") or {}).get("text") or "")
        out.append({"id": el.get("id"), "text": str(commentary)[:500], "created": el.get("created") or el.get("firstPublishedAt")})
    return {"posts": out}


def react_post(ctx, args, api):
    root = str(args.get("post_urn") or args.get("urn") or "").strip()
    if not root.startswith("urn:li:"):
        raise RuntimeError("post_urn must be a LinkedIn URN like urn:li:share:123... (from my_posts or the post URL id).")
    member = _member_id(ctx, api)
    reaction = str(args.get("reaction") or "LIKE").upper()
    if reaction not in ("LIKE", "APPRECIATION", "CELEBRATE", "SUPPORT", "LOVE", "INSIGHTFUL", "FUNNY"):
        reaction = "LIKE"
    body = {"root": root, "reactionType": reaction, "actor": f"urn:li:person:{member}"}
    data = api.http(ctx, "POST", f"{API}/reactions", headers=_headers(api), json_body=body)
    return {"status": (data or {}).get("status"), "reaction": reaction}


def register(api):
    return [
        {"name": "profile_me", "description": "Your LinkedIn profile (name, email, member id) from the access token.",
         "input_schema": {"type": "object", "properties": {}},
         "handler": lambda ctx, a: profile_me(ctx, a, api)},
        {"name": "post_create", "description": "Publish a post to your LinkedIn profile. Requires approval.",
         "input_schema": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
         "handler": lambda ctx, a: post_create(ctx, a, api), "risk": "send"},
        {"name": "my_posts", "description": "List your recent LinkedIn posts (text + ids).",
         "input_schema": {"type": "object", "properties": {"count": {"type": "integer"}}},
         "handler": lambda ctx, a: my_posts(ctx, a, api)},
        {"name": "react_post", "description": "React to a LinkedIn post by URN. Approval-gated.",
         "input_schema": {"type": "object", "properties": {"post_urn": {"type": "string"}, "reaction": {"type": "string"}}, "required": ["post_urn"]},
         "handler": lambda ctx, a: react_post(ctx, a, api), "risk": "write"},
    ]
