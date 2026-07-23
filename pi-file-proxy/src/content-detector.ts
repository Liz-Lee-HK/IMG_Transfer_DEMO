import { extname } from "node:path";
import { homedir } from "node:os";
import { isAbsolute, resolve } from "node:path";

export const FILE_REF_PATTERN = /^@file:[A-Za-z0-9._-]+$/;
const BASE64_PATTERN = /^[A-Za-z0-9+/]+={0,2}$/;

export interface DecodedPayload {
  bytes: Buffer;
  mimeType: string;
  extension: string;
}

export interface LocalPathCandidate {
  start: number;
  end: number;
  value: string;
}

export function isFileRef(value: unknown): boolean {
  return typeof value === "string" && FILE_REF_PATTERN.test(value.trim());
}

export function tryParseJson(value: string): unknown | undefined {
  const trimmed = value.trim();
  if (!(trimmed.startsWith("{") || trimmed.startsWith("["))) return undefined;
  try {
    return JSON.parse(trimmed) as unknown;
  } catch {
    return undefined;
  }
}

export function inferMimeType(bytes: Buffer, name = ""): string {
  if (bytes.subarray(0, 8).equals(Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]))) return "image/png";
  if (bytes[0] === 0xff && bytes[1] === 0xd8 && bytes[2] === 0xff) return "image/jpeg";
  if (bytes.subarray(0, 6).toString("ascii").match(/^GIF8[79]a$/)) return "image/gif";
  if (bytes.subarray(0, 4).toString("ascii") === "RIFF" && bytes.subarray(8, 12).toString("ascii") === "WEBP") {
    return "image/webp";
  }
  if (bytes.subarray(0, 2).toString("ascii") === "BM") return "image/bmp";
  if (bytes.subarray(0, 5).toString("ascii") === "%PDF-") return "application/pdf";
  if (bytes[0] === 0x50 && bytes[1] === 0x4b) return "application/zip";

  const extension = extname(name).toLowerCase();
  const byExtension: Record<string, string> = {
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".json": "application/json",
    ".csv": "text/csv",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".pdf": "application/pdf",
  };
  if (byExtension[extension]) return byExtension[extension];
  return isProbablyText(bytes) ? "text/plain" : "application/octet-stream";
}

export function extensionForMime(mimeType: string): string {
  const extensions: Record<string, string> = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/gif": ".gif",
    "image/webp": ".webp",
    "image/bmp": ".bmp",
    "image/svg+xml": ".svg",
    "application/pdf": ".pdf",
    "application/json": ".json",
    "application/zip": ".zip",
    "text/plain": ".txt",
    "text/markdown": ".md",
    "text/csv": ".csv",
  };
  return extensions[mimeType] ?? ".bin";
}

export function isProbablyText(bytes: Buffer): boolean {
  if (bytes.includes(0)) return false;
  const decoded = bytes.toString("utf8");
  return !decoded.includes("\uFFFD");
}

export function decodeDataUri(value: string): DecodedPayload | undefined {
  const match = /^data:([^;,]+)?(;base64)?,([\s\S]*)$/i.exec(value.trim());
  if (!match) return undefined;
  const mimeType = match[1] || "application/octet-stream";
  const encoded = match[3] ?? "";
  try {
    const bytes = match[2]
      ? Buffer.from(encoded.replace(/\s/g, ""), "base64")
      : Buffer.from(decodeURIComponent(encoded), "utf8");
    return { bytes, mimeType, extension: extensionForMime(mimeType) };
  } catch {
    return undefined;
  }
}

export function decodeBase64(
  value: string,
  minChars = 1024,
  minBytes = 512,
): DecodedPayload | undefined {
  const compact = value.replace(/\s/g, "");
  if (compact.length < minChars || compact.length % 4 !== 0 || !BASE64_PATTERN.test(compact)) return undefined;
  try {
    const bytes = Buffer.from(compact, "base64");
    if (bytes.length < minBytes) return undefined;
    const canonical = compact.replace(/=+$/, "");
    if (bytes.toString("base64").replace(/=+$/, "") !== canonical) return undefined;
    const mimeType = inferMimeType(bytes);
    return { bytes, mimeType, extension: extensionForMime(mimeType) };
  } catch {
    return undefined;
  }
}

export function decodeFilePayload(
  value: string,
  minChars = 1024,
  minBytes = 512,
): DecodedPayload | undefined {
  return decodeDataUri(value) ?? decodeBase64(value, minChars, minBytes);
}

export function containsLargePayload(
  value: unknown,
  minChars = 1024,
  minBytes = 512,
  seen = new WeakSet<object>(),
): boolean {
  if (typeof value === "string") {
    if (decodeFilePayload(value, minChars, minBytes)) return true;
    const parsed = tryParseJson(value);
    return parsed === undefined ? false : containsLargePayload(parsed, minChars, minBytes, seen);
  }
  if (!value || typeof value !== "object") return false;
  if (seen.has(value)) return false;
  seen.add(value);
  return Object.values(value).some((item) => containsLargePayload(item, minChars, minBytes, seen));
}

function looksLikeLocalPath(value: string): boolean {
  return value.startsWith("/")
    || value.startsWith("./")
    || value.startsWith("../")
    || value.startsWith("~/")
    || value.includes("/")
    || /^[\p{L}\p{N}_-]+\.[A-Za-z0-9]{1,12}$/u.test(value);
}

function trimPathPunctuation(value: string): string {
  return value.replace(/[,.;:!?，。；：！？)\]}]+$/u, "");
}

export function findLocalPathCandidates(text: string): LocalPathCandidate[] {
  const matches: LocalPathCandidate[] = [];
  const occupied = (start: number, end: number): boolean =>
    matches.some((item) => start < item.end && end > item.start);

  for (const match of text.matchAll(/(["'])([^"'\n]+)\1/g)) {
    const value = match[2];
    if (!value || !looksLikeLocalPath(value) || match.index === undefined) continue;
    const start = match.index + 1;
    matches.push({ start, end: start + value.length, value });
  }

  for (const match of text.matchAll(
    /(^|[\s(])((?:~\/|\.{1,2}\/|\/|(?:[\p{L}\p{N}_.-]+\/)+|(?=[\p{L}\p{N}_-]+\.[A-Za-z0-9]{1,12}(?:[\s,.;:!?，。；：！？)\]}]|$)))[^\s"'`<>|]+)/gmu,
  )) {
    const raw = match[2];
    if (!raw || match.index === undefined) continue;
    const value = trimPathPunctuation(raw);
    const start = match.index + (match[1]?.length ?? 0);
    const end = start + value.length;
    if (value && !occupied(start, end)) matches.push({ start, end, value });
  }
  return matches.sort((left, right) => left.start - right.start);
}

export function resolveLocalPath(cwd: string, value: string): string {
  if (value.startsWith("~/")) return resolve(homedir(), value.slice(2));
  return isAbsolute(value) ? value : resolve(cwd, value);
}
