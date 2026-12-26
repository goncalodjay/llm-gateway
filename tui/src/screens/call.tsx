import type { ScrollBoxRenderable, TabSelectRenderable } from "@opentui/core"
import { useKeyboard } from "@opentui/react"
import { type ReactNode, useCallback, useEffect, useMemo, useRef } from "react"
import type { GatewayClient } from "../api/client"
import type { CallDetail, PartName } from "../api/types"
import {
  messageSections,
  responseSections,
  type Section,
  systemSections,
  thinkingSections,
  type Tone,
  toolName,
  toolSections,
} from "../content"
import {
  cost,
  count,
  duration,
  expiryNotice,
  moment,
  outcomeName,
  rateName,
  shortHash,
} from "../format"
import { firstVisible, listStep, moved, selectedIndex } from "../list-position"
import { fitted, table } from "../text"
import { tokenCosts } from "../token-costs"
import { usePart } from "../use-part"
import { type CallData, type CallView, type Tab, TABS } from "../views"
import { COLORS, FRAME_LINES, Line, Selectable, useAnchored, Waiting } from "./parts"

const FIXED_LINES = 4
const TAB_WIDTH = 14
const TAB_NAMES: Record<Tab, string> = {
  system: "Sistema",
  messages: "Mensajes",
  tools: "Herramientas",
  response: "Respuesta",
  thinking: "Razonamiento",
  tokens: "Tokens",
  times: "Tiempos",
}
const TAB_OPTIONS = TABS.map((tab) => ({ name: TAB_NAMES[tab], description: "" }))
const TONES: Record<Tone, string> = {
  user: COLORS.accent,
  model: COLORS.model,
  tool: COLORS.warning,
  result: COLORS.dim,
  note: COLORS.warning,
}
const EMPTY: Record<PartName, string> = {
  system: "La llamada no envió instrucciones de sistema",
  messages: "La llamada no envió mensajes",
  tools: "La llamada no envió herramientas",
  response: "No se recibió contenido",
  thinking: "El proveedor no envió razonamiento",
}

export interface CallScreenProps {
  client: GatewayClient
  data: CallData
  view: CallView
  width: number
  height: number
  onChange: (change: Partial<CallView>) => void
  onCopy: (id: string, name: string) => void
}

export function callSubtitle({ call }: CallData): string {
  const status = call.outcome === "ok" || call.status === null ? "" : ` (${call.status})`
  return [
    shortHash(call.id),
    call.response_model ?? call.requested_model ?? "modelo desconocido",
    `${outcomeName(call.outcome)}${status}`,
    moment(call.started_at),
  ].join(" · ")
}

export function CallScreen(props: CallScreenProps) {
  const { client, data, view, width, height, onChange, onCopy } = props
  const { call } = data
  const { tab } = view
  const isRunning = call.outcome === "in_progress"
  const hasContent = !isRunning && call.content_expired_at === null
  const wanted = tab === "tokens" || tab === "times" || !hasContent ? null : tab
  const part = usePart(client, call.id, wanted, `${call.outcome} ${call.breakdown}`)
  const sections = useCallback(
    (content: unknown) =>
      tab === "messages"
        ? messageSections(content, call.context)
        : SECTIONS[tab as keyof typeof SECTIONS](content),
    [tab, call.context?.inherited_messages, call.context?.complete],
  )
  const bodyHeight = height - FRAME_LINES - FIXED_LINES

  useKeyboard((key) => {
    if (key.ctrl) return
    const current = TABS.indexOf(tab)
    if (key.name === "left") show(TABS[current - 1])
    if (key.name === "right") show(TABS[current + 1])
    if (/^[1-7]$/.test(key.name)) show(TABS[Number(key.name) - 1])
    if (key.name === "[") goTo(-1)
    if (key.name === "]") goTo(1)
    if (key.name === "y") onCopy(call.id, "la llamada")
  })

  function show(next: Tab | undefined) {
    if (next !== undefined) onChange({ tab: next, openTool: null })
  }

  function goTo(step: number) {
    const here = data.siblings.indexOf(call.id)
    const id = here < 0 ? undefined : data.siblings[here + step]
    if (id !== undefined) onChange({ id, scrolled: {}, openTool: null })
  }

  function body(): ReactNode {
    if (tab === "tokens") return <Tokens call={call} width={width} />
    if (tab === "times") return <Times call={call} width={width} />
    if (isRunning) return <Line>La llamada sigue en curso; su contenido aparecerá al terminar</Line>
    if (call.content_expired_at !== null) return <Line>{expiryNotice(call.content_expired_at)}</Line>
    if (!part.isLoaded) return <Waiting problem={part.problem} />
    if (tab === "tools" && Array.isArray(part.content) && part.content.length > 0)
      return (
        <Tools {...{ view, width, onChange }} height={bodyHeight} tools={part.content} />
      )
    const nothing = call.breakdown === "unparsed" ? "Esta parte no se pudo desglosar" : EMPTY[tab]
    return (
      <Content
        key={tab}
        sections={sections}
        content={part.content}
        nothing={nothing}
        height={bodyHeight}
        scrolled={view.scrolled[tab] ?? 0}
        onScroll={(top) => onChange({ scrolled: { ...view.scrolled, [tab]: top } })}
      />
    )
  }

  return (
    <>
      <Line color={COLORS.accent}>
        {fitted(`Coste equivalente de API  ${cost(call.cost)} · Tarifa: ${rateName(call)}`, width)}
      </Line>
      <Line color={COLORS.warning}>{fitted(notice(data), width)}</Line>
      <Tabs selected={tab} width={width} />
      <Line />
      <box flexDirection="column" height={bodyHeight} flexShrink={0}>
        {body()}
      </box>
    </>
  )
}

const SECTIONS: Record<Exclude<PartName, "messages">, (content: unknown) => Section[]> = {
  system: systemSections,
  tools: toolSections,
  response: responseSections,
  thinking: thinkingSections,
}

function notice({ call, errorMessage }: CallData): string {
  if (call.content_expired_at !== null) return `⚠ ${expiryNotice(call.content_expired_at)}`
  switch (call.outcome) {
    case "provider_error":
      return `⚠ ${errorMessage ?? "El proveedor no explicó el error"}`
    case "gateway_error":
      return "⚠ El gateway no pudo conectar con el proveedor"
    case "incomplete":
      return "⚠ Llamada incompleta: se muestra lo que llegó antes de cortarse"
  }
  return call.breakdown === "unparsed"
    ? "⚠ Llamada sin desglosar: se muestra el texto guardado"
    : ""
}

function Tabs({ selected, width }: { selected: Tab; width: number }) {
  const tabs = useRef<TabSelectRenderable>(null)
  useEffect(() => tabs.current?.setSelectedIndex(TABS.indexOf(selected)), [selected])
  return (
    <tab-select
      ref={tabs}
      width={width}
      flexShrink={0}
      options={TAB_OPTIONS}
      tabWidth={TAB_WIDTH}
      showDescription={false}
      showUnderline={false}
      backgroundColor={COLORS.background}
      textColor={COLORS.dim}
      selectedBackgroundColor={COLORS.selected}
      selectedTextColor={COLORS.text}
    />
  )
}

interface ContentProps {
  sections: (content: unknown) => Section[]
  content: unknown
  nothing: string
  height: number
  scrolled: number
  onScroll: (top: number) => void
}

function Content({ sections, content, nothing, height, scrolled, onScroll }: ContentProps) {
  const box = useRef<ScrollBoxRenderable>(null)
  const shown = useMemo(() => {
    const found = content === null || content === undefined ? [] : sections(content)
    return found.length ? <Sections sections={found} /> : <Line>{nothing}</Line>
  }, [sections, content, nothing])
  useEffect(() => box.current?.scrollTo(scrolled), [content])
  useKeyboard((key) => {
    const step = listStep(key, height - 1)
    if (!step || !box.current) return
    if (Number.isFinite(step)) box.current.scrollBy(step)
    else box.current.scrollTo(step > 0 ? box.current.scrollHeight : 0)
    onScroll(box.current.scrollTop)
  })
  return (
    <scrollbox ref={box} height={height} viewportCulling>
      {shown}
    </scrollbox>
  )
}

function Sections({ sections }: { sections: Section[] }) {
  return sections.map(({ title, tone, text }, index) => (
    <box key={index} flexDirection="column" flexShrink={0} marginBottom={1}>
      {title !== undefined && <text fg={TONES[tone]}>{title}</text>}
      <text fg={COLORS.text}>{text}</text>
    </box>
  ))
}

interface ToolsProps {
  tools: unknown[]
  view: CallView
  width: number
  height: number
  onChange: (change: Partial<CallView>) => void
}

function Tools({ tools, view, width, height, onChange }: ToolsProps) {
  const { toolPosition: position, openTool } = view
  const ids = tools.map((tool, index) => `${index} ${toolName(tool)}`)
  const selected = selectedIndex(ids, position)
  const first = firstVisible(ids, position, height)
  useAnchored(ids, position, (fixed) => onChange({ toolPosition: fixed }))
  useKeyboard((key) => {
    if (key.ctrl) return
    if (key.name === "return")
      onChange({
        openTool: openTool === null ? selected : null,
        scrolled: { ...view.scrolled, tools: 0 },
      })
    const step = openTool === null ? listStep(key, height) : 0
    if (step) onChange({ toolPosition: moved(ids, position, height, step) })
  })
  if (openTool !== null)
    return (
      <Content
        sections={toolSections}
        content={tools[openTool]}
        nothing=""
        height={height}
        scrolled={view.scrolled.tools ?? 0}
        onScroll={(top) => onChange({ scrolled: { ...view.scrolled, tools: top } })}
      />
    )
  return tools.slice(first, first + height).map((tool, index) => (
    <Selectable key={ids[first + index]} selected={first + index === selected}>
      {fitted(toolName(tool), width - 2)}
    </Selectable>
  ))
}

function Tokens({ call, width }: { call: CallDetail; width: number }) {
  const [header, ...lines] = table(tokenCosts(call), width)
  const { missing } = call.cost
  const thinking = call.tokens.thinking_tokens
  return (
    <>
      <Line color={COLORS.dim}>{header}</Line>
      {lines.map((line, index) => (
        <Line key={index} color={index === lines.length - 1 ? COLORS.accent : undefined}>
          {line}
        </Line>
      ))}
      <Line />
      {thinking !== null && (
        <Line color={COLORS.dim}>{`La salida incluye ${count(thinking)} tokens de razonamiento`}</Line>
      )}
      {missing === "no_rate" && (
        <Line color={COLORS.warning}>
          {fitted("Añade el modelo a rates.toml y ejecuta: llm-gateway reprice", width)}
        </Line>
      )}
      {missing === "unknown_tokens" && (
        <Line color={COLORS.warning}>Sin conocer los tokens no se puede calcular el coste</Line>
      )}
    </>
  )
}

function exactTime(milliseconds: number | null): string {
  return milliseconds !== null && milliseconds < 1000 ? `${milliseconds} ms` : duration(milliseconds)
}

function Times({ call, width }: { call: CallDetail; width: number }) {
  const { first_byte_ms, first_token_ms, duration_ms } = call.times
  const rows = [
    ["Primer byte", exactTime(first_byte_ms)],
    ["Primer token", exactTime(first_token_ms)],
    ["Total", exactTime(duration_ms)],
  ]
  return table(rows, Math.min(width, 40)).map((line, index) => <Line key={index}>{line}</Line>)
}
