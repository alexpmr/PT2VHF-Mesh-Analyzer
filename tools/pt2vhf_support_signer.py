#!/usr/bin/env python3
"""pt2vhf_support_signer: assina a configuração do PT2VHF Support (Ed25519).

Ferramenta de uso manual do mantenedor, numa máquina de confiança. Ela NÃO roda em CI, não
acessa a rede e não publica nada: só lê e grava arquivos locais.

    keygen       cria um par de chaves novo (arquivo protegido por senha)
    import       importa uma chave privada Ed25519 existente, regravando-a protegida por senha
    pubkey       mostra key_id, impressão digital e chave pública (o que vai para o app)
    fingerprint  mostra key_id e impressão digital de uma chave pública em Base64
    new          cria um support.json inicial, com todos os meios desabilitados
    stamp        atualiza versão, emissão e validade (UTC) de um support.json
    validate     confere um support.json com as mesmas regras do aplicativo
    sign         valida, mostra o resumo e grava support.json.sig
    verify       confere support.json + support.json.sig

A chave privada nunca é exibida, nunca vai para o log e nunca é gravada sem senha. A ferramenta
recusa gravar a chave dentro de um repositório Git. Guarde o arquivo da chave fora do GitHub,
da Hostinger, de pastas sincronizadas e de qualquer pipeline. Ver docs/support/KEY_MANAGEMENT.md.
"""
from __future__ import annotations

import argparse
import base64
import getpass
import hashlib
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402

from mesh_analyzer.support import SecurityError, crypto, pix, schema, trust  # noqa: E402
from mesh_analyzer.support.store import atomic_write  # noqa: E402

VERSION = "1.0.0"
MIN_PASSPHRASE = 12
DEFAULT_DAYS = 90


class SignerError(Exception):
    pass


def _ask_passphrase(confirm: bool) -> bytes:
    first = getpass.getpass("Senha da chave privada: ")
    if confirm and getpass.getpass("Repita a senha: ") != first:
        raise SignerError("As senhas não conferem.")
    return first.encode("utf-8")


def _inside_git_repository(path: Path) -> bool:
    folder = path.resolve().parent
    return any((parent / ".git").exists() for parent in (folder, *folder.parents))


def _public_raw(private: Ed25519PrivateKey) -> bytes:
    return private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def public_info(public_raw: bytes) -> dict:
    identifier = crypto.key_id(public_raw)
    encoded = base64.b64encode(public_raw).decode()
    return {"algorithm": trust.ALGORITHM, "key_id": identifier, "fingerprint": crypto.fingerprint(public_raw),
            "public_key": encoded, "trusted_by_app": identifier in trust.TRUSTED_KEYS,
            "revoked_in_app": identifier in trust.REVOKED_KEY_IDS,
            "trust_py_line": '    "%s": "%s",' % (identifier, encoded)}


def _write_private(path: Path, private: Ed25519PrivateKey, passphrase: bytes) -> None:
    if len(passphrase) < MIN_PASSPHRASE:
        raise SignerError("Use uma senha com pelo menos %d caracteres." % MIN_PASSPHRASE)
    if _inside_git_repository(path):
        raise SignerError("Recusado: %s fica dentro de um repositório Git. Escolha uma pasta fora dele." % path.parent)
    if path.exists():
        raise SignerError("Recusado: %s já existe. A ferramenta não sobrescreve chaves." % path)
    pem = private.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.BestAvailableEncryption(passphrase))
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(handle, "wb") as stream:
        stream.write(pem)


def generate_key(path, passphrase: bytes) -> dict:
    """Cria um par Ed25519 e grava a chave privada cifrada em ``path``. Devolve só dados públicos."""
    private = Ed25519PrivateKey.generate()
    _write_private(Path(path), private, passphrase)
    return public_info(_public_raw(private))


def import_key(source, path, passphrase: bytes, source_passphrase: bytes | None = None) -> dict:
    """Regrava em ``path``, protegida por senha, uma chave Ed25519 privada em PEM já existente."""
    try:
        private = serialization.load_pem_private_key(Path(source).read_bytes(), password=source_passphrase)
    except (ValueError, TypeError, OSError):
        raise SignerError("Não foi possível ler a chave de origem (arquivo ou senha incorretos).") from None
    if not isinstance(private, Ed25519PrivateKey):
        raise SignerError("A chave de origem não é Ed25519.")
    _write_private(Path(path), private, passphrase)
    return public_info(_public_raw(private))


def load_key(path, passphrase: bytes) -> Ed25519PrivateKey:
    try:
        data = Path(path).read_bytes()
    except OSError:
        raise SignerError("Arquivo da chave não encontrado: %s" % path) from None
    if b"ENCRYPTED" not in data:
        raise SignerError("A chave não está protegida por senha. Use o comando import para protegê-la.")
    try:
        private = serialization.load_pem_private_key(data, password=passphrase)
    except (ValueError, TypeError):
        raise SignerError("Senha incorreta ou arquivo de chave inválido.") from None
    if not isinstance(private, Ed25519PrivateKey):
        raise SignerError("A chave não é Ed25519.")
    return private


def _iso(moment: float) -> str:
    return datetime.fromtimestamp(int(moment), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _dump(document: dict) -> bytes:
    return (json.dumps(document, ensure_ascii=True, indent=2) + "\n").encode("ascii")


def new_document(config_version: int = 1, days: int = DEFAULT_DAYS, now: float | None = None) -> dict:
    """Configuração inicial, com todos os meios desabilitados e nenhum dado financeiro."""
    now = time.time() if now is None else now
    return {"schema_version": schema.SCHEMA_VERSION, "product": schema.PRODUCT,
            "config_version": config_version, "issued_at": _iso(now), "expires_at": _iso(now + days * 86400),
            "methods": {
                "pix": {"enabled": False, "key": "", "merchant_name": "", "merchant_city": "", "txid": "***",
                        "amounts": ["10.00", "25.00", "50.00", "100.00"], "allow_custom": True,
                        "min_amount": "1.00", "max_amount": "5000.00"},
                "buymeacoffee": {"enabled": False, "url": ""},
                "github_sponsors": {"enabled": False, "url": ""}}}


def stamp(path, config_version: int | None = None, days: int = DEFAULT_DAYS, now: float | None = None) -> dict:
    """Atualiza versão (por padrão, +1), emissão (agora, UTC) e validade de ``path``."""
    now = time.time() if now is None else now
    path = Path(path)
    document = schema.parse_strict(path.read_bytes(), trust.MAX_CONFIG_BYTES)
    current = document.get("config_version")
    if type(current) is not int:
        raise SignerError("config_version ausente ou inválido.")
    document["config_version"] = current + 1 if config_version is None else config_version
    if document["config_version"] <= current and config_version is not None:
        raise SignerError("A versão nova precisa ser maior que a atual (%d)." % current)
    document["issued_at"], document["expires_at"] = _iso(now), _iso(now + days * 86400)
    schema.validate_config(document)
    atomic_write(path, _dump(document))
    return document


def validate_bytes(raw: bytes, now: float | None = None) -> dict:
    """Mesmas regras do aplicativo: JSON estrito, esquema e validade."""
    config = schema.validate_config(schema.parse_strict(raw, trust.MAX_CONFIG_BYTES))
    schema.check_validity(config, time.time() if now is None else now)
    return config


def summary(config: dict, raw: bytes, previous: dict | None = None) -> list[str]:
    """Resumo legível do que será assinado, para conferência antes de confirmar."""
    lines = ["Versão da configuração: %d%s" % (config["config_version"],
                                              "" if previous is None else " (anterior: %d)" % previous["config_version"]),
             "Emitida em:  %s" % _iso(config["issued_at"]),
             "Válida até:  %s (%d dias)" % (_iso(config["expires_at"]),
                                             (config["expires_at"] - config["issued_at"]) // 86400),
             "SHA-256:     %s" % hashlib.sha256(raw).hexdigest()]
    labels = {"pix": "Pix", "buymeacoffee": "Buy Me a Coffee", "github_sponsors": "GitHub Sponsors"}
    for name, label in labels.items():
        method = config["methods"][name]
        before = None if previous is None else previous["methods"][name]
        if not method["enabled"]:
            text = "desabilitado"
        elif name == "pix":
            text = "chave (%s) %s | beneficiário %s, %s | valores %s%s | faixa %s a %s" % (
                method["key_type"], method["key"], method["merchant_name"], method["merchant_city"],
                ", ".join(pix.format_amount(a) for a in method["amounts"]),
                " + outro valor" if method["allow_custom"] else "",
                pix.format_amount(method["min_amount"]), pix.format_amount(method["max_amount"]))
        else:
            text = method["url"]
        changed = "" if before is None or before == method else "   <-- ALTERADO"
        lines.append("%-16s %s%s" % (label + ":", text, changed))
    return lines


def sign_file(config_path, private: Ed25519PrivateKey, out_dir=None, previous_path=None,
              now: float | None = None, raw: bytes | None = None) -> dict:
    """Valida ``config_path``, assina os bytes exatos dele e grava ``<nome>.sig``.

    ``raw``: os bytes já conferidos pelo operador. Se o arquivo mudou desde então, nada é gravado.
    """
    config_path = Path(config_path)
    if raw is None:
        raw = config_path.read_bytes()
    elif config_path.read_bytes() != raw:
        raise SignerError("O arquivo mudou depois da conferência. Nada foi assinado.")
    config = validate_bytes(raw, now)
    previous = None
    if previous_path:
        previous_raw = Path(previous_path).read_bytes()
        previous = schema.validate_config(schema.parse_strict(previous_raw, trust.MAX_CONFIG_BYTES))
        if config["config_version"] < previous["config_version"] or (
                config["config_version"] == previous["config_version"] and raw != previous_raw):
            raise SignerError("A versão precisa ser maior que a anterior (%d): o aplicativo recusa "
                              "retrocesso e reúso de versão." % previous["config_version"])
    public_raw = _public_raw(private)
    info = public_info(public_raw)
    if info["revoked_in_app"]:
        raise SignerError("Esta chave consta como revogada no aplicativo. Não assine com ela.")
    signature_raw = crypto.build_signature_file(info["key_id"], private.sign(raw))
    # Confere o resultado como o aplicativo conferiria, antes de gravar qualquer coisa.
    crypto.verify(raw, signature_raw, {info["key_id"]: info["public_key"]}, frozenset())
    target = Path(out_dir) if out_dir else config_path.parent
    if target.resolve() != config_path.parent.resolve():
        atomic_write(target / config_path.name, raw)
    atomic_write(target / (config_path.name + ".sig"), signature_raw)
    return {"key": info, "summary": summary(config, raw, previous), "config": str(target / config_path.name),
            "signature": str(target / (config_path.name + ".sig"))}


def verify_files(config_path, signature_path, public_key: str | None = None, now: float | None = None) -> dict:
    """Confere assinatura e conteúdo. Sem ``public_key``, usa as chaves embutidas no aplicativo."""
    raw, signature_raw = Path(config_path).read_bytes(), Path(signature_path).read_bytes()
    if public_key:
        identifier = crypto.key_id(crypto.decode_public_key(public_key))
        used = crypto.verify(raw, signature_raw, {identifier: public_key}, frozenset())
    else:
        used = crypto.verify(raw, signature_raw)
    return {"key_id": used, "config": validate_bytes(raw, now)}


def _print_key(info: dict) -> None:
    print("Algoritmo:          %s" % info["algorithm"])
    print("key_id:             %s" % info["key_id"])
    print("Impressão digital:  %s" % info["fingerprint"])
    print("Chave pública:      %s" % info["public_key"])
    print("No aplicativo:      %s" % ("REVOGADA" if info["revoked_in_app"] else
                                       "confiável" if info["trusted_by_app"] else "ainda não embutida"))
    if not info["trusted_by_app"]:
        print("Linha para TRUSTED_KEYS em mesh_analyzer/support/trust.py:")
        print(info["trust_py_line"])


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="pt2vhf_support_signer", description=__doc__.split("\n\n")[0])
    parser.add_argument("--version", action="version", version="pt2vhf_support_signer " + VERSION)
    commands = parser.add_subparsers(dest="command", required=True)
    keygen = commands.add_parser("keygen", help="cria um par de chaves novo")
    keygen.add_argument("--out", required=True, help="arquivo da chave privada (fora de repositórios Git)")
    import_ = commands.add_parser("import", help="importa uma chave privada Ed25519 em PEM")
    import_.add_argument("--in", dest="source", required=True)
    import_.add_argument("--out", required=True)
    import_.add_argument("--source-encrypted", action="store_true", help="a chave de origem tem senha")
    pubkey = commands.add_parser("pubkey", help="mostra os dados públicos de uma chave")
    pubkey.add_argument("--key", required=True)
    pubkey.add_argument("--out", help="grava os dados públicos em JSON (sem a chave privada)")
    fingerprint = commands.add_parser("fingerprint", help="impressão digital de uma chave pública")
    fingerprint.add_argument("--public", required=True, help="chave pública em Base64")
    new = commands.add_parser("new", help="cria um support.json inicial")
    new.add_argument("--out", required=True)
    new.add_argument("--config-version", type=int, default=1)
    new.add_argument("--days", type=int, default=DEFAULT_DAYS)
    stamp_ = commands.add_parser("stamp", help="atualiza versão, emissão e validade")
    stamp_.add_argument("config")
    stamp_.add_argument("--config-version", type=int)
    stamp_.add_argument("--days", type=int, default=DEFAULT_DAYS)
    validate = commands.add_parser("validate", help="confere um support.json")
    validate.add_argument("config")
    sign = commands.add_parser("sign", help="assina um support.json")
    sign.add_argument("config")
    sign.add_argument("--key", required=True)
    sign.add_argument("--previous", help="support.json publicado hoje, para comparar e impedir retrocesso")
    sign.add_argument("--out-dir", help="pasta de saída (padrão: a do support.json)")
    sign.add_argument("--yes", action="store_true", help="não pede a confirmação digitada")
    verify = commands.add_parser("verify", help="confere support.json e support.json.sig")
    verify.add_argument("config")
    verify.add_argument("signature")
    verify.add_argument("--public", help="chave pública em Base64 (padrão: as embutidas no aplicativo)")
    return parser


def main(argv=None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "keygen":
            print("Criando uma chave de assinatura NOVA. Faça isto só numa máquina de confiança.")
            _print_key(generate_key(args.out, _ask_passphrase(True)))
            print("Chave privada gravada (cifrada) em: %s" % args.out)
            print("Faça uma cópia de segurança offline e guarde a senha separadamente.")
        elif args.command == "import":
            source_passphrase = getpass.getpass("Senha da chave de origem: ").encode() if args.source_encrypted else None
            _print_key(import_key(args.source, args.out, _ask_passphrase(True), source_passphrase))
            print("Chave privada gravada (cifrada) em: %s. Apague a cópia sem senha." % args.out)
        elif args.command == "pubkey":
            info = public_info(_public_raw(load_key(args.key, _ask_passphrase(False))))
            _print_key(info)
            if args.out:
                atomic_write(Path(args.out), (json.dumps(info, indent=2) + "\n").encode("ascii"))
        elif args.command == "fingerprint":
            _print_key(public_info(crypto.decode_public_key(args.public)))
        elif args.command == "new":
            path = Path(args.out)
            if path.exists():
                raise SignerError("Recusado: %s já existe." % path)
            atomic_write(path, _dump(new_document(args.config_version, args.days)))
            print("Criado %s com todos os meios desabilitados. Edite, confira e assine." % path)
        elif args.command == "stamp":
            document = stamp(args.config, args.config_version, args.days)
            print("Versão %d, emitida em %s, válida até %s." % (
                document["config_version"], document["issued_at"], document["expires_at"]))
        elif args.command == "validate":
            raw = Path(args.config).read_bytes()
            print("\n".join(summary(validate_bytes(raw), raw)))
            print("Configuração válida.")
        elif args.command == "sign":
            raw = Path(args.config).read_bytes()
            previous = None
            if args.previous:
                previous = schema.validate_config(
                    schema.parse_strict(Path(args.previous).read_bytes(), trust.MAX_CONFIG_BYTES))
            print("\n".join(summary(validate_bytes(raw), raw, previous)))
            if not args.yes and input('Confira os dados acima. Digite ASSINAR para continuar: ').strip() != "ASSINAR":
                raise SignerError("Assinatura cancelada.")
            result = sign_file(args.config, load_key(args.key, _ask_passphrase(False)), args.out_dir, args.previous,
                               raw=raw)
            print("Assinado com a chave %s (%s)." % (result["key"]["key_id"], result["key"]["fingerprint"]))
            if not result["key"]["trusted_by_app"]:
                print("ATENÇÃO: esta chave ainda não está embutida no aplicativo; ele vai recusar esta assinatura.")
            print("Arquivos para publicar:\n  %s\n  %s" % (result["config"], result["signature"]))
        elif args.command == "verify":
            result = verify_files(args.config, args.signature, args.public)
            print("Assinatura válida (chave %s). Configuração versão %d, válida." % (
                result["key_id"], result["config"]["config_version"]))
    except SignerError as exc:
        print("Erro: %s" % exc, file=sys.stderr)
        return 2
    except SecurityError as exc:
        print("Recusado pelas regras do aplicativo: %s" % exc, file=sys.stderr)
        return 3
    except OSError as exc:
        print("Erro de arquivo: %s" % exc, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
