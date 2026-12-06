import assert from "node:assert/strict"
import test from "node:test"
import { createTestApp } from "tui"
import { createBliSolverApp } from "./app.mjs"
import { commandFor, workflows } from "./forms.mjs"

function harness(impl) {
  const opened = []
  const calls = []
  let exited = false
  const controller = createBliSolverApp({
    cli: async args => { calls.push(["cli", args]); return impl.cli?.(args) },
    job: async (operation, request) => {
      calls.push([operation, request])
      return impl.job?.(operation, request)
    },
  }, {
    exit: () => { exited = true },
    open: async path => { opened.push(path) },
  })
  const app = createTestApp({ ...controller.options, columns: 82, rows: 20 })
  const wait = async () => { await new Promise(resolve => setImmediate(resolve)); app.settle() }
  return { app, calls, opened, refresh: controller.refresh, wait, exited: () => exited }
}

function press(app, ...keys) {
  for (const key of keys) app.press(key)
}

function field(app, value) {
  press(app, "enter")
  app.type(value)
  press(app, "enter")
}

function visible(app, pattern) {
  assert.match(app.screen().join("\n"), pattern)
}

test("keyboard probes a video and exposes every part of a partial Atlas job", async () => {
  const { app, calls, opened, wait } = harness({
    cli: () => ({ title: "字幕示例", parts: 2, subtitle_status: "available", duration_s: 42 }),
    job: operation => operation === "atlas-start"
      ? { job_id: "atlas-test", status: "running" }
      : { status: "partial", parts: [
          { part: 1, ok: true, bundle_json: "/tmp/out/p1/bundle.json", bundle_dir: "/tmp/out/p1" },
          { part: 2, ok: false, error: "No captions" },
        ] },
  })
  press(app, "enter")
  field(app, "BV1abc123456")
  press(app, "f5")
  await wait()
  visible(app, /字幕示例/)
  visible(app, /Captions available/)
  press(app, "f6")
  await wait()
  visible(app, /Part 2 · Failed/)
  visible(app, /No captions/)
  press(app, "ctrl+a", "ctrl+y", "enter")
  await wait()
  assert.deepEqual(opened, ["/tmp/out/p1/bundle.json"])
  assert.deepEqual(app.copied(), ["/tmp/out/p1/bundle.json"])
  assert.deepEqual(calls.slice(0, 2), [
    ["cli", ["probe", "BV1abc123456"]],
    ["atlas-start", { url: "BV1abc123456", flags: ["--no-vision", "--no-frame-images"] }],
  ])
})

test("keyboard probes and captures a live room, pages real event fields, and gracefully stops", async () => {
  let stopped = false
  let page = 0
  const { app, calls, refresh, wait } = harness({
    cli: () => ({ title: "直播间", room_id: 287, is_live: true }),
    job: operation => {
      if (operation === "live-start") return { job_id: "live-test", status: "starting" }
      if (operation === "live-stop") stopped = true
      if (operation === "live-events") {
        if (page++ === 0) return { events: [
          { event_type: "danmaku", uname: "观众", msg: "你好直播间", timestamp: 1796512300 },
          { event_type: "gift", uname: "观众", gift_name: "小花", num: 2 },
          { event_type: "super_chat", uname: "观众", message: "好久不见", price: 30 },
          { event_type: "guard", uname: "观众", guard_level: 3, num: 1, unit: "月" },
          { event_type: "system", action: "live_start" },
        ], next_cursor: 420, eof: false }
        return { events: [], next_cursor: 420, eof: stopped }
      }
      return { job_id: "live-test", room_id: 287, status: stopped ? "partial" : "capturing",
        events_jsonl: "/tmp/out/events.jsonl" }
    },
  })
  press(app, "down", "enter")
  field(app, "287")
  press(app, "f5")
  await wait()
  visible(app, /Live now/)
  press(app, "f6")
  await wait()
  visible(app, /你好直播间/)
  visible(app, /小花 ×2/)
  visible(app, /¥30 好久不见/)
  visible(app, /Guard level 3/)
  visible(app, /live_start/)
  await refresh()
  assert.deepEqual(calls.filter(([name]) => name === "live-events").map(([, request]) => request.cursor), [null, 420])
  press(app, "x")
  visible(app, /Stop capture\?/)
  press(app, "down", "enter")
  await wait()
  assert.ok(calls.some(([name]) => name === "live-stop"))
  visible(app, /Partial result/)
  press(app, "ctrl+a")
  visible(app, /Event journal/)
})

test("keyboard validates a songcut, makes the clip and exposes draft lyrics", async () => {
  const { app, calls, refresh, wait } = harness({
    cli: () => ({ status: "planned", manifest: {
      clips: [{ id: "songcut", start: 2.5, end: 9.75, source: "/tmp/local media.wav" }], backend: "none",
    } }),
    job: operation => operation === "songcut-start" ? { job_id: "song-test", status: "running" }
      : { job_id: "song-test", status: "complete", clips: [{
          id: "songcut", status: "complete", audio: "/tmp/song.mp3", lyrics_lrc: "/tmp/lyrics.lrc", review_status: "draft",
        }] },
  })
  press(app, "down", "down", "enter", "down")
  field(app, "/tmp/local media.wav")
  press(app, "down")
  field(app, "2.5")
  press(app, "down")
  field(app, "9.75")
  assert.equal(calls.length, 0)
  press(app, "f5")
  await wait()
  assert.deepEqual(calls[0], ["cli", ["songcut", "--plan", "--json",
    "--start", "2.5", "--end", "9.75", "--", "/tmp/local media.wav"]])
  visible(app, /1 clip\(s\)/)
  press(app, "f6")
  await wait()
  await refresh()
  assert.ok(calls.some(([operation, request]) => operation === "songcut-start" &&
    request.manifest.clips[0].start === 2.5 && request.manifest.clips[0].end === 9.75))
  visible(app, /draft lyrics/)
  press(app, "ctrl+a")
  visible(app, /\/tmp\/lyrics.lrc/)
})

test("recent jobs reopen from the persisted list and Doctor explains missing stages", async () => {
  const { app, wait, exited } = harness({
    job: operation => operation === "list"
      ? { jobs: [{ kind: "atlas", job_id: "existing", at: 1796512300 }] }
      : { status: "failed", log: "Dependency detail", error: "Missing Whisper runtime." },
    cli: () => ({ status: "warn", checks: [
      { name: "whisper", stage: "transcript", status: "warn", detail: "Install local weights." },
    ] }),
  })
  press(app, "down", "down", "down", "enter")
  await wait()
  visible(app, /existing/)
  press(app, "enter")
  await wait()
  visible(app, /Missing Whisper runtime/)
  press(app, "ctrl+l")
  visible(app, /Dependency detail/)
  press(app, "escape")
  await wait()
  press(app, "escape", "end", "enter")
  await wait()
  visible(app, /Install local weights/)
  app.resize(44, 12)
  visible(app, /Esc Home/)
  press(app, "escape", "q")
  assert.equal(exited(), true)
})

test("Escape leaves the job list while it is loading and ignores its late result", async () => {
  let complete
  const { app, wait } = harness({
    job: () => new Promise(resolve => { complete = resolve }),
  })
  press(app, "down", "down", "down", "enter")
  await wait()
  visible(app, /Loading recent jobs/)
  press(app, "escape")
  visible(app, /Media workbench/)
  complete({ status: "failed", error: "Late list failure" })
  await wait()
  assert.doesNotMatch(app.screen().join("\n"), /Late list failure/)
})

test("human menu highlights an entire row and search filters the grouped task list", async () => {
  const { app, wait } = harness({
    job: operation => operation === "list" ? { jobs: [
      { kind: "atlas", job_id: "atlas-demo", at: 1796512300, title: "Caption test", status: "done" },
      { kind: "live", job_id: "live-demo", at: 1796512301, title: "Fixture stream", room_id: 287, status: "capturing" },
    ] } : { status: "complete" },
  })
  visible(app, /Workflows/)
  visible(app, /Workspace/)
  const atlas = app.find("Video to Atlas")
  const live = app.find("Bilibili live capture")
  assert.notEqual(app.cell(atlas.x, atlas.y).bg, app.cell(live.x, live.y).bg)
  press(app, "down")
  assert.equal(app.cell(live.x, live.y).bg, "#23344b")
  press(app, "down", "down", "enter")
  await wait()
  visible(app, /Caption test/)
  press(app, "/")
  app.type("capturing")
  visible(app, /Fixture stream/)
  assert.doesNotMatch(app.screen().join("\n"), /Caption test/)
  press(app, "enter", "escape")
  visible(app, /Caption test/)
  visible(app, /Fixture stream/)
  press(app, "/")
  app.type("room 287")
  visible(app, /Fixture stream/)
  assert.doesNotMatch(app.screen().join("\n"), /Caption test/)
})

test("handles missing runtime and input errors in the form without starting work", async () => {
  const { app, calls, wait } = harness({
    cli: () => { throw new Error("Set up .venv with uv.") },
  })
  press(app, "enter", "f6")
  visible(app, /Enter a video link or ID first/)
  assert.equal(calls.length, 0)
  field(app, "https://www.youtube.com/watch?v=abcdefghijk")
  press(app, "f5")
  await wait()
  visible(app, /Set up .venv with uv/)
})

test("flags validate integer fields, frame dependencies, waiting and paid limits", () => {
  assert.throws(() => commandFor("atlas", { ...workflows.atlas.defaults, source: "BV1", part: "1.0" }, "start"), /whole number/)
  assert.throws(() => commandFor("atlas", { ...workflows.atlas.defaults, source: "BV1", frameImages: "on" }, "start"), /Visual captions/)
  assert.throws(() => commandFor("live", { ...workflows.live.defaults, room: "123", waitTimeout: "30" }, "start"), /Wait for stream/)
  assert.throws(() => commandFor("songcut", { ...workflows.songcut.defaults, source: "/tmp/in.wav", backend: "dashscope" }, "start"), /positive cloud budget/)
  assert.deepEqual(commandFor("songcut", { ...workflows.songcut.defaults, input: "manifest", manifest: "batch.json" }, "preview").cli,
    ["songcut", "--manifest", "batch.json", "--plan", "--json"])
})

test("paid batch asks for explicit confirmation before creating a job", async () => {
  const { app, calls, wait } = harness({
    cli: () => ({ status: "planned", manifest: {
      backend: "dashscope", cloud: { budget_cny: 0.5 },
    } }),
    job: () => ({ status: "failed", error: "Missing DashScope credentials." }),
  })
  press(app, "down", "down", "enter", "enter", "down", "enter", "down")
  field(app, "batch.json")
  press(app, "f6")
  await wait()
  visible(app, /Estimated spend limit 0.5 CNY/)
  assert.equal(calls.length, 1)
  press(app, "enter", "f6")
  await wait()
  assert.equal(calls.length, 2)
  press(app, "down", "enter")
  await wait()
  assert.deepEqual(calls[2], ["songcut-start", {
    output: undefined, manifest: { backend: "dashscope", cloud: { budget_cny: 0.5 } },
  }])
  visible(app, /Missing DashScope credentials/)
  press(app, "f1")
  visible(app, /Request details/)
})
