import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import server
from webull.core.exception.exceptions import ClientException, ServerException


class WebullConnectionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.token_path = self.root / ".webull-token" / "token.txt"
        self.token_path.parent.mkdir()
        self.api = Mock()
        self.api.get_token.return_value = "saved-token"
        self.api.get_token_dir.return_value = str(self.token_path.parent)
        self.trade = Mock()
        self.trade.account_v2.client = self.api
        patches = [
            patch.object(server, "ROOT", self.root),
            patch.object(server, "trade_client", self.trade),
            patch.object(server, "POSITIONS_CACHE", self.root / "positions.json"),
            patch.object(server, "COST_BASELINE", self.root / "baseline.json"),
            patch.object(server, "ApiClient", return_value=self.api),
            patch.object(server, "TradeClient", return_value=self.trade),
            patch.dict(os.environ, WEBULL_APP_KEY="test-key", WEBULL_APP_SECRET="test-secret"),
        ]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)

    def save_token(self, seconds_remaining):
        expires = int((time.time() + seconds_remaining) * 1000)
        self.token_path.write_text(f"saved-token\n{expires}\nNORMAL\n", encoding="utf-8")

    def test_valid_connection_is_reused(self):
        self.save_token(86400)
        self.assertIs(server.get_trade_client(), self.trade)
        server.TradeClient.assert_not_called()

    def test_expired_connection_is_recreated(self):
        self.save_token(-1)

        def reconnect(api):
            self.save_token(86400)
            return self.trade

        server.TradeClient.side_effect = reconnect
        self.assertIs(server.get_trade_client(), self.trade)
        self.assertIs(server.get_trade_client(), self.trade)
        server.TradeClient.assert_called_once_with(self.api)
        self.assertEqual(server.ApiClient.call_args.kwargs["token_check_duration_seconds"], 1)

    def test_missing_token_recreates_authenticated_connection(self):
        server.get_trade_client()
        server.TradeClient.assert_called_once()

    def test_invalid_token_file_recreates_connection(self):
        self.token_path.write_text("broken", encoding="utf-8")
        server.get_trade_client()
        server.TradeClient.assert_called_once()

    def test_connection_without_token_authentication_is_reused(self):
        self.api.get_token.return_value = None
        self.assertIs(server.get_trade_client(), self.trade)
        server.TradeClient.assert_not_called()

    def test_pending_authorization_explains_how_to_recover(self):
        self.save_token(-1)
        server.TradeClient.side_effect = ClientException("ERROR_INIT_TOKEN", "PENDING")
        with self.assertRaisesRegex(RuntimeError, "Webull App"):
            server.get_trade_client()
        self.assertIsNone(server.trade_client)

    def test_pending_verification_checks_same_request_without_creating_another(self):
        self.save_token(180)
        self.token_path.write_text(self.token_path.read_text().replace("NORMAL", "PENDING"), encoding="utf-8")
        response = Mock()
        response.json.return_value = {"status": "PENDING"}
        with patch.object(server, "TokenOperation") as operation:
            operation.return_value.check_token.return_value = response
            for _ in range(2):
                with self.assertRaises(server.WebullVerificationRequired):
                    server.get_trade_client()
            self.assertEqual(operation.return_value.check_token.call_count, 2)
        server.TradeClient.assert_not_called()

    def test_app_approval_resumes_connection_automatically(self):
        self.save_token(180)
        self.token_path.write_text(self.token_path.read_text().replace("NORMAL", "PENDING"), encoding="utf-8")
        response = Mock()
        response.json.return_value = {
            "token": "saved-token", "status": "NORMAL", "expires": int((time.time() + 86400) * 1000),
        }
        with patch.object(server, "TokenOperation") as operation:
            operation.return_value.check_token.return_value = response
            self.assertIs(server.get_trade_client(), self.trade)
        self.assertIs(server.get_trade_client(), self.trade)
        server.TradeClient.assert_called_once()
        self.assertIn("NORMAL", self.token_path.read_text())

    def test_waiting_does_not_replace_holdings_or_query_futu(self):
        server.POSITIONS_CACHE.write_text('{"positions":[{"symbol":"KEEP"}]}', encoding="utf-8")
        original = server.POSITIONS_CACHE.read_bytes()
        with patch.object(server, "get_trade_client", side_effect=server.WebullVerificationRequired("Webull App")), \
                patch.object(server, "get_futu_portfolio") as futu:
            result = server.get_webull_positions()
        self.assertEqual(result["sync_state"], "awaiting_webull")
        self.assertEqual(result["positions"], [{"symbol": "KEEP"}])
        self.assertEqual(server.POSITIONS_CACHE.read_bytes(), original)
        futu.assert_not_called()

    def test_revoked_authorization_discards_old_connection(self):
        with patch.object(server, "get_trade_client", side_effect=ServerException("INVALID_TOKEN", http_status=401)):
            result = server.get_webull_positions()
        self.assertEqual(result["sync_state"], "awaiting_webull")
        self.assertIsNone(server.trade_client)

    def test_stock_positions_exclude_options_and_keep_short_sign(self):
        positions = server.normalize_positions([{"positions": [
            {"symbol": "TEST", "quantity": "-1", "last_price": "10", "instrument_type": "EQUITY"},
            {"symbol": "TEST", "quantity": "-1", "last_price": "2", "instrument_type": "OPTION"},
        ]}])
        self.assertEqual(len(positions), 1)
        self.assertEqual(positions[0]["quantity"], "-1")
        self.assertEqual(positions[0]["market_value"], "-10")


if __name__ == "__main__":
    unittest.main()
