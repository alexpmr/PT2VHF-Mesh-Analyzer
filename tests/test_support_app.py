"""PT2VHF Support: integração com a API local, a ponte nativa e a interface.

As chaves são descartáveis (geradas em memória), a "rede" é simulada e o navegador nunca é
aberto de verdade. Nenhum pagamento é feito.
"""
import base64
import io
import json
import re
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from mesh_analyzer.support import SupportService, crypto, trust

ROOT = Path(__file__).resolve().parents[1]
HTML = (ROOT / "mesh_analyzer" / "ui.html").read_text(encoding="utf-8")
APP = (ROOT / "mesh_analyzer" / "app.py").read_text(encoding="utf-8")
SUPPORT_SOURCES = {p.name: p.read_text(encoding="utf-8") for p in (ROOT / "mesh_analyzer" / "support").glob("*.py")}
WARNING = "Antes de confirmar o Pix, confira o nome e os dados do beneficiário apresentados pelo seu banco."
NOW = 1_800_000_000


def signed_service(directory, **pix):
    """Serviço com chave de teste descartável e configuração assinada servida por uma rede simulada."""
    private = Ed25519PrivateKey.generate()
    public = private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    key_id = crypto.key_id(public)
    document = {"schema_version": 1, "config_version": 1, "issued_at": "2027-01-15T07:00:00Z",
                "expires_at": "2027-02-15T07:00:00Z", "enabled": True,
                "pix": dict({"enabled": True, "key": "teste-nao-usar@example.invalid",
                             "merchant_name": "TESTE NAO USAR", "merchant_city": "BRASILIA", "currency": "BRL",
                             "suggested_amounts": [10, 25, 50, 100]}, **pix),
                "buy_me_a_coffee": {"enabled": False, "url": ""},
                "github_sponsors": {"enabled": True, "url": "https://github.com/sponsors/alexpmr"}}
    raw = json.dumps(document).encode()
    files = {trust.CONFIG_URL: raw,
             trust.SIGNATURE_URL: crypto.build_signature_file(key_id, private.sign(raw))}
    return SupportService(directory, fetch=lambda url, limit: files[url], now=lambda: NOW, spawn=lambda fn: fn(),
                          trusted={key_id: base64.b64encode(public).decode()}, revoked=frozenset())


class Wiring(unittest.TestCase):
    def test_routes(self):
        for route in ('"/api/support/status"', '"/api/support/pix"', '"/api/support/open"'):
            self.assertIn(route, APP)
        # O endereço aberto vem do serviço validado, nunca do corpo da requisição.
        handler = APP[APP.index('"/api/support/open"'):APP.index('"/api/whats-new/ack"')]
        self.assertIn('support_api().url(payload.get("method"))', handler)
        self.assertNotIn('payload.get("url")', handler)

    def test_permanent_button_in_the_top_bar(self):
        header = HTML[HTML.index("<header>"):HTML.index("</header>")]
        self.assertIn('id="supportButton"', header)
        self.assertIn('<span class="supportLabel">Apoie o projeto</span>', header)
        self.assertIn('title="Apoie o projeto: contribuição voluntária.', header)
        self.assertLess(header.index('id="topUpdate"'), header.index('id="supportButton"'))     # fica à direita

    def test_redundant_access_in_help_and_about(self):
        about = HTML[HTML.index('id="viewAbout"'):HTML.index('id="viewHelp"')]
        help_ = HTML[HTML.index('id="viewHelp"'):HTML.index("</section>", HTML.index('id="viewHelp"'))]
        self.assertEqual(about.count("data-open-support"), 1)
        self.assertEqual(help_.count("data-open-support"), 1)

    def test_dialog_texts(self):
        dialog = HTML[HTML.index('<div id="supportDialog"'):HTML.index('<div id="whatsNewDialog"')]
        self.assertIn('role="dialog" aria-modal="true" aria-labelledby="supportTitle"', dialog)
        self.assertIn(">PT2VHF Support</span></h2>", dialog)
        self.assertIn("<b>Todos os aplicativos PT2VHF são 100% gratuitos, sem publicidade, assinaturas obrigatórias "
                      "ou limitações de funcionalidades.</b> <span>Sua contribuição voluntária ajuda a manter a "
                      "infraestrutura, os equipamentos de teste e o desenvolvimento de novas funcionalidades.</span>", dialog)
        # #254: o Pix é um cartão: marca, QR Code e a chave embaixo. QR e chave nascem vazios:
        # vêm da configuração validada.
        self.assertIn('<canvas id="supportQr" role="img" aria-label="QR Code Pix" hidden></canvas>'
                      '<code id="supportPixKey" translate="no"></code></div>', dialog)
        for removed in ("supportAmounts", "supportCustom", "supportPayload", "supportSavePng", "supportCopy",
                        "supportPixTitle", "Copiar chave Pix", "<button id=\"supportGenerate", "<input", "<textarea"):
            self.assertNotIn(removed, dialog)
        self.assertNotIn("/api/support/pix", HTML)
        self.assertIn("<b>" + WARNING + "</b>", dialog)
        self.assertIn("Obrigado pelo apoio! 73 de PT2VHF", dialog)
        self.assertIn('href="https://www.pt2vhf.com" target="_blank" rel="noopener noreferrer"', dialog)
        self.assertIn('id="supportClose">Fechar</button>', dialog)
        for forbidden in ("senha do banco", 'type="password"', "cartão de crédito:", "<iframe", "<form"):
            self.assertNotIn(forbidden, dialog)
        # Os links de pagamento nascem sem endereço: quem define é a configuração validada.
        self.assertNotIn("buymeacoffee.com", dialog)
        self.assertNotIn("github.com", dialog)

    def test_never_opens_by_itself(self):
        # openSupport só é chamada por clique: nenhuma chamada direta, timer ou evento de carga.
        self.assertEqual(HTML.count("openSupport()"), 1)                       # só a definição
        self.assertEqual(len(re.findall(r"openSupport\b", HTML)), 3)           # definição + 2 ligações de clique
        self.assertNotRegex(HTML, r"set(?:Timeout|Interval)\(\s*openSupport")

    def test_translations_cover_every_supported_language(self):
        line = next(l for l in HTML.splitlines() if l.startswith("for(const [lang,extra] of Object.entries({")
                    and '"Apoie o projeto"' in l)
        table = json.loads(line[line.index("{", line.index("Object.entries(")):line.rindex("))for(")])
        self.assertEqual(set(table), {"en", "es"})                              # pt é o texto de origem
        self.assertEqual(set(table["en"]), set(table["es"]))
        self.assertEqual(table["en"]["Apoie o projeto"], "Support the project")
        self.assertEqual(table["es"]["Apoie o projeto"], "Apoya el proyecto")
        self.assertIn(WARNING, table["en"])
        used = HTML.replace(line, "") + "\n".join(SUPPORT_SOURCES.values())
        for text in table["en"]:
            self.assertIn(text, used, text)                                     # toda chave é usada de fato
        self.assertTrue(all(value.strip() for lang in table.values() for value in lang.values()))

    def test_no_tracking_external_qr_or_weakened_tls(self):
        support = "\n".join(SUPPORT_SOURCES.values())
        for forbidden in ("qrserver", "chart.googleapis", "google-analytics", "gtag(", "verify=False", "CERT_NONE",
                          "_create_unverified_context", "check_hostname = False", "check_hostname=False"):
            self.assertNotIn(forbidden, support)
        script = HTML[HTML.index("// PT2VHF Support: contribuições voluntárias (Pix"):HTML.index("function notify(txt")]
        for forbidden in ("qrserver", "chart.googleapis", "analytics", "localStorage", "document.cookie", "innerHTML"):
            self.assertNotIn(forbidden, script)
        # Os únicos endereços de rede do pacote são os oficiais.
        found = set(re.findall(r"https?://[A-Za-z0-9.-]+[A-Za-z0-9/._-]*", support))
        self.assertEqual(found, {"https://www.pt2vhf.com/api/support.json", "https://www.pt2vhf.com",
                                 "https://github.com/sponsors/alexpmr", "https://buymeacoffee.com/pt2vhf"})

    def test_no_feature_depends_on_contributions(self):
        # O pacote de apoio só é usado pela rota de apoio: nenhuma função do app consulta contribuições.
        users = [p.name for p in (ROOT / "mesh_analyzer").glob("*.py")
                 if re.search(r"from \.support|import support|mesh_analyzer\.support", p.read_text(encoding="utf-8"))]
        self.assertEqual(users, ["app.py"])
        self.assertEqual(APP.count("support_api()"), 4)                         # definição + 3 rotas

    def test_dependency_is_declared(self):
        requirements = (ROOT / "requirements.txt").read_text(encoding="utf-8")
        self.assertRegex(requirements, r"(?m)^cryptography>=")

    def test_published_example_and_schema_match_the_application(self):
        from mesh_analyzer.support import schema
        folder = ROOT / "docs" / "support"
        example = schema.validate_config(schema.parse_strict((folder / "support.example.json").read_bytes(),
                                                             trust.MAX_CONFIG_BYTES))
        self.assertTrue(all(not method["enabled"] for method in example["methods"].values()),
                        "o exemplo não habilita nenhum meio nem traz dado financeiro")
        described = json.loads((folder / "support.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(tuple(described["required"]), schema._ROOT)
        for name, keys in schema._METHODS.items():
            self.assertEqual(tuple(described["properties"][name]["required"]), keys)
        self.assertEqual(described["properties"]["pix"]["properties"]["suggested_amounts"]["maxItems"],
                         schema.pix.MAX_PRESETS)
        for name in ("ARCHITECTURE", "SECURITY", "THREAT_MODEL", "DEPLOYMENT", "KEY_MANAGEMENT",
                     "INCIDENT_RESPONSE", "TEST_PLAN"):
            self.assertTrue((folder / (name + ".md")).is_file(), name)

    def test_no_production_secrets_in_the_repository(self):
        # Só a chave PÚBLICA de produção, conferida pelo mantenedor em 2026-12-02. Trocar a âncora
        # de confiança exige mudar aqui também, de propósito (docs/support/KEY_MANAGEMENT.md).
        self.assertEqual(trust.TRUSTED_KEYS, {"c166fd0e203c8a4c": "wq5Jb4iLSJ4G1O1eb8aH+rUFa2HTVQFMLYbb8PUE9GQ="})
        self.assertEqual(trust.REVOKED_KEY_IDS, frozenset())
        self.assertEqual(trust.BUYMEACOFFEE_URL, "https://buymeacoffee.com/pt2vhf")   # confirmado pelo mantenedor
        for path in list((ROOT / "docs").rglob("*")) + list((ROOT / "tools").rglob("*")) + list(
                (ROOT / "mesh_analyzer" / "support").rglob("*")):
            if path.is_file() and path.suffix in (".py", ".md", ".json", ".pem", ".key", ".txt", ".yml"):
                self.assertNotIn("PRIVATE KEY-----", path.read_text(encoding="utf-8", errors="replace"), path.name)


class Bridge(unittest.TestCase):
    PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64 + b"\x00\x00\x00\x00IEND\xaeB`\x82"

    def test_save_png_dialog_cancel_and_validation(self):
        from mesh_analyzer.desktop import PDFExportBridge
        with tempfile.TemporaryDirectory() as folder:
            destination = Path(folder) / "qr.png"
            bridge = PDFExportBridge()

            class Window:
                saved = str(destination)

                def create_file_dialog(self, *_args, **_kwargs):
                    return self.saved
            bridge._window = Window()
            data = base64.b64encode(self.PNG).decode("ascii")
            with mock.patch.dict(sys.modules, {"webview": types.SimpleNamespace(SAVE_DIALOG="save")}):
                self.assertTrue(bridge.save_png(data, "PT2VHF-Pix-QRCode.png")["saved"])
                self.assertEqual(destination.read_bytes(), self.PNG)
                bridge._window.saved = None
                self.assertTrue(bridge.save_png(data, "x.png")["cancelled"])
                for bad in ("not-base64", base64.b64encode(b"%PDF-1.4" + b"0" * 200).decode(),
                            base64.b64encode(self.PNG[:-12]).decode(), 5, "A" * 3_000_001):
                    with self.assertRaises(ValueError, msg=repr(bad)[:30]):
                        bridge.save_png(bad, "x.png")


class FakeSocket:
    """Entrega uma requisição HTTP pronta ao Handler e guarda a resposta, sem abrir porta alguma."""

    def __init__(self, request: bytes):
        self._request, self.response = io.BytesIO(request), io.BytesIO()

    def makefile(self, mode, *_args, **_kwargs):
        return self._request

    def sendall(self, data):
        self.response.write(data)

    def settimeout(self, _value):
        pass

    def setsockopt(self, *_args):
        pass


class Http(unittest.TestCase):
    """O Handler real do app, com o serviço de apoio trocado por um de teste."""

    def setUp(self):
        from mesh_analyzer.app import build_handler
        from mesh_analyzer.database import Database
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Database(Path(self.tmp.name) / "x.sqlite3")
        self.addCleanup(self.db.close)
        self.handler = build_handler(self.db, types.SimpleNamespace(), "safe-token", "<html/>",
                                     support=signed_service(Path(self.tmp.name) / "support"))

    def call(self, method, path, body=None, csrf="safe-token", host="127.0.0.1:8789"):
        data = b"" if body is None else json.dumps(body).encode()
        lines = ["%s %s HTTP/1.1" % (method, path), "Host: " + host, "Connection: close"]
        if body is not None:
            lines += ["Content-Type: application/json", "X-PT2VHF-CSRF: " + csrf, "Content-Length: %d" % len(data)]
        sock = FakeSocket("\r\n".join(lines).encode() + b"\r\n\r\n" + data)
        self.handler(sock, ("127.0.0.1", 50000), types.SimpleNamespace())
        head, _, payload = sock.response.getvalue().partition(b"\r\n\r\n")
        return int(head.split()[1]), json.loads(payload)

    def test_status_and_pix(self):
        status, body = self.call("GET", "/api/support/status")
        self.assertEqual(status, 200)
        self.assertTrue(body["available"])
        # #250: a tela mostra a chave Pix, então a situação a devolve (só na janela local).
        self.assertEqual(body["methods"]["pix"]["key"], "teste-nao-usar@example.invalid")
        status, body = self.call("POST", "/api/support/pix", {"amount": "25,00"})
        self.assertEqual((status, body["amount"]), (200, "25.00"))
        self.assertIn("540525.00", body["payload"])
        self.assertEqual(body["merchant_name"], "TESTE NAO USAR")
        status, body = self.call("POST", "/api/support/pix", {"amount": None})
        self.assertEqual((status, body["amount"]), (200, None))
        for amount in ("0", "abc", "99999999", 25, "25.001"):
            status, body = self.call("POST", "/api/support/pix", {"amount": amount})
            self.assertEqual(status, 400, amount)
            self.assertFalse(body["success"])

    def test_requests_are_protected(self):
        self.assertEqual(self.call("POST", "/api/support/pix", {"amount": "10"}, csrf="errado")[0], 403)
        self.assertEqual(self.call("GET", "/api/support/status", host="evil.example")[0], 403)
        self.assertEqual(self.call("POST", "/api/support/open", {"method": "github_sponsors"}, host="evil.example")[0], 403)

    def test_open_uses_only_the_validated_address(self):
        with mock.patch("mesh_analyzer.app.webbrowser.open", return_value=True) as opened, \
                mock.patch("mesh_analyzer.app.in_container", return_value=False):
            status, body = self.call("POST", "/api/support/open",
                                     {"method": "github_sponsors", "url": "https://evil.example/"})
            self.assertEqual((status, body["opened"], body["url"]), (200, True, "https://github.com/sponsors/alexpmr"))
            opened.assert_called_once_with("https://github.com/sponsors/alexpmr")
            for method in ("buy_me_a_coffee", "pix", "https://evil.example/", None):
                self.assertEqual(self.call("POST", "/api/support/open", {"method": method})[0], 400, method)
            opened.assert_called_once()
        with mock.patch("mesh_analyzer.app.webbrowser.open") as opened, \
                mock.patch("mesh_analyzer.app.in_container", return_value=True):
            status, body = self.call("POST", "/api/support/open", {"method": "github_sponsors"})
            self.assertEqual((status, body["opened"]), (200, False))
            opened.assert_not_called()


if __name__ == "__main__":
    unittest.main()
