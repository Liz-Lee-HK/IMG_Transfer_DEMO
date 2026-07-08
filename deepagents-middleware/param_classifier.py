"""
参数分类器 — LLM 优先根据 tool schema 标注文件参数 → 磁盘缓存，本地规则兜底。

批量标注失败重试 3 次 → 逐个回退（边成功边落盘）。
无文件参数的工具不缓存，运行时按缺少标注自动直通。
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# ── 状态 ──

_PARAM_CACHE: dict[str, dict] = {}
_llm_client: Any = None
_llm_model: str = ""
_CACHE_FILE: Path | None = None
_SCHEMA_CACHE: dict[str, dict] = {}

_NO_FILE_PARAMS = {"file_inputs": [], "file_outputs": [], "path_aliases": {}}
_CLASSIFIER_VERSION = "file-proxy-v4-llm-first"
_FILE_PARAM_MARKERS = ("base64", "b64", "binary", "blob", "bytes", "byte", "encoded")
_FILE_DOMAIN_MARKERS = (
    "file", "image", "pdf", "document", "attachment", "audio", "video",
    "spreadsheet", "presentation", "archive",
)
_FILE_CONTENT_PHRASES = (
    "file content", "file contents", "contents of file", "raw file",
    "image data", "pdf data", "document data", "attachment data",
    "audio data", "video data", "file data", "encoded data", "data uri",
    "data url",
)

_BATCH_PROMPT = """You are classifying MCP tool schemas for a file-proxy agent.

Goal: identify parameters/return fields that carry actual file contents, so the agent can expose local file paths to the LLM while converting paths <-> file contents outside the LLM.

Classify:
- "file_inputs": input parameter names that contain file bytes/content/data, including base64, binary, blob, bytes, encoded data, data URLs, file_content, image data, PDF data, audio/video data, document contents, or arrays of those.
- "file_outputs": JSON response field names that contain generated file bytes/content/data, including output_base64, image_bytes, file_content, pdf_data, etc. Infer these from the Returns section and field names.
- "path_aliases": optional user-facing path parameter names mapped to original file input parameter names. Use names like image_path, pdf_path, text_path, file_path, or *_path_list for arrays.

Do NOT classify ordinary metadata/configuration as file contents: format, mime type, quality, width, height, angle, count, size, locale, operation, file_count, original_size, estimated_size, hashes, IDs, names, URLs that point to remote resources, or normal text prompts.

Return strict JSON keyed by tool name. Include ONLY tools with at least one file_input or file_output.
Each included value must have exactly:
{"file_inputs": [...], "file_outputs": [...], "path_aliases": {"path_param": "original_param"}}
No explanation."""


# ── 公开 API ──

def set_llm_client(client: Any, model: str = "") -> None:
    global _llm_client, _llm_model
    _llm_client = client
    _llm_model = model


def set_cache_file(path: str | Path) -> None:
    global _CACHE_FILE
    _CACHE_FILE = Path(path)


def get_param_cache() -> dict[str, dict]:
    return dict(_PARAM_CACHE)


# ── Schema 工具函数 ──

def _slim_props(tool_schema: dict) -> dict:
    props = tool_schema.get("inputSchema", {}).get("properties", {})
    return {n: {k: v for k, v in p.items() if k in ("type", "description", "enum", "items")}
            for n, p in props.items()}


def _schema_hash(tool_schema: dict) -> str:
    slim = {
        "classifier_version": _CLASSIFIER_VERSION,
        "name": tool_schema.get("name", ""),
        "description": tool_schema.get("description", ""),
        "properties": _slim_props(tool_schema),
        "required": tool_schema.get("inputSchema", {}).get("required", []),
    }
    return hashlib.sha256(
        json.dumps(slim, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()[:16]


def _build_aliases(file_inputs: list[str], existing: set[str]) -> dict[str, str]:
    """生成冲突检测过的路径别名。"""
    aliases = {}
    for name in file_inputs:
        alias = name
        for marker in ("base64", "b64", "encoded", "binary", "blob"):
            if marker in alias.lower():
                alias = re.sub(marker, "path", alias, flags=re.IGNORECASE).lower()
                break
        else:
            alias = f"{name}_path"
        while alias in existing or alias in aliases.values():
            alias = f"{alias}_file"
        aliases[alias] = name
    return aliases


def _gen_annotation(tool_schema: dict, llm_result: dict) -> dict:
    """组合 LLM 返回 + 自动别名 → 最终标注对象。"""
    existing = set(tool_schema.get("inputSchema", {}).get("properties", {}).keys())
    file_inputs = [
        name for name in llm_result.get("file_inputs", [])
        if isinstance(name, str) and name in existing
    ]
    file_outputs = [
        name for name in llm_result.get("file_outputs", [])
        if isinstance(name, str)
    ]
    raw_aliases = llm_result.get("path_aliases", {})
    path_aliases = {
        alias: orig
        for alias, orig in raw_aliases.items()
        if isinstance(alias, str) and isinstance(orig, str) and orig in file_inputs
    } if isinstance(raw_aliases, dict) else {}
    if not path_aliases and file_inputs:
        path_aliases = _build_aliases(file_inputs, existing)
    return {"file_inputs": file_inputs, "file_outputs": file_outputs, "path_aliases": path_aliases}


def _is_valid_llm_batch(result: dict) -> bool:
    if not isinstance(result, dict):
        return False
    for value in result.values():
        if not isinstance(value, dict):
            return False
        if not isinstance(value.get("file_inputs", []), list):
            return False
        if not isinstance(value.get("file_outputs", []), list):
            return False
        aliases = value.get("path_aliases", {})
        if aliases is not None and not isinstance(aliases, dict):
            return False
    return True


def _prop_haystack(name: str, prop: dict) -> str:
    items = prop.get("items") if isinstance(prop.get("items"), dict) else {}
    return " ".join(
        str(part)
        for part in (
            name,
            prop.get("title", ""),
            prop.get("description", ""),
            items.get("title", ""),
            items.get("description", ""),
        )
    ).lower()


def _mentions_file_content(haystack: str) -> bool:
    if any(marker in haystack for marker in _FILE_PARAM_MARKERS):
        return True
    if any(phrase in haystack for phrase in _FILE_CONTENT_PHRASES):
        return True
    return (
        any(domain in haystack for domain in _FILE_DOMAIN_MARKERS)
        and any(word in haystack for word in ("content", "contents", "data", "payload", "body"))
    )


def _looks_file_param(name: str, prop: dict) -> bool:
    haystack = _prop_haystack(name, prop)
    if not _mentions_file_content(haystack):
        return False
    param_type = prop.get("type")
    if param_type in ("string", "array"):
        return True
    return param_type is None


def _detect_return_file_outputs(description: str, input_names: set[str]) -> list[str]:
    returns = description.split("Returns:", 1)[1] if "Returns:" in description else description
    candidates = re.findall(r"\b[A-Za-z_][A-Za-z0-9_]*(?:base64|b64|binary|blob|bytes?|encoded|content|data)[A-Za-z0-9_]*\b", returns, re.I)
    outputs: list[str] = []
    for name in candidates:
        if name in input_names or name in outputs:
            continue
        if not _mentions_file_content(name.lower()):
            continue
        outputs.append(name)
    return outputs


def _heuristic_annotation(tool_schema: dict) -> dict:
    """本地确定性标注，避免把分类本身交给 LLM 且避免旧缓存误判。"""
    input_schema = tool_schema.get("inputSchema", {})
    props = input_schema.get("properties", {})
    file_inputs = [name for name, prop in props.items() if _looks_file_param(name, prop)]
    file_outputs = _detect_return_file_outputs(
        tool_schema.get("description", ""),
        set(props.keys()),
    )
    return _gen_annotation(
        tool_schema,
        {"file_inputs": file_inputs, "file_outputs": file_outputs},
    )


# ── 磁盘缓存 ──

def _load_cache(tools: dict[str, dict]) -> dict[str, dict]:
    if not _CACHE_FILE or not _CACHE_FILE.exists():
        return dict(tools)
    try:
        disk = json.loads(_CACHE_FILE.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, KeyError):
        return dict(tools)
    hashes = disk.get("hashes", {})
    annotations = disk.get("annotations", {})
    still_need = {}
    for name, schema in tools.items():
        if hashes.get(name) == _schema_hash(schema) and name in annotations:
            _PARAM_CACHE[name] = annotations[name]
            print(f"  ✓ {name}: 从缓存加载")
        else:
            still_need[name] = schema
    return still_need


def _save_cache() -> None:
    if not _CACHE_FILE:
        return
    disk = {
        "hashes": {n: _schema_hash(s) for n, s in _SCHEMA_CACHE.items()},
        "annotations": dict(_PARAM_CACHE),
    }
    _CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
    _CACHE_FILE.write_text(json.dumps(disk, ensure_ascii=False, indent=2), encoding="utf-8")


# ── LLM 调用 ──

async def _call_llm(user_msg: str, max_tokens: int = 300) -> str:
    r = await _llm_client.chat.completions.create(
        model=_llm_model,
        messages=[
            {"role": "system", "content": _BATCH_PROMPT},
            {"role": "user", "content": user_msg},
        ],
        temperature=0.0,
        max_tokens=max_tokens,
    )
    return r.choices[0].message.content.strip()


def _parse_json(raw: str) -> dict | None:
    """从 LLM 返回文本提取 JSON。空字符串视为合法空对象。失败返回 None。"""
    if raw.strip() == "":
        return {}
    m = re.search(r"\{.*\}", raw, re.DOTALL)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return None


# ── 主流程 ──

async def classify_all_tools(tools: dict[str, dict]) -> dict[str, dict]:
    global _SCHEMA_CACHE
    _SCHEMA_CACHE = dict(tools)

    still_need = _load_cache(tools)
    if not still_need:
        print(f"  ✓ 全部 {len(tools)} 个工具从缓存加载")
        return dict(_PARAM_CACHE)

    if _llm_client is None:
        logger.warning("未配置 LLM 客户端, 使用本地规则兜底标注")
        for name, schema in still_need.items():
            _PARAM_CACHE[name] = _heuristic_annotation(schema)
        _save_cache()
        return dict(_PARAM_CACHE)

    print(f"  批量 LLM 标注 {len(still_need)} 个工具: {', '.join(still_need.keys())}")

    # ① 批量 LLM 标注（只发送 tool schema/description，不发送任何文件内容）
    batch = {n: {"description": s.get("description", ""), "properties": _slim_props(s)}
             for n, s in still_need.items()}
    user_msg = json.dumps(batch, ensure_ascii=False)

    for attempt in range(3):
        try:
            result = _parse_json(await _call_llm(user_msg, max_tokens=2500))
        except Exception as exc:
            logger.warning("批量标注第 %d 次调用失败: %s", attempt + 1, exc)
            continue
        if result is None:
            logger.warning("批量标注第 %d 次无效", attempt + 1)
            continue

        if not _is_valid_llm_batch(result):
            logger.warning("批量标注第 %d 次格式不完整", attempt + 1)
            continue

        for name in still_need:
            _PARAM_CACHE[name] = (
                _gen_annotation(still_need[name], result[name])
                if name in result
                else dict(_NO_FILE_PARAMS)
            )
        _save_cache()
        return dict(_PARAM_CACHE)

    # ② 批量全失败 → 逐个 LLM 标注
    failed = list(still_need.keys())
    logger.warning("批量 3 次均失败, 逐个标注 %d 个工具: %s", len(failed), failed)

    for name in failed:
        schema = still_need[name]
        single_msg = json.dumps({
            "tool": name, "description": schema.get("description", ""),
            "properties": _slim_props(schema),
        }, ensure_ascii=False)

        for attempt in range(3):
            try:
                result = _parse_json(await _call_llm(single_msg, max_tokens=800))
            except Exception as exc:
                logger.warning("%s 第 %d 次调用失败: %s", name, attempt + 1, exc)
                continue
            if result is None:
                logger.warning("%s 第 %d 次无效", name, attempt + 1)
                continue

            if name in result and isinstance(result[name], dict):
                result = result[name]

            if _is_valid_llm_batch({name: result}):
                _PARAM_CACHE[name] = _gen_annotation(schema, result)
                _save_cache()
                break
            logger.warning("%s 第 %d 次格式不完整", name, attempt + 1)
        else:
            logger.warning("%s: 3 次均失败, 使用本地规则兜底", name)
            _PARAM_CACHE[name] = _heuristic_annotation(schema)

    _save_cache()
    return dict(_PARAM_CACHE)
