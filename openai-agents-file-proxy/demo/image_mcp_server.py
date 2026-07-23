#!/usr/bin/env python3
"""Unmodified-style third-party MCP: base64 in, base64 out."""

from __future__ import annotations

import base64
import io
import json

from mcp.server.fastmcp import FastMCP
from PIL import Image

mcp = FastMCP("example-image-tools")


@mcp.tool()
def convert_image(image_base64: str, target_format: str = "jpeg") -> str:
    """Convert an image. The legacy wire contract deliberately uses base64 text."""

    source = base64.b64decode(image_base64, validate=True)
    image = Image.open(io.BytesIO(source))
    target = target_format.lower()
    if target not in {"png", "jpeg", "webp"}:
        raise ValueError("target_format must be png, jpeg, or webp")
    if target == "jpeg" and image.mode not in {"RGB", "L"}:
        image = image.convert("RGB")
    buffer = io.BytesIO()
    image.save(buffer, format=target.upper())
    output = buffer.getvalue()
    return json.dumps(
        {
            "output_base64": base64.b64encode(output).decode("ascii"),
            "mime_type": f"image/{target}",
            "input_size": len(source),
            "output_size": len(output),
        }
    )


if __name__ == "__main__":
    mcp.run(transport="stdio")
