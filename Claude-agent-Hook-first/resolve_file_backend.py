#!/usr/bin/env python3.11
"""Backend-side file_id resolver demo.

This represents application backend/UI logic, not an LLM tool. It resolves a
file ID to download metadata without exposing file contents to the model.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent
ROOT = PROJECT_DIR.parent
OUTPUT_DIR = ROOT / "outputs" / PROJECT_DIR.name

sys.path.insert(0, str(PROJECT_DIR))

from file_store import LocalFileStore  # noqa: E402


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: python3.11 Claude-agent-Hook-first/resolve_file_backend.py <file_id>", file=sys.stderr)
        return 2
    stored = LocalFileStore(OUTPUT_DIR).resolve(sys.argv[1])
    print(json.dumps({
        "file_id": stored.file_id,
        "filename": stored.filename,
        "mime_type": stored.mime_type,
        "size": stored.size,
        "download_url": stored.download_url,
        "local_path": stored.path,
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
