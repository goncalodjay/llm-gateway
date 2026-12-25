import type { Cost, Period, Tokens } from "./api/types"

const AGENT_NAMES: Record<string, string> = {
  claude: "Claude Code",
  codex: "Codex",
  opencode: "OpenCode",
  hermes: "Hermes",
  pi: "Pi",
}
export const PERIOD_NAMES: Record<Period, string> = {
  today: "Hoy",
  "7d": "7 días",
  "30d": "30 días",
  month: "Este mes",
}
const SMALLEST_SHOWN = 0.0001

export function agentName(agent: string): string {
  return AGENT_NAMES[agent] ?? agent
}

export function money(amount: string, currency = "USD"): string {
  const value = Number(amount)
  if (value > 0 && value < SMALLEST_SHOWN) return `< ${money(String(SMALLEST_SHOWN), currency)}`
  const digits = value > 0 && value < 0.01 ? 4 : undefined
  const formatter = new Intl.NumberFormat("es-ES", {
    style: "currency",
    currency,
    useGrouping: "always",
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })
  return formatter.format(amount as Intl.StringNumericLiteral).replaceAll("\u00a0", " ")
}

export function cost({ usd, partial, unpriced_calls }: Cost): string {
  if (usd === null) return "sin precio"
  if (!partial) return money(usd)
  if (Number(usd) === 0) return `sin precio (${unpriced_calls})`
  return `≥ ${money(usd).replace("< ", "")} (${unpriced_calls} sin precio)`
}

function decimal(value: number, digits: number): string {
  return value.toLocaleString("es-ES", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
    useGrouping: "always",
  })
}

export function count(value: number): string {
  return decimal(value, 0)
}

export function quantity(value: number | null): string {
  if (value === null) return "desconocido"
  if (value < 1000) return String(value)
  if (value < 999_950) return `${decimal(value / 1000, 1)} k`
  return `${decimal(value / 1_000_000, 1)} M`
}

function known(values: (number | null)[]): number | null {
  const present = values.filter((value) => value !== null)
  return present.length ? present.reduce((sum, value) => sum + value, 0) : null
}

export function cachedTokens(tokens: Tokens): number | null {
  return known([
    tokens.cache_read_tokens,
    tokens.cache_write_5m_tokens,
    tokens.cache_write_1h_tokens,
  ])
}

export function allTokens(tokens: Tokens): string {
  const total = known([tokens.input_tokens, tokens.output_tokens, cachedTokens(tokens)])
  return `${tokens.partial && total !== null ? "≥ " : ""}${quantity(total)}`
}

export function duration(milliseconds: number | null): string {
  if (milliseconds === null) return "desconocida"
  if (milliseconds < 59_950) return `${decimal(milliseconds / 1000, 1)} s`
  const seconds = Math.round(milliseconds / 1000)
  return `${Math.floor(seconds / 60)} min ${seconds % 60} s`
}

const dayAndMonth = new Intl.DateTimeFormat("es-ES", {
  day: "numeric",
  month: "short",
  timeZone: "UTC",
})
const monthAndYear = new Intl.DateTimeFormat("es-ES", {
  month: "long",
  year: "numeric",
  timeZone: "UTC",
})

export function dayRange(from: string, to: string): string {
  const [first, last] = [from, to].map((day) => dayAndMonth.format(new Date(day)))
  return first === last ? `${first}` : `${first} – ${last}`
}

export function monthName(month: string): string {
  return monthAndYear.format(new Date(`${month}-01`))
}

export function moment(instant: string): string {
  return new Date(instant)
    .toLocaleString("es-ES", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })
    .replace(",", "")
}
