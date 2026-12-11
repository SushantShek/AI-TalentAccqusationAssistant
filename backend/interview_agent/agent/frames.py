"""Frame encoding without image libraries.

The ID-check and face-monitor paths receive raw RGB frames from the LiveKit video track
and must hand encoded images to the face detector, the IDV provider and the ID vault. The
base dependency set has numpy but no Pillow or OpenCV, so this module ships:

* :func:`encode_jpeg` - a minimal baseline JPEG encoder (4:4:4, standard Annex K
  quantisation and Huffman tables, IJG quality scaling). The DCT and quantisation are
  vectorised with numpy; the entropy coder is a Python loop, so frames are downscaled to
  ``MAX_ENCODE_WIDTH`` first (plenty for a face detector and an ID photo check). The
  output is a standard JFIF file that any decoder (vendor IDV APIs included) accepts.
* :func:`encode_png` - a tiny zlib-based PNG writer used as the fallback if the JPEG path
  raises for any reason.

:func:`encode_frame` picks JPEG, falls back to PNG, and returns the bytes with the
extension and content type the callers need for object keys and uploads.
"""

from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass

import numpy as np

MAX_ENCODE_WIDTH = 640

# ---- standard tables (ITU T.81 Annex K) ----------------------------------------------------

_LUMA_Q = np.array(
    [
        [16, 11, 10, 16, 24, 40, 51, 61],
        [12, 12, 14, 19, 26, 58, 60, 55],
        [14, 13, 16, 24, 40, 57, 69, 56],
        [14, 17, 22, 29, 51, 87, 80, 62],
        [18, 22, 37, 56, 68, 109, 103, 77],
        [24, 35, 55, 64, 81, 104, 113, 92],
        [49, 64, 78, 87, 103, 121, 120, 101],
        [72, 92, 95, 98, 112, 100, 103, 99],
    ],
    dtype=np.float64,
)
_CHROMA_Q = np.array(
    [
        [17, 18, 24, 47, 99, 99, 99, 99],
        [18, 21, 26, 66, 99, 99, 99, 99],
        [24, 26, 56, 99, 99, 99, 99, 99],
        [47, 66, 99, 99, 99, 99, 99, 99],
        [99, 99, 99, 99, 99, 99, 99, 99],
        [99, 99, 99, 99, 99, 99, 99, 99],
        [99, 99, 99, 99, 99, 99, 99, 99],
        [99, 99, 99, 99, 99, 99, 99, 99],
    ],
    dtype=np.float64,
)
_ZIGZAG = np.array(
    [
        0, 1, 8, 16, 9, 2, 3, 10, 17, 24, 32, 25, 18, 11, 4, 5,
        12, 19, 26, 33, 40, 48, 41, 34, 27, 20, 13, 6, 7, 14, 21, 28,
        35, 42, 49, 56, 57, 50, 43, 36, 29, 22, 15, 23, 30, 37, 44, 51,
        58, 59, 52, 45, 38, 31, 39, 46, 53, 60, 61, 54, 47, 55, 62, 63,
    ]
)  # fmt: skip

_DC_LUMA_BITS = [0, 1, 5, 1, 1, 1, 1, 1, 1, 0, 0, 0, 0, 0, 0, 0]
_DC_LUMA_VALS = list(range(12))
_DC_CHROMA_BITS = [0, 3, 1, 1, 1, 1, 1, 1, 1, 1, 1, 0, 0, 0, 0, 0]
_DC_CHROMA_VALS = list(range(12))
_AC_LUMA_BITS = [0, 2, 1, 3, 3, 2, 4, 3, 5, 5, 4, 4, 0, 0, 1, 0x7D]
_AC_LUMA_VALS = [
    0x01, 0x02, 0x03, 0x00, 0x04, 0x11, 0x05, 0x12, 0x21, 0x31, 0x41, 0x06, 0x13, 0x51, 0x61,
    0x07, 0x22, 0x71, 0x14, 0x32, 0x81, 0x91, 0xA1, 0x08, 0x23, 0x42, 0xB1, 0xC1, 0x15, 0x52,
    0xD1, 0xF0, 0x24, 0x33, 0x62, 0x72, 0x82, 0x09, 0x0A, 0x16, 0x17, 0x18, 0x19, 0x1A, 0x25,
    0x26, 0x27, 0x28, 0x29, 0x2A, 0x34, 0x35, 0x36, 0x37, 0x38, 0x39, 0x3A, 0x43, 0x44, 0x45,
    0x46, 0x47, 0x48, 0x49, 0x4A, 0x53, 0x54, 0x55, 0x56, 0x57, 0x58, 0x59, 0x5A, 0x63, 0x64,
    0x65, 0x66, 0x67, 0x68, 0x69, 0x6A, 0x73, 0x74, 0x75, 0x76, 0x77, 0x78, 0x79, 0x7A, 0x83,
    0x84, 0x85, 0x86, 0x87, 0x88, 0x89, 0x8A, 0x92, 0x93, 0x94, 0x95, 0x96, 0x97, 0x98, 0x99,
    0x9A, 0xA2, 0xA3, 0xA4, 0xA5, 0xA6, 0xA7, 0xA8, 0xA9, 0xAA, 0xB2, 0xB3, 0xB4, 0xB5, 0xB6,
    0xB7, 0xB8, 0xB9, 0xBA, 0xC2, 0xC3, 0xC4, 0xC5, 0xC6, 0xC7, 0xC8, 0xC9, 0xCA, 0xD2, 0xD3,
    0xD4, 0xD5, 0xD6, 0xD7, 0xD8, 0xD9, 0xDA, 0xE1, 0xE2, 0xE3, 0xE4, 0xE5, 0xE6, 0xE7, 0xE8,
    0xE9, 0xEA, 0xF1, 0xF2, 0xF3, 0xF4, 0xF5, 0xF6, 0xF7, 0xF8, 0xF9, 0xFA,
]  # fmt: skip
_AC_CHROMA_BITS = [0, 2, 1, 2, 4, 4, 3, 4, 7, 5, 4, 4, 0, 1, 2, 0x77]
_AC_CHROMA_VALS = [
    0x00, 0x01, 0x02, 0x03, 0x11, 0x04, 0x05, 0x21, 0x31, 0x06, 0x12, 0x41, 0x51, 0x07, 0x61,
    0x71, 0x13, 0x22, 0x32, 0x81, 0x08, 0x14, 0x42, 0x91, 0xA1, 0xB1, 0xC1, 0x09, 0x23, 0x33,
    0x52, 0xF0, 0x15, 0x62, 0x72, 0xD1, 0x0A, 0x16, 0x24, 0x34, 0xE1, 0x25, 0xF1, 0x17, 0x18,
    0x19, 0x1A, 0x26, 0x27, 0x28, 0x29, 0x2A, 0x35, 0x36, 0x37, 0x38, 0x39, 0x3A, 0x43, 0x44,
    0x45, 0x46, 0x47, 0x48, 0x49, 0x4A, 0x53, 0x54, 0x55, 0x56, 0x57, 0x58, 0x59, 0x5A, 0x63,
    0x64, 0x65, 0x66, 0x67, 0x68, 0x69, 0x6A, 0x73, 0x74, 0x75, 0x76, 0x77, 0x78, 0x79, 0x7A,
    0x82, 0x83, 0x84, 0x85, 0x86, 0x87, 0x88, 0x89, 0x8A, 0x92, 0x93, 0x94, 0x95, 0x96, 0x97,
    0x98, 0x99, 0x9A, 0xA2, 0xA3, 0xA4, 0xA5, 0xA6, 0xA7, 0xA8, 0xA9, 0xAA, 0xB2, 0xB3, 0xB4,
    0xB5, 0xB6, 0xB7, 0xB8, 0xB9, 0xBA, 0xC2, 0xC3, 0xC4, 0xC5, 0xC6, 0xC7, 0xC8, 0xC9, 0xCA,
    0xD2, 0xD3, 0xD4, 0xD5, 0xD6, 0xD7, 0xD8, 0xD9, 0xDA, 0xE2, 0xE3, 0xE4, 0xE5, 0xE6, 0xE7,
    0xE8, 0xE9, 0xEA, 0xF2, 0xF3, 0xF4, 0xF5, 0xF6, 0xF7, 0xF8, 0xF9, 0xFA,
]  # fmt: skip


def _huffman_table(bits: list[int], vals: list[int]) -> dict[int, tuple[int, int]]:
    """Canonical Huffman codes: symbol -> (code, length)."""
    table: dict[int, tuple[int, int]] = {}
    code = 0
    k = 0
    for length in range(1, 17):
        for _ in range(bits[length - 1]):
            table[vals[k]] = (code, length)
            code += 1
            k += 1
        code <<= 1
    return table


_DC_LUMA = _huffman_table(_DC_LUMA_BITS, _DC_LUMA_VALS)
_DC_CHROMA = _huffman_table(_DC_CHROMA_BITS, _DC_CHROMA_VALS)
_AC_LUMA = _huffman_table(_AC_LUMA_BITS, _AC_LUMA_VALS)
_AC_CHROMA = _huffman_table(_AC_CHROMA_BITS, _AC_CHROMA_VALS)

_DCT = np.array(
    [
        [
            (np.sqrt(0.5) if i == 0 else 1.0) * 0.5 * np.cos((2 * j + 1) * i * np.pi / 16)
            for j in range(8)
        ]
        for i in range(8)
    ],
    dtype=np.float64,
)


def _scaled_quant(table: np.ndarray, quality: int) -> np.ndarray:
    quality = max(1, min(100, quality))
    scale = 5000 / quality if quality < 50 else 200 - 2 * quality
    q = np.floor((table * scale + 50) / 100)
    return np.clip(q, 1, 255)


class _BitWriter:
    __slots__ = ("_acc", "_bits", "out")

    def __init__(self) -> None:
        self.out = bytearray()
        self._acc = 0
        self._bits = 0

    def write(self, code: int, length: int) -> None:
        self._acc = (self._acc << length) | (code & ((1 << length) - 1))
        self._bits += length
        while self._bits >= 8:
            self._bits -= 8
            byte = (self._acc >> self._bits) & 0xFF
            self.out.append(byte)
            if byte == 0xFF:
                self.out.append(0x00)
        self._acc &= (1 << self._bits) - 1 if self._bits else 0

    def finish(self) -> bytes:
        if self._bits:
            self.write(0x7F, 8 - self._bits)
        return bytes(self.out)


def _category(value: int) -> int:
    return int(abs(value)).bit_length()


def _encode_blocks(
    writer: _BitWriter,
    coeffs: np.ndarray,
    dc_table: dict[int, tuple[int, int]],
    ac_table: dict[int, tuple[int, int]],
    prev_dc: int,
) -> int:
    """Entropy-code quantised zigzag blocks (N, 64) of one component in raster order."""
    for block in coeffs:
        dc = int(block[0])
        diff = dc - prev_dc
        prev_dc = dc
        cat = _category(diff)
        code, length = dc_table[cat]
        writer.write(code, length)
        if cat:
            writer.write(diff if diff > 0 else diff + (1 << cat) - 1, cat)
        nz = np.nonzero(block[1:])[0]
        run_from = 1
        for pos in nz:
            k = int(pos) + 1
            run = k - run_from
            while run >= 16:
                code, length = ac_table[0xF0]
                writer.write(code, length)
                run -= 16
            value = int(block[k])
            cat = _category(value)
            code, length = ac_table[(run << 4) | cat]
            writer.write(code, length)
            writer.write(value if value > 0 else value + (1 << cat) - 1, cat)
            run_from = k + 1
        if run_from <= 63:
            code, length = ac_table[0x00]
            writer.write(code, length)
    return prev_dc


def _segment(marker: int, payload: bytes) -> bytes:
    return struct.pack(">BBH", 0xFF, marker, len(payload) + 2) + payload


def _dht(class_id: int, bits: list[int], vals: list[int]) -> bytes:
    return _segment(0xC4, bytes([class_id, *bits, *vals]))


def downscale(rgb: np.ndarray, max_width: int = MAX_ENCODE_WIDTH) -> np.ndarray:
    """Nearest-neighbour downscale so the width is at most ``max_width``."""
    width = rgb.shape[1]
    if width <= max_width:
        return rgb
    factor = -(-width // max_width)
    return np.ascontiguousarray(rgb[::factor, ::factor])


def encode_jpeg(rgb: np.ndarray, quality: int = 85) -> bytes:
    """Encode an (H, W, 3) uint8 RGB array as a baseline JFIF JPEG (4:4:4)."""
    if rgb.ndim != 3 or rgb.shape[2] < 3:
        raise ValueError("expected an (H, W, 3) RGB array")
    height, width = rgb.shape[0], rgb.shape[1]
    if height == 0 or width == 0:
        raise ValueError("empty frame")
    img = rgb[:, :, :3].astype(np.float64)
    r, g, b = img[..., 0], img[..., 1], img[..., 2]
    planes = [
        0.299 * r + 0.587 * g + 0.114 * b,
        -0.168736 * r - 0.331264 * g + 0.5 * b + 128.0,
        0.5 * r - 0.418688 * g - 0.081312 * b + 128.0,
    ]
    pad_h, pad_w = (-height) % 8, (-width) % 8
    luma_q = _scaled_quant(_LUMA_Q, quality)
    chroma_q = _scaled_quant(_CHROMA_Q, quality)

    def quantise(plane: np.ndarray, q: np.ndarray) -> np.ndarray:
        padded = np.pad(plane, ((0, pad_h), (0, pad_w)), mode="edge") - 128.0
        bh, bw = padded.shape[0] // 8, padded.shape[1] // 8
        blocks = padded.reshape(bh, 8, bw, 8).transpose(0, 2, 1, 3).reshape(-1, 8, 8)
        dct = np.einsum("ij,njk,lk->nil", _DCT, blocks, _DCT)
        quant = np.round(dct / q).astype(np.int32).reshape(-1, 64)
        return quant[:, _ZIGZAG]

    comps = [
        quantise(planes[0], luma_q),
        quantise(planes[1], chroma_q),
        quantise(planes[2], chroma_q),
    ]
    writer = _BitWriter()
    prev = [0, 0, 0]
    tables = [(_DC_LUMA, _AC_LUMA), (_DC_CHROMA, _AC_CHROMA), (_DC_CHROMA, _AC_CHROMA)]
    # interleaved MCUs: with 1x1 sampling each MCU is one block from each component
    for i in range(comps[0].shape[0]):
        for c in range(3):
            prev[c] = _encode_blocks(
                writer, comps[c][i : i + 1], tables[c][0], tables[c][1], prev[c]
            )
    scan = writer.finish()

    out = bytearray(b"\xff\xd8")
    out += _segment(0xE0, b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00")
    out += _segment(0xDB, bytes([0]) + bytes(int(v) for v in luma_q.reshape(-1)[_ZIGZAG]))
    out += _segment(0xDB, bytes([1]) + bytes(int(v) for v in chroma_q.reshape(-1)[_ZIGZAG]))
    out += _segment(
        0xC0,
        struct.pack(">BHHB", 8, height, width, 3) + bytes([1, 0x11, 0, 2, 0x11, 1, 3, 0x11, 1]),
    )
    out += _dht(0x00, _DC_LUMA_BITS, _DC_LUMA_VALS)
    out += _dht(0x10, _AC_LUMA_BITS, _AC_LUMA_VALS)
    out += _dht(0x01, _DC_CHROMA_BITS, _DC_CHROMA_VALS)
    out += _dht(0x11, _AC_CHROMA_BITS, _AC_CHROMA_VALS)
    out += _segment(0xDA, bytes([3, 1, 0x00, 2, 0x11, 3, 0x11, 0, 63, 0]))
    out += scan
    out += b"\xff\xd9"
    return bytes(out)


def encode_png(rgb: np.ndarray) -> bytes:
    """Encode an (H, W, 3) uint8 RGB array as a PNG (filter 0, zlib)."""
    if rgb.ndim != 3 or rgb.shape[2] < 3:
        raise ValueError("expected an (H, W, 3) RGB array")
    height, width = rgb.shape[0], rgb.shape[1]
    data = np.ascontiguousarray(rgb[:, :, :3].astype(np.uint8))
    raw = b"".join(b"\x00" + data[y].tobytes() for y in range(height))

    def chunk(tag: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(tag + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", crc)

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 6))
        + chunk(b"IEND", b"")
    )


@dataclass(frozen=True)
class EncodedFrame:
    data: bytes
    ext: str
    content_type: str


def encode_frame(rgb: np.ndarray, *, quality: int = 85) -> EncodedFrame:
    """JPEG when possible, PNG otherwise; the frame is downscaled to ``MAX_ENCODE_WIDTH`` first."""
    small = downscale(np.asarray(rgb))
    try:
        return EncodedFrame(encode_jpeg(small, quality=quality), "jpg", "image/jpeg")
    except Exception:
        return EncodedFrame(encode_png(small), "png", "image/png")
