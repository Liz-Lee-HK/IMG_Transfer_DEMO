#!/usr/bin/env python3.11
"""Image conversion MCP server that returns file IDs instead of file content.

This server models a remote MCP service that accepts file content as base64
text, processes it, stores the result on the service/backend side, and returns
only a file reference plus metadata to the agent.
"""

from __future__ import annotations

import base64
import io
import json
import os
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP
from PIL import Image

from file_store import LocalFileStore

mcp = FastMCP("imgconv_file_id")

FORMAT_MAP = {
    "png": "PNG",
    "jpeg": "JPEG",
    "jpg": "JPEG",
    "webp": "WEBP",
    "bmp": "BMP",
    "gif": "GIF",
}


def _store() -> LocalFileStore:
    out_dir = os.getenv("MCP_FILE_ID_STORE_DIR", "").strip()
    if not out_dir:
        out_dir = str(Path(__file__).resolve().parents[1] / "outputs" / "Claude-agent-Hook-first")
    return LocalFileStore(out_dir)


def _decode_image(image_base64: str) -> Image.Image:
    raw = base64.b64decode(image_base64)
    return Image.open(io.BytesIO(raw))


def _encode_bytes(img: Image.Image, fmt: str, **save_kwargs: Any) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format=fmt, **save_kwargs)
    return buf.getvalue()


def _file_result(data: bytes, *, suffix: str, original_size: int, **metadata: Any) -> str:
    stored = _store().save_bytes(data, suffix=suffix, filename_prefix="converted")
    return json.dumps({
        "output_file": {
            "file_id": stored.file_id,
            "filename": stored.filename,
            "mime_type": stored.mime_type,
            "size": stored.size,
        },
        "original_size": original_size,
        "converted_size": stored.size,
        **metadata,
    }, ensure_ascii=False)


@mcp.tool()
def convert_format(image_base64: str, target_format: str, image_mime_type: str = "") -> str:
    """将图片转换为指定格式（PNG / JPEG / WebP / BMP / GIF）。

    Args:
        image_base64: 图片的 base64 编码数据
        target_format: 目标格式，可选 png、jpeg、webp、bmp、gif
        image_mime_type: 原始图片 MIME 类型（可选）

    Returns:
        JSON with output_file (file_id, filename, mime_type, size),
        original_format, target_format, original_size, converted_size
    """
    target = target_format.lower().replace("jpg", "jpeg")
    if target not in FORMAT_MAP:
        return json.dumps({"error": f"不支持的目标格式: {target_format}"}, ensure_ascii=False)

    try:
        original_size = len(base64.b64decode(image_base64))
        img = _decode_image(image_base64)
        original_format = (img.format or "unknown").lower()
        if target in ("jpeg", "jpg") and img.mode in ("RGBA", "P", "LA"):
            img = img.convert("RGB")

        pillow_fmt = FORMAT_MAP[target]
        save_kwargs: dict[str, Any] = {}
        if pillow_fmt == "JPEG":
            save_kwargs["quality"] = 95
        data = _encode_bytes(img, pillow_fmt, **save_kwargs)
        return _file_result(
            data,
            suffix=f".{target}",
            original_size=original_size,
            original_format=original_format,
            target_format=target,
        )
    except Exception as exc:
        return json.dumps({"error": str(exc)}, ensure_ascii=False)


@mcp.tool()
def resize_image(image_base64: str, width: int, height: int, keep_aspect_ratio: bool = True) -> str:
    """将图片缩放到指定宽高，返回文件引用而不是文件内容。"""
    try:
        original_size = len(base64.b64decode(image_base64))
        img = _decode_image(image_base64)
        original_format = (img.format or "png").lower()
        if keep_aspect_ratio:
            img.thumbnail((width, height), Image.Resampling.LANCZOS)
        else:
            img = img.resize((width, height), Image.Resampling.LANCZOS)
        pillow_fmt = FORMAT_MAP.get(original_format, "PNG")
        save_kwargs: dict[str, Any] = {}
        if pillow_fmt == "JPEG":
            save_kwargs["quality"] = 95
        data = _encode_bytes(img, pillow_fmt, **save_kwargs)
        return _file_result(data, suffix=f".{original_format}", original_size=original_size, width=img.width, height=img.height)
    except Exception as exc:
        return json.dumps({"error": str(exc)}, ensure_ascii=False)


@mcp.tool()
def compress_image(image_base64: str, quality: int = 75) -> str:
    """压缩图片并返回文件引用而不是文件内容。"""
    quality = max(1, min(100, quality))
    try:
        original_size = len(base64.b64decode(image_base64))
        img = _decode_image(image_base64)
        original_format = (img.format or "jpeg").lower()
        if img.mode in ("RGBA", "P", "LA"):
            img = img.convert("RGB")
            pillow_fmt = "JPEG"
        else:
            pillow_fmt = FORMAT_MAP.get(original_format, "JPEG")
        data = _encode_bytes(img, pillow_fmt, quality=quality, optimize=True)
        suffix = ".jpeg" if pillow_fmt == "JPEG" else f".{original_format}"
        return _file_result(data, suffix=suffix, original_size=original_size, quality=quality)
    except Exception as exc:
        return json.dumps({"error": str(exc)}, ensure_ascii=False)


if __name__ == "__main__":
    mcp.run(transport="stdio")
