"""PT2VHF Support: ferramenta de assinatura (tools/pt2vhf_support_signer.py).

Todas as chaves criadas aqui são DESCARTÁVEIS: nascem em pasta temporária, com senha de teste,
e somem ao fim de cada teste. Não são chaves de produção e nada é publicado.
"""
import contextlib
import importlib.util
import io
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from mesh_analyzer.support import SecurityError, SupportService, crypto, trust

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("pt2vhf_support_signer", ROOT / "tools" / "pt2vhf_support_signer.py")
signer = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(signer)

PASSPHRASE = b"senha-de-teste-descartavel"
NOW = 1_800_000_000


class Signer(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.key_path = self.dir / "TEST-ONLY-key.pem"

    def config(self, name="support.json", version=1, now=NOW, **pix):
        document = signer.new_document(version, 30, now)
        document["github_sponsors"]["enabled"] = True
        if pix:
            document["pix"].update(enabled=True, key="teste-nao-usar@example.invalid",
                                   merchant_name="TESTE NAO USAR", **pix)
        path = self.dir / name
        path.write_bytes(signer._dump(document))
        return path

    def run_cli(self, *argv, passphrase=PASSPHRASE, answer="ASSINAR"):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(signer, "_ask_passphrase", lambda confirm: passphrase), \
                mock.patch("builtins.input", lambda prompt="": answer), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = signer.main([str(a) for a in argv])
        return code, out.getvalue(), err.getvalue()

    def test_new_document_has_no_financial_data(self):
        document = signer.new_document(1, 90, NOW)
        self.assertFalse(any(document[name]["enabled"] for name in ("pix", "buy_me_a_coffee", "github_sponsors")))
        self.assertEqual((document["pix"]["key"], document["pix"]["merchant_name"]), ("", ""))
        self.assertEqual(document["buy_me_a_coffee"]["url"], "")
        self.assertEqual(list(document), ["schema_version", "config_version", "issued_at", "expires_at", "enabled",
                                          "pix", "buy_me_a_coffee", "github_sponsors"])
        self.assertEqual(document["issued_at"], "2027-01-15T08:00:00Z")
        signer.validate_bytes(signer._dump(document), NOW)

    def test_keygen_writes_only_an_encrypted_key(self):
        info = signer.generate_key(self.key_path, PASSPHRASE)
        pem = self.key_path.read_bytes()
        self.assertIn(b"BEGIN ENCRYPTED PRIVATE KEY", pem)
        self.assertNotIn(b"BEGIN PRIVATE KEY", pem)
        self.assertRegex(info["key_id"], r"^[0-9a-f]{16}$")
        self.assertTrue(info["fingerprint"].startswith("SHA256:"))
        self.assertEqual(crypto.key_id(crypto.decode_public_key(info["public_key"])), info["key_id"])
        self.assertFalse(info["trusted_by_app"])
        self.assertEqual(set(info), {"algorithm", "key_id", "fingerprint", "public_key", "trusted_by_app",
                                     "revoked_in_app", "trust_py_line"})

    def test_keygen_refuses_weak_passphrase_overwrite_and_git_repositories(self):
        with self.assertRaises(signer.SignerError):
            signer.generate_key(self.key_path, b"curta")
        self.assertFalse(self.key_path.exists())
        signer.generate_key(self.key_path, PASSPHRASE)
        before = self.key_path.read_bytes()
        with self.assertRaises(signer.SignerError):
            signer.generate_key(self.key_path, PASSPHRASE)
        self.assertEqual(self.key_path.read_bytes(), before)
        repo = self.dir / "repo"
        (repo / ".git").mkdir(parents=True)
        (repo / "keys").mkdir()
        with self.assertRaises(signer.SignerError):
            signer.generate_key(repo / "keys" / "TEST-ONLY.pem", PASSPHRASE)
        self.assertEqual(list((repo / "keys").iterdir()), [])
        with self.assertRaises(signer.SignerError):
            signer.generate_key(ROOT / "TEST-ONLY-nunca-deve-existir.pem", PASSPHRASE)
        self.assertFalse((ROOT / "TEST-ONLY-nunca-deve-existir.pem").exists())

    def test_wrong_passphrase_and_unprotected_key(self):
        signer.generate_key(self.key_path, PASSPHRASE)
        with self.assertRaises(signer.SignerError):
            signer.load_key(self.key_path, b"outra-senha-qualquer")
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        plain = self.dir / "TEST-ONLY-plain.pem"
        plain.write_bytes(Ed25519PrivateKey.generate().private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        with self.assertRaises(signer.SignerError):
            signer.load_key(plain, PASSPHRASE)
        imported = self.dir / "TEST-ONLY-imported.pem"
        info = signer.import_key(plain, imported, PASSPHRASE)
        self.assertIn(b"ENCRYPTED", imported.read_bytes())
        self.assertEqual(signer.public_info(signer._public_raw(signer.load_key(imported, PASSPHRASE)))["key_id"],
                         info["key_id"])

    def test_sign_and_verify_round_trip(self):
        info = signer.generate_key(self.key_path, PASSPHRASE)
        path = self.config(suggested_amounts=[10, 25])
        raw = path.read_bytes()
        result = signer.sign_file(path, signer.load_key(self.key_path, PASSPHRASE), now=NOW)
        signature = Path(result["signature"])
        self.assertEqual(signature.name, "support.json.sig")
        self.assertEqual(path.read_bytes(), raw)                       # o arquivo assinado não é reescrito
        trusted = {info["key_id"]: info["public_key"]}
        self.assertEqual(crypto.verify(raw, signature.read_bytes(), trusted, ()), info["key_id"])
        checked = signer.verify_files(path, signature, info["public_key"], NOW)
        self.assertEqual(checked["key_id"], info["key_id"])
        # Chave de teste não é âncora de confiança do aplicativo.
        with self.assertRaises(SecurityError):
            signer.verify_files(path, signature, None, NOW)
        path.write_bytes(raw.replace(b"TESTE NAO USAR", b"OUTRA PESSOA  "))
        with self.assertRaises(SecurityError):
            signer.verify_files(path, signature, info["public_key"], NOW)

    def test_signed_files_are_accepted_by_the_application(self):
        info = signer.generate_key(self.key_path, PASSPHRASE)
        path = self.config(suggested_amounts=[10, 25, 50, 100])
        result = signer.sign_file(path, signer.load_key(self.key_path, PASSPHRASE), self.dir / "publicar", now=NOW)
        files = {trust.CONFIG_URL: Path(result["config"]).read_bytes(),
                 trust.SIGNATURE_URL: Path(result["signature"]).read_bytes()}
        service = SupportService(self.dir / "perfil", fetch=lambda url, limit: files[url], now=lambda: NOW + 60,
                                 spawn=lambda fn: fn(), trusted={info["key_id"]: info["public_key"]},
                                 revoked=frozenset())
        status = service.status()
        self.assertTrue(status["available"], status)
        self.assertEqual(status["methods"]["pix"]["amounts"], ["10.00", "25.00", "50.00", "100.00"])

    def test_sign_refuses_invalid_expired_and_rolled_back(self):
        signer.generate_key(self.key_path, PASSPHRASE)
        private = signer.load_key(self.key_path, PASSPHRASE)
        bad = self.config("ruim.json")
        document = json.loads(bad.read_text())
        document["github_sponsors"]["url"] = "https://github.com/sponsors/outra-pessoa"
        bad.write_bytes(signer._dump(document))
        with self.assertRaises(SecurityError):
            signer.sign_file(bad, private, now=NOW)
        self.assertFalse((self.dir / "ruim.json.sig").exists())
        path = self.config()
        with self.assertRaises(SecurityError):
            signer.sign_file(path, private, now=NOW + 31 * 86400)       # vencida
        previous = self.config("publicado.json", version=5)
        for version in (4, 5):
            with self.assertRaises(signer.SignerError):
                signer.sign_file(self.config("novo.json", version=version, suggested_amounts=[10]), private,
                                 previous_path=previous, now=NOW)
        signer.sign_file(self.config("novo.json", version=6), private, previous_path=previous, now=NOW)

    def test_sign_refuses_file_changed_after_review(self):
        signer.generate_key(self.key_path, PASSPHRASE)
        path = self.config()
        reviewed = path.read_bytes()
        path.write_bytes(reviewed.replace(b'"config_version": 1', b'"config_version": 2'))
        with self.assertRaises(signer.SignerError):
            signer.sign_file(path, signer.load_key(self.key_path, PASSPHRASE), now=NOW, raw=reviewed)
        self.assertFalse((self.dir / "support.json.sig").exists())

    def test_stamp_bumps_version_and_dates(self):
        path = self.config(version=3)
        document = signer.stamp(path, days=60, now=NOW + 86400)
        self.assertEqual(document["config_version"], 4)
        self.assertEqual(document["issued_at"], "2027-01-16T08:00:00Z")
        self.assertEqual(document["expires_at"], "2027-03-17T08:00:00Z")
        self.assertEqual(json.loads(path.read_text()), document)
        with self.assertRaises(signer.SignerError):
            signer.stamp(path, config_version=4, now=NOW)
        with self.assertRaises(SecurityError):
            signer.stamp(path, days=9999, now=NOW)

    def test_summary_shows_what_changed(self):
        old = signer.validate_bytes(self.config("a.json").read_bytes(), NOW)
        new_path = self.config("b.json", version=2, suggested_amounts=[10])
        lines = signer.summary(signer.validate_bytes(new_path.read_bytes(), NOW), new_path.read_bytes(), old)
        text = "\n".join(lines)
        self.assertIn("Versão da configuração: 2 (anterior: 1)", text)
        self.assertIn("teste-nao-usar@example.invalid", text)
        self.assertEqual([line.endswith("<-- ALTERADO") for line in lines[-3:]], [True, False, False])

    def test_command_line_never_prints_the_private_key(self):
        code, out, err = self.run_cli("keygen", "--out", self.key_path)
        self.assertEqual(code, 0, err)
        pem = self.key_path.read_text()
        body = "".join(pem.strip().splitlines()[1:-1])
        path = self.config(now=time.time(), suggested_amounts=[10])
        outputs = [out + err]
        for argv in (("pubkey", "--key", self.key_path, "--out", self.dir / "publica.json"),
                     ("validate", path), ("sign", path, "--key", self.key_path),
                     ("verify", path, self.dir / "support.json.sig")):
            code, out, err = self.run_cli(*argv)
            outputs.append(out + err)
        everything = "\n".join(outputs)
        self.assertNotIn("PRIVATE KEY", everything)
        self.assertNotIn(PASSPHRASE.decode(), everything)
        for chunk in (body[:40], body[40:80], body[-40:]):
            self.assertNotIn(chunk, everything)
        self.assertIn("key_id:", everything)
        public = json.loads((self.dir / "publica.json").read_text())
        self.assertNotIn("private", json.dumps(public).lower())
        self.assertIn("ainda não está embutida", everything)

    def test_command_line_exit_codes(self):
        self.run_cli("keygen", "--out", self.key_path)
        path = self.config(now=time.time())
        self.assertEqual(self.run_cli("validate", path)[0], 0)
        self.assertEqual(self.run_cli("sign", path, "--key", self.key_path, answer="não")[0], 2)
        self.assertFalse((self.dir / "support.json.sig").exists())
        self.assertEqual(self.run_cli("sign", path, "--key", self.key_path, passphrase=b"senha-errada-123")[0], 2)
        self.assertEqual(self.run_cli("sign", path, "--key", self.key_path)[0], 0)
        # Assinatura de chave que o app não conhece: verify sem --public recusa.
        code, _, err = self.run_cli("verify", path, self.dir / "support.json.sig")
        self.assertEqual(code, 3)
        self.assertIn("unknown_key", err)
        path.write_bytes(b'{"schema_version": 1, "schema_version": 1}')
        self.assertEqual(self.run_cli("validate", path)[0], 3)
        self.assertEqual(self.run_cli("new", "--out", path)[0], 2)          # não sobrescreve
        self.assertEqual(self.run_cli("new", "--out", self.dir / "novo.json")[0], 0)
        self.assertEqual(self.run_cli("stamp", self.dir / "novo.json", "--days", "30")[0], 0)
        self.assertEqual(json.loads((self.dir / "novo.json").read_text())["config_version"], 2)


if __name__ == "__main__":
    unittest.main()
