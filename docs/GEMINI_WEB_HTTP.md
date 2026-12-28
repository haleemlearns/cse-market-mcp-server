# Gemini Web/App Direct Connection (HTTP Mode)

## Why Claude worked but Gemini needs more

The original server speaks **stdio**: Claude Desktop / Cursor / Gemini
*CLI* spawn it as a local subprocess (`command + args` in their config).

**Gemini web/mobile app cannot do that.** Google's cloud servers ask for
an **MCP server URL** (`https://your-host/mcp`) and an OAuth sign-in flow.
That is the dialog you see:

```
Connect to an MCP server
  MCP server URL     https://your-app-link.com/mcp
  Client ID          OAuth client ID        <- Additional settings
  Client secret      OAuth client secret
```

## What was added (HTTP + OAuth transport)

`src/cse_mcp/server.py --transport http` now also runs a Streamable
HTTP server (`src/cse_mcp/http_server.py`) with:

| Endpoint | Purpose |
|---|---|
| `POST/GET/DELETE /mcp` | MCP tools (Bearer token required) |
| `GET /.well-known/oauth-authorization-server` | OAuth discovery (incl. `registration_endpoint`) |
| `GET /.well-known/oauth-protected-resource` | Resource metadata for Gemini |
| `POST /register` | Dynamic Client Registration (Gemini auto-registers itself) |
| `GET /authorize` | Single-user auto-approve → redirect with code |
| `POST /token` | authorization_code + PKCE, refresh_token grants |
| `POST /revoke` | Token revocation |
| `GET /health` | `{"status":"ok","tools":12}` |

**In the Gemini dialog: leave Client ID / Client secret EMPTY by default.**
Gemini will dynamically register (DCR) and get its own client. Only if
Gemini ever asks for manual credentials, use the values printed in the
server startup log (or set `CSE_MCP_OAUTH_CLIENT_ID` /
`CSE_MCP_OAUTH_CLIENT_SECRET` yourself before starting — see below).

Verified locally (offline mocks + real local HTTP):
DCR flow ✅ · manual pre-registered-client flow ✅ · MCP
initialize + tools/list (12 tools) over HTTP ✅ · unauthenticated → 401 ✅

---

## Option A — PC + Tunnel (try it today, PC must stay ON)

Prereqs: Python 3.10+, project installed (`pip install -r requirements.txt`),
and [Cloudflare Tunnel](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/)
(`cloudflared`) or ngrok.

**1. Start the tunnel first** (Terminal 1) to get your public URL:
```bash
cloudflared tunnel --url http://localhost:8000
# copy the https://something.trycloudflare.com URL it prints
```

**2. Start the MCP server with that exact public URL:**
```bash
# macOS/Linux          | Windows PowerShell              | Windows cmd
export CSE_MCP_PUBLIC_URL=https://YOUR-URL.trycloudflare.com
python src/cse_mcp/server.py --transport http
```
```powershell
$env:CSE_MCP_PUBLIC_URL="https://YOUR-URL.trycloudflare.com"
python src/cse_mcp/server.py --transport http
```

> ⚠️ `CSE_MCP_PUBLIC_URL` **must exactly match** the public origin,
> or OAuth discovery/redirects will fail. Restarting the server
> invalidates tokens (in-memory) → re-link in Gemini.

**3. Sanity-check:** open `https://YOUR-URL.trycloudflare.com/health`
in a browser → `{"status":"ok",...}`.

**4. Connect in Gemini (on a computer):**
gemini.google.com → **Settings → Connected Apps** (or Personal
Intelligence → Connected Apps) → **Custom apps → Add a custom app** →
paste `https://YOUR-URL.trycloudflare.com/mcp` → **Next** →
leave Client ID/Secret **blank** → follow the sign-in/consent screens.

**5. Use it:** in a normal Gemini chat (not Temporary Chat), type `@`,
select your CSE custom app, then e.g.:
```
@CSE Market — is the market open? Show LOLC.N0000 price and RSI, and tell me the data source.
```

### Eligibility (Google-side, not code)
Custom Apps currently require: **18+, US, personal Google account,
English, Keep Activity/History ON** (official help page). Visibility
varies by account — if you don't see *Connected Apps → Custom apps*,
check Personal Intelligence, or the feature isn't rolled out to your
account yet. Nothing on the server side can enable it.

## Option B — Botkeep / 24×7 Hosting (later, PC can stay OFF)

Your Botkeep "Christmas Free" slot (1 vCore / 1.5 GB RAM / 1 GB storage)
is plenty for this lightweight Python server (~100–250 MB RAM).
On the panel:

- **Startup command:** `python src/cse_mcp/server.py --transport http`
- **Env vars:** `CSE_MCP_PUBLIC_URL=https://<your panel domain/allocation URL>`,
  `CSE_MCP_OAUTH_CLIENT_ID=...` + `CSE_MCP_OAUTH_CLIENT_SECRET=...`
  (set stable values you choose — then paste the same into Gemini's
  fields *only if* Gemini asks), `TV_MIN_GAP_SEC=1.0`
- The panel injects `PORT`; our code binds `0.0.0.0:$PORT` automatically.
- Keep ONE slot (resources are shared across slots, not multiplied).
- Free promo ends 25 Mar 2027 — after that, Free quotas apply and
  over-quota servers stop (files are kept per the billing page).

## Option C — No-auth local testing ONLY

```bash
CSE_MCP_AUTH=none python src/cse_mcp/server.py --transport http --port 8000
```
No OAuth — anyone who can reach the URL can call read-only tools.
Useful for `curl`/MCP-Inspector on localhost. **Never expose publicly.**

## Troubleshooting (Gemini says "can't connect")

| Symptom | Fix |
|---|---|
| Connection failed immediately | Tunnel/panel server stopped, or URL wrong. Check `/health` first. |
| OAuth / redirect error | `CSE_MCP_PUBLIC_URL` ≠ actual public origin (scheme/host/port). Restart server with correct value. |
| Worked, suddenly asks re-link | Server restarted → in-memory tokens gone. Re-link in Gemini. Set stable OAuth client env vars on host to reduce friction. |
| No "Custom apps" option in Gemini | Account/region/age/language/History eligibility (see above) — server-side cannot fix. |
| Tools list empty | Chat must not be Temporary Chat; type `@` and select the app explicitly. |
| Market tools error `Cannot connect to cse.lk` | Hosting network cannot reach cse.lk — check from the host (`curl https://www.cse.lk`); indicator tools will fall back to local calculation where possible. |

---
*Educational tool only — not financial advice.*
