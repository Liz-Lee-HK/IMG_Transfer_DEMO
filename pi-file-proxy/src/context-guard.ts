import type { ContextEvent } from "@earendil-works/pi-coding-agent";
import { decodeFilePayload } from "./content-detector.js";
import { FileRegistry } from "./file-registry.js";
import type { FileProxyConfig, GuardResult } from "./types.js";

export class ContextGuard {
  constructor(
    private readonly registry: FileRegistry,
    private readonly config: FileProxyConfig,
  ) {}

  sanitizeMessages(messages: ContextEvent["messages"]): GuardResult<ContextEvent["messages"]> {
    const result = this.sanitize(messages);
    return { value: result.value as ContextEvent["messages"], redactions: result.redactions };
  }

  sanitizeProviderPayload<T>(payload: T): GuardResult<T> {
    const result = this.sanitize(payload);
    return { value: result.value as T, redactions: result.redactions };
  }

  private sanitize(value: unknown, seen = new WeakMap<object, unknown>()): GuardResult<unknown> {
    if (typeof value === "string") {
      const decoded = decodeFilePayload(value, this.config.minBase64Chars, this.config.minDecodedBytes);
      if (!decoded) return { value, redactions: 0 };
      const sha256 = this.registry.store.sha256(decoded.bytes);
      const record = this.registry.getByHash(sha256);
      return {
        value: record
          ? JSON.stringify(this.registry.descriptor(record))
          : "[file-proxy redacted inline file payload]",
        redactions: 1,
      };
    }
    if (!value || typeof value !== "object") return { value, redactions: 0 };
    const existing = seen.get(value);
    if (existing) return { value: existing, redactions: 0 };

    const possibleImage = value as { type?: unknown; data?: unknown; mimeType?: unknown };
    if (possibleImage.type === "image" && typeof possibleImage.data === "string") {
      const decoded = decodeFilePayload(possibleImage.data, 1, 1);
      if (!decoded) return {
        value: { type: "text", text: "[file-proxy redacted malformed image]" },
        redactions: 1,
      };
      const record = this.registry.getByHash(this.registry.store.sha256(decoded.bytes));
      return {
        value: {
          type: "text",
          text: record
            ? JSON.stringify(this.registry.descriptor(record))
            : "[file-proxy redacted inline image]",
        },
        redactions: 1,
      };
    }

    if (Array.isArray(value)) {
      const output: unknown[] = [];
      seen.set(value, output);
      let redactions = 0;
      for (const item of value) {
        const safe = this.sanitize(item, seen);
        output.push(safe.value);
        redactions += safe.redactions;
      }
      return { value: output, redactions };
    }

    const output: Record<string, unknown> = {};
    seen.set(value, output);
    let redactions = 0;
    for (const [key, child] of Object.entries(value)) {
      const safe = this.sanitize(child, seen);
      output[key] = safe.value;
      redactions += safe.redactions;
    }
    return { value: output, redactions };
  }
}
