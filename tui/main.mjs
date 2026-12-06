#!/usr/bin/env node
const install = "Run npm --prefix tui ci from the BliSolver checkout, using Node.js 24 or later."
if (Number(process.versions.node.split(".")[0]) < 24) {
  console.error("BliSolver TUI needs Node.js 24 or later. " + install)
  process.exit(1)
}
if (process.argv.includes("--help")) {
  console.log("BliSolver TUI\n\nRun: node tui/main.mjs\n" + install)
  process.exit(0)
}
if (!process.stdin.isTTY || !process.stdout.isTTY) {
  console.error("Run BliSolver TUI in an interactive terminal. Use blisolver CLI for scripts.")
  process.exit(1)
}
try {
  const [{ runApp }, { createBackend }, { createBliSolverApp }, { openTrace }] = await Promise.all([
    import("tui"), import("./backend.mjs"), import("./app.mjs"), import("./trace.mjs"),
  ])
  const { record: trace, close: closeTrace } = openTrace(process.env.BLISOLVER_TUI_TRACE)
  const backend = createBackend(trace)
  let timer
  try {
    trace("start")
    const controller = createBliSolverApp(backend, { exit: () => app.stop(), trace })
    const app = runApp(controller.options)
    timer = setInterval(() => void controller.refresh(), 500)
    process.exitCode = await app.done()
  } finally {
    clearInterval(timer)
    backend.close()
    trace("exit", { code: process.exitCode })
    if (closeTrace()) console.error("Could not finish writing BLISOLVER_TUI_TRACE.")
  }
} catch (error) {
  if (error.code === "ERR_MODULE_NOT_FOUND") console.error(install)
  else console.error("BliSolver TUI could not start:", error.message)
  process.exitCode = 1
}
