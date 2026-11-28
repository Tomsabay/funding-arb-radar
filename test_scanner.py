import os
import tempfile
import unittest

import mcp_server
import scanner
import server


class TestFundingArbRadar(unittest.TestCase):
    def test_mcp_initialize_and_tools_list(self):
        init = mcp_server.handle_rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        self.assertEqual(init["result"]["serverInfo"]["name"], "funding-arb-radar")
        tools = mcp_server.handle_rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        names = [t["name"] for t in tools["result"]["tools"]]
        self.assertIn("scan_funding_arb", names)
        self.assertIn("scan_polymarket_top", names)
    def test_normalize_symbol(self):
        self.assertEqual(scanner.normalize_symbol("BTCUSDT"), "BTC")
        self.assertEqual(scanner.normalize_symbol("BLUR_USDT"), "BLUR")
        self.assertEqual(scanner.normalize_symbol("ETH-USDT-SWAP"), "ETH")
        self.assertEqual(scanner.normalize_symbol("kLUNC"), "1000LUNC")
        self.assertEqual(scanner.normalize_symbol("kPEPE"), "1000PEPE")

    def test_rate_to_apr(self):
        # 0.01% per 8h -> 0.0001 * 3 * 365 * 100 = 10.95%
        self.assertAlmostEqual(scanner.rate_to_apr(0.0001, 8.0), 10.95, places=2)
        # -0.1% per 1h -> -0.001 * 24 * 365 * 100 = -876.0%
        self.assertAlmostEqual(scanner.rate_to_apr(-0.001, 1.0), -876.0, places=2)

    def test_compute_arb_opportunities_filters_unit_mismatch(self):
        quotes = [
            {"exchange": "Hyperliquid", "raw_symbol": "BLUR", "symbol": "BLUR", "funding_rate": -0.001, "interval_h": 1.0, "apr": -876.0, "mark_px": 0.20, "oi_usd": 1_500_000},
            {"exchange": "Binance", "raw_symbol": "BLURUSDT", "symbol": "BLUR", "funding_rate": 0.0001, "interval_h": 8.0, "apr": 10.95, "mark_px": 0.201, "oi_usd": 0},
            # Unit mismatch should be skipped (1000x price difference)
            {"exchange": "Gate", "raw_symbol": "PEPE_USDT", "symbol": "PEPE", "funding_rate": 0.001, "interval_h": 8.0, "apr": 109.5, "mark_px": 0.00001, "oi_usd": 500_000},
            {"exchange": "Binance", "raw_symbol": "PEPEUSDT", "symbol": "PEPE", "funding_rate": -0.001, "interval_h": 8.0, "apr": -109.5, "mark_px": 0.01, "oi_usd": 500_000},
        ]
        arbs = scanner.compute_arb_opportunities(quotes, min_abs_apr=15.0)
        self.assertEqual(len(arbs), 1)
        self.assertEqual(arbs[0]["symbol"], "BLUR")
        self.assertEqual(arbs[0]["long_exchange"], "Hyperliquid")
        self.assertEqual(arbs[0]["short_exchange"], "Binance")
        self.assertAlmostEqual(arbs[0]["net_apr"], 886.95, places=2)

    def test_xunhu_sign_and_order_fulfillment(self):
        params = {"appid": "123", "total_fee": "9.90", "trade_order_id": "ARB1", "hash": "ignore_me"}
        sig1 = server.xunhu_sign(params, "secret")
        sig2 = server.xunhu_sign({"trade_order_id": "ARB1", "appid": "123", "total_fee": "9.90"}, "secret")
        self.assertEqual(sig1, sig2)

        with tempfile.TemporaryDirectory() as td:
            db_path = os.path.join(td, "test.db")
            server.init_db(db_path)
            order = server.create_order_record("source_kit", db_path)
            self.assertEqual(server.check_order_status(order["trade_no"], db_path)["status"], "pending")
            fulfilled = server.fulfill_order(order["trade_no"], "XH999", db_path)
            self.assertIsNotNone(fulfilled)
            self.assertEqual(fulfilled["status"], "paid")
            self.assertTrue(fulfilled["license_key"].startswith("FARB-"))
            self.assertTrue(server.validate_download_token(fulfilled["download_token"], db_path))
            lic = server.verify_license(fulfilled["license_key"], db_path)
            self.assertIsNotNone(lic)
            self.assertEqual(lic["plan"], "source_kit")


if __name__ == "__main__":
    unittest.main()
