# Architecture & Development Plan — 3-Layer CSE MCP Server

## Goal

Learn/trade-support for the Colombo Stock Exchange using live CSE data +
TradingView signals through an MCP server, with **no single point of
failure**: if TradingView blocks us, indicators are still calculated
locally from CSE candles.

## The 3 Layers

### Layer 1 — Price (CSE direct) · `src/cse_mcp/data/cse_api.py`
- `POST https://www.cse.lk/api/<endpoint>` (form-encoded, no key)
- Endpoints: `companyInfoSummery`, `dailyMarketSummery`, `allSectors`,
  `companyChartDataByStock`, `detailedTrades`, `marketStatus` (new)
- This is the price/chart source of truth, and the candle source for Layer 3.
- TTL caches: company 15s · stockId 1h · trades 30s (shared by top
  gainers/losers/volume) · chart 60s · summary/sectors 30s.
- Robust candle parser handles all observed shapes:
  list rows, standard dicts, and CSE's compact dict
  (`h/l/o/p/q/t` where `p`=close price, `q`=qty, `t`=epoch ms, `c`=change).

### Layer 2 — Signal (TradingView Scanner DIRECT) · `src/cse_mcp/data/tv_scanner.py`
- `POST https://scanner.tradingview.com/srilanka/scan`
  `{"symbols":{"tickers":["CSELK:SYMBOL",...],"query":{"types":[]}},
    "columns":[...], "sort":{...}, "range":[0,N]}`
- One POST screens the whole watchlist; columns carry timeframe suffixes
  (`RSI|1W`, `EMA20|60`, daily = no suffix).
- Politeness: global ≥1s pacing between calls (`TV_MIN_GAP_SEC`),
  exponential backoff honouring `Retry-After` on 429/403, 60s cache.
- Recommendation: `Recommend.All` score (-1..1) →
  STRONG_BUY/SELL/NEUTRAL thresholds documented in code.
- **Replaces `tradingview_ta`** (removed from requirements): that library
  wrapped this same endpoint but added years-old code and 45s of sleeps.

### Layer 3 — Fallback (self-calculation) · `src/cse_mcp/data/indicators.py`
- Pure-Python (stdlib) engine: Wilder RSI, MACD, EMA, SMA, Bollinger
  Bands, Stochastic, CCI + daily→weekly/monthly candle resampling.
- Why not pandas-ta as a hard dependency? At time of writing pandas-ta
  has no PyPI build for Python 3.11 (requires ≥3.12), and a learning
  tool should run on any machine. Formulas are the standard
  pandas-ta/TradingView definitions, so outputs cross-check against
  TradingView. (On Python 3.12+ you may optionally cross-check with
  pandas-ta offline; the server does not need it.)
- Layer-3 summary recommendation is a transparent heuristic (documented
  in code), **not** TradingView's proprietary rating.
- ADX/MOM/AO/VWMA/Hull are Layer-2-only → `null` in local mode.

### Orchestrator · `src/cse_mcp/data/tv_api.py`
- `source="auto"` (default): Layer 2 → per-symbol Layer 3 fallback.
- `source="tradingview"`: Layer 2 only. `source="local"`: Layer 3 only.
- Every response is labelled: `"source": "tradingview_scanner" |
  "local_calculation"` (+ `fallback_reason` when fallback happened,
  + `candle_count` in local mode). Shapes are backwards compatible.

### MCP server · `src/cse_mcp/server.py`
- 16 tools (11 original + `get_market_status` + `get_live_market_summary` + 3 community-endpoint tools: today prices, trade summary, announcements).
- Blocking HTTP is run via `asyncio.to_thread` (event loop never freezes).
- Errors raise `ToolError` → the mcp 1.12 dispatcher emits proper
  `isError=True` results (verified by smoke test; returning
  `CallToolResult` objects gets double-wrapped by that SDK version).
- `limit` clamped to 1..50; invalid numbers become clean tool errors.

## File map

```
src/cse_mcp/
├── server.py            MCP stdio server, 16 tools, async-safe dispatch
└── data/
    ├── cse_api.py       Layer 1 (CSE direct) + candle parser + caches
    ├── tv_scanner.py    Layer 2 (TradingView Scanner direct)
    ├── tv_api.py        Hybrid Layer 2→3 orchestrator (keeps old API)
    ├── indicators.py    Layer 3 (local RSI/MACD/EMA/SMA/BB/... engine)
    └── cache.py         Tiny thread-safe TTL cache (stdlib)
tests/                   47 offline tests (pytest/unittest, HTTP mocked)
docs/ARCHITECTURE.md     This file
```

## Development phases (status)

| Phase | Work | Status |
|---|---|---|
| 0 | Analysis of original project + community CSE API docs | ✅ |
| 1 | Layer 2 direct scanner (remove tradingview_ta) | ✅ coded · ⏳ live-verify |
| 2 | Layer 3 local engine + resampling | ✅ coded + tested |
| 3 | Hybrid orchestration + `source` labelling | ✅ coded + tested |
| 4 | Layer 1 fixes (parser, 1W bug, caches, marketStatus) | ✅ coded · ⏳ live-verify |
| 5 | MCP hardening (async, isError, validation, 12th tool) | ✅ coded + smoke-tested |
| 6 | Tests + README | ✅ 47 passing |
| 7 | **Live verification pass** (needs unrestricted internet) | ⏳ see below |

## ⚠️ Live-verification checklist (do this on your machine first)

This code was developed in a sandbox that **cannot reach cse.lk or
scanner.tradingview.com** (only GitHub/PyPI were reachable), so every
network path is mocked-tested but not live-tested. Before trusting it:

1. `pip install -r requirements.txt` (fresh venv recommended), then
   `python -m pytest tests/ -q` → expect all pass.
2. Connect to Claude Desktop/Cursor and ask:
   - *"Is the market open right now?"* → `get_market_status` should
     return a real status (check the raw shape matches
     `{"status": ...}`; adjust parser if CSE changed it).
   - *"Price of LOLC.N0000?"* → compare with cse.lk website.
   - *"RSI/MACD/EMA50 of LOLC.N0000 — TradingView or local?"*
     - If `tradingview_scanner`: compare with
       tradingview.com/symbols/CSELK-LOLC.../technicals (values may
       differ slightly by timeframe suffix handling — note any gap).
     - Force `source="local"` and compare RSI/MACD against TradingView:
       they should be close (same formulas, tiny differences from
       candle source/rounding are normal).
   - *"Weekly indicators for JKH.N0000 with source=local"* → checks the
     daily→weekly resampling + `companyChartDataByStock` period values.
3. Verify chart periods: `get_chart_data` for `1D/1W/1M/3M/6M/1Y` and
   confirm candle counts/dates look sane. The `period` integers
   (0/1/3/6/12) came from the original code + community docs example
   (`period=1`); if CSE interprets them differently, fix `PERIOD_MAP`.
4. Verify the compact-candle assumption `p`=close, `q`=volume by
   comparing `get_chart_data("LOLC.N0000","1M")` closes against cse.lk.
5. Scanner spot-check: if a symbol returns
   `"No data returned by TradingView scanner"`, confirm the exact
   ticker is `CSELK:<symbol>` on TradingView (some CSE symbols may be
   listed differently) and that the `srilanka` screener covers it.

## Known limitations / future work

- Announcements & financials (8 more documented CSE endpoints) are not
  yet exposed as tools — next feature candidates:
  `get_financial_announcements`, `approvedAnnouncement`, `todaySharePrice`
  (whole-market list → full-market screener), `topGainers`/`mostActiveTrades`
  direct endpoints, `aspiData`/`snpData` light index calls.
- No alerts/streaming: polling only (MCP stdio). A scheduler +
  Telegram/WhatsApp briefing is a Phase-8 idea, not implemented.
- No fundamentals (P/E, EPS, financial statements) per stock.
- TradingView scanner endpoint is unofficial: may throttle (429) or
  change shape. Layer 3 exists precisely so the server degrades
  gracefully instead of failing.
- Educational use only; not financial advice.
