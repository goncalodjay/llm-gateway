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
