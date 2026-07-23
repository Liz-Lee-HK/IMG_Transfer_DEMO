#!/usr/bin/env python3
"""Compare raw base64 context size with the model-visible reference contract."""

from __future__ import annotations

import argparse
import base64
import json
from pathlib import Path

from file_proxy import FileProxyConfig, FileProxyRuntime


def estimated_tokens(text: str) -> int:
    # A deliberately labeled approximation; exact counts depend on the model tokenizer.
    return (len(text) + 3) // 4


def main(path: Path) -> None:
    data = path.read_bytes()
    raw_argument = json.dumps(
        {"image_base64": base64.b64encode(data).decode("ascii")},
        separators=(",", ":"),
    )
    runtime = FileProxyRuntime(
        FileProxyConfig(
            storage_dir=Path(__file__).resolve().parents[1] / "outputs",
            allowed_input_roots=(path.parent,),
        ),
        session_id="benchmark",
    )
    descriptor = runtime.register_path(path)
    safe_argument = json.dumps(
        {"image_base64": descriptor["ref"]}, separators=(",", ":")
    )
    safe_result = json.dumps(
        {"output_base64": {"file": descriptor}}, separators=(",", ":")
    )
    print(f"file bytes:                 {len(data):>12,}")
    print(f"raw base64 argument chars:  {len(raw_argument):>12,}")
    print(f"safe reference chars:       {len(safe_argument):>12,}")
    print(f"safe descriptor chars:      {len(safe_result):>12,}")
    print(f"raw approx tokens:          {estimated_tokens(raw_argument):>12,}")
    print(f"safe approx tokens:         {estimated_tokens(safe_argument):>12,}")
    reduction = 1 - len(safe_argument) / len(raw_argument)
    print(f"argument character saving:  {reduction:>11.2%}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("file", type=Path)
    main(parser.parse_args().file.expanduser().resolve(strict=True))
