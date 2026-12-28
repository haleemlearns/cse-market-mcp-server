"""Data layers for the CSE Market MCP Server.

Layer 1 (price):   cse_api   — cse.lk direct (price, summary, sectors, OHLCV)
Layer 2 (signal):  tv_scanner — TradingView Scanner direct (scanner.tradingview.com/srilanka/scan)
Layer 3 (fallback): indicators — local RSI/MACD/EMA/SMA/BB from CSE candles
Orchestrator:      tv_api    — hybrid Layer 2 -> Layer 3 with `source` labelling
"""
