import { appendFileSync, closeSync, openSync } from "node:fs"

export function openTrace(path) {
  if (!path) return { record: () => {}, close: () => {} }
  const fd = openSync(path, "a", 0o600)
  const start = performance.now()
  let traceError
  let closed = false
  return {
    record(event, fields = {}) {
      if (closed || traceError) return
      const row = { time: new Date().toISOString(), elapsedMs: Math.round(performance.now() - start),
        pid: process.pid, event, ...fields }
      try {
        appendFileSync(fd, JSON.stringify(row) + "\n")
      } catch (error) {
        traceError = error
      }
    },
    close() {
      closed = true
      closeSync(fd)
      return traceError
    },
  }
}
