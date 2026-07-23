import type {
  ExtensionAPI,
  ExtensionContext,
  ExtensionFactory,
} from "@earendil-works/pi-coding-agent";
import { AuditLog } from "./audit.js";
import { loadConfig } from "./config.js";
import { ContextGuard } from "./context-guard.js";
import { FileRegistry } from "./file-registry.js";
import { registerFileProxyRenderer, formatFileRecord } from "./file-renderer.js";
import { FileStore } from "./file-store.js";
import { InputTransformer, replaceObjectInPlace } from "./input-transform.js";
import { OutputTransformer } from "./output-transform.js";
import { buildPromptContext, transformPromptFilePaths } from "./prompt-context.js";
import type { FileProxyConfig, FileProxyEntryData } from "./types.js";

interface Runtime {
  config: FileProxyConfig;
  store: FileStore;
  registry: FileRegistry;
  input: InputTransformer;
  output: OutputTransformer;
  guard: ContextGuard;
  audit: AuditLog;
}

export interface FileProxyExtensionOptions {
  config?: Partial<FileProxyConfig>;
}

function safeError(error: unknown): string {
  return error instanceof Error ? error.message.slice(0, 300) : "Unknown file-proxy error";
}

export function createFileProxyExtension(options: FileProxyExtensionOptions = {}): ExtensionFactory {
  return (pi: ExtensionAPI): void => {
    let runtimePromise: Promise<Runtime> | undefined;
    let runtimeCwd: string | undefined;
    const callRefs = new Map<string, string[]>();

    const runtime = async (ctx: Pick<ExtensionContext, "cwd">): Promise<Runtime> => {
      if (!runtimePromise || runtimeCwd !== ctx.cwd) {
        runtimeCwd = ctx.cwd;
        runtimePromise = (async () => {
          const config = await loadConfig(ctx.cwd, options.config);
          const store = new FileStore(config);
          const registry = new FileRegistry(store);
          await registry.load();
          return {
            config,
            store,
            registry,
            input: new InputTransformer(registry, config),
            output: new OutputTransformer(registry, config),
            guard: new ContextGuard(registry, config),
            audit: new AuditLog(config.auditMaxEntries),
          };
        })();
      }
      return runtimePromise;
    };

    const appendDisplay = (title: string, lines: string[]): void => {
      pi.appendEntry<FileProxyEntryData>("pi-file-proxy", { title, lines });
    };

    registerFileProxyRenderer(pi);

    pi.on("session_start", async (_event, ctx) => {
      const active = await runtime(ctx);
      const registered: string[] = [];
      for (const path of active.config.autoRegisterFiles) {
        try {
          const record = await active.registry.registerPath(path, "local-path");
          registered.push(record.ref);
        } catch (error) {
          active.audit.record({ phase: "registry", action: "auto-register-failed", error: safeError(error) });
        }
      }
      active.audit.record({ phase: "registry", action: "session-ready", refs: registered });
      ctx.ui.setStatus("pi-file-proxy", `file-proxy: ${active.registry.list().length} files`);
    });

    pi.on("session_shutdown", async (_event, ctx) => {
      const active = await runtime(ctx);
      await active.registry.persist();
    });

    pi.on("input", async (event, ctx) => {
      const active = await runtime(ctx);
      const prompt = await transformPromptFilePaths(event.text, ctx.cwd, active.registry);
      const refs: string[] = [];
      for (const [index, image] of (event.images ?? []).entries()) {
        try {
          const bytes = Buffer.from(image.data.replace(/\s/g, ""), "base64");
          const record = await active.registry.registerBuffer(
            bytes,
            `attachment-${index + 1}`,
            image.mimeType,
            "attachment",
          );
          refs.push(record.ref);
        } catch (error) {
          active.audit.record({ phase: "attachment", action: "blocked", error: safeError(error) });
          return {
            action: "transform",
            text: `${event.text}\n[file-proxy could not register an attachment]`,
            images: [],
          };
        }
      }
      const allRefs = [...new Set([...prompt.refs, ...refs])];
      if (allRefs.length === 0) return { action: "continue" };
      active.audit.record({
        phase: "attachment",
        action: "registered",
        refs: allRefs,
      });
      ctx.ui.setStatus("pi-file-proxy", `file-proxy: ${active.registry.list().length} files`);
      const attachmentLine = refs.length > 0 ? `\n\nAttached files: ${refs.join(", ")}` : "";
      return {
        action: "transform",
        text: `${prompt.text}${attachmentLine}`,
        ...(event.images?.length ? { images: [] } : {}),
      };
    });

    pi.on("before_agent_start", async (event, ctx) => {
      const active = await runtime(ctx);
      return {
        systemPrompt: `${event.systemPrompt}\n\n${buildPromptContext(active.registry, active.config.promptMaxFiles)}`,
      };
    });

    pi.on("tool_call", async (event, ctx) => {
      const active = await runtime(ctx);
      try {
        const result = await active.input.transform(event.input, {
          toolName: event.toolName,
          toolCallId: event.toolCallId,
        });
        replaceObjectInPlace(event.input, result.input);
        callRefs.set(event.toolCallId, result.refs);
        active.audit.record({
          phase: "input",
          action: "resolved",
          toolName: event.toolName,
          toolCallId: event.toolCallId,
          refs: result.refs,
        });
        return undefined;
      } catch (error) {
        active.audit.record({
          phase: "input",
          action: "blocked",
          toolName: event.toolName,
          toolCallId: event.toolCallId,
          error: safeError(error),
        });
        return { block: true, reason: `[file-proxy] ${safeError(error)}` };
      }
    });

    pi.on("tool_result", async (event, ctx) => {
      const active = await runtime(ctx);
      const inputRefs = callRefs.get(event.toolCallId) ?? [];
      callRefs.delete(event.toolCallId);
      try {
        const result = await active.output.transform({
          toolName: event.toolName,
          toolCallId: event.toolCallId,
          cwd: ctx.cwd,
          content: event.content,
          details: event.details,
          hadFileInput: inputRefs.length > 0,
        });
        active.audit.record({
          phase: "output",
          action: "externalized",
          toolName: event.toolName,
          toolCallId: event.toolCallId,
          refs: result.outputRefs,
        });
        return { content: result.content, details: result.details };
      } catch (error) {
        active.audit.record({
          phase: "output",
          action: "blocked",
          toolName: event.toolName,
          toolCallId: event.toolCallId,
          error: safeError(error),
        });
        return {
          content: [{ type: "text", text: `[file-proxy blocked unsafe tool output: ${safeError(error)}]` }],
          details: { fileProxy: { blocked: true } },
          isError: true,
        };
      }
    });

    pi.on("context", async (event, ctx) => {
      const active = await runtime(ctx);
      const safe = active.guard.sanitizeMessages(event.messages);
      if (safe.redactions > 0) {
        active.audit.record({ phase: "context", action: "redacted", redactions: safe.redactions });
      }
      return { messages: safe.value };
    });

    pi.on("before_provider_request", async (event, ctx) => {
      const active = await runtime(ctx);
      if (!active.config.scanProviderPayload) return event.payload;
      const safe = active.guard.sanitizeProviderPayload(event.payload);
      if (safe.redactions > 0) {
        active.audit.record({ phase: "provider", action: "redacted", redactions: safe.redactions });
      }
      return safe.value;
    });

    pi.registerCommand("file", {
      description: "Add/list/inspect file references: /file add <path>, /file list, /file info <ref>",
      handler: async (args, ctx) => {
        const active = await runtime(ctx);
        const trimmed = args.trim();
        if (trimmed.startsWith("add ")) {
          try {
            const record = await active.registry.registerPath(trimmed.slice(4).trim(), "local-path");
            appendDisplay("File registered", [formatFileRecord(record)]);
            ctx.ui.setStatus("pi-file-proxy", `file-proxy: ${active.registry.list().length} files`);
          } catch (error) {
            ctx.ui.notify(safeError(error), "error");
          }
          return;
        }
        if (trimmed.startsWith("info ")) {
          const record = active.registry.get(trimmed.slice(5).trim());
          if (!record) ctx.ui.notify("Unknown file reference", "error");
          else appendDisplay("File reference", [
            formatFileRecord(record),
            `sha256 ${record.sha256}`,
            `local path ${record.path}`,
          ]);
          return;
        }
        const records = active.registry.list();
        appendDisplay("Registered files", records.length ? records.map(formatFileRecord) : ["(none)"]);
      },
    });

    pi.registerCommand("file-proxy", {
      description: "Show file-proxy status and safe audit counters",
      handler: async (_args, ctx) => {
        const active = await runtime(ctx);
        appendDisplay("File proxy status", [
          `files=${active.registry.list().length}`,
          `storage=${active.config.storageDir}`,
          ...active.audit.summary(),
        ]);
      },
    });
  };
}

const extension = createFileProxyExtension();
export default extension;
