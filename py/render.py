"""Convierte texto, imágenes y escenas en fotogramas de 20x20."""

from __future__ import annotations

import base64
import binascii
import colorsys
import io
import math
import warnings
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Literal

from PIL import Image, ImageEnhance, ImageOps, UnidentifiedImageError
from pydantic import BaseModel, Field

from . import font, scenes
from .protocol import MAX_FRAMES, RGB, SIZE, encode_frame, pack_pixel, unpack_pixel

MAX_STEP = 4
MAX_SOURCE_PIXELS = 50_000_000
MAX_SOURCE_FRAMES = 2000
CHRISTMAS = ((255, 0, 0), (0, 220, 0), (255, 170, 60))

HexColor = Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")]


class TextSpec(BaseModel):
    kind: Literal["text"] = "text"
    text: str = Field(min_length=1, max_length=300)
    mode: Literal["scroll", "static"] = "scroll"
    size: Literal["tiny", "small", "big"] = "big"
    palette: Literal["solid", "rainbow", "christmas"] = "solid"
    color: HexColor = "#ff0000"
    background: HexColor = "#000000"


class ImageSpec(BaseModel):
    kind: Literal["image"] = "image"
    data: str = Field(description="Imagen o GIF en base64 (se admite una URL data:)")
    fit: Literal["contain", "cover", "stretch"] = "cover"
    enhance: bool = Field(True, description="Más contraste y saturación, para fotos")


class SceneSpec(BaseModel):
    kind: Literal["scene"] = "scene"
    name: str


Spec = Annotated[TextSpec | ImageSpec | SceneSpec, Field(discriminator="kind")]


@dataclass
class Rendered:
    frames: list[Image.Image]
    speed: int  # velocidad recomendada (1-100)
    note: str = ""

    def encode(self, controller_side: str, flip: bool) -> list[bytes]:
        return [encode_frame(_pixels(f), controller_side, flip) for f in self.frames]

    def preview(self) -> bytes:
        """RGB de todos los fotogramas, con los colores que la cortina puede guardar."""
        return bytes(
            channel
            for frame in self.frames
            for pixel in _pixels(frame)
            for channel in unpack_pixel(pack_pixel(pixel))
        )


def _pixels(image: Image.Image) -> list[RGB]:
    raw = image.convert("RGB").tobytes()
    return list(zip(raw[::3], raw[1::3], raw[2::3], strict=True))


def parse_hex(value: str) -> RGB:
    red, green, blue = bytes.fromhex(value.removeprefix("#"))
    return red, green, blue


# La relación entre velocidad y tiempo no está documentada: es una curva ajustada a ojo
# (0-10: unos 5 s por fotograma; 50: algo más de medio segundo; 100: muy rápido).
def seconds_per_frame(speed: int) -> float:
    return 5.0 * 0.01 ** ((max(speed, 10) - 10) / 90)


def speed_for(seconds: float) -> int:
    speed = 10 + 90 * math.log(max(seconds, 0.001) / 5.0) / math.log(0.01)
    return max(1, min(100, round(speed)))


def render(spec: TextSpec | ImageSpec | SceneSpec) -> Rendered:
    if isinstance(spec, TextSpec):
        return _static_text(spec) if spec.mode == "static" else _scrolling_text(spec)
    if isinstance(spec, ImageSpec):
        return _image(spec)
    if spec.name not in scenes.SCENES:
        raise ValueError(f"No existe la escena '{spec.name}'")
    scene = scenes.SCENES[spec.name]
    return Rendered(scene.draw(), scene.speed)


# --- Texto ----------------------------------------------------------------------------


def _hue(position: float) -> RGB:
    r, g, b = colorsys.hsv_to_rgb(position % 1, 1, 1)
    return round(r * 255), round(g * 255), round(b * 255)


def _paint(text: str, spec: TextSpec, period: Callable[[int], int]) -> Image.Image:
    """Línea coloreada (RGBA, fondo transparente) recortada en alto a lo que ocupa.

    ``period`` da, a partir del ancho, en cuántos píxeles da una vuelta el arcoíris.
    """
    letters, pictures, spans = font.line(text, spec.size)
    ink = Image.new("RGB", letters.size, spec.color)
    if spec.palette == "rainbow":
        total = period(letters.width)
        for x in range(letters.width):
            ink.paste(_hue(x / total), (x, 0, x + 1, letters.height))
    elif spec.palette == "christmas":
        for i, (x, width) in enumerate(spans):
            ink.paste(CHRISTMAS[i % len(CHRISTMAS)], (x, 0, x + width, letters.height))
    ink.putalpha(letters)
    ink.alpha_composite(pictures)
    box = ink.getchannel("A").getbbox()
    if box is None:
        raise ValueError("El texto está vacío")
    return ink.crop((0, box[1], ink.width, box[3]))


def _scrolling_text(spec: TextSpec) -> Rendered:
    def period(width: int) -> int:
        # Con hueco entre repeticiones y múltiplo del paso, para que el bucle no salte.
        base = max(width + 10, SIZE + 8)
        step = math.ceil(base / MAX_FRAMES)
        return math.ceil(base / step) * step

    strip = _paint(" ".join(spec.text.split()), spec, period)
    total = period(strip.width)
    step = math.ceil(total / MAX_FRAMES)
    if step > MAX_STEP:
        hint = " Prueba con una letra más pequeña." if spec.size != "tiny" else ""
        raise ValueError(f"El texto es demasiado largo para la memoria de la cortina.{hint}")
    top = (SIZE - strip.height) // 2
    frames = []
    for offset in range(0, total, step):
        frame = Image.new("RGB", (SIZE, SIZE), spec.background)
        # Empieza entrando por la derecha, con la cola de la repetición anterior delante.
        for x in (SIZE - offset - total, SIZE - offset, SIZE - offset + total):
            if -strip.width < x < SIZE:
                frame.paste(strip, (x, top), strip)
        frames.append(frame)
    note = f"Texto largo: avanza de {step} en {step} píxeles." if step > 1 else ""
    return Rendered(frames, speed_for(0.09 * step), note)


def _static_text(spec: TextSpec) -> Rendered:
    lines = [
        _paint(text.strip(), spec, lambda width: max(width, SIZE))
        for text in spec.text.splitlines()
        if text.strip()
    ]
    if not lines:
        raise ValueError("El texto está vacío")
    height = sum(line.height for line in lines) + len(lines) - 1
    if height > SIZE or any(line.width > SIZE for line in lines):
        raise ValueError(
            "El texto fijo no cabe en 20x20. Prueba con una letra más pequeña, repártelo en "
            "varias líneas o usa el modo desplazable."
        )
    frame = Image.new("RGB", (SIZE, SIZE), spec.background)
    y = (SIZE - height) // 2
    for line in lines:
        frame.paste(line, ((SIZE - line.width) // 2, y), line)
        y += line.height + 1
    return Rendered([frame], 50)


# --- Imágenes -------------------------------------------------------------------------


def _image(spec: ImageSpec) -> Rendered:
    data = spec.data.partition(",")[2] if spec.data.startswith("data:") else spec.data
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)
            source = Image.open(io.BytesIO(base64.b64decode(data, validate=True)))
    except (binascii.Error, UnidentifiedImageError, Image.DecompressionBombError) as err:
        raise ValueError("No reconozco ese archivo como imagen") from err
    if source.width * source.height > MAX_SOURCE_PIXELS:
        raise ValueError("La imagen es demasiado grande")
    count = getattr(source, "n_frames", 1)
    if count > MAX_SOURCE_FRAMES:
        raise ValueError(f"El GIF tiene demasiados fotogramas ({count})")

    shots: list[Image.Image] = []
    durations: list[int] = []
    try:
        if count == 1:
            return Rendered([_fit(ImageOps.exif_transpose(source), spec)], 50)
        for index in range(count):
            source.seek(index)
            shots.append(_fit(source, spec))
            durations.append(int(source.info.get("duration") or 100))
    except (OSError, SyntaxError) as err:
        raise ValueError("La imagen está dañada") from err

    # La cortina reproduce a ritmo constante: el GIF se muestrea a intervalos iguales.
    total = sum(durations)
    if min(durations) == max(durations) and count <= MAX_FRAMES:
        return Rendered(shots, speed_for(total / count / 1000))
    wanted = min(MAX_FRAMES, max(count, round(total / max(min(durations), 40))))
    frames = []
    index, end = 0, durations[0]
    for k in range(wanted):
        while k * total / wanted >= end and index < count - 1:
            index += 1
            end += durations[index]
        frames.append(shots[index])
    note = f"GIF de {count} fotogramas reducido a {wanted}." if wanted < count else ""
    return Rendered(frames, speed_for(total / wanted / 1000), note)


def _fit(source: Image.Image, spec: ImageSpec) -> Image.Image:
    rgba = source.convert("RGBA")
    flat = Image.new("RGB", rgba.size)
    flat.paste(rgba, (0, 0), rgba)
    box = (SIZE, SIZE)
    if spec.fit == "stretch":
        small = flat.resize(box, Image.Resampling.BOX)
    elif spec.fit == "contain":
        small = ImageOps.pad(flat, box, Image.Resampling.BOX)
    else:
        small = ImageOps.fit(flat, box, Image.Resampling.BOX)
    if spec.enhance:
        # Los LED lavan los colores: sin esto las fotos se ven blanquecinas.
        small = ImageEnhance.Color(small).enhance(1.6)
        small = small.point([round(255 * (i / 255) ** 1.5) for i in range(256)] * 3)
    return small
