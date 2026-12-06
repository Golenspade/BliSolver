const yes = [["off", "No"], ["on", "Yes"]]
const field = (key, label, hint, options) => ({ key, label, hint, options })
const toggle = (key, label, hint) => field(key, label, hint, yes)

const source = field("source", "Video URL or ID", "Paste a Bilibili or YouTube link, or a BV/AV ID.")
const output = field("output", "Output directory", "Leave empty to use the configured output location.")
const language = field("language", "Spoken language", "Optional language hint, such as zh, ja or en.")
const part = field("part", "Part", "Enter a positive part number or leave empty to use the URL's part.")

export const workflows = {
  atlas: {
    title: "Video to Atlas",
    description: "Probe a video and build Atlas transcript and context bundles.",
    defaults: { transcription: "auto", vision: "off", frameImages: "off", all: "off", ocr: "off" },
    fields: [
      source, part, toggle("all", "All parts", "Process each part independently."), output,
    ],
    advanced: [
      field("transcription", "Transcription", "Auto checks captions before falling back to local Whisper.",
        [["auto", "Auto"], ["whisper", "Force local Whisper"]]),
      language, toggle("robust", "Robust Whisper", "Disable conditioning on previous text during local ASR."),
      toggle("vision", "Visual captions", "Analyze frames with the configured vision model."),
      toggle("frameImages", "Include frame images", "Save frame PNG files in the Atlas bundle."),
      field("dedup", "Frame similarity threshold", "Optional pHash distance from 0 to 64."),
      field("ocr", "Burned-in captions", "Adds a parallel OCR track. Requires the OCR runtime.",
        [["off", "Off"], ["auto", "Detect and OCR"], ["force", "Always OCR"]]),
      toggle("danmaku", "Audience comments", "Include the Bilibili audience comment track."),
      toggle("interactions", "Polls and ratings", "Add Bilibili interaction aggregates."),
    ],
    preview: "Probe video",
    start: "Build Atlas bundle",
  },
  live: {
    title: "Bilibili live capture",
    description: "Capture incoming comments, gifts and other live room events.",
    defaults: { wait: "off" },
    fields: [
      field("room", "Room ID or URL", "Paste a positive room ID or a live.bilibili.com room link."),
      toggle("wait", "Wait for stream", "Keep waiting when the room is offline."),
      field("duration", "Capture duration (seconds)", "Leave empty to capture until the stream or job ends."),
      field("waitTimeout", "Wait timeout (seconds)", "Optional. Requires Wait for stream."),
      output,
    ],
    preview: "Probe room",
    start: "Start capture",
  },
  songcut: {
    title: "Songcut",
    description: "Cut audio and optionally produce draft lyrics.",
    defaults: { input: "single", backend: "default", normalization: "default", upload: "default", lookup: "default" },
    fields: [
      field("input", "Input type", "Use one source or load a JSON manifest for multiple clips.",
        [["single", "Single clip"], ["manifest", "Batch manifest"]]),
      field("source", "Local media or video URL", "Enter a local file path, video URL, BV or AV ID."),
      field("manifest", "Manifest file path", "Paths inside the manifest resolve relative to its file."),
      field("start", "Start (seconds)", "Leave empty to start at the beginning."),
      field("end", "End (seconds)", "Exclusive end. Leave empty to cut to the end."),
      field("backend", "Lyrics backend", "The default for a new single clip is audio only.",
        [["default", "Use default"], ["none", "Audio only"], ["whisper", "Local Whisper"], ["dashscope", "DashScope (paid)"]]),
      output,
    ],
    advanced: [
      field("clipId", "Clip ID", "Optional. Use letters, digits, underscores or dashes."),
      field("title", "Song title", "Optional name for the clip and reference lookup."),
      part, language,
      field("normalization", "Audio mastering", "Preserve the audio or enable dynamic mastering.",
        [["default", "Use default"], ["preserve", "Preserve"], ["dynamic", "Dynamic"]]),
      field("referenceAudio", "Reference audio file", "Optional existing recording to compare. Use a manifest for several files."),
      field("referenceLyrics", "Reference lyrics file", "Optional local UTF-8 text, kept separate from sung lyrics."),
      field("lookup", "Search for reference lyrics", "Explicitly enables a network lookup.",
        [["default", "Use default"], ["on", "Yes"]]),
      field("budget", "Cloud budget (CNY)", "DashScope requires a positive estimated spending limit."),
      field("upload", "Cloud upload", "Private S3 is the default. Temporary upload is for development.",
        [["default", "Use default"], ["s3", "Private S3"], ["temporary", "Temporary upload"]]),
      field("workers", "Parallel clips", "Optional. Enter an integer from 1 to 7."),
    ],
    preview: "Validate plan",
    start: "Make songcut",
  },
}

const singleSong = new Set(["source", "start", "end", "clipId", "title", "part", "language", "referenceLyrics"])

export function fieldsFor(kind, values, advanced) {
  const workflow = workflows[kind]
  return [...workflow.fields, ...(advanced ? workflow.advanced ?? [] : [])].filter(({ key }) => {
    if (kind !== "songcut") return true
    return values.input === "manifest" ? !singleSong.has(key) : key !== "manifest"
  })
}

const value = (values, key) => values[key]?.trim() ?? ""
const copy = (args, values, key, flag) => {
  if (value(values, key)) args.push(flag, value(values, key))
}

function number(values, key, label, { min = 0, max = Infinity, integer = false, positive = false } = {}) {
  const raw = value(values, key)
  if (!raw) return undefined
  if (integer && !/^\d+$/.test(raw)) throw new Error(label + " must be a whole number.")
  if (!/^(?:\d+(?:\.\d*)?|\.\d+)$/.test(raw)) throw new Error(label + " must be a number.")
  const parsed = Number(raw)
  if (!Number.isFinite(parsed) || (integer && !Number.isSafeInteger(parsed))
      || parsed < min || parsed > max || (positive && parsed === 0)) {
    throw new Error(label + " is outside the supported range.")
  }
  return parsed
}

function required(values, key, message) {
  const raw = value(values, key)
  if (!raw) throw new Error(message)
  return raw
}

function atlasRequest(values, action) {
  const url = required(values, "source", "Enter a video link or ID first.")
  if (action === "preview") return { cli: ["probe", url] }
  const flags = []
  if (values.all === "on") flags.push("--all-parts")
  else {
    number(values, "part", "Part", { min: 1, integer: true })
    copy(flags, values, "part", "--part")
  }
  if (values.transcription === "whisper") flags.push("--force-whisper")
  if (values.robust === "on") flags.push("--robust")
  if (values.frameImages === "on" && values.vision !== "on") {
    throw new Error("Turn on Visual captions to include frame images.")
  }
  if (values.vision !== "on") flags.push("--no-vision")
  if (values.frameImages !== "on") flags.push("--no-frame-images")
  if (values.ocr !== "off") flags.push("--ocr")
  if (values.ocr === "force") flags.push("--force-ocr")
  if (values.danmaku === "on") flags.push("--danmaku")
  if (values.interactions === "on") flags.push("--interactions")
  number(values, "dedup", "Frame similarity threshold", { max: 64, integer: true })
  copy(flags, values, "dedup", "--dedup-threshold")
  copy(flags, values, "language", "--lang")
  copy(flags, values, "output", "--out")
  return { job: "atlas-start", request: { url, flags } }
}

function liveRequest(values, action) {
  const room = required(values, "room", "Enter a Bilibili room ID or room link first.")
  if (!/^[0-9]+$/.test(room) && !/^https?:\/\/live\.bilibili\.com\/(?:blanc\/)?\d+\/?(?:[?#].*)?$/.test(room)) {
    throw new Error("Use a positive Bilibili room ID or a live.bilibili.com room link.")
  }
  if (/^0+$/.test(room)) throw new Error("Room ID must be positive.")
  if (action === "preview") return { cli: ["live", room, "--probe", "--json"] }
  const wait = values.wait === "on"
  const wait_timeout_s = number(values, "waitTimeout", "Wait timeout", { positive: true })
  if (!wait && wait_timeout_s !== undefined) throw new Error("Turn on Wait for stream to use a wait timeout.")
  return { job: "live-start", request: {
    room, wait, wait_timeout_s, output: value(values, "output") || undefined,
    duration_s: number(values, "duration", "Capture duration", { positive: true }),
  } }
}

function songcutRequest(values, action) {
  const args = []
  const batch = values.input === "manifest"
  if (batch) args.push("--manifest", required(values, "manifest", "Enter a batch manifest file path first."))
  const backend = values.backend
  if (backend !== "default") args.push("--backend", backend)
  if (values.normalization !== "default") args.push("--normalization", values.normalization)
  if (values.upload !== "default") args.push("--upload", values.upload)
  if (values.lookup === "on") args.push("--lookup-lyrics")
  const budget = number(values, "budget", "Cloud budget")
  if (backend === "dashscope" && (budget === 0 || (!batch && budget === undefined))) {
    throw new Error("DashScope requires a positive cloud budget in the form or manifest.")
  }
  number(values, "workers", "Parallel clips", { min: 1, max: 7, integer: true })
  copy(args, values, "budget", "--budget-cny")
  copy(args, values, "workers", "--workers")
  copy(args, values, "output", "--out")
  copy(args, values, "referenceAudio", "--reference-audio")
  args.push("--plan", "--json")
  if (!batch) {
    const start = number(values, "start", "Start time") ?? 0
    const end = number(values, "end", "End time", { positive: true })
    if (end !== undefined && end <= start) throw new Error("End time must be greater than start time.")
    number(values, "part", "Part", { min: 1, integer: true })
    for (const [key, flag] of [
      ["start", "--start"], ["end", "--end"], ["part", "--part"], ["clipId", "--id"],
      ["title", "--title"], ["language", "--lang"], ["referenceLyrics", "--reference-lyrics"],
    ]) copy(args, values, key, flag)
    args.push("--", required(values, "source", "Enter a local media path or video link first."))
  }
  const plan = ["songcut", ...args]
  return action === "preview" ? { cli: plan } : {
    plan, job: "songcut-start", request: { output: value(values, "output") || undefined },
  }
}

const requests = { atlas: atlasRequest, live: liveRequest, songcut: songcutRequest }

export function commandFor(kind, values, action) {
  return requests[kind](values, action)
}
