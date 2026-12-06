"""Idioma do sistema operacional para o primeiro uso (issue #1).

Mesma lógica do PT2VHF APRS Client (2.0.5/2.0.7): vale o primeiro idioma real do sistema
(o da interface); se o app não tem esse idioma, ou se não dá para identificar, inglês.
"""
from __future__ import annotations

import locale
import os
import subprocess
import sys
from functools import lru_cache

FALLBACK = "en"
_BY_PREFIX = {"pt": "pt", "en": "en", "es": "es", "de": "de", "fr": "fr", "it": "it", "pl": "pl", "ms": "ms", "tr": "tr"}
# Nomes longos do Windows (locale.getlocale() devolve "Portuguese_Brazil").
_BY_NAME = {"portuguese": "pt", "english": "en", "spanish": "es", "german": "de", "french": "fr",
            "italian": "it", "polish": "pl", "malay": "ms", "turkish": "tr"}


def _is_real_tag(tag) -> bool:
    raw = str(tag or "").strip().upper()
    return bool(raw) and raw not in {"C", "POSIX"} and not raw.startswith("C.")


def map_language(tag) -> str | None:
    """Converte 'pt_BR.UTF-8', 'de-AT', 'es-419', 'Portuguese_Brazil' etc. num idioma do app."""
    if not _is_real_tag(tag):
        return None
    raw = str(tag).strip().split(".")[0].split("@")[0].replace("_", "-")
    prefix = raw.split("-")[0].lower()
    return _BY_PREFIX.get(prefix) or _BY_NAME.get(prefix)


def _windows_ui_language() -> str | None:
    """Idioma da interface do Windows como tag BCP 47 ("es-419", "de-CH"), não o formato regional."""
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        lcid = int(kernel32.GetUserDefaultUILanguage())
    except Exception:
        return None
    try:
        buf = ctypes.create_unicode_buffer(85)
        if kernel32.LCIDToLocaleName(lcid, buf, len(buf), 0) and buf.value:
            return buf.value
    except Exception:
        pass
    return locale.windows_locale.get(lcid)


def _macos_language() -> str | None:
    try:
        out = subprocess.run(["defaults", "read", "-g", "AppleLanguages"], capture_output=True,
                             text=True, timeout=3).stdout
    except Exception:
        return None
    for part in out.replace("(", " ").replace(")", " ").replace(",", " ").split():
        tag = part.strip().strip('"')
        if tag:
            return tag
    return None


def _candidates() -> list[str]:
    found: list[str] = []
    override = os.environ.get("PT2VHF_LANGUAGE")  # testes e suporte
    if override:
        found.append(override)
    if sys.platform == "win32":
        found.append(_windows_ui_language() or "")
    elif sys.platform == "darwin":
        found.append(_macos_language() or "")
    for var in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
        found.extend((os.environ.get(var) or "").split(":"))
    try:
        found.append(locale.getlocale()[0] or "")
    except Exception:
        pass
    return [item for item in found if item]


@lru_cache(maxsize=1)
def system_language() -> str:
    """Idioma do app para este sistema: o do sistema se o app o tiver; senão, ou em erro, inglês."""
    try:
        candidates = _candidates()
    except Exception:
        return FALLBACK
    for tag in candidates:
        if _is_real_tag(tag):
            return map_language(tag) or FALLBACK
    return FALLBACK
