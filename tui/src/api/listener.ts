import { readFile } from "node:fs/promises"

const LISTENING = "0A"
const LOOPBACK = "0100007F"
const EVERY_ADDRESS = "00000000"

export type PortHolder = "same user" | "another user" | "nobody" | "unknown"

export async function holderOf(port: number, user: number | undefined): Promise<PortHolder> {
  const sockets = await readFile("/proc/net/tcp", "utf8").catch(() => null)
  if (sockets === null || user === undefined) return "unknown"
  const suffix = `:${port.toString(16).toUpperCase().padStart(4, "0")}`
  const listeners = sockets
    .split("\n")
    .map((line) => line.trim().split(/\s+/))
    .filter(([, , , state]) => state === LISTENING)
  const holder = [LOOPBACK, EVERY_ADDRESS]
    .map((address) => listeners.find(([, local]) => local === address + suffix))
    .find((listener) => listener !== undefined)
  if (holder === undefined) return "nobody"
  return Number(holder[7]) === user ? "same user" : "another user"
}
