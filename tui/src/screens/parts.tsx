import type { ReactNode } from "react"
import type { GatewayProblem } from "../api/client"
import { PERIODS, type Period } from "../api/types"
import { dayRange, PERIOD_NAMES } from "../format"
import { fitted, widthOf } from "../text"

export const COLORS = {
  background: "#12161d",
  text: "#d5dae3",
  dim: "#8b95a7",
  accent: "#7cc7ff",
  warning: "#f2c14e",
  selected: "#26405a",
}
export const MARGIN = 1

interface LineProps {
  children?: string
  color?: string
  background?: string
}

export function Line({ children = "", color = COLORS.text, background }: LineProps) {
  return (
    <text height={1} flexShrink={0} wrapMode="none" fg={color} bg={background}>
      {children || " "}
    </text>
  )
}

export function Selectable({ children, selected }: { children: string; selected: boolean }) {
  return (
    <Line background={selected ? COLORS.selected : undefined}>
      {`${selected ? "›" : " "} ${children}`}
    </Line>
  )
}

export interface ScreenProps {
  title: string
  period: Period
  width: number
  keys: string[]
  days?: { from: string; to: string }
  problem?: GatewayProblem
  children: ReactNode
}

export const FRAME_LINES = 4

export function Screen({ title, period, width, keys, days, problem, children }: ScreenProps) {
  const periods = PERIODS.map((each) =>
    each === period ? `[${PERIOD_NAMES[each]}]` : ` ${PERIOD_NAMES[each]} `,
  ).join(" ")
  const range = days ? dayRange(days.from, days.to) : ""
  const stale = problem && days ? `⚠ Datos desactualizados: ${problem.title}` : ""
  return (
    <box flexDirection="column" width="100%" height="100%" paddingLeft={MARGIN} paddingRight={MARGIN}>
      <Line color={COLORS.accent}>{fitted(title, width)}</Line>
      <Line>{periods + fitted(range, width - widthOf(periods), "right")}</Line>
      <Line color={COLORS.warning}>{fitted(stale, width)}</Line>
      <box flexDirection="column" flexGrow={1} flexShrink={1} overflow="hidden">
        {children}
      </box>
      <Line color={COLORS.dim}>{fitted(keys.join(" · "), width)}</Line>
    </box>
  )
}

export function Waiting({ problem }: { problem?: GatewayProblem }) {
  if (!problem) return <Line color={COLORS.dim}>Cargando…</Line>
  return (
    <box flexDirection="column">
      <text fg={COLORS.warning}>{`⚠ ${problem.title}`}</text>
      <text fg={COLORS.text}>{problem.advice}</text>
      <text fg={COLORS.dim}>Se reintenta cada 3 segundos</text>
    </box>
  )
}
