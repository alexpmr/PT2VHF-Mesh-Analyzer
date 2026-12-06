"""Seletor de idioma no cabeçalho, como no PT2VHF APRS Client: bandeira e nome do idioma atual,
menu com todos os idiomas. Pedido do mantenedor em 2026-12-06; ver também o relato no BACKLOG
("Idioma para quem não lê português")."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "mesh_analyzer" / "ui.html").read_text(encoding="utf-8")
HEADER = HTML.split("<header>", 1)[1].split("</header>", 1)[0]


class HeaderSwitchTests(unittest.TestCase):
    def test_switch_lives_in_the_header(self):
        self.assertIn('<div id="langSwitch"', HEADER)
        self.assertEqual(HTML.count('id="langSwitch"'), 1)
        self.assertIn('<button type="button" id="langCurrent" aria-haspopup="menu" aria-expanded="false"', HEADER)
        self.assertIn('<div id="langMenu" role="menu" hidden>', HEADER)

    def test_menu_offers_every_language_with_flags_and_native_names(self):
        options = re.findall(r'<button type="button" class="langOption" data-lang="(\w+)" role="menuitemradio" '
                             r'aria-checked="(?:true|false)">(<svg.*?</svg>)<span data-no-i18n>([^<]+)</span></button>',
                             HEADER)
        self.assertEqual([(lang, name) for lang, _svg, name in options],
                         [("pt", "Português (Brasil)"), ("en", "English"), ("es", "Español"), ("de", "Deutsch"),
                          ("fr", "Français"), ("it", "Italiano"), ("pl", "Polski"), ("ms", "Bahasa Melayu"),
                          ("tr", "Türkçe")])
        for _lang, svg, _name in options:
            self.assertIn('class="langFlag"', svg)
            self.assertIn('aria-hidden="true"', svg)

    def test_the_settings_select_stays(self):
        # A escolha em Configurações → Sistema continua; o cabeçalho é um atalho para ela.
        self.assertIn('<select id="systemLanguage" aria-label="Idioma da interface">', HTML)

    def test_labels_are_translated(self):
        for pt, en, es in (("Trocar idioma", "Change language", "Cambiar idioma"),
                           ("Idioma", "Language", "Idioma")):
            self.assertEqual(HTML.count('"%s":"%s"' % (pt, en)), 1, pt)
            if es != pt:
                self.assertEqual(HTML.count('"%s":"%s"' % (pt, es)), 1, pt)


class BehaviourTests(unittest.TestCase):
    def test_choosing_saves_only_the_language_in_the_local_window(self):
        body = HTML.split("async function chooseLanguage(lang){", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("applyLanguage(lang);", body)
        self.assertIn("api('/api/system/settings',{language:lang})", body)
        # Pelo acesso web nada é gravado no servidor: a escolha fica no navegador do visitante.
        self.assertIn("if(REMOTE){try{localStorage.setItem('mesh.ui.langVisitor',lang);}catch(e){}return;}", body)

    def test_visitor_choice_survives_the_owner_language(self):
        # Pelo acesso web, a escolha do visitante fica no navegador dele e não é trocada pela do dono.
        render = HTML.split("function renderSystem(){", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("REMOTE&&remoteLangChosen()", render)


if __name__ == "__main__":
    unittest.main()
