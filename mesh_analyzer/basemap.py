"""Mapa de ruas para os PDFs do planejamento (cobertura, enlace e melhor ponto).

Usa as mesmas imagens do OpenStreetMap que o mapa da tela mostra. São poucas por PDF, ficam guardadas em
disco e a origem aparece escrita no desenho. Sem internet, ou sem o Pillow, o PDF sai como antes, sem ruas.
"""
from __future__ import annotations

import logging
import math
import time
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path

LOG = logging.getLogger(__name__)
TILE_URL = "https://tile.openstreetmap.org/{z}/{x}/{y}.png"
ATTRIBUTION = "© OpenStreetMap contributors"
MAX_TILES = 20
MAX_ZOOM = 16
KEEP_S = 30 * 86400
TIMEOUT_S = 8


def _pixel(lat, lon, z):
    n = 256 * 2 ** z
    lat = math.radians(max(-85.0511, min(85.0511, lat)))
    return (lon + 180) / 360 * n, (1 - math.log(math.tan(lat) + 1 / math.cos(lat)) / math.pi) / 2 * n


class Streets:
    """Recorte do mapa de ruas entre duas coordenadas. `None` quando não dá para montar."""

    def __init__(self, cache_dir=None, getter=None):
        self.cache_dir = Path(cache_dir) if cache_dir else None
        self.getter = getter or self._get

    @staticmethod
    def _get(url):
        from .survey import _http_get
        return _http_get(url, TIMEOUT_S)

    def _tile(self, key):
        z, x, y = key
        path = self.cache_dir / str(z) / str(x) / ("%d.png" % y) if self.cache_dir else None
        old = path.read_bytes() if path is not None and path.exists() else None
        if old and time.time() - path.stat().st_mtime < KEEP_S:
            return old
        try:
            data = self.getter(TILE_URL.format(z=z, x=x, y=y))
        except Exception:
            if old:
                return old
            raise
        if path is not None:
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            except OSError:
                pass
        return data

    def __call__(self, south, west, north, east):
        try:
            return self._build(south, west, north, east)
        except Exception as exc:
            LOG.info("PDF sem o mapa de ruas: %s", type(exc).__name__)
            return None

    def _build(self, south, west, north, east):
        from PIL import Image
        for z in range(MAX_ZOOM, 0, -1):
            x0, y0 = _pixel(north, west, z)
            x1, y1 = _pixel(south, east, z)
            xs = range(int(x0 // 256), int(x1 // 256) + 1)
            ys = range(int(y0 // 256), int(y1 // 256) + 1)
            if len(xs) * len(ys) <= MAX_TILES:
                break
        else:
            return None
        n = 2 ** z
        keys = [(z, x % n, min(n - 1, max(0, y))) for y in ys for x in xs]
        sheet = Image.new("RGB", (256 * len(xs), 256 * len(ys)), (244, 247, 250))
        first = self._tile(keys[0])       # sem internet, para na primeira
        with ThreadPoolExecutor(max_workers=2) as pool:
            rest = list(pool.map(self._tile, keys[1:]))
        for i, data in enumerate([first] + rest):
            sheet.paste(Image.open(BytesIO(data)).convert("RGB"), (256 * (i % len(xs)), 256 * (i // len(xs))))
        left, top = 256 * xs[0], 256 * ys[0]
        box = (round(x0 - left), round(y0 - top), max(round(x0 - left) + 1, round(x1 - left)),
               max(round(y0 - top) + 1, round(y1 - top)))
        return sheet.crop(box)


class Layer:
    """Camada colorida e translúcida desenhada sobre as ruas, em frações de 0 a 1 da figura (0,0 = noroeste)."""

    def __init__(self, image):
        from PIL import Image, ImageDraw
        scale = max(1, math.ceil(700 / max(1, max(image.size))))
        self.base = image.resize((image.width * scale, image.height * scale)).convert("RGBA")
        self.over = Image.new("RGBA", self.base.size, (0, 0, 0, 0))
        self.draw = ImageDraw.Draw(self.over)

    def rect(self, x0, y0, x1, y1, color, alpha):
        w, h = self.base.size
        left, top, right, bottom = round(x0 * w), round(y0 * h), round(x1 * w) - 1, round(y1 * h) - 1
        if right >= left and bottom >= top:
            rgb = tuple(int(round(v * 255)) for v in (color.red, color.green, color.blue))
            self.draw.rectangle((left, top, right, bottom), fill=rgb + (int(alpha * 255),))

    def image(self):
        from PIL import Image
        return Image.alpha_composite(self.base, self.over).convert("RGB")
