import { execFile } from "node:child_process"
import { stat } from "node:fs/promises"
import { isAbsolute } from "node:path"
import { clean } from "./backend.mjs"

export const active = new Set(["running", "starting", "waiting", "capturing", "stopping"])
const labels = {
  done: "Complete", complete: "Complete", partial: "Partial result",
  failed: "Failed", unknown: "Not found", stopped: "Stopped", running: "Running",
  starting: "Starting", waiting: "Waiting for stream", capturing: "Capturing",
  stopping: "Stopping", planned: "Plan ready", error: "Blocked", warn: "Warnings", ok: "Ready",
}
export const statusLabel = status => labels[status] ?? clean(status || "Loading")

export function problems(error) {
  if (!error) return []
  if (Array.isArray(error)) return error.map(item => clean(item.message ?? item))
  return clean(error).split("\n")
}

export function probeLines(kind, value) {
  if (value.status === "failed") return problems(value.error)
  if (kind === "live") return [
    value.title || "(room title unavailable)",
    "Room " + (value.real_room_id ?? value.room_id),
    value.is_live === true ? "Live now" : value.is_live === false ? "Offline" : "Stream status unknown",
    ...(value.warning ? [value.warning] : []),
  ]
  if (kind === "atlas") return [
    value.title || value.id || "(video title unavailable)",
    [value.platform, value.uploader].filter(Boolean).join(" · "),
    value.duration_s == null ? "Duration unknown" : "Duration " + value.duration_s + " seconds",
    "Parts " + (value.parts ?? "unknown"),
    "Captions " + (value.subtitle_status ?? "unknown"),
    ...(value.available_subtitles ?? []).map(s => "  " + [s.code, s.title, s.source].filter(Boolean).join(" · ")),
    ...(value.warnings ?? []).map(warning => warning.message ?? warning.detail ?? warning.code ?? warning),
  ]
  const manifest = value.manifest ?? {}
  return [
    (manifest.clips?.length ?? 0) + " clip(s) · " + (manifest.backend ?? "unknown") + " lyrics backend",
    ...(manifest.backend === "dashscope" ? ["Estimated spend limit " + manifest.cloud?.budget_cny + " CNY"] : []),
    ...(manifest.clips ?? []).map(clip => clip.id + " · " + clip.start + "s → " + (clip.end ?? "end")),
    "", value.note ?? "The plan only validates inputs.",
  ]
}

export function jobLines(job, data) {
  const result = data ?? {}
  const lines = ["Job " + job.id, statusLabel(result.status), ...problems(result.error)]
  if (result.title) lines.push(result.title)
  if (result.room_id) lines.push("Room " + result.room_id + (result.room?.title ? " · " + result.room.title : ""))
  if (result.summary) {
    const summary = result.summary
    lines.push("Comments " + (summary.total_danmaku_count ?? "—"),
      "Duration " + (summary.duration_s ?? "—") + " seconds",
      "Events dropped " + (summary.dropped_event_count ?? "—"))
  }
  for (const part of result.parts ?? []) {
    lines.push("Part " + part.part + " · " + (part.ok ? "Complete" : "Failed"), ...problems(part.error))
  }
  for (const clip of result.clips ?? []) {
    lines.push(clip.id + " · " + statusLabel(clip.status) +
      (clip.lyrics_lrc && clip.review_status === "draft" ? " · draft lyrics" : ""), ...problems(clip.error))
    if (clip.issues?.includes("no_live_lyrics")) lines.push("  Audio complete · no live lyrics generated")
    for (const issue of clip.issues ?? []) {
      if (issue !== "no_live_lyrics") lines.push("  QC · " + issue.replaceAll("_", " "))
    }
  }
  if (result.budget?.settled_estimate_cny !== undefined) {
    lines.push("Estimated spend " + result.budget.settled_estimate_cny + " CNY",
      "Reserved " + result.budget.reserved_cny + " · Limit " + result.budget.limit_cny + " CNY")
    if (result.budget.blocked) lines.push("Budget limit reached.")
  }
  if (result.output) lines.push("Output " + result.output)
  if (job.kind === "live" && result.journal_truncated) lines.push("Journal ended with an incomplete line.")
  return lines
}

export function eventLine(event) {
  const type = event.type ?? event.event_type ?? event.kind ?? "event"
  const user = event.username ?? event.user_name ?? event.uname ?? event.sender?.name ?? event.user?.name
  let body = event.msg ?? event.text ?? event.content ?? event.message ?? event.gift_name ?? event.action
  if (type === "gift" && event.num) body = (body || "Gift") + " ×" + event.num
  if (type === "guard") body = "Guard level " + event.guard_level + " · " + event.num + " " + event.unit
  if (type === "super_chat" && event.price !== undefined) body = "¥" + event.price + " " + (body || "")
  const at = event.timestamp ?? event.received_at ?? event.time
  const clock = typeof at === "number" && Number.isFinite(at) ? new Date(at * 1000).toLocaleTimeString() :
    typeof at === "string" && at.includes("T") ? at.slice(11, 19) : ""
  return [clock, type, user, body].filter(v => typeof v === "string" && v).join("  ").replace(/[\n\r\t]+/g, " ")
}

export function artifacts(kind, result) {
  if (!result) return []
  const entries = []
  const add = (label, path) => {
    if (typeof path === "string" && path && !entries.some(row => row.path === path)) {
      entries.push({ label, path })
    }
  }
  if (kind === "atlas") {
    for (const part of result.parts ?? []) {
      add("Part " + part.part + " · Atlas JSON", part.bundle_json)
      add("Part " + part.part + " · Atlas Markdown", part.bundle_md)
      add("Part " + part.part + " · Bundle folder", part.bundle_dir)
    }
  } else if (kind === "live") {
    add("Event journal", result.events_jsonl)
    add("Session JSON", result.bundle_json)
    add("Session Markdown", result.bundle_md)
    add("Session folder", result.bundle_dir)
  } else {
    for (const clip of result.clips ?? []) {
      add(clip.id + " · Audio", clip.audio)
      add(clip.id + " · Draft lyrics", clip.lyrics_lrc)
      add(clip.id + " · Receipt", clip.bundle_json)
      add(clip.id + " · Partial artifacts", clip.artifact_dir)
    }
    add("Output folder", result.output)
  }
  return entries
}

export async function openArtifact(path) {
  if (!isAbsolute(path)) throw new Error("BliSolver did not report an absolute artifact path.")
  const info = await stat(path)
  if (!info.isDirectory() && !/\.(?:jsonl?|md|mp3|flac|wav|ogg|m4a|aac|lrc|txt)$/i.test(path)) {
    throw new Error("Use Copy path to access this type of artifact.")
  }
  const opener = { darwin: "open", win32: "explorer.exe" }[process.platform] ?? "xdg-open"
  await new Promise((done, fail) => {
    execFile(opener, [path], { windowsHide: true, timeout: 10000 }, error => {
      if (error && !(process.platform === "win32" && error.code === 1)) {
        fail(new Error("Could not open the artifact. Use Copy path to open it manually."))
      } else done()
    })
  })
}
