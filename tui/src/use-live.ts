import { useCallback, useEffect, useRef, useState } from "react"
import { GatewayProblem, type GatewayClient } from "./api/client"
import { Refresher, RETRY_MS } from "./refresher"

export interface Live<T> {
  data?: T
  problem?: GatewayProblem
  reload: () => void
}

export function useLive<T>(client: GatewayClient, path: string): Live<T> {
  const [views, setViews] = useState<Record<string, { data?: T; problem?: GatewayProblem }>>({})
  const refresher = useRef<Refresher>(undefined)
  const reload = useCallback(() => refresher.current?.request(), [])

  useEffect(() => {
    let watching = true
    const current = new Refresher(async () => {
      try {
        const data = await client.get<T>(path)
        if (watching) setViews((known) => ({ ...known, [path]: { data } }))
        return true
      } catch (error) {
        if (!(error instanceof GatewayProblem)) throw error
        if (watching)
          setViews((known) => ({ ...known, [path]: { data: known[path]?.data, problem: error } }))
        return false
      }
    })
    refresher.current = current
    current.request()
    return () => {
      watching = false
      current.stop()
    }
  }, [client, path])

  useEffect(() => {
    const leaving = new AbortController()
    void keepListening(client, reload, leaving.signal)
    return () => leaving.abort()
  }, [client, reload])

  return { ...views[path], reload }
}

async function keepListening(
  client: GatewayClient,
  onChange: () => void,
  leaving: AbortSignal,
): Promise<void> {
  while (!leaving.aborted) {
    await client.listen(onChange, onChange, leaving).catch(() => undefined)
    if (leaving.aborted) return
    onChange()
    await Bun.sleep(RETRY_MS)
  }
}
