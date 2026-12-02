"""#237: lista de conversas — favoritos pela mensagem mais recente, prévia da última e selo de sincronização.
O comportamento na tela é coberto por scripts/test_ui_v0668.cjs (Chrome, job Windows)."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "mesh_analyzer" / "ui.html").read_text(encoding="utf-8")
WORKFLOW = (ROOT / ".github" / "workflows" / "windows.yml").read_text(encoding="utf-8")


class ConversationList(unittest.TestCase):
    def chat(self):
        return HTML[HTML.index("function renderChat("):HTML.index("$('contactPinned').innerHTML=")]

    def test_favorites_follow_latest_message(self):
        self.assertIn("sort((a,b)=>lastByKey(b)-lastByKey(a)||nameOf(a).localeCompare(nameOf(b)))", self.chat())

    def test_preview_uses_newest_message(self):
        js = self.chat()
        self.assertNotIn(".at(-1)", js, "a API devolve da mais nova para a mais antiga")
        self.assertIn("const latest=lastMsg.get(key);", js)

    def test_sync_notice_is_a_badge_not_part_of_the_name(self):
        js = self.chat()
        self.assertNotIn("' · sincronização pendente'", js)
        self.assertIn('class="syncPending"', js)

    def test_ui_test_runs_in_ci(self):
        self.assertIn("'test_ui_v0668'", WORKFLOW)


if __name__ == "__main__":
    unittest.main()
