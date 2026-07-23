import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { resolve } from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { loadConfig } from "../src/config.js";
import { ContextGuard } from "../src/context-guard.js";
import { FileRegistry } from "../src/file-registry.js";
import { FileStore } from "../src/file-store.js";

let root: string;
let registry: FileRegistry;
let guard: ContextGuard;
const bytes = Buffer.alloc(80, 9);

beforeEach(async () => {
  root = await mkdtemp(resolve(tmpdir(), "pi-file-proxy-guard-"));
  const config = await loadConfig(root, {
    storageDir: resolve(root, "files"),
    minBase64Chars: 16,
    minDecodedBytes: 8,
  });
  registry = new FileRegistry(new FileStore(config));
  await registry.load();
  guard = new ContextGuard(registry, config);
});

afterEach(async () => {
  await rm(root, { recursive: true, force: true });
});

describe("ContextGuard", () => {
  it("replaces known payloads with descriptors and unknown payloads with markers", async () => {
    const known = await registry.registerBuffer(bytes, "known.bin");
    const knownBase64 = bytes.toString("base64");
    const unknownBase64 = Buffer.alloc(81, 5).toString("base64");
    const safe = guard.sanitizeProviderPayload({
      messages: [
        { role: "assistant", content: [{ type: "toolCall", arguments: { image: knownBase64 } }] },
        { role: "toolResult", content: [{ type: "text", text: unknownBase64 }] },
      ],
    });
    const serialized = JSON.stringify(safe.value);
    expect(safe.redactions).toBe(2);
    expect(serialized).toContain(known.ref);
    expect(serialized).toContain("redacted inline file payload");
    expect(serialized).not.toContain(knownBase64);
    expect(serialized).not.toContain(unknownBase64);
  });

  it("removes native image content blocks", () => {
    const safe = guard.sanitizeProviderPayload({
      content: [{ type: "image", data: bytes.toString("base64"), mimeType: "image/png" }],
    });
    expect(safe.redactions).toBe(1);
    expect(JSON.stringify(safe.value)).not.toContain(bytes.toString("base64"));
  });
});
