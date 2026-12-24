const UNSAFE = /[\p{Cc}\p{Bidi_Control}\u2028\u2029]/gu
const graphemes = new Intl.Segmenter("es", { granularity: "grapheme" })

export function neutralized(text: string): string {
  return text
    .toWellFormed()
    .replace(UNSAFE, (character) => `\\u${character.charCodeAt(0).toString(16).padStart(4, "0")}`)
}

export function widthOf(text: string): number {
  return Bun.stringWidth(text)
}

function shortened(text: string, width: number): string {
  if (widthOf(text) <= width) return text
  let kept = ""
  for (const { segment } of graphemes.segment(text)) {
    if (widthOf(kept + segment) > width - 1) break
    kept += segment
  }
  return `${kept}…`
}

export function fitted(text: string, width: number, align: "left" | "right" = "left"): string {
  if (width <= 0) return ""
  const short = shortened(text, width)
  const space = " ".repeat(width - widthOf(short))
  return align === "left" ? short + space : space + short
}

const COLUMN_GAP = 2
const NARROWEST_NAME = 8

export function table(rows: string[][], width: number): string[] {
  const widths = (rows[0] ?? []).map((_, column) =>
    Math.max(...rows.map((row) => widthOf(row[column] ?? ""))),
  )
  const others = widths.slice(1).reduce((sum, column) => sum + column + COLUMN_GAP, 0)
  widths[0] = Math.max(NARROWEST_NAME, width - others)
  return rows.map((row) => {
    const cells = row.map((cell, column) =>
      fitted(cell, widths[column] ?? 0, column === 0 ? "left" : "right"),
    )
    return fitted(cells.join(" ".repeat(COLUMN_GAP)), width)
  })
}
