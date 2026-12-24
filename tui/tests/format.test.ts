import { expect, test } from "bun:test"
import { allTokens, cost, duration, money, quantity } from "../src/format"

const priced = (usd: string) => ({ usd, partial: false, unpriced_calls: 0 })

test.each([
  [money("1234.56"), "1.234,56 US$"],
  [money("100.00", "EUR"), "100,00 €"],
  [money("12345678901234.565"), "12.345.678.901.234,57 US$"],
  [money("0.0026"), "0,0026 US$"],
  [money("0.000000000001"), "< 0,0001 US$"],
  [cost(priced("0")), "0,00 US$"],
  [cost({ usd: null, partial: true, unpriced_calls: 2 }), "sin precio"],
  [cost({ usd: "0.03", partial: true, unpriced_calls: 1 }), "≥ 0,03 US$ (1 sin precio)"],
  [quantity(999), "999"],
  [quantity(12_345), "12,3 k"],
  [quantity(999_999), "1,0 M"],
  [quantity(4_100_000), "4,1 M"],
  [quantity(null), "desconocido"],
  [duration(1234), "1,2 s"],
  [duration(59_999), "1 min 0 s"],
  [duration(null), "desconocida"],
])("an amount is shown as %p", (shown, expected) => {
  expect(shown).toBe(expected)
})

test("tokens that a provider did not report are not counted as zero", () => {
  const unknown = {
    input_tokens: null,
    cache_read_tokens: null,
    cache_write_5m_tokens: null,
    cache_write_1h_tokens: null,
    output_tokens: null,
    partial: true,
  }
  expect(allTokens(unknown)).toBe("desconocido")
  expect(allTokens({ ...unknown, input_tokens: 1500, output_tokens: 500 })).toBe("≥ 2,0 k")
})
