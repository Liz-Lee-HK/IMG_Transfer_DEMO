import { findLocalPathCandidates, resolveLocalPath } from "./content-detector.js";
import { FileRegistry } from "./file-registry.js";

export interface PromptPathTransformResult {
  text: string;
  refs: string[];
}

export async function transformPromptFilePaths(
  text: string,
  cwd: string,
  registry: FileRegistry,
): Promise<PromptPathTransformResult> {
  const replacements: Array<{ start: number; end: number; ref: string }> = [];
  for (const candidate of findLocalPathCandidates(text)) {
    try {
      const record = await registry.registerPath(resolveLocalPath(cwd, candidate.value), "local-path");
      replacements.push({ start: candidate.start, end: candidate.end, ref: record.ref });
    } catch {
      // A path-looking token may be an output destination or nonexistent example.
    }
  }
  let transformed = text;
  for (const replacement of replacements.sort((left, right) => right.start - left.start)) {
    transformed = `${transformed.slice(0, replacement.start)}${replacement.ref}${transformed.slice(replacement.end)}`;
  }
  return { text: transformed, refs: [...new Set(replacements.map((item) => item.ref))] };
}

export function buildPromptContext(registry: FileRegistry, maxFiles = 30): string {
  const records = registry.list().slice(-maxFiles);
  const fileList = records.length === 0
    ? "- No registered files."
    : records.map((record) =>
      `- ${record.ref} (${record.name}, ${record.mimeType}, ${record.size} bytes)`,
    ).join("\n");
  return [
    "File proxy rules:",
    "- Use @file: references exactly as shown when a tool needs a file.",
    "- Never place base64, data URIs, raw bytes, or full file contents in tool arguments.",
    "- Tool hooks resolve references immediately before execution and replace file outputs with new references.",
    "Available files:",
    fileList,
  ].join("\n");
}
