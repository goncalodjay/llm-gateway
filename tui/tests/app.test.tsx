import { expect, test } from "bun:test"
import { rm, writeFile } from "node:fs/promises"
import { GatewayClient } from "../src/api/client"
import { widthOf } from "../src/text"
import { Gateway } from "./support/gateway"
import { openTui } from "./support/screen"

const CLAUDE_MAX = `
[[subscriptions]]
name = "Claude Max"
agents = ["claude"]
amount = "100.00"
currency = "EUR"
since = "2020-01-01"
`

test("the summary shows the equivalent cost by agent and, apart, the real spend", async () => {
  await using gateway = await Gateway.create(CLAUDE_MAX)
  await gateway.seed([{ usd: "12.5" }, { usd: "3", agent: "codex" }], 2)
  await gateway.start()
  using tui = await openTui(gateway)

  const frame = await tui.shows("15,50 US$", "[7 días]", "Gasto real de este mes")
  expect(await tui.line("Claude Code  ")).toContain("12,50 US$")
  expect(await tui.line("Codex")).toContain("3,00 US$")
  expect(await tui.line("Claude Max")).toContain("100,00 €")
  expect(frame).not.toMatch(/11[25],50/)
  expect(frame).toContain("2 llamadas sin registrar")
})

test("the keyboard changes the period, opens an agent and comes back to it", async () => {
  await using gateway = await Gateway.create()
  await gateway.seed([
    { usd: "12.5" },
    { usd: "3", agent: "codex", project: "/home/ana/tienda", session: "a" },
    { usd: "7", agent: "codex", days_ago: 20 },
  ])
  await gateway.start()
  using tui = await openTui(gateway)

  await tui.shows("15,50 US$", "sin configurar", "config.toml")
  tui.keys.pressKey("p")
  await tui.shows("[30 días]", "22,50 US$")
  tui.keys.pressArrow("down")
  tui.keys.pressEnter()
  const agent = await tui.shows("› Codex", "10,00 US$", "ana/tienda", "1,0 s en total")
  expect(agent).not.toContain("Enter")
  tui.keys.pressEscape()
  await tui.shows("22,50 US$", "› Codex", "Enter abrir")
})

test("a finished call changes the figures and keeps the selection", async () => {
  await using gateway = await Gateway.create()
  await gateway.seed([{ usd: "1" }, { usd: "2", agent: "codex" }, { usd: "0.5", agent: "pi" }])
  await gateway.start()
  using tui = await openTui(gateway)

  await tui.shows("3,50 US$", "› Codex")
  await gateway.callClaude()
  await tui.shows("5,90 US$", "› Codex")
  const order = (await tui.lines()).filter((line) => /Claude Code|Codex/.test(line))
  expect(order[0]).toContain("Claude Code")
})

test("a stopped gateway is reported, keeps the last data and recovers alone", async () => {
  await using gateway = await Gateway.create()
  await gateway.seed([{ usd: "2" }])
  using tui = await openTui(gateway)

  await tui.shows("El gateway no está en marcha", "systemctl --user start llm-gateway")
  await gateway.start()
  await tui.shows("2,00 US$")
  await gateway.stop()
  await tui.shows("Datos desactualizados: El gateway no está en marcha", "2,00 US$")
  await gateway.start()
  await tui.shows("2,00 US$")
  while ((await tui.line("desactualizados")) !== "") await Bun.sleep(50)
}, 30_000)

test("a missing or rejected token names its file", async () => {
  await using gateway = await Gateway.create()
  await gateway.start()
  await writeFile(gateway.tokenFile, "otro")
  using tui = await openTui(gateway, { width: 200, height: 24 })

  await tui.shows(`rechaza el token de ${gateway.tokenFile}`)
  await rm(gateway.tokenFile)
  tui.keys.pressKey("r")
  await tui.shows(`No se puede leer el token de ${gateway.tokenFile}`)
})

test("the token is not sent to a port held by another user", async () => {
  await using gateway = await Gateway.create()
  await gateway.start()
  await gateway.stop()
  const received: (string | null)[] = []
  using _server = Bun.serve({
    port: Number(new URL(gateway.url).port),
    hostname: "127.0.0.1",
    fetch: (request) => {
      received.push(request.headers.get("authorization"))
      return Response.json({})
    },
  })
  const someoneElse = process.getuid!() + 1

  const asked = new GatewayClient(gateway.url, gateway.tokenFile, someoneElse).get("/summary")
  await expect(asked).rejects.toThrow("Otro usuario ocupa el puerto")
  expect(received).toEqual([])

  await new GatewayClient(gateway.url, gateway.tokenFile).get("/summary")
  expect(received[0]).toStartWith("Bearer ")
})

test("an agent shows days without price and neutralizes hostile or long names", async () => {
  await using gateway = await Gateway.create()
  await gateway.seed([
    { usd: "4", days_ago: 1, model: `modelo-${"x".repeat(100)}`, project: "/p/日本語", session: "a" },
    { days_ago: 2, model: "\u001b]0;robado\u0007\u001b[2J", project: "/p/\u001b[31mrojo", session: "b" },
  ])
  await gateway.start()
  using tui = await openTui(gateway)

  await tui.shows("≥ 4,00 US$ (1 sin precio)")
  tui.keys.pressEnter()
  const frame = await tui.shows("? = hay llamadas sin precio", "█", "\\u001b[31mrojo", "日本語")
  expect(frame).toMatch(/0 ─+ ─+ ─+ ─+ \?+ ─+ ─+/)
  expect(await tui.line("modelo-x")).toMatch(/x… +4,00 US\$ +15 +1 +0/)
  expect(await tui.line("robado")).toMatch(/\\u001b\]0;robado\\u0007.* sin precio/)
  expect(frame).not.toMatch(/[\u0000-\u0009\u000b-\u001f]/)
  const ends = ["modelo-x", "robado"].map(async (name) => widthOf((await tui.line(name)).trimEnd()))
  expect(new Set(await Promise.all(ends)).size).toBe(1)

  tui.keys.pressKey("p")
  tui.keys.pressKey("p")
  tui.keys.pressKey("p")
  await tui.shows("[Hoy]", "No hay llamadas en este periodo", "0,00 US$")
})

test("an empty gateway explains how to connect an agent, and a small terminal how to grow", async () => {
  await using gateway = await Gateway.create()
  await gateway.start()
  using tui = await openTui(gateway)

  await tui.shows("llm-gateway connect claude", "0,00 US$")
  tui.resize(79, 24)
  await tui.shows("Amplía el terminal a 80x24")
  tui.resize(80, 24)
  await tui.shows("llm-gateway connect claude")
})
