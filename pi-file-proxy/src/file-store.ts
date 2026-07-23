import { createHash, randomUUID } from "node:crypto";
import { mkdir, readFile, rename, stat, writeFile } from "node:fs/promises";
import { basename, extname, resolve } from "node:path";
import { extensionForMime, inferMimeType } from "./content-detector.js";
import type { FileProxyConfig } from "./types.js";

export class FileStore {
  constructor(readonly config: FileProxyConfig) {}

  async initialize(): Promise<void> {
    await mkdir(this.config.storageDir, { recursive: true });
  }

  assertSize(size: number): void {
    if (size > this.config.maxFileBytes) {
      throw new Error(`File exceeds ${this.config.maxFileBytes} byte limit`);
    }
  }

  async readPath(path: string): Promise<Buffer> {
    const info = await stat(path);
    if (!info.isFile()) throw new Error(`Not a regular file: ${path}`);
    this.assertSize(info.size);
    return readFile(path);
  }

  sha256(bytes: Buffer): string {
    return createHash("sha256").update(bytes).digest("hex");
  }

  async saveBuffer(bytes: Buffer, name = "file", declaredMimeType?: string): Promise<{
    path: string;
    name: string;
    mimeType: string;
    sha256: string;
  }> {
    this.assertSize(bytes.length);
    await this.initialize();
    const mimeType = declaredMimeType || inferMimeType(bytes, name);
    const sha256 = this.sha256(bytes);
    const suppliedExtension = extname(name);
    const extension = suppliedExtension || extensionForMime(mimeType);
    const stem = basename(name, suppliedExtension)
      .replace(/[^A-Za-z0-9._\-]+/g, "_")
      .replace(/^[_\-.]+|[_\-.]+$/g, "")
      .slice(0, 80) || "file";
    const storedName = `${stem}-${sha256.slice(0, 12)}${extension}`;
    const path = resolve(this.config.storageDir, storedName);
    const temporaryPath = `${path}.${randomUUID()}.tmp`;
    await writeFile(temporaryPath, bytes, { flag: "wx", mode: 0o600 });
    try {
      await rename(temporaryPath, path);
    } catch (error) {
      const code = (error as NodeJS.ErrnoException).code;
      if (code !== "EEXIST") throw error;
    }
    return { path, name: storedName, mimeType, sha256 };
  }

  async readRegistry(): Promise<unknown> {
    try {
      return JSON.parse(await readFile(this.config.registryPath, "utf8")) as unknown;
    } catch (error) {
      const code = (error as NodeJS.ErrnoException).code;
      if (code === "ENOENT") return [];
      throw error;
    }
  }

  async writeRegistry(value: unknown): Promise<void> {
    await mkdir(resolve(this.config.registryPath, ".."), { recursive: true });
    const temporaryPath = `${this.config.registryPath}.${randomUUID()}.tmp`;
    await writeFile(temporaryPath, `${JSON.stringify(value, null, 2)}\n`, { flag: "wx", mode: 0o600 });
    await rename(temporaryPath, this.config.registryPath);
  }
}
