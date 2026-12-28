# CSE Market MCP Server

Model Context Protocol server for the Colombo Stock Exchange (CSE).
Use with Claude Desktop, Cursor, Windsurf, or any MCP-compatible AI client.

> ⚠️ **Educational tool only — not financial advice.** Indicators are
> delayed/derived data and a BUY/SELL signal is never an instruction to
> trade. Learn with paper trading first; verify prices on cse.lk before
> any real decision.

## 3-Layer Data Architecture

```
User → Claude/Cursor/Windsurf ──MCP (stdio)──► src/cse_mcp/server.py
                                                      │
        ┌─────────────────────────────────────────────┼──────────────────────────────┐
        ▼                                             ▼                              ▼
  Layer 1: PRICE                               Layer 2: SIGNAL                Layer 3: FALLBACK
  cse.lk direct                                TradingView Scanner DIRECT     Self-calculation
  cse_api.py                                   tv_scanner.py                  indicators.py
  • companyInfoSummery                         • POST scanner.tradingview.   • RSI (Wilder), MACD,
  • dailyMarketSummery                           com/srilanka/scan             EMA, SMA, Bollinger,
  • allSectors                                 • ONE POST for whole            Stochastic, CCI
  • companyChartDataByStock (OHLCV)              watchlist                   • from Layer-1 candles
  • detailedTrades                             • pacing + backoff + cache    • stdlib only (no deps)
  • marketStatus                               • no tradingview_ta anymore   • used automatically
                                                                               when Layer 2 fails
```

**Indicator `source` parameter** (`get_technical_indicators`, `get_bulk_indicators`,
`screen_by_recommendation`, `screen_by_rsi`):

| Value | Behaviour |
|---|---|
| `auto` (default) | Try Layer 2 (TradingView Scanner). If unavailable for a symbol, automatically fall back to Layer 3 and label the response `source: "local_calculation"` with a `fallback_reason`. |
| `tradingview` | Layer 2 only. Errors if TradingView is unreachable. |
| `local` | Layer 3 only — indicators computed from CSE candles (1d/1w/1M). Good for auditing the numbers yourself. |

Every indicator response includes a `source` field
(`tradingview_scanner` or `local_calculation`) so you and the AI always
know where the numbers came from. Response shapes are backwards
compatible with the original tradingview_ta-based version.

Endpoint reference for Layer 1:
[GH0STH4CKER/Colombo-Stock-Exchange-CSE-API-Documentation](https://github.com/GH0STH4CKER/Colombo-Stock-Exchange-CSE-API-Documentation)
(unofficial, reverse-engineered — note CSE's spelling: `Summery`, `topLooses`).

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the full plan,
file map, and the live-verification checklist.

### Transports

| Transport | Command | Clients |
|---|---|---|
| **stdio** (default) | `python src/cse_mcp/server.py` | Claude Desktop, Cursor, Windsurf, Gemini CLI (local subprocess) |
| **http** | `python src/cse_mcp/server.py --transport http` | Gemini web/mobile app (via public HTTPS URL + OAuth), Claude web, any remote MCP client |

HTTP mode is Streamable HTTP at `/mcp` with OAuth (discovery,
Dynamic Client Registration, PKCE, refresh tokens) — in the Gemini
"Add a custom app" dialog you normally **leave Client ID/Secret blank**
(Gemini auto-registers). Full setup (PC tunnel, Botkeep hosting,
troubleshooting): **[docs/GEMINI_WEB_HTTP.md](docs/GEMINI_WEB_HTTP.md)**.
Mobile Termux + Gemini CLI setup: **[docs/MOBILE_TERMUX_GUIDE.md](docs/MOBILE_TERMUX_GUIDE.md)**.

---

## Setup

### 1. Install dependencies

Python 3.10+ recommended.

```bash
pip install -r requirements.txt
```

Dependencies are pinned (`mcp==1.12.4`, `pydantic==2.11.7`, `requests`).
**Do not upgrade `mcp` to 2.x casually** — `server.py` uses the 1.x
low-level `Server` API. (`tradingview_ta` is no longer needed at all.)

Optional environment variable:

```bash
# Minimum seconds between TradingView Scanner calls (default 1.0).
# Raise this if you see HTTP 429 responses.
export TV_MIN_GAP_SEC=1.0
```

### 2. Run the offline tests

```bash
python -m pytest tests/ -q
```

The test suite (54 tests) mocks cse.lk / TradingView HTTP, so it runs
fully offline. It covers: the local indicator math (RSI/EMA/MACD/BB on
known series), the CSE candle parser (including the compact
`{"h","l","o","p","q","t"}` shape from the community docs), the
scanner payload/response mapping, the Layer 2 → Layer 3 fallback logic,
and the MCP tool layer (error handling, limits, 16 tools).

### 3. Optional live smoke check

With internet access to cse.lk and TradingView, connect the server to
your AI client (below) and ask e.g. *"Is the market open right now?"*
and *"What is the RSI of LOLC.N0000 today, and which source produced it?"*
A `source` of `local_calculation` with a `fallback_reason` means the
scanner endpoint was unreachable — see Troubleshooting.

---

## Connect to Claude Desktop

Find your Claude configuration file:
- macOS: `~/Library/Application Support/Claude/claude_desktop_config.json`
- Windows: `%APPDATA%\Claude\claude_desktop_config.json`

### Editing the JSON File (For Beginners)
This configuration uses standard JSON format. If you haven't edited a JSON file before, here are a few critical rules to avoid errors:
1. **Curly Braces:** The entire file must be enclosed in an opening and closing curly brace `{ }`.
2. **Commas:** If you already have other settings in this file (like `"preferences"`), ensure you separate the new `"mcpServers"` block from the other settings with a comma `,`.
3. **Absolute Paths:** Ensure the file paths to your Python executable and `server.py` are absolute (e.g., starts with `/Users/name/...` or `C:\Users\name\...`).

If your configuration file is currently completely empty or doesn't exist, you can simply copy, paste, and save the following complete block. Make sure to replace the placeholder paths with your actual paths!

```json
{
  "mcpServers": {
    "cse-market": {
      "command": "/absolute/path/to/your/python/executable",
      "args": [
        "/absolute/path/to/cse-market-mcp-server/src/cse_mcp/server.py"
      ]
    }
  }
}
```

Once saved, restart Claude Desktop for the changes to take effect.

---

## Connect to Cursor / Windsurf

Same config format — both support MCP. Add the same JSON block to their
respective MCP config files (check their docs for the exact path).

---

## Tools Available (16)

| Tool                      | Layer | Description                                          |
|---------------------------|-------|------------------------------------------------------|
| get_stock_price           | 1 CSE | Real-time price, change, market cap for one stock    |
| get_market_status         | 1 CSE | Is the market open right now?                        |
| get_live_market_summary   | 1 CSE | LIVE current ASPI/S&P SL20 + turnover (per-index timestamps) |
| get_market_summary        | 1 CSE | Completed-session daily summary — ⚠️ may be previous trading day until CSE publishes today's EOD (check `trade_date_sri_lanka`) |
| get_sectors               | 1 CSE | All CSE sectors with change and turnover             |
| get_chart_data            | 1 CSE | Historical OHLCV for 1D / 1W / 1M / 3M / 6M / 1Y   |
| get_top_gainers           | 1 CSE | Today's biggest price gainers                        |
| get_top_losers            | 1 CSE | Today's biggest price losers                         |
| get_top_volume            | 1 CSE | Today's most actively traded stocks                  |
| get_today_share_prices    | 1 CSE | Today's share price for all securities (optional symbol filter) |
| get_trade_summary         | 1 CSE | All-securities trade summary rows (optional symbol filter) |
| get_announcements         | 1 CSE | CSE announcements by category: financial, circular, directive, approved, new listings, buy-in-board, non-compliance, covid |
| get_technical_indicators  | 2→3   | Full RSI, MACD, BB, EMA, SMA for one stock (+`source` param) |
| get_bulk_indicators       | 2→3   | Summary indicators for multiple stocks at once (+`source`) |
| screen_by_recommendation  | 2→3   | Filter stocks by BUY / SELL / NEUTRAL signal (+`source`) |
| screen_by_rsi             | 2→3   | Filter stocks by RSI range, e.g. oversold < 30 (+`source`) |

Notes:
- `get_chart_data` with period `1W` is built by aggregating daily
  candles locally (the old code returned 1-day data for both 1D and 1W).
- Local (Layer 3) calculation supports intervals `1d`, `1w`, `1M`.
  Intraday intervals need Layer 2 (`source: "tradingview"`).
- Layer 3 computes RSI/MACD/EMA/SMA/Bollinger/Stochastic/CCI.
  ADX/MOM/AO/VWMA/Hull come from Layer 2 only (`null` in local mode).

---

## Example Questions to Ask Claude (Test Prompts)

After connecting, try asking the AI some of these targeted analysis questions:

### Basic Checks
- **Is the market open?** Is the CSE market open right now?
- **Basic price check:** What is the current price of SAMP.N0000?
- **Market overview:** Give me today's CSE market summary. What is the ASPI and S&P SL20?
- **Sector analysis:** Which CSE sectors are performing best today? Show me the top 5 by percentage change.
- **Top movers:** Show me today's top 10 gainers and top 5 losers on the Colombo Stock Exchange.

### Comprehensive Screening & Comparison
- **Compare multiple stocks:** Compare these stocks technically: LOLC.N0000, JKH.N0000, COMB.N0000, DIAL.N0000, SAMP.N0000. Which ones have a BUY signal?
- **Which source?** For LOLC.N0000, show RSI/MACD/EMA — and tell me whether the numbers came from TradingView or local calculation.
- **Local-only check:** Using local calculation only (source=local), what are the indicators for JKH.N0000?
- **Screener:** From this watchlist — LOLC.N0000, JKH.N0000, COMB.N0000, DIAL.N0000, SAMP.N0000 — which stocks are oversold right now (RSI below 40)?
- **Investment decision prompt:** I am thinking of buying DIAL. Fetch the current price, RSI, MACD, and Bollinger Bands on the daily timeframe. Based on the technical signals, is this a good entry point?
- **Heavy multi-tool prompt:** Give me a full CSE market report for today:
  1. ASPI and S&P SL20 values
  2. Top 3 gaining and losing sectors
  3. Top 5 stocks by volume
  4. Technical signal (BUY/SELL/NEUTRAL) for LOLC, JKH, COMB, DIAL, SAMP

### Multi-Month Trend Analysis
- **Basic 6-Month Analysis:** Analyze LOLC.N0000 performance over the last 6 months. Get the chart data and technical indicators on the weekly timeframe.
- **Basic 6-Month Analysis:** How has COMB.N0000 performed over the past 6 months? Show price trend, RSI, and MACD on the weekly chart.
- **Trend & Momentum:** Fetch 6 months of chart data for JKH.N0000. Is the stock in an uptrend or downtrend? Support your answer with EMA20, SMA50, and MACD signals.
- **Trend & Momentum:** Based on DIAL.N0000 weekly indicators, has the momentum been increasing or decreasing over the last 6 months? Check RSI trend and MACD crossover signals.

### Risk & Entry Points
- **Entry Point Decision:** I want to buy SAMP.N0000. Based on 6 months of weekly chart data and current RSI and Bollinger Band position, is this a good time to enter or should I wait for a pullback?
- **Entry Point Decision:** COMB.N0000 has been on my watchlist for 6 months. Get the weekly technical indicators and tell me if the stock is currently overbought, oversold, or at a fair entry point.
- **Risk Assessment:** Fetch 6 months of LOLC.N0000 data on the weekly chart. How wide are the Bollinger Bands? Is the stock showing high volatility or is it consolidating?
- **Risk Assessment:** Based on 6-month weekly data for JKH.N0000, what is the current support level (BB lower) and resistance level (BB upper)? Where is the price sitting right now relative to those levels?

### Full Reports
- **Full Report Style:** Give me a 6-month performance report for DIAL.N0000:
  1. Fetch the 6-month chart data
  2. Get weekly technical indicators
  3. Current RSI, MACD, and Bollinger Band position
  4. Overall TradingView recommendation (BUY/SELL/NEUTRAL)
  5. Your view on whether the stock looks bullish or bearish for the next month
- **Comparison Over 6 Months:** Compare COMB.N0000 and SAMP.N0000 over 6 months. Get weekly technical indicators for both. Which stock has stronger momentum right now?

---

## Troubleshooting

| Symptom | Likely cause / fix |
|---|---|
| Indicator response has `"source": "local_calculation"` + `fallback_reason` | TradingView Scanner was unreachable/rate-limited; Layer 3 answered instead. This is by design. Wait a minute or raise `TV_MIN_GAP_SEC`. |
| `HTTP 429` / rate-limited errors | Scanner throttling. The client already paces calls (≥1s apart) and backs off; increase `TV_MIN_GAP_SEC`, reduce bulk watchlist size, or use `source="local"`. |
| `Cannot connect to cse.lk` | No internet / cse.lk downtime. Layer 1 is required for prices and for Layer 3 candles. |
| `Not enough candle history ... need at least 35` | Newly listed stock or CSE returned too few candles for local mode. Try `source="tradingview"`. |
| Claude shows tool errors as plain text | Normal: tool errors are proper MCP `isError` results (JSON `{"error": ...}`). |
| Server fails to start after pip upgrade | You upgraded `mcp` to 2.x or pydantic ≥2.12. Reinstall pinned deps: `pip install -r requirements.txt` in a fresh venv. |

---
