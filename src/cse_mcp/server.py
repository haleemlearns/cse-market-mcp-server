"""CSE Market MCP Server — 3-layer data architecture.

Layer 1 (Price):     CSE API direct (cse.lk) — live price, market
                     summary, sectors, chart OHLCV, detailed trades.
Layer 2 (Signal):    TradingView Scanner DIRECT
                     (scanner.tradingview.com/srilanka/scan, one POST —
                     no tradingview_ta library anymore).
Layer 3 (Fallback):  Self-calculation engine (RSI/MACD/EMA/SMA/BB from
                     CSE candles) used automatically when Layer 2 is
                     unavailable, or on demand with source="local".

Every indicator response carries a "source" field so the AI/user can
see whether numbers came from TradingView or local calculation.

The server is async (MCP stdio) but the data layers do blocking HTTP —
all sync calls are therefore run via asyncio.to_thread() so one slow
request (e.g. scanner backoff) cannot freeze the whole MCP server.
Errors are signalled by raising ToolError: the mcp 1.12 low-level
dispatcher converts handler exceptions into CallToolResult(isError=True)
results, which is the correct/idiomatic error channel for this SDK
version (returning a CallToolResult from the handler gets double-wrapped
by the dispatcher — verified in smoke tests).
"""

import asyncio
import json
import os
import sys

# Add 'src' directory to Python path
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import mcp.types as types
from mcp.server import Server
from mcp.server.stdio import stdio_server

from cse_mcp.data.cse_api import (
    VALID_ANNOUNCEMENT_CATEGORIES,
    get_all_sectors,
    get_announcements,
    get_chart_data,
    get_company_info,
    get_live_market_summary,
    get_market_status,
    get_market_summary,
    get_today_share_prices,
    get_top_gainers,
    get_top_losers,
    get_top_volume,
    get_trade_summary,
)
from cse_mcp.data.tv_api import (
    VALID_SOURCES,
    get_bulk_indicators,
    get_indicators,
    screen_by_recommendation,
    screen_by_rsi,
)

app = Server("cse-market-mcp")


class ToolError(Exception):
    """Raised for tool errors; dispatcher turns this into isError=True."""


def ok(data) -> list:
    return [types.TextContent(type="text", text=json.dumps(data, indent=2))]


def fail(msg: str):
    raise ToolError(json.dumps({"error": msg}))


async def _run(fn, *args):
    """Run a blocking data-layer function off the event loop."""
    return await asyncio.to_thread(fn, *args)


def _clamp_limit(arguments, default=10, maximum=50):
    try:
        limit = int(arguments.get("limit", default))
    except (TypeError, ValueError):
        limit = default
    return max(1, min(limit, maximum))


def _source_arg(arguments):
    source = str(arguments.get("source", "auto") or "auto").lower()
    return source if source in VALID_SOURCES else "auto"


def _symbols_arg(arguments):
    raw = arguments.get("symbols")
    if raw is None and arguments.get("symbol"):
        raw = arguments.get("symbol")
    if isinstance(raw, str):
        raw = [p for p in raw.replace(";", ",").split(",") if p.strip()]
    if isinstance(raw, (list, tuple)):
        return [str(s).strip().upper() for s in raw if str(s).strip()]
    return []


_SOURCE_SCHEMA = {
    "type": "string",
    "description": (
        "Data source for indicators. 'auto' (default): TradingView Scanner "
        "direct, falling back to local calculation from CSE candles if "
        "TradingView is unavailable. 'tradingview': TradingView only. "
        "'local': calculate locally from CSE chart data only."
    ),
    "enum": ["auto", "tradingview", "local"],
    "default": "auto",
}

_INTERVAL_SCHEMA = {
    "type": "string",
    "description": "Timeframe: 1m, 5m, 15m, 30m, 1h, 2h, 4h, 1d, 1w, 1M. "
    "Local calculation supports 1d/1w/1M (uses CSE daily candles).",
    "default": "1d",
}

_SYMBOL_SCHEMA = {
    "type": "string",
    "description": "CSE stock symbol e.g. LOLC.N0000, JKH.N0000, COMB.N0000",
}

_SYMBOLS_OPTIONAL_SCHEMA = {
    "type": "array",
    "items": {"type": "string"},
    "description": (
        "Optional CSE symbols to filter by, e.g. ['LOLC.N0000', 'JKH'] "
        "(full symbol or base before the dot). Omit to return all rows."
    ),
}


@app.list_tools()
async def list_tools() -> list[types.Tool]:
    return [
        types.Tool(
            name="get_stock_price",
            description=(
                "Layer 1 (CSE direct): real-time price, change percentage, "
                "and market cap for a CSE-listed stock. Example: LOLC.N0000"
            ),
            inputSchema={
                "type": "object",
                "properties": {"symbol": _SYMBOL_SCHEMA},
                "required": ["symbol"],
            },
        ),
        types.Tool(
            name="get_market_status",
            description=(
                "Layer 1 (CSE direct): is the Colombo Stock Exchange open "
                "right now? Check this first on weekends/holidays."
            ),
            inputSchema={"type": "object", "properties": {}},
        ),
        types.Tool(
            name="get_live_market_summary",
            description=(
                "Layer 1 (CSE direct, LIVE): current-session ASPI and "
                "S&P SL20 values with change %, day high/low, turnover, "
                "share volume and trade count — each with its own "
                "as_of timestamp (Sri Lanka time). USE THIS for "
                "'today/current/live market' questions. For completed-"
                "previous-session comparisons (foreign/domestic flow, "
                "PER/PBV, dividend yield) use get_market_summary instead."
            ),
            inputSchema={"type": "object", "properties": {}},
        ),
        types.Tool(
            name="get_market_summary",
            description=(
                "Layer 1 (CSE direct): completed-session CSE daily summary "
                "including ASPI, S&P SL20, turnover, volume, "
                "foreign/domestic purchases and sales, PER/PBV/dividend "
                "yield. WARNING: this is the dailyMarketSummery report — "
                "until CSE publishes today's end-of-day summary it "
                "returns the PREVIOUS trading day. Always check "
                "trade_date_sri_lanka. For live today values use "
                "get_live_market_summary."
            ),
            inputSchema={"type": "object", "properties": {}},
        ),
        types.Tool(
            name="get_sectors",
            description=(
                "Layer 1 (CSE direct): performance of all CSE sectors — "
                "index value, percentage change, turnover, volume."
            ),
            inputSchema={"type": "object", "properties": {}},
        ),
        types.Tool(
            name="get_chart_data",
            description=(
                "Layer 1 (CSE direct): historical OHLCV candlestick data "
                "for a CSE stock. Periods: 1D, 1W, 1M, 3M, 6M, 1Y. "
                "1W is built by aggregating daily candles locally."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "symbol": _SYMBOL_SCHEMA,
                    "period": {
                        "type": "string",
                        "description": "Period: 1D, 1W, 1M, 3M, 6M, 1Y",
                        "enum": ["1D", "1W", "1M", "3M", "6M", "1Y"],
                        "default": "1M",
                    },
                },
                "required": ["symbol"],
            },
        ),
        types.Tool(
            name="get_top_gainers",
            description="Layer 1 (CSE direct): today's top gaining stocks by percentage change.",
            inputSchema={
                "type": "object",
                "properties": {
                    "limit": {"type": "integer", "description": "Number to return (default 10, max 50)", "default": 10}
                },
            },
        ),
        types.Tool(
            name="get_top_losers",
            description="Layer 1 (CSE direct): today's top losing stocks by percentage change.",
            inputSchema={
                "type": "object",
                "properties": {
                    "limit": {"type": "integer", "description": "Number to return (default 10, max 50)", "default": 10}
                },
            },
        ),
        types.Tool(
            name="get_top_volume",
            description="Layer 1 (CSE direct): today's most actively traded stocks by volume.",
            inputSchema={
                "type": "object",
                "properties": {
                    "limit": {"type": "integer", "description": "Number to return (default 10, max 50)", "default": 10}
                },
            },
        ),
        types.Tool(
            name="get_today_share_prices",
            description=(
                "Layer 1 (CSE direct): today's share-price row for every "
                "CSE security from the community-documented "
                "todaySharePrice endpoint (last traded price, change, "
                "% change, volume/turnover when CSE provides them). "
                "Pass symbols to filter to a watchlist; omit symbols "
                "only when the full market list is really needed."
            ),
            inputSchema={
                "type": "object",
                "properties": {"symbols": _SYMBOLS_OPTIONAL_SCHEMA},
            },
        ),
        types.Tool(
            name="get_trade_summary",
            description=(
                "Layer 1 (CSE direct): all-securities trade summary from "
                "the community-documented tradeSummary endpoint "
                "(reqTradeSummery rows). Pass symbols to filter; "
                "omit symbols only for the full market list."
            ),
            inputSchema={
                "type": "object",
                "properties": {"symbols": _SYMBOLS_OPTIONAL_SCHEMA},
            },
        ),
        types.Tool(
            name="get_announcements",
            description=(
                "Layer 1 (CSE direct): CSE announcements by category "
                "(financial reports, circulars, directives, approved, "
                "new listings, buy-in-board, non-compliance, covid) "
                "from the community-documented announcement endpoints. "
                "Returns title/company/date/link fields exactly as CSE "
                "provides them — read the announcement itself before "
                "treating it as investment news."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "category": {
                        "type": "string",
                        "description": "Announcement category",
                        "enum": list(VALID_ANNOUNCEMENT_CATEGORIES),
                        "default": "financial",
                    },
                    "limit": {"type": "integer", "description": "Max announcements to return (default 10, max 50)", "default": 10},
                    "symbol": {
                        "type": "string",
                        "description": "Optional symbol/company filter, e.g. LOLC.N0000 or LOLC",
                    },
                },
            },
        ),
        types.Tool(
            name="get_technical_indicators",
            description=(
                "Technical analysis for a CSE stock. Layer 2 (TradingView "
                "Scanner direct) is tried first; in 'auto' mode it falls "
                "back to Layer 3 local calculation (RSI/MACD/EMA/SMA/"
                "Bollinger from CSE candles). Response includes 'source' "
                "so you can tell which layer produced the numbers. "
                "Includes RSI, MACD, Bollinger Bands, EMA, SMA, ADX, "
                "Stochastic, CCI and overall BUY/SELL/NEUTRAL. "
                "Example symbol: LOLC.N0000"
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "symbol": _SYMBOL_SCHEMA,
                    "interval": _INTERVAL_SCHEMA,
                    "source": _SOURCE_SCHEMA,
                },
                "required": ["symbol"],
            },
        ),
        types.Tool(
            name="get_bulk_indicators",
            description=(
                "Summary technical indicators (RSI, MACD, recommendation) "
                "for multiple CSE stocks at once — one TradingView Scanner "
                "POST for all symbols, with per-symbol local fallback in "
                "'auto' mode. Efficient for comparing a watchlist."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "symbols": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "List of CSE symbols e.g. ['LOLC.N0000', 'JKH.N0000']",
                    },
                    "interval": _INTERVAL_SCHEMA,
                    "source": _SOURCE_SCHEMA,
                },
                "required": ["symbols"],
            },
        ),
        types.Tool(
            name="screen_by_recommendation",
            description=(
                "Filter a list of CSE stocks by technical recommendation "
                "signal (BUY / STRONG_BUY / SELL / STRONG_SELL / NEUTRAL). "
                "Uses the hybrid Layer 2 -> Layer 3 pipeline."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "symbols": {"type": "array", "items": {"type": "string"}, "description": "List of CSE symbols to screen"},
                    "recommendation": {
                        "type": "string",
                        "description": "Signal to filter by",
                        "enum": ["BUY", "STRONG_BUY", "SELL", "STRONG_SELL", "NEUTRAL"],
                    },
                    "interval": _INTERVAL_SCHEMA,
                    "source": _SOURCE_SCHEMA,
                },
                "required": ["symbols", "recommendation"],
            },
        ),
        types.Tool(
            name="screen_by_rsi",
            description=(
                "Filter a list of CSE stocks by RSI range. RSI below 30 "
                "indicates oversold (potential buy); above 70 overbought "
                "(potential sell). Uses the hybrid Layer 2 -> Layer 3 "
                "pipeline."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "symbols": {"type": "array", "items": {"type": "string"}, "description": "List of CSE symbols to screen"},
                    "min_rsi": {"type": "number", "description": "Minimum RSI value (default 0)", "default": 0},
                    "max_rsi": {"type": "number", "description": "Maximum RSI value (default 100)", "default": 100},
                    "interval": _INTERVAL_SCHEMA,
                    "source": _SOURCE_SCHEMA,
                },
                "required": ["symbols"],
            },
        ),
    ]


@app.call_tool()
async def call_tool(name: str, arguments: dict) -> list:
    arguments = arguments or {}
    try:
        if name == "get_stock_price":
            symbol = str(arguments.get("symbol", "")).strip().upper()
            if not symbol:
                return fail("symbol is required")
            data, error = await _run(get_company_info, symbol)
            return fail(error) if error else ok(data)

        if name == "get_market_status":
            data, error = await _run(get_market_status)
            return fail(error) if error else ok(data)

        if name == "get_live_market_summary":
            data, error = await _run(get_live_market_summary)
            return fail(error) if error else ok(data)

        if name == "get_market_summary":
            data, error = await _run(get_market_summary)
            return fail(error) if error else ok(data)

        if name == "get_sectors":
            data, error = await _run(get_all_sectors)
            return fail(error) if error else ok(data)

        if name == "get_chart_data":
            symbol = str(arguments.get("symbol", "")).strip().upper()
            period = arguments.get("period", "1M")
            if not symbol:
                return fail("symbol is required")
            data, error = await _run(get_chart_data, symbol, period)
            return fail(error) if error else ok(data)

        if name == "get_top_gainers":
            data, error = await _run(get_top_gainers, _clamp_limit(arguments))
            return fail(error) if error else ok(data)

        if name == "get_top_losers":
            data, error = await _run(get_top_losers, _clamp_limit(arguments))
            return fail(error) if error else ok(data)

        if name == "get_top_volume":
            data, error = await _run(get_top_volume, _clamp_limit(arguments))
            return fail(error) if error else ok(data)

        if name == "get_today_share_prices":
            data, error = await _run(get_today_share_prices, _symbols_arg(arguments))
            return fail(error) if error else ok(data)

        if name == "get_trade_summary":
            data, error = await _run(get_trade_summary, _symbols_arg(arguments))
            return fail(error) if error else ok(data)

        if name == "get_announcements":
            data, error = await _run(
                get_announcements,
                arguments.get("category", "financial"),
                _clamp_limit(arguments),
                arguments.get("symbol") or None,
            )
            return fail(error) if error else ok(data)

        if name == "get_technical_indicators":
            symbol = str(arguments.get("symbol", "")).strip().upper()
            if not symbol:
                return fail("symbol is required")
            data, error = await _run(
                get_indicators,
                symbol,
                arguments.get("interval", "1d"),
                _source_arg(arguments),
            )
            return fail(error) if error else ok(data)

        if name == "get_bulk_indicators":
            symbols = [str(s).strip().upper() for s in arguments.get("symbols", []) if str(s).strip()]
            if not symbols:
                return fail("symbols list is required")
            data, error = await _run(
                get_bulk_indicators,
                symbols,
                arguments.get("interval", "1d"),
                _source_arg(arguments),
            )
            return fail(error) if error else ok(data)

        if name == "screen_by_recommendation":
            symbols = [str(s).strip().upper() for s in arguments.get("symbols", []) if str(s).strip()]
            if not symbols:
                return fail("symbols list is required")
            data, error = await _run(
                screen_by_recommendation,
                symbols,
                arguments.get("recommendation", "BUY"),
                arguments.get("interval", "1d"),
                _source_arg(arguments),
            )
            return fail(error) if error else ok(data)

        if name == "screen_by_rsi":
            symbols = [str(s).strip().upper() for s in arguments.get("symbols", []) if str(s).strip()]
            if not symbols:
                return fail("symbols list is required")
            try:
                min_rsi = float(arguments.get("min_rsi", 0))
                max_rsi = float(arguments.get("max_rsi", 100))
            except (TypeError, ValueError):
                return fail("min_rsi and max_rsi must be numbers")
            data, error = await _run(
                screen_by_rsi,
                symbols,
                min_rsi,
                max_rsi,
                arguments.get("interval", "1d"),
                _source_arg(arguments),
            )
            return fail(error) if error else ok(data)

        return fail(f"Unknown tool: {name}")
    except ToolError:
        raise
    except Exception as e:  # never crash the MCP session on one bad call
        fail(f"Internal error in {name}: {e}")


async def main():
    async with stdio_server() as (read_stream, write_stream):
        await app.run(read_stream, write_stream, app.create_initialization_options())


if __name__ == "__main__":
    import argparse

    _parser = argparse.ArgumentParser(description="CSE Market MCP Server")
    _parser.add_argument(
        "--transport",
        choices=["stdio", "http"],
        default="stdio",
        help="stdio (default, Claude/Cursor/Gemini CLI local) or "
        "http (Streamable HTTP + OAuth, for Gemini web/app via a public "
        "HTTPS URL — see docs/GEMINI_WEB_HTTP.md)",
    )
    _parser.add_argument("--host", default=None, help="HTTP bind host (env CSE_MCP_HOST)")
    _parser.add_argument("--port", type=int, default=None, help="HTTP bind port (env PORT/CSE_MCP_PORT)")
    _args = _parser.parse_args()

    if _args.transport == "http":
        if _args.host:
            os.environ["CSE_MCP_HOST"] = _args.host
        if _args.port:
            os.environ["CSE_MCP_PORT"] = str(_args.port)
        from cse_mcp.http_server import run_http

        try:
            run_http()
        except KeyboardInterrupt:
            pass
    else:
        try:
            asyncio.run(main())
        except KeyboardInterrupt:
            pass
