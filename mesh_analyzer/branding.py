"""Single source of truth for the offline PT2VHF Mesh Analyzer brand image."""
from __future__ import annotations

import base64
import hashlib
from functools import lru_cache
from pathlib import Path

SHA256 = "42756eccfd2fca32f1de10805cb3c50a9372bbec7e95f05809791df158dd3319"
IMAGE = Path(__file__).resolve().parent.parent / "branding" / "mesh_analyzer_logo.png.b64"


@lru_cache(maxsize=1)
def brand_image_data_uri() -> str:
    text = IMAGE.read_text(encoding="ascii").strip()
    raw = base64.b64decode(text, validate=True)
    if hashlib.sha256(raw).hexdigest() != SHA256:
        raise RuntimeError("Logo PT2VHF Mesh Analyzer com integridade inválida.")
    return "data:image/png;base64," + text


# #235: banner "Powered by www.PT2VHF.com" da tela de abertura, o mesmo do PT2VHF SDR Tool v1.0.10.
BANNER_SHA256 = "e32bbad39d666df8e6f58d007f431d8f1594b8710616807100a9d789a141e8f8"
BANNER = Path(__file__).resolve().parent.parent / "branding" / "welcome-banner.jpg"


@lru_cache(maxsize=1)
def welcome_banner_data_uri() -> str:
    """Banner embutido na página (sem rede). Vazio se faltar no pacote: a tela usa o texto de reserva."""
    try:
        raw = BANNER.read_bytes()
    except OSError:
        return ""
    if hashlib.sha256(raw).hexdigest() != BANNER_SHA256:
        return ""
    return "data:image/jpeg;base64," + base64.b64encode(raw).decode("ascii")
