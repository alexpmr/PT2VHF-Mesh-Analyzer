"""#247: no Linux o pacote não traz WebView; abrir no navegador é o caminho normal, não um erro."""
import sys
import unittest
from pathlib import Path
from unittest import mock

from mesh_analyzer import app
from mesh_analyzer.desktop import open_desktop_window

ADDRESS = "http://127.0.0.1:8789"


def missing_webview():
    """A exceção real que open_desktop_window levanta quando o pacote não tem WebView."""
    with mock.patch.dict(sys.modules, {"webview": None}):
        try:
            open_desktop_window(ADDRESS, Path("."))
        except RuntimeError as exc:
            return exc
    raise AssertionError("open_desktop_window deveria falhar sem o módulo webview")


class DesktopFailed(unittest.TestCase):
    def run_case(self, exc, platform, open_browser=False):
        opened = []
        with mock.patch.object(app.webbrowser, "open", opened.append):
            with self.assertLogs("pt2vhf.mesh", level="INFO") as logs:
                result = app.desktop_failed(exc, ADDRESS, open_browser, platform=platform)
        return result, opened, logs.records

    def test_linux_package_without_webview_opens_the_browser_without_an_error_trace(self):
        result, opened, records = self.run_case(missing_webview(), "linux")
        self.assertTrue(result)
        self.assertEqual(opened, [ADDRESS])
        self.assertEqual([record.levelname for record in records], ["WARNING"])
        self.assertIsNone(records[0].exc_info)
        self.assertIn(ADDRESS, records[0].getMessage())
        self.assertNotIn("Reinstale", records[0].getMessage())

    def test_browser_that_was_already_opened_is_not_opened_again(self):
        result, opened, _ = self.run_case(missing_webview(), "linux", open_browser=True)
        self.assertTrue(result)
        self.assertEqual(opened, [])

    def test_any_other_window_failure_on_linux_is_still_reported_as_an_error(self):
        result, opened, records = self.run_case(RuntimeError("falha ao criar a janela"), "linux")
        self.assertTrue(result)
        self.assertEqual(opened, [ADDRESS])
        self.assertEqual([record.levelname for record in records], ["ERROR", "WARNING"])
        self.assertIsNotNone(records[0].exc_info)

    def test_on_windows_and_macos_a_missing_webview_is_an_error_and_is_not_swallowed(self):
        for platform in ("win32", "darwin"):
            result, opened, records = self.run_case(missing_webview(), platform)
            self.assertFalse(result, platform)
            self.assertEqual(opened, [], platform)
            self.assertEqual([record.levelname for record in records], ["ERROR"], platform)
            self.assertIsNotNone(records[0].exc_info, platform)


if __name__ == "__main__":
    unittest.main()
