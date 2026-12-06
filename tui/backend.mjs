import { execFile } from "node:child_process"
import { accessSync, constants } from "node:fs"
import { delimiter, isAbsolute, join, resolve } from "node:path"
import { fileURLToPath } from "node:url"

const root = fileURLToPath(new URL("../", import.meta.url))
const setup = "Set up .venv with uv and install .[mcp,live,songcut,frames,vision] (see README)."

function python() {
  const relative = process.platform === "win32" ? "Scripts/python.exe" : "bin/python"
  const explicit = process.env.BLISOLVER_PYTHON
  if (explicit && !explicit.includes("/") && !explicit.includes("\\")) return explicit
  const choices = explicit
    ? [isAbsolute(explicit) ? explicit : resolve(explicit)]
    : [process.env.PLUGIN_DATA && join(process.env.PLUGIN_DATA, "venv", relative),
       join(root, ".venv", relative)]
  for (const candidate of choices.filter(Boolean)) {
    try {
      accessSync(candidate, constants.X_OK)
      return candidate
    } catch {
      // Continue to the next configured interpreter.
    }
  }
  throw new Error(explicit ? "BLISOLVER_PYTHON does not point to an executable." : setup)
}

export function clean(value) {
  let line = String(value ?? "")
  for (const key of ["BLISOLVER_SESSDATA", "SESSDATA", "DASHSCOPE_API_KEY", "LMSTUDIO_API_KEY", "AWS_SECRET_ACCESS_KEY"]) {
    const secret = process.env[key]
    if (secret) line = line.replaceAll(secret, "[redacted]")
  }
  return line
    // Remote captions, events, and subprocess diagnostics are untrusted terminal data.
    .replace(/\x1b\][^\x07]*(?:\x07|\x1b\\)/g, "")
    .replace(/\x1b\[[0-?]*[ -/]*[@-~]/g, "")
    .replace(/[\x00-\x08\x0b-\x1f\x7f-\x9f]/g, "")
    .replace(/(?:Bearer\s+|SESSDATA=|(?:api[_-]?key|signature|token)=)\S+/gi, "[redacted]")
}

function run(module, args, input = "") {
  return new Promise((done, fail) => {
    const child = execFile(python(), ["-m", module, ...args], {
      maxBuffer: 4 * 1024 * 1024,
      timeout: 30000,
      env: {
        ...process.env,
        PYTHONUTF8: "1",
        PYTHONPATH: [root, process.env.PYTHONPATH].filter(Boolean).join(delimiter),
      },
      windowsHide: true,
    }, (error, stdout, stderr) => {
      let data
      try {
        data = JSON.parse(stdout)
      } catch {
        const details = clean(stderr).trim().slice(-1600)
        const reason = /ModuleNotFoundError|ImportError/.test(details) || error?.code === "ENOENT"
          ? setup : error?.killed
            ? "Request timed out. Check Recent jobs before starting it again."
            : details
        fail(new Error(reason || (error ? clean(error.code || "Request failed") : "No structured result from BliSolver.")))
        return
      }
      done(data)
    })
    child.stdin.on("error", () => {}) // The backend may exit before reading a request.
    child.stdin.end(input)
  })
}

export const backend = {
  cli: args => run("blisolver.cli", args),
  job: (operation, request) =>
    run("blisolver.tui_bridge", [], JSON.stringify({ operation, request })),
}
