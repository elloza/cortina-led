"""Protocolo BLE de la cortina IOTBT (producto 0x00C2). Sin E/S: solo bytes.

Derivado de la ingeniería inversa de oliv3r/ha-surplife-ble y NathanBland/ha-surplife-ble
(MIT, ver THIRD_PARTY_NOTICES.md). Se escribe en FF01 y se escucha en FF02. El servicio
FE00/FF11 es la actualización de firmware: este programa no lo usa nunca.
"""

from __future__ import annotations

import colorsys
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from functools import lru_cache

PRODUCT_ID = 0x00C2
WRITE_UUID = "0000ff01-0000-1000-8000-00805f9b34fb"
NOTIFY_UUID = "0000ff02-0000-1000-8000-00805f9b34fb"

SIZE = 20
PIXELS = SIZE * SIZE
FRAME_BYTES = PIXELS * 2
MAX_FRAMES = 128  # 102400 bytes de memoria / 800 por fotograma
MAX_WRITE = 182  # tamaño de trama que usa la app oficial

CMD_DATA = 0x0A
CMD_CONTROL = 0x0B

MODES = {0x62: "inicial", 0x66: "color", 0x67: "efecto", 0x74: "animacion"}

EFFECTS = {
    1: "Destellos de color",
    2: "Arcoíris diagonal",
    3: "Arcoíris en columnas",
    4: "Arcoíris a cuadros",
    5: "Arcoíris en líneas",
    6: "Rayas azules y blancas",
    7: "Barrido morado y cian",
    8: "Bandas primarias",
    9: "Relleno arcoíris",
    10: "Arcoíris apilado",
    11: "Arcoíris apilado lateral",
    12: "Lluvia de hielo",
    13: "Bandas arcoíris",
    14: "Ruido RGB",
    15: "Lluvia morada",
    16: "Cruce rojo y azul",
    17: "Ciclo de color",
}

RGB = tuple[int, int, int]


class Rejected(RuntimeError):
    """La cortina ha respondido con un error."""


def _check(name: str, value: int, low: int, high: int) -> None:
    if not low <= value <= high:
        raise ValueError(f"{name} debe estar entre {low} y {high}")


# --- Transporte -----------------------------------------------------------------------


def frame_message(payload: bytes, seq: int, cmd: int, max_write: int = MAX_WRITE) -> list[bytes]:
    """Envuelve un mensaje en una trama, o en varios segmentos si no cabe."""
    size = len(payload).to_bytes(2, "big")
    if len(payload) <= max_write - 8:
        return [bytes((0x00, seq, 0x80, 0x00)) + size + bytes((len(payload) + 1, cmd)) + payload]
    first = max_write - 8
    out = [bytes((0x40, seq, 0x00, 0x00)) + size + bytes((max_write - 7, cmd)) + payload[:first]]
    chunk = max_write - 5
    rest = [payload[i : i + chunk] for i in range(first, len(payload), chunk)]
    for index, part in enumerate(rest, 1):
        number = index | (0x8000 if index == len(rest) else 0)
        out.append(bytes((0x40, seq)) + number.to_bytes(2, "big") + bytes((len(part),)) + part)
    return out


def unwrap(packet: bytes) -> bytes:
    """Quita la cabecera de transporte de una notificación."""
    if len(packet) >= 8 and packet[2:4] == b"\x80\x00":
        return packet[8 : 8 + max(packet[6] - 1, 0)]
    return packet


# --- Órdenes: cada una devuelve (mensaje, código de orden) ----------------------------


def _with_sum(inner: bytes) -> bytes:
    return inner + bytes((sum(inner) & 0xFF,))


def query() -> tuple[bytes, int]:
    return bytes.fromhex("ea818a8b"), CMD_DATA


def power(on: bool) -> tuple[bytes, int]:
    inner = bytes((0x3B, 0x23 if on else 0x24, 0, 0, 0, 0, 0, 0, 0, 0x32, 0, 0))
    return _with_sum(inner), CMD_CONTROL


def color(rgb: RGB, brightness: int = 100) -> tuple[bytes, int]:
    """Toda la cortina de un color. El brillo va aparte: el valor del RGB se ignora."""
    _check("brillo", brightness, 0, 100)
    h, s, _ = colorsys.rgb_to_hsv(*(c / 255 for c in rgb))
    packed = (round(h * 360) % 360) << 7 | round(s * 100)
    inner = bytes((0x3B, 0xA1)) + packed.to_bytes(2, "big") + bytes((brightness,)) + bytes(7)
    return _with_sum(inner), CMD_CONTROL


def effect(number: int, speed: int = 50, brightness: int = 100) -> tuple[bytes, int]:
    _check("efecto", number, 1, len(EFFECTS))
    _check("velocidad", speed, 0, 100)
    _check("brillo", brightness, 0, 100)
    return bytes((0xE0, 0x02, 0x00, number, speed, brightness)), CMD_DATA


def play(speed: int = 50, brightness: int = 100) -> tuple[bytes, int]:
    """Reproduce en bucle la animación guardada en la cortina."""
    _check("velocidad", speed, 0, 100)
    _check("brillo", brightness, 0, 100)
    return bytes((0xE2, 0x09, 0x01, speed, brightness, 0x00)), CMD_DATA


@dataclass(frozen=True)
class State:
    """Lo que informa la cortina. El color y el brillo no los comunica nunca."""

    on: bool
    mode: str
    effect: int | None
    speed: int | None
    product: int
    raw: str

    def to_dict(self) -> dict:
        return asdict(self)


def parse_state(body: bytes) -> State | None:
    if body[:2] != b"\xea\x81" or len(body) < 10:
        return None
    mode = MODES.get(body[7], f"0x{body[7]:02x}")
    return State(
        on=body[6] == 0x23,
        mode=mode,
        effect=body[8] if mode == "efecto" else None,
        speed=body[9] if mode in ("efecto", "animacion") else None,
        product=int.from_bytes(body[3:5], "big"),
        raw=body.hex(),
    )


def advertised_product(service_data: dict[str, bytes]) -> int | None:
    """Identificador de producto que va en el anuncio BLE."""
    for uuid, data in service_data.items():
        if uuid.lower().startswith("00005a") and len(data) >= 10:
            return int.from_bytes(data[8:10], "big")
    return None


# --- Píxeles --------------------------------------------------------------------------


@lru_cache(maxsize=65536)
def pack_pixel(rgb: RGB) -> int:
    """RGB a HSV de 16 bits: 7 de tono, 4 de saturación y 5 de brillo."""
    h, s, v = colorsys.rgb_to_hsv(*(c / 255 for c in rgb))
    hue, sat, val = round(h * 360) % 360, round(s * 100), round(v * 100)
    return (hue * 120 // 360) << 9 | (sat * 15 // 100) << 5 | val * 31 // 100


@lru_cache(maxsize=65536)
def unpack_pixel(value: int) -> RGB:
    """Color que representa un píxel ya cuantizado (para la vista previa)."""
    r, g, b = colorsys.hsv_to_rgb(
        (value >> 9) / 120, ((value >> 5) & 0xF) / 15, (value & 0x1F) / 31
    )
    return round(r * 255), round(g * 255), round(b * 255)


def encode_frame(pixels: Sequence[RGB], controller_side: str = "left", flip: bool = False) -> bytes:
    """Píxeles por filas (y * 20 + x) al orden de la cortina.

    La cortina va por hilos verticales, de arriba abajo, empezando por el más cercano al
    controlador y sin zigzag.
    """
    if len(pixels) != PIXELS:
        raise ValueError(f"un fotograma son {PIXELS} píxeles, no {len(pixels)}")
    if controller_side not in ("left", "right"):
        raise ValueError("el lado del controlador es 'left' o 'right'")
    last = SIZE - 1
    out = bytearray()
    for column in range(SIZE):
        x = last - column if controller_side == "right" else column
        for row in range(SIZE):
            y = last - row if flip else row
            out += pack_pixel(pixels[y * SIZE + x]).to_bytes(2, "big")
    return bytes(out)


def lz4_block(data: bytes) -> bytes:
    """Compresor LZ4 mínimo (bloque suelto, sin cabecera)."""
    out = bytearray()

    def extend(value: int) -> None:
        while value >= 255:
            out.append(255)
            value -= 255
        out.append(value)

    def emit(literals: bytes, match: int = 0, offset: int = 0) -> None:
        extra = match - 4 if match else 0
        out.append(min(len(literals), 15) << 4 | min(extra, 15))
        if len(literals) >= 15:
            extend(len(literals) - 15)
        out.extend(literals)
        if match:
            out.extend(offset.to_bytes(2, "little"))
            if extra >= 15:
                extend(extra - 15)

    size = len(data)
    seen: dict[bytes, int] = {}
    anchor = pos = 0
    # Reglas del formato: la última coincidencia empieza como muy tarde 12 bytes antes del
    # final, y los últimos 5 bytes son siempre literales.
    while pos <= size - 12:
        key = data[pos : pos + 4]
        candidate = seen.get(key)
        seen[key] = pos
        if candidate is None or pos - candidate > 65535:
            pos += 1
            continue
        end = pos + 4
        while end < size - 5 and data[end] == data[candidate + end - pos]:
            end += 1
        emit(data[anchor:pos], end - pos, pos - candidate)
        pos = anchor = end
    emit(data[anchor:])
    return bytes(out)


# --- Subida de animaciones (memoria flash) --------------------------------------------


def upload_messages(frames: Sequence[bytes]) -> list[bytes]:
    """Mensajes de una subida. Hay que esperar la respuesta a cada uno."""
    if not 1 <= len(frames) <= MAX_FRAMES:
        raise ValueError(f"se admiten de 1 a {MAX_FRAMES} fotogramas, no {len(frames)}")
    if any(len(frame) != FRAME_BYTES for frame in frames):
        raise ValueError(f"cada fotograma ocupa {FRAME_BYTES} bytes")
    blocks = [lz4_block(frame) for frame in frames]
    header = (
        b"\xea\x01\x01"
        + (FRAME_BYTES * len(blocks)).to_bytes(4, "big")
        + bytes(16)
        + len(blocks).to_bytes(2, "big")
        + bytes(15)
    )
    # Entradas de 6 bytes sin relleno: con relleno el controlador se reinicia.
    address = bytearray(b"\xea\x02")
    offset = 0
    for block in blocks:
        address += offset.to_bytes(4, "big") + len(block).to_bytes(2, "big")
        offset += len(block)
    content = [b"\xea\x03" + i.to_bytes(2, "big") + b for i, b in enumerate(blocks, 1)]
    return [header, bytes(address), *content, b"\xea\x04\x00"]


def is_ack(message: bytes, body: bytes) -> bool:
    """¿Es ``body`` la respuesta a ``message``? Lanza Rejected si es un error."""
    if len(body) < 3 or body[0] != 0xEA or body[1] not in (1, 2, 3, 4):
        return False
    content = body[1] == 3
    if content and len(body) < 5:
        return False
    status = body[4] if content else body[2]
    if status:
        reason = "la animación no cabe en la memoria" if status == 2 else f"código {status}"
        raise Rejected(f"La cortina ha rechazado la subida: {reason}")
    return body[1] == message[1] and (not content or body[2:4] == message[2:4])
