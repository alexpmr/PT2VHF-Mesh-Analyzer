"""v0.7.5: #261 atualização tem prioridade, #262 token de segurança vencido,
#256 botão Apresentação (tela cheia) e #258 apoio visível no acesso web."""
import re
import shutil
import subprocess
import tempfile
import types
import unittest
from pathlib import Path

from mesh_analyzer.app import build_handler
from mesh_analyzer.database import Database
from mesh_analyzer.desktop import PDFExportBridge
from mesh_analyzer.updater import AutoUpdater
from mesh_analyzer.webaccess import ROUTES
from tests.test_auto_update_230 import FakeManager, FakeMonitor

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "mesh_analyzer" / "ui.html").read_text(encoding="utf-8")
# Inglês e espanhol, sem os dicionários dos idiomas novos (uma linha "I18N.xx={...};" cada).
EN_ES = "\n".join(line for line in HTML.split("\n") if not line.startswith("I18N."))
APP = (ROOT / "mesh_analyzer" / "app.py").read_text(encoding="utf-8")


class UpdatePriorityTests(unittest.TestCase):
    """#261: só a gravação de firmware adia a atualização automática."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.db = Database(Path(tmp.name) / "mesh-analyzer.sqlite3")
        self.addCleanup(self.db.close)
        self.queries = [{"state": "sending"}]
        self.gateway = {"running": True}
        sources = types.SimpleNamespace(queries=types.SimpleNamespace(status=lambda: list(self.queries)))
        self.handler = build_handler(self.db, sources, "token", "<html></html>",
                                     bridge=types.SimpleNamespace(status=lambda: dict(self.gateway)))

    def test_radio_queries_and_gateway_do_not_defer_the_update(self):
        self.assertIsNone(self.handler.busy_reason())

    def test_work_cut_short_by_the_update_is_listed(self):
        self.assertEqual(self.handler.interrupted_work(), ["Mesh Gateway ativo", "rádio enviando consultas"])
        self.queries, self.gateway = [{"state": "done"}], {"running": False}
        self.assertEqual(self.handler.interrupted_work(), [])

    def test_firmware_flashing_is_the_only_reason_left(self):
        body = APP.split("    def busy_reason():", 1)[1].split("    def interrupted_work():", 1)[0]
        self.assertIn('return "gravação de firmware em andamento"', body)
        self.assertEqual(body.count("return "), 2, body)

    def test_install_goes_ahead_and_the_log_says_what_was_running(self):
        manager = FakeManager(self.tmp)
        auto = AutoUpdater(manager, FakeMonitor(), enabled=lambda: True, busy_reason=lambda: None,
                           direct=lambda: True, interrupts=lambda: ["Mesh Gateway ativo", "rádio enviando consultas"])
        auto.tick()
        manager.phase = "verified"
        auto.tick()
        self.assertEqual(manager.launched, 1)
        self.assertIn(("ota", "instalando com tarefas em andamento: Mesh Gateway ativo, rádio enviando consultas"),
                      manager.logged)

    def test_nothing_extra_is_logged_when_the_app_is_idle(self):
        manager = FakeManager(self.tmp)
        auto = AutoUpdater(manager, FakeMonitor(), enabled=lambda: True, busy_reason=lambda: None,
                           direct=lambda: True, interrupts=lambda: [])
        auto.tick()
        manager.phase = "verified"
        auto.tick()
        self.assertEqual(manager.launched, 1)
        self.assertFalse([line for line in manager.logged if "tarefas em andamento" in line[1]])


class StaleTokenTests(unittest.TestCase):
    """#262: página aberta desde antes de o aplicativo reiniciar pede o token atual e repete o envio."""

    def test_every_post_goes_through_the_recovering_sender(self):
        self.assertEqual(HTML.count("'X-PT2VHF-CSRF'"), 1)
        self.assertIn("let csrf=document.querySelector('meta[name=\"pt2vhf-csrf\"]').content;", HTML)
        self.assertEqual(HTML.count("csrfFetch("), 5)   # definição, api() e os três envios diretos

    def test_page_template_marks_are_untouched(self):
        self.assertEqual(HTML.count("__CSRF_TOKEN__"), 1)
        self.assertEqual(HTML.count('<meta name="pt2vhf-csrf"'), 1)

    @unittest.skipUnless(shutil.which("node"), "node não disponível")
    def test_behaviour_in_node(self):
        out = subprocess.run(["node", str(ROOT / "scripts" / "test_csrf_262.cjs")],
                             capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("CSRF #262 OK", out.stdout)


class PresentationButtonTests(unittest.TestCase):
    """#256: botão Apresentação (tela cheia) entre Enquadrar e Atualizar."""

    def test_button_sits_between_fit_and_refresh(self):
        bar = re.search(r'<button id="mapFit">Enquadrar</button>(.*?)<button id="mapRefresh">Atualizar</button>', HTML)
        self.assertIsNotNone(bar)
        middle = bar.group(1)
        self.assertTrue(middle.startswith('<button type="button" id="mapPresent" aria-pressed="false"'), middle[:120])
        self.assertTrue(middle.endswith("<span>Apresentação</span></button>"), middle[-80:])
        self.assertIn("<svg", middle)
        self.assertEqual(middle.count("<button"), 1)
        self.assertEqual(HTML.count('id="mapPresent"'), 1)

    def test_labels_are_translated(self):
        self.assertEqual(HTML.count('"Apresentação":"Presentation"'), 1)
        self.assertEqual(HTML.count('"Apresentação":"Presentación"'), 1)
        self.assertEqual(EN_ES.count('"Tela cheia. Esc ou o mesmo botão para sair.":"'), 2)

    def test_app_window_toggles_fullscreen_through_the_bridge(self):
        calls = []
        bridge = PDFExportBridge()
        bridge._window = types.SimpleNamespace(toggle_fullscreen=lambda: calls.append(1))
        self.assertEqual(bridge.toggle_fullscreen(), {"fullscreen": True})
        self.assertEqual(bridge.toggle_fullscreen(), {"fullscreen": False})
        self.assertEqual(len(calls), 2)

    def test_bridge_without_window_fails_clearly(self):
        with self.assertRaises(RuntimeError):
            PDFExportBridge().toggle_fullscreen()

    def test_bridge_keeps_no_public_fields(self):
        # pywebview percorre campos públicos do js_api; ver o comentário em PDFExportBridge.__init__.
        self.assertFalse([name for name in vars(PDFExportBridge()) if not name.startswith("_")])


class WebSupportButtonTests(unittest.TestCase):
    """#258: quem abre pela rede vê o botão de apoio, mesmo sem entrar; ele leva ao site oficial."""

    def test_button_is_not_hidden_from_network_visitors(self):
        self.assertNotIn("body.remote #supportButton", HTML)

    def test_network_visitors_are_sent_to_the_official_page(self):
        self.assertEqual(HTML.count("const SUPPORT_SITE='https://www.pt2vhf.com/support';"), 1)
        opener = HTML.split("function openSupport(){", 1)[1].split("function closeSupport(){", 1)[0]
        self.assertTrue(opener.lstrip().startswith(
            "if(REMOTE){window.open(SUPPORT_SITE,'_blank','noopener,noreferrer');return;}"), opener[:160])

    def test_signed_support_data_stays_out_of_the_network(self):
        # Guarda: o acesso web continua sem rota para os dados de apoio deste computador.
        self.assertFalse([key for key in ROUTES if "support" in key[1]])


if __name__ == "__main__":
    unittest.main()
