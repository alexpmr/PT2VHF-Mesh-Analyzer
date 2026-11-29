"""#223: item Ferramentas → Atualização de firmware e rotas HTTP."""
import json
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from mesh_analyzer.app import build_handler
from mesh_analyzer.database import Database
from mesh_analyzer.transports import SourceManager

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "mesh_analyzer" / "ui.html").read_text(encoding="utf-8")


class FirmwareMenu(unittest.TestCase):
    def tools(self):
        return HTML[HTML.index('<div id="mapToolsPanel"'):HTML.index('<dialog id="firmwareDialog"')]

    def test_menu_item_is_first_tool(self):
        tools = self.tools()
        self.assertIn('id="mapToolFirmware"', tools)
        self.assertIn("Atualização de firmware", tools)
        self.assertLess(tools.index('id="mapToolFirmware"'), tools.index('id="mapToolCoverage"'))
        self.assertIn("$('mapToolFirmware').onclick=openFirmwareTool;", HTML)

    def test_dialog_has_safety_controls(self):
        dialog = HTML[HTML.index('<dialog id="firmwareDialog"'):HTML.index("</dialog>", HTML.index('<dialog id="firmwareDialog"'))]
        for token in ('id="fwConfirmed"', 'id="fwAcceptErase"', 'id="fwAcceptPre"', 'id="fwAcceptManual"',
                      'id="fwBackupApp" checked', 'id="fwBackupRadio" checked', 'id="fwStart" class="danger" disabled',
                      'id="fwProgress"', 'id="fwRecovery"', 'alpha/beta (arriscado)', 'id="fwPort"'):
            self.assertIn(token, dialog)

    def test_start_button_requires_every_acceptance(self):
        js = HTML[HTML.index("function fwUpdateStart()"):HTML.index("['fwConfirmed','fwAcceptErase','fwAcceptPre','fwAcceptManual','fwPort']")]
        for token in ("$('fwConfirmed').checked", "$('fwAcceptErase').checked", "$('fwAcceptPre').checked",
                      "$('fwAcceptManual').checked", "$('fwPort').value"):
            self.assertIn(token, js)


class FirmwareRoutes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "mesh.sqlite3")
        self.sources = SourceManager(self.db)
        handler = build_handler(self.db, self.sources, "tok", "<html></html>")
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = "http://127.0.0.1:%d" % self.server.server_address[1]
        self.env = mock.patch.dict("os.environ", {"PT2VHF_MESH_DATA": self.tmp.name})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.server.shutdown()
        self.server.server_close()
        self.db.close()
        self.tmp.cleanup()

    def post(self, path, body, csrf="tok"):
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json", "X-PT2VHF-CSRF": csrf})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            return e.code, json.load(e)

    def test_status_idle(self):
        with urllib.request.urlopen(self.base + "/api/firmware/status", timeout=5) as r:
            data = json.load(r)["data"]
        self.assertEqual(data["phase"], "idle")
        self.assertFalse(data["busy"])

    def test_start_needs_csrf_and_valid_token(self):
        self.assertEqual(self.post("/api/firmware/start", {"token": "x", "confirmed": True}, csrf="bad")[0], 403)
        code, body = self.post("/api/firmware/start", {"token": "x", "confirmed": True})
        self.assertEqual(code, 409)
        self.assertIn("expirado", body["error"])

    def test_check_rejects_mqtt_or_missing_source(self):
        code, body = self.post("/api/firmware/check", {"source_id": 999})
        self.assertEqual(code, 400)
        self.assertIn("conexão de rádio", body["error"])


if __name__ == "__main__":
    unittest.main()
