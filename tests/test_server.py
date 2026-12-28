import asyncio
import json
import unittest
from unittest.mock import patch

from cse_mcp import server


class TestServerTools(unittest.TestCase):
    def test_lists_sixteen_tools_including_market_status(self):
        tools = asyncio.run(server.list_tools())
        names = [t.name for t in tools]
        self.assertEqual(len(names), 16)
        self.assertIn("get_market_status", names)
        self.assertIn("get_today_share_prices", names)
        self.assertIn("get_trade_summary", names)
        self.assertIn("get_announcements", names)
        tech = [t for t in tools if t.name == "get_technical_indicators"][0]
        self.assertIn("source", tech.inputSchema["properties"])

    def test_ok_path_returns_text_content(self):
        fake = ({"status": "Market Open", "is_open": True}, None)
        with patch.object(server, "get_market_status", return_value=fake):
            result = asyncio.run(server.call_tool("get_market_status", {}))
        payload = json.loads(result[0].text)
        self.assertEqual(payload["status"], "Market Open")

    def test_error_path_raises_tool_error(self):
        # mcp 1.12 dispatcher converts ToolError -> isError=True result
        with self.assertRaises(server.ToolError) as ctx:
            asyncio.run(server.call_tool("get_stock_price", {"symbol": ""}))
        self.assertIn("symbol is required", str(ctx.exception))

    def test_unknown_tool_raises_tool_error(self):
        with self.assertRaises(server.ToolError):
            asyncio.run(server.call_tool("nope_tool", {}))

    def test_data_layer_error_propagates_as_tool_error(self):
        with patch.object(server, "get_market_summary", return_value=(None, "boom")):
            with self.assertRaises(server.ToolError) as ctx:
                asyncio.run(server.call_tool("get_market_summary", {}))
        self.assertIn("boom", str(ctx.exception))

    def test_limit_clamped(self):
        calls = []

        def fake_top(limit=10):
            calls.append(limit)
            return ([], None)

        with patch.object(server, "get_top_gainers", side_effect=fake_top):
            asyncio.run(server.call_tool("get_top_gainers", {"limit": 9999}))
            asyncio.run(server.call_tool("get_top_gainers", {"limit": -3}))
        self.assertEqual(calls, [50, 1])


if __name__ == "__main__":
    unittest.main()
