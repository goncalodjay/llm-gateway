import { expect, spyOn, test } from "bun:test"
import { GatewayClient } from "../src/api/client"
import type { PartName } from "../src/api/types"
import { answerAsClaude, Gateway } from "./support/gateway"
import { openTui } from "./support/screen"

const TOOL = {
  name: "Read",
  description: "Lee un archivo",
  input_schema: { type: "object", properties: { ruta_del_archivo: { type: "string" } } },
}
const TWO_TURNS = [
  { role: "user", content: "arregla el error" },
  { role: "assistant", content: "Hecho" },
  { role: "user", content: "ahora las pruebas" },
]
const HASH = /[0-9a-f]{8}/

type Tui = Awaited<ReturnType<typeof openTui>>

async function openFirstSession(tui: Tui): Promise<void> {
  await tui.shows("› Claude Code")
  tui.keys.pressEnter()
  await tui.shows("Sesiones recientes", "› sin proyecto")
  tui.keys.pressEnter()
  await tui.shows("› Sesión", "Herramientas:")
}

async function openFirstCall(tui: Tui): Promise<void> {
  await openFirstSession(tui)
  tui.keys.pressEnter()
  await tui.shows("▾", "claude-opus-5-6")
  tui.keys.pressArrow("down")
  tui.keys.pressEnter()
  await tui.shows("› Llamada", "Tarifa:")
}

test("from the summary down to a call, and back through each screen with its selection", async () => {
  await using gateway = await Gateway.create()
  await gateway.start()
  for (let call = 0; call < 4; call++)
    await gateway.callClaude({ request: { messages: TWO_TURNS.slice(0, 1), tools: [TOOL] } })
  await gateway.callClaude({ request: { messages: TWO_TURNS, tools: [TOOL] } })
  using tui = await openTui(gateway, { width: 100, height: 30 })

  await openFirstSession(tui)
  await tui.shows("arregla el error", "ahora las pruebas", "2 consultas", "5 llamadas")
  expect(await tui.line("▸ arregla")).toMatch(/^ › ▸ arregla el error .* 4 +$/)
  expect(await tui.line("▸ ahora")).toMatch(/ 1 +$/)
  tui.keys.pressEnter()
  await tui.shows("▾ arregla", "claude-opus-5-6")
  const calls = (await tui.lines()).filter((line) => line.includes("claude-opus-5-6"))
  expect(calls).toHaveLength(4)

  tui.keys.pressArrow("down")
  tui.keys.pressArrow("down")
  const chosen = calls[1]!.match(HASH)![0]
  await tui.shows(`›   ${chosen}`)
  tui.keys.pressEnter()
  await tui.shows(`› Llamada ${chosen}`, "1 · Usuario")
  tui.keys.pressKey("]")
  await tui.shows(`› Llamada ${calls[2]!.match(HASH)![0]}`, "1 · Usuario")
  tui.keys.pressKey("[")
  await tui.shows(`› Llamada ${chosen}`, "1 · Usuario")

  tui.keys.pressEscape()
  await tui.shows(`›   ${chosen}`, "▾ arregla")
  tui.keys.pressEscape()
  await tui.shows("› sin proyecto", "Sesiones recientes")
  tui.keys.pressEscape()
  await tui.shows("› Claude Code", "Gasto real")
}, 20_000)

test("each tab shows its part, the token costs add up and hostile content is harmless", async () => {
  await using gateway = await Gateway.create()
  await gateway.start()
  await gateway.callClaude({
    request: {
      system: "Eres un ayudante",
      tools: [TOOL, { name: { toString: 1 } }],
      messages: [
        { role: "user", content: "borra \u001b[2J la pantalla\nsegunda línea" },
        {
          role: "assistant",
          content: [
            { type: "tool_use", id: "t1", name: "Read", input: { "\u009b2J": "a\u001b]52;c;eA" } },
          ],
        },
        { role: "user", content: [{ type: "tool_result", tool_use_id: "t1", content: "vacío" }] },
      ],
    },
    answer: () =>
      answerAsClaude({
        content: [
          { type: "thinking", thinking: "", signature: "x" },
          { type: "text", text: "Listo" },
        ],
        usage: {
          input_tokens: 1000,
          cache_read_input_tokens: 10_000,
          cache_creation_input_tokens: 2000,
          output_tokens: 500,
        },
      }),
  })
  using tui = await openTui(gateway, { width: 110, height: 36 })
  await openFirstCall(tui)

  const messages = await tui.shows(
    "1 · Usuario",
    "borra \\u001b[2J la pantalla",
    "2 · Petición de herramienta: Read",
    "\\u009b2J: a\\u001b]52",
    "3 · Resultado de herramienta: Read",
  )
  expect(messages).toMatch(/\n +segunda línea/)
  expect(messages).not.toMatch(/[\u0000-\u0009\u000b-\u001f\u007f-\u009f]/)
  tui.keys.pressKey("1")
  await tui.shows("Eres un ayudante")
  tui.keys.pressKey("3")
  await tui.shows("› Read")
  tui.keys.pressEnter()
  await tui.shows("Lee un archivo", "ruta_del_archivo")
  tui.keys.pressEscape()
  await tui.shows("› Read")
  tui.keys.pressArrow("right")
  await tui.shows("Listo")
  tui.keys.pressKey("5")
  await tui.shows("Razonamiento no legible")
  tui.keys.pressKey("6")
  await tui.shows("Categoría", "Total")
  const lines = await tui.lines()
  const costs = lines.slice(lines.findIndex((line) => line.includes("Categoría")) + 1)
  expect(costs.slice(0, 5).map((line) => line.match(/(\S+) US\$ *$/)?.[1])).toEqual([
    "0,004",
    "0,002",
    "0,01",
    "0,01",
    "0,026",
  ])
  tui.keys.pressKey("7")
  await tui.shows("Primer byte", "Primer token", "Total")

  const copy = spyOn(tui.renderer, "copyToClipboardOSC52").mockReturnValue(false)
  tui.resize(80, 24)
  await tui.shows("Primer byte")
  tui.keys.pressKey("y")
  await tui.shows("no admite copiar")
  const [id] = copy.mock.calls[0]!
  expect(id).toMatch(/^[0-9a-f]{40}$/)
  expect(await tui.line(id)).not.toBe("")
}, 20_000)

test("a call in an open session appears running, then with its cost, and the end is followed", async () => {
  await using gateway = await Gateway.create()
  await gateway.start()
  await gateway.callClaude({ request: { messages: TWO_TURNS.slice(0, 1), tools: [TOOL] } })
  using tui = await openTui(gateway)
  await openFirstSession(tui)
  tui.keys.pressKey("END")

  const { promise: released, resolve: release } = Promise.withResolvers<void>()
  const call = gateway.callClaude({
    request: { messages: TWO_TURNS, tools: [TOOL] },
    answer: () => released.then(() => answerAsClaude()),
  })
  await tui.shows("en curso")
  expect(await tui.line("en curso")).toStartWith(" ›")
  release()
  await call
  await tui.shows("› ▸ ahora", "4,80 US$")
  expect(await tui.line("en curso")).toBe("")
}, 20_000)

test("the content of one tab is never shown under another", async () => {
  await using gateway = await Gateway.create()
  await gateway.start()
  await gateway.callClaude({ request: { system: "Eres un ayudante" } })
  const { promise: late, resolve: release } = Promise.withResolvers<void>()
  class SlowMessages extends GatewayClient {
    override async part(id: string, name: PartName): Promise<unknown> {
      const content = await super.part(id, name)
      if (name === "messages") await late
      return content
    }
  }
  const client = new SlowMessages(gateway.url, gateway.tokenFile)
  using tui = await openTui(gateway, { width: 110, height: 30 }, client)
  await openFirstCall(tui)

  await tui.shows("Cargando…")
  tui.keys.pressKey("1")
  await tui.shows("Eres un ayudante")
  release()
  await Bun.sleep(100)
  expect(await tui.shows("Eres un ayudante")).not.toContain("Usuario")
}, 20_000)

test("failed, cut and unparsed calls say what happened and never show zero tokens", async () => {
  await using gateway = await Gateway.create()
  await gateway.start()
  const start = {
    type: "message_start",
    message: { id: "m", role: "assistant", model: "claude-opus-5-6", content: [] },
  }
  const block = {
    type: "content_block_start",
    index: 0,
    content_block: { type: "text", text: "a medias" },
  }
  const cut = [start, block].map((event) => `data: ${JSON.stringify(event)}\n\n`).join("")
  const error = { type: "error", error: { type: "overloaded_error", message: "Sin capacidad" } }
  const cases = [
    { answer: () => Response.json(error, { status: 529 }), shows: ["(529)", "⚠ Sin capacidad"] },
    {
      answer: () => new Response(cut, { headers: { "content-type": "text/event-stream" } }),
      shows: ["incompleta", "a medias"],
    },
    { answer: () => new Response("<raro>"), shows: ["sin desglosar", "<raro>"] },
  ]
  for (const [index, { answer }] of cases.entries()) {
    await gateway.callClaude({ answer, session: `caso ${index}` })
    await Bun.sleep(5)
  }
  using tui = await openTui(gateway, { width: 110, height: 30 })
  await tui.shows("› Claude Code", "3 llamadas")
  tui.keys.pressEnter()
  for (const { shows } of cases.toReversed()) {
    await tui.shows("Sesiones recientes")
    tui.keys.pressEnter()
    await tui.shows("› ▸ Hola")
    tui.keys.pressEnter()
    await tui.shows("▾ Hola", "claude-opus-5-6")
    tui.keys.pressArrow("down")
    tui.keys.pressEnter()
    await tui.shows("Tarifa:")
    tui.keys.pressKey("4")
    await tui.shows(...shows)
    tui.keys.pressKey("6")
    await tui.shows("Sin conocer los tokens")
    expect(await tui.line("Salida")).toMatch(/Salida +desconocido .* desconocido *$/)
    tui.keys.pressEscape()
    await tui.shows("▾ Hola")
    tui.keys.pressEscape()
    await tui.shows("Sesiones recientes")
    tui.keys.pressArrow("down")
  }
}, 30_000)

test("the search opens a call by its hash, finds text and returns to where it was", async () => {
  await using gateway = await Gateway.create()
  await gateway.start()
  await gateway.callClaude({ request: { messages: TWO_TURNS } })
  using tui = await openTui(gateway, { width: 110, height: 30 })
  await openFirstCall(tui)
  const hash = (await tui.line("› Llamada")).match(HASH)![0]

  tui.keys.pressKey("/")
  await tui.shows("Buscar:", "hash o texto")
  tui.keys.pressEnter()
  await tui.keys.typeText("qp17/")
  await tui.shows("qp17/", "Enter buscar")
  tui.keys.pressEnter()
  await tui.shows("Sin resultados para «qp17/»")
  tui.keys.pressKey("/")
  await tui.shows("Enter buscar")
  for (let letter = 0; letter < 5; letter++) tui.keys.pressBackspace()
  await tui.keys.typeText(hash)
  tui.keys.pressEnter()
  await tui.shows(`› Llamada ${hash} · Claude Code`)
  tui.keys.pressEnter()
  await tui.shows(`LLM Gateway › Claude Code › Llamada ${hash}`)
  tui.keys.pressEscape()
  await tui.shows(`› Llamada ${hash} · Claude Code`)
  tui.keys.pressEscape()
  await tui.shows(`LLM Gateway › Claude Code › Llamada ${hash}`, "1 · Usuario")

  tui.keys.pressKey("/")
  await tui.shows("Enter buscar")
  await tui.keys.typeText("las pruebas")
  tui.keys.pressEnter()
  await tui.shows(`› Llamada ${hash}`, "ahora las pruebas")
}, 20_000)

test("a long session loads by pages and reaches its last turn", async () => {
  await using gateway = await Gateway.create()
  await gateway.seed(Array.from({ length: 250 }, () => ({ usd: "1", session: "larga" })))
  await gateway.start()
  using tui = await openTui(gateway, { width: 110, height: 30 })
  await openFirstSession(tui)

  await tui.shows("Consulta (100 de 250)", "250 consultas")
  const firstTurn = (await tui.line("› ▸ consulta")).match(/consulta (\d+)/)![1]
  tui.keys.pressKey("END")
  await tui.shows(`› ▸ consulta ${Number(firstTurn) + 249}`)
  tui.keys.pressArrow("up")
  tui.keys.pressEnter()
  await tui.shows(`› ▾ consulta ${Number(firstTurn) + 248}`, "claude-opus-5-6")
  tui.keys.pressKey("HOME")
  await tui.shows(`› ▸ consulta ${firstTurn}`)
}, 30_000)

test("a Codex call shows its tools, the inherited context and what it added", async () => {
  await using gateway = await Gateway.create()
  await gateway.start()
  const said = (role: string, type: string, text: string) => ({
    type: "message",
    role,
    content: [{ type, text }],
  })
  const tools = [{ type: "function", name: "exec", parameters: { type: "object" } }]
  const response = { status: "completed", error: null, model: "gpt-6-sol", service_tier: "default" }
  await gateway.callCodex(
    { tools, instructions: "Eres Codex", input: [said("user", "input_text", "lee la nota")] },
    {
      ...response,
      id: "r1",
      output: [
        { type: "function_call", call_id: "c1", name: "exec", arguments: '{"cmd":"cat nota"}' },
      ],
    },
  )
  await gateway.callCodex(
    {
      tools,
      previous_response_id: "r1",
      input: [{ type: "function_call_output", call_id: "c1", output: "hola nota" }],
    },
    {
      ...response,
      id: "r2",
      output: [said("assistant", "output_text", "La nota saluda")],
      usage: {
        input_tokens: 100,
        input_tokens_details: { cached_tokens: 0, cache_write_tokens: 40 },
        output_tokens: 5,
      },
    },
  )
  using tui = await openTui(gateway, { width: 110, height: 36 })
  await tui.shows("› Codex")
  tui.keys.pressEnter()
  await tui.shows("› sin proyecto")
  tui.keys.pressEnter()
  await tui.shows("lee la nota", "2 llamadas")
  tui.keys.pressEnter()
  await tui.shows("▾ lee la nota", "gpt-6-sol")
  tui.keys.pressArrow("down")
  tui.keys.pressArrow("down")
  tui.keys.pressEnter()
  const messages = await tui.shows(
    "De llamadas anteriores",
    "1 · Usuario",
    "2 · Petición de herramienta: exec",
    "cmd: cat nota",
    "Nuevo en esta llamada",
    "3 · Resultado de herramienta: exec",
    "hola nota",
  )
  expect(messages.indexOf("Nuevo en esta llamada")).toBeGreaterThan(messages.indexOf("cat nota"))
  tui.keys.pressKey("4")
  expect(await tui.shows("La nota saluda")).not.toContain("Error del proveedor")
  tui.keys.pressKey("6")
  await tui.shows("Escritos en caché, 30 min")
}, 20_000)

test("an expired turn and call say when their content expired and keep their figures", async () => {
  await using gateway = await Gateway.create()
  const request = { messages: [{ role: "user", content: "arregla el error" }] }
  await gateway.seed([
    { days_ago: 61, session: "s", usd: "0.5", outcome: "provider_error", request },
    { days_ago: 0, session: "s", usd: "0.25", text: "ahora las pruebas", request },
  ])
  await gateway.start()
  using tui = await openTui(gateway, { width: 100, height: 30 })
  const expired = `Contenido caducado el ${new Date().toLocaleDateString("es-ES", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
  })}`

  await openFirstSession(tui)
  await tui.shows(expired, "ahora las pruebas", "0,75 US$")
  tui.keys.pressEnter()
  await tui.shows("▾", "claude-opus-5-6")
  tui.keys.pressArrow("down")
  tui.keys.pressEnter()
  await tui.shows("› Llamada", `⚠ ${expired}`, "0,50 US$")
  expect((await tui.lines()).filter((line) => line.includes(expired))).toHaveLength(2)
  tui.keys.pressKey("6")
  await tui.shows("Entrada", "10")
  tui.keys.pressKey("7")
  await tui.shows("Primer token", "100 ms")
}, 20_000)
