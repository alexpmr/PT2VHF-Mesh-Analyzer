"""Alemão, francês, italiano, polonês, malaio e turco, escolhidos pelos países que mais visitam o
site (pedido do mantenedor em 2026-12-06; issue #1). Cada idioma traduz a interface inteira, a
página de entrada pelo acesso web e os avisos; o servidor aceita e grava os novos códigos."""
import json
import re
import tempfile
import unittest
from pathlib import Path

from mesh_analyzer import webaccess
from mesh_analyzer.database import Database

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "mesh_analyzer" / "ui.html").read_text(encoding="utf-8")
HEADER = HTML.split("<header>", 1)[1].split("</header>", 1)[0]
ALL = ["pt", "en", "es", "de", "fr", "it", "pl", "ms", "tr"]
NEW = ALL[3:]
NAMES = {"pt": "Português (Brasil)", "en": "English", "es": "Español", "de": "Deutsch", "fr": "Français",
         "it": "Italiano", "pl": "Polski", "ms": "Bahasa Melayu", "tr": "Türkçe"}


def new_dictionaries():
    found = dict(re.findall(r"^I18N\.(\w+)=(\{.*\});$", HTML, re.M))
    return {lang: json.loads(found[lang]) for lang in NEW if lang in found}


class Interface(unittest.TestCase):
    def test_language_list_menu_and_select_follow_the_same_order(self):
        self.assertIn("const LANGS=%s;" % json.dumps(ALL, separators=(",", ":")).replace('"', "'"), HTML)
        menu = re.findall(r'class="langOption" data-lang="(\w+)"[^>]*>(?:<svg.*?</svg>)<span data-no-i18n>([^<]+)</span>', HEADER)
        self.assertEqual(menu, [(lang, NAMES[lang]) for lang in ALL])
        select = HTML.split('<select id="systemLanguage"', 1)[1].split("</select>", 1)[0]
        self.assertEqual(re.findall(r'<option value="(\w+)">', select), ALL)
        for lang in ALL:
            self.assertIn("%s:'%s'" % (lang, NAMES[lang]), HTML.split("const LANG_NAMES=", 1)[1].split(";", 1)[0])

    def test_saved_language_is_applied_before_the_page_draws(self):
        head = HTML.split("localStorage.getItem('mesh.ui.lang')", 1)[1].split("</script>", 1)[0]
        for lang in ALL[1:]:
            self.assertIn("'%s'" % lang, head)

    def test_every_new_language_translates_the_whole_interface(self):
        dicts = new_dictionaries()
        self.assertEqual(sorted(dicts), sorted(NEW))
        keys = set(dicts["de"])
        self.assertGreaterEqual(len(keys), 700)
        for lang, data in dicts.items():
            self.assertEqual(set(data), keys, lang)
            for pt, value in data.items():
                self.assertTrue(value.strip(), (lang, pt))
                self.assertEqual(sorted(re.findall(r"\{[^}]*\}", value)), sorted(re.findall(r"\{[^}]*\}", pt)), (lang, pt))
        self.assertEqual(dicts["de"]["Configurações"], "Einstellungen")
        self.assertEqual(dicts["fr"]["Mapa"], "Carte")

    def test_missing_words_fall_back_to_english_not_portuguese(self):
        body = HTML.split("function t(text){", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("I18N.en[key]", body)

    def test_dialog_buttons_exist_in_every_language(self):
        for name in ("OFFICIAL_NOTICE_TRANSLATIONS", "WHATS_NEW_TRANSLATIONS"):
            block = HTML.split("const %s={" % name, 1)[1].split("};", 1)[0]
            self.assertEqual(re.findall(r"(?:^|[,{\n]\s*)(\w\w):\{", block), ALL, name)


class Server(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "mesh-analyzer.sqlite3")

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()

    def test_every_language_is_saved_and_unknown_codes_are_refused(self):
        for lang in ALL:
            self.db.set_system_settings({"language": lang})
            self.assertEqual(self.db.system_settings()["language"], lang)
        with self.assertRaises(ValueError):
            self.db.set_system_settings({"language": "xx"})
        self.assertEqual(self.db.system_settings()["language"], "tr")

    def test_login_page_speaks_every_language(self):
        visitor = {"login": True, "authenticated": False, "sections": {}}
        self.assertEqual(sorted(webaccess.LOGIN_TEXT), sorted(ALL))
        fields = set(webaccess.LOGIN_TEXT["pt"])
        for lang in ALL:
            text = webaccess.LOGIN_TEXT[lang]
            self.assertEqual(set(text), fields, lang)
            self.assertIn("{s}", text["wait"], lang)
            page = webaccess.login_page(lang, "n", visitor)
            self.assertIn('<html lang="%s">' % lang, page)
            self.assertIn(text["submit"].replace("'", "&#x27;"), page)


if __name__ == "__main__":
    unittest.main()
