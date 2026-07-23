"""Strict decoding and file type inference without persistence side effects."""

from __future__ import annotations

import base64
import binascii
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

BASE64_RE = re.compile(r"^[A-Za-z0-9+/]+={0,2}$")
DATA_URI_RE = re.compile(
    r"^data:(?P<mime>[^;,]+)?(?P<base64>;base64)?,(?P<data>[\s\S]*)$", re.I
)
FILE_LIKE_KEY_RE = re.compile(
    r"(?:^|_)(?:base64|b64|bytes?|binary|blob|file_content|image_data|"
    r"pdf_data|audio_data|video_data|document_data|data_uri|data_url|"
    r"output_file|result_file)(?:_|$)",
    re.I,
)
PATH_LIKE_KEY_RE = re.compile(r"(?:^|_)(?:path|file_path|local_path)(?:_|$)", re.I)


@dataclass(frozen=True)
class DecodedPayload:
    bytes_value: bytes
    mime_type: str
    extension: str


def is_probably_text(data: bytes) -> bool:
    if not data or b"\x00" in data:
        return False
    try:
        decoded = data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return "\ufffd" not in decoded


def infer_mime_type(data: bytes, name: str = "") -> str:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    if data.startswith(b"RIFF") and data[8:12] == b"WAVE":
        return "audio/wav"
    if data.startswith(b"%PDF-"):
        return "application/pdf"
    if data.startswith(b"PK\x03\x04"):
        return "application/zip"
    if data.startswith(b"ID3"):
        return "audio/mpeg"
    suffix = Path(name).suffix.lower()
    by_suffix = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".gif": "image/gif",
        ".webp": "image/webp",
        ".pdf": "application/pdf",
        ".zip": "application/zip",
        ".txt": "text/plain",
        ".md": "text/markdown",
        ".json": "application/json",
        ".csv": "text/csv",
        ".wav": "audio/wav",
        ".mp3": "audio/mpeg",
    }
    if suffix in by_suffix:
        return by_suffix[suffix]
    return "text/plain" if is_probably_text(data) else "application/octet-stream"


def extension_for_mime(mime_type: str) -> str:
    return {
        "image/png": ".png",
        "image/jpeg": ".jpeg",
        "image/gif": ".gif",
        "image/webp": ".webp",
        "application/pdf": ".pdf",
        "application/zip": ".zip",
        "application/json": ".json",
        "text/plain": ".txt",
        "text/markdown": ".md",
        "text/csv": ".csv",
        "audio/wav": ".wav",
        "audio/mpeg": ".mp3",
    }.get(mime_type, ".bin")


def decode_data_uri(value: str) -> DecodedPayload | None:
    match = DATA_URI_RE.fullmatch(value.strip())
    if not match:
        return None
    mime_type = match.group("mime") or "application/octet-stream"
    try:
        if match.group("base64"):
            data = base64.b64decode(
                re.sub(r"\s+", "", match.group("data")), validate=True
            )
        else:
            from urllib.parse import unquote_to_bytes

            data = unquote_to_bytes(match.group("data"))
    except (ValueError, binascii.Error):
        return None
    return DecodedPayload(data, mime_type, extension_for_mime(mime_type))


def decode_base64(
    value: str,
    *,
    min_chars: int,
    min_bytes: int,
    allow_text: bool = False,
) -> DecodedPayload | None:
    compact = re.sub(r"\s+", "", value)
    if len(compact) < min_chars or len(compact) % 4 or not BASE64_RE.fullmatch(compact):
        return None
    try:
        data = base64.b64decode(compact, validate=True)
    except binascii.Error:
        return None
    if len(data) < min_bytes:
        return None
    canonical = base64.b64encode(data).decode().rstrip("=")
    if canonical != compact.rstrip("="):
        return None
    if is_probably_text(data) and not allow_text:
        return None
    mime_type = infer_mime_type(data)
    return DecodedPayload(data, mime_type, extension_for_mime(mime_type))


def decode_file_payload(
    value: str,
    *,
    min_chars: int,
    min_bytes: int,
    allow_text: bool = False,
) -> DecodedPayload | None:
    return decode_data_uri(value) or decode_base64(
        value,
        min_chars=min_chars,
        min_bytes=min_bytes,
        allow_text=allow_text,
    )


def try_parse_json(value: str) -> Any | None:
    stripped = value.strip()
    if not stripped.startswith(("{", "[")):
        return None
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        return None


def contains_inline_payload(
    value: Any,
    *,
    min_chars: int,
    min_bytes: int,
    key: str = "",
) -> bool:
    if isinstance(value, str):
        strong_hint = bool(FILE_LIKE_KEY_RE.search(key))
        decoded = decode_file_payload(
            value,
            min_chars=1 if strong_hint else min_chars,
            min_bytes=1 if strong_hint else min_bytes,
            allow_text=strong_hint,
        )
        if decoded:
            return True
        parsed = try_parse_json(value)
        return parsed is not None and contains_inline_payload(
            parsed, min_chars=min_chars, min_bytes=min_bytes, key=key
        )
    if isinstance(value, list):
        return any(
            contains_inline_payload(
                item, min_chars=min_chars, min_bytes=min_bytes, key=key
            )
            for item in value
        )
    if isinstance(value, dict):
        return any(
            contains_inline_payload(
                item, min_chars=min_chars, min_bytes=min_bytes, key=str(child_key)
            )
            for child_key, item in value.items()
        )
    return False
