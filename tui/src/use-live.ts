import { useCallback, useEffect, useRef, useState } from "react"
import { GatewayProblem, type GatewayClient } from "./api/client"
import { Refresher, RETRY_MS } from "./refresher"

export interface Source<T> {
  key: string
  extent: string
  isLive: boolean
  load: () => Promise<T>
}

interface Loaded<T> {
  data?: T
  problem?: GatewayProblem
}

export interface Live<T> extends Loaded<T> {
  reload: () => void
}

export function useLive<T>(client: GatewayClient, source: Source<T>, kept: string[]): Live<T> {
  const { key, extent, isLive, load } = source
  const [loaded, setLoaded] = useState<Record<string, Loaded<T>>>({})
  const refresher = useRef<Refresher>(undefined)
  const latest = useRef({ isLive, kept })
  latest.current = { isLive, kept }
  const reload = useCallback(() => refresher.current?.request(), [])

  useEffect(() => {
    let watching = true
    const save = (result: (previous?: Loaded<T>) => Loaded<T>) => {
      if (!watching) return
      setLoaded((known) => {
        const wanted = new Set(latest.current.kept)
        const others = Object.entries(known).filter(([other]) => wanted.has(other))
        return { ...Object.fromEntries(others), [key]: result(known[key]) }
      })
    }
    const current = new Refresher(async () => {
      try {
        const data = await load()
        save(() => ({ data }))
        return true
      } catch (error) {
        if (!(error instanceof GatewayProblem)) throw error
        save((previous) => ({ data: previous?.data, problem: error }))
        return false
      }
    })
    refresher.current = current
    current.request()
    return () => {
      watching = false
      current.stop()
    }
  }, [client, key, extent])

  useEffect(() => {
    const leaving = new AbortController()
    const onChange = () => {
      if (latest.current.isLive) reload()
    }
    void keepListening(client, onChange, leaving.signal)
    return () => leaving.abort()
  }, [client, reload])

  return { ...loaded[key], reload }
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
