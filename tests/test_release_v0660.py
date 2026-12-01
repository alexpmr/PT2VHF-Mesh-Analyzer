"""v0.6.60/#230: tela de boas-vindas sempre na abertura, sem atrapalhar o aviso de versão nova."""
import unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
HTML=(ROOT/"mesh_analyzer"/"ui.html").read_text(encoding="utf-8")


class OfficialSiteNotice(unittest.TestCase):
    def notice_js(self):
        return HTML[HTML.index("const OFFICIAL_NOTICE_TRANSLATIONS="):HTML.index("function notify(")]

    def test_shown_on_every_start_without_opt_out(self):
        js=self.notice_js()
        self.assertNotIn("localStorage",js)
        self.assertNotIn("sessionStorage",js)
        box=HTML[HTML.index('<div id="officialSiteNotice"'):HTML.index("</div>",HTML.index('id="officialSiteNoticeClose"'))]
        self.assertNotIn('type="checkbox"',box)
        self.assertIn('href="https://www.pt2vhf.com/mesh"',box)
        self.assertIn("document.addEventListener('pywebviewready',scheduleOfficialSiteNotice,{once:true});",js)

    def test_update_prompt_waits_for_notice(self):
        prompt=HTML[HTML.index("function maybePromptUpdate(info){"):HTML.index("function showUpdateDialog(")]
        self.assertIn("officialSiteNoticeOpen()||whatsNewOpen()||",prompt)
        # #230: ao fechar as boas-vindas vêm as novidades (1x) e depois o aviso de versão nova.
        self.assertIn("function closeOfficialSiteNotice(){$('officialSiteNotice').classList.remove('open');welcomeDone=true;showWhatsNewOnce();}",HTML)
        self.assertIn("maybePromptUpdate(monitorState);showFirstRunDialogOnce();",HTML)
        self.assertIn("function officialSiteNoticeOpen(){return $('officialSiteNotice').classList.contains('open');}",HTML)

    def test_version(self):
        from mesh_analyzer import __version__
        self.assertEqual((ROOT/"VERSION").read_text().strip(),__version__)


if __name__=="__main__":
    unittest.main()
