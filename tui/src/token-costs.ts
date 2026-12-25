import type { CallDetail, PriceCategory } from "./api/types"
import { count, exactMoney, usdOf } from "./format"

const TOKENS_PER_PRICE = 1_000_000n
const UNKNOWN = "desconocido"
const WITHOUT_PRICE = "sin precio"

export function tokenCosts({ agent, tokens, web_search_requests, cost }: CallDetail): string[][] {
  const rate = cost.applied_rate
  const [shortLived, longLived] = agent === "codex" ? ["30 min", "12 h"] : ["5 min", "1 h"]
  const line = (name: string, category: PriceCategory, quantity: number | null) => {
    const price = rate?.picousd_per_token[category]
    return [
      name,
      quantity === null ? UNKNOWN : count(quantity),
      price === undefined
        ? WITHOUT_PRICE
        : `${exactMoney(usdOf(BigInt(price) * TOKENS_PER_PRICE))} por millón`,
      amount(quantity, price),
    ]
  }
  const cached = [
    line("Leídos de caché", "cache_read", tokens.cache_read_tokens),
    line(`Escritos en caché, ${shortLived}`, "cache_write_5m", tokens.cache_write_5m_tokens),
    line(`Escritos en caché, ${longLived}`, "cache_write_1h", tokens.cache_write_1h_tokens),
  ].filter(([, quantity]) => quantity !== UNKNOWN && quantity !== "0")
  const searchPrice = rate?.picousd_per_web_search ?? undefined
  return [
    ["Categoría", "Tokens", "Precio", "Coste"],
    line("Entrada", "input", tokens.input_tokens),
    ...cached,
    line("Salida", "output", tokens.output_tokens),
    ...(web_search_requests
      ? [
          [
            "Búsquedas web",
            count(web_search_requests),
            searchPrice === undefined ? WITHOUT_PRICE : exactMoney(usdOf(BigInt(searchPrice))),
            amount(web_search_requests, searchPrice),
          ],
        ]
      : []),
    ["Total", "", "", cost.usd === null ? WITHOUT_PRICE : exactMoney(cost.usd)],
  ]
}

function amount(quantity: number | null, price: number | undefined): string {
  if (quantity === null) return UNKNOWN
  if (quantity === 0) return exactMoney("0")
  if (price === undefined) return WITHOUT_PRICE
  return exactMoney(usdOf(BigInt(quantity) * BigInt(price)))
}
