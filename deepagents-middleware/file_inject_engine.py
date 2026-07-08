"""通用文件注入与提取引擎。"""

from __future__ import annotations

import base64
import binascii
import mimetypes
import re
from pathlib import Path
from typing import Any
from uuid import uuid4

OUTPUT_DIR = Path("/tmp/mcp_output")
FILE_HANDLES: dict[str, Path] = {}


_FILE_CONTENT_KEY = re.compile(
    r"(base64|bytes|binary|blob|content|data|file|image|pdf|text)",
    re.I,
)
_SAFE_NON_FILE_KEY = re.compile(
    r"(format|mime|type|lang|language|quality|width|height|angle|expand|ratio|name|id)",
    re.I,
)


# ── 文件 handle 注册与 prompt 上下文 ──

def register_file_handle(handle: str, path: str | Path) -> None:
    """Register a short @file handle that the LLM may use in tool calls."""
    if not handle.startswith("@file:"):
        handle = f"@file:{handle}"
    file_path = Path(path).expanduser().resolve()
    if not file_path.exists():
        raise FileNotFoundError(f"文件不存在: {file_path}")
    if not file_path.is_file():
        raise ValueError(f"不是文件: {file_path}")
    FILE_HANDLES[handle] = file_path


def clear_file_handles() -> None:
    FILE_HANDLES.clear()


def file_handle_context() -> str:
    """Return model-visible file metadata without exposing file content."""
    if not FILE_HANDLES:
        return ""
    lines = [
        "本轮可用文件如下。不要把文件内容、base64、bytes 或全文放进工具调用；",
        "如果 MCP 工具参数要求 base64、bytes、binary、blob、file content、image data、pdf data、text_base64 等文件内容，",
        "请直接把对应的 @file:... 引用或本地文件路径作为该参数值传入，系统会在工具执行前自动转换。",
        "",
        "可用文件：",
    ]
    for handle, path in FILE_HANDLES.items():
        mime_type, _ = mimetypes.guess_type(str(path))
        lines.append(f"- {handle}: {path.name}, {mime_type or 'application/octet-stream'}, {path.stat().st_size} bytes")
    return "\n".join(lines)


def _encode_file(path: Path) -> str:
    return base64.b64encode(path.read_bytes()).decode()


def _looks_like_path(value: str) -> bool:
    if not value or len(value) > 512:
        return False
    if value.startswith(("http://", "https://", "data:")):
        return False
    try:
        return Path(value).expanduser().exists()
    except OSError:
        return False


def _should_convert_path(key: str | None, value: str) -> bool:
    if value in FILE_HANDLES:
        return True
    if not _looks_like_path(value):
        return False
    if key is None:
        return True
    return bool(_FILE_CONTENT_KEY.search(key) and not _SAFE_NON_FILE_KEY.search(key))


def inject_runtime_file_refs(value: Any, *, key: str | None = None) -> Any:
    """Recursively replace @file handles or file paths with base64 content.

    This is the runtime version of file injection. It does not need a precomputed
    parameter annotation cache: the main LLM can pass @file handles into the raw
    MCP schema, and the middleware replaces them immediately before execution.
    """
    if isinstance(value, dict):
        return {
            item_key: inject_runtime_file_refs(item, key=str(item_key))
            for item_key, item in value.items()
        }
    if isinstance(value, list):
        return [inject_runtime_file_refs(item, key=key) for item in value]
    if not isinstance(value, str):
        return value
    if value.startswith("@file:") and value not in FILE_HANDLES:
        raise FileNotFoundError(f"{key or 'file'}: 未注册的文件引用: {value}")
    if not _should_convert_path(key, value):
        return value

    path = FILE_HANDLES.get(value) or Path(value).expanduser()
    if not path.is_absolute():
        path = path.resolve()
    if not path.exists():
        raise FileNotFoundError(f"{key or 'file'}: 文件不存在: {path}")
    if not path.is_file():
        raise ValueError(f"{key or 'file'}: 不是文件: {path}")
    return _encode_file(path)


def contains_large_base64(value: Any) -> bool:
    """Detect whether a model-generated tool call already contains file content."""
    if isinstance(value, dict):
        return any(contains_large_base64(item) for item in value.values())
    if isinstance(value, list):
        return any(contains_large_base64(item) for item in value)
    return isinstance(value, str) and _looks_like_base64_blob(value)


# ── 注入（输入侧 — 按 file_inputs 标注）──

def inject_by_annotation(arguments: dict[str, Any], file_inputs: list[str]) -> dict[str, Any]:
    for name in file_inputs:
        if name not in arguments:
            continue
        val = arguments[name]
        # 单文件
        if isinstance(val, str):
            path = Path(val)
            if not path.exists():
                raise FileNotFoundError(f"{name}: 文件不存在: {path}")
            if not path.is_file():
                raise ValueError(f"{name}: 不是文件: {path}")
            arguments[name] = base64.b64encode(path.read_bytes()).decode()
        # 数组文件（如 pdf_base64_list）
        elif isinstance(val, list) and all(isinstance(v, str) for v in val):
            encoded = []
            for v in val:
                path = Path(v)
                if not path.exists():
                    raise FileNotFoundError(f"{name}: 文件不存在: {path}")
                if not path.is_file():
                    raise ValueError(f"{name}: 不是文件: {path}")
                encoded.append(base64.b64encode(path.read_bytes()).decode())
            arguments[name] = encoded
    return arguments


# ── 提取（输出侧 — 按 file_outputs 标注）──

def _extension_from_bytes(data: bytes) -> str:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if data[:2] == b"\xff\xd8":
        return ".jpeg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif"
    if data[:4] == b"RIFF" and len(data) > 12 and data[8:12] == b"WEBP":
        return ".webp"
    if data[:2] == b"BM":
        return ".bmp"
    if data[:4] == b"%PDF":
        return ".pdf"
    if data[:4] == b"PK\x03\x04":
        return ".zip"
    # 非二进制魔数 → 尝试 UTF-8 解码 → 包含可读字符 → 判定为文本
    try:
        text = data[:1024].decode("utf-8")
        printable = sum(1 for c in text if c.isprintable() or c in "\n\r\t ")
        if printable > len(text) * 0.8:  # 80% 以上可读 = 文本
            return ".txt"
    except UnicodeDecodeError:
        pass
    return ".bin"


def extract_by_annotation(
    result: dict[str, Any], file_outputs: list[str], *, output_dir: Path | None = None
) -> dict[str, Any]:
    """按 file_outputs 标注精确提取，不依赖值判断。"""
    if not file_outputs:
        return result
    out_root = output_dir or OUTPUT_DIR
    for name in file_outputs:
        if name not in result:
            continue
        val = result[name]
        if not isinstance(val, str):
            continue
        try:
            decoded = base64.b64decode(val)
        except Exception:
            continue
        ext = _extension_from_bytes(decoded)
        out = out_root / f"{name}_{uuid4().hex[:8]}{ext}"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(decoded)
        result[name] = str(out)
    return result


def _looks_like_base64_blob(value: str) -> bool:
    compact = re.sub(r"\s+", "", value)
    if len(compact) < 256 or len(compact) % 4:
        return False
    if not re.fullmatch(r"[A-Za-z0-9+/]+={0,2}", compact):
        return False
    try:
        decoded = base64.b64decode(compact, validate=True)
    except binascii.Error:
        return False
    return len(decoded) >= 128


def extract_unannotated_base64(
    result: Any, *, output_dir: Path | None = None, prefix: str = "output_base64"
) -> Any:
    """兜底提取遗漏标注的 base64 大字段，防止工具结果把文件内容交给 LLM。"""
    out_root = output_dir or OUTPUT_DIR

    if isinstance(result, dict):
        return {
            key: extract_unannotated_base64(value, output_dir=out_root, prefix=key)
            for key, value in result.items()
        }
    if isinstance(result, list):
        return [
            extract_unannotated_base64(value, output_dir=out_root, prefix=prefix)
            for value in result
        ]
    if not isinstance(result, str) or not _looks_like_base64_blob(result):
        return result

    decoded = base64.b64decode(re.sub(r"\s+", "", result), validate=True)
    ext = _extension_from_bytes(decoded)
    safe_prefix = re.sub(r"[^A-Za-z0-9_.-]+", "_", prefix) or "output_base64"
    out = out_root / f"{safe_prefix}_{uuid4().hex[:8]}{ext}"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(decoded)
    return str(out)
