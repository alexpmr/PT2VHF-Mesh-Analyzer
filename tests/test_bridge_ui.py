"""#220: interface da ponte (verificação estática do ui.html)."""
import re
import unittest
from pathlib import Path

from mesh_analyzer import bridge

HTML = (Path(__file__).resolve().parents[1] / "mesh_analyzer" / "ui.html").read_text(encoding="utf-8")


class BridgeUiTests(unittest.TestCase):
    def test_mesh_gateway_e_o_primeiro_item_de_ferramentas(self):
        tools = HTML[HTML.index('<div id="mapToolsPanel"'):HTML.index('<section class="view active" id="viewMap">')]
        head_end = tools.index('</div>', tools.index('class="verHead"')) + len('</div>')
        first = re.search(r'<(button|label|div)[^>]*>', tools[head_end:])
        self.assertIn('id="mapToolGateway"', first.group(0))
        self.assertLess(tools.index('id="mapToolGateway"'), tools.index('PLANEJAMENTO DE RF'))
        self.assertLess(tools.index('id="mapToolGateway"'), tools.index('id="mapToolCoverage"'))
        self.assertIn('Mesh Gateway', tools[:tools.index('PLANEJAMENTO DE RF')])
        self.assertIn('ponte Meshtastic ⇄ MeshCore', tools[:tools.index('PLANEJAMENTO DE RF')])
        # Os demais itens continuam no menu.
        for token in ('id="mapToolCoverage"', 'id="mapToolLink"', 'id="mapToolSurvey"', 'id="mapTerrain"',
                      'id="mapToolReport"', 'id="mapToolDiagnostics"'):
            self.assertIn(token, tools)

    def test_tela_mesh_gateway_tem_o_conteudo_da_ponte(self):
        start = HTML.index('<section class="view" id="viewGateway">')
        screen = HTML[start:HTML.index('</section>', start)]
        self.assertIn('<h2>Mesh Gateway</h2>', screen)
        for token in ('id="bridgeEnabled"', 'id="bridgeMt"', 'id="bridgeMc"', 'id="bridgeMqtt"', 'id="bridgeTopic"',
                      'id="bridgeRoutes"', 'id="bridgeLimits"', 'id="bridgeState"', 'id="bridgeLog"'):
            self.assertIn(token, screen)
        self.assertIn("gateway:'/ferramentas/mesh-gateway'", HTML)
        self.assertIn("$('mapToolGateway').onclick", HTML)

    def test_aba_ponte_saiu_de_configuracoes(self):
        tabs = HTML[HTML.index('<div class="settingsTabs">'):HTML.index('</div>', HTML.index('<div class="settingsTabs">'))]
        self.assertNotIn('data-panel="bridge"', tabs)
        self.assertNotIn('Ponte', tabs)
        self.assertNotIn('id="settingsBridge"', HTML)
        self.assertNotIn("bridge:'ponte'", HTML)

    def test_rota_antiga_redireciona(self):
        self.assertIn("location.pathname==='/configuracoes/ponte'", HTML)
        self.assertIn("history.replaceState({},'','/ferramentas/mesh-gateway')", HTML)
        app = (Path(__file__).resolve().parents[1] / "mesh_analyzer" / "app.py").read_text(encoding="utf-8")
        self.assertIn('path.startswith("/ferramentas/")', app)

    def test_indicador_abre_mesh_gateway(self):
        self.assertIn("function openMeshGateway(){toggleToolsPanel(false);setView('gateway');}", HTML)
        self.assertIn("$('bridgeStatus').onclick=openMeshGateway", HTML)
        self.assertIn("Clique para abrir Ferramentas → Mesh Gateway.", HTML)
        self.assertNotIn("Configurações → Ponte", HTML)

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
