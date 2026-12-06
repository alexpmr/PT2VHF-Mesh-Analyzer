"""#260: menu Ver com Enlaces RF e Enlaces MQTT separados, e legenda das duas linhas."""
import tempfile
import unittest
from pathlib import Path

from mesh_analyzer.database import Database

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "mesh_analyzer" / "ui.html").read_text(encoding="utf-8")
# Inglês e espanhol, sem os dicionários dos idiomas novos (uma linha "I18N.xx={...};" cada).
EN_ES = "\n".join(line for line in HTML.split("\n") if not line.startswith("I18N."))


class VerMenuTests(unittest.TestCase):
    def test_menu_has_one_checkbox_for_each_kind_of_link(self):
        self.assertIn('<label><input id="showMapLinks" type="checkbox" checked> Enlaces RF '
                      '<small id="mapLinksCount">0</small></label>', HTML)
        self.assertIn('<label><input id="showMapMqttLinks" type="checkbox" checked> Enlaces MQTT '
                      '<small id="mapMqttLinksCount">0</small></label>', HTML)
        for token in ('id="showMapLinks"', 'id="showMapMqttLinks"', 'id="mapLinksCount"', 'id="mapMqttLinksCount"'):
            self.assertEqual(HTML.count(token), 1, token)

    def test_the_mqtt_choice_is_stored_with_the_other_map_controls(self):
        ids = HTML.split("const MAP_IDS=[", 1)[1].split("];", 1)[0]
        self.assertIn("'showMapMqttLinks'", ids)
        self.assertIn("for(const id of ['showMapNodes','showMapLinks','showMapMqttLinks',", HTML)

    def test_labels_are_translated(self):
        self.assertEqual(HTML.count('"Enlaces RF":"RF links"'), 1)
        self.assertEqual(HTML.count('"Enlaces MQTT":"MQTT links"'), 1)


class LegendTests(unittest.TestCase):
    RF = "Linha contínua: Enlace RF, recebido via rádio; pode ter intermediários (não comprova RF direto)."
    MQTT = "Linha tracejada: Enlace MQTT, recebido pela internet (não é RF)."

    def test_legend_names_the_solid_and_the_dashed_line(self):
        self.assertIn('<span id="legendRfLine" class="legendLine"></span> ' + self.RF, HTML)
        self.assertIn('<span id="legendMqttLine" class="legendLine"></span> ' + self.MQTT, HTML)
        self.assertNotIn("Amarelo contínuo", HTML)

    def test_legend_is_translated_to_english_and_spanish(self):
        for text in (self.RF, self.MQTT):
            self.assertEqual(EN_ES.count('"' + text + '":"'), 2, text)


class PreferenceTests(unittest.TestCase):
    def test_database_keeps_the_mqtt_links_choice(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "mesh-analyzer.sqlite3")
            try:
                db.save_ui_preferences({"showMapMqttLinks": False, "mapShowLinksSetting": True})
                prefs = db.ui_preferences()
            finally:
                db.close()
        self.assertIs(prefs["showMapMqttLinks"], False)
        self.assertIs(prefs["mapShowLinksSetting"], True)


if __name__ == "__main__":
    unittest.main()
