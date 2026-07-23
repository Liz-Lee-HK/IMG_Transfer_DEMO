"""Small, stable model instructions and session file catalog."""

from __future__ import annotations

import json

from .config import FileProxyConfig
from .file_registry import FileRegistry

FILE_PROXY_INSTRUCTIONS = """\
File handling is mediated by a local file proxy.
- Keep normal tool arguments unchanged.
- When a tool parameter needs file content, use a catalog `@file:...` reference.
- A catalog ref defaults to `?as=base64`. Replace that suffix with
  `?as=data-uri`, `?as=utf8`, or `?as=local-path` when the original tool
  description requires another representation.
- Never inline base64, data URIs, raw bytes, or local filesystem paths yourself.
- Tool results containing files are represented by compact file descriptors.
- Reuse a descriptor's `ref` when passing that file to another tool.
"""


def build_prompt_context(registry: FileRegistry, config: FileProxyConfig) -> str:
    records = registry.list()[-config.prompt_max_files :]
    if not records:
        return FILE_PROXY_INSTRUCTIONS
    catalog = [
        registry.descriptor(record).to_dict()
        for record in records
    ]
    rendered = (
        FILE_PROXY_INSTRUCTIONS
        + "\nCurrent session file catalog:\n"
        + json.dumps(catalog, ensure_ascii=False, separators=(",", ":"))
    )
    if len(rendered) <= config.prompt_max_chars:
        return rendered
    # Keep the invariant and the newest descriptors under the configured budget.
    kept: list[dict[str, object]] = []
    for descriptor in reversed(catalog):
        candidate = (
            FILE_PROXY_INSTRUCTIONS
            + "\nCurrent session file catalog:\n"
            + json.dumps(list(reversed([descriptor, *kept])), ensure_ascii=False)
        )
        if len(candidate) > config.prompt_max_chars:
            break
        kept.insert(0, descriptor)
    return (
        FILE_PROXY_INSTRUCTIONS
        + "\nCurrent session file catalog:\n"
        + json.dumps(kept, ensure_ascii=False, separators=(",", ":"))
    )
