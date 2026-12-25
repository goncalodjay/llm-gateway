import type { RunningCall, Turn, TurnCall } from "./api/types"
import type { SessionData } from "./views"

const DEEPEST_INDENT = 4

export type SessionRow =
  | { kind: "turn"; id: string; turn: Turn; isOpen: boolean }
  | { kind: "call"; id: string; call: TurnCall; depth: number }
  | { kind: "running"; id: string; call: RunningCall }

export function hasEveryTurn({ session, turns }: SessionData): boolean {
  return turns.length >= session.turn_count
}

export function sessionRows(data: SessionData, openTurns: string[]): SessionRow[] {
  const rows = data.turns.flatMap((turn): SessionRow[] => {
    const isOpen = openTurns.includes(turn.id)
    const calls = isOpen ? (data.calls[turn.id] ?? []) : []
    return [
      { kind: "turn", id: turn.id, turn, isOpen },
      ...calls.map(
        (call): SessionRow => ({ kind: "call", id: call.id, call, depth: depthOf(call, calls) }),
      ),
    ]
  })
  if (!hasEveryTurn(data)) return rows
  const listed = new Set(rows.map((row) => row.id))
  const running = data.session.in_progress.filter((call) => !listed.has(call.id))
  return [...rows, ...running.map((call): SessionRow => ({ kind: "running", id: call.id, call }))]
}

function depthOf(call: TurnCall, calls: TurnCall[]): number {
  let depth = 0
  let current: TurnCall | undefined = call
  while (current && current.subagent_id !== null && depth < DEEPEST_INDENT) {
    depth++
    const parent: string | null = current.parent_subagent_id
    current = parent === null ? undefined : calls.find((each) => each.subagent_id === parent)
  }
  return depth
}
