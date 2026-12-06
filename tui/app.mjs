import { Input, ScrollArea, matchesShortcut, text, wrap } from "tui"
import { clean } from "./backend.mjs"
import { commandFor, fieldsFor, workflows } from "./forms.mjs"
import { active, artifacts, eventLine, jobLines, openArtifact, probeLines, problems, statusLabel } from "./presentation.mjs"

import { bodyStyle, inputSurface, menu, panel, prepareFrame, sectionTabs, statusColor, theme } from "./workbench.mjs"

const homeItems = [
  { value: "atlas", label: workflows.atlas.title, group: "Workflows", meta: "Bilibili / YouTube" },
  { value: "live", label: workflows.live.title, group: "Workflows", meta: "Live journal" },
  { value: "songcut", label: workflows.songcut.title, group: "Workflows", meta: "Audio & lyrics" },
  { value: "jobs", label: "Recent jobs", group: "Workspace", meta: "Resume & inspect" },
  { value: "doctor", label: "Doctor · check setup", group: "Workspace", meta: "Runtime" },
]
const jobKinds = ["all", "atlas", "live", "songcut"]
const checkTime = new Intl.DateTimeFormat(undefined, { hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23" })

export function createBliSolverApp(backend, { open = openArtifact, exit = () => {}, trace = () => {} } = {}) {
  let screen = "home"
  let kind = "atlas"
  let frame
  let pending = ""
  let message = ""
  let error = false
  let advanced = false
  let formHighlight = ""
  let edited
  let editValue = ""
  const drafts = Object.fromEntries(Object.entries(workflows).map(([name, workflow]) => [name, { ...workflow.defaults }]))
  let result
  let pendingStart
  let noticeReturn
  let noticeText
  let recent = []
  let jobsRequest
  let filter = "all"
  let query = ""
  let searching = false
  let job
  let details
  let detailTab = "summary"
  let detailBusy = false
  let eventCursor = null
  let eventFeed = []
  let eventsComplete = false
  let detailEpoch = 0
  let checkedAt = ""
  let observedStatus

  const redraw = () => frame?.redraw()
  const feedback = (value, failed = false) => {
    message = clean(value)
    error = failed
    redraw()
  }
  const goto = next => {
    if (screen === "jobs" && next !== "jobs") jobsRequest = undefined
    if (screen === "detail" || screen === "confirm-stop") {
      if (next !== "detail" && next !== "confirm-stop") detailEpoch += 1
    }
    if (screen !== next) trace("screen", { screen: next })
    screen = next
    feedback("")
  }
  const busy = async (label, action) => {
    if (pending) return
    pending = label
    feedback(label + "…")
    try {
      await action()
    } catch (err) {
      feedback(err.message, true)
    } finally {
      pending = ""
      redraw()
    }
  }
  const saveField = value => {
    drafts[kind][edited.key] = value
    goto("form")
  }
  const showJobs = async (keepFilter = false) => {
    if (jobsRequest) return
    if (!keepFilter) { filter = "all"; query = "" }
    searching = false
    goto("jobs")
    const request = jobsRequest = Symbol()
    feedback("Loading recent jobs…")
    try {
      const payload = await backend.job("list")
      if (request !== jobsRequest) return
      if (payload.status === "failed") throw new Error(problems(payload.error).join(" "))
      recent = payload.jobs
      feedback(recent.length ? "" : "No saved jobs yet. Start one from Home.")
    } catch (err) {
      if (request === jobsRequest) feedback(err.message, true)
    } finally {
      if (request === jobsRequest) jobsRequest = undefined
    }
  }
  const setDetail = selected => {
    job = selected
    detailEpoch += 1
    detailBusy = false
    details = null
    eventCursor = null
    eventFeed = []
    eventsComplete = false
    checkedAt = ""
    observedStatus = undefined
    detailTab = job.kind === "live" ? "events" : "summary"
    goto("detail")
    void refresh()
  }
  const startJob = async command => {
    result = await backend.job(command.job, command.request)
    if (result.job_id) setDetail({ id: result.job_id, kind })
    else feedback(problems(result.error).join(" ") || "Could not create job.", true)
  }
  const execute = action => {
    let command
    try {
      command = commandFor(kind, drafts[kind], action)
    } catch (err) {
      feedback(err.message, true)
      return
    }
    return busy(action === "preview" ? workflows[kind].preview : workflows[kind].start, async () => {
      if (command.cli) {
        result = await backend.cli(command.cli)
        goto("preview")
      } else if (command.plan) {
        const plan = await backend.cli(command.plan)
        if (plan.status !== "planned") {
          result = plan
          goto("preview")
        } else {
          const start = { ...command, request: { ...command.request, manifest: plan.manifest } }
          if (plan.manifest.backend === "dashscope") {
            pendingStart = start
            goto("confirm-songcut")
          } else {
            await startJob(start)
          }
        }
      } else {
        await startJob(command)
      }
    })
  }
  const chooseHome = value => {
    if (pending) return
    if (value === "jobs") return void showJobs()
    if (value === "doctor") {
      result = null
      goto("doctor")
      return void busy("Checking runtime", async () => {
        result = await backend.cli(["doctor", "--json"])
        feedback("")
      })
    }
    kind = value
    formHighlight = ""
    advanced = false
    goto("form")
  }
  const selectForm = value => {
    if (pending) return
    if (value === "action:preview") return void execute("preview")
    if (value === "action:start") return void execute("start")
    if (value === "action:advanced") {
      advanced = !advanced
      if (advanced) formHighlight = workflows[kind].advanced[0].key
      goto("form")
      return
    }
    edited = fieldsFor(kind, drafts[kind], advanced).find(field => field.key === value)
    if (!edited) return
    editValue = drafts[kind][value] ?? ""
    goto("edit")
  }
  const stopLive = () => {
    if (!active.has(details?.status) || job.kind !== "live") return goto("detail")
    return busy("Requesting graceful stop", async () => {
      const state = await backend.job("live-stop", { job_id: job.id })
      if (state.status === "failed" && !state.job_id) {
        feedback(problems(state.error).join(" "), true)
      } else {
        detailEpoch += 1
        detailBusy = false
        details = state
        goto("detail")
        void refresh()
      }
    })
  }
  async function refresh() {
    if (!job || detailBusy || (screen !== "detail" && screen !== "confirm-stop")) return
    if (details && !active.has(details.status) && (job.kind !== "live" || eventsComplete)) return
    detailBusy = true
    const epoch = detailEpoch
    const target = job
    try {
      const next = await backend.job(target.kind + "-get", { job_id: target.id })
      if (epoch !== detailEpoch) return
      if (next.bridge_error) {
        throw new Error(problems(next.error).join(" ") || "Could not refresh the current job.")
      }
      details = next
      if (next.status !== observedStatus) {
        observedStatus = next.status
        trace("job", { kind: target.kind, jobId: target.id, status: next.status })
      }
      if (target.kind === "live" && next.status === "unknown") eventsComplete = true
      if (target.kind === "live" && !eventsComplete && next.status !== "unknown") {
        const page = await backend.job("live-events", { job_id: target.id, cursor: eventCursor })
        if (epoch !== detailEpoch) return
        if (!Array.isArray(page.events)) throw new Error(problems(page.error).join(" ") || "Could not read the event journal.")
        if (page.journal_truncated) details.journal_truncated = true
        if (page.events.length) eventFeed = [...eventFeed, ...page.events.map(eventLine)].slice(-400)
        eventCursor = page.next_cursor
        eventsComplete = page.eof
      }
      checkedAt = checkTime.format(new Date())
      if (error && !pending) feedback("")
    } catch (err) {
      if (epoch === detailEpoch) feedback(err.message, true)
    } finally {
      if (epoch === detailEpoch) detailBusy = false
      redraw()
    }
  }

  function list(id, items, onValueChange, rect, extra = {}) {
    menu(frame, id, items, onValueChange, rect, extra)
  }

  function lines(id, content, rect, tail = false) {
    const wrapped = content.flatMap(line => wrap(clean(line), Math.max(1, rect.columns - 2)))
    ScrollArea.Root(frame, {
      id, lines: wrapped, stickToEnd: tail,
      ...(tail ? { defaultOffset: Math.max(0, wrapped.length - rect.rows) } : {}),
    }, root => ScrollArea.Viewport(root, rect, viewport => {
      const offset = viewport.api.offset()
      for (const [index, line] of wrapped.slice(offset, offset + viewport.rect.rows).entries()) {
        text(frame, viewport.rect.x, viewport.rect.y + index, line, bodyStyle, viewport.rect)
      }
    }))
  }

  function header(title, subtitle, guide, layout = {}) {
    return panel(frame, {
      title: "BliSolver  /  " + title, subtitle, guide, message: screen === "notice" ? "" : message,
      error: error && screen !== "notice", ...layout,
    })
  }

  function view(nextFrame) {
    frame = nextFrame
    const { columns, rows } = frame.rect
    prepareFrame(frame)
    if (columns < 44 || rows < 12) {
      text(frame, 0, 0, "BliSolver needs at least 44 × 12 cells.", frame.theme.heading, frame.rect)
      text(frame, 0, 1, "Resize the terminal, or Ctrl+C to exit.", frame.theme.muted, frame.rect)
      return
    }
    if (screen === "home") {
      const body = header("Media workbench", "Choose a workflow or reopen a saved job.", "↑↓ Choose  Enter Open  Q Quit", { home: true, bodyRows: 8 })
      list("home", homeItems, chooseHome, body)
    } else if (screen === "form") {
      const flow = workflows[kind]
      const values = drafts[kind]
      const items = fieldsFor(kind, values, advanced).map(field => ({
        value: field.key,
        label: field.label,
        group: flow.advanced?.includes(field) ? "Processing" : "Input",
        keepEnd: !field.options,
        meta: field.options?.find(([key]) => key === (values[field.key] ?? ""))?.[1] ||
          values[field.key] || (field.options ? "No" : "—"),
      }))
      if (flow.advanced) items.push({ value: "action:advanced", label: advanced ? "Hide advanced options" : "Advanced options", group: "Actions" })
      items.push({ value: "action:preview", label: flow.preview, group: "Actions", meta: "F5" },
        { value: "action:start", label: flow.start, group: "Actions", meta: "F6" })
      const body = header(flow.title, flow.description, "↑↓ Choose  Enter Edit/Run  F5 Preview  F6 Run  Esc Back",
        { bodyRows: Math.min(items.length + 3, 22) })
      list("form-" + kind, items, selectForm, body, {
        highlighted: items.some(item => item.value === formHighlight) ? formHighlight : items[0].value,
        onHighlight: value => { formHighlight = value },
      })
    } else if (screen === "edit") {
      const body = header(edited.label, edited.hint,
        edited.options ? "↑↓ Choose  Enter Save  Esc Cancel" : "Enter Save  Esc Cancel",
        { maxWidth: 60, bodyRows: (edited.options?.length ?? 1) + 1 })
      if (edited.options) {
        const selected = edited.options.some(([key]) => key === editValue) ? editValue : edited.options[0][0]
        list("edit-" + edited.key, edited.options.map(([value, label]) => ({
          value, label, checked: value === selected, meta: value === selected ? "Current" : "",
        })), saveField, body, {
          defaultHighlighted: selected,
        })
      } else {
        Input.Root(frame, {
          id: "edit-" + edited.key, value: editValue,
          placeholder: "Type or paste; leave empty to clear",
          onValueChange: value => { editValue = value }, onSubmit: saveField,
        }, input => Input.Field(input, inputSurface(frame, { ...body, rows: 1 })))
      }
    } else if (screen === "preview") {
      const failed = result.status === "failed"
      const body = header(workflows[kind].preview, failed ? "The request needs attention." :
        "Review the result before starting a job.", "↑↓ Scroll  F6 Run  Esc Back")
      lines("preview", probeLines(kind, result), body)
    } else if (screen === "jobs") {
      const shown = recent.filter(item => (filter === "all" || filter === item.kind) &&
        [item.title, item.job_id, workflows[item.kind].title, statusLabel(item.status), item.room_id && "Room " + item.room_id]
          .join(" ").toLowerCase().includes(query.trim().toLowerCase()))
      const groups = new Set(shown.map(item => item.kind))
      const showSearch = searching || query
      const body = header("Recent jobs", "Latest 100 saved jobs · " + (workflows[filter]?.title ?? "All workflows"),
        searching ? "Enter Apply  Tab Results  Esc Clear" :
          "↑↓ Choose  Enter Inspect  / Search  F Filter  R Refresh  " + (query ? "Esc Clear" : "Esc Home"),
        { maxWidth: 98, bodyRows: Math.max(7, Math.min(shown.length + groups.size + (showSearch ? 2 : 0), 24)) })
      const byKey = new Map()
      for (const group of groups) {
        for (const item of shown.filter(item => item.kind === group)) byKey.set(item.kind + "-" + item.job_id, item)
      }
      if (showSearch) {
        const searchRect = inputSurface(frame, { ...body, rows: 1 })
        if (searching) {
          Input.Root(frame, { id: "job-query", value: query, placeholder: "Search jobs by title, status or ID",
            onValueChange: value => { query = value }, onSubmit: () => { searching = false } },
          input => Input.Field(input, searchRect))
        } else {
          text(frame, searchRect.x, searchRect.y, query, theme.muted, searchRect)
        }
      }
      const rows = [...byKey].map(([value, item]) => ({
        value, group: workflows[item.kind].title, label: item.title || item.job_id.slice(0, 8),
        meta: [item.status && statusLabel(item.status), item.job_id.slice(0, 8)].filter(Boolean).join("  ·  "),
        tone: statusColor(item.status),
      }))
      const listArea = showSearch ? { ...body, y: body.y + 2, rows: body.rows - 2 } : body
      if (rows.length) {
        list(searching ? "job-matches" : "jobs", rows, value => {
          const item = byKey.get(value)
          if (!pending && item) setDetail({ kind: item.kind, id: item.job_id, fromList: true })
        }, listArea)
      } else if (query) {
        text(frame, listArea.x, listArea.y, "No jobs match this search.", theme.muted)
      }
    } else if (screen === "detail") {
      const subtitle = [statusLabel(details?.status), job.id.slice(0, 8), detailTab,
        checkedAt && "Checked " + checkedAt].filter(Boolean).join(" · ")
      const guide = detailTab === "artifacts" ? "Enter Open  Ctrl+Y Copy path  Esc Back  Ctrl+S Summary"
        : (job.kind === "live" ? "Esc Back  Ctrl+S Summary  Ctrl+E Events  Ctrl+A Files  Ctrl+L Log" +
          (active.has(details?.status) && details.status !== "stopping" ? "  X Stop" : "")
          : "Esc Back  Ctrl+S Summary  Ctrl+L Log  Ctrl+A Files")
      const panelBody = header(workflows[job.kind].title, subtitle, guide, { maxWidth: 100, tone: statusColor(details?.status) })
      const tabs = [["summary", "Summary"], ...(job.kind === "live" ? [["events", "Events"]] : []),
        ["log", "Log"], ["artifacts", "Files"]]
      const body = sectionTabs(frame, panelBody, tabs, detailTab)
      if (detailTab === "events") {
        lines("events-" + job.id, eventFeed.length ? eventFeed : [
          active.has(details?.status) ? "Waiting for events." : "No event records reported.",
          ...problems(details?.error),
        ], body, true)
      } else if (detailTab === "log") {
        lines("log-" + job.id, details?.log ? details.log.split("\n") : ["No progress log yet."], body, true)
      } else if (detailTab === "artifacts") {
        const outputs = artifacts(job.kind, details)
        if (outputs.length) {
          list("artifacts", outputs.map(item => ({ value: item.path, label: item.label + "  ·  " + item.path })),
            path => void busy("Opening artifact", async () => { await open(path); feedback("Opened artifact.") }),
            { ...body, rows: Math.max(1, body.rows - 3) }, { onHighlight: path => { job.artifact = path } })
          if (!outputs.some(item => item.path === job.artifact)) job.artifact = outputs[0].path
          if (body.rows >= 4) wrap(clean(job.artifact), body.columns).slice(0, 2).forEach((line, index) =>
            text(frame, body.x, body.y + body.rows - 2 + index, line, theme.muted, body))
        } else {
          text(frame, body.x, body.y, "No output files have been reported yet.", theme.muted, body)
        }
      } else lines("summary", jobLines(job, details), body)
    } else if (screen === "confirm-stop") {
      const body = header("Stop capture?", "The worker will drain accepted events and retain available output.",
        "↑↓ Choose  Enter Confirm  Esc Back", { maxWidth: 68, bodyRows: 3 })
      list("stop", [{ value: "back", label: "Keep capturing" }, { value: "stop", label: "Stop capture" }],
        value => value === "back" ? goto("detail") : void stopLive(), body)
    } else if (screen === "confirm-songcut") {
      const { cloud, clips } = pendingStart.request.manifest
      const body = header("Run paid songcut?", "Estimated spend limit " + cloud.budget_cny + " CNY · " +
        (clips?.length ?? 0) + " clip(s).",
        "↑↓ Choose  Enter Confirm  Esc Back", { maxWidth: 68, bodyRows: 3 })
      list("paid-songcut", [{ value: "back", label: "Go back" }, { value: "run", label: "Start with DashScope" }],
        value => value === "back" ? goto("form") : void busy("Starting songcut", () => startJob(pendingStart)), body)
    } else if (screen === "notice") {
      const body = header("Request details", "Use the message below to resolve the problem.", "↑↓ Scroll  Esc Back")
      lines("notice", noticeText.split("\n"), body)
    } else if (screen === "doctor") {
      const body = header("Doctor", result ? statusLabel(result.status) :
        error ? "Runtime check failed" : "Checking local dependencies…", "↑↓ Scroll  R Run again  Esc Home")
      lines("doctor", (result?.checks ?? []).flatMap(check => [
        "[" + check.stage + "] " + check.name + " · " + statusLabel(check.status),
        "  " + check.detail,
      ]), body)
    }
  }

  function keys(key) {
    if (pending) return key.name === "escape" || matchesShortcut(key, "ctrl+c") || key.name === "enter"
    if (key.name === "f1" && error && screen !== "notice") {
      noticeReturn = screen
      noticeText = message
      // Preserve the active monitor and resume its current state when the message is closed.
      if (screen === "jobs") jobsRequest = undefined
      trace("screen", { screen: "notice" })
      screen = "notice"
      redraw()
      return true
    }
    if (key.name === "escape") {
      if (screen === "home") exit()
      else if (["edit", "preview"].includes(screen)) goto("form")
      else if (screen === "confirm-songcut") goto("form")
      else if (screen === "notice") goto(noticeReturn)
      else if (screen === "confirm-stop") goto("detail")
      else if (screen === "detail" && job.fromList) void showJobs(true)
      else if (screen === "detail") goto("form")
      else if (screen === "jobs" && (searching || query)) { searching = false; query = ""; redraw() }
      else goto("home")
      return true
    }
    if (screen === "home" && key.text === "q") { exit(); return true }
    if (["form", "preview"].includes(screen) && matchesShortcut(key, "f6")) {
      void execute("start")
      return true
    }
    if (screen === "form" && matchesShortcut(key, "f5")) {
      void execute("preview")
      return true
    }
    if (screen === "jobs" && !searching && key.text === "/") {
      searching = true
      redraw()
      return true
    }
    if (screen === "jobs" && !searching && key.text === "f") {
      filter = jobKinds[(jobKinds.indexOf(filter) + 1) % jobKinds.length]
      redraw()
      return true
    }
    if (screen === "jobs" && !searching && key.text === "r") { void showJobs(true); return true }
    if (screen === "doctor" && key.text === "r") { chooseHome("doctor"); return true }
    if (screen === "detail") {
      const live = job.kind === "live"
      if (key.text === "x" && live && active.has(details?.status) && details.status !== "stopping") {
        goto("confirm-stop")
        return true
      }
      if (matchesShortcut(key, "ctrl+y") && detailTab === "artifacts" && job.artifact) {
        frame.copy(job.artifact)
        feedback("Artifact path copied.")
        return true
      }
      const tabs = [["ctrl+s", "summary"], ["ctrl+a", "artifacts"], ["ctrl+l", "log"],
        ...(live ? [["ctrl+e", "events"]] : [])]
      const target = tabs.find(([shortcut]) => matchesShortcut(key, shortcut))?.[1]
      if (target) {
        detailTab = target
        feedback("")
        return true
      }
    }
    return false
  }

  return { options: { view, keys, mouse: true, theme }, refresh }
}
