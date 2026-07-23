import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { resolve } from "node:path";
import { afterEach, describe, expect, it } from "vitest";
import { loadConfig } from "../src/config.js";
import { FileRegistry } from "../src/file-registry.js";
import { FileStore } from "../src/file-store.js";

const temporaryDirectories: string[] = [];

async function registryFixture(): Promise<{ root: string; registry: FileRegistry }> {
  const root = await mkdtemp(resolve(tmpdir(), "pi-file-proxy-registry-"));
  temporaryDirectories.push(root);
  const config = await loadConfig(root, { storageDir: resolve(root, "files") });
  const registry = new FileRegistry(new FileStore(config));
  await registry.load();
  return { root, registry };
}

afterEach(async () => {
  await Promise.all(temporaryDirectories.splice(0).map((path) => rm(path, { recursive: true, force: true })));
});

describe("FileRegistry", () => {
  it("registers, deduplicates, persists, and restores files", async () => {
    const { root, registry } = await registryFixture();
    const source = resolve(root, "hello.txt");
    await writeFile(source, "hello file proxy", "utf8");

    const first = await registry.registerPath(source);
    const duplicate = await registry.registerBuffer(Buffer.from("hello file proxy"), "copy.txt");
    expect(duplicate.ref).toBe(first.ref);
    expect(registry.descriptor(first)).not.toHaveProperty("path");

    const restored = new FileRegistry(registry.store);
    await restored.load();
    expect(restored.get(first.ref)?.sha256).toBe(first.sha256);
    expect(JSON.parse(await readFile(registry.store.config.registryPath, "utf8"))).toHaveLength(1);
  });
});
