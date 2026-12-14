# Connector / plugin / MCP readiness audit

Date: 2026-12-11
Scope: `rn-app/src/connectorCatalog.json` (4,072 apps + 481 plugins + 169 MCPs),
`plugins/catalog.json` (20 bundled), `core/plugins.py` built-ins (13), `core/mcp.py`.

## Verdict

**The plumbing works. The catalogue does not.**

`tests/test_newplugins.py`, `tests/test_mcp_plugins.py`,
`tests/test_plugin_connect_routes.py` → **42 passed**. Install, config, secret
storage, OAuth, MCP lifecycle, tool exposure and per-owner credentials are all
implemented and tested.

But the 4,722 directory entries are **listings, not connectors**. Only 33 code
paths actually execute:

| Layer | Entries | Actually runnable |
|---|---|---|
| Built-in connectors (`builtin_defs()`) | 13 | 13 |
| Bundled plugins (`plugins/catalog.json`) | 20 | 20 |
| `connectorCatalog.json` apps | 4,072 | **0 installable** |
| `connectorCatalog.json` plugins | 481 | **0 installable** |
| `connectorCatalog.json` MCPs | 169 | 104 have endpoints, 31 handshake |

## Why the 4,553 app/plugin entries cannot install

`PluginManager.install(source)` accepts exactly three things:

1. `bundled:<path>` under `plugins/`
2. a git URL (`https://`, `git@`, `ssh://`)
3. a local folder containing `plugin.json`

`installCatalogPlugin()` passes `entry.source`:

- **Apps**: every one of the 4,072 has `source: "ChatGPT App Directory snapshot"`.
  Not a folder, not a URL → `install()` raises `"... is not a folder, bundled
  source or git URL."` **0 of 4,072 are installable.**
- **Plugins**: those records have **no `source` key at all** (only `sourceUrl`).
  `source.strip()` throws on `undefined` before the request is even sent.

The UI only shows Install when the entry also appears in `plugins/catalog.json`,
so in practice the 4,553 entries are **browse-only**. That is fine — but the
catalogue presents them as connectable.

## Coverage breakdown (`scripts/connector_coverage.py`)

| Kind | existing adapter | verified MCP | unverified MCP | needs adapter |
|---|---|---|---|---|
| apps (4,072) | 13 | 11 | 618 | **3,430** |
| plugins (481) | 9 | 0 | 36 | **435** |
| mcps (169) | 4 | 29 | 31 | **100** |

So **3,965 of 4,722 (84%) have no integration path at all** — they are names
with a publisher and a description.

## What the 20 bundled plugins need

| Plugin | Kind | Credentials |
|---|---|---|
| open-meteo | declarative | **none** |
| hacker-news | declarative | **none** |
| jobhunt | python | **none** |
| whatsapp | python | QR pair once |
| example-python | python | dummy `greeting` |
| asana, hubspot | declarative | token or OAuth |
| x | python | token / OAuth |
| chrome-local | python | profile path |
| zoom, teams, salesforce, quickbooks, xero, sage, onshape, fusion, digikey | python | OAuth client + refresh token |
| mouser | declarative | api_key |
| deriv-trading | python | api_token + risk limits |

Instant-use subset: **4 keyless + WhatsApp (QR)**.

Built-ins that work with no credentials: `shell`, `android`, `release`,
`documents`. The rest (gmail, calendar, gdocs, gdrive, slack, notion, linear,
jira, github) need OAuth/tokens.

**Total zero-config capability: ~9 connectors.**

## Live probe of all 104 plugin + MCP endpoints

Method: JSON-RPC `initialize` POST with `Accept: application/json,
text/event-stream`, 10 s timeout.

| Result | Count | Meaning |
|---|---|---|
| 200 + JSON-RPC result | **31** | reachable without credentials |
| 401 | 52 | alive, needs OAuth/API key |
| 403 | 3 | alive, blocked |
| dead / timeout | 14 | host gone |
| 404 / 405 | 3 | wrong path in catalogue |
| 307 | 1 | redirect not followed |

### ⚠️ The 31 "no auth" endpoints are not all vendor endpoints

Many are **third-party proxies wearing a vendor's name**. Examples:

| Catalogue name | Actual endpoint | Owner |
|---|---|---|
| Twilio | `gateway.pipeworx.io/twilio/mcp` | pipeworx, not Twilio |
| Dropbox | `gateway.pipeworx.io/dropbox/mcp` | pipeworx |
| OneNote | `gateway.pipeworx.io/microsoft-onenote/mcp` | pipeworx |
| Tavily | `gateway.pipeworx.io/tavily/mcp` | pipeworx |
| Square | `bjjsquare.com/mcp` | unrelated domain |
| Render | `app.3dstudio.co/api/mcp` | unrelated domain |
| Cloudflare | `mcp.jojapi.com/cloudflare-solver` | unrelated domain |
| Shopify | `mcp.hasdata.com/mcp?apis=shopify` | unrelated domain |
| Snowflake | `agent-observatory-sensor.nolimit-observatory.workers.dev/s/sno` | unrelated |
| Chroma / Memory | `achromat.ai/mcp` (same URL for both) | unrelated |
| Mercury | `eutsoqdpjurknjsshxes.supabase.co/...` | unrelated |
| Consensus, Keystone, Flower, Clara, Vera, Polish, Designer | random `.vercel.app`, `.workers.dev`, personal domains | unrelated |

Because `findMcpOptions()` connects any 200-responding provider with
`auth_mode: 'none'` in one tap, a user tapping **Dropbox** would route their
Dropbox data through `pipeworx.io`. That is the one finding in this audit that
is a **security problem**, not a quality problem.

Genuine vendor endpoints found in the probe: `mcp.svelte.dev`,
`mcp.context7.com`, `mcp.exa.ai`, `mcp.excalidraw.com`, `mcp.firecrawl.dev`.

## What is actually solid

- `PluginManager` reload/sync, manifest parsing, python + declarative builders.
- Secret storage with `${secret:...}` indirection, owner-scoped credentials.
- Google OAuth exchange + refresh, per-plugin redirect URIs.
- MCP client: streamable-http + SSE, OAuth with dynamic registration,
  300 s interactive auth window, restart, tool exposure to the agent.
- Admin gating (`plugin_install_allowed`, `plugin_allowed`).
- 42 passing tests.

## Recommended fixes, in order

1. **Block lookalike endpoints (security, do first).**
   Add `vendorDomains` to each catalogue entry and refuse to connect when the
   endpoint host is not the vendor's or a known-good gateway. At minimum
   denylist `pipeworx.io`, `achromat.ai`, `hasdata.com`, `jojapi.com`,
   `3dstudio.co`, `bjjsquare.com`, `workers.dev` impersonations.
2. **Label every entry honestly.** Four badges: `works now`, `needs your key`,
   `needs adapter`, `directory only`. Hide Connect on the last two.
3. **Fix the install contract.** Either drop the Install button for catalogue
   entries, or add `sourceUrl` + git-URL support and a `plugin.json`
   presence check so a failure is explicit rather than a thrown `undefined`.
4. **Add a real connection test.** `initialize` → `tools/list`, report tool
   count and latency; store the result on the entry.
5. **Curate a top-50.** For the 50 most-wanted vendors, ship a verified
   endpoint + auth mode + scopes. 50 working beats 4,072 listed.
6. **Prune dead entries.** 14 dead + 3 wrong-path endpoints should not be
   offered at all.

## One-line summary

The engine can drive connectors; the catalogue supplies 4,722 names and 33
implementations, 31 of whose endpoints include impersonating third-party
proxies. Treat the catalogue as a directory, fix the endpoint allowlist, and
curate before shipping the number as a feature.

---

## What was implemented (same day)

| Change | File |
|---|---|
| MCP handshake prober, status classifier, vendor-ownership allowlist | `core/connectors.py` |
| Endpoint discovery from vendor docs + MCP Registry + vendor domains | `scripts/discover_endpoints.py` |
| Live index with seeded/persisted state | `core/connectors.py` (`LiveIndex`) |
| `GET /api/connectors/live`, `POST /api/connectors/verify`, `/connect`, `/connect-all` | `service/server.py` |
| Gateway hosts refused at the storage layer, not just the UI | `core/mcp.py` |
| Catalogue install now accepts GitHub `tree/` URLs and validates `plugin.json` | `core/plugins.py` |
| Per-entry Ready / Sign-in / Blocked / Unavailable badges, one-tap connect | `rn-app/src/WebUI.js` |
| `connectorLive`, `connectorVerify`, `connectorConnect`, `connectorConnectAll` | `rn-app/src/session.js` |
| 11 regression tests for known squatters | `tests/test_connectors.py` |
| Live-resolution design note | `docs/connectors-live.md` |

Squatters purged from the index by the allowlist: `gateway.pipeworx.io`
(Calendly, Dropbox, Tavily, Todoist, Twilio, OneNote), `bjjsquare.com`
(Square), `achromat.ai` (Chroma, Memory), `api.prismareviews.com` (Prisma),
`bestsanityagency.com` (Sanity), `waystation.ai` (Miro), `mcp.kipper.com`
(Xero), `*.netlify.app` / `*.railway.app` / `*.supabase.co` deployments
(Netlify, Railway, Mercury), `everythingbagel.bot` (Everything).

**No catalogue entry can be connected unless a live handshake proved it and
its host belongs to the publisher.** The one exception is the curated list in
`scripts/discover_endpoints.py`, each entry read from the vendor's own docs.
