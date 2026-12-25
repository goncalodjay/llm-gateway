export interface ListPosition {
  key: string | null
  index: number
  row: number
}

export const AT_THE_TOP: ListPosition = { key: null, index: 0, row: 0 }

export function listStep(key: { name: string; ctrl: boolean }, size: number): number {
  if (key.ctrl) return 0
  switch (key.name) {
    case "down":
    case "j":
      return 1
    case "up":
    case "k":
      return -1
    case "pagedown":
      return Math.max(1, size)
    case "pageup":
      return -Math.max(1, size)
    case "home":
      return -Infinity
    case "end":
      return Infinity
    default:
      return 0
  }
}

export function anchored(keys: string[], position: ListPosition): ListPosition {
  return position.key === null && keys[0] !== undefined ? { ...position, key: keys[0] } : position
}

export function selectedIndex(keys: string[], position: ListPosition): number {
  const found = position.key === null ? 0 : keys.indexOf(position.key)
  return found >= 0 ? found : Math.max(0, Math.min(position.index, keys.length - 1))
}

export function firstVisible(keys: string[], position: ListPosition, size: number): number {
  const selected = selectedIndex(keys, position)
  const wasAtTheTop = position.index === position.row
  const row = Math.min(wasAtTheTop ? selected : position.row, size - 1)
  const first = selected - row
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
