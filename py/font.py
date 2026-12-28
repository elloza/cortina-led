"""Letras de píxeles (5x7 y 3x5) con acentos españoles, y emojis si hay una fuente."""

from __future__ import annotations

import unicodedata
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont

# Clásica 5x7 (ASCII 32-126): cinco columnas por letra, bit 0 arriba.
_ASCII = """
0000000000 00005F0000 0007000700 147F147F14 242A7F2A12 2313086462 3649562050 0004030000
001C224100 0041221C00 2A1C7F1C2A 08083E0808 0080603000 0808080808 0000606000 2010080402
3E5149453E 00427F4000 7249494946 2141494D33 1814127F10 2745454539 3C4A494931 4121110907
3649494936 464949291E 0036360000 0056360000 0008142241 1414141414 4122140800 0201510906
3E415D594E 7C1211127C 7F49494936 3E41414122 7F4141413E 7F49494941 7F09090901 3E41415173
7F0808087F 00417F4100 2040413F01 7F08142241 7F40404040 7F021C027F 7F0408107F 3E4141413E
7F09090906 3E4151215E 7F09192946 2649494932 01017F0101 3F4040403F 1F2040201F 3F4038403F
6314081463 0304780403 6151494543 007F414100 0204081020 0041417F00 0402010204 4040404040
0003040000 2054545478 7F48444438 3844444420 384444487F 3854545418 087E090102 18A4A49C78
7F08040478 00447D4000 4080847D00 7F10284400 00417F4000 7C04180478 7C08040478 3844444438
FC24242418 18242424FC 7C08040408 4854545424 043F442400 3C4040207C 1C2040201C 3C4030403C
4428102844 1CA0A0A07C 4464544C44 0008364100 00007F0000 0041360800 0201020402
""".split()
_GLYPHS = {chr(32 + i): bytes.fromhex(code) for i, code in enumerate(_ASCII)}
_GLYPHS |= {
    "¡": bytes.fromhex("00007D0000"),
    "¿": bytes.fromhex("3048454020"),
    "€": bytes.fromhex("143E554122"),
    "ı": bytes.fromhex("00447C4000"),
    "…": bytes.fromhex("4000400040"),
    "♥": bytes.fromhex("0E1F3E1F0E"),
}

# Mini 3x5, solo mayúsculas: cinco filas por letra, tres bits cada una (en octal).
_TINY = {
    entry[0]: entry[1:]
    for entry in """
A25755 B65656 C34443 D65556 E74647 F74644 G34553 H55755 I72227 J11152 K55655 L44447
M57755 N65555 O25552 P65644 Q25563 R65655 S34216 T72222 U55557 V55552 W55775 X55255
Y55222 Z71247 075557 126227 271747 371717 455711 574717 674757 771222 875757 975717
!22202 ?61202 ¡20222 ¿20243 .00002 ,00024 :02020 ;02024 -00700 +02720 =07070 '22000
(12221 )42224 /11244 %51245 #57575 *52500 "55000 &25253 _00007 €36763 ♥57720 …00005
""".split()
}
_ALIASES = str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"', "–": "-", "—": "-"})

# (columna, fila) de cada tilde. Quedan por encima de la letra.
_MARKS = {
    "\u0301": ((3, 0), (2, 1)),
    "\u0300": ((1, 0), (2, 1)),
    "\u0302": ((2, 0), (1, 1), (3, 1)),
    "\u0303": ((1, 0), (4, 0), (0, 1), (2, 1), (3, 1)),
    "\u0308": ((1, 1), (3, 1)),
}
_TINY_MARKS = {
    "\u0301": ((2, 0),),
    "\u0300": ((0, 0),),
    "\u0302": ((1, 0),),
    "\u0303": ((0, 0), (1, 0), (2, 0)),
    "\u0308": ((0, 0), (2, 0)),
}
# Alto de línea, contando las filas de arriba reservadas para las tildes (3 y 2).
_HEIGHT = 11
_TINY_HEIGHT = 7

_EMOJI_FONTS = ("seguiemj.ttf", "NotoColorEmoji.ttf", "Apple Color Emoji.ttc")


def _trim(mask: Image.Image) -> Image.Image:
    left, _, right, _ = mask.getbbox() or (0, 0, 1, 0)
    return mask.crop((left, 0, right, mask.height))


def _tiny_glyph(char: str) -> Image.Image | None:
    if char == " ":
        return Image.new("L", (2, _TINY_HEIGHT))
    base, *marks = unicodedata.normalize("NFD", char.upper())
    if base not in _TINY:
        return None
    mask = Image.new("L", (3, _TINY_HEIGHT))
    for y, row in enumerate(_TINY[base]):
        for x in range(3):
            if int(row) >> (2 - x) & 1:
                mask.putpixel((x, 2 + y), 255)
    for mark in marks:
        for spot in _TINY_MARKS.get(mark, ()):
            mask.putpixel(spot, 255)
    return _trim(mask)


@lru_cache(maxsize=512)
def glyph(char: str, tiny: bool = False) -> Image.Image | None:
    """Máscara (modo L) de una letra, recortada a lo ancho. None si no existe."""
    if tiny:
        return _tiny_glyph(char)
    if char == " ":
        return Image.new("L", (3, _HEIGHT))
    base, *marks = unicodedata.normalize("NFD", char)
    if marks and base == "i":
        base = "ı"
    if base not in _GLYPHS:
        return None
    mask = Image.new("L", (5, _HEIGHT))
    for x, column in enumerate(_GLYPHS[base]):
        for y in range(8):
            if column >> y & 1:
                mask.putpixel((x, 3 + y), 255)
    drop = 1 if base.islower() else 0
    for mark in marks:
        for x, y in _MARKS.get(mark, ()):
            mask.putpixel((x, y + drop), 255)
    return _trim(mask)


@lru_cache(maxsize=1)
def _emoji_font() -> ImageFont.FreeTypeFont | None:
    for name in _EMOJI_FONTS:
        try:
            return ImageFont.truetype(name, 109)  # único tamaño que admite Noto
        except OSError:
            continue
    return None


def draw_emoji(char: str) -> Image.Image | None:
    """Emoji grande en un lienzo RGBA. En el navegador lo sustituye cloud.use_browser_emoji."""
    font = _emoji_font()
    if font is None:
        return None
    canvas = Image.new("RGBA", (200, 200))
    ImageDraw.Draw(canvas).text((20, 20), char, font=font, embedded_color=True, fill="white")
    return canvas


@lru_cache(maxsize=256)
def emoji(char: str, size: int) -> Image.Image | None:
    """Emoji en color (RGBA) de ``size`` píxeles de alto. None si no hay fuente."""
    canvas = draw_emoji(char)
    if canvas is None:
        return None
    box = canvas.getbbox()
    if box is None:
        return None
    art = canvas.crop(box)
    width = max(1, round(art.width * size / art.height))
    return art.resize((width, size), Image.Resampling.BOX)


def line(text: str, size: str) -> tuple[Image.Image, Image.Image, list[tuple[int, int]]]:
    """Compone una línea con letra "tiny" (3x5), "small" (5x7) o "big" (10x14).

    Devuelve la máscara de letras (L), la capa de emojis (RGBA) y la posición (x, ancho) de
    cada letra, para poder darles un color distinto.
    """
    tiny = size == "tiny"
    scale = 2 if size == "big" else 1
    height = _TINY_HEIGHT if tiny else _HEIGHT * scale
    top = 0 if tiny else 2 * scale  # los emojis ocupan el resto de la línea
    parts: list[tuple[Image.Image, bool]] = []
    for char in unicodedata.normalize("NFC", text).translate(_ALIASES):
        # Uniones, variantes y tonos de piel de los emojis: se dibuja el emoji base.
        if char in "\u200d\ufe0f\ufe0e" or "\U0001f3fb" <= char <= "\U0001f3ff":
            continue
        mask = glyph(char, tiny)
        if mask is None:
            art = emoji(char, height - top)
            if art is not None:
                parts.append((art, True))
                continue
            mask = glyph("?", tiny)
        scaled = (mask.width * scale, mask.height * scale)
        parts.append((mask.resize(scaled, Image.Resampling.NEAREST), False))
    width = max(1, sum(part.width + scale for part, _ in parts) - scale)
    letters = Image.new("L", (width, height))
    pictures = Image.new("RGBA", (width, height))
    spans = []
    x = 0
    for part, is_emoji in parts:
        if is_emoji:
            pictures.paste(part, (x, top))
        else:
            letters.paste(part, (x, 0))
            spans.append((x, part.width))
        x += part.width + scale
    return letters, pictures, spans
