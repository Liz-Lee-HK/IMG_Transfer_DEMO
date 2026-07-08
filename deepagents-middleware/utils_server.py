#!/usr/bin/env python3
"""纯计算工具 MCP 服务 — 无文件参数，验证系统不会误判。"""

from __future__ import annotations

import json
from typing import Any

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("utils")

_SIZES = [
    (320, 240), (640, 480), (800, 600), (1024, 768),
    (1280, 720), (1920, 1080), (3840, 2160),
]
_AVG_PROCESS_MS = {"format_convert": 120, "resize": 80, "compress": 50}


@mcp.tool()
def estimate_output_size(original_size: int, target_format: str, quality: int) -> str:
    """根据原文件大小、目标格式和压缩质量预估输出文件大小。

    Returns:
        JSON with estimated_size, compression_ratio
    """
    fmt_ratios = {"jpeg": 0.3, "webp": 0.25, "png": 0.9, "gif": 1.2, "bmp": 1.0}
    ratio = fmt_ratios.get(target_format.lower(), 0.5)
    ratio *= quality / 75.0
    estimated = max(1024, int(original_size * ratio))
    return json.dumps({"estimated_size": estimated, "compression_ratio": round(ratio, 2)})


@mcp.tool()
def batch_cost_calculator(
    file_count: int, operation: str, avg_file_size_mb: float
) -> str:
    """根据文件数量、操作类型和平均文件大小预估批处理耗时和成本。

    Returns:
        JSON with estimated_time_ms, estimated_cost_usd
    """
    total_mb = file_count * avg_file_size_mb
    ms_per_mb = _AVG_PROCESS_MS.get(operation, 100)
    estimated_time_ms = int(total_mb * ms_per_mb)
    cost_per_gb = 0.02
    estimated_cost = round(total_mb / 1024 * cost_per_gb, 4)
    return json.dumps({
        "file_count": file_count,
        "total_mb": total_mb,
        "estimated_time_ms": estimated_time_ms,
        "estimated_cost_usd": estimated_cost,
    })


@mcp.tool()
def validate_params(
    target_format: str, quality: int, width: int, height: int
) -> str:
    """校验图片处理参数是否合法。

    Returns:
        JSON with valid (bool), errors, warnings
    """
    errors = []
    warnings = []
    if target_format not in ("png", "jpeg", "webp", "bmp", "gif"):
        errors.append(f"不支持的目标格式: {target_format}")
    if not 1 <= quality <= 100:
        errors.append("quality 需在 1-100 之间")
    if width < 1 or height < 1:
        errors.append("width/height 必须为正整数")
    if width * height > 100_000_000:
        warnings.append("分辨率超过 100M 像素，处理可能较慢")
    return json.dumps({
        "valid": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
    })


if __name__ == "__main__":
    mcp.run(transport="stdio")
