import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import server


class BrokerSyncTests(unittest.TestCase):
    def test_both_brokers_start_before_either_finishes(self):
        started = threading.Barrier(2, timeout=3)

        def webull():
            started.wait()
            return {"positions": [], "sync_state": "ready", "webull_source": "live"}

        def futu():
            started.wait()
            return {"futu_positions": [], "futu_source": "live", "futu_sync_state": "ready"}

        with patch.object(server, "get_webull_positions", side_effect=webull), \
                patch.object(server, "get_futu_positions", side_effect=futu):
            result = server.get_positions()
        self.assertEqual(result["webull_source"], "live")
        self.assertEqual(result["futu_source"], "live")

    def test_futu_completes_while_webull_awaits_verification(self):
        with patch.object(server, "get_webull_positions", return_value={
            "sync_state": "awaiting_webull", "positions": [{"symbol": "KEEP"}],
        }), patch.object(server, "get_futu_positions", return_value={
            "futu_source": "live", "futu_positions": [{"symbol": "NEW"}],
        }) as futu:
            result = server.get_positions()
        futu.assert_called_once()
        self.assertEqual(result["sync_state"], "awaiting_webull")
        self.assertEqual(result["futu_source"], "live")
        self.assertEqual(result["positions"], [{"symbol": "KEEP"}])
        self.assertEqual(result["futu_positions"], [{"symbol": "NEW"}])

    def test_webull_failure_without_cache_still_returns_futu_data(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(server, "POSITIONS_CACHE", Path(directory) / "positions.json"), \
                patch.object(server, "get_trade_client", side_effect=RuntimeError("offline")), \
                patch.object(server, "get_futu_positions", return_value={"futu_source": "live", "futu_positions": []}):
            result = server.get_positions()
        self.assertEqual(result["sync_state"], "failed")
        self.assertEqual(result["webull_source"], "unavailable")
        self.assertNotIn("positions", result)
        self.assertEqual(result["futu_source"], "live")

    def test_futu_login_wait_keeps_cached_data(self):
        with patch.object(server, "get_futu_portfolio_live", side_effect=server.FutuVerificationRequired("请登录")), \
                patch.object(server, "get_futu_cached_portfolio", return_value=([{"symbol": "KEEP"}], "10")):
            result = server.get_futu_positions()
        self.assertEqual(result["futu_sync_state"], "awaiting_futu")
        self.assertEqual(result["futu_source"], "snapshot")
        self.assertEqual(result["futu_positions"], [{"symbol": "KEEP"}])

    def test_futu_error_keeps_webull_success(self):
        with patch.object(server, "get_webull_positions", return_value={"webull_source": "live", "positions": []}), \
                patch.object(server, "get_futu_portfolio_live", side_effect=RuntimeError("offline")), \
                patch.object(server, "get_futu_cached_portfolio", return_value=([], "0")):
            result = server.get_positions()
        self.assertEqual(result["webull_source"], "live")
        self.assertEqual(result["futu_sync_state"], "failed")
        self.assertIn("offline", result["futu_warning"])

    def test_installed_opend_starts_once_and_remote_host_does_not_start_it(self):
        with tempfile.TemporaryDirectory() as directory:
            executable = Path(directory) / "Futu_OpenD" / "Futu_OpenD.exe"
            executable.parent.mkdir()
            executable.touch()
            with patch.dict(os.environ, APPDATA=directory), \
                    patch.object(server, "futu_opend_process", None), \
                    patch.object(server.subprocess, "Popen", return_value=Mock(poll=lambda: None)) as start:
                self.assertFalse(server.start_futu_opend("remote.example"))
                start.assert_not_called()
                self.assertTrue(server.start_futu_opend("127.0.0.1"))
                self.assertTrue(server.start_futu_opend("127.0.0.1"))
                start.assert_called_once_with([str(executable)], cwd=executable.parent)


if __name__ == "__main__":
    unittest.main()
