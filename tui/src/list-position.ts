export interface ListPosition {
  key: string | null
  index: number
  row: number
}

export const AT_THE_TOP: ListPosition = { key: null, index: 0, row: 0 }

export function selectedIndex(keys: string[], position: ListPosition): number {
  const found = position.key === null ? 0 : keys.indexOf(position.key)
  return found >= 0 ? found : Math.max(0, Math.min(position.index, keys.length - 1))
}

export function firstVisible(keys: string[], position: ListPosition, size: number): number {
  const row = Math.min(position.row, size - 1)
  const first = selectedIndex(keys, position) - row
  return Math.max(0, Math.min(first, keys.length - size))
}

export function moved(
  keys: string[],
  position: ListPosition,
  size: number,
  step: number,
): ListPosition {
  if (keys.length === 0) return position
  const index = Math.max(0, Math.min(selectedIndex(keys, position) + step, keys.length - 1))
  const row = index - firstVisible(keys, position, size)
  return { key: keys[index] ?? null, index, row: Math.max(0, Math.min(row, size - 1)) }
}
