import { mkdtemp, mkdir, rm, writeFile } from "node:fs/promises"
import { tmpdir } from "node:os"
import { join, resolve } from "node:path"

const REPOSITORY = resolve(import.meta.dir, "../../..")

export interface ClaudeCall {
  session?: string
  answer?: () => Response | Promise<Response>
  request?: Record<string, unknown>
}

export interface SeededCall {
  usd?: string
  days_ago?: number
  agent?: string
  session?: string
  project?: string
  model?: string
  outcome?: string
  duration?: number
  request?: Record<string, unknown>
  text?: string
}

export class Gateway {
  readonly tokenFile: string
  readonly configFile: string
  readonly url: string
  private process: Bun.Subprocess | undefined
  private answer: () => Response | Promise<Response> = () => answerAsClaude()

  private constructor(
    private readonly home: string,
    private readonly port: number,
    private readonly provider: Bun.Server<undefined>,
  ) {
    this.url = `http://127.0.0.1:${port}`
    this.tokenFile = join(home, "state/llm-gateway/api-token")
    this.configFile = join(home, "config/llm-gateway/config.toml")
  }

  static async create(settings = ""): Promise<Gateway> {
    const provider = Bun.serve({
      port: 0,
      hostname: "127.0.0.1",
      fetch: () => gateway.answer(),
    })
    const home = await mkdtemp(join(tmpdir(), "llm-gateway-tui-"))
    const gateway: Gateway = new Gateway(home, freePort(), provider)
    await mkdir(join(home, "config/llm-gateway"), { recursive: true })
    await writeFile(
      gateway.configFile,
      `port = ${gateway.port}\n${settings}\n${upstreams(provider.url.origin)}`,
    )
    return gateway
  }

  async seed(calls: SeededCall[], gaps = 0): Promise<void> {
    const seeding = this.python("tests.support.seed", join(this.home, "data/llm-gateway/gateway.db"))
    seeding.stdin.write(JSON.stringify({ calls, gaps }))
    await seeding.stdin.end()
    if ((await seeding.exited) !== 0) throw new Error("the database was not seeded")
  }

  async start(): Promise<void> {
    this.process = this.python("llm_gateway.cli", "serve")
    for (let attempt = 0; attempt < 200; attempt++) {
      const answer = await fetch(`${this.url}/healthz`).catch(() => null)
      if (answer?.ok) return
      await Bun.sleep(50)
    }
    throw new Error("the gateway did not start")
  }

  async stop(): Promise<void> {
    this.process?.kill("SIGTERM")
    await this.process?.exited
    this.process = undefined
  }

  async callClaude(call: ClaudeCall = {}): Promise<void> {
    this.answer = call.answer ?? (() => answerAsClaude())
    const answer = await fetch(`${this.url}/claude/v1/messages`, {
      method: "POST",
      headers: { "content-type": "application/json", "x-claude-code-session-id": call.session ?? "live" },
      body: JSON.stringify({
        model: "claude-opus-5-6",
        messages: [{ role: "user", content: "Hola" }],
        ...call.request,
      }),
    })
    await answer.text()
  }

  async callCodex(request: Record<string, unknown>, response: Record<string, unknown>): Promise<void> {
    this.answer = () => Response.json(response)
    const answer = await fetch(`${this.url}/codex/responses`, {
      method: "POST",
      headers: { "content-type": "application/json", "session-id": "live", "thread-id": "live" },
      body: JSON.stringify({ model: "gpt-6-sol", ...request }),
    })
    await answer.text()
  }

  async [Symbol.asyncDispose](): Promise<void> {
    await this.stop()
    await this.provider.stop(true)
    await rm(this.home, { recursive: true, force: true })
  }

  private python(module: string, ...args: string[]) {
    return Bun.spawn([join(REPOSITORY, ".venv/bin/python"), "-m", module, ...args], {
      cwd: REPOSITORY,
      stdin: "pipe",
      stdout: "ignore",
      stderr: "ignore",
      env: {
        ...process.env,
        HOME: this.home,
        XDG_CONFIG_HOME: join(this.home, "config"),
        XDG_DATA_HOME: join(this.home, "data"),
        XDG_STATE_HOME: join(this.home, "state"),
      },
    })
  }
}

function upstreams(url: string): string {
  return ["claude", "codex"].map((agent) => `[agents.${agent}]\nupstream = "${url}"\n`).join("")
}

function freePort(): number {
  const probe = Bun.serve({ port: 0, hostname: "127.0.0.1", fetch: () => new Response() })
  const { port } = probe
  probe.stop(true)
  return port!
}

export function answerAsClaude(changes: Record<string, unknown> = {}): Response {
  return Response.json({
    id: "msg_1",
    type: "message",
    role: "assistant",
    model: "claude-opus-5-6",
    content: [{ type: "text", text: "Hola" }],
    stop_reason: "end_turn",
    usage: { input_tokens: 100_000, output_tokens: 100_000 },
    ...changes,
  })
}
