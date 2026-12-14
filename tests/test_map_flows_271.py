"""#271: fluxo lógico (quem enviou para quem) não pode ter o desenho de um enlace RF."""
import json
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "mesh_analyzer" / "ui.html").read_text(encoding="utf-8")
EN_ES = "\n".join(line for line in HTML.split("\n") if not line.startswith("I18N."))
FLOW = "Linha pontilhada: fluxo lógico (quem enviou para quem); o caminho é desconhecido e não comprova enlace RF."


def function_source(name):
    start = HTML.index("function " + name + "(")
    end = HTML.index("\n}", start) + 2
    return HTML[start:end]


def run_styles(script):
    node = shutil.which("node")
    if not node:
        raise unittest.SkipTest("node não instalado")
    code = (function_source("topologyLineStyle") + "\n" + function_source("communicationLineStyle") +
            "\nconsole.log(JSON.stringify(" + script + "));")
    out = subprocess.run([node, "-e", code], capture_output=True, text=True, check=True, timeout=30)
    return json.loads(out.stdout)


class FlowStyleTests(unittest.TestCase):
    def test_radio_flow_is_not_drawn_like_an_rf_link(self):
        flow, direct, route = run_styles(
            "[communicationLineStyle({transport:'radio'},'#ffff00',3,'#ff3322',2),"
            "topologyLineStyle({quality:'confirmed_direct_rf'},'#ffff00',3,'#ff3322',2),"
            "topologyLineStyle({quality:'observed_route_unverified_rf'},'#ffff00',3,'#ff3322',2)]")
        self.assertIsNone(direct["dashArray"])
        self.assertIsNone(route["dashArray"])
        self.assertTrue(flow["dashArray"], "fluxo lógico precisa de traço próprio")
        self.assertEqual(flow["color"], "#ffff00")

    def test_mqtt_flow_keeps_its_own_dotted_style(self):
        flow, link = run_styles(
            "[communicationLineStyle({transport:'mqtt'},'#ffff00',3,'#ff3322',2),"
            "topologyLineStyle({quality:'mqtt_unverified'},'#ffff00',3,'#ff3322',2)]")
        self.assertEqual(flow["color"], "#ff3322")
        self.assertTrue(flow["dashArray"])
        self.assertNotEqual(flow["dashArray"], link["dashArray"])


class FlowLegendTests(unittest.TestCase):
    def test_legend_explains_the_logical_flow_line(self):
        self.assertIn('<span id="legendFlowLine" class="legendLine"></span> ' + FLOW, HTML)
        self.assertIn("#legendFlowLine{border-top-style:dotted", HTML)
        self.assertIn("$('legendFlowLine').style.borderTopColor=$('mapRfColor').value", HTML)

    def test_legend_is_translated(self):
        self.assertEqual(EN_ES.count('"' + FLOW + '":"'), 2)
        for lang in ("de", "fr", "it", "pl", "ms", "tr"):
            line = next(l for l in HTML.split("\n") if l.startswith("I18N." + lang))
            self.assertIn('"' + FLOW + '":"', line, lang)


if __name__ == "__main__":
    unittest.main()
