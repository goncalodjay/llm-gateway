import { useKeyboard } from "@opentui/react"
import type { RealSpend, Summary, Usage } from "../api/types"
import {
  agentName,
  allTokens,
  cachedTokens,
  cost,
  count,
  money,
  monthName,
  quantity,
} from "../format"
import { type ListPosition, moved, selectedIndex } from "../list-position"
import { fitted, table, widthOf } from "../text"
import { COLORS, FRAME_LINES, Line, Selectable } from "./parts"

const FIXED_LINES = 6

export interface SummaryScreenProps {
  summary: Summary
  configFile: string
  width: number
  height: number
  position: ListPosition
  onMove: (position: ListPosition) => void
  onOpen: (agent: string) => void
}

export function SummaryScreen(props: SummaryScreenProps) {
  const { summary, configFile, width, height, position, onMove, onOpen } = props
  const agents = summary.agents.map((usage) => usage.agent)
  const selected = selectedIndex(agents, position)
  useKeyboard((key) => {
    const step = arrowStep(key)
    if (step) onMove(moved(agents, position, agents.length, step))
    const agent = agents[selected]
    if (key.name === "return" && agent) onOpen(agent)
  })

  const [header, ...rows] = table(
    [
      ["Agente", "Coste", "Tokens", "Llamadas", "Errores"],
      ...summary.agents.map((usage) => usageCells(agentName(usage.agent), usage)),
    ],
    width - 2,
  )
  const gaps = summary.recording_gaps
  const spendLines = height - FRAME_LINES - FIXED_LINES - Math.max(rows.length, 2)
  return (
    <>
      <Totals usage={summary.total} width={width} />
      <Line color={COLORS.warning}>
        {gaps ? `⚠ ${count(gaps)} ${gaps === 1 ? "llamada" : "llamadas"} sin registrar o incompletas` : ""}
      </Line>
      {rows.length ? (
        <>
          <Line color={COLORS.dim}>{`  ${header}`}</Line>
          {rows.map((row, index) => (
            <Selectable key={agents[index]} selected={index === selected}>
              {row}
            </Selectable>
          ))}
        </>
      ) : (
        <>
          <Line>No hay llamadas en este periodo.</Line>
          <Line>Para registrar las de un agente, conéctalo: llm-gateway connect claude</Line>
        </>
      )}
      <Line />
      <RealSpendLines
        spend={summary.real_spend}
        configFile={configFile}
        width={width}
        room={spendLines}
      />
    </>
  )
}

export function arrowStep(key: { name: string; ctrl: boolean }): number {
  if (key.ctrl) return 0
  if (key.name === "down" || key.name === "j") return 1
  return key.name === "up" || key.name === "k" ? -1 : 0
}

export function usageCells(name: string, usage: Usage): string[] {
  return [
    name,
    cost(usage.cost),
    allTokens(usage.tokens),
    count(usage.call_count),
    count(usage.errors),
  ]
}

export function Totals({ usage, width }: { usage: Usage; width: number }) {
  const { tokens } = usage
  const essential = [
    `${count(usage.call_count)} llamadas`,
    `${count(usage.errors)} errores`,
    `${allTokens(tokens)} tokens`,
  ].join(" · ")
  const breakdown = [
    `entrada ${quantity(tokens.input_tokens)}`,
    `caché ${quantity(cachedTokens(tokens))}`,
    `salida ${quantity(tokens.output_tokens)}`,
  ].join(", ")
  const complete = `${essential} (${breakdown})`
  const details = widthOf(complete) <= width ? complete : essential
  return (
    <>
      <Line color={COLORS.accent}>
        {fitted(`Coste equivalente de API  ${cost(usage.cost)}`, width)}
      </Line>
      <Line color={COLORS.dim}>{fitted(details, width)}</Line>
    </>
  )
}

interface RealSpendProps {
  spend: RealSpend
  configFile: string
  width: number
  room: number
}

function RealSpendLines({ spend, configFile, width, room }: RealSpendProps) {
  const isPartial = spend.metered.some(({ cost }) => cost.unpriced_calls > 0)
  const items = [
    ...spend.subscriptions.map((item) => [
      `${item.name} (${item.agents.map(agentName).join(", ")})`,
      money(item.amount, item.currency),
    ]),
    ...spend.metered.map((item) => [`${agentName(item.agent)}, pago por uso`, cost(item.cost)]),
  ]
  const totals = spend.totals.map(({ currency, amount }) => [
    `Total en ${currency}`,
    `${currency === "USD" && isPartial ? "≥ " : ""}${money(amount, currency)}`,
  ])
  const shown = items.length + totals.length <= room ? items.length : room - totals.length - 1
  const hidden = items.length - shown
  const lines = table([...items.slice(0, shown), ...totals], width)
  return (
    <>
      <Line color={COLORS.accent}>{`Gasto real de este mes (${monthName(spend.month)})`}</Line>
      {!spend.configured && (
        <text fg={COLORS.text}>{`Suscripciones sin configurar. Indícalas en ${configFile}`}</text>
      )}
      {spend.configured && items.length === 0 && <Line>Ninguno</Line>}
      {lines.slice(0, shown).map((line, index) => (
        <Line key={index}>{line}</Line>
      ))}
      {hidden > 0 && <Line color={COLORS.dim}>{`… y ${hidden} más; amplía el terminal`}</Line>}
      {lines.slice(shown).map((line, index) => (
        <Line key={index} color={COLORS.accent}>
          {line}
        </Line>
      ))}
    </>
  )
}
