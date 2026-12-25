import { readFile } from "node:fs/promises"
import { neutralized, neutralizedLines } from "../text"
import { holderOf } from "./listener"
import type { PartName } from "./types"

const ANSWER_MS = 10_000

export class GatewayProblem extends Error {
  constructor(
    readonly title: string,
    readonly advice: string,
  ) {
    super(title)
  }
}

export class GatewayClient {
  constructor(
    private readonly url: string,
    private readonly tokenFile: string,
    private readonly user = process.getuid?.(),
  ) {}

  get<T>(path: string): Promise<T> {
    return this.read(path, (_, value) => (typeof value === "string" ? neutralized(value) : value))
  }

  async part(callId: string, name: PartName): Promise<unknown> {
    const { content } = await this.read<{ content: unknown }>(
      `/calls/${callId}/parts/${name}`,
      (_, value) => {
        if (typeof value === "string") return neutralizedLines(value)
        if (value === null || typeof value !== "object" || Array.isArray(value)) return value
        return Object.fromEntries(
          Object.entries(value).map(([name, each]) => [neutralized(name), each]),
        )
      },
    )
    return content
  }

  private async read<T>(
    path: string,
    clean: (name: string, value: unknown) => unknown,
  ): Promise<T> {
    const signal = AbortSignal.timeout(ANSWER_MS)
    const response = await this.request(path, signal)
    try {
      return JSON.parse(await response.text(), clean)
    } catch {
      throw signal.aborted ? noAnswer() : this.unexpectedAnswer()
    }
  }

  async listen(onOpen: () => void, onEvent: () => void, signal: AbortSignal): Promise<void> {
    const response = await this.request("/events", signal)
    onOpen()
    let line = ""
    for await (const chunk of response.body!.pipeThrough(new TextDecoderStream())) {
      const lines = (line + chunk).split("\n")
      line = lines.pop() ?? ""
      if (lines.some((complete) => complete.startsWith("event:"))) onEvent()
    }
  }

  private async request(path: string, signal: AbortSignal): Promise<Response> {
    const holder = await holderOf(Number(new URL(this.url).port || 80), this.user)
    if (holder === "nobody") throw stopped()
    if (holder === "another user") throw this.portTaken()
    const token = await readFile(this.tokenFile, "utf8").then(
      (text) => text.trim(),
      () => "",
    )
    let response: Response
    try {
      response = await fetch(`${this.url}/api/v1${path}`, {
        headers: token ? { Authorization: `Bearer ${token}` } : {},
        redirect: "error",
        signal,
      })
    } catch {
      throw signal.aborted ? noAnswer() : stopped()
    }
    if (response.status === 401) throw this.withoutAccess(token !== "")
    if (!response.ok) throw await this.failure(response)
    return response
  }

  private portTaken(): GatewayProblem {
    return new GatewayProblem(
      `Otro usuario ocupa el puerto de ${this.url}`,
      "No se le envía el token. Cambia port en config.toml o libera el puerto, y reinicia el gateway",
    )
  }

  private withoutAccess(hasToken: boolean): GatewayProblem {
    return hasToken
      ? new GatewayProblem(
          `El gateway rechaza el token de ${this.tokenFile}`,
          "Reinicia el gateway para que vuelva a leerlo: systemctl --user restart llm-gateway",
        )
      : new GatewayProblem(
          `No se puede leer el token de ${this.tokenFile}`,
          "Reinicia el gateway para que lo cree: systemctl --user restart llm-gateway",
        )
  }

  private async failure(response: Response): Promise<GatewayProblem> {
    const answer = await response.json().catch(() => null)
    const message = answer?.error?.message
    return typeof message === "string"
      ? new GatewayProblem(neutralized(message), "El log del gateway puede tener más detalles")
      : this.unexpectedAnswer()
  }

  private unexpectedAnswer(): GatewayProblem {
    return new GatewayProblem(
      `La respuesta de ${this.url} no es la esperada`,
      "Comprueba que el gateway está actualizado y que ningún otro programa usa ese puerto",
    )
  }
}

function stopped(): GatewayProblem {
  return new GatewayProblem(
    "El gateway no está en marcha",
    "Arráncalo con: systemctl --user start llm-gateway (o llm-gateway serve)",
  )
}

function noAnswer(): GatewayProblem {
  return new GatewayProblem("El gateway no responde", "Puede estar ocupado o bloqueado")
}
