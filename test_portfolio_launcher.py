import tempfile
import unittest
from unittest.mock import Mock, patch

import portfolio_launcher as launcher


class LauncherTests(unittest.TestCase):
    def test_period_is_carried_from_public_site_to_local_calculation(self):
        with patch.object(launcher, "launch") as launch:
            launcher.main(["invest-portfolio://sync?period=3m"])
            launch.assert_called_once_with(period="3m")
        with patch.object(launcher, "service_ready", return_value=True), patch.object(launcher.webbrowser, "open") as open_page:
            launcher.launch(period="3m")
            open_page.assert_called_once_with(launcher.LOCAL_URL + "&period=3m")
        for url in ("invest-portfolio://sync?period=2y", "invest-portfolio://sync?period=3m&command=other", "invest-portfolio://sync?period=3m&period=all"):
            with self.assertRaises(ValueError):
                launcher.main([url])

    def test_existing_service_is_reused(self):
        with patch.object(launcher, "service_ready", return_value=True), \
                patch.object(launcher.subprocess, "Popen") as start, \
                patch.object(launcher.webbrowser, "open") as open_page:
            launcher.launch()
        start.assert_not_called()
        open_page.assert_called_once_with(launcher.LOCAL_URL)

    def test_stopped_service_starts_hidden_before_page_opens(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(launcher.tempfile, "gettempdir", return_value=directory), \
                patch.object(launcher, "service_ready", side_effect=[False, False, True]), \
                patch.object(launcher.subprocess, "Popen", return_value=Mock(poll=lambda: None)) as start, \
                patch.object(launcher.time, "sleep"), \
                patch.object(launcher.webbrowser, "open") as open_page:
            launcher.launch()
        self.assertIn("--no-browser", start.call_args.args[0])
        self.assertEqual(start.call_args.kwargs["creationflags"], launcher.subprocess.CREATE_NO_WINDOW)
        open_page.assert_called_once_with(launcher.LOCAL_URL)

    def test_failed_service_does_not_open_a_broken_page(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(launcher.tempfile, "gettempdir", return_value=directory), \
                patch.object(launcher, "service_ready", return_value=False), \
                patch.object(launcher.subprocess, "Popen", return_value=Mock(poll=lambda: 1)), \
                patch.object(launcher.webbrowser, "open") as open_page:
            with self.assertRaisesRegex(RuntimeError, "启动失败"):
                launcher.launch()
        open_page.assert_not_called()

    def test_protocol_only_accepts_fixed_sync_action(self):
        with patch.object(launcher, "launch") as launch, patch.object(launcher, "install_protocol") as install:
            for arguments in (["https://example.com"], ["invest-portfolio://sync?command=other"], ["--install", "extra"]):
                with self.assertRaises(ValueError):
                    launcher.main(arguments)
            launch.assert_not_called()
            install.assert_not_called()
            launcher.main(["invest-portfolio://sync"])
            launch.assert_called_once()


if __name__ == "__main__":
    unittest.main()
