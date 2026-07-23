import { randomUUID } from "node:crypto";
import { basename, resolve } from "node:path";
import { inferMimeType } from "./content-detector.js";
import { FileStore } from "./file-store.js";
import type { FileRecord, FileSource, PublicFileDescriptor } from "./types.js";

function isFileRecord(value: unknown): value is FileRecord {
  if (!value || typeof value !== "object") return false;
  const item = value as Partial<FileRecord>;
  return typeof item.ref === "string"
    && typeof item.path === "string"
    && typeof item.name === "string"
    && typeof item.mimeType === "string"
    && typeof item.size === "number"
    && typeof item.sha256 === "string";
}

export class FileRegistry {
  private readonly byRef = new Map<string, FileRecord>();
  private readonly byHash = new Map<string, FileRecord>();

  constructor(readonly store: FileStore) {}

  async load(): Promise<void> {
    await this.store.initialize();
    const raw = await this.store.readRegistry();
    if (!Array.isArray(raw)) return;
    for (const item of raw) {
      if (!isFileRecord(item)) continue;
      const record = { ...item, source: "restored" as const };
      this.byRef.set(record.ref, record);
      this.byHash.set(record.sha256, record);
    }
  }

  async persist(): Promise<void> {
    await this.store.writeRegistry(this.list());
  }

  get(ref: string): FileRecord | undefined {
    return this.byRef.get(ref.trim());
  }

  getByHash(sha256: string): FileRecord | undefined {
    return this.byHash.get(sha256);
  }

  has(ref: string): boolean {
    return this.byRef.has(ref.trim());
  }

  list(): FileRecord[] {
    return [...this.byRef.values()].sort((left, right) => left.createdAt.localeCompare(right.createdAt));
  }

  descriptor(record: FileRecord): PublicFileDescriptor {
    return {
      ref: record.ref,
      name: record.name,
      mime_type: record.mimeType,
      size: record.size,
      sha256: record.sha256,
    };
  }

  async registerPath(path: string, source: FileSource = "local-path"): Promise<FileRecord> {
    const absolutePath = resolve(path);
    const bytes = await this.store.readPath(absolutePath);
    return this.registerBuffer(
      bytes,
      basename(absolutePath),
      inferMimeType(bytes, absolutePath),
      source,
      source === "tool-output" ? undefined : absolutePath,
    );
  }

  async registerBuffer(
    bytes: Buffer,
    name: string,
    mimeType?: string,
    source: FileSource = "tool-output",
    existingPath?: string,
  ): Promise<FileRecord> {
    this.store.assertSize(bytes.length);
    const sha256 = this.store.sha256(bytes);
    const duplicate = this.byHash.get(sha256);
    if (duplicate) return duplicate;

    const stored = existingPath
      ? { path: existingPath, name: basename(existingPath), mimeType: mimeType || inferMimeType(bytes, name), sha256 }
      : await this.store.saveBuffer(bytes, name, mimeType);
    const safeStem = basename(name).replace(/[^A-Za-z0-9._\-]+/g, "_").slice(0, 32) || "file";
    const record: FileRecord = {
      ref: `@file:${safeStem}_${randomUUID().slice(0, 8)}`,
      path: stored.path,
      name: stored.name,
      mimeType: stored.mimeType,
      size: bytes.length,
      sha256: stored.sha256,
      source,
      createdAt: new Date().toISOString(),
    };
    this.byRef.set(record.ref, record);
    this.byHash.set(record.sha256, record);
    await this.persist();
    return record;
  }
}
