import { useKeyboard } from "@opentui/react"
import type { GatewayProblem } from "../api/client"
import type { SearchResult } from "../api/types"
import { agentName, moment, shortHash } from "../format"
import { firstVisible, listStep, moved, selectedIndex } from "../list-position"
import { fitted, neutralized } from "../text"
import type { SearchData, SearchView } from "../views"
import { COLORS, FRAME_LINES, Line, Selectable, useAnchored, Waiting } from "./parts"

const FIXED_LINES = 2
const LINES_PER_RESULT = 2
const LONGEST_SEARCH = 1000
const TYPE_NAMES: Record<SearchResult["type"], string> = {
  call: "Llamada",
  turn: "Consulta",
  session: "Sesión",
}

export interface SearchScreenProps {
  data?: SearchData
  problem?: GatewayProblem
  view: SearchView
  width: number
  height: number
  onChange: (change: Partial<SearchView>) => void
  onOpen: (result: SearchResult) => void
  onSearch: (text: string) => void
}

export function SearchScreen(props: SearchScreenProps) {
  const { data, problem, view, width, height, onChange, onOpen, onSearch } = props
  const results = data?.results ?? []
  const ids = results.map((result) => result.id)
  const visible = Math.floor((height - FRAME_LINES - FIXED_LINES) / LINES_PER_RESULT)
  const selected = selectedIndex(ids, view.position)
  const first = firstVisible(ids, view.position, visible)
  useAnchored(ids, view.position, (position) => onChange({ position }))
  useKeyboard((key) => {
    if (view.isTyping) return
    const step = listStep(key, visible)
    if (step) {
      const position = moved(ids, view.position, visible, step)
      const needsMore = data?.hasMore && position.index === ids.length - 1
      onChange({ position, pages: needsMore ? view.pages + 1 : view.pages })
    }
    const result = results[selected]
    if (key.name === "return" && !key.ctrl && result) onOpen(result)
  })

  return (
    <>
      {view.isTyping ? (
        <box flexDirection="row" height={1} flexShrink={0}>
          <text width={8} fg={COLORS.accent}>
            Buscar:
          </text>
          <input
            focused
            flexGrow={1}
            value={view.text}
            maxLength={LONGEST_SEARCH}
            placeholder="hash o texto"
            onInput={(text) => onChange({ text })}
            onSubmit={(text) => {
              if (typeof text === "string" && text.trim()) onSearch(text)
            }}
          />
        </box>
      ) : (
        <Line color={COLORS.accent}>{fitted(`Buscar: ${neutralized(view.text)}`, width)}</Line>
      )}
      <Line />
      {data === undefined && <Waiting problem={problem} />}
      {data !== undefined && view.query !== "" && results.length === 0 && (
        <Line>{fitted(`Sin resultados para «${neutralized(view.query)}»`, width)}</Line>
      )}
      {results.slice(first, first + visible).map((result, index) => (
        <box key={result.id} flexDirection="column" height={LINES_PER_RESULT} flexShrink={0}>
          <Selectable selected={!view.isTyping && first + index === selected}>
            {fitted(
              [
                `${TYPE_NAMES[result.type]} ${shortHash(result.id)}`,
                agentName(result.agent),
                moment(result.started_at),
              ].join(" · "),
              width - 2,
            )}
          </Selectable>
          <Line color={COLORS.dim}>{fitted(`    ${result.excerpt ?? ""}`, width)}</Line>
        </box>
      ))}
    </>
  )
}
