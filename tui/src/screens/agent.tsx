import { useKeyboard } from "@opentui/react"
import type { AgentDetail } from "../api/types"
import { costChart } from "../chart"
import { cost, count, duration, moment, shortProject } from "../format"
import { firstVisible, type ListPosition, listStep, moved, selectedIndex } from "../list-position"
import { fitted, table } from "../text"
import { COLORS, FRAME_LINES, Line, Selectable, useAnchored } from "./parts"
import { Totals, usageCells } from "./summary"

const TALL_TERMINAL = 34
const FIXED_LINES = 8
const FEWEST_MODELS = 3

export interface AgentScreenProps {
  detail: AgentDetail
  width: number
  height: number
  position: ListPosition
  onMove: (position: ListPosition) => void
  onOpen: (session: string) => void
  onCopy: (id: string, name: string) => void
}

export function AgentScreen(props: AgentScreenProps) {
  const { detail, width, height, position, onMove, onOpen, onCopy } = props
  const barLines = height >= TALL_TERMINAL ? 8 : 4
  const room = height - FRAME_LINES - FIXED_LINES - barLines
  const mostModels = Math.max(FEWEST_MODELS, Math.floor(room / 3))
  const allModelsFit = detail.models.length <= mostModels
  const models = detail.models.slice(0, allModelsFit ? mostModels : mostModels - 1)
  const modelLines = Math.max(1, Math.min(detail.models.length, mostModels))
  const visibleSessions = room - modelLines

  const ids = detail.sessions.map((session) => session.id)
  const selected = selectedIndex(ids, position)
  const first = firstVisible(ids, position, visibleSessions)
  useAnchored(ids, position, onMove)
  useKeyboard((key) => {
    const step = listStep(key, visibleSessions)
    if (step) onMove(moved(ids, position, visibleSessions, step))
    const session = ids[selected]
    if (session === undefined || key.ctrl) return
    if (key.name === "return") onOpen(session)
    if (key.name === "y") onCopy(session, "la sesión")
  })

  const chart = costChart(detail.days, width, barLines)
  const [modelHeader, ...modelRows] = table(
    [
      ["Modelo", "Coste", "Tokens", "Llamadas", "Errores"],
      ...models.map((usage) => usageCells(usage.model ?? "desconocido", usage)),
    ],
    width - 2,
  )
  const [sessionHeader, ...sessionRows] = table(
    [
      ["Sesiones recientes", "Inicio", "Consultas", "Coste"],
      ...detail.sessions.map((session) => [
        shortProject(session.project),
        moment(session.started_at),
        count(session.turn_count),
        cost(session.cost),
      ]),
    ],
    width - 2,
  )
  const latency = [
    `${duration(detail.median_duration_ms)} en total`,
    `${duration(detail.median_first_token_ms)} hasta el primer token`,
  ].join(" · ")
  return (
    <>
      <Totals usage={detail.total} width={width} />
      <Line>{fitted(`Latencia habitual (mediana)  ${latency}`, width)}</Line>
      <Line color={COLORS.dim}>
        {`Coste por día${chart.hasUnpricedDays ? "   ? = hay llamadas sin precio" : ""}`}
      </Line>
      {chart.lines.map((line, index) => (
        <Line key={index} color={COLORS.accent}>
          {line}
        </Line>
      ))}
      <Line color={COLORS.dim}>{`  ${modelHeader}`}</Line>
      {modelRows.map((row, index) => (
        <Line key={index}>{`  ${row}`}</Line>
      ))}
      {detail.models.length === 0 && <Line>{"  No hay llamadas en este periodo"}</Line>}
      {!allModelsFit && (
        <Line color={COLORS.dim}>
          {`  … y ${detail.models.length - models.length} más; amplía el terminal`}
        </Line>
      )}
      <Line color={COLORS.dim}>{`  ${sessionHeader}`}</Line>
      {sessionRows.length === 0 && <Line>{"  Ninguna"}</Line>}
      {sessionRows.slice(first, first + visibleSessions).map((row, index) => (
        <Selectable key={ids[first + index]} selected={first + index === selected}>
          {row}
        </Selectable>
      ))}
    </>
  )
}
