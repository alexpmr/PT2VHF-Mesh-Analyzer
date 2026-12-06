"""Primeiro uso no idioma do sistema operacional (issue #1, pedido do mantenedor em 2026-12-06):
instalação nova abre no idioma do SO; idioma que o app não tem, ou que não dá para identificar,
vira inglês. Quem já usa o app continua no idioma que via. O instalador do Windows segue o
idioma da interface do Windows, com inglês quando não tem tradução."""
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from mesh_analyzer import os_language
from mesh_analyzer.database import LANGUAGES, Database

ROOT = Path(__file__).resolve().parents[1]


class Mapping(unittest.TestCase):
    def test_system_tags_become_app_languages(self):
        cases = {"pt_BR.UTF-8": "pt", "pt-PT": "pt", "Portuguese_Brazil": "pt", "en-US": "en",
                 "es-419": "es", "es_MX": "es", "de-AT": "de", "fr-CA": "fr", "it-IT": "it",
                 "pl_PL.UTF-8": "pl", "ms-MY": "ms", "tr-TR": "tr", "German_Germany": "de"}
        for tag, lang in cases.items():
            self.assertEqual(os_language.map_language(tag), lang, tag)
            self.assertIn(lang, LANGUAGES)

    def test_unknown_or_empty_tags_are_not_languages(self):
        for tag in ("zh-CN", "ru_RU", "C", "C.UTF-8", "POSIX", "", None):
            self.assertIsNone(os_language.map_language(tag), tag)


class Detection(unittest.TestCase):
    def setUp(self):
        os_language.system_language.cache_clear()
        self.addCleanup(os_language.system_language.cache_clear)

    def detect(self, candidates):
        with mock.patch.object(os_language, "_candidates", return_value=candidates):
            os_language.system_language.cache_clear()
            return os_language.system_language()

    def test_supported_system_language_is_used(self):
        self.assertEqual(self.detect(["tr-TR"]), "tr")
        self.assertEqual(self.detect(["pt_BR.UTF-8"]), "pt")

    def test_english_when_the_language_is_missing_or_unknown(self):
        self.assertEqual(self.detect([]), "en")
        self.assertEqual(self.detect(["C.UTF-8", "POSIX"]), "en")
        # Vale o primeiro idioma real (o da interface): russo não cai no português do formato regional.
        self.assertEqual(self.detect(["ru-RU", "pt_BR"]), "en")

    def test_detection_errors_fall_back_to_english(self):
        with mock.patch.object(os_language, "_candidates", side_effect=RuntimeError("sem acesso")):
            os_language.system_language.cache_clear()
            self.assertEqual(os_language.system_language(), "en")

    def test_override_for_tests_and_support(self):
        with mock.patch.dict(os.environ, {"PT2VHF_LANGUAGE": "de_DE"}):
            self.assertEqual(os_language._candidates()[0], "de_DE")


class FirstRun(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "mesh-analyzer.sqlite3"

    def open(self):
        db = Database(self.path)
        self.addCleanup(db.close)
        return db

    def test_new_installation_opens_in_the_system_language(self):
        from mesh_analyzer.app import first_run_language
        db = self.open()
        self.assertTrue(db.created)
        with mock.patch.object(os_language, "system_language", return_value="fr"):
            first_run_language(db)
        self.assertEqual(db.system_settings()["language"], "fr")

    def test_existing_installation_keeps_its_language(self):
        from mesh_analyzer.app import first_run_language
        self.open().close()
        db = self.open()
        self.assertFalse(db.created)
        with mock.patch.object(os_language, "system_language", return_value="fr"):
            first_run_language(db)
        self.assertEqual(db.system_settings()["language"], "pt")

    def test_the_choice_made_later_is_kept(self):
        from mesh_analyzer.app import first_run_language
        db = self.open()
        with mock.patch.object(os_language, "system_language", return_value="de"):
            first_run_language(db)
        db.set_system_settings({"language": "es"})
        db.close()
        again = self.open()
        with mock.patch.object(os_language, "system_language", return_value="de"):
            first_run_language(again)
        self.assertEqual(again.system_settings()["language"], "es")


class Installer(unittest.TestCase):
    ISS = (ROOT / "windows" / "installer.iss").read_text(encoding="utf-8")

    def test_installer_follows_the_windows_language_with_english_first(self):
        self.assertIn("ShowLanguageDialog=no", self.ISS)
        self.assertIn("LanguageDetectionMethod=uilanguage", self.ISS)
        langs = re.findall(r'^Name: "(\w+)"; MessagesFile: "compiler:(?:Languages\\)?(\w+)\.isl"',
                           self.ISS.split("[Languages]", 1)[1].split("\n[", 1)[0], re.M)
        # O primeiro é o usado quando o idioma do Windows não tem tradução.
        self.assertEqual(langs[0], ("english", "Default"))
        self.assertEqual([name for name, _ in langs],
                         ["english", "brazilianportuguese", "spanish", "german", "french", "italian", "polish", "turkish"])

    def test_installer_texts_exist_in_every_language(self):
        used = set(re.findall(r"\{cm:(\w+)\}|CustomMessage\('(\w+)'\)", self.ISS))
        used = {a or b for a, b in used}
        self.assertTrue(used)
        custom = self.ISS.split("[CustomMessages]", 1)[1].split("\n[", 1)[0]
        for lang in ("english", "brazilianportuguese", "spanish", "german", "french", "italian", "polish", "turkish"):
            for key in used:
                self.assertRegex(custom, r"(?m)^%s\.%s=\S" % (lang, key), (lang, key))
        # Nenhum texto em português fixo fora das traduções.
        rest = self.ISS.replace(custom, "")
        for word in ("Criar atalho", "Abrir PT2VHF", "Falha ao executar", "Não foi possível"):
            self.assertNotIn(word, rest)


class ContinuousIntegration(unittest.TestCase):
    def test_interface_tests_keep_running_in_portuguese(self):
        # Os testes de interface conferem rótulos em português; o runner do CI está em inglês.
        workflow = (ROOT / ".github" / "workflows" / "windows.yml").read_text(encoding="utf-8")
        head = workflow.split("\njobs:", 1)[0]
        self.assertRegex(head, r"(?m)^env:\n(?:  .*\n)*  PT2VHF_LANGUAGE: pt$")


if __name__ == "__main__":
    unittest.main()
