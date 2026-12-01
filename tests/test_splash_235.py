"""#235: abertura igual à do SDR Tool, sem contador e com Fechar centralizado embaixo;
busca automática de versão nova opcional, como no SDR Tool 1.0.10."""
import hashlib
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "mesh_analyzer" / "ui.html").read_text(encoding="utf-8")


class SplashTests(unittest.TestCase):
    def box(self):
        start = HTML.index('<div id="officialSiteNotice"')
        return HTML[start:HTML.index('<div id="whatsNewDialog"', start)]

    def test_banner_is_the_sdr_tool_image(self):
        from mesh_analyzer.branding import BANNER, BANNER_SHA256, welcome_banner_data_uri
        self.assertEqual(hashlib.sha256(BANNER.read_bytes()).hexdigest(), BANNER_SHA256)
        self.assertTrue(welcome_banner_data_uri().startswith("data:image/jpeg;base64,/9j/"))
        box = self.box()
        self.assertIn('src="__PT2VHF_WELCOME_BANNER__"', box)
        self.assertIn('href="https://www.pt2vhf.com"', box)  # banner inteiro clicável
        self.assertIn('id="welcomeBannerMissing"', box)  # texto de reserva

    def test_no_countdown_and_centered_close_button(self):
        box = self.box()
        self.assertNotIn("<progress", box)
        self.assertNotIn("⏱", box)
        notice_js = HTML[HTML.index("const OFFICIAL_NOTICE_TRANSLATIONS="):HTML.index("function notify(")]
        self.assertNotIn("setInterval", notice_js.split("function officialSiteNoticeOpen")[0])
        self.assertIn('<div class="actions"><button type="button" id="officialSiteNoticeClose">Fechar</button></div>', box)
        self.assertIn("#officialSiteNotice .actions{display:flex;justify-content:center}", HTML)
        # O banner vem antes do botão: Fechar fica embaixo.
        self.assertLess(box.index('id="welcomeBanner"'), box.index('id="officialSiteNoticeClose"'))

    def test_footer_shows_app_name_and_version(self):
        self.assertIn("$('welcomeAppName').textContent='PT2VHF Mesh Analyzer '", HTML)

    def test_banner_bundled_in_every_package(self):
        workflow = (ROOT / ".github" / "workflows" / "windows.yml").read_text(encoding="utf-8")
        self.assertEqual(workflow.count("branding/welcome-banner.jpg"), 3)
        self.assertEqual((ROOT / "build_windows.ps1").read_text(encoding="utf-8").count("welcome-banner.jpg"), 2)
        self.assertIn("branding/welcome-banner.jpg", (ROOT / "Dockerfile").read_text(encoding="utf-8"))


class CheckUpdatesSettingTests(unittest.TestCase):
    def test_default_on_and_validated(self):
        from mesh_analyzer.database import Database
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "t.db")
            try:
                self.assertIs(db.system_settings()["check_updates"], True)
                db.set_system_settings({"check_updates": False})
                self.assertIs(db.system_settings()["check_updates"], False)
                with self.assertRaises(ValueError):
                    db.set_system_settings({"check_updates": 1})
            finally:
                db.close()

    def test_off_skips_automatic_check_but_manual_still_works(self):
        from unittest import mock
        from mesh_analyzer.app import ReleaseMonitor
        db = mock.Mock()
        db.system_settings.return_value = {"update_minutes": 15, "check_updates": False, "auto_update": True}
        monitor = ReleaseMonitor(db)
        calls = []
        monitor.check = lambda force=False: calls.append(force)
        monitor._wake.wait = lambda timeout=None: monitor._stop.set() or True
        monitor._loop()
        self.assertEqual(calls, [])
        status = monitor.status()
        self.assertIs(status["check_updates"], False)
        self.assertIsNone(status["next_check"])
        with mock.patch("mesh_analyzer.app.latest_release", return_value={"latest": "9.9.9", "available": True}):
            self.assertEqual(ReleaseMonitor(db).check(force=True)["latest"], "9.9.9")

    def test_ui_toggle(self):
        self.assertIn('id="systemCheckUpdates" checked', HTML)
        self.assertIn("api('/api/system/settings',{check_updates:on})", HTML)


if __name__ == "__main__":
    unittest.main()
