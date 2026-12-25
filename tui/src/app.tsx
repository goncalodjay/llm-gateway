import { useKeyboard, useRenderer, useTerminalDimensions } from "@opentui/react"
import { useState } from "react"
import type { GatewayClient } from "./api/client"
import { type Period, PERIODS } from "./api/types"
import { agentName, shortHash } from "./format"
import { AT_THE_TOP } from "./list-position"
import { AgentScreen } from "./screens/agent"
import { CallScreen, callSubtitle } from "./screens/call"
import { COLORS, MARGIN, periodLine, Screen, Waiting } from "./screens/parts"
import { SearchScreen } from "./screens/search"
import { SessionScreen, sessionSubtitle } from "./screens/session"
import { SummaryScreen } from "./screens/summary"
import { useLive } from "./use-live"
import {
  agentView,
  callView,
  dataKey,
  extent,
  loadView,
  newSearch,
  sessionView,
  summaryView,
  type View,
  type ViewData,
  viewOf,
} from "./views"

const SMALLEST = { width: 80, height: 24 }
const WIDEST_CONTENT = 110

export interface AppProps {
  client: GatewayClient
  configFile: string
  onQuit: () => void
}

export function App({ client, configFile, onQuit }: AppProps) {
  const terminal = useTerminalDimensions()
  const renderer = useRenderer()
  const [period, setPeriod] = useState<Period>("7d")
  const [views, setViews] = useState<View[]>([summaryView])
  const [copied, setCopied] = useState("")
  const view = views.at(-1)!
  const { data, problem, reload } = useLive<ViewData>(
    client,
    {
      key: dataKey(view, period),
      extent: extent(view),
      isLive: view.screen !== "search",
      load: () => loadView(client, view, period),
    },
    views.map((each) => dataKey(each, period)),
  )
  const isTooSmall = terminal.width < SMALLEST.width || terminal.height < SMALLEST.height
  const isTyping = view.screen === "search" && view.isTyping && !isTooSmall

  useKeyboard((key) => {
    if (key.ctrl) return
    setCopied("")
    if (key.name === "q" && !isTyping) onQuit()
    if (isTooSmall) return
    if (key.name === "escape") goBack()
    if (isTyping) return
    if (key.name === "r") reload()
    if (key.name === "/") {
      key.preventDefault()
      if (view.screen === "search") change({ isTyping: true })
      else open(newSearch)
    }
    if (key.name === "p" && hasPeriod(view))
      setPeriod(PERIODS[(PERIODS.indexOf(period) + 1) % PERIODS.length]!)
  })

  function change(changes: Partial<View>) {
    setViews((all) => [...all.slice(0, -1), { ...all.at(-1)!, ...changes } as View])
  }

  function open(next: View) {
    setViews((all) => [...all, next])
  }

  function goBack() {
    if (view.screen === "call" && view.openTool !== null) change({ openTool: null })
    else if (views.length > 1) setViews(views.slice(0, -1))
  }

  function isCopied(id: string): boolean {
    try {
      return renderer.copyToClipboardOSC52(id)
    } catch {
      return false
    }
  }

  function copy(id: string, name: string) {
    setCopied(
      isCopied(id)
        ? `Hash de ${name} copiado: ${id}`
        : `El terminal no admite copiar. Hash de ${name}: ${id}`,
    )
  }

  if (isTooSmall) {
    return (
      <box width="100%" height="100%" backgroundColor={COLORS.background}>
        <text fg={COLORS.warning}>
          {`Amplía el terminal a ${SMALLEST.width}x${SMALLEST.height} como mínimo ` +
            `(ahora ${terminal.width}x${terminal.height}). q salir`}
        </text>
      </box>
    )
  }

  const size = {
    width: Math.min(terminal.width - 2 * MARGIN, WIDEST_CONTENT),
    height: terminal.height,
  }

  function content() {
    if (view.screen === "search")
      return (
        <SearchScreen
          {...size}
          data={data?.screen === "search" ? data : undefined}
          problem={problem}
          view={view}
          onChange={change}
          onOpen={(result) => open(viewOf(result))}
          onSearch={(text) =>
            change({ text, query: text, isTyping: false, pages: 1, position: AT_THE_TOP })
          }
        />
      )
    if (data === undefined) return <Waiting problem={problem} />
    if (view.screen === "summary" && data.screen === "summary")
      return (
        <SummaryScreen
          {...size}
          summary={data.summary}
          configFile={configFile}
          position={view.position}
          onMove={(position) => change({ position })}
          onOpen={(agent) => open(agentView(agent))}
        />
      )
    if (view.screen === "agent" && data.screen === "agent")
      return (
        <AgentScreen
          {...size}
          detail={data.detail}
          position={view.position}
          onMove={(position) => change({ position })}
          onOpen={(session) => open(sessionView(session))}
          onCopy={copy}
        />
      )
    if (view.screen === "session" && data.screen === "session")
      return (
        <SessionScreen
          {...size}
          data={data}
          view={view}
          onChange={change}
          onOpen={(call) => open(callView(call))}
          onCopy={copy}
        />
      )
    if (view.screen === "call" && data.screen === "call")
      return (
        <CallScreen
          key={view.id}
          {...size}
          client={client}
          data={data}
          view={view}
          onChange={change}
          onCopy={copy}
        />
      )
    return null
  }

  const isStale = problem !== undefined && data !== undefined
  return (
    <box width="100%" height="100%" backgroundColor={COLORS.background}>
      <Screen
        title={titleOf(view, data)}
        subtitle={subtitleOf(view, data, period, size.width)}
        width={size.width}
        keys={keysOf(view, data)}
        warning={copied || (isStale ? `⚠ Datos desactualizados: ${problem.title}` : "")}
      >
        {content()}
      </Screen>
    </box>
  )
}

function hasPeriod(view: View): boolean {
  return view.screen === "summary" || view.screen === "agent"
}

function titleOf(view: View, data: ViewData | undefined): string {
  const path = ["LLM Gateway"]
  if (view.screen === "agent") path.push(agentName(view.agent))
  if (data?.screen === "session") path.push(agentName(data.session.agent))
  if (data?.screen === "call") path.push(agentName(data.call.agent))
  if (view.screen === "session") path.push(`Sesión ${shortHash(view.id)}`)
  if (view.screen === "call") path.push(`Llamada ${shortHash(view.id)}`)
  if (view.screen === "search") path.push("Buscar")
  return path.join(" › ")
}

function subtitleOf(
  view: View,
  data: ViewData | undefined,
  period: Period,
  width: number,
): string {
  if (data?.screen === "session") return sessionSubtitle(data)
  if (data?.screen === "call") return callSubtitle(data)
  if (!hasPeriod(view)) return ""
  const days =
    data?.screen === "summary" ? data.summary : data?.screen === "agent" ? data.detail : undefined
  return periodLine(period, days, width)
}

function keysOf(view: View, data: ViewData | undefined): string[] {
  const back = "Esc volver"
  switch (view.screen) {
    case "summary": {
      const canMove = data?.screen === "summary" && data.summary.agents.length > 0
      return [
        ...(canMove ? ["↑↓ mover", "Enter abrir"] : []),
        "p periodo",
        "r recargar",
        "/ buscar",
        "q salir",
      ]
    }
    case "agent": {
      const canMove = data?.screen === "agent" && data.detail.sessions.length > 0
      return [
        ...(canMove ? ["Enter abrir", "y copiar"] : []),
        "p periodo",
        "/ buscar",
        back,
        "q salir",
      ]
    }
    case "session":
      return ["Enter abrir", "Fin seguir", "y copiar", "/ buscar", back, "q salir"]
    case "call":
      return ["←→ pestaña", "[ ] llamada", "y copiar", "/ buscar", back, "q salir"]
    case "search":
      return view.isTyping
        ? ["Enter buscar", back]
        : ["↑↓ mover", "Enter abrir", "/ cambiar", back, "q salir"]
  }
}
