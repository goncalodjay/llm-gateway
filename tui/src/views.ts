import type { GatewayClient } from "./api/client"
import type {
  AgentDetail,
  CallDetail,
  Period,
  SearchPage,
  SearchResult,
  SessionPage,
  Summary,
  Turn,
  TurnCall,
  TurnDetail,
} from "./api/types"
import { AT_THE_TOP, type ListPosition } from "./list-position"

export const TURNS_PER_PAGE = 100

export const TABS = [
  "system",
  "messages",
  "tools",
  "response",
  "thinking",
  "tokens",
  "times",
] as const
export type Tab = (typeof TABS)[number]

export interface SummaryView {
  screen: "summary"
  position: ListPosition
}

export interface AgentView {
  screen: "agent"
  agent: string
  position: ListPosition
}

export interface SessionView {
  screen: "session"
  id: string
  position: ListPosition
  followsEnd: boolean
  pages: number
  openTurns: string[]
}

export interface CallView {
  screen: "call"
  id: string
  tab: Tab
  scrolled: Partial<Record<Tab, number>>
  toolPosition: ListPosition
  openTool: number | null
}

export interface SearchView {
  screen: "search"
  text: string
  query: string
  isTyping: boolean
  pages: number
  position: ListPosition
}

export type View = SummaryView | AgentView | SessionView | CallView | SearchView

export interface SessionData {
  screen: "session"
  session: SessionPage
  turns: Turn[]
  calls: Record<string, TurnCall[]>
}

export interface CallData {
  screen: "call"
  call: CallDetail
  siblings: string[]
  errorMessage: string | null
}

export interface SearchData {
  screen: "search"
  results: SearchResult[]
  hasMore: boolean
}

export type ViewData =
  | { screen: "summary"; summary: Summary }
  | { screen: "agent"; detail: AgentDetail }
  | SessionData
  | CallData
  | SearchData

export const summaryView: SummaryView = { screen: "summary", position: AT_THE_TOP }

export const newSearch: SearchView = {
  screen: "search",
  text: "",
  query: "",
  isTyping: true,
  pages: 1,
  position: AT_THE_TOP,
}

export function agentView(agent: string): AgentView {
  return { screen: "agent", agent, position: AT_THE_TOP }
}

export function sessionView(id: string): SessionView {
  return { screen: "session", id, position: AT_THE_TOP, followsEnd: false, pages: 1, openTurns: [] }
}

export function callView(id: string, tab: Tab = "messages"): CallView {
  return { screen: "call", id, tab, scrolled: {}, toolPosition: AT_THE_TOP, openTool: null }
}

export function viewOf(result: SearchResult): View {
  if (result.type === "turn")
    return {
      ...sessionView(result.session_id),
      position: { key: result.id, index: result.order - 1, row: 0 },
      pages: Math.ceil(result.order / TURNS_PER_PAGE),
      openTurns: [result.id],
    }
  return result.type === "call" ? callView(result.id) : sessionView(result.id)
}

export function dataKey(view: View, period: Period): string {
  switch (view.screen) {
    case "summary":
      return `summary ${period}`
    case "agent":
      return `agent ${view.agent} ${period}`
    case "session":
    case "call":
      return `${view.screen} ${view.id}`
    case "search":
      return `search ${view.query}`
  }
}

export function extent(view: View): string {
  if (view.screen === "session")
    return JSON.stringify([view.followsEnd, view.pages, view.openTurns])
  return view.screen === "search" ? String(view.pages) : ""
}

export async function loadView(
  client: GatewayClient,
  view: View,
  period: Period,
): Promise<ViewData> {
  switch (view.screen) {
    case "summary":
      return { screen: "summary", summary: await client.get(`/summary?period=${period}`) }
    case "agent": {
      const agent = encodeURIComponent(view.agent)
      return { screen: "agent", detail: await client.get(`/agents/${agent}?period=${period}`) }
    }
    case "session":
      return loadSession(client, view)
    case "call":
      return loadCall(client, view.id)
    case "search":
      return search(client, view)
  }
}

async function loadSession(client: GatewayClient, view: SessionView): Promise<SessionData> {
  const page = (number: number) =>
    client.get<SessionPage>(
      `/sessions/${view.id}?limit=${TURNS_PER_PAGE}&after=${number * TURNS_PER_PAGE}`,
    )
  const session = await page(0)
  const pages = Math.ceil(session.turn_count / TURNS_PER_PAGE)
  const wanted = view.followsEnd ? pages : Math.min(view.pages, pages)
  const others = await Promise.all(
    Array.from({ length: Math.max(0, wanted - 1) }, (_, index) => page(index + 1)),
  )
  const turns = [session, ...others].flatMap((each) => each.turns)
  const open = turns.filter((turn) => view.openTurns.includes(turn.id))
  const details = await Promise.all(
    open.map((turn) => client.get<TurnDetail>(`/turns/${turn.id}`)),
  )
  const calls = Object.fromEntries(details.map((detail) => [detail.id, detail.calls]))
  return { screen: "session", session, turns, calls }
}

async function loadCall(client: GatewayClient, id: string): Promise<CallData> {
  const call = await client.get<CallDetail>(`/calls/${id}`)
  const [turn, answer] = await Promise.all([
    call.turn_id === null ? null : client.get<TurnDetail>(`/turns/${call.turn_id}`),
    call.outcome === "provider_error" && call.content_expired_at === null
      ? client.get<{ content: unknown }>(`/calls/${id}/parts/response`)
      : null,
  ])
  return {
    screen: "call",
    call,
    siblings: turn?.calls.map((sibling) => sibling.id) ?? [],
    errorMessage: errorMessageIn(answer?.content),
  }
}

function errorMessageIn(answer: unknown): string | null {
  if (typeof answer === "string") return answer
  const message = (answer as { error?: { message?: unknown } } | null | undefined)?.error?.message
  return typeof message === "string" ? message : null
}

async function search(client: GatewayClient, view: SearchView): Promise<SearchData> {
  const results: SearchResult[] = []
  if (view.query === "") return { screen: "search", results, hasMore: false }
  let cursor: string | null = null
  for (let page = 0; page < view.pages; page++) {
    const parameters = new URLSearchParams({ q: view.query, ...(cursor !== null && { cursor }) })
    const found: SearchPage = await client.get(`/search?${parameters}`)
    results.push(...found.results)
    cursor = found.next_cursor
    if (cursor === null) break
  }
  return { screen: "search", results, hasMore: cursor !== null }
}
