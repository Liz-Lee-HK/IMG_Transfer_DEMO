import type { ImageContent, TextContent } from "@earendil-works/pi-ai";

export type FileSource = "local-path" | "attachment" | "tool-output" | "restored";
export type FileEncoding = "base64" | "data-uri" | "utf8" | "local-path";

export interface FileRecord {
  ref: string;
  path: string;
  name: string;
  mimeType: string;
  size: number;
  sha256: string;
  source: FileSource;
  createdAt: string;
}

export interface PublicFileDescriptor {
  ref: string;
  name: string;
  mime_type: string;
  size: number;
  sha256: string;
}

export interface FileProxyConfig {
  storageDir: string;
  registryPath: string;
  maxFileBytes: number;
  minBase64Chars: number;
  minDecodedBytes: number;
  minTextFileChars: number;
  promptMaxFiles: number;
  defaultEncoding: FileEncoding;
  scanProviderPayload: boolean;
  autoRegisterFiles: string[];
  auditMaxEntries: number;
}

export interface AuditEntry {
  timestamp: string;
  phase: "input" | "output" | "context" | "provider" | "attachment" | "registry";
  action: string;
  toolName?: string;
  toolCallId?: string;
  refs?: string[];
  redactions?: number;
  error?: string;
}

export interface TransformContext {
  toolName: string;
  toolCallId?: string;
}

export interface InputTransformResult {
  input: Record<string, unknown>;
  refs: string[];
}

export interface OutputTransformRequest {
  toolName: string;
  toolCallId: string;
  cwd?: string;
  content: Array<TextContent | ImageContent>;
  details: unknown;
  hadFileInput: boolean;
}

export interface OutputTransformResult {
  content: Array<TextContent | ImageContent>;
  details: unknown;
  outputRefs: string[];
}

export interface GuardResult<T> {
  value: T;
  redactions: number;
}

export interface FileProxyEntryData {
  title: string;
  lines: string[];
}
