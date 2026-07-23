import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { resolve } from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { loadConfig } from "../src/config.js";
import { FileRegistry } from "../src/file-registry.js";
import { FileStore } from "../src/file-store.js";
import { OutputTransformer } from "../src/output-transform.js";

let root: string;
let registry: FileRegistry;
let transformer: OutputTransformer;
const bytes = Buffer.concat([
  Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]),
  Buffer.alloc(96, 3),
]);

beforeEach(async () => {
  root = await mkdtemp(resolve(tmpdir(), "pi-file-proxy-output-"));
  const config = await loadConfig(root, {
    storageDir: resolve(root, "files"),
    minBase64Chars: 16,
    minDecodedBytes: 8,
  });
  registry = new FileRegistry(new FileStore(config));
  await registry.load();
  transformer = new OutputTransformer(registry, config);
});

afterEach(async () => {
  await rm(root, { recursive: true, force: true });
});

describe("OutputTransformer", () => {
  it("externalizes base64 nested in JSON text", async () => {
    const raw = bytes.toString("base64");
    const result = await transformer.transform({
      toolName: "convert_format",
      toolCallId: "call-1",
      content: [{ type: "text", text: JSON.stringify({ output_base64: raw, width: 32 }) }],
      details: { duplicate: raw },
      hadFileInput: true,
    });

    expect(JSON.stringify(result)).not.toContain(raw);
    const parsed = JSON.parse((result.content[0] as { text: string }).text);
    expect(parsed.output_base64.ref).toMatch(/^@file:/);
    const stored = registry.get(parsed.output_base64.ref);
    expect(await readFile(stored!.path)).toEqual(bytes);
  });

  it("turns native image blocks into text descriptors", async () => {
    const result = await transformer.transform({
      toolName: "native_image_tool",
      toolCallId: "call-2",
      content: [{ type: "image", data: bytes.toString("base64"), mimeType: "image/png" }],
      details: undefined,
      hadFileInput: false,
    });
    expect(result.content).toHaveLength(1);
    expect(result.content[0]?.type).toBe("text");
    expect((result.content[0] as { text: string }).text).toContain("@file:");
  });

  it("copies tool-created local output paths into managed storage and returns refs", async () => {
    const localOutput = resolve(root, "tool-output.jpg");
    await writeFile(localOutput, bytes);
    const result = await transformer.transform({
      toolName: "bash",
      toolCallId: "call-3",
      cwd: root,
      content: [{
        type: "text",
        text: `${localOutput}: JPEG image data\n-rw------- 1 user staff 104 ${localOutput}`,
      }],
      details: {},
      hadFileInput: true,
    });
    const text = (result.content[0] as { text: string }).text;
    expect(text).not.toContain(localOutput);
    expect(text).toContain("@file:");
    const ref = /@file:[A-Za-z0-9._-]+/.exec(text)?.[0];
    const record = registry.get(ref!);
    expect(record?.path).not.toBe(localOutput);
    expect(record?.path.startsWith(resolve(root, "files"))).toBe(true);
    expect(await readFile(record!.path)).toEqual(bytes);
  });
});
