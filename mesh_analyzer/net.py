"""Contexto TLS único para todo acesso HTTPS/SMTP/MQTT do app (#218).

No .app do macOS gerado pelo PyInstaller, o OpenSSL embutido procura os
certificados raiz em caminhos da máquina de build, e o Python não consulta o
Keychain: todo HTTPS falhava com CERTIFICATE_VERIFY_FAILED. Ordem usada:

1. ``truststore``: repositório do sistema (Keychain do macOS, repositório do
   Windows, /etc/ssl no Linux), respeitando CAs corporativas e de proxy;
2. ``certifi``: pacote de CAs Mozilla embutido no app;
3. ``ssl.create_default_context()``.

A verificação de certificado e de nome do servidor nunca é desligada.
"""
from __future__ import annotations

import functools
import logging
import ssl

LOG = logging.getLogger("pt2vhf.mesh")
_BACKEND = {"name": None}


def _verifies(ctx):
    return ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname


def _truststore():
    import truststore
    return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)


def _certifi():
    import certifi
    return ssl.create_default_context(cafile=certifi.where())


@functools.lru_cache(maxsize=None)
def ssl_context():
    """Contexto TLS cliente em cache, sempre com verificação ativa."""
    for name, factory in (("truststore", _truststore), ("certifi", _certifi)):
        try:
            ctx = factory()
        except Exception as exc:  # módulo ausente no pacote ou sem repositório do sistema
            LOG.info("TLS: %s indisponível (%s)", name, exc)
            continue
        if _verifies(ctx):
            _BACKEND["name"] = name
            return ctx
        LOG.warning("TLS: %s devolveu contexto sem verificação; ignorado", name)
    _BACKEND["name"] = "system"
    return ssl.create_default_context()


def ssl_backend():
    """Origem das CAs do contexto atual: truststore, certifi ou system."""
    ssl_context()
    return _BACKEND["name"]


def reason(exc):
    """Motivo curto e legível de uma falha de rede."""
    import urllib.error
    if isinstance(exc, urllib.error.HTTPError):
        return "HTTP %d%s" % (exc.code, " (limite de uso do serviço atingido)" if exc.code == 429 else "")
    if isinstance(exc, urllib.error.URLError):
        exc = exc.reason
    text = str(exc) or type(exc).__name__
    if "CERTIFICATE_VERIFY_FAILED" in text:
        return "Certificado HTTPS não reconhecido (" + text[:80] + ")"
    if "timed out" in text.lower():
        return "tempo esgotado"
    return text[:120]
