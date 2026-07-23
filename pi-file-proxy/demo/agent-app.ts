import { spawn } from "node:child_process";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const packageRoot = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const workspaceRoot = resolve(packageRoot, "..");
const extensionPath = resolve(packageRoot, "src/index.ts");

const child = spawn(
  "pi",
  ["--extension", extensionPath, "--approve", ...process.argv.slice(2)],
  {
    cwd: workspaceRoot,
    env: process.env,
    stdio: "inherit",
  },
);

child.once("error", (error) => {
  console.error(`Unable to launch the normal Pi CLI: ${error.message}`);
  process.exitCode = 1;
});
child.once("exit", (code, signal) => {
  process.exitCode = signal ? 1 : (code ?? 1);
});
