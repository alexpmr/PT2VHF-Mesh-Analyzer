"""Download da configuração de apoio: só HTTPS, só dos dois endereços oficiais.

Usa o contexto TLS único do app (``mesh_analyzer.net``): cadeia completa e nome do servidor
sempre conferidos, TLS 1.2 no mínimo. Não segue redirecionamento, tem tempo limite e teto de
tamanho. A requisição é um GET sem corpo, sem cookies e sem identificadores do usuário.

Toda falha vira ``TransportError``: quem chama decide se há cache válido para usar.
"""
from __future__ import annotations

import http.client
import ssl
import urllib.error
import urllib.request

from .. import __version__
from ..net import ssl_context
from . import trust
from .errors import TransportError


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Recusa qualquer redirecionamento, para qualquer destino."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise TransportError("redirect")


def tls_context() -> ssl.SSLContext:
    context = ssl_context()
    if context.minimum_version < ssl.TLSVersion.TLSv1_2:
        context.minimum_version = ssl.TLSVersion.TLSv1_2   # só eleva o piso, nunca reduz
    if (context.verify_mode != ssl.CERT_REQUIRED or not context.check_hostname
            or context.minimum_version < ssl.TLSVersion.TLSv1_2):
        raise TransportError("tls")
    return context


def _open(request, timeout):
    opener = urllib.request.build_opener(NoRedirect(), urllib.request.HTTPSHandler(context=tls_context()))
    return opener.open(request, timeout=timeout)


def fetch(url: str, max_bytes: int, *, open_=None, timeout: float = trust.TIMEOUT_SECONDS) -> bytes:
    """Baixa ``url`` (um dos dois endereços oficiais) e devolve no máximo ``max_bytes`` bytes."""
    if url not in (trust.CONFIG_URL, trust.SIGNATURE_URL):
        raise TransportError("url")
    request = urllib.request.Request(url, method="GET", headers={
        "User-Agent": "PT2VHF-Mesh-Analyzer/" + __version__, "Accept": "application/json"})
    try:
        with (open_ or _open)(request, timeout=timeout) as response:
            if response.geturl() != url:
                raise TransportError("redirect")
            if getattr(response, "status", 200) != 200:
                raise TransportError("http")
            declared = response.headers.get("Content-Length")
            if declared is not None and (not str(declared).isdigit() or int(declared) > max_bytes):
                raise TransportError("too_large")
            body = response.read(max_bytes + 1)
    except TransportError:
        raise
    except urllib.error.HTTPError as exc:
        raise TransportError("http", str(exc.code)) from None
    except (OSError, ValueError, http.client.HTTPException) as exc:
        raise TransportError("network", type(exc).__name__) from None
    if len(body) > max_bytes:
        raise TransportError("too_large")
    return body
