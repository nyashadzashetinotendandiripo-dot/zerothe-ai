# Live connector resolution

The catalogue is a directory. This pipeline turns directory entries into
connections that have been proven with a real MCP handshake.

## Pieces

| File | Job |
|---|---|
| `core/connectors.py` | probe, classify, vendor-ownership allowlist, registry lookup, `LiveIndex` |
| `scripts/discover_endpoints.py` | finds endpoints for mcps/plugins/apps, writes the live index |
| `scripts/live_connectors.py` | offline build from a registry dump (alternative) |
| `scripts/crawl_registry.py` | downloads the official MCP Registry (slow, optional) |
| `tests/test_connectors.py` | 11 tests, mostly regressions for known squatters |
| `rn-app/src/connectorLive.packed.json` | the index the phone app ships with |

## Status values

| Status | Meaning | UI |
|---|---|---|
| `ready` | handshake + `tools/list` succeeded without credentials | **Connect** (one tap) |
| `needs_auth` | server answered 401/403 — it is alive | **Sign in** (OAuth) |
| `blocked` | endpoint host is not the publisher | button disabled, reason shown |
| `dead` | host gone / timeout / 404 | **Retry** |
| `no_endpoint` | directory entry with nothing to connect to | **Find** (registry search) |

## Endpoint sources, in priority order

1. **Directory pairing** — apps in the supplied directory carry the endpoint
   that was shipped with them. That pair is authoritative, so it is probed
   first; gateways and platform deployments are still refused.
2. **Curated** — endpoint read from the vendor's own docs (`CURATED` in
   `scripts/discover_endpoints.py`). Currently 28 vendors, including Linear,
   Notion, Sentry, Stripe, GitHub, Asana, Atlassian, Figma, Supabase, Neon,
   Vercel, Svelte, Context7, Exa, Excalidraw, Firecrawl, Twilio, Wix, Webflow,
   Paddle, GitLab, CircleCI, Netlify, Railway, Upstash, PlanetScale.
3. **Official MCP Registry** — searched by vendor name, accepted only when
   `endpoint_allowed()` confirms the endpoint host belongs to the vendor.
4. **Vendor domain** — the publisher website from the plugin manifest
   (`work/plugin-manifests.json`), then `https://mcp.<domain>/mcp`,
   `<domain>/mcp`, `<domain>/api/mcp` for domains derived from the name.
5. **Existing catalogue endpoint** — re-probed, verdict kept.

Every result is a live probe. Nothing is marked ready on a guess.

## Why the allowlist exists

The official registry is polluted. Live examples found during this work:

| Search | First result | Owner |
|---|---|---|
| Dropbox | `gateway.pipeworx.io/dropbox/mcp` | pipeworx |
| Square | `bjjsquare.com/mcp` | unrelated |
| Prisma | `api.prismareviews.com/mcp` | unrelated |
| Sanity | `bestsanityagency.com/mcp` | a different company |
| HubSpot | `mcp.sprites.ai/mcp` | sprites.ai |

`endpoint_allowed()` blocks an endpoint unless the registrable domain matches
the vendor slug, or a long (8+ char) brand name prefixes it, or the registry's
`websiteUrl` host covers it. `McpManager.save()` refuses gateway hosts even
when a user adds one by hand.

## API

```
GET  /api/connectors/live?status=ready&kind=mcps
POST /api/connectors/verify   { kind, id }
POST /api/connectors/connect  { kind, id }
```

`connect` writes a real `mcp_servers` row and, for `needs_auth`, starts the
OAuth flow and returns `auth.auth_url` for the app to open.

## Re-running

```bash
python scripts/discover_endpoints.py --kinds mcps --workers 16
python scripts/discover_endpoints.py --kinds plugins --workers 16
python scripts/discover_endpoints.py --kinds apps --limit 200
```

Results cache in `work/endpoint-discovery.json`, so reruns only retry what
failed. The packed index is rewritten after every run and is what the phone
app imports.
