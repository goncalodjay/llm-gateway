import { useKeyboard } from "@opentui/react"
import type { Turn } from "../api/types"
import {
  allTokens,
  cost,
  count,
  duration,
  expiryNotice,
  moment,
  outcomeName,
  shortHash,
  shortProject,
} from "../format"
import { firstVisible, listStep, moved, selectedIndex } from "../list-position"
import { hasEveryTurn, type SessionRow, sessionRows } from "../session-rows"
import { fitted, table, widthOf } from "../text"
import { type SessionData, type SessionView, TURNS_PER_PAGE } from "../views"
import { COLORS, FRAME_LINES, Line, Selectable, useAnchored } from "./parts"

const FIXED_LINES = 5
const NARROWEST_TOOLS = 14
const WIDTH_WITHOUT_TOOLS = 85

export interface SessionScreenProps {
  data: SessionData
  view: SessionView
  width: number
  height: number
  onChange: (change: Partial<SessionView>) => void
  onOpen: (call: string) => void
  onCopy: (id: string, name: string) => void
}

export function sessionSubtitle({ session }: SessionData): string {
  return [
    shortHash(session.id),
    shortProject(session.project),
    moment(session.started_at),
    ...(session.origin === "inferred" ? ["deducida"] : []),
  ].join(" · ")
}

export function SessionScreen(props: SessionScreenProps) {
  const { data, view, width, height, onChange, onOpen, onCopy } = props
  const { session, turns } = data
  const rows = sessionRows(data, view.openTurns)
  const ids = rows.map((row) => row.id)
  const isComplete = hasEveryTurn(data)
  const visible = height - FRAME_LINES - FIXED_LINES
  const last = rows.length - 1
  const loadedPages = Math.ceil(turns.length / TURNS_PER_PAGE)
  const pages = Math.max(view.pages, loadedPages)
  const position =
    view.followsEnd && last >= 0
      ? { key: ids[last]!, index: last, row: Math.min(last, visible - 1) }
      : view.position
  const selected = selectedIndex(ids, position)
  const first = firstVisible(ids, position, visible)
  const row = rows[selected]

  useAnchored(ids, position, (fixed) => onChange({ position: fixed }))
  useKeyboard((key) => {
    const step = listStep(key, visible)
    if (step) move(step)
    if (row === undefined || key.ctrl) return
    if (key.name === "y") onCopy(row.id, row.kind === "turn" ? "la consulta" : "la llamada")
    if (key.name !== "return") return
    if (row.kind === "turn") toggle(row.id)
    else onOpen(row.id)
  })

  function move(step: number) {
    const next = moved(ids, position, visible, step)
    const isNearTheEnd = next.index + visible > last
    onChange({
      position: next,
      followsEnd: isComplete ? next.index === last : step === Infinity,
      pages: !isComplete && isNearTheEnd ? loadedPages + 1 : pages,
    })
  }

  function toggle(turn: string) {
    const openTurns = view.openTurns.includes(turn)
      ? view.openTurns.filter((open) => open !== turn)
      : [...view.openTurns, turn]
    onChange({ openTurns, pages, position: { ...position, key: turn }, followsEnd: false })
  }

  const totals = [
    cost(session.cost),
    `${count(session.turn_count)} ${session.turn_count === 1 ? "consulta" : "consultas"}`,
    `${count(session.call_count)} ${session.call_count === 1 ? "llamada" : "llamadas"}`,
    `tokens: ${allTokens(session.tokens)}`,
  ].join(" · ")
  const title = isComplete ? "Consulta" : `Consulta (${turns.length} de ${session.turn_count})`
  const [header, ...turnLines] = table(
    [
      [title, "Coste", "Duración", "Tokens", "Llamadas", "Herramientas"],
      ...turns.map((turn) => turnCells(turn, view.openTurns.includes(turn.id), width)),
    ],
    width - 2,
  )
  const callRows = rows.filter((each) => each.kind !== "turn")
  const callLines = table(callRows.map(callCells), width - 2)
  const lineOf = new Map([
    ...turns.map((turn, index) => [turn.id, turnLines[index]!] as const),
    ...callRows.map((call, index) => [call.id, callLines[index]!] as const),
  ])
  const turn = row?.kind === "turn" ? row.turn : undefined
  return (
    <>
      <Line color={COLORS.accent}>{fitted(`Coste equivalente de API  ${totals}`, width)}</Line>
      <Line color={COLORS.dim}>{`  ${header}`}</Line>
      {rows.length === 0 && <Line>{"  Todavía no hay consultas"}</Line>}
      <box flexDirection="column" height={visible} flexShrink={0}>
        {ids.slice(first, first + visible).map((id, index) => (
          <Selectable key={id} selected={first + index === selected}>
            {lineOf.get(id)!}
          </Selectable>
        ))}
      </box>
      <Line />
      <Line color={COLORS.dim}>{turn ? fitted(`${shortHash(turn.id)}  ${textOf(turn)}`, width) : ""}</Line>
      <Line color={COLORS.dim}>
        {turn ? fitted(`Herramientas: ${toolsOf(turn) || "ninguna"}`, width) : ""}
      </Line>
    </>
  )
}

function turnCells(turn: Turn, isOpen: boolean, width: number): string[] {
  const tools = toolsOf(turn)
  const widest = Math.max(NARROWEST_TOOLS, width - WIDTH_WITHOUT_TOOLS)
  return [
    `${isOpen ? "▾" : "▸"} ${textOf(turn)}`,
    cost(turn.cost),
    duration(turn.duration_ms),
    allTokens(turn.tokens),
    count(turn.call_count),
    widthOf(tools) > widest ? fitted(tools, widest) : tools,
  ]
}

function callCells(row: Exclude<SessionRow, { kind: "turn" }>): string[] {
  if (row.kind === "running") {
    const indent = row.call.subagent_id === null ? "  " : "    ↳ "
    const name = `${indent}${shortHash(row.id)} desde ${moment(row.call.started_at)}`
    return [name, "", "", outcomeName("in_progress")]
  }
  const { call, depth } = row
  const indent = depth ? `${"  ".repeat(depth + 1)}↳ ` : "  "
  const kind = call.thread === "secondary" ? " (secundaria)" : ""
  return [
    `${indent}${shortHash(call.id)} ${call.model ?? "modelo desconocido"}${kind}`,
    cost(call.cost),
    duration(call.duration_ms),
    outcomeName(call.outcome),
  ]
}

function textOf(turn: Turn): string {
  if (turn.content_expired_at !== null) return expiryNotice(turn.content_expired_at)
  return turn.user_text?.trim() || "(sin texto)"
}

function toolsOf(turn: Turn): string {
  return turn.tools.map(({ name, count }) => `${name ?? "sin nombre"} ×${count}`).join(", ")
}
