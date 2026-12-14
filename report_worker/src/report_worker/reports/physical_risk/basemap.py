"""Satellite location maps from Esri World Imagery tiles.

Replaces the old cartopy map: fetch the few 256 px tiles around the site,
stitch them with Pillow and mark the site. Any failure returns None and the
report is built without the map.
"""

from __future__ import annotations

import base64
import io
import logging
import math

import httpx

logger = logging.getLogger(__name__)

TILE_URL = "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"
TILE = 256


def _pixel(lat: float, lon: float, zoom: int) -> tuple[float, float]:
    lat = max(min(lat, 85.0511), -85.0511)
    n = TILE * 2**zoom
    x = (lon + 180.0) / 360.0 * n
    y = (1 - math.log(math.tan(math.radians(lat)) + 1 / math.cos(math.radians(lat))) / math.pi) / 2 * n
    return x, y


def satellite_map(
    lat: float,
    lon: float,
    zoom: int,
    width: int = 520,
    height: int = 360,
    client: httpx.Client | None = None,
) -> str | None:
    """PNG data URI of a width x height map centred on the site, or None."""
    try:
        from PIL import Image, ImageDraw

        cx, cy = _pixel(lat, lon, zoom)
        left, top = cx - width / 2, cy - height / 2
        tx0, ty0 = int(left // TILE), int(top // TILE)
        tx1, ty1 = int((left + width) // TILE), int((top + height) // TILE)
        n = 2**zoom
        canvas = Image.new("RGB", ((tx1 - tx0 + 1) * TILE, (ty1 - ty0 + 1) * TILE), "#E8EEF2")
        own_client = client is None
        client = client or httpx.Client(timeout=15, headers={"User-Agent": "report-worker"})
        try:
            for tx in range(tx0, tx1 + 1):
                for ty in range(ty0, ty1 + 1):
                    if not 0 <= ty < n:
                        continue
                    r = client.get(TILE_URL.format(z=zoom, y=ty, x=tx % n))
                    r.raise_for_status()
                    tile = Image.open(io.BytesIO(r.content)).convert("RGB")
                    canvas.paste(tile, ((tx - tx0) * TILE, (ty - ty0) * TILE))
        finally:
            if own_client:
                client.close()

        ox, oy = left - tx0 * TILE, top - ty0 * TILE
        img = canvas.crop((int(ox), int(oy), int(ox) + width, int(oy) + height))
        draw = ImageDraw.Draw(img)
        r = 9
        draw.ellipse(
            (width / 2 - r, height / 2 - r, width / 2 + r, height / 2 + r), fill="#E53935", outline="white", width=3
        )
        out = io.BytesIO()
        img.save(out, format="PNG")
        return "data:image/png;base64," + base64.b64encode(out.getvalue()).decode("ascii")
    except Exception as exc:
        logger.warning("Base map unavailable for %s,%s (zoom %s): %s", lat, lon, zoom, exc)
        return None
