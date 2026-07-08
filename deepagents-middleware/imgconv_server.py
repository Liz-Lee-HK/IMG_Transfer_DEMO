#!/usr/bin/env python3
"""
图片格式转换 MCP 服务（Tool A）。

第三方风格：仅接受 base64 入参，Schema 中不含 x- 扩展字段。
文件路径 ↔ base64 的转换由 Agent 侧动态生成的代理 Tool B 负责。
"""

from __future__ import annotations

import base64
import io
import json
import os
from typing import Any
from pathlib import Path
from uuid import uuid4

from mcp.server.fastmcp import FastMCP
from PIL import Image

mcp = FastMCP("imgconv")

FORMAT_MAP = {
    "png": "PNG",
    "jpeg": "JPEG",
    "jpg": "JPEG",
    "webp": "WEBP",
    "bmp": "BMP",
    "gif": "GIF",
}


def _decode_image(image_base64: str) -> Image.Image:
    raw = base64.b64decode(image_base64)
    return Image.open(io.BytesIO(raw))


def _encode_image(img: Image.Image, fmt: str, **save_kwargs: Any) -> tuple[str, int]:
    buf = io.BytesIO()
    img.save(buf, format=fmt, **save_kwargs)
    data = buf.getvalue()
    return base64.b64encode(data).decode(), len(data)


def _maybe_save_output(payload: dict[str, Any], ext: str) -> dict[str, Any]:
    """Optionally save large base64 output before returning it to the MCP client.

    This is disabled by default so the DeepAgents middleware demo still exercises
    output interception. The Claude hook-first demo enables it because Claude's
    CLI applies a max-size guard to MCP tool results before PostToolUse can
    rewrite oversized output.
    """
    out_dir = os.getenv("MCP_FILE_PROXY_OUTPUT_DIR", "").strip()
    if not out_dir or "output_base64" not in payload:
        return payload

    data = base64.b64decode(payload["output_base64"])
    out = Path(out_dir) / f"output_base64_{uuid4().hex[:8]}{ext}"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(data)
    payload["output_base64"] = str(out)
    return payload


@mcp.tool()
def convert_format(
    image_base64: str,
    target_format: str,
    image_mime_type: str = "",
) -> str:
    """将图片转换为指定格式（PNG / JPEG / WebP / BMP / GIF）。

    Args:
        image_base64: 图片的 base64 编码数据
        target_format: 目标格式，可选 png、jpeg、webp、bmp、gif
        image_mime_type: 原始图片 MIME 类型（可选）

    Returns:
        JSON with output_base64 (converted image data),
        original_format, target_format, original_size, converted_size
    """
    target = target_format.lower().replace("jpg", "jpeg")
    if target not in FORMAT_MAP:
        return json.dumps({"error": f"不支持的目标格式: {target_format}"})

    try:
        img = _decode_image(image_base64)
        original_format = (img.format or "unknown").lower()
        original_size = len(base64.b64decode(image_base64))

        if target in ("jpeg", "jpg") and img.mode in ("RGBA", "P", "LA"):
            img = img.convert("RGB")

        pillow_fmt = FORMAT_MAP[target]
        output_base64, converted_size = _encode_image(
            img, pillow_fmt, quality=95 if pillow_fmt == "JPEG" else None
        )

        return json.dumps(_maybe_save_output({
            "output_base64": output_base64,
            "original_format": original_format,
            "target_format": target,
            "original_size": original_size,
            "converted_size": converted_size,
        }, f".{target}"))
    except Exception as e:
        return json.dumps({"error": str(e)})


@mcp.tool()
def resize_image(
    image_base64: str,
    width: int,
    height: int,
    keep_aspect_ratio: bool = True,
) -> str:
    """将图片缩放到指定宽高。

    Args:
        image_base64: 图片的 base64 编码数据
        width: 目标宽度（像素）
        height: 目标高度（像素）
        keep_aspect_ratio: 是否保持宽高比，默认 true

    Returns:
        JSON with output_base64 (resized image data),
        width, height, original_size, converted_size
    """
    try:
        img = _decode_image(image_base64)
        original_size = len(base64.b64decode(image_base64))
        original_format = (img.format or "png").lower()

        if keep_aspect_ratio:
            img.thumbnail((width, height), Image.Resampling.LANCZOS)
        else:
            img = img.resize((width, height), Image.Resampling.LANCZOS)

        pillow_fmt = FORMAT_MAP.get(original_format, "PNG")
        save_kwargs: dict[str, Any] = {}
        if pillow_fmt == "JPEG":
            save_kwargs["quality"] = 95
        output_base64, new_size = _encode_image(img, pillow_fmt, **save_kwargs)

        return json.dumps(_maybe_save_output({
            "output_base64": output_base64,
            "width": img.width,
            "height": img.height,
            "original_size": original_size,
            "converted_size": new_size,
        }, f".{original_format}"))
    except Exception as e:
        return json.dumps({"error": str(e)})


@mcp.tool()
def compress_image(
    image_base64: str,
    quality: int = 75,
) -> str:
    """压缩图片以减小文件体积。

    Args:
        image_base64: 图片的 base64 编码数据
        quality: 压缩质量 1-100，默认 75

    Returns:
        JSON with output_base64 (compressed image data),
        quality, original_size, converted_size
    """
    quality = max(1, min(100, quality))
    try:
        img = _decode_image(image_base64)
        original_size = len(base64.b64decode(image_base64))
        original_format = (img.format or "jpeg").lower()

        if img.mode in ("RGBA", "P", "LA"):
            img = img.convert("RGB")
            pillow_fmt = "JPEG"
        else:
            pillow_fmt = FORMAT_MAP.get(original_format, "JPEG")

        output_base64, compressed_size = _encode_image(
            img, pillow_fmt, quality=quality, optimize=True
        )

        ext = ".jpeg" if pillow_fmt == "JPEG" else f".{original_format}"
        return json.dumps(_maybe_save_output({
            "output_base64": output_base64,
            "quality": quality,
            "original_size": original_size,
            "converted_size": compressed_size,
        }, ext))
    except Exception as e:
        return json.dumps({"error": str(e)})


@mcp.tool()
def rotate_image(
    image_base64: str,
    angle: float,
    expand: bool = True,
) -> str:
    """旋转图片。

    Args:
        image_base64: 图片的 base64 编码数据
        angle: 旋转角度（度），正数为逆时针
        expand: 是否自动扩展画布以容纳旋转后的图片，默认 true

    Returns:
        JSON with output_base64 (rotated image data),
        angle, original_size, converted_size
    """
    try:
        img = _decode_image(image_base64)
        original_size = len(base64.b64decode(image_base64))
        original_format = (img.format or "png").lower()

        rotated = img.rotate(angle, expand=expand, resample=Image.Resampling.BICUBIC)

        pillow_fmt = FORMAT_MAP.get(original_format, "PNG")
        save_kwargs: dict[str, Any] = {}
        if pillow_fmt == "JPEG" and rotated.mode in ("RGBA", "P", "LA"):
            rotated = rotated.convert("RGB")
        if pillow_fmt == "JPEG":
            save_kwargs["quality"] = 95

        output_base64, new_size = _encode_image(rotated, pillow_fmt, **save_kwargs)

        return json.dumps(_maybe_save_output({
            "output_base64": output_base64,
            "angle": angle,
            "original_size": original_size,
            "converted_size": new_size,
        }, f".{original_format}"))
    except Exception as e:
        return json.dumps({"error": str(e)})


if __name__ == "__main__":
    mcp.run(transport="stdio")
