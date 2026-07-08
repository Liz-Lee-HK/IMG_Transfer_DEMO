#!/usr/bin/env python3
"""文本处理 MCP 服务 — 文件输入 × 文件输出。"""

from __future__ import annotations

import base64
import json

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("txtproc")


def _decode_text(text_base64: str) -> str:
    return base64.b64decode(text_base64).decode("utf-8")


def _encode_text(content: str) -> str:
    return base64.b64encode(content.encode("utf-8")).decode()


@mcp.tool()
def count_words(text_base64: str) -> str:
    """统计文本文件的字数、行数、字符数。

    Args:
        text_base64: 文本文件的 base64 编码数据

    Returns:
        JSON with words, lines, chars
    """
    text = _decode_text(text_base64)
    return json.dumps({
        "words": len(text.split()),
        "lines": text.count("\n") + 1,
        "chars": len(text),
    })


@mcp.tool()
def translate_text(text_base64: str, target_lang: str) -> str:
    """将文本内容翻译到目标语言（模拟翻译）。

    Args:
        text_base64: 文本文件的 base64 编码数据
        target_lang: 目标语言代码 (en, zh, ja, es, fr)

    Returns:
        JSON with output_base64 (translated text data), original_lang, target_lang
    """
    text = _decode_text(text_base64)
    # 模拟翻译：在原文前加语言标签
    lang_tags = {"en": "[English]", "zh": "[中文]", "ja": "[日本語]", "es": "[Español]", "fr": "[Français]"}
    tag = lang_tags.get(target_lang, f"[{target_lang}]")
    translated = f"{tag}\n{text}"
    return json.dumps({
        "output_base64": _encode_text(translated),
        "target_lang": target_lang,
        "original_chars": len(text),
        "translated_chars": len(translated),
    })


@mcp.tool()
def split_chapters(text_base64: str) -> str:
    """将长文本按章节分隔符拆分为多个片段。

    Args:
        text_base64: 文本文件的 base64 编码数据

    Returns:
        JSON with output_base64 (分割后的文本), chapter_count
    """
    text = _decode_text(text_base64)
    chapters = text.split("\n## ")
    if len(chapters) == 1:
        chapters = text.split("\n# ")
    if len(chapters) == 1:
        chapters = text.split("\n\n\n")
    result = f"共 {len(chapters)} 个章节\n\n" + "\n\n---\n\n".join(chapters)
    return json.dumps({
        "output_base64": _encode_text(result),
        "chapter_count": len(chapters),
    })


if __name__ == "__main__":
    mcp.run(transport="stdio")
