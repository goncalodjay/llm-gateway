import { readFile } from "node:fs/promises"
import { neutralized } from "../text"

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
  ) {}

  async get<T>(path: string): Promise<T> {
    const signal = AbortSignal.timeout(ANSWER_MS)
    const response = await this.request(path, signal)
    try {
      return JSON.parse(await response.text(), (_, value) =>
        typeof value === "string" ? neutralized(value) : value,
      )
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
