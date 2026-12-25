export const RELOAD_INTERVAL_MS = 1000
export const RETRY_MS = 3000

export class Refresher {
  private timer: ReturnType<typeof setTimeout> | undefined
  private lastStart = -Infinity
  private loading = false
  private wanted = false
  private stopped = false

  constructor(
    private readonly load: () => Promise<boolean>,
    private readonly intervalMs = RELOAD_INTERVAL_MS,
    private readonly retryMs = RETRY_MS,
  ) {}

  request(): void {
    this.wanted = true
    if (!this.loading) this.schedule(this.lastStart + this.intervalMs - performance.now())
  }

  stop(): void {
    this.stopped = true
    clearTimeout(this.timer)
  }

  private schedule(delayMs: number): void {
    clearTimeout(this.timer)
    if (!this.stopped) this.timer = setTimeout(() => void this.start(), Math.max(0, delayMs))
  }

  private async start(): Promise<void> {
    this.loading = true
    this.wanted = false
    this.lastStart = performance.now()
    const loaded = await this.load()
    this.loading = false
    if (this.wanted) this.request()
    else if (!loaded) this.schedule(this.retryMs)
  }
}
