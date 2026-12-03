"""Render and accessible status regression."""
import unittest
from pathlib import Path
HTML=(Path(__file__).resolve().parents[1]/"mesh_analyzer"/"ui.html").read_text(encoding="utf-8")
class PkiUI(unittest.TestCase):
    def test_pki_ui(self):
        for term in ("['pki','Chave']", "function pkiStatus(n)", "function pkiMarkup(n)",
                     "/api/nodes/pki", "node-pki.known", "node-pki.absent",
                     'role="img"', "aria-label", "mesh.nodes.pkicol.v1"):
            self.assertIn(term,HTML)
