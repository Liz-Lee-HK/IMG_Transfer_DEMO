import { readFile } from "node:fs/promises";
import { delimiter, isAbsolute, resolve } from "node:path";
import type { FileEncoding, FileProxyConfig } from "./types.js";

const DEFAULT_MAX_FILE_BYTES = 64 * 1024 * 1024;

function positiveNumber(value: unknown, fallback: number): number {
  const parsed = typeof value === "number" ? value : Number(value);
  return Number.isFinite(parsed) && parsed > 0 ? parsed : fallback;
}

function parseFiles(value: string | undefined): string[] {
  if (!value?.trim()) return [];
  try {
    const parsed: unknown = JSON.parse(value);
    if (Array.isArray(parsed)) return parsed.filter((item): item is string => typeof item === "string");
  } catch {
    // Accept PATH-delimited input below.
  }
  return value.split(delimiter).map((item) => item.trim()).filter(Boolean);
}

function resolveFrom(cwd: string, value: string): string {
  return isAbsolute(value) ? value : resolve(cwd, value);
}

export async function loadConfig(
  cwd: string,
  override: Partial<FileProxyConfig> = {},
): Promise<FileProxyConfig> {
  let fromFile: Partial<FileProxyConfig> = {};
  try {
    const raw = await readFile(resolve(cwd, ".pi/file-proxy.json"), "utf8");
    fromFile = JSON.parse(raw) as Partial<FileProxyConfig>;
  } catch (error) {
    const code = (error as NodeJS.ErrnoException).code;
    if (code !== "ENOENT") throw error;
  }

  const storageDir = resolveFrom(
    cwd,
    override.storageDir
      ?? process.env.PI_FILE_PROXY_DIR
      ?? fromFile.storageDir
      ?? "outputs/pi-file-proxy",
  );
  const registryPath = resolveFrom(
    cwd,
    override.registryPath
      ?? fromFile.registryPath
      ?? resolve(storageDir, "registry.json"),
  );
  const encoding = override.defaultEncoding ?? fromFile.defaultEncoding ?? "base64";
  const validEncoding: FileEncoding =
    ["base64", "data-uri", "utf8", "local-path"].includes(encoding) ? encoding : "base64";

  const environmentFiles = parseFiles(process.env.PI_FILE_PROXY_FILES);
  return {
    storageDir,
    registryPath,
    maxFileBytes: positiveNumber(
      override.maxFileBytes ?? process.env.PI_FILE_PROXY_MAX_BYTES ?? fromFile.maxFileBytes,
      DEFAULT_MAX_FILE_BYTES,
    ),
    minBase64Chars: positiveNumber(override.minBase64Chars ?? fromFile.minBase64Chars, 1024),
    minDecodedBytes: positiveNumber(override.minDecodedBytes ?? fromFile.minDecodedBytes, 512),
    minTextFileChars: positiveNumber(override.minTextFileChars ?? fromFile.minTextFileChars, 4096),
    promptMaxFiles: positiveNumber(override.promptMaxFiles ?? fromFile.promptMaxFiles, 30),
    defaultEncoding: validEncoding,
    scanProviderPayload: override.scanProviderPayload ?? fromFile.scanProviderPayload ?? true,
    autoRegisterFiles: override.autoRegisterFiles
      ?? (environmentFiles.length > 0 ? environmentFiles : fromFile.autoRegisterFiles)
      ?? [],
    auditMaxEntries: positiveNumber(override.auditMaxEntries ?? fromFile.auditMaxEntries, 200),
  };
}
