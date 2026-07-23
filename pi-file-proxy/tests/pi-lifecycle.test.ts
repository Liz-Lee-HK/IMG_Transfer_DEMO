import { mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { resolve } from "node:path";
import { afterEach, describe, expect, it } from "vitest";
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { createFileProxyExtension } from "../src/extension.js";

const roots: string[] = [];

describe("Pi lifecycle integration", () => {
  afterEach(async () => {
    await Promise.all(roots.splice(0).map((path) => rm(path, { recursive: true, force: true })));
  });

  it("registers hooks and keeps bytes outside the LLM-facing lifecycle", async () => {
    const root = await mkdtemp(resolve(tmpdir(), "pi-file-proxy-lifecycle-"));
    roots.push(root);
    const handlers = new Map<string, (event: any, ctx: any) => any>();
    const commands = new Map<string, (args: string, ctx: any) => Promise<void>>();
    const entries: unknown[] = [];
    const fakePi = {
      on(name: string, handler: (event: any, ctx: any) => any) {
        handlers.set(name, handler);
      },
      registerCommand(name: string, options: { handler: (args: string, ctx: any) => Promise<void> }) {
        commands.set(name, options.handler);
      },
      registerEntryRenderer() {},
      appendEntry(_type: string, data: unknown) {
        entries.push(data);
      },
    } as unknown as ExtensionAPI;
    createFileProxyExtension({
      config: {
        storageDir: resolve(root, "files"),
        minBase64Chars: 16,
        minDecodedBytes: 8,
      },
    })(fakePi);

    expect([...handlers.keys()]).toEqual(expect.arrayContaining([
      "input",
      "tool_call",
      "tool_result",
      "context",
      "before_provider_request",
    ]));
    expect([...commands.keys()]).toEqual(expect.arrayContaining(["file", "file-proxy"]));

    const ctx = {
      cwd: root,
      ui: { setStatus() {}, notify() {} },
    };
    await handlers.get("session_start")!({ type: "session_start", reason: "startup" }, ctx);

    const pathInput = resolve(root, "terminal-input.png");
    await writeFile(pathInput, Buffer.alloc(80, 2));
    const pathResult = await handlers.get("input")!(
      {
        type: "input",
        text: "convert terminal-input.png to jpeg",
        source: "interactive",
      },
      ctx,
    );
    expect(pathResult.action).toBe("transform");
    expect(pathResult.text).not.toContain("convert terminal-input.png");
    expect(pathResult.text).toContain("@file:");

    const inputBytes = Buffer.alloc(80, 4);
    const inputResult = await handlers.get("input")!(
      {
        type: "input",
        text: "convert this image",
        images: [{ type: "image", data: inputBytes.toString("base64"), mimeType: "image/png" }],
        source: "interactive",
      },
      ctx,
    );
    const ref = /@file:[A-Za-z0-9._-]+/.exec(inputResult.text)?.[0];
    expect(ref).toBeTruthy();
    expect(inputResult.images).toEqual([]);

    const toolEvent = {
      type: "tool_call",
      toolCallId: "call-1",
      toolName: "convert_format",
      input: { image_base64: ref, target_format: "jpeg" },
    };
    await handlers.get("tool_call")!(toolEvent, ctx);
    expect(toolEvent.input.image_base64).toBe(inputBytes.toString("base64"));

    const outputBytes = Buffer.concat([Buffer.from([0xff, 0xd8, 0xff]), Buffer.alloc(90, 6)]);
    const rawOutput = outputBytes.toString("base64");
    const toolResult = await handlers.get("tool_result")!(
      {
        type: "tool_result",
        toolCallId: "call-1",
        toolName: "convert_format",
        input: toolEvent.input,
        content: [{ type: "text", text: JSON.stringify({ output_base64: rawOutput }) }],
        details: {},
        isError: false,
      },
      ctx,
    );
    expect(JSON.stringify(toolResult)).not.toContain(rawOutput);
    expect(JSON.stringify(toolResult)).toContain("@file:");

    const providerResult = await handlers.get("before_provider_request")!(
      { type: "before_provider_request", payload: { leaked: rawOutput } },
      ctx,
    );
    expect(JSON.stringify(providerResult)).not.toContain(rawOutput);
  });
});
