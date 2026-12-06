import { execFile, spawn } from "node:child_process"
import { accessSync, constants } from "node:fs"
import { delimiter, isAbsolute, join, resolve } from "node:path"
import { createInterface } from "node:readline"
import { fileURLToPath } from "node:url"

const root = fileURLToPath(new URL("../", import.meta.url))
const setup = "Set up .venv with uv and install .[mcp,live,songcut,frames,vision] (see README)."
const timeout = 30_000
const maxBuffer = 4 * 1024 * 1024
const timedOut = "Request timed out. Check Recent jobs before starting it again."
const reads = new Set(["list", "atlas-get", "songcut-get", "live-get", "live-events"])

function childOptions() {
  return {
    env: {
      ...process.env,
      PYTHONUTF8: "1",
      PYTHONPATH: [root, process.env.PYTHONPATH].filter(Boolean).join(delimiter),
    },
    windowsHide: true,
  }
}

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
    const child = execFile(python(), ["-m", module, ...args], { ...childOptions(), maxBuffer, timeout }, (error, stdout, stderr) => {
      let data
      try {
        data = JSON.parse(stdout)
      } catch {
        const details = clean(stderr).trim().slice(-1600)
        const reason = /ModuleNotFoundError|ImportError/.test(details) || error?.code === "ENOENT"
          ? setup : error?.killed
            ? timedOut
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

export function createBackend(trace = () => {}) {
  let reader
  let nextId = 0

  function startReader() {
    const child = spawn(python(), ["-m", "blisolver.tui_bridge", "--serve"], childOptions())
    const lines = createInterface({ input: child.stdout, crlfDelay: Infinity })
    const pending = new Map()
    let stderr = ""
    const stop = error => {
      if (reader?.child !== child) return
      reader = undefined
      lines.close()
      child.kill()
      for (const request of pending.values()) {
        clearTimeout(request.timer)
        request.reject(error)
      }
      pending.clear()
    }
    const lost = error => {
      const details = clean(stderr).trim()
      stop(new Error(error?.code === "ENOENT" || /ModuleNotFoundError|ImportError/.test(details)
        ? setup : details || "Job reader stopped. Retry from Recent jobs or reopen the detail view."))
    }
    child.stderr.setEncoding("utf8").on("data", chunk => { stderr = (stderr + chunk).slice(-1600) })
    child.on("error", lost)
    child.on("close", lost)
    child.stdin.on("error", lost)
    child.stdout.on("error", lost)
    child.stderr.on("error", lost)
    lines.on("line", line => {
      try {
        if (Buffer.byteLength(line) > maxBuffer) throw new Error()
        const { id, data } = JSON.parse(line)
        const request = pending.get(id)
        if (!request || !data || typeof data !== "object" || Array.isArray(data)) throw new Error()
        pending.delete(id)
        clearTimeout(request.timer)
        request.resolve(data)
      } catch {
        stop(new Error("Invalid response from the job reader. Reopen the job to retry."))
      }
    })
    return { child, pending, stop }
  }

  function read(operation, request) {
    return new Promise((resolve, reject) => {
      const id = ++nextId
      const line = JSON.stringify({ id, operation, request }) + "\n"
      reader ??= startReader()
      const current = reader
      const timer = setTimeout(() => current.stop(new Error("Job refresh timed out. Try again from Recent jobs.")), timeout)
      current.pending.set(id, { resolve, reject, timer })
      current.child.stdin.write(line)
    })
  }

  async function measure(operation, action, reading = false) {
    const start = performance.now()
    let outcome = "error"
    try {
      const data = await action()
      outcome = data.bridge_error || (!reading && (data.status === "failed" || data.ok === false)) ? "failed" : "ok"
      return data
    } finally {
      trace("backend", { operation, outcome, ms: Math.round((performance.now() - start) * 10) / 10 })
    }
  }

  return {
    cli: args => measure(args[0], () => run("blisolver.cli", args)),
    job(operation, request) {
      if (reads.has(operation)) return measure(operation, () => read(operation, request), true)
      return measure(operation, () => run("blisolver.tui_bridge", [], JSON.stringify({ operation, request })))
    },
    close: () => reader?.stop(new Error("Terminal workbench closed.")),
  }
}
