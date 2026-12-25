"""#218: contexto SSL único para todo HTTPS do app (macOS empacotado sem CAs).

Testes simulados (sem rede): carregamento de CAs, ordem de preferência
truststore → certifi → padrão, uso do contexto em todas as chamadas e
garantia de que a verificação de certificado nunca é desligada.
"""
import ast
import io
import json
import re
import ssl
import sys
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "mesh_analyzer"
sys.path.insert(0, str(ROOT))

from mesh_analyzer import net  # noqa: E402

MISSING = ssl.DefaultVerifyPaths(cafile=None, capath=None,
                                 openssl_cafile_env="SSL_CERT_FILE", openssl_cafile="/nao/existe/cert.pem",
                                 openssl_capath_env="SSL_CERT_DIR", openssl_capath="/nao/existe/certs")


def fresh():
    net.ssl_context.cache_clear()


class SslContextTests(unittest.TestCase):
    def setUp(self):
        fresh()
        self.addCleanup(fresh)

    def assert_verifying(self, ctx):
        self.assertIsInstance(ctx, ssl.SSLContext)
        self.assertEqual(ctx.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(ctx.check_hostname)

    def test_context_is_cached_and_verifies(self):
        ctx = net.ssl_context()
        self.assertIs(ctx, net.ssl_context())
        self.assert_verifying(ctx)

    def test_prefers_truststore(self):
        import truststore
        self.assertIsInstance(net.ssl_context(), truststore.SSLContext)
        self.assertEqual(net.ssl_backend(), "truststore")

    def test_certifi_fallback_loads_cas_when_openssl_paths_do_not_exist(self):
        """Simula o .app: caminhos do OpenSSL inexistentes e sem truststore."""
        env = {"SSL_CERT_FILE": "/nao/existe/cert.pem", "SSL_CERT_DIR": "/nao/existe/certs"}
        with mock.patch.dict(sys.modules, {"truststore": None}), \
                mock.patch.dict("os.environ", env), \
                mock.patch("ssl.get_default_verify_paths", return_value=MISSING), \
                mock.patch.object(ssl.SSLContext, "_load_windows_store_certs",
                                  lambda *a: None, create=True):  # Windows: repositório vazio
            # Sem o fallback, o contexto padrão ficaria vazio nesta situação.
            self.assertEqual(ssl.create_default_context().cert_store_stats()["x509_ca"], 0)
            ctx = net.ssl_context()
        self.assert_verifying(ctx)
        self.assertGreater(ctx.cert_store_stats()["x509_ca"], 50)
        self.assertEqual(net.ssl_backend(), "certifi")

    def test_truststore_failure_falls_back_to_certifi(self):
        broken = mock.Mock()
        broken.SSLContext.side_effect = OSError("sem Keychain")
        with mock.patch.dict(sys.modules, {"truststore": broken}):
            ctx = net.ssl_context()
        self.assert_verifying(ctx)
        self.assertEqual(net.ssl_backend(), "certifi")

    def test_last_resort_is_default_context(self):
        with mock.patch.dict(sys.modules, {"truststore": None, "certifi": None}):
            ctx = net.ssl_context()
        self.assert_verifying(ctx)
        self.assertEqual(net.ssl_backend(), "system")

    def test_truststore_context_that_does_not_verify_is_rejected(self):
        fake = mock.Mock()
        bad = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        bad.check_hostname = False
        bad.verify_mode = ssl.CERT_NONE
        fake.SSLContext.return_value = bad
        with mock.patch.dict(sys.modules, {"truststore": fake}):
            ctx = net.ssl_context()
        self.assert_verifying(ctx)
        self.assertNotEqual(net.ssl_backend(), "truststore")

    def test_friendly_certificate_reason(self):
        err = urllib.error.URLError(ssl.SSLCertVerificationError(
            1, "[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: unable to get local issuer certificate"))
        self.assertTrue(net.reason(err).startswith("Certificado HTTPS não reconhecido"))
        from mesh_analyzer import survey
        self.assertIs(survey._reason, net.reason)


class NoVerificationBypassTests(unittest.TestCase):
    FORBIDDEN = re.compile(r"CERT_NONE|check_hostname\s*=\s*False|_create_unverified_context|"
                           r"verify_mode\s*=(?!=)|PYTHONHTTPSVERIFY|tls_insecure_set\(\s*True")

    def test_no_code_disables_certificate_verification(self):
        hits = []
        for path in PKG.rglob("*.py"):
            for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                if self.FORBIDDEN.search(line.split("#", 1)[0]):
                    hits.append("%s:%d: %s" % (path.name, n, line.strip()))
        self.assertEqual(hits, [])


class EveryHttpsCallUsesContextTests(unittest.TestCase):
    def test_every_urlopen_passes_ssl_context(self):
        """Inspeciona o código: nenhum urlopen sem context=ssl_context()."""
        missing, count = [], 0
        for path in PKG.rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and getattr(node.func, "attr", getattr(node.func, "id", "")) == "urlopen":
                    count += 1
                    ctx = [k for k in node.keywords if k.arg == "context"]
                    if not ctx or "ssl_context" not in ast.unparse(ctx[0].value):
                        missing.append("%s:%d" % (path.name, node.lineno))
        self.assertGreaterEqual(count, 5)   # #276: consulta e download do OTA usam open_no_redirect (abaixo)
        self.assertEqual(missing, [])

    def test_smtp_and_mqtt_use_shared_context(self):
        alerts = (PKG / "alerts.py").read_text(encoding="utf-8")
        self.assertNotIn("create_default_context", alerts)
        self.assertIn("ssl_context()", alerts)
        mqtt_tls = 0
        for path in PKG.rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            self.assertNotRegex(text, r"\.tls_set\(", path.name)
            mqtt_tls += text.count(".tls_set_context(ssl_context())")
        self.assertGreaterEqual(mqtt_tls, 2)  # transports (MQTT) e bridge_service (Mesh Gateway)


class LatestReleaseMockTests(unittest.TestCase):
    def test_latest_release_uses_context_and_keeps_redirect_check(self):
        # #276: a consulta passa por updater.fetch_manifest (sem redirecionamento, até 2 MB);
        # o opener dele usa o mesmo contexto TLS do resto do app.
        from mesh_analyzer import app, updater
        seen = {}
        body = {"schema": 1, "source": updater.OFFICIAL_SITE, "product": "mesh", "status": "unpublished"}

        def fake(url=updater.OFFICIAL_API, timeout=20):
            seen["url"] = url
            return body
        with mock.patch.object(updater, "fetch_manifest", fake):
            self.assertTrue(app.latest_release(force=True)["success"])
        self.assertEqual(seen["url"], updater.OFFICIAL_API)
        built = {}
        real = urllib.request.build_opener

        def capture(*handlers):
            built["handlers"] = handlers
            return real(*handlers)
        with mock.patch("urllib.request.build_opener", capture), \
                mock.patch("urllib.request.OpenerDirector.open", return_value=None):
            updater.open_no_redirect(urllib.request.Request(updater.OFFICIAL_API), 1)
        https = [h for h in built["handlers"] if isinstance(h, urllib.request.HTTPSHandler)]
        self.assertEqual(len(https), 1)
        self.assertIs(https[0]._context, net.ssl_context())
        self.assertIn(updater._RefuseRedirect, built["handlers"])

    def test_update_check_shows_friendly_certificate_error(self):
        from mesh_analyzer import app
        checker = app.ReleaseMonitor.__new__(app.ReleaseMonitor)
        import threading
        checker._lock = threading.Lock(); checker._result = None; checker._error = None; checker._at = 0
        err = urllib.error.URLError(ssl.SSLCertVerificationError(1, "[SSL: CERTIFICATE_VERIFY_FAILED] x"))
        with mock.patch.object(app, "latest_release", side_effect=err), \
                mock.patch.object(app.ReleaseMonitor, "status", lambda self: {"error": self._error}):
            self.assertTrue(checker.check(force=True)["error"].startswith("Certificado HTTPS não reconhecido"))


class PackagingTests(unittest.TestCase):
    def test_requirements_pin_truststore_and_certifi(self):
        req = (ROOT / "requirements.txt").read_text(encoding="utf-8")
        self.assertRegex(req, r"(?m)^truststore>=[\d.]+,<\d")
        self.assertRegex(req, r"(?m)^certifi>=\d")

    def test_pyinstaller_builds_collect_certifi_and_truststore(self):
        wf = (ROOT / ".github/workflows/windows.yml").read_text(encoding="utf-8")
        builds = [l for l in wf.splitlines() if "-m PyInstaller" in l]
        builds += [l for l in (ROOT / "build_windows.ps1").read_text(encoding="utf-8").splitlines()
                   if "-m PyInstaller" in l]
        self.assertGreaterEqual(len(builds), 5)
        for line in builds:
            self.assertIn("--collect-data certifi", line)
            self.assertIn("--collect-submodules truststore", line)

    def test_macos_ci_smoke_tests_https_from_packaged_app(self):
        wf = (ROOT / ".github/workflows/windows.yml").read_text(encoding="utf-8")
        mac = wf.split("  package-macos:")[1].split("\n  package-container:")[0]
        step = mac.split("Testar HTTPS do aplicativo macOS")[1].split("- name:")[0]
        self.assertIn('Contents/MacOS/PT2VHF Mesh Analyzer"', step)
        self.assertIn('"$app" --check-https', step)
        self.assertIn("SSL_CERT_FILE=/nao/existe", step)
        self.assertIn("shell: bash", step)  # pipefail: falha do app não é mascarada pelo tee


class CheckHttpsCliTests(unittest.TestCase):
    def test_check_https_opens_official_api_with_context(self):
        from mesh_analyzer import app, updater
        calls = []

        class Resp(io.BytesIO):
            def geturl(self): return updater.OFFICIAL_API
            def __enter__(self): return self
            def __exit__(self, *a): return False

        def fake(req, timeout=None, context=None):
            calls.append((req.full_url, context)); return Resp(b"{}")

        with mock.patch("urllib.request.urlopen", fake), mock.patch("sys.stdout", io.StringIO()):
            self.assertEqual(app.main(["--check-https"]), 0)
        self.assertEqual(calls, [(updater.OFFICIAL_API, net.ssl_context())])

    def test_check_https_accepts_http_status_after_verified_tls(self):
        """HTTP 429 do site no runner do CI: o TLS já foi verificado."""
        from mesh_analyzer import app, updater
        err = urllib.error.HTTPError(updater.OFFICIAL_API, 429, "Too Many Requests", {}, None)
        out = io.StringIO()
        with mock.patch("urllib.request.urlopen", side_effect=err), mock.patch("sys.stdout", out):
            self.assertEqual(app.main(["--check-https"]), 0)
        self.assertIn("certificado verificado", out.getvalue())

    def test_check_https_fails_on_certificate_error(self):
        from mesh_analyzer import app
        err = urllib.error.URLError(ssl.SSLCertVerificationError(1, "[SSL: CERTIFICATE_VERIFY_FAILED] x"))
        out = io.StringIO()
        with mock.patch("urllib.request.urlopen", side_effect=err), mock.patch("sys.stdout", out):
            self.assertNotEqual(app.main(["--check-https"]), 0)
        self.assertIn("Certificado HTTPS não reconhecido", out.getvalue())


if __name__ == "__main__":
    unittest.main()
