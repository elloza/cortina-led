"""Lo que la web pública ejecuta en el navegador (con Pyodide) para preparar un envío.

La web y el PC usan así el mismo código de dibujo. La pasarela ESP32 recibe la animación ya
empaquetada y no necesita saber nada de letras ni de imágenes.
"""

from __future__ import annotations

import base64
import json
from collections.abc import Callable, Sequence
from functools import cache

from PIL import Image
from pydantic import BaseModel, ValidationError

from . import font, protocol, scenes
from .render import Spec, render

MAGIC = b"CTN1"


class _Wrapper(BaseModel):
    spec: Spec


def pack(frames: Sequence[bytes]) -> bytes:
    """Cabecera, tamaño de cada bloque (u16) y bloques LZ4. Lo lee firmware/src/protocol.h."""
    if not 1 <= len(frames) <= protocol.MAX_FRAMES:
        raise ValueError(f"se admiten de 1 a {protocol.MAX_FRAMES} fotogramas, no {len(frames)}")
    blocks = [protocol.lz4_block(frame) for frame in frames]
    sizes = b"".join(len(block).to_bytes(2, "big") for block in blocks)
    return MAGIC + len(blocks).to_bytes(2, "big") + sizes + b"".join(blocks)


def _unlz4(block: bytes) -> bytes:
    out, at = bytearray(), 0

    def extended(value: int) -> int:
        nonlocal at
        while value >= 15:
            value += block[at]
            at += 1
            if block[at - 1] != 255:
                break
        return value

    while at < len(block):
        token = block[at]
        at += 1
        size = extended(token >> 4)
        out += block[at : at + size]
        at += size
        if at >= len(block):
            break
        offset = int.from_bytes(block[at : at + 2], "little")
        at += 2
        for _ in range(extended(token & 15) + 4):
            out.append(out[-offset])
    return bytes(out)


def reorient(data: bytes, mirror: bool, upside: bool) -> bytes:
    """Da la vuelta a una animación ya empaquetada, para las guardadas antes de recalibrar."""
    count = int.from_bytes(data[4:6], "big")
    last, at, frames = protocol.SIZE - 1, 6 + 2 * count, []
    for i in range(count):
        size = int.from_bytes(data[6 + 2 * i : 8 + 2 * i], "big")
        old = _unlz4(data[at : at + size])
        at += size
        new = bytearray()
        for column in range(protocol.SIZE):
            for row in range(protocol.SIZE):
                source = (last - column if mirror else column) * protocol.SIZE
                source += last - row if upside else row
                new += old[2 * source : 2 * source + 2]
        frames.append(bytes(new))
    return pack(frames)


def _thumbnail(name: str) -> str:
    """El fotograma más luminoso de la escena, en RGB y base64."""
    pixels = render(_Wrapper(spec={"kind": "scene", "name": name}).spec).preview()
    size = protocol.SIZE**2 * 3
    frames = [pixels[at : at + size] for at in range(0, len(pixels), size)]
    return base64.b64encode(max(frames, key=sum)).decode()


@cache
def catalog() -> dict:
    """Escenas y efectos: la web lo lleva ya escrito, para no esperar a que cargue Python."""
    return {
        "scenes": [
            {"name": name, "title": scene.title, "thumb": _thumbnail(name)}
            for name, scene in scenes.SCENES.items()
        ],
        "effects": [{"id": number, "title": title} for number, title in protocol.EFFECTS.items()],
    }


def use_browser_emoji(paint: Callable[[str], bytes]) -> None:
    """Dibuja los emojis con la fuente del móvil. ``paint`` devuelve 200x200 píxeles RGBA."""

    def draw(char: str) -> Image.Image:
        data = paint(char)
        if hasattr(data, "to_bytes"):  # un Uint8Array de JavaScript
            data = data.to_bytes()
        return Image.frombytes("RGBA", (200, 200), data)

    font.draw_emoji = draw
    font.emoji.cache_clear()


def prepare(request: str) -> str:
    """De un pedido JSON {spec, controller_side, flip, pack} a la vista previa y el paquete."""
    data = json.loads(request)
    try:
        spec = _Wrapper(spec=data["spec"]).spec
    except ValidationError as err:
        raise ValueError("Datos no válidos") from err
    rendered = render(spec)
    out = {
        "count": len(rendered.frames),
        "speed": rendered.speed,
        "note": rendered.note,
        "frames": base64.b64encode(rendered.preview()).decode(),
    }
    if data.get("pack"):
        frames = rendered.encode(data.get("controller_side", "left"), bool(data.get("flip")))
        out["pack"] = base64.b64encode(pack(frames)).decode()
    return json.dumps(out)


def answer(request: str) -> str:
    """Como ``prepare``, pero los errores para el usuario van en {"error": ...}."""
    try:
        data = json.loads(request)
        if "turn" in data:
            turned = reorient(base64.b64decode(data["pack"]), *data["turn"])
            return json.dumps({"pack": base64.b64encode(turned).decode()})
        return prepare(request)
    except ValueError as err:
        return json.dumps({"error": str(err)})
