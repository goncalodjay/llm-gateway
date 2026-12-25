import { useEffect, useState } from "react"
import { GatewayProblem, type GatewayClient } from "./api/client"
import type { PartName } from "./api/types"
import { Refresher } from "./refresher"

export interface Part {
  content?: unknown
  problem?: GatewayProblem
  isLoaded: boolean
}

const PENDING: Part = { isLoaded: false }

export function usePart(
  client: GatewayClient,
  callId: string,
  name: PartName | null,
  version: string,
): Part {
  const [parts, setParts] = useState<Record<string, Part>>({})
  const key = `${callId} ${name} ${version}`
  const isLoaded = parts[key]?.isLoaded ?? false

  useEffect(() => {
    if (name === null || isLoaded) return
    let watching = true
    const save = (part: Part) => {
      if (watching) setParts((known) => ({ ...known, [key]: part }))
    }
    const loading = new Refresher(async () => {
      try {
        save({ content: await client.part(callId, name), isLoaded: true })
        return true
      } catch (error) {
        if (!(error instanceof GatewayProblem)) throw error
        save({ problem: error, isLoaded: false })
        return false
      }
    })
    loading.request()
    return () => {
      watching = false
      loading.stop()
    }
  }, [client, callId, name, key, isLoaded])

  return parts[key] ?? PENDING
}
