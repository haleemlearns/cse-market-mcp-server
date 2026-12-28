# PC → Gemini Web Direct Connection — Complete Zero-to-Finish Guide

**Final result:** PC browser-la gemini.google.com open panni, `@CSE Market`
select panni *"LOLC price?"* nu ketta, Gemini namma MCP server tools-a
use panni live CSE data answer pannum. Gemini CLI **thevai illa**.

**Time:** 30–45 mins first time · **Need:** Windows PC (Mac/Linux variants
kuripukal-um irukku), internet, Gemini Pro personal account

> ⚠️ **Safety:** API keys / OAuth client secrets-a screenshot-la share
> pannadheenga. Idhu educational tool — financial advice illa.

```
Your PC (server) ──cloudflared tunnel──► https://xxx.trycloudflare.com/mcp
                                              ▲
Gemini cloud ───────────────────────────────┘ (HTTPS + OAuth)
```

---

## Phase 0 — Gemini-la Option Irukka nu Check (2 mins)

1. PC browser-la **gemini.google.com** → unga personal Google account login
2. **Settings → Connected Apps** (illa Personal Intelligence → Connected Apps)
3. **Custom apps → Add a custom app** option theriyudha paarunga

Therinja ✅ continue pannunga. Theriyala na: account-ku Keep Activity
(History) ON pannunga, English select pannunga, reload pannunga.
Innum theriyala na andha account-la feature innum varala — server side-la
onnum panna mudiyadhu, Gemini CLI / Claude Desktop dhaan use pannalam.

---

## Phase 1 — Python Install Pannunga

1. **python.org/downloads** → **Python 3.12.x Windows installer (64-bit)** download
2. Installer-la first screen-laye keezha irukura **"Add python.exe to PATH"** tick panni, **Install Now**
3. Mudinja apram **new terminal** (Start menu → Windows Terminal / PowerShell) open panni:

```powershell
py --version
python --version
```
`Python 3.12.x` vandha ✅

> Mac/Linux: `python3 --version` (3.11+) — system-la irundha skip pannunga.

---

## Phase 2 — Git Install Pannunga

1. **git-scm.com** → Download for Windows → installer default settings-la install
2. New terminal-la:
```powershell
git --version
```
Version vandha ✅ (already irundha skip)

---

## Phase 3 — Cloudflare Tunnel Install Pannunga

PowerShell-la:
```powershell
winget install -e --id Cloudflare.cloudflared
```
> winget illana, Cloudflare docs-la irundhu `.msi` download panni install pannunga.

Verify (new terminal):
```powershell
cloudflared --version
```
Version vandha ✅

---

## Phase 4 — Project Clone + Install

**Windows PowerShell:**
```powershell
cd $HOME
git clone -b arena/91d8758f-cse-market-mcp-server https://github.com/haleemlearns/cse-market-mcp-server.git
cd cse-market-mcp-server
py -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

> ⚠️ `(venv)` nu prompt munnadi varanum. Activate.ps1 block aana:
> `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` apram marupadiyum activate.

**Mac/Linux:**
```bash
cd ~
git clone -b arena/91d8758f-cse-market-mcp-server https://github.com/haleemlearns/cse-market-mcp-server.git
cd cse-market-mcp-server
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

**Optional verify (50 tests, 1 min):**
```bash
pip install pytest
python -m pytest tests/ -q
# Expected: 50 passed ✅
```

---

## Phase 5 — STEP A: Tunnel Start Pannunga (Terminal 1)

Oru terminal window open panni (idha **close pannaadheenga**):
```powershell
cloudflared tunnel --url http://localhost:8000
```
Output-la indha maadhiri oru URL varum — **copy pannunga**:
```
https://happy-sunny-123.trycloudflare.com
```
> Quick tunnel URL ovvoru start-kum maarum. Adhu normal — daily use-ku
> Botkeep/permanent hosting dhaan solution (guide last-la).

---

## Phase 6 — STEP B: MCP Server Start Pannunga (Terminal 2)

**Pudhu terminal** open pannunga (Terminal 1 tunnel-ku). Windows PowerShell:
```powershell
cd $HOME\cse-market-mcp-server
.\venv\Scripts\Activate.ps1
$env:CSE_MCP_PUBLIC_URL="https://PASTE-TUNNEL-URL-HERE"
python src\cse_mcp\server.py --transport http
```
Mac/Linux:
```bash
cd ~/cse-market-mcp-server
source venv/bin/activate
export CSE_MCP_PUBLIC_URL="https://PASTE-TUNNEL-URL-HERE"
python src/cse_mcp/server.py --transport http
```

**Startup log-la Client ID/Secret print aagum** — adha yaarukittayum
share pannadheenga (Gemini dialog-la manual-a ketta mattum adha use pannalam).

> 🔑 `CSE_MCP_PUBLIC_URL` **exact-a tunnel URL**-a irukanum (trailing slash venaam).

---

## Phase 7 — Health Check (1 min)

Browser-la open pannunga:
```
https://PASTE-TUNNEL-URL-HERE/health
```
**Expected:** `{"status":"ok","service":"cse-market-mcp","transport":"streamable-http","tools":13}` ✅

Varalana: Terminal 1 (tunnel) + Terminal 2 (server) **rendume running-a** nu paarunga.

---

## Phase 8 — Gemini-la Connect Pannunga 🎉

1. **gemini.google.com** (PC) → Settings → **Connected Apps** → **Custom apps → Add a custom app**
2. Dialog-la:
   - **MCP server URL:** `https://PASTE-TUNNEL-URL-HERE/mcp`
   - **Client ID / Client secret:** **BLANK** (Gemini auto-register pannum — idhu dhaan primary flow)
3. **Next** → consent/sign-in screens-la approve pannunga
4. Connected aana, pudhu chat open pannunga (**Temporary Chat illa!**)

---

## Phase 9 — First Test Chat 💬

Chat box-la `@` type panni **CSE app-a select** pannunga, apram:

```
Is the CSE market open right now?
```
```
What is the current price of LOLC.N0000?
```
```
Show technical indicators for LOLC.N0000 on daily. Tell me whether the source is tradingview_scanner or local_calculation.
```

**Expected:** Gemini tool call confirmation ketkum → Allow → live data + explanation varum.
`source: local_calculation` + `fallback_reason` vandha TradingView block
aachu, Layer 3 backup work aayiduchu — **normal**, error illa.

---

## Phase 10 — Daily Start / Stop Routine

**Start (daily):**
1. Terminal 1: `cloudflared tunnel --url http://localhost:8000` → pudhu URL copy
2. Terminal 2: venv activate → `$env:CSE_MCP_PUBLIC_URL="<pudhu URL>"` → server start
3. Gemini-la pazhaya app-a disconnect panni, **pudhu URL-oda re-add** (quick tunnel URL maarum)
4. `/health` check → chat test

**Stop:** Server terminal-la `Ctrl+C`, tunnel terminal-la `Ctrl+C`.

> ♻️ Server restart aanalum tokens (in-memory) invalidate aagum → Gemini re-link venum. Permanent URL + 24×7 venum na **Botkeep deploy** (next section).

---

## 🔧 Troubleshooting

| Error | Fix |
|---|---|
| `py`/`python` not recognized | Python install-la "Add to PATH" tick pannalanga. Reinstall tick-oda, illa new terminal open pannunga. |
| `Activate.ps1 cannot be loaded` | `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` apram activate. |
| `cloudflared` not recognized | New terminal open pannunga (PATH refresh). Illana MSI install pannunga. |
| `/health` 502 / blank | Tunnel running-a? Server running-a? Rendume venum (2 terminals). |
| Gemini "connection failed" | URL mistake-a check: `https://.../mcp` (not just host). Server log paarunga. |
| OAuth redirect error | `CSE_MCP_PUBLIC_URL` exact tunnel origin-a irukanum (no trailing slash). Restart server. |
| Tools kaattala / answer generic | Temporary Chat-la irukeenga. Normal chat + `@` select panni kelunga. |
| `Cannot connect to cse.lk` | PC internet check. Server logs-la error varum; indicators Layer 3 fallback try pannum. |
| Tool call approval-loop | Gemini first-use confirmation dhaan — Allow kudunga. |

---

## 🚀 Next Level: Botkeep 24×7 (Tunnel Illama)

PC off aanalum run aagum. Botkeep slot-la:

- **Startup:** `python src/cse_mcp/server.py --transport http`
- **Env:** `CSE_MCP_PUBLIC_URL=https://<panel domain>`, stable
  `CSE_MCP_OAUTH_CLIENT_ID` + `CSE_MCP_OAUTH_CLIENT_SECRET`, `TV_MIN_GAP_SEC=1.0`
- Panel `PORT` inject pannum — code adha auto use pannum (0.0.0.0 bind)
- **1 slot mattum** use pannunga (resources shared across slots)
- Free promo: 25 Mar 2027 varaikkum; apram Free quotas apply aagum

Apram Gemini dialog-la permanent `https://<domain>/mcp` URL — re-link daily problem illa!

---
*Educational tool only — financial advice illa. Paper trading-la practice pannunga.*
