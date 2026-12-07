"""Utilidades de protección local de datos sensibles usando Windows DPAPI."""

import base64
import ctypes
import ctypes.wintypes
import os
from pathlib import Path


class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", ctypes.wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


def protect_secret(plaintext: str) -> str:
    """Encripta un texto usando Windows DPAPI vinculado al usuario actual."""
    if not plaintext:
        return ""
    if os.name != "nt":
        return base64.b64encode(plaintext.encode("utf-8")).decode("ascii")

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32

    raw = plaintext.encode("utf-8")
    blob_in = _DATA_BLOB(len(raw), ctypes.create_string_buffer(raw, len(raw)))
    blob_out = _DATA_BLOB()

    if not crypt32.CryptProtectData(
        ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out)
    ):
        raise RuntimeError("No se pudo encriptar el dato con Windows DPAPI.")

    try:
        encrypted_bytes = ctypes.string_at(blob_out.pbData, blob_out.cbData)
        return base64.b64encode(encrypted_bytes).decode("ascii")
    finally:
        kernel32.LocalFree(blob_out.pbData)


def unprotect_secret(encoded: str) -> str:
    """Desencripta un texto previamente protegido con protect_secret."""
    if not encoded:
        return ""
    raw = base64.b64decode(encoded.encode("ascii"))
    if os.name != "nt":
        return raw.decode("utf-8")

    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32

    blob_in = _DATA_BLOB(len(raw), ctypes.create_string_buffer(raw, len(raw)))
    blob_out = _DATA_BLOB()

    if not crypt32.CryptUnprotectData(
        ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out)
    ):
        raise RuntimeError("No se pudo desencriptar el dato con Windows DPAPI.")

    try:
        decrypted_bytes = ctypes.string_at(blob_out.pbData, blob_out.cbData)
        return decrypted_bytes.decode("utf-8")
    finally:
        kernel32.LocalFree(blob_out.pbData)


def save_encrypted_note(path: Path, text: str) -> None:
    """Guarda información sensible encriptada en disco."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(protect_secret(text), encoding="utf-8")


def load_encrypted_note(path: Path) -> str:
    """Lee información sensible encriptada desde disco."""
    if not path.exists():
        return ""
    return unprotect_secret(path.read_text(encoding="utf-8").strip())
