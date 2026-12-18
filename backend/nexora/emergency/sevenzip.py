"""Schreibt ein mit AES-256 verschlüsseltes 7z-Archiv (Inhalte und Dateinamen).

Bewusst minimal und ohne Zusatzpakete: ein einziger, nicht komprimierter Datenblock,
verschlüsselt mit dem 7z-AES-Verfahren (AES-256-CBC, Schlüssel aus SHA-256 über
2^19 Runden), dazu ein ebenfalls verschlüsselter Kopfbereich. Lesbar mit 7-Zip,
p7zip, NanaZip, Keka und py7zr.

Format: https://py7zr.readthedocs.io/en/latest/archive_format.html
"""

from __future__ import annotations

import hashlib
import os
import struct
import zlib
from collections.abc import Sequence

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

SIGNATURE = b"7z\xbc\xaf\x27\x1c\x00\x04"
AES_CODER_ID = b"\x06\xf1\x07\x01"
NUM_CYCLES_POWER = 19  # 2^19 SHA-256-Runden wie 7-Zip selbst
MIN_PASSPHRASE = 12
MAX_PASSPHRASE = 128

# Eigenschafts-IDs
K_END, K_HEADER, K_MAIN_STREAMS, K_FILES = 0x00, 0x01, 0x04, 0x05
K_PACK_INFO, K_UNPACK_INFO, K_SUBSTREAMS = 0x06, 0x07, 0x08
K_SIZE, K_CRC, K_FOLDER, K_UNPACK_SIZE = 0x09, 0x0A, 0x0B, 0x0C
K_NUM_UNPACK_STREAM, K_NAME, K_ENCODED_HEADER = 0x0D, 0x11, 0x17


def number(value: int) -> bytes:
    """Variable Ganzzahl des 7z-Formats (wie WriteNumber in 7-Zip)."""
    if value < 0:
        raise ValueError("negative Zahl")
    first, mask, i = 0, 0x80, 0
    while i < 8:
        if value < (1 << (7 * (i + 1))):
            first |= value >> (8 * i)
            break
        first |= mask
        mask >>= 1
        i += 1
    rest = value.to_bytes(8, "little")[:i]
    return bytes([first]) + rest


def derive_key(passphrase: str, salt: bytes = b"") -> bytes:
    data = passphrase.encode("utf-16-le")
    digest = hashlib.sha256()
    for i in range(1 << NUM_CYCLES_POWER):
        digest.update(salt + data + struct.pack("<Q", i))
    return digest.digest()


def _encrypt(key: bytes, iv: bytes, data: bytes) -> bytes:
    padded = data + b"\x00" * (-len(data) % 16)
    encryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
    return encryptor.update(padded) + encryptor.finalize()


def _aes_props(iv: bytes) -> bytes:
    # Kein Salz (wie 7-Zip), 16 Byte IV
    return bytes([NUM_CYCLES_POWER | 0x40, len(iv) - 1]) + iv


def _folder(iv: bytes, unpack_size: int) -> bytes:
    props = _aes_props(iv)
    coder = bytes([0x20 | len(AES_CODER_ID)]) + AES_CODER_ID + number(len(props)) + props
    return (
        bytes([K_UNPACK_INFO, K_FOLDER])
        + number(1)  # ein Ordner
        + b"\x00"  # nicht extern
        + number(1)  # ein Coder
        + coder
        + bytes([K_UNPACK_SIZE])
        + number(unpack_size)
    )


def _pack_info(pos: int, size: int) -> bytes:
    return bytes([K_PACK_INFO]) + number(pos) + number(1) + bytes([K_SIZE]) + number(size)


def build(files: Sequence[tuple[str, bytes]], passphrase: str) -> bytes:
    """Erzeugt das Archiv vollständig im Speicher (kein Klartext auf der Platte)."""
    if not MIN_PASSPHRASE <= len(passphrase) <= MAX_PASSPHRASE:
        raise ValueError("Passphrase hat eine unzulässige Länge")
    if not files:
        raise ValueError("Keine Dateien")
    key = derive_key(passphrase)

    data = b"".join(content for _, content in files)
    data_iv = os.urandom(16)
    packed_data = _encrypt(key, data_iv, data)

    header = bytearray([K_HEADER, K_MAIN_STREAMS])
    header += _pack_info(0, len(packed_data)) + bytes([K_END])
    header += _folder(data_iv, len(data)) + bytes([K_END])
    header += bytes([K_SUBSTREAMS, K_NUM_UNPACK_STREAM]) + number(len(files))
    if len(files) > 1:
        header += bytes([K_SIZE]) + b"".join(number(len(c)) for _, c in files[:-1])
    header += bytes([K_CRC, 1]) + b"".join(
        struct.pack("<I", zlib.crc32(c) & 0xFFFFFFFF) for _, c in files
    )
    header += bytes([K_END, K_END])
    names = b"".join(name.encode("utf-16-le") + b"\x00\x00" for name, _ in files)
    header += bytes([K_FILES]) + number(len(files))
    header += bytes([K_NAME]) + number(len(names) + 1) + b"\x00" + names
    header += bytes([K_END, K_END])

    header_iv = os.urandom(16)
    packed_header = _encrypt(key, header_iv, bytes(header))
    encoded = bytearray([K_ENCODED_HEADER])
    encoded += _pack_info(len(packed_data), len(packed_header)) + bytes([K_END])
    encoded += _folder(header_iv, len(header))
    encoded += bytes([K_CRC, 1]) + struct.pack("<I", zlib.crc32(bytes(header)) & 0xFFFFFFFF)
    encoded += bytes([K_END, K_END])

    next_offset = len(packed_data) + len(packed_header)
    start = struct.pack("<QQI", next_offset, len(encoded), zlib.crc32(bytes(encoded)) & 0xFFFFFFFF)
    return (
        SIGNATURE
        + struct.pack("<I", zlib.crc32(start) & 0xFFFFFFFF)
        + start
        + packed_data
        + packed_header
        + bytes(encoded)
    )
