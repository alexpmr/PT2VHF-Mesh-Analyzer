"""Data da versão entre parênteses, em fonte menor, ao lado do número (pedido do mantenedor, 2026-12-25)."""
import datetime
import re
import unittest
from pathlib import Path

import mesh_analyzer

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "mesh_analyzer" / "ui.html").read_text(encoding="utf-8")


class VersionDateTest(unittest.TestCase):
    def test_release_date_is_a_real_iso_date(self):
        self.assertRegex(mesh_analyzer.RELEASE_DATE, r"^\d{4}-\d{2}-\d{2}$")
        datetime.date.fromisoformat(mesh_analyzer.RELEASE_DATE)

    def test_header_shows_date_after_version(self):
        day = datetime.date.fromisoformat(mesh_analyzer.RELEASE_DATE).strftime("%d/%m/%Y")
        self.assertIn('<span class="brand-version">v' + mesh_analyzer.__version__ +
                      '</span> <span class="brand-date">(' + day + ')</span>', HTML)

    def test_date_uses_smaller_font(self):
        rule = re.search(r"\.brand-date\{([^}]*)\}", HTML)
        self.assertIsNotNone(rule)
        size = re.search(r"font-size:(\d+)px", rule.group(1))
        self.assertLess(int(size.group(1)), 22)   # título da marca: 22px


if __name__ == "__main__":
    unittest.main()
