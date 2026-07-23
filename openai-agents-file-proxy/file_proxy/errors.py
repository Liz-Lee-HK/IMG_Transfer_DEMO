"""Safe, bounded errors for the file proxy."""

from __future__ import annotations


class FileProxyError(RuntimeError):
    """Base error whose message must never include file contents."""

    code = "file_proxy_error"

    def model_message(self) -> str:
        return f"[file-proxy:{self.code}] {self}"


class UnknownFileReference(FileProxyError):
    code = "unknown_reference"


class CrossSessionReference(FileProxyError):
    code = "cross_session_reference"


class FileLimitExceeded(FileProxyError):
    code = "file_limit_exceeded"


class UnsafeInlinePayload(FileProxyError):
    code = "unsafe_inline_payload"


class FileEncodingError(FileProxyError):
    code = "encoding_failed"


class FileExternalizationError(FileProxyError):
    code = "externalization_failed"


class HostedMCPNotSupported(FileProxyError):
    code = "hosted_mcp_not_supported"

