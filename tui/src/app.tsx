import { useKeyboard, useTerminalDimensions } from "@opentui/react"
import { useEffect, useState } from "react"
import type { GatewayClient } from "./api/client"
import { type AgentDetail, type Period, PERIODS, type Summary } from "./api/types"
import { agentName } from "./format"
import { anchored, AT_THE_TOP, type ListPosition } from "./list-position"
import { AgentScreen } from "./screens/agent"
import { COLORS, MARGIN, Screen, Waiting } from "./screens/parts"
import { SummaryScreen } from "./screens/summary"
import { useLive } from "./use-live"

const SMALLEST = { width: 80, height: 24 }
const WIDEST_CONTENT = 110

export interface AppProps {
  client: GatewayClient
  configFile: string
  onQuit: () => void
}

export function App({ client, configFile, onQuit }: AppProps) {
  const terminal = useTerminalDimensions()
  const [period, setPeriod] = useState<Period>("7d")
  const [agent, setAgent] = useState<string | null>(null)
  const [agentPosition, setAgentPosition] = useState(AT_THE_TOP)
  const [sessionPosition, setSessionPosition] = useState(AT_THE_TOP)
  const path = agent === null ? "/summary" : `/agents/${encodeURIComponent(agent)}`
  const { data, problem, reload } = useLive<Summary | AgentDetail>(
    client,
    `${path}?period=${period}`,
  )
  useEffect(() => {
    if (data === undefined) return
    if ("agents" in data) {
      const agents = data.agents.map((usage) => usage.agent)
      setAgentPosition((position) => anchored(agents, position))
    } else {
      const sessions = data.sessions.map((session) => session.id)
      setSessionPosition((position) => anchored(sessions, position))
    }
  }, [data])
  const isTooSmall = terminal.width < SMALLEST.width || terminal.height < SMALLEST.height

  useKeyboard((key) => {
    if (key.ctrl) return
    if (key.name === "q") onQuit()
    if (isTooSmall) return
    if (key.name === "p") setPeriod(PERIODS[(PERIODS.indexOf(period) + 1) % PERIODS.length]!)
    if (key.name === "r") reload()
    if (key.name === "escape") setAgent(null)
  })

  function open(chosen: string, position: ListPosition) {
    setAgentPosition({ ...position, key: chosen })
    setSessionPosition(AT_THE_TOP)
    setAgent(chosen)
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
  const canMove = data !== undefined && ("agents" in data ? data.agents : data.sessions).length > 0
  const keys = [
    ...(canMove ? ["↑↓ mover"] : []),
    ...(canMove && agent === null ? ["Enter abrir"] : []),
    ...(agent === null ? [] : ["Esc volver"]),
    "p periodo",
    "r recargar",
    "q salir",
  ]
  return (
    <box width="100%" height="100%" backgroundColor={COLORS.background}>
      <Screen
        title={agent === null ? "LLM Gateway" : `LLM Gateway › ${agentName(agent)}`}
        period={period}
        width={size.width}
        keys={keys}
        days={data}
        problem={problem}
      >
        {data === undefined ? (
          <Waiting problem={problem} />
        ) : "agents" in data ? (
          <SummaryScreen
            {...size}
            summary={data}
            configFile={configFile}
            position={agentPosition}
            onMove={setAgentPosition}
            onOpen={(chosen) => open(chosen, agentPosition)}
          />
        ) : (
          <AgentScreen
            {...size}
            detail={data}
            position={sessionPosition}
            onMove={setSessionPosition}
          />
        )}
      </Screen>
    </box>
  )
}
