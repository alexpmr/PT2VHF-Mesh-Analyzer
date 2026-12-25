"""#276: atualização automática (OTA) no padrão do PT2VHF SAT Tool v1.10.2."""
import hashlib
import http.server
import json
import os
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from mesh_analyzer import updater
from mesh_analyzer.updater import AutoUpdater, UpdateManager

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "mesh_analyzer" / "ui.html").read_text(encoding="utf-8")
HELPER = ROOT / "windows" / "apply-update.ps1"
ISS = (ROOT / "windows" / "installer.iss").read_text(encoding="utf-8")
WORKFLOW = (ROOT / ".github" / "workflows" / "windows.yml").read_text(encoding="utf-8")


class _Handler(http.server.BaseHTTPRequestHandler):
    routes = {}

    def do_GET(self):
        status, headers, body = self.routes[self.path]
        self.send_response(status)
        for k, v in headers.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class LocalServer:
    def __enter__(self):
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = "http://127.0.0.1:%d" % self.server.server_address[1]
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()


class ManifestTest(unittest.TestCase):
    def test_manifest_refuses_redirect(self):
        _Handler.routes = {"/m": (302, {"Location": "/x"}, b""), "/x": (200, {}, b"{}")}
        with LocalServer() as s:
            with self.assertRaisesRegex(ValueError, "Redirecionamento"):
                updater.fetch_manifest(s.base + "/m")

    def test_manifest_refuses_more_than_2_mb(self):
        import io
        big = io.BytesIO(b"{" + b" " * (updater.MAX_MANIFEST_BYTES + 10) + b"}")
        with mock.patch.object(updater, "open_no_redirect", return_value=big):
            with self.assertRaisesRegex(ValueError, "limite"):
                updater.fetch_manifest("https://www.pt2vhf.com/update.php?product=mesh")

    def test_manifest_uses_updater_user_agent(self):
        seen = {}

        class Capture(_Handler):
            def do_GET(self):
                seen["ua"] = self.headers.get("User-Agent")
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"schema":1}')
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Capture)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            data = updater.fetch_manifest("http://127.0.0.1:%d/m" % server.server_address[1])
        finally:
            server.shutdown()
            server.server_close()
        self.assertEqual(data, {"schema": 1})
        self.assertEqual(seen["ua"], "PT2VHF-Mesh-Analyzer-updater")


class DownloadTest(unittest.TestCase):
    def setUp(self):
        self.body = b"MZ" + os.urandom(5000)
        self.sha = hashlib.sha256(self.body).hexdigest()
        self.folder = Path(tempfile.mkdtemp())

    def test_download_refuses_redirect(self):
        _Handler.routes = {"/p": (302, {"Location": "/q"}, b""), "/q": (200, {}, self.body)}
        with LocalServer() as s:
            with self.assertRaisesRegex(ValueError, "Redirecionamento"):
                updater.stream_verified(s.base + "/p", self.folder / "p.exe", self.sha, len(self.body))
        self.assertFalse((self.folder / "p.exe").exists())

    def test_download_refuses_size_different_from_manifest(self):
        _Handler.routes = {"/p": (200, {"Content-Length": str(len(self.body))}, self.body)}
        with LocalServer() as s:
            with self.assertRaisesRegex(ValueError, "Tamanho"):
                updater.stream_verified(s.base + "/p", self.folder / "p.exe", self.sha, len(self.body) + 1)
        self.assertFalse((self.folder / "p.exe").exists())

    def test_download_ok_when_size_and_sha_match(self):
        _Handler.routes = {"/p": (200, {"Content-Length": str(len(self.body))}, self.body)}
        with LocalServer() as s:
            updater.stream_verified(s.base + "/p", self.folder / "p.exe", self.sha, len(self.body))
        self.assertEqual((self.folder / "p.exe").read_bytes(), self.body)


class HelperLaunchTest(unittest.TestCase):
    def test_command_line_matches_sat_pattern(self):
        args = updater.update_script_args(Path("C:/t/apply-update.ps1"), pid=42, package=Path("C:/t/S.exe"),
                                          destination=Path("C:/App"), exe=Path("C:/App/PT2VHF-Mesh-Analyzer.exe"),
                                          portable=False, version="1.2.3")
        self.assertTrue(args[0].lower().endswith(r"system32\windowspowershell\v1.0\powershell.exe"))
        self.assertEqual(args[1:7], ["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                                     str(Path("C:/t/apply-update.ps1"))])
        self.assertEqual(args[7:], ["-WaitPid", "42", "-Package", str(Path("C:/t/S.exe")),
                                    "-Destination", str(Path("C:/App")),
                                    "-Executable", str(Path("C:/App/PT2VHF-Mesh-Analyzer.exe")),
                                    "-Mode", "Setup", "-Version", "1.2.3"])

    def test_hidden_console_flags_never_detached(self):
        flags = updater.helper_creation_flags(True)
        self.assertTrue(flags & 0x08000000)   # CREATE_NO_WINDOW
        self.assertTrue(flags & 0x00000200)   # CREATE_NEW_PROCESS_GROUP
        self.assertTrue(flags & 0x01000000)   # CREATE_BREAKAWAY_FROM_JOB
        self.assertFalse(flags & 0x00000008)  # DETACHED_PROCESS
        self.assertFalse(updater.helper_creation_flags(False) & 0x01000000)

    def test_retries_without_breakaway_and_writes_output_in_temp(self):
        temp = Path(tempfile.mkdtemp())
        calls = []

        class Proc:
            pid = 77

        def popen(args, creationflags, **kw):
            calls.append((creationflags, kw))
            if len(calls) == 1:
                raise OSError("job")
            return Proc()
        pid = updater.start_update_helper(["x"], temp, temp_dir=temp, popen=popen)
        self.assertEqual(pid, 77)
        self.assertTrue(calls[0][0] & 0x01000000)
        self.assertFalse(calls[1][0] & 0x01000000)
        self.assertIs(calls[1][1]["stdin"], subprocess.DEVNULL)
        self.assertTrue((temp / "PT2VHF-Mesh-Analyzer-update-helper.out").exists())
        env = calls[1][1]["env"]
        self.assertEqual(env.get("PYINSTALLER_RESET_ENVIRONMENT"), "1")


class PendingAndResultTest(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp())

    def test_result_is_read_once(self):
        (self.temp / "PT2VHF-Mesh-Analyzer-update-result.txt").write_text("erro\n1.2.3\nInstalador terminou com codigo 5\n",
                                                                          encoding="utf-8-sig")
        self.assertEqual(updater.read_update_result(self.temp), ("erro", "1.2.3", "Instalador terminou com codigo 5"))
        self.assertIsNone(updater.read_update_result(self.temp))

    def test_pending_without_result_shows_last_8_log_lines(self):
        updater.mark_update_pending("1.2.3", self.temp)
        (self.temp / "PT2VHF-Mesh-Analyzer-update-helper.log").write_text(
            "\n".join("linha %d" % i for i in range(20)), encoding="utf-8")
        target, lines = updater.check_pending_update("1.2.2", self.temp)
        self.assertEqual(target, "1.2.3")
        self.assertEqual(lines, ["linha %d" % i for i in range(12, 20)])
        self.assertIsNone(updater.check_pending_update("1.2.2", self.temp))

    def test_pending_ignored_when_version_is_running_or_older_than_2_days(self):
        updater.mark_update_pending("1.2.3", self.temp)
        self.assertIsNone(updater.check_pending_update("1.2.3", self.temp))
        updater.mark_update_pending("1.2.3", self.temp)
        old = json.loads((self.temp / updater.PENDING_FILE).read_text(encoding="utf-8"))
        old["at"] = time.time() - 3 * 86400
        (self.temp / updater.PENDING_FILE).write_text(json.dumps(old), encoding="utf-8")
        self.assertIsNone(updater.check_pending_update("1.2.2", self.temp))


class FakeMonitor:
    def __init__(self, current="0.7.8"):
        self.current = current
        self._result = None

    def status(self):
        return {"current": self.current, "latest": None, "available": False, "error": None}


class NoticeTest(unittest.TestCase):
    def setUp(self):
        self.profile = Path(tempfile.mkdtemp())
        self.temp = Path(tempfile.mkdtemp())

    def manager(self, current="0.7.8"):
        return UpdateManager(self.profile, FakeMonitor(current), executable=self.profile / "x.exe",
                             temp_dir=self.temp)

    def test_ok_result_becomes_installed_notice(self):
        (self.temp / updater.RESULT_FILE).write_text("ok\n0.7.8\nAtualizado para a versao 0.7.8.\n", encoding="utf-8")
        notice = self.manager().notice()["notice"]
        self.assertEqual((notice["status"], notice["version"]), ("installed", "0.7.8"))

    def test_error_result_gives_exact_reason_and_manual_link(self):
        (self.temp / updater.RESULT_FILE).write_text("erro\n0.7.9\nInstalador terminou com codigo 5 (arquivo em uso)\n",
                                                     encoding="utf-8")
        notice = self.manager().notice()["notice"]
        self.assertEqual(notice["status"], "failed")
        self.assertIn("codigo 5", notice["error"])
        self.assertEqual(notice["manual_url"], "https://www.pt2vhf.com/mesh")

    def test_error_result_blocks_same_version_for_6_hours(self):
        (self.temp / updater.RESULT_FILE).write_text("erro\n0.7.9\nfalhou\n", encoding="utf-8")
        auto = AutoUpdater(self.manager(), FakeMonitor(), enabled=lambda: True, busy_reason=lambda: "",
                           direct=lambda: True)
        self.assertEqual(auto.failed()["version"], "0.7.9")

    def test_pending_without_result_shows_helper_log(self):
        updater.mark_update_pending("0.7.9", self.temp)
        (self.temp / updater.HELPER_LOG).write_text("a\nb\nresultado: ?\n", encoding="utf-8")
        notice = self.manager().notice()["notice"]
        self.assertEqual(notice["status"], "failed")
        self.assertIn("resultado: ?", notice["error"])

    def test_legacy_runner_notice_still_shown(self):
        # Quem vem da 0.7.7 é atualizado pelo atualizador antigo, que grava update_complete.json no perfil.
        (self.profile / "update_complete.json").write_text(json.dumps({"version": "0.7.8", "status": "installed"}),
                                                          encoding="utf-8")
        self.assertEqual(self.manager().notice()["notice"]["status"], "installed")


class AutoUpdaterTimingTest(unittest.TestCase):
    def test_busy_keeps_the_short_retry_of_252(self):
        auto = AutoUpdater(mock.Mock(profile=Path(tempfile.mkdtemp()), last_result=None, last_pending=None),
                           FakeMonitor(), enabled=lambda: True, busy_reason=lambda: "", direct=lambda: True)
        auto._state = "deferred"
        self.assertEqual(auto.interval(), 2)
        auto._state = "idle"
        self.assertEqual(auto.interval(), AutoUpdater.TICK_S)


class MonitorTest(unittest.TestCase):
    def _monitor(self):
        from mesh_analyzer import app
        db = mock.Mock()
        db.system_settings.return_value = {"update_minutes": 15, "check_updates": True, "auto_update": True}
        return app, app.ReleaseMonitor(db)

    def test_first_check_waits_12_seconds(self):
        app, monitor = self._monitor()
        waits = []
        monitor._wake = mock.Mock(wait=lambda s: waits.append(s), clear=lambda: None)
        with mock.patch.object(monitor, "check"):
            monitor._step()
        self.assertEqual(waits, [12])

    def test_direct_update_only_for_frozen_windows_build(self):
        app, monitor = self._monitor()
        with mock.patch.object(app.os, "name", "nt"), mock.patch.object(app, "in_container", return_value=False):
            with mock.patch.object(app.sys, "frozen", False, create=True):
                self.assertFalse(monitor.status()["direct_update"])
            with mock.patch.object(app.sys, "frozen", True, create=True):
                self.assertTrue(monitor.status()["direct_update"])

    def test_latest_release_requires_greater_version_and_positive_size(self):
        from mesh_analyzer import app, __version__
        name = updater.release_assets("99.0.0")["setup"]
        item = {"name": name, "url": updater.RELEASE_BASE + name, "sha256": "a" * 64, "size": 0}
        info = {"schema": 1, "source": updater.OFFICIAL_SITE, "product": "mesh", "status": "available",
                "version": "99.0.0", "files": [item]}
        with mock.patch.object(updater, "fetch_manifest", return_value=info):
            with self.assertRaisesRegex(ValueError, "Tamanho"):
                app.latest_release(force=True)
        item["size"] = 10
        info["version"] = __version__
        name = updater.release_assets(__version__)["setup"]
        item.update(name=name, url=updater.RELEASE_BASE + name)
        with mock.patch.object(updater, "fetch_manifest", return_value=info):
            self.assertFalse(app.latest_release(force=True)["available"])


class SelftestTest(unittest.TestCase):
    def test_selftest_request_pops_variables(self):
        env = {"PT2VHF_SELFTEST_OTA": "C:/p/S.exe", "PT2VHF_SELFTEST_OTA_VERSION": "0.7.8",
               "PT2VHF_SELFTEST_OTA_DELAY_MS": "20000", "OTHER": "1"}
        self.assertEqual(updater.selftest_request(env), (Path("C:/p/S.exe"), "0.7.8", 20.0))
        self.assertEqual(env, {"OTHER": "1"})
        self.assertIsNone(updater.selftest_request({}))


class SelftestRunTest(unittest.TestCase):
    def test_selftest_applies_setup_through_ota_path_then_closes(self):
        calls = []
        manager = mock.Mock()
        manager.launch_package.side_effect = lambda *a: calls.append(("launch",) + a)
        updater.run_selftest_ota(manager, lambda: calls.append(("shutdown",)),
                                 (Path("C:/p/S.exe"), "0.7.8", 20.0), sleep=lambda s: calls.append(("sleep", s)))
        self.assertEqual(calls, [("sleep", 20.0), ("launch", Path("C:/p/S.exe"), "setup", "0.7.8"), ("shutdown",)])

    def test_selftest_failure_is_logged_and_app_keeps_running(self):
        manager = mock.Mock()
        manager.launch_package.side_effect = RuntimeError("sem atualizador")
        closed = []
        updater.run_selftest_ota(manager, lambda: closed.append(1), (Path("x.exe"), "1", 0), sleep=lambda s: None)
        self.assertEqual(closed, [])
        manager._record_update_error.assert_called_once()


class MainWiringTest(unittest.TestCase):
    def test_second_copy_exits_without_starting(self):
        from mesh_analyzer import app
        fake = mock.Mock()
        fake.return_value.acquire.return_value = False
        with mock.patch.object(app.os, "name", "nt"), mock.patch.object(app, "in_container", return_value=False), \
                mock.patch("mesh_analyzer.single_instance.SingleInstance", fake), \
                mock.patch("mesh_analyzer.single_instance.hold_running_mutex"), \
                mock.patch.object(app, "run") as run:
            self.assertEqual(app.main([]), 0)
        run.assert_not_called()

    def test_headless_skips_single_instance(self):
        from mesh_analyzer import app
        fake = mock.Mock()
        with mock.patch.object(app.os, "name", "nt"), mock.patch.object(app, "in_container", return_value=False), \
                mock.patch("mesh_analyzer.single_instance.SingleInstance", fake), \
                mock.patch("mesh_analyzer.single_instance.hold_running_mutex"), \
                mock.patch.object(app, "run", return_value=0):
            self.assertEqual(app.main(["--headless"]), 0)
        fake.assert_not_called()

    def test_update_shutdown_forces_exit_after_8_seconds(self):
        source = (ROOT / "mesh_analyzer" / "app.py").read_text(encoding="utf-8")
        region = source[source.index("def update_shutdown_coordinator():"):source.index("def request_restart():")]
        self.assertIn("threading.Timer(8,", region)
        self.assertLess(region.index("threading.Timer(8,"), region.index("clean_up_once()"))


class ProgressTest(unittest.TestCase):
    def test_auto_status_reports_download_percent(self):
        manager = mock.Mock(profile=Path(tempfile.mkdtemp()), last_result=None, last_pending=None)
        manager.status.return_value = {"phase": "downloading", "received": 25, "total": 100}
        auto = AutoUpdater(manager, FakeMonitor(), enabled=lambda: True, busy_reason=lambda: "", direct=lambda: True)
        auto._state = "downloading"
        self.assertEqual(auto.status()["percent"], 25)
        manager.status.return_value = {"phase": "downloading", "received": 5, "total": 0}
        self.assertIsNone(auto.status()["percent"])

    def test_result_notice_shown_2_5_seconds_after_start(self):
        self.assertIn("},2500);", HTML[HTML.index("api('/api/update/notice')") - 400:HTML.index("api('/api/update/notice')") + 900])


class FilesTest(unittest.TestCase):
    def test_helper_follows_sat_pattern(self):
        text = HELPER.read_text(encoding="utf-8")
        for needle in ("PT2VHF_Mesh_Analyzer_Updater", "outro atualizador ja esta rodando", "-eq $PID",
                       "'/OTA'", "'/CLOSEAPPLICATIONS'", "Get-InnoExitMeaning", "PT2VHF-Mesh-Analyzer-update-result.txt",
                       "PT2VHF-Mesh-Analyzer-update-helper.log", "WaitForExit(1800000)", "'.previous'"):
            self.assertIn(needle, text)
        self.assertNotIn("-Wait -PassThru", text)

    def test_installer_has_ota_guards(self):
        self.assertIn("AppMutex=PT2VHF_Mesh_Analyzer_Running", ISS)
        self.assertIn("function IsOta(): Boolean;", ISS)
        self.assertIn("function InitializeSetup(): Boolean;", ISS)
        self.assertIn("Flags: nowait runasoriginaluser; Check: IsOta", ISS)

    def test_helper_is_bundled(self):
        self.assertIn("--add-data 'windows/apply-update.ps1;windows'", WORKFLOW)
        self.assertIn("--add-data 'windows/apply-update.ps1;windows'",
                      (ROOT / "build_windows.ps1").read_text(encoding="utf-8"))
        self.assertTrue(updater.helper_script_path().name == "apply-update.ps1")

    def test_ci_runs_three_ota_tests_and_publishes_site(self):
        for name in ("Simular o OTA", "OTA com o programa real instalado",
                     "OTA com outra cópia aberta e dois atualizadores ao mesmo tempo", "publish_site:"):
            self.assertIn(name, WORKFLOW)

    def test_ui_texts(self):
        for text in ("Última versão", "Atualização automática falhou · clique para tentar",
                     "Atualizar automaticamente, sem perguntar (recomendado)", "t('Atualizando para')+' '"):
            self.assertIn(text, HTML)


@unittest.skipUnless(os.name == "nt", "pipe nomeado do Windows")
class SingleInstanceTest(unittest.TestCase):
    def test_second_instance_signals_first_and_exits(self):
        from mesh_analyzer.single_instance import SingleInstance
        name = "PT2VHF_Mesh_Analyzer_Test_%d" % os.getpid()
        shown = threading.Event()
        first = SingleInstance(name, on_show=shown.set)
        self.assertTrue(first.acquire())
        try:
            self.assertFalse(SingleInstance(name).acquire())
            self.assertTrue(shown.wait(5))
        finally:
            first.release()
        again = SingleInstance(name)
        self.assertTrue(again.acquire(wait_s=5))
        again.release()


if __name__ == "__main__":
    unittest.main()
