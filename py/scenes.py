"""Animaciones propias. Todas cierran el bucle sin salto."""

from __future__ import annotations

import colorsys
import math
import random
from collections.abc import Callable
from dataclasses import dataclass

from PIL import Image

N = 20
Color = tuple[float, float, float]


@dataclass(frozen=True)
class Scene:
    title: str
    speed: int
    draw: Callable[[], list[Image.Image]]


class Canvas:
    def __init__(self) -> None:
        self.px: list[Color] = [(0, 0, 0)] * (N * N)

    def set(self, x: int, y: int, color: Color) -> None:
        if 0 <= x < N and 0 <= y < N:
            self.px[y * N + x] = color

    def add(self, x: int, y: int, color: Color) -> None:
        if 0 <= x < N and 0 <= y < N:
            r, g, b = self.px[y * N + x]
            self.px[y * N + x] = (r + color[0], g + color[1], b + color[2])

    def image(self) -> Image.Image:
        raw = bytes(max(0, min(255, round(c))) for pixel in self.px for c in pixel)
        return Image.frombytes("RGB", (N, N), raw)


def hsv(h: float, s: float = 1, v: float = 1) -> Color:
    r, g, b = colorsys.hsv_to_rgb(h % 1, s, v)
    return r * 255, g * 255, b * 255


def dim(color: Color, k: float) -> Color:
    return color[0] * k, color[1] * k, color[2] * k


def _flakes(seed: int, count: int) -> list[tuple[int, int, float]]:
    rng = random.Random(seed)
    return [(rng.randrange(N), rng.randrange(N), rng.choice((0.5, 0.5, 1))) for _ in range(count)]


def _snow(canvas: Canvas, flakes: list[tuple[int, int, float]], k: int) -> None:
    """Copos en los huecos negros. Se repite cada 40 fotogramas."""
    for x, y, v in flakes:
        row = int(y + k * v) % N
        if canvas.px[row * N + x] == (0, 0, 0):
            canvas.set(x, row, dim((190, 215, 255), 0.45 + 0.55 * v))


def snow() -> list[Image.Image]:
    flakes = _flakes(4, 34)
    frames = []
    for k in range(40):
        c = Canvas()
        for x in range(N):
            depth = 2 + round(math.sin(x / 3.1) + 0.6 * math.sin(x / 1.7 + 1))
            for y in range(N - depth, N):
                c.set(x, y, (150, 180, 255))
        _snow(c, flakes, k)
        frames.append(c.image())
    return frames


def tree() -> list[Image.Image]:
    # Medio ancho de cada fila del árbol (tres pisos), de arriba abajo.
    widths = [0, 1, 2, 3, 2, 3, 4, 5, 4, 5, 6, 7, 8]
    colors = [(255, 0, 0), (255, 150, 0), (0, 60, 255), (255, 0, 160)]
    spots = [(x, y) for y, w in enumerate(widths) for x in range(-w, w + 2) if y > 0]
    random.Random(11).shuffle(spots)
    lights: list[tuple[int, int]] = []
    for x, y in spots:
        if all(abs(x - a) + abs(y - b) >= 3 for a, b in lights):
            lights.append((x, y))
    frames = []
    for k in range(16):
        c = Canvas()
        for y, w in enumerate(widths):
            for x in range(-w, w + 2):
                c.set(9 + x, 4 + y, (0, 90, 10))
        for y in (17, 18):
            for x in (8, 9, 10, 11):
                c.set(x, y, (110, 45, 0))
        for i, (x, y) in enumerate(lights):
            glow = 0.5 + 0.5 * math.cos(2 * math.pi * (k / 16 + i / 4))
            if glow > 0.25:
                c.set(9 + x, 4 + y, dim(colors[i % 4], glow))
        star = 0.65 + 0.35 * math.cos(2 * math.pi * k / 8)
        for x, y in ((9, 1), (10, 1), (8, 2), (9, 2), (10, 2), (11, 2), (9, 3), (10, 3)):
            c.set(x, y, dim((255, 190, 0), star))
        frames.append(c.image())
    return frames


SNOWMAN = """
....KKKK....
....KKKK....
..RRRRRRRR..
...WWWWWW...
...WBWWBW...
...WWOOWW...
...WWWWWW...
..RRRRRRRR..
..WWWWRRWW..
.WWWWWRRWWW.
.WWWWBWWWWW.
.WWWWWWWWWW.
.WWWWBWWWWW.
.WWWWWWWWWW.
..WWWWWWWW..
""".split()


def snowman() -> list[Image.Image]:
    colors = {
        "K": (70, 0, 150),
        "R": (255, 0, 0),
        "W": (170, 195, 255),
        "B": (0, 0, 1),  # casi negro: los copos no pasan por encima
        "O": (255, 80, 0),
    }
    flakes = _flakes(9, 26)
    frames = []
    for k in range(40):
        c = Canvas()
        for y, row in enumerate(SNOWMAN):
            for x, key in enumerate(row):
                if key in colors:
                    c.set(4 + x, 3 + y, colors[key])
        for x in range(N):
            for y in (18, 19):
                c.set(x, y, (110, 140, 255))
        _snow(c, flakes, k)
        frames.append(c.image())
    return frames


def fireworks() -> list[Image.Image]:
    total = 72
    # columna, fila de la explosión, fotograma de salida y tono
    bursts = [
        (5, 6, 0, 0.0),
        (14, 5, 14, 0.12),
        (9, 9, 28, 0.6),
        (4, 5, 42, 0.8),
        (15, 8, 56, 0.33),
    ]
    frames = []
    for k in range(total):
        c = Canvas()
        for x, y, start, hue in bursts:
            age = (k - start) % total
            if age < 6:  # cohete subiendo
                for tail in range(3):
                    row = N - 1 - round((N - 1 - y) * age / 6) + tail
                    c.add(x, row, dim((255, 170, 60), 1 - tail / 3))
            elif age < 24:
                t = age - 6
                radius = 7.5 * (1 - math.exp(-t / 4))
                fade = (1 - t / 18) ** 0.6
                for ray in range(16):
                    angle = ray * math.pi / 8
                    for back, light in ((0, 1.0), (1.3, 0.4)):
                        r = max(0.0, radius - back)
                        px = x + r * math.cos(angle)
                        py = y + r * math.sin(angle) + 0.012 * t * t
                        shade = hsv(hue + (0.08 if ray % 2 else 0), 1, fade * light)
                        c.add(round(px), round(py), shade)
        frames.append(c.image())
    return frames


def fire() -> list[Image.Image]:
    rng = random.Random(3)
    warmup, loop, blend = 40, 48, 10
    heat = [[0.0] * N for _ in range(N + 1)]
    fuel = [0.9] * N
    history = []
    for step in range(warmup + loop + blend):
        # Cada columna arde más o menos fuerte y cambia poco a poco: salen lenguas de fuego.
        fuel = [min(1.15, max(0.45, f + rng.uniform(-0.16, 0.16))) for f in fuel]
        heat[N] = fuel
        for y in range(N):
            below = heat[y + 1]
            for x in range(N):
                source = (x + rng.choice((-1, 0, 0, 0, 1))) % N
                heat[y][x] = max(0.0, below[source] - rng.uniform(0.0, 0.13))
        if step >= warmup:
            history.append([v for row in heat[:N] for v in row])
    frames = []
    for k in range(loop):
        c = Canvas()
        # Los primeros fotogramas se funden con los que seguirían al último.
        w = min(1.0, k / blend)
        for i in range(N * N):
            v = history[k][i] * w
            if w < 1:
                v += history[k + loop][i] * (1 - w)
            c.px[i] = (v * 420, (v - 0.35) * 230, (v - 0.85) * 120)
        frames.append(c.image())
    return frames


def heart() -> list[Image.Image]:
    frames = []
    for k in range(16):
        beat = math.exp(-(((k - 3) / 1.6) ** 2)) + 0.6 * math.exp(-(((k - 7) / 1.6) ** 2))
        scale = 6.6 + 1.5 * beat
        c = Canvas()
        for y in range(N):
            for x in range(N):
                u, v = (x - 9.5) / scale, (9.0 - y) / scale
                if (u * u + v * v - 1) ** 3 - u * u * v**3 <= 0:
                    c.set(x, y, dim((255, 0, 25), 0.45 + 0.5 * beat))
        frames.append(c.image())
    return frames


def rainbow() -> list[Image.Image]:
    frames = []
    for k in range(40):
        c = Canvas()
        for y in range(N):
            for x in range(N):
                wave = 0.12 * math.sin(2 * math.pi * (k / 40 + x / N))
                c.set(x, y, hsv((x + y - k) / 40 + wave))
        frames.append(c.image())
    return frames


def stars() -> list[Image.Image]:
    rng = random.Random(7)
    points = [
        (*divmod(i, N), rng.random(), rng.choice((1, 1, 2)), rng.choice((0.12, 0.12, 0.6)))
        for i in rng.sample(range(N * N), 70)
    ]
    frames = []
    for k in range(32):
        c = Canvas()
        for y, x, phase, turns, hue in points:
            glow = max(0.0, math.sin(2 * math.pi * (turns * k / 32 + phase))) ** 2
            c.set(x, y, hsv(hue, 0.55, glow))
        frames.append(c.image())
    return frames


def candy() -> list[Image.Image]:
    frames = []
    for k in range(10):
        c = Canvas()
        for y in range(N):
            for x in range(N):
                c.set(x, y, (255, 0, 0) if (x + y - k) % 10 < 5 else (210, 210, 210))
        frames.append(c.image())
    return frames


def orientation() -> list[Image.Image]:
    """Una F blanca, con la esquina superior izquierda roja y la inferior derecha azul."""
    c = Canvas()
    white = (200, 200, 200)
    for x0, x1, y0, y1 in ((7, 9, 4, 16), (7, 14, 4, 6), (7, 12, 9, 11)):
        for y in range(y0, y1):
            for x in range(x0, x1):
                c.set(x, y, white)
    for y in range(3):
        for x in range(3):
            c.set(x, y, (255, 0, 0))
            c.set(N - 1 - x, N - 1 - y, (0, 0, 255))
    return [c.image()]


SCENES = {
    "arbol": Scene("Árbol", 65, tree),
    "nieve": Scene("Nieve", 80, snow),
    "muneco": Scene("Muñeco de nieve", 80, snowman),
    "fuegos": Scene("Fuegos artificiales", 92, fireworks),
    "chimenea": Scene("Chimenea", 92, fire),
    "estrellas": Scene("Estrellas", 85, stars),
    "baston": Scene("Bastón de caramelo", 80, candy),
    "corazon": Scene("Corazón", 90, heart),
    "arcoiris": Scene("Arcoíris", 88, rainbow),
    "orientacion": Scene("Prueba de orientación", 50, orientation),
}
