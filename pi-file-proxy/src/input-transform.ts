import { containsLargePayload, isFileRef, tryParseJson } from "./content-detector.js";
import { FileRegistry } from "./file-registry.js";
import type { FileEncoding, FileProxyConfig, InputTransformResult, TransformContext } from "./types.js";

const LOCAL_PATH_TOOLS = new Set(["read", "write", "edit", "grep", "find", "ls"]);
const PATH_KEY_PATTERN = /(^|_)(path|paths|file|filename|directory|dir)$/i;
const DATA_URI_KEY_PATTERN = /(data_uri|data_url|image_url)$/i;
const TEXT_KEY_PATTERN = /(text|content|document|source)$/i;

export class UnsafeModelPayloadError extends Error {
  constructor() {
    super("A tool call contains an inline file payload. Pass an @file: reference instead.");
    this.name = "UnsafeModelPayloadError";
  }
}

function shellQuote(path: string): string {
  return `'${path.replaceAll("'", "'\\''")}'`;
}

export class InputTransformer {
  constructor(
    private readonly registry: FileRegistry,
    private readonly config: FileProxyConfig,
  ) {}

  async transform(input: Record<string, unknown>, context: TransformContext): Promise<InputTransformResult> {
    if (containsLargePayload(input, this.config.minBase64Chars, this.config.minDecodedBytes)) {
      throw new UnsafeModelPayloadError();
    }
    const refs = new Set<string>();
    const transformed = await this.transformValue(input, context.toolName, "", refs);
    if (!transformed || typeof transformed !== "object" || Array.isArray(transformed)) {
      throw new Error("Tool input must remain an object");
    }
    return { input: transformed as Record<string, unknown>, refs: [...refs] };
  }

  private async transformValue(
    value: unknown,
    toolName: string,
    key: string,
    refs: Set<string>,
  ): Promise<unknown> {
    if (typeof value === "string") {
      if (isFileRef(value)) {
        const record = this.registry.get(value);
        if (!record) throw new Error(`Unknown file reference: ${value}`);
        refs.add(record.ref);
        return this.encode(record.ref, toolName, key);
      }

      const parsed = tryParseJson(value);
      if (parsed !== undefined) {
        const transformed = await this.transformValue(parsed, toolName, key, refs);
        return JSON.stringify(transformed);
      }

      if (toolName === "bash" && value.includes("@file:")) {
        let command = value;
        for (const match of value.matchAll(/@file:[A-Za-z0-9._-]+/g)) {
          const ref = match[0];
          const record = this.registry.get(ref);
          if (!record) throw new Error(`Unknown file reference: ${ref}`);
          refs.add(ref);
          command = command.replaceAll(ref, shellQuote(record.path));
        }
        return command;
      }
      return value;
    }

    if (Array.isArray(value)) {
      return Promise.all(value.map((item) => this.transformValue(item, toolName, key, refs)));
    }
    if (!value || typeof value !== "object") return value;

    const entries = await Promise.all(Object.entries(value).map(async ([childKey, childValue]) => [
      childKey,
      await this.transformValue(childValue, toolName, childKey, refs),
    ] as const));
    return Object.fromEntries(entries);
  }

  private async encode(ref: string, toolName: string, key: string): Promise<string> {
    const record = this.registry.get(ref);
    if (!record) throw new Error(`Unknown file reference: ${ref}`);
    const mode = this.encodingFor(toolName, key, record.mimeType);
    if (mode === "local-path") return record.path;
    const bytes = await this.registry.store.readPath(record.path);
    if (mode === "utf8") return bytes.toString("utf8");
    const base64 = bytes.toString("base64");
    return mode === "data-uri" ? `data:${record.mimeType};base64,${base64}` : base64;
  }

  private encodingFor(toolName: string, key: string, mimeType: string): FileEncoding {
    if (LOCAL_PATH_TOOLS.has(toolName) || PATH_KEY_PATTERN.test(key)) return "local-path";
    if (DATA_URI_KEY_PATTERN.test(key)) return "data-uri";
    if (TEXT_KEY_PATTERN.test(key) && (mimeType.startsWith("text/") || mimeType === "application/json")) {
      return "utf8";
    }
    return this.config.defaultEncoding;
  }
}

export function replaceObjectInPlace(
  target: Record<string, unknown>,
  replacement: Record<string, unknown>,
): void {
  for (const key of Object.keys(target)) delete target[key];
  Object.assign(target, replacement);
}
