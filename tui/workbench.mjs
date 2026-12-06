import { Listbox, center, defaultTheme, paint, scrollIntoView, text, truncate, widthOf, wrap } from "tui"
import { clean } from "./backend.mjs"

const colors = {
  base: "#080808", surface: "#202020", inset: "#292929", line: "#353535",
  ink: "#eeeeee", muted: "#999999", accent: "#7699fe", selection: "#23344b",
  selectedMeta: "#aabbd5", green: "#add69c", red: "#f49796", amber: "#fab283",
}

export const theme = {
  ...defaultTheme,
  primary: { fg: colors.accent, bold: true },
  heading: { fg: colors.ink, bg: colors.surface, bold: true },
  muted: { fg: colors.muted, bg: colors.surface },
  highlight: { fg: colors.ink, bg: colors.selection, bold: true },
  success: { fg: colors.green, bg: colors.surface },
  destructive: { fg: colors.red, bg: colors.surface, bold: true },
  border: { fg: colors.line, bg: colors.surface },
}

export const bodyStyle = { fg: colors.ink, bg: colors.surface }

const logo = [
  ["█▀▄ █   ▀", "█▀▀ █▀█ █   █ █ █▀▀ █▀█"],
  ["█▀▄ █   █", "▀▀█ █ █ █   ▀▄▀ █▀▀ █▀▄"],
  ["▀▀  ▀▀▀ ▀", "▀▀▀ ▀▀▀ ▀▀▀  ▀  ▀▀▀ ▀ ▀"],
]

const cell = (rect, y) => ({ ...rect, y, rows: 1 })
const singleLine = value => clean(value).replace(/[\r\n\t]+/g, " ")

function write(frame, rect, x, value, style) {
  const line = truncate(singleLine(value), Math.max(0, rect.x + rect.columns - x))
  text(frame, x, rect.y, line, style, rect)
}

function menuMeta(row, columns) {
  const value = singleLine(row.meta ?? "")
  if (!row.keepEnd || widthOf(value) <= columns) return truncate(value, columns)
  const characters = Array.from(value)
  let index = characters.length
  let width = 1
  while (index && width + widthOf(characters[index - 1]) <= columns) {
    width += widthOf(characters[--index])
  }
  return "…" + characters.slice(index).join("")
}

export function prepareFrame(frame) {
  paint(frame, frame.rect, { bg: colors.base })
}

export function statusColor(status) {
  if (["done", "complete", "ok"].includes(status)) return colors.green
  if (["failed", "error"].includes(status)) return colors.red
  if (["partial", "warn", "running", "starting", "waiting", "capturing", "stopping"].includes(status)) return colors.amber
  return colors.muted
}

export function panel(frame, { title, subtitle = "", guide, maxWidth = 76, bodyRows = 20, home = false,
  message = "", error = false, tone } = {}) {
  const { columns, rows } = frame.rect
  const width = Math.min(maxWidth, columns - (columns < 60 ? 4 : 10))
  const footer = wrap(guide, width - 2).slice(0, 2)
  const subtitles = wrap(singleLine(subtitle), width - 6).slice(0, 2)
  const extraLine = Math.max(0, subtitles.length - 1)
  const markRows = home && rows >= 20 ? 5 : 0
  const height = Math.min(bodyRows + 5 + extraLine, rows - footer.length - markRows - 1)
  const rect = center(frame.rect, width, height + markRows + footer.length + 1)
  const top = rect.y + markRows
  const surface = { x: rect.x, y: top, columns: width, rows: height }
  const inner = { x: rect.x + 3, y: top, columns: width - 6, rows: height }
  paint(frame, surface, { bg: colors.surface })
  paint(frame, { ...surface, columns: 1 }, { bg: colors.inset })
  for (let row = home ? 0 : 1; row < (home ? height : Math.min(4, height)); row++) {
    text(frame, rect.x, top + row, "┃", { fg: colors.accent, bg: colors.surface })
  }
  if (!process.env.NO_COLOR) {
    text(frame, surface.x, top + height, "▀".repeat(width), { fg: colors.surface, bg: colors.base })
  }

  if (markRows) {
    const start = Math.floor((columns - widthOf(logo[0].join(" "))) / 2)
    logo.forEach(([prefix, suffix], index) => {
      text(frame, start, rect.y + index, prefix, { fg: colors.muted, bg: colors.base })
      text(frame, start + widthOf(prefix) + 1, rect.y + index, suffix, { fg: colors.ink, bg: colors.base })
    })
  }
  write(frame, cell(inner, top + 1), inner.x, title, theme.heading)
  subtitles.forEach((line, index) => {
    write(frame, cell(inner, top + 2 + index), inner.x, line, { ...theme.muted, fg: tone ?? colors.muted })
  })
  if (message) {
    const line = error ? truncate(singleLine(message), inner.columns - 13) + "  F1 Details" : message
    write(frame, cell(inner, top + height - 1), inner.x, line, error ? theme.destructive : theme.primary)
  }
  footer.forEach((line, index) => {
    const y = top + height + index + 1
    const rect = { x: surface.x + 1, y, columns: width - 2, rows: 1 }
    let x = rect.x + rect.columns - widthOf(line)
    const tokens = line.split(/(Ctrl\+[A-Z]|F[1-9]|Enter|Esc|↑↓|Tab|\/|\b[QFRX]\b)/)
    for (const [position, token] of tokens.entries()) {
      text(frame, x, y, token, { fg: position % 2 ? colors.ink : colors.muted, bg: colors.base,
        bold: position % 2 === 1 }, rect)
      x += widthOf(token)
    }
  })
  return { ...inner, y: top + 4 + extraLine, rows: Math.max(1, height - 5 - extraLine) }
}

export function inputSurface(frame, rect) {
  paint(frame, rect, { bg: colors.inset })
  text(frame, rect.x, rect.y, "›", { fg: colors.accent, bg: colors.inset, bold: true })
  return { ...rect, x: rect.x + 2, columns: rect.columns - 3 }
}

export function sectionTabs(frame, rect, tabs, selected) {
  let x = rect.x
  for (const [id, title] of tabs) {
    const active = id === selected
    text(frame, x, rect.y, ` ${title} `, active ? theme.highlight : theme.muted, rect)
    x += widthOf(title) + 3
  }
  return { ...rect, y: rect.y + 1, rows: Math.max(1, rect.rows - 1) }
}

export function menu(frame, id, items, choose, rect, options = {}) {
  Listbox.Root(frame, { id, items, onValueChange: choose, ...options }, root => {
    Listbox.Content(root, rect, content => {
      const rows = []
      let group
      for (const item of items) {
        if (item.group && item.group !== group) rows.push({ heading: item.group })
        group = item.group
        rows.push(item)
      }
      const at = content.api.current()
      const selected = Math.max(0, rows.findIndex(row => row.value === at))
      content.state.offset = selected <= 1 ? 0 : scrollIntoView(content.state.offset, selected, rect.rows, rows.length)
      for (const [index, row] of rows.slice(content.state.offset, content.state.offset + rect.rows).entries()) {
        const area = cell(rect, rect.y + index)
        if (row.heading) {
          write(frame, area, area.x + 1, row.heading, { ...theme.muted, bold: true })
          continue
        }
        Listbox.Item(content, area, item => {
          const focused = item.focusWithin && at === row.value
          const hover = frame.pointer.y === area.y && frame.pointer.x >= area.x && frame.pointer.x < area.x + area.columns
          const bg = focused ? colors.selection : hover ? colors.inset : colors.surface
          const meta = area.columns >= 28 ? menuMeta(row, Math.floor(area.columns * 0.42)) : ""
          const metaWidth = widthOf(meta)
          const inverse = focused && Boolean(process.env.NO_COLOR)
          paint(frame, area, { bg, inverse })
          const marker = focused ? (inverse ? "›" : "┃") : row.checked ? "✓" : row.group ? "·" : " "
          text(frame, area.x + (focused ? 0 : 1), area.y, marker, { fg: colors.accent, bg, inverse })
          const label = truncate(singleLine(row.label), Math.max(1, area.columns - 5 - (metaWidth ? metaWidth + 2 : 0)))
          text(frame, area.x + 3, area.y, label, { fg: colors.ink, bg, inverse, bold: focused }, area)
          if (meta) text(frame, area.x + area.columns - metaWidth - 1, area.y, meta,
            { fg: focused ? colors.selectedMeta : row.tone ?? colors.muted, bg, inverse }, area)
        }, row)
      }
    })
  })
}
