import type { DayUsage } from "./api/types"
import { money } from "./format"
import { fitted, widthOf } from "./text"

const EIGHTHS = " ▁▂▃▄▅▆▇█"
const WIDEST_DAY = 8
const NARROWEST_DAY = 2
const LABEL_WIDTH = 3

export interface CostChart {
  lines: string[]
  hasUnpricedDays: boolean
}

export function costChart(days: DayUsage[], width: number, height: number): CostChart {
  const amounts = days.map((day) => day.cost.usd ?? "0")
  const highest = amounts.reduce((top, usd) => (Number(usd) > Number(top) ? usd : top), "0")
  const top = Number(highest) > 0 ? money(highest) : ""
  const axis = Math.max(widthOf(top), 1)
  const dayWidth = Math.max(
    NARROWEST_DAY,
    Math.min(WIDEST_DAY, Math.floor((width - axis - 1) / days.length)),
  )
  const line = (label: string, cells: string[]) =>
    fitted(`${fitted(label, axis, "right")} ${cells.join("")}`, width)
  const bar = (character: string) => `${character.repeat(dayWidth - 1)} `

  const levels = Array.from({ length: height }, (_, row) =>
    line(
      row === 0 ? top : "",
      amounts.map((usd) => bar(EIGHTHS[eighthsAt(usd, highest, height, height - 1 - row)] ?? " ")),
    ),
  )
  const base = days.map((day) => bar(day.cost.unpriced_calls > 0 ? "?" : "─"))
  const step = Math.ceil(LABEL_WIDTH / dayWidth)
  const labels = days.flatMap((day, index) =>
    index % step === 0 ? [fitted(day.date.slice(-2), dayWidth * step)] : [],
  )
  return {
    lines: [...levels, line("0", base), line("", labels)],
    hasUnpricedDays: days.some((day) => day.cost.unpriced_calls > 0),
  }
}

function eighthsAt(usd: string, highest: string, height: number, level: number): number {
  const value = Number(usd)
  if (value <= 0) return 0
  const eighths = Math.max(1, Math.round((value / Number(highest)) * height * 8))
  return Math.max(0, Math.min(8, eighths - level * 8))
}
