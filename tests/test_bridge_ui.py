"""#220: interface da ponte (verificação estática do ui.html)."""
import re
import unittest
from pathlib import Path

from mesh_analyzer import bridge

HTML = (Path(__file__).resolve().parents[1] / "mesh_analyzer" / "ui.html").read_text(encoding="utf-8")


class BridgeUiTests(unittest.TestCase):
    def test_aba_ponte_e_rota(self):
        self.assertIn('data-panel="bridge">Ponte</button>', HTML)
        self.assertIn('id="settingsBridge"', HTML)
        self.assertIn("bridge:'ponte'", HTML)
        self.assertIn("['ponte','bridge']", HTML)

    def test_opcao_do_perfil_mqtt(self):
        self.assertIn('id="mqttBridge"', HTML)
        self.assertIn("Usar para ponte (publicar)", HTML)
        self.assertIn("bridge:$('mqttBridge').checked", HTML)

    def test_indicador_aviso_e_marcacao(self):
        self.assertIn('id="bridgeStatus"', HTML)
        self.assertIn("#bridgeStatus[hidden]{display:none", HTML)
        self.assertIn("As mensagens repassadas ocupam tempo no ar da outra rede.", HTML)
        self.assertIn("messageBridgeHtml(m)", HTML)

    def test_regex_da_interface_igual_a_do_nucleo(self):
        js = re.search(r"const BRIDGE_PREFIX_RE=/(.+?)/;", HTML).group(1)
        self.assertEqual(js.replace("\\]", "]").replace("\\[", "["),
                         bridge.BRIDGE_PREFIX.pattern.replace("\\]", "]").replace("\\[", "["))


if __name__ == "__main__":
    unittest.main()
