"""Wire encoders for turning opaque references into tool-native text values."""

from __future__ import annotations

import base64
from typing import Any

from .errors import FileEncodingError
from .types import FileEncoding, FileRecord


def encode_record(record: FileRecord, encoding: FileEncoding) -> tuple[Any, int]:
    try:
        if encoding == "local-path":
            return str(record.path), 0
        data = record.path.read_bytes()
        if encoding == "base64":
            return base64.b64encode(data).decode("ascii"), len(data)
        if encoding == "data-uri":
            encoded = base64.b64encode(data).decode("ascii")
            return f"data:{record.mime_type};base64,{encoded}", len(data)
        if encoding == "utf8":
            return data.decode("utf-8"), len(data)
    except (OSError, UnicodeDecodeError) as error:
        raise FileEncodingError("registered file could not be encoded") from error
    raise FileEncodingError(f"unsupported file encoding: {encoding}")
