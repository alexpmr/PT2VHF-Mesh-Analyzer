"""UX contract: clicking Enviar with no TX connection presents a useful popup."""
import unittest
from pathlib import Path

UI=(Path(__file__).resolve().parents[1]/"mesh_analyzer"/"ui.html").read_text(encoding="utf-8")

class NoRadioDialogTests(unittest.TestCase):
    def test_single_accessible_dialog_and_actions(self):
        for elem in ("messageNoConnectionDialog","messageNoConnectionText",
                     "messageNoConnectionClose","messageNoConnectionSettings"):
            self.assertEqual(UI.count('id="'+elem+'"'),1,elem)
        self.assertIn('aria-labelledby="messageNoConnectionTitle"',UI)
        self.assertIn('aria-modal="true"',UI)
        self.assertIn("Não há conexão ativa com um rádio Meshtastic para enviar mensagens.",UI)
        self.assertIn("Ir para Conexões",UI)
        self.assertIn("function showNoConnectionDialog()",UI)
        self.assertIn("showSettings('sources')",UI)
        self.assertIn("if(e.key==='Escape')",UI)

    def test_send_remains_clickable_to_explain_disconnected_radio(self):
        self.assertNotIn("$('messageSend').disabled=!choices.length||messageSending;",UI)
        self.assertIn("$('messageSend').disabled=messageSending;",UI)
        code=UI.split("async function sendChatMessage(",1)[1].split("$('messageSend').onclick=",1)[0]
        self.assertIn("if(messageSending)return;",code)
        # Com rádio cadastrado mas desligado, a mensagem fica guardada; o aviso é para quem não tem rádio nenhum.
        self.assertIn("if(!radios.length&&!REMOTE){showNoConnectionDialog();return;}",code)
        self.assertLess(code.index("showNoConnectionDialog();return;"),code.index("const source=choices.length?"))
        self.assertIn("if(choices.length>1)",code)
        self.assertIn("if(!isRetry){$('messageText').value=''",code)

    def test_draft_is_preserved_when_go_to_connections(self):
        dialog=UI.split("function showNoConnectionDialog(){",1)[1].split("function txRadioSources(){",1)[0]
        self.assertNotIn("$('messageText').value=''",dialog)
        self.assertIn("setView('settings')",dialog)
        self.assertIn("showSettings('sources')",dialog)
        self.assertIn("missingTxPreviousFocus",dialog)
        self.assertIn("buttons[0].focus()",dialog)

if __name__=="__main__":
    unittest.main()
