"""Token-safe local file transport for OpenAI Agents SDK MCP tools."""

from .bootstrap import protect_agent
from .config import FileProxyConfig
from .errors import (
    CrossSessionReference,
    FileExternalizationError,
    FileLimitExceeded,
    FileProxyError,
    HostedMCPNotSupported,
    UnknownFileReference,
    UnsafeInlinePayload,
)
from .mcp_server_proxy import FileProxyMCPServer
from .input_transform import ArgumentTransformer
from .runtime import FileProxyRuntime
from .types import PublicFileDescriptor

__all__ = [
    "CrossSessionReference",
    "ArgumentTransformer",
    "FileExternalizationError",
    "FileLimitExceeded",
    "FileProxyConfig",
    "FileProxyError",
    "FileProxyMCPServer",
    "FileProxyRuntime",
    "HostedMCPNotSupported",
    "PublicFileDescriptor",
    "UnknownFileReference",
    "UnsafeInlinePayload",
    "protect_agent",
]
