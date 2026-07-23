import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { Text } from "@earendil-works/pi-tui";
import type { FileProxyEntryData, FileRecord } from "./types.js";

export function formatFileRecord(record: FileRecord): string {
  return `${record.ref}  ${record.mimeType}  ${record.size} B  ${record.name}`;
}

export function registerFileProxyRenderer(pi: ExtensionAPI): void {
  pi.registerEntryRenderer<FileProxyEntryData>("pi-file-proxy", (entry) => {
    const data = entry.data;
    if (!data || !Array.isArray(data.lines)) return undefined;
    return new Text([data.title, ...data.lines].join("\n"), 1, 0);
  });
}
