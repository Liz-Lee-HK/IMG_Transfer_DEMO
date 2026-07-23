import type { ImageContent, TextContent } from "@earendil-works/pi-ai";
import {
  decodeFilePayload,
  findLocalPathCandidates,
  resolveLocalPath,
  tryParseJson,
} from "./content-detector.js";
import { FileRegistry } from "./file-registry.js";
import type {
  FileProxyConfig,
  OutputTransformRequest,
  OutputTransformResult,
  PublicFileDescriptor,
} from "./types.js";

const FILE_OUTPUT_KEY = /(base64|bytes|blob|binary|data_uri|data_url|file_content|output|result|image|document|pdf)/i;

export class OutputTransformer {
  constructor(
    private readonly registry: FileRegistry,
    private readonly config: FileProxyConfig,
  ) {}

  async transform(request: OutputTransformRequest): Promise<OutputTransformResult> {
    const descriptors = new Map<string, PublicFileDescriptor>();
    const externalizePaths = async (value: string): Promise<unknown> => {
      const replacements: Array<{
        start: number;
        end: number;
        descriptor: PublicFileDescriptor;
      }> = [];
      for (const candidate of findLocalPathCandidates(value)) {
        try {
          const record = await this.registry.registerPath(
            resolveLocalPath(request.cwd ?? process.cwd(), candidate.value),
            "tool-output",
          );
          const descriptor = this.registry.descriptor(record);
          descriptors.set(record.ref, descriptor);
          replacements.push({ start: candidate.start, end: candidate.end, descriptor });
        } catch {
          // Tool output frequently contains path-looking text that is not a file.
        }
      }
      if (replacements.length === 0) return value;
      const trimmed = value.trim();
      const only = replacements.length === 1 ? replacements[0] : undefined;
      if (only && trimmed === value.slice(only.start, only.end)) return only.descriptor;

      let transformed = value;
      for (const replacement of replacements.sort((left, right) => right.start - left.start)) {
        transformed = `${transformed.slice(0, replacement.start)}${replacement.descriptor.ref}${transformed.slice(replacement.end)}`;
      }
      return transformed;
    };
    const sanitize = async (value: unknown, key = ""): Promise<unknown> => {
      if (typeof value === "string") {
        const decoded = decodeFilePayload(value, this.config.minBase64Chars, this.config.minDecodedBytes);
        if (decoded) {
          const record = await this.registry.registerBuffer(
            decoded.bytes,
            `${request.toolName}-output${decoded.extension}`,
            decoded.mimeType,
            "tool-output",
          );
          const descriptor = this.registry.descriptor(record);
          descriptors.set(record.ref, descriptor);
          return descriptor;
        }

        const parsed = tryParseJson(value);
        if (parsed !== undefined) return JSON.stringify(await sanitize(parsed, key));

        if (request.hadFileInput && FILE_OUTPUT_KEY.test(key || "output")) {
          const externalized = await externalizePaths(value);
          if (externalized !== value) return externalized;
        }

        if (
          request.hadFileInput
          && FILE_OUTPUT_KEY.test(key || "output")
          && value.length >= this.config.minTextFileChars
        ) {
          const record = await this.registry.registerBuffer(
            Buffer.from(value, "utf8"),
            `${request.toolName}-output.txt`,
            "text/plain",
            "tool-output",
          );
          const descriptor = this.registry.descriptor(record);
          descriptors.set(record.ref, descriptor);
          return descriptor;
        }
        return value;
      }
      if (Array.isArray(value)) return Promise.all(value.map((item) => sanitize(item, key)));
      if (!value || typeof value !== "object") return value;
      const entries = await Promise.all(Object.entries(value).map(async ([childKey, childValue]) => [
        childKey,
        await sanitize(childValue, childKey),
      ] as const));
      return Object.fromEntries(entries);
    };

    const content: Array<TextContent | ImageContent> = [];
    for (const block of request.content) {
      if (block.type === "image") {
        const decoded = decodeFilePayload(block.data, 1, 1);
        if (!decoded) {
          content.push({ type: "text", text: "[file-proxy redacted malformed image output]" });
          continue;
        }
        const record = await this.registry.registerBuffer(
          decoded.bytes,
          `${request.toolName}-image-output`,
          block.mimeType || decoded.mimeType,
          "tool-output",
        );
        const descriptor = this.registry.descriptor(record);
        descriptors.set(record.ref, descriptor);
        content.push({ type: "text", text: JSON.stringify(descriptor) });
        continue;
      }
      const sanitized = await sanitize(block.text, "output");
      content.push({ type: "text", text: typeof sanitized === "string" ? sanitized : JSON.stringify(sanitized) });
    }

    const safeDetails = await sanitize(request.details, "details");
    const outputs = [...descriptors.values()];
    const baseDetails = safeDetails && typeof safeDetails === "object" && !Array.isArray(safeDetails)
      ? safeDetails as Record<string, unknown>
      : { original: safeDetails };
    return {
      content,
      details: { ...baseDetails, fileProxy: { outputs } },
      outputRefs: outputs.map((descriptor) => descriptor.ref),
    };
  }
}
