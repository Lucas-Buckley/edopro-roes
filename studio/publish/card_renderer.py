"""Pure-Python stdlib copyright-safe procedural 421x614 Yu-Gi-Oh card PNG renderer."""

from __future__ import annotations

import hashlib
import math
import struct
import zlib
from pathlib import Path
from typing import Any

CARD_WIDTH = 421
CARD_HEIGHT = 614
_STRIDE = CARD_WIDTH * 3 + 1

# EDOPro / OCGCore card type bitmasks
TYPE_MONSTER = 0x1
TYPE_SPELL = 0x2
TYPE_TRAP = 0x4
TYPE_NORMAL = 0x10
TYPE_EFFECT = 0x20
TYPE_FUSION = 0x40
TYPE_RITUAL = 0x80
TYPE_SPIRIT = 0x200
TYPE_UNION = 0x400
TYPE_GEMINI = 0x800
TYPE_TUNER = 0x1000
TYPE_SYNCHRO = 0x2000
TYPE_TOKEN = 0x4000
TYPE_QUICKPLAY = 0x10000
TYPE_CONTINUOUS = 0x20000
TYPE_EQUIP = 0x40000
TYPE_FIELD = 0x80000
TYPE_COUNTER = 0x100000
TYPE_FLIP = 0x200000
TYPE_TOON = 0x400000
TYPE_XYZ = 0x800000
TYPE_PENDULUM = 0x1000000
TYPE_LINK = 0x4000000

_ATTR_NAMES: dict[int, tuple[str, tuple[int, int, int]]] = {
    0x01: ("EARTH", (142, 108, 62)),
    0x02: ("WATER", (42, 128, 185)),
    0x04: ("FIRE", (204, 68, 42)),
    0x08: ("WIND", (62, 162, 104)),
    0x10: ("LIGHT", (214, 184, 68)),
    0x20: ("DARK", (102, 56, 134)),
    0x40: ("DIVINE", (212, 152, 46)),
}

_RACE_NAMES: dict[int, str] = {
    0x1: "Warrior",
    0x2: "Spellcaster",
    0x4: "Fairy",
    0x8: "Fiend",
    0x10: "Zombie",
    0x20: "Machine",
    0x40: "Aqua",
    0x80: "Pyro",
    0x100: "Rock",
    0x200: "Winged Beast",
    0x400: "Plant",
    0x800: "Insect",
    0x1000: "Thunder",
    0x2000: "Dragon",
    0x4000: "Beast",
    0x8000: "Beast-Warrior",
    0x10000: "Dinosaur",
    0x20000: "Fish",
    0x40000: "Sea Serpent",
    0x80000: "Reptile",
    0x100000: "Psychic",
    0x200000: "Divine-Beast",
    0x400000: "Creator God",
    0x800000: "Wyrm",
    0x1000000: "Cyberse",
    0x2000000: "Illusion",
}

# Frame RGB colors
_COLOR_NORMAL = (212, 168, 87)     # #d4a857
_COLOR_EFFECT = (200, 116, 57)     # #c87439
_COLOR_RITUAL = (88, 130, 193)     # #5882c1
_COLOR_FUSION = (146, 88, 178)     # #9258b2
_COLOR_SYNCHRO = (229, 231, 235)   # #e5e7eb
_COLOR_XYZ = (31, 36, 44)          # #1f242c
_COLOR_LINK = (26, 93, 168)        # #1a5da8
_COLOR_SPELL = (27, 138, 107)      # #1b8a6b
_COLOR_TRAP = (169, 59, 123)       # #a93b7b
_COLOR_TOKEN = (140, 146, 156)     # #8c929c

# Compact 5x7 ASCII bitmap font (7 rows x 5 bits, MSB is left pixel)
_FONT_5X7: dict[str, tuple[int, int, int, int, int, int, int]] = {
    " ": (0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00),
    "!": (0x04, 0x04, 0x04, 0x04, 0x04, 0x00, 0x04),
    '"': (0x0A, 0x0A, 0x0A, 0x00, 0x00, 0x00, 0x00),
    "#": (0x0A, 0x0A, 0x1F, 0x0A, 0x1F, 0x0A, 0x0A),
    "$": (0x04, 0x0F, 0x14, 0x0E, 0x05, 0x1E, 0x04),
    "%": (0x18, 0x19, 0x02, 0x04, 0x08, 0x13, 0x03),
    "&": (0x0C, 0x12, 0x14, 0x08, 0x15, 0x12, 0x0D),
    "'": (0x0C, 0x04, 0x08, 0x00, 0x00, 0x00, 0x00),
    "(": (0x02, 0x04, 0x08, 0x08, 0x08, 0x04, 0x02),
    ")": (0x08, 0x04, 0x02, 0x02, 0x02, 0x04, 0x08),
    "*": (0x00, 0x04, 0x15, 0x0E, 0x15, 0x04, 0x00),
    "+": (0x00, 0x04, 0x04, 0x1F, 0x04, 0x04, 0x00),
    ",": (0x00, 0x00, 0x00, 0x00, 0x0C, 0x04, 0x08),
    "-": (0x00, 0x00, 0x00, 0x1F, 0x00, 0x00, 0x00),
    ".": (0x00, 0x00, 0x00, 0x00, 0x00, 0x0C, 0x0C),
    "/": (0x01, 0x02, 0x02, 0x04, 0x08, 0x08, 0x10),
    "0": (0x0E, 0x11, 0x13, 0x15, 0x19, 0x11, 0x0E),
    "1": (0x04, 0x0C, 0x04, 0x04, 0x04, 0x04, 0x0E),
    "2": (0x0E, 0x11, 0x01, 0x02, 0x04, 0x08, 0x1F),
    "3": (0x1F, 0x02, 0x04, 0x02, 0x01, 0x11, 0x0E),
    "4": (0x02, 0x06, 0x0A, 0x12, 0x1F, 0x02, 0x02),
    "5": (0x1F, 0x10, 0x1E, 0x01, 0x01, 0x11, 0x0E),
    "6": (0x06, 0x08, 0x10, 0x1E, 0x11, 0x11, 0x0E),
    "7": (0x1F, 0x01, 0x02, 0x04, 0x08, 0x08, 0x08),
    "8": (0x0E, 0x11, 0x11, 0x0E, 0x11, 0x11, 0x0E),
    "9": (0x0E, 0x11, 0x11, 0x0F, 0x01, 0x02, 0x0C),
    ":": (0x00, 0x0C, 0x0C, 0x00, 0x0C, 0x0C, 0x00),
    ";": (0x00, 0x0C, 0x0C, 0x00, 0x0C, 0x04, 0x08),
    "<": (0x02, 0x04, 0x08, 0x10, 0x08, 0x04, 0x02),
    "=": (0x00, 0x00, 0x1F, 0x00, 0x1F, 0x00, 0x00),
    ">": (0x08, 0x04, 0x02, 0x01, 0x02, 0x04, 0x08),
    "?": (0x0E, 0x11, 0x01, 0x02, 0x04, 0x00, 0x04),
    "@": (0x0E, 0x11, 0x17, 0x15, 0x17, 0x10, 0x0E),
    "A": (0x0E, 0x11, 0x11, 0x1F, 0x11, 0x11, 0x11),
    "B": (0x1E, 0x11, 0x11, 0x1E, 0x11, 0x11, 0x1E),
    "C": (0x0E, 0x11, 0x10, 0x10, 0x10, 0x11, 0x0E),
    "D": (0x1C, 0x12, 0x11, 0x11, 0x11, 0x12, 0x1C),
    "E": (0x1F, 0x10, 0x10, 0x1E, 0x10, 0x10, 0x1F),
    "F": (0x1F, 0x10, 0x10, 0x1E, 0x10, 0x10, 0x10),
    "G": (0x0E, 0x11, 0x10, 0x17, 0x11, 0x11, 0x0F),
    "H": (0x11, 0x11, 0x11, 0x1F, 0x11, 0x11, 0x11),
    "I": (0x0E, 0x04, 0x04, 0x04, 0x04, 0x04, 0x0E),
    "J": (0x07, 0x02, 0x02, 0x02, 0x02, 0x12, 0x0C),
    "K": (0x11, 0x12, 0x14, 0x18, 0x14, 0x12, 0x11),
    "L": (0x10, 0x10, 0x10, 0x10, 0x10, 0x10, 0x1F),
    "M": (0x11, 0x1B, 0x15, 0x15, 0x11, 0x11, 0x11),
    "N": (0x11, 0x11, 0x19, 0x15, 0x13, 0x11, 0x11),
    "O": (0x0E, 0x11, 0x11, 0x11, 0x11, 0x11, 0x0E),
    "P": (0x1E, 0x11, 0x11, 0x1E, 0x10, 0x10, 0x10),
    "Q": (0x0E, 0x11, 0x11, 0x11, 0x15, 0x12, 0x0D),
    "R": (0x1E, 0x11, 0x11, 0x1E, 0x14, 0x12, 0x11),
    "S": (0x0F, 0x10, 0x10, 0x0E, 0x01, 0x01, 0x1E),
    "T": (0x1F, 0x04, 0x04, 0x04, 0x04, 0x04, 0x04),
    "U": (0x11, 0x11, 0x11, 0x11, 0x11, 0x11, 0x0E),
    "V": (0x11, 0x11, 0x11, 0x11, 0x11, 0x0A, 0x04),
    "W": (0x11, 0x11, 0x11, 0x15, 0x15, 0x15, 0x0A),
    "X": (0x11, 0x11, 0x0A, 0x04, 0x0A, 0x11, 0x11),
    "Y": (0x11, 0x11, 0x0A, 0x04, 0x04, 0x04, 0x04),
    "Z": (0x1F, 0x01, 0x02, 0x04, 0x08, 0x10, 0x1F),
    "[": (0x0E, 0x08, 0x08, 0x08, 0x08, 0x08, 0x0E),
    "\\": (0x10, 0x08, 0x08, 0x04, 0x02, 0x02, 0x01),
    "]": (0x0E, 0x02, 0x02, 0x02, 0x02, 0x02, 0x0E),
    "^": (0x04, 0x0A, 0x11, 0x00, 0x00, 0x00, 0x00),
    "_": (0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x1F),
    "`": (0x08, 0x04, 0x02, 0x00, 0x00, 0x00, 0x00),
    "a": (0x00, 0x00, 0x0E, 0x01, 0x0F, 0x11, 0x0F),
    "b": (0x10, 0x10, 0x16, 0x19, 0x11, 0x11, 0x1E),
    "c": (0x00, 0x00, 0x0E, 0x10, 0x10, 0x11, 0x0E),
    "d": (0x01, 0x01, 0x0D, 0x13, 0x11, 0x11, 0x0F),
    "e": (0x00, 0x00, 0x0E, 0x11, 0x1F, 0x10, 0x0E),
    "f": (0x06, 0x09, 0x08, 0x1C, 0x08, 0x08, 0x08),
    "g": (0x00, 0x00, 0x0F, 0x11, 0x0F, 0x01, 0x0E),
    "h": (0x10, 0x10, 0x16, 0x19, 0x11, 0x11, 0x11),
    "i": (0x04, 0x00, 0x0C, 0x04, 0x04, 0x04, 0x0E),
    "j": (0x02, 0x00, 0x06, 0x02, 0x02, 0x12, 0x0C),
    "k": (0x10, 0x10, 0x12, 0x14, 0x18, 0x14, 0x12),
    "l": (0x0C, 0x04, 0x04, 0x04, 0x04, 0x04, 0x0E),
    "m": (0x00, 0x00, 0x1A, 0x15, 0x15, 0x11, 0x11),
    "n": (0x00, 0x00, 0x16, 0x19, 0x11, 0x11, 0x11),
    "o": (0x00, 0x00, 0x0E, 0x11, 0x11, 0x11, 0x0E),
    "p": (0x00, 0x00, 0x1E, 0x11, 0x1E, 0x10, 0x10),
    "q": (0x00, 0x00, 0x0D, 0x13, 0x0F, 0x01, 0x01),
    "r": (0x00, 0x00, 0x16, 0x19, 0x10, 0x10, 0x10),
    "s": (0x00, 0x00, 0x0E, 0x10, 0x0E, 0x01, 0x1E),
    "t": (0x08, 0x08, 0x1C, 0x08, 0x08, 0x09, 0x06),
    "u": (0x00, 0x00, 0x11, 0x11, 0x11, 0x13, 0x0D),
    "v": (0x00, 0x00, 0x11, 0x11, 0x11, 0x0A, 0x04),
    "w": (0x00, 0x00, 0x11, 0x11, 0x15, 0x15, 0x0A),
    "x": (0x00, 0x00, 0x11, 0x0A, 0x04, 0x0A, 0x11),
    "y": (0x00, 0x00, 0x11, 0x11, 0x0F, 0x01, 0x0E),
    "z": (0x00, 0x00, 0x1F, 0x02, 0x04, 0x08, 0x1F),
    "{": (0x02, 0x04, 0x04, 0x08, 0x04, 0x04, 0x02),
    "|": (0x04, 0x04, 0x04, 0x04, 0x04, 0x04, 0x04),
    "}": (0x08, 0x04, 0x04, 0x02, 0x04, 0x04, 0x08),
    "~": (0x00, 0x00, 0x08, 0x15, 0x02, 0x00, 0x00),
}


def _build_glyph_runs(scale: int) -> dict[str, tuple[tuple[int, int, int], ...]]:
    runs: dict[str, tuple[tuple[int, int, int], ...]] = {}
    for ch, rows in _FONT_5X7.items():
        char_runs: list[tuple[int, int, int]] = []
        for r_idx, mask in enumerate(rows):
            col = 0
            while col < 5:
                if (mask >> (4 - col)) & 1:
                    start = col
                    while col < 5 and ((mask >> (4 - col)) & 1):
                        col += 1
                    run_w = (col - start) * scale
                    dx = start * scale
                    for sy in range(scale):
                        char_runs.append((r_idx * scale + sy, dx, run_w))
                else:
                    col += 1
        runs[ch] = tuple(char_runs)
    return runs


_GLYPH_RUNS = {1: _build_glyph_runs(1), 2: _build_glyph_runs(2)}


def _parse_int(value: Any, default: int = 0) -> int:
    if isinstance(value, bool) or value is None:
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        s = value.strip()
        if not s:
            return default
        try:
            return int(s, 16) if s.lower().startswith(("0x", "-0x")) else int(s, 10)
        except ValueError:
            return default
    return default


def _rgb(color: tuple[int, int, int]) -> bytes:
    return bytes((color[0] & 0xFF, color[1] & 0xFF, color[2] & 0xFF))


def _lerp_color(c1: tuple[int, int, int], c2: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    t_clamped = 0.0 if t < 0.0 else (1.0 if t > 1.0 else t)
    return (
        int(c1[0] + (c2[0] - c1[0]) * t_clamped),
        int(c1[1] + (c2[1] - c1[1]) * t_clamped),
        int(c1[2] + (c2[2] - c1[2]) * t_clamped),
    )


def _shade(c: tuple[int, int, int], factor: float) -> tuple[int, int, int]:
    return (
        max(0, min(255, int(c[0] * factor))),
        max(0, min(255, int(c[1] * factor))),
        max(0, min(255, int(c[2] * factor))),
    )


def _fill_span(buf: bytearray, y: int, x0: int, x1: int, rgb3: bytes) -> None:
    if y < 0 or y >= CARD_HEIGHT:
        return
    if x0 < 0:
        x0 = 0
    if x1 > CARD_WIDTH:
        x1 = CARD_WIDTH
    if x1 <= x0:
        return
    count = x1 - x0
    off = y * _STRIDE + 1 + x0 * 3
    buf[off : off + count * 3] = rgb3 * count


def _fill_rect(buf: bytearray, x0: int, y0: int, x1: int, y1: int, rgb3: bytes) -> None:
    x0 = max(0, x0)
    y0 = max(0, y0)
    x1 = min(CARD_WIDTH, x1)
    y1 = min(CARD_HEIGHT, y1)
    if x1 <= x0 or y1 <= y0:
        return
    row_bytes = rgb3 * (x1 - x0)
    row_len = len(row_bytes)
    x_off = 1 + x0 * 3
    for y in range(y0, y1):
        off = y * _STRIDE + x_off
        buf[off : off + row_len] = row_bytes


def _draw_rect_border(
    buf: bytearray,
    x0: int,
    y0: int,
    x1: int,
    y1: int,
    rgb3: bytes,
    thickness: int = 1,
) -> None:
    _fill_rect(buf, x0, y0, x1, y0 + thickness, rgb3)
    _fill_rect(buf, x0, y1 - thickness, x1, y1, rgb3)
    _fill_rect(buf, x0, y0, x0 + thickness, y1, rgb3)
    _fill_rect(buf, x1 - thickness, y0, x1, y1, rgb3)


def _fill_circle(buf: bytearray, cx: int, cy: int, radius: int, rgb3: bytes) -> None:
    if radius <= 0:
        _fill_span(buf, cy, cx, cx + 1, rgb3)
        return
    r2 = radius * radius
    for dy in range(-radius, radius + 1):
        y = cy + dy
        if 0 <= y < CARD_HEIGHT:
            dx = math.isqrt(r2 - dy * dy)
            _fill_span(buf, y, cx - dx, cx + dx + 1, rgb3)


def _fill_polygon(
    buf: bytearray,
    points: list[tuple[float, float]],
    rgb3: bytes,
    clip: tuple[int, int, int, int] = (0, 0, CARD_WIDTH, CARD_HEIGHT),
) -> None:
    if len(points) < 3:
        return
    cx0, cy0, cx1, cy1 = clip
    min_y = max(cy0, int(math.floor(min(p[1] for p in points))))
    max_y = min(cy1, int(math.ceil(max(p[1] for p in points))) + 1)
    n = len(points)
    for y in range(min_y, max_y):
        yf = y + 0.5
        xs: list[float] = []
        for i in range(n):
            x_a, y_a = points[i]
            x_b, y_b = points[(i + 1) % n]
            if (y_a <= yf < y_b) or (y_b <= yf < y_a):
                t = (yf - y_a) / (y_b - y_a)
                xs.append(x_a + t * (x_b - x_a))
        if len(xs) >= 2:
            xs.sort()
            for idx in range(0, len(xs) - 1, 2):
                sx0 = max(cx0, int(round(xs[idx])))
                sx1 = min(cx1, int(round(xs[idx + 1])))
                if sx1 > sx0:
                    _fill_span(buf, y, sx0, sx1, rgb3)


def _draw_line(
    buf: bytearray,
    x0: int,
    y0: int,
    x1: int,
    y1: int,
    rgb3: bytes,
    thickness: int = 1,
) -> None:
    dx = abs(x1 - x0)
    dy = abs(y1 - y0)
    sx = 1 if x0 < x1 else -1
    sy = 1 if y0 < y1 else -1
    err = dx - dy
    half = thickness // 2
    while True:
        if thickness <= 1:
            _fill_span(buf, y0, x0, x0 + 1, rgb3)
        else:
            _fill_rect(buf, x0 - half, y0 - half, x0 + half + 1, y0 + half + 1, rgb3)
        if x0 == x1 and y0 == y1:
            break
        e2 = 2 * err
        if e2 > -dy:
            err -= dy
            x0 += sx
        if e2 < dx:
            err += dx
            y0 += sy


def _draw_text(
    buf: bytearray,
    x: int,
    y: int,
    text: str,
    rgb3: bytes,
    scale: int = 1,
    max_width: int | None = None,
) -> None:
    runs_map = _GLYPH_RUNS[2 if scale >= 2 else 1]
    sc = 2 if scale >= 2 else 1
    adv = 6 * sc
    space_runs = runs_map[" "]
    # Pre-multiply up to 5*scale pixel runs once for this call
    multi_rgb = [rgb3 * i for i in range(5 * sc + 1)]

    cur_x = x
    for ch in text:
        if max_width is not None and (cur_x - x) + 5 * sc > max_width:
            break
        glyph = runs_map.get(ch)
        if glyph is None:
            glyph = runs_map.get(ch.upper(), space_runs)
        for dy, gx, rw in glyph:
            py = y + dy
            if 0 <= py < CARD_HEIGHT:
                px0 = cur_x + gx
                px1 = px0 + rw
                if px1 > 0 and px0 < CARD_WIDTH:
                    c0 = 0 if px0 < 0 else px0
                    c1 = CARD_WIDTH if px1 > CARD_WIDTH else px1
                    cnt = c1 - c0
                    if cnt > 0:
                        off = py * _STRIDE + 1 + c0 * 3
                        buf[off : off + cnt * 3] = multi_rgb[cnt]
        cur_x += adv


def _wrap_text(text: str, max_chars: int, max_lines: int) -> list[str]:
    if max_chars <= 0 or max_lines <= 0:
        return []
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n")
    lines: list[str] = []
    truncated = False

    for paragraph in cleaned.split("\n"):
        para = " ".join(paragraph.split())
        if not para:
            if lines and lines[-1] != "":
                lines.append("")
            if len(lines) >= max_lines:
                truncated = True
                break
            continue

        words = para.split(" ")
        cur = ""
        for word in words:
            if len(word) > max_chars:
                if cur:
                    lines.append(cur)
                    cur = ""
                while len(word) > max_chars:
                    lines.append(word[:max_chars])
                    word = word[max_chars:]
                    if len(lines) >= max_lines:
                        truncated = True
                        break
                if truncated:
                    break
                cur = word
                continue

            candidate = f"{cur} {word}" if cur else word
            if len(candidate) <= max_chars:
                cur = candidate
            else:
                lines.append(cur)
                cur = word
                if len(lines) >= max_lines:
                    truncated = True
                    break

        if truncated:
            break
        if cur:
            lines.append(cur)
            if len(lines) >= max_lines:
                truncated = True
                break

    if len(lines) > max_lines:
        lines = lines[:max_lines]
        truncated = True

    if truncated and lines:
        last = lines[-1]
        if len(last) >= max_chars - 3:
            last = last[: max(0, max_chars - 3)].rstrip()
        if not last.endswith("..."):
            lines[-1] = f"{last}..."
    return lines


def _resolve_frame_colors(card_type: int) -> tuple[tuple[int, int, int], tuple[int, int, int], bool]:
    """Return (top_rgb, bottom_rgb, is_pendulum) from EDOPro card type bitmask."""
    is_pendulum = bool(card_type & TYPE_PENDULUM)

    if card_type & TYPE_SPELL:
        base = _COLOR_SPELL
    elif card_type & TYPE_TRAP:
        base = _COLOR_TRAP
    elif card_type & TYPE_LINK:
        base = _COLOR_LINK
    elif card_type & TYPE_XYZ:
        base = _COLOR_XYZ
    elif card_type & TYPE_SYNCHRO:
        base = _COLOR_SYNCHRO
    elif card_type & TYPE_FUSION:
        base = _COLOR_FUSION
    elif (card_type & TYPE_RITUAL) and (card_type & TYPE_MONSTER):
        base = _COLOR_RITUAL
    elif card_type & TYPE_TOKEN:
        base = _COLOR_TOKEN
    elif (card_type & TYPE_NORMAL) and not (card_type & TYPE_EFFECT):
        base = _COLOR_NORMAL
    elif card_type & TYPE_MONSTER:
        base = _COLOR_EFFECT
    else:
        base = _COLOR_NORMAL

    bottom = _COLOR_SPELL if is_pendulum else base
    return base, bottom, is_pendulum


def _format_type_bracket(card: dict[str, Any], card_type: int) -> str:
    custom_label = str(card.get("custom_type_label", "") or "").strip()
    if custom_label:
        return custom_label if custom_label.startswith("[") else f"[{custom_label}]"

    if card_type & TYPE_SPELL:
        for flag, label in (
            (TYPE_FIELD, "Field Spell"),
            (TYPE_EQUIP, "Equip Spell"),
            (TYPE_CONTINUOUS, "Continuous Spell"),
            (TYPE_QUICKPLAY, "Quick-Play Spell"),
            (TYPE_RITUAL, "Ritual Spell"),
        ):
            if card_type & flag:
                return f"[{label}]"
        return "[Spell Card]"

    if card_type & TYPE_TRAP:
        for flag, label in (
            (TYPE_COUNTER, "Counter Trap"),
            (TYPE_CONTINUOUS, "Continuous Trap"),
        ):
            if card_type & flag:
                return f"[{label}]"
        return "[Trap Card]"

    race_val = _parse_int(card.get("race"), 0)
    race_name = str(card.get("race_name", "") or "").strip()
    if not race_name:
        for bit_mask, name in _RACE_NAMES.items():
            if race_val & bit_mask:
                race_name = name
                break
        if not race_name:
            race_name = "Custom" if race_val else "Monster"

    tags = [race_name]
    for flag, label in (
        (TYPE_FUSION, "Fusion"),
        (TYPE_RITUAL, "Ritual"),
        (TYPE_SYNCHRO, "Synchro"),
        (TYPE_XYZ, "Xyz"),
        (TYPE_LINK, "Link"),
        (TYPE_PENDULUM, "Pendulum"),
        (TYPE_TUNER, "Tuner"),
        (TYPE_FLIP, "Flip"),
        (TYPE_TOON, "Toon"),
        (TYPE_SPIRIT, "Spirit"),
        (TYPE_UNION, "Union"),
        (TYPE_GEMINI, "Gemini"),
        (TYPE_EFFECT, "Effect"),
        (TYPE_NORMAL, "Normal"),
    ):
        if card_type & flag:
            if label == "Normal" and "Effect" in tags:
                continue
            tags.append(label)

    return f"[{' / '.join(tags)}]"


def _render_procedural_emblem(
    buf: bytearray,
    passcode: int,
    frame_color: tuple[int, int, int],
    box: tuple[int, int, int, int],
) -> None:
    """Render a deterministic geometric emblem inside box=(x0, y0, x1, y1)."""
    x0, y0, x1, y1 = box
    w = x1 - x0
    h = y1 - y0
    digest = hashlib.sha256(f"edopro-card-{passcode}".encode("ascii")).digest()

    # Derive vivid harmonious palette from digest + frame_color
    c_primary = (
        64 + (digest[0] % 176),
        64 + (digest[1] % 176),
        64 + (digest[2] % 176),
    )
    c_accent = (
        96 + (digest[3] % 155),
        96 + (digest[4] % 155),
        96 + (digest[5] % 155),
    )
    bg_top = _lerp_color((14, 18, 28), _shade(frame_color, 0.35), 0.45)
    bg_bot = _lerp_color((10, 12, 20), _shade(c_primary, 0.30), 0.55)

    # Vertical gradient backdrop
    for y in range(y0, y1):
        t = (y - y0) / max(1, h - 1)
        _fill_span(buf, y, x0, x1, _rgb(_lerp_color(bg_top, bg_bot, t)))

    cx = (x0 + x1) // 2
    cy = (y0 + y1) // 2
    max_r = min(w, h) // 2 - 12

    # Diagonal geometric facet bands
    band_col = _rgb(_lerp_color(bg_top, c_primary, 0.25))
    skew = ((digest[6] % 5) - 2) * 18
    facet_pts = [
        (float(x0 + 18), float(y0 + h // 2 - 28 + skew)),
        (float(x1 - 18), float(y0 + h // 2 - 68 - skew)),
        (float(x1 - 18), float(y0 + h // 2 + 28 - skew)),
        (float(x0 + 18), float(y0 + h // 2 + 68 + skew)),
    ]
    _fill_polygon(buf, facet_pts, band_col, clip=box)

    # Outer concentric ring + inner dark disc
    outer_r = max_r
    _fill_circle(buf, cx, cy, outer_r, _rgb(_shade(c_primary, 0.55)))
    _fill_circle(buf, cx, cy, outer_r - 5, _rgb(_lerp_color(bg_top, bg_bot, 0.5)))

    # Symmetrical N-pointed geometric star / mandala polygon
    sides = (3, 4, 5, 6, 8)[digest[7] % 5]
    rot_offset = (digest[8] / 255.0) * math.pi
    inner_ratio = 0.38 + (digest[9] % 25) / 100.0
    star_pts: list[tuple[float, float]] = []
    for i in range(sides * 2):
        angle = rot_offset + i * (math.pi / sides)
        rad = (outer_r - 12) if (i % 2 == 0) else (outer_r - 12) * inner_ratio
        star_pts.append((cx + math.cos(angle) * rad, cy + math.sin(angle) * rad))
    _fill_polygon(buf, star_pts, _rgb(c_primary), clip=box)

    # Counter-rotated inner polygon highlight
    inner_sides = (4, 5, 6, 8)[digest[10] % 4]
    inner_rot = -rot_offset + math.pi / inner_sides
    inner_r = (outer_r - 16) * 0.62
    poly_pts: list[tuple[float, float]] = [
        (
            cx + math.cos(inner_rot + i * 2 * math.pi / inner_sides) * inner_r,
            cy + math.sin(inner_rot + i * 2 * math.pi / inner_sides) * inner_r,
        )
        for i in range(inner_sides)
    ]
    _fill_polygon(buf, poly_pts, _rgb(_lerp_color(c_primary, c_accent, 0.65)), clip=box)

    # Central core sigil & cardinal energy beams
    beam_col = _rgb(_lerp_color(c_accent, (255, 255, 255), 0.35))
    for i in range(sides):
        angle = rot_offset + i * (2 * math.pi / sides)
        ex = int(round(cx + math.cos(angle) * (outer_r - 4)))
        ey = int(round(cy + math.sin(angle) * (outer_r - 4)))
        _draw_line(buf, cx, cy, ex, ey, beam_col, thickness=1)

    core_r = max(12, outer_r // 5)
    _fill_circle(buf, cx, cy, core_r + 3, _rgb((20, 22, 30)))
    _fill_circle(buf, cx, cy, core_r, _rgb(c_accent))
    _fill_circle(buf, cx, cy, max(4, core_r // 2), _rgb((245, 247, 252)))

    # Corner sigil nodes
    node_col = _rgb(_lerp_color(c_accent, frame_color, 0.4))
    for nx, ny in (
        (x0 + 18, y0 + 18),
        (x1 - 18, y0 + 18),
        (x0 + 18, y1 - 18),
        (x1 - 18, y1 - 18),
    ):
        _fill_circle(buf, nx, ny, 5, node_col)
        _fill_circle(buf, nx, ny, 2, _rgb((240, 240, 245)))

    _draw_rect_border(buf, x0, y0, x1, y1, _rgb((32, 34, 44)), thickness=2)


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(tag + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)


def _extract_creator_label(card: dict[str, Any]) -> str:
    creator = card.get("creator")
    if isinstance(creator, dict):
        cid = str(creator.get("creator_id") or "").strip()
        pid = str(creator.get("pack_id") or "").strip()
        if cid and pid:
            return f"Creator: {cid} | {pid}"
        if cid:
            return f"Creator: {cid}"
    cid = str(card.get("creator_id") or "").strip()
    if cid:
        return f"Creator: {cid}"
    return "EDOPro Custom Studio"


def render_procedural_card_png(
    card: dict[str, Any],
    out_path: Path | str | None = None,
) -> bytes:
    """Render a deterministic copyright-safe 421x614 PNG card image from card metadata."""
    if not isinstance(card, dict):
        raise TypeError("card must be a dictionary")

    passcode = _parse_int(card.get("passcode", card.get("id")), 0)
    card_type = _parse_int(card.get("type"), TYPE_MONSTER | TYPE_EFFECT)
    name = str(card.get("name") or f"Card {passcode}")
    raw_level = _parse_int(card.get("level"), 0)
    level = raw_level & 0xFF
    lscale = card.get("lscale")
    rscale = card.get("rscale")
    if lscale is None:
        lscale = (raw_level >> 24) & 0xFF
    if rscale is None:
        rscale = (raw_level >> 16) & 0xFF
    atk = _parse_int(card.get("atk"), 0)
    defense = _parse_int(card.get("def"), 0)
    attr_val = _parse_int(card.get("attribute"), 0)

    top_color, bot_color, is_pendulum = _resolve_frame_colors(card_type)
    luminance = 0.299 * top_color[0] + 0.587 * top_color[1] + 0.114 * top_color[2]
    header_text_rgb = _rgb((20, 22, 28) if luminance > 155 else (246, 247, 250))

    buf = bytearray(_STRIDE * CARD_HEIGHT)

    # Outer dark border
    _fill_rect(buf, 0, 0, CARD_WIDTH, CARD_HEIGHT, _rgb((24, 26, 34)))

    # Card inner frame (solid or Pendulum split gradient)
    fx0, fy0, fx1, fy1 = 11, 11, CARD_WIDTH - 11, CARD_HEIGHT - 11
    if not is_pendulum:
        _fill_rect(buf, fx0, fy0, fx1, fy1, _rgb(top_color))
    else:
        split_start = 285
        split_end = 365
        _fill_rect(buf, fx0, fy0, fx1, split_start, _rgb(top_color))
        span_len = fx1 - fx0
        for y in range(split_start, split_end):
            t = (y - split_start) / (split_end - split_start)
            col = _rgb(_lerp_color(top_color, bot_color, t))
            off = y * _STRIDE + 1 + fx0 * 3
            buf[off : off + span_len * 3] = col * span_len
        _fill_rect(buf, fx0, split_end, fx1, fy1, _rgb(bot_color))

    _draw_rect_border(buf, fx0, fy0, fx1, fy1, _rgb(_shade(top_color, 0.55)), thickness=2)

    # Header bar (Name + Attribute badge)
    hx0, hy0, hx1, hy1 = 22, 22, CARD_WIDTH - 22, 70
    header_fill = _lerp_color(top_color, (255, 255, 255), 0.14 if luminance < 155 else 0.25)
    _fill_rect(buf, hx0, hy0, hx1, hy1, _rgb(header_fill))
    _draw_rect_border(buf, hx0, hy0, hx1, hy1, _rgb(_shade(top_color, 0.48)), thickness=2)

    # Attribute badge on top-right
    if card_type & TYPE_SPELL:
        attr_label, attr_color = "SPELL", _COLOR_SPELL
    elif card_type & TYPE_TRAP:
        attr_label, attr_color = "TRAP", _COLOR_TRAP
    else:
        attr_label, attr_color = _ATTR_NAMES.get(attr_val, ("ATTR", (105, 112, 126)))

    badge_cx, badge_cy = hx1 - 24, (hy0 + hy1) // 2
    _fill_circle(buf, badge_cx, badge_cy, 17, _rgb((28, 30, 38)))
    _fill_circle(buf, badge_cx, badge_cy, 15, _rgb(attr_color))
    short_attr = attr_label[:5]
    text_w = len(short_attr) * 6 - 1
    _draw_text(buf, badge_cx - text_w // 2, badge_cy - 3, short_attr, _rgb((250, 250, 252)), scale=1)

    # Card title (scale 2 if fits cleanly, otherwise wrapped scale 1/2)
    title_max_w = (hx1 - 48) - (hx0 + 10)
    if len(name) * 12 <= title_max_w:
        _draw_text(buf, hx0 + 10, hy0 + 17, name, header_text_rgb, scale=2, max_width=title_max_w)
    else:
        title_lines = _wrap_text(name, max_chars=max(10, title_max_w // 6), max_lines=2)
        for idx, line in enumerate(title_lines):
            _draw_text(buf, hx0 + 10, hy0 + 11 + idx * 13, line, header_text_rgb, scale=1, max_width=title_max_w)

    # Level / Rank / Link / Spell-Trap subtype strip (y=74..96)
    if card_type & (TYPE_SPELL | TYPE_TRAP):
        sub_label = _format_type_bracket(card, card_type)
        _draw_text(buf, CARD_WIDTH - 28 - len(sub_label) * 6, 80, sub_label, header_text_rgb, scale=1)
    elif card_type & TYPE_LINK:
        link_txt = f"LINK-{max(1, level)}"
        _draw_text(buf, CARD_WIDTH - 28 - len(link_txt) * 6, 80, link_txt, header_text_rgb, scale=1)
    else:
        stars = max(0, min(13, level))
        is_xyz = bool(card_type & TYPE_XYZ)
        star_outer = _rgb((34, 34, 42))
        star_inner = _rgb((235, 194, 58) if not is_xyz else (218, 68, 56))
        for i in range(stars):
            sx = (40 + i * 22) if is_xyz else (CARD_WIDTH - 40 - i * 22)
            _fill_circle(buf, sx, 85, 8, star_outer)
            _fill_circle(buf, sx, 85, 6, star_inner)

    # Central procedural geometric art frame
    if is_pendulum:
        art_box = (24, 100, CARD_WIDTH - 24, 356)
    else:
        art_box = (36, 102, CARD_WIDTH - 36, 388)
    _render_procedural_emblem(buf, passcode, top_color, art_box)

    # Pendulum scale & Pendulum effect box
    if is_pendulum:
        px0, py0, px1, py1 = 22, 362, CARD_WIDTH - 22, 434
        _fill_rect(buf, px0, py0, px1, py1, _rgb((236, 240, 232)))
        _draw_rect_border(buf, px0, py0, px1, py1, _rgb((28, 72, 64)), thickness=2)

        # Left & Right scale badges
        _fill_rect(buf, px0 + 2, py0 + 2, px0 + 40, py1 - 2, _rgb((38, 108, 178)))
        _fill_rect(buf, px1 - 40, py0 + 2, px1 - 2, py1 - 2, _rgb((196, 56, 68)))
        l_txt = str(int(lscale))
        r_txt = str(int(rscale))
        _draw_text(buf, px0 + 21 - len(l_txt) * 6, py0 + 28, l_txt, _rgb((252, 252, 255)), scale=2)
        _draw_text(buf, px1 - 21 - len(r_txt) * 6, py0 + 28, r_txt, _rgb((252, 252, 255)), scale=2)

        pend_text = str(card.get("pendulum_effect") or "").strip()
        if not pend_text:
            pend_text = f"Pendulum Scale {lscale} / {rscale}"
        p_lines = _wrap_text(pend_text, max_chars=46, max_lines=5)
        for idx, line in enumerate(p_lines):
            _draw_text(buf, px0 + 48, py0 + 8 + idx * 12, line, _rgb((24, 28, 32)), scale=1, max_width=282)

        ex0, ey0, ex1, ey1 = 22, 440, CARD_WIDTH - 22, 568
    else:
        ex0, ey0, ex1, ey1 = 22, 398, CARD_WIDTH - 22, 568

    # Effect & Type box
    _fill_rect(buf, ex0, ey0, ex1, ey1, _rgb((242, 236, 220)))
    _draw_rect_border(buf, ex0, ey0, ex1, ey1, _rgb(_shade(bot_color, 0.45)), thickness=2)

    type_line = _format_type_bracket(card, card_type)
    _draw_text(buf, ex0 + 10, ey0 + 8, type_line, _rgb((24, 24, 30)), scale=1, max_width=(ex1 - ex0 - 20))
    _fill_rect(buf, ex0 + 8, ey0 + 20, ex1 - 8, ey0 + 22, _rgb((168, 158, 138)))

    raw_desc = str(
        card.get("monster_effect")
        or card.get("effect_text")
        or card.get("desc")
        or ""
    ).strip()
    text_area_top = ey0 + 26
    stats_top = ey1 - 22
    max_effect_lines = max(2, (stats_top - text_area_top - 4) // 11)
    max_effect_chars = (ex1 - ex0 - 20) // 6
    effect_lines = _wrap_text(raw_desc, max_chars=max_effect_chars, max_lines=max_effect_lines)
    for idx, line in enumerate(effect_lines):
        _draw_text(
            buf,
            ex0 + 10,
            text_area_top + idx * 11,
            line,
            _rgb((28, 28, 34)),
            scale=1,
            max_width=(ex1 - ex0 - 20),
        )

    # Bottom ATK / DEF bar inside effect box
    _fill_rect(buf, ex0 + 8, stats_top - 2, ex1 - 8, stats_top, _rgb((140, 132, 114)))
    if card_type & TYPE_MONSTER:
        atk_str = "?" if atk < 0 else str(atk)
        if card_type & TYPE_LINK:
            stats_txt = f"ATK/ {atk_str}   LINK-{max(1, level)}"
        else:
            def_str = "?" if defense < 0 else str(defense)
            stats_txt = f"ATK/ {atk_str}   DEF/ {def_str}"
    else:
        stats_txt = _format_type_bracket(card, card_type).strip("[]")
    _draw_text(
        buf,
        ex1 - 12 - len(stats_txt) * 6,
        stats_top + 4,
        stats_txt,
        _rgb((24, 24, 30)),
        scale=1,
    )

    # Creator attribution & passcode footer bar
    fx_bar_y0, fx_bar_y1 = 574, 594
    _fill_rect(buf, 22, fx_bar_y0, CARD_WIDTH - 22, fx_bar_y1, _rgb((28, 30, 38)))
    creator_lbl = f"[{_extract_creator_label(card)}]"
    _draw_text(buf, 28, fx_bar_y0 + 6, creator_lbl, _rgb((220, 224, 232)), scale=1, max_width=270)
    code_lbl = f"{passcode:09d}" if passcode > 0 else "CUSTOM"
    _draw_text(
        buf,
        CARD_WIDTH - 28 - len(code_lbl) * 6,
        fx_bar_y0 + 6,
        code_lbl,
        _rgb((175, 182, 194)),
        scale=1,
    )

    ihdr = struct.pack(">IIBBBBB", CARD_WIDTH, CARD_HEIGHT, 8, 2, 0, 0, 0)
    idat = zlib.compress(bytes(buf), level=3)
    png_bytes = (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", idat)
        + _png_chunk(b"IEND", b"")
    )

    if out_path is not None:
        target = Path(out_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(png_bytes)

    return png_bytes
