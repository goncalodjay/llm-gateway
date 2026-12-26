export const PERIODS = ["today", "7d", "30d", "month"] as const
export type Period = (typeof PERIODS)[number]

export interface Cost {
  usd: string | null
  partial: boolean
  unpriced_calls: number
}

export interface Tokens {
  input_tokens: number | null
  cache_read_tokens: number | null
  cache_write_5m_tokens: number | null
  cache_write_1h_tokens: number | null
  output_tokens: number | null
  partial: boolean
}

export interface Totals {
  call_count: number
  cost: Cost
  tokens: Tokens
}

export interface Usage extends Totals {
  errors: number
}

export interface Subscription {
  name: string
  agents: string[]
  amount: string
  currency: string
}

export interface RealSpend {
  month: string
  configured: boolean
  subscriptions: Subscription[]
  metered: { agent: string; cost: Cost }[]
  totals: { currency: string; amount: string }[]
}

export interface Summary {
  from: string
  to: string
  total: Usage
  agents: (Usage & { agent: string })[]
  real_spend: RealSpend
  recording_gaps: number
}

export interface DayUsage extends Usage {
  date: string
}

export interface Session extends Totals {
  id: string
  agent: string
  origin: "inferred" | "reported"
  project: string | null
  started_at: string
  turn_count: number
}

export interface AgentDetail {
  agent: string
  from: string
  to: string
  total: Usage
  days: DayUsage[]
  models: (Usage & { model: string | null })[]
  median_duration_ms: number | null
  median_first_token_ms: number | null
  sessions: Session[]
}

export interface Turn extends Totals {
  id: string
  order: number
  user_text: string | null
  content_expired_at: string | null
  duration_ms: number
  tools: { name: string | null; count: number }[]
}

export interface RunningCall {
  id: string
  started_at: string
  subagent_id: string | null
}

export interface SessionPage extends Session {
  turns: Turn[]
  in_progress: RunningCall[]
}

export type Outcome = "in_progress" | "ok" | "provider_error" | "incomplete" | "gateway_error"

export interface TurnCall {
  id: string
  duration_ms: number | null
  outcome: Outcome
  model: string | null
  thread: "main" | "subagent" | "secondary" | null
  subagent_id: string | null
  parent_subagent_id: string | null
  cost: Cost
}

export interface TurnDetail {
  id: string
  calls: TurnCall[]
}

export type PartName = "system" | "messages" | "tools" | "response" | "thinking"

export type PriceCategory =
  | "input"
  | "cache_read"
  | "cache_write_5m"
  | "cache_write_1h"
  | "output"

export interface AppliedRate {
  model: string
  speed: "standard" | "fast"
  above_prompt_tokens: number | null
  inference_geo: string | null
  picousd_per_token: Partial<Record<PriceCategory, number>>
  picousd_per_web_search: number | null
}

export interface CallContext {
  previous_call_id: string | null
  inherited_messages: number
  complete: boolean
}

export interface CallDetail {
  id: string
  turn_id: string | null
  agent: string
  started_at: string
  status: number | null
  outcome: Outcome
  breakdown: "in_progress" | "pending" | "unparsed" | "complete" | "not_applicable"
  requested_model: string | null
  response_model: string | null
  times: {
    first_byte_ms: number | null
    first_token_ms: number | null
    duration_ms: number | null
  }
  tokens: Omit<Tokens, "partial"> & { thinking_tokens: number | null }
  web_search_requests: number | null
  content_expired_at: string | null
  context: CallContext | null
  cost: Cost & { missing: "no_rate" | "unknown_tokens" | null; applied_rate: AppliedRate | null }
}

interface Found {
  id: string
  agent: string
  started_at: string
  excerpt: string | null
}

export type SearchResult =
  | (Found & { type: "call" | "session" })
  | (Found & { type: "turn"; session_id: string; order: number })

export interface SearchPage {
  results: SearchResult[]
  next_cursor: string | null
}
