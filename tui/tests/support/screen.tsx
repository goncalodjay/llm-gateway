import { testRender } from "@opentui/react/test-utils"
import { GatewayClient } from "../../src/api/client"
import { App } from "../../src/app"
import type { Gateway } from "./gateway"

const PATIENCE_MS = 8000

export async function openTui(
  gateway: Gateway,
  size = { width: 80, height: 24 },
  client = new GatewayClient(gateway.url, gateway.tokenFile),
) {
  const setup = await testRender(
    <App
      client={client}
      configFile={gateway.configFile}
      onQuit={() => undefined}
    />,
    { ...size, kittyKeyboard: true },
  )
  actEnvironment(false)

  const lines = async () => {
    await setup.renderOnce()
    return setup.captureCharFrame().split("\n")
  }
  const line = async (text: string) => (await lines()).find((each) => each.includes(text)) ?? ""
  return {
    keys: setup.mockInput,
    renderer: setup.renderer,
    resize: setup.resize,
    lines,
    line,
    async shows(...texts: string[]): Promise<string> {
      const deadline = performance.now() + PATIENCE_MS
      for (;;) {
        const frame = (await lines()).join("\n")
        const missing = texts.filter((text) => !frame.includes(text))
        if (missing.length === 0) return frame
        if (performance.now() > deadline) {
          throw new Error(`the screen never showed ${JSON.stringify(missing)}:\n${frame}`)
        }
        await Bun.sleep(20)
      }
    },
    [Symbol.dispose]() {
      actEnvironment(true)
      setup.renderer.destroy()
    },
  }
}

function actEnvironment(enabled: boolean): void {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: enabled })
}
