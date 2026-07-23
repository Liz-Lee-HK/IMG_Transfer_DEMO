import { spawn } from "node:child_process";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { loadConfig } from "../src/config.js";
import { FileRegistry } from "../src/file-registry.js";
import { FileStore } from "../src/file-store.js";
import { InputTransformer } from "../src/input-transform.js";
import { OutputTransformer } from "../src/output-transform.js";

let root: string;
const packageRoot = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const workspaceRoot = resolve(packageRoot, "..");
const sampleImage = resolve(workspaceRoot, "samples/test.png");
const serverDirectory = resolve(workspaceRoot, "deepagents-middleware");

async function callImgconv(input: Record<string, unknown>): Promise<string> {
  const program = [
    "import json, sys",
    `sys.path.insert(0, ${JSON.stringify(serverDirectory)})`,
    "import imgconv_server",
    "args = json.load(sys.stdin)",
    "print(imgconv_server.convert_format(**args))",
  ].join("; ");
  return new Promise((resolveResult, reject) => {
    const child = spawn("python3.11", ["-c", program], { stdio: ["pipe", "pipe", "pipe"] });
    let stdout = "";
    let stderr = "";
    child.stdout.setEncoding("utf8").on("data", (chunk) => { stdout += chunk; });
    child.stderr.setEncoding("utf8").on("data", (chunk) => { stderr += chunk; });
    child.once("error", reject);
    child.once("exit", (code) => {
      if (code === 0) resolveResult(stdout.trim());
      else reject(new Error(`imgconv exited ${code}: ${stderr}`));
    });
    child.stdin.end(JSON.stringify(input));
  });
}

beforeAll(async () => {
  root = await mkdtemp(resolve(tmpdir(), "pi-file-proxy-imgconv-"));
});

afterAll(async () => {
  await rm(root, { recursive: true, force: true });
});

describe("imgconv integration", () => {
  it("runs ref -> MCP-compatible base64 -> local file -> ref without returning bytes to the LLM", async () => {
    const config = await loadConfig(root, { storageDir: resolve(root, "files") });
    const registry = new FileRegistry(new FileStore(config));
    await registry.load();
    const source = await registry.registerPath(sampleImage);
    const inputTransformer = new InputTransformer(registry, config);
    const outputTransformer = new OutputTransformer(registry, config);

    const toolInput = await inputTransformer.transform(
      { image_base64: source.ref, target_format: "jpeg" },
      { toolName: "convert_format", toolCallId: "integration-1" },
    );
    expect(toolInput.input.image_base64).not.toBe(source.ref);

    const rawResult = await callImgconv(toolInput.input);
    const rawJson = JSON.parse(rawResult);
    expect(rawJson.output_base64.length).toBeGreaterThan(config.minBase64Chars);

    const safeResult = await outputTransformer.transform({
      toolName: "convert_format",
      toolCallId: "integration-1",
      content: [{ type: "text", text: rawResult }],
      details: {},
      hadFileInput: true,
    });
    expect(JSON.stringify(safeResult)).not.toContain(rawJson.output_base64);
    const llmResult = JSON.parse((safeResult.content[0] as { text: string }).text);
    expect(llmResult.output_base64.ref).toMatch(/^@file:/);

    const output = registry.get(llmResult.output_base64.ref);
    const storedBytes = await readFile(output!.path);
    expect(storedBytes.subarray(0, 3)).toEqual(Buffer.from([0xff, 0xd8, 0xff]));
  }, 20_000);
});
