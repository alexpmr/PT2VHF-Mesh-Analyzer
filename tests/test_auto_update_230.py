"""#230: OTA automático (baixa, confere, fecha, instala e reabre) e tela de abertura."""
import json
import tempfile
import unittest
from pathlib import Path

from mesh_analyzer.updater import AutoUpdater, RETRY_FAIL_S, whats_new

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "mesh_analyzer" / "ui.html").read_text(encoding="utf-8")


class FakeMonitor:
    def __init__(self, latest="9.9.9", available=True, current="0.6.65"):
        self.info = {"current": current, "latest": latest, "available": available, "error": None}

    def status(self):
        return dict(self.info)


class FakeManager:
    def __init__(self, profile):
        self.profile = Path(profile)
        self.phase = "idle"
        self.version = None
        self.error = None
        self.started = []
        self.launched = 0
        self.fail_launch = None
        self.logged = []

    def status(self):
        return {"phase": self.phase, "version": self.version, "error": self.error}

    def start(self, version):
        self.started.append(version)
        self.phase, self.version = "downloading", version

    def launch(self):
        if self.fail_launch:
            raise RuntimeError(self.fail_launch)
        self.launched += 1
        self.phase = "installing"

    def _record_update_error(self, phase, message):
        self.logged.append((phase, message))


class AutoUpdaterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.now = [1_000_000.0]
        self.busy = [None]
        self.enabled = [True]
        self.shutdowns = []
        self.manager = FakeManager(self.tmp.name)
        self.monitor = FakeMonitor()

    def auto(self):
        a = AutoUpdater(self.manager, self.monitor, enabled=lambda: self.enabled[0],
                        busy_reason=lambda: self.busy[0], direct=lambda: True,
                        shutdown=lambda: self.shutdowns.append(1), clock=lambda: self.now[0])
        return a

    def test_downloads_verifies_then_installs_and_closes(self):
        a = self.auto()
        a.tick()
        self.assertEqual(self.manager.started, ["9.9.9"])
        self.assertEqual(a.status()["state"], "downloading")
        a.tick()  # download em andamento: não começa outro
        self.assertEqual(self.manager.started, ["9.9.9"])
        self.manager.phase = "verified"
        a.tick()
        self.assertEqual(self.manager.launched, 1)
        self.assertEqual(a.status()["state"], "installing")

    def test_install_deferred_while_busy(self):
        a = self.auto()
        a.tick()
        self.manager.phase = "verified"
        self.busy[0] = "gravação de firmware em andamento"
        a.tick()
        self.assertEqual(self.manager.launched, 0)
        st = a.status()
        self.assertEqual(st["state"], "deferred")
        self.assertIn("firmware", st["detail"])
        self.busy[0] = None
        a.tick()
        self.assertEqual(self.manager.launched, 1)

    def test_failed_download_waits_before_retrying_same_version(self):
        a = self.auto()
        a.tick()
        self.manager.phase, self.manager.error = "error", "SHA256 divergente"
        a.tick()
        self.assertEqual(a.status()["state"], "waiting_retry")
        self.assertEqual(a.status()["failed_version"], "9.9.9")
        self.manager.phase = "idle"
        self.now[0] += RETRY_FAIL_S - 60
        a.tick()
        self.assertEqual(self.manager.started, ["9.9.9"])  # sem laço
        self.now[0] += 120
        a.tick()
        self.assertEqual(self.manager.started, ["9.9.9", "9.9.9"])

    def test_newer_version_is_not_blocked_by_old_failure(self):
        a = self.auto()
        a.record_failure("9.9.8", "falhou")
        a.tick()
        self.assertEqual(self.manager.started, ["9.9.9"])

    def test_launch_failure_keeps_app_running_and_backs_off(self):
        a = self.auto()
        a.tick()
        self.manager.phase = "verified"
        self.manager.fail_launch = "Atualizador externo não confirmou inicialização"
        a.tick()
        self.assertEqual(self.shutdowns, [])
        self.assertEqual(a.status()["state"], "waiting_retry")
        self.assertTrue(self.manager.logged)

    def test_runner_failure_from_previous_run_prevents_loop(self):
        (Path(self.tmp.name) / "update_complete.json").write_text(json.dumps({
            "version": "9.9.9", "status": "failed", "error": "Setup failed: exit code 2",
            "updated_at": int(self.now[0]) - 30}), encoding="utf-8")
        a = self.auto()
        a.tick()
        self.assertEqual(self.manager.started, [])
        self.assertEqual(a.status()["state"], "waiting_retry")

    def test_off_and_manual_platforms_do_nothing(self):
        self.enabled[0] = False
        a = self.auto()
        a.tick()
        self.assertEqual(a.status()["state"], "off")
        self.enabled[0] = True
        a.direct = lambda: False  # Linux, macOS, container, código-fonte
        a.tick()
        self.assertEqual(a.status()["state"], "manual")
        self.assertEqual(self.manager.started, [])

    def test_user_started_download_is_installed_by_the_ui(self):
        a = self.auto()
        self.manager.phase, self.manager.version = "verified", "9.9.9"
        a.tick()
        self.assertEqual(self.manager.launched, 0)
        self.assertEqual(a.status()["state"], "manual_download")

    def test_nothing_available(self):
        self.monitor.info["available"] = False
        a = self.auto()
        a.tick()
        self.assertEqual(a.status()["state"], "idle")
        self.assertEqual(self.manager.started, [])


class SettingsTests(unittest.TestCase):
    def test_auto_update_defaults_on_and_validates(self):
        from mesh_analyzer.database import Database
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "t.db")
            try:
                self.assertIs(db.system_settings()["auto_update"], True)
                db.set_system_settings({"auto_update": False})
                self.assertIs(db.system_settings()["auto_update"], False)
                with self.assertRaises(ValueError):
                    db.set_system_settings({"auto_update": "sim"})
            finally:
                db.close()


class WhatsNewTests(unittest.TestCase):
    def test_reads_current_version_from_changelog(self):
        from mesh_analyzer import __version__
        info = whats_new(__version__)
        self.assertIsNotNone(info, "CHANGELOG.md precisa ter a seção da versão atual")
        self.assertEqual(info["version"], __version__)
        self.assertTrue(info["title"])
        self.assertNotIn("**", info["notes"])
        self.assertNotIn("# v", info["notes"])

    def test_missing_version_or_file(self):
        self.assertIsNone(whats_new("0.0.1"))
        self.assertIsNone(whats_new("0.6.65", path="/nao/existe.md"))

    def test_changelog_bundled_in_every_package(self):
        workflow = (ROOT / ".github" / "workflows" / "windows.yml").read_text(encoding="utf-8")
        self.assertEqual(workflow.count("--add-data 'CHANGELOG.md"), 3)
        self.assertEqual((ROOT / "build_windows.ps1").read_text(encoding="utf-8").count("CHANGELOG.md"), 2)
        self.assertIn("CHANGELOG.md", (ROOT / "Dockerfile").read_text(encoding="utf-8"))


class StartupUiTests(unittest.TestCase):
    def test_welcome_then_whats_new_once_then_update(self):
        self.assertIn('src="__PT2VHF_WELCOME_BANNER__"', HTML)
        self.assertIn("welcomeDone=true;showWhatsNewOnce();", HTML)
        self.assertIn("api('/api/whats-new/ack',{})", HTML)
        self.assertIn("if(result.data&&(!result.seen||installedNotice)){", HTML)

    def test_auto_update_toggle_and_states(self):
        self.assertIn('id="systemAutoUpdate" checked> Atualizar automaticamente, sem perguntar (recomendado)', HTML)
        self.assertIn("api('/api/system/settings',{auto_update:on})", HTML)
        self.assertIn("if(autoUpdateHandles(info))return;", HTML)
        self.assertIn("label=t('Atualizando para')+' '+info.latest+'…'+pct", HTML)
        self.assertIn("label=t('Atualização automática falhou · clique para tentar')", HTML)


if __name__ == "__main__":
    unittest.main()
