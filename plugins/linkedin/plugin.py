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


def register(api):
    return [
        {"name": "profile_me", "description": "Your LinkedIn profile (name, email, member id) from the access token.",
         "input_schema": {"type": "object", "properties": {}},
         "handler": lambda ctx, a: profile_me(ctx, a, api)},
        {"name": "post_create", "description": "Publish a post to your LinkedIn profile. Requires approval.",
         "input_schema": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
         "handler": lambda ctx, a: post_create(ctx, a, api), "risk": "send"},
    ]
