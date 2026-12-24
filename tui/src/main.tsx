import { parseArgs } from "node:util"
import { createCliRenderer } from "@opentui/core"
import { createRoot } from "@opentui/react"
import { Component, type ReactNode } from "react"
import { GatewayClient } from "./api/client"
import { App } from "./app"

const { values } = parseArgs({
  options: {
    url: { type: "string" },
    "token-file": { type: "string" },
    "config-file": { type: "string" },
  },
})
const { url, "token-file": tokenFile, "config-file": configFile } = values
if (!url || !tokenFile || !configFile) {
  console.error("Ábrela con: llm-gateway tui")
  process.exit(2)
}

let failure: unknown
const { promise: closed, resolve: onDestroy } = Promise.withResolvers<void>()
const renderer = await createCliRenderer({ onDestroy, openConsoleOnError: false, useMouse: false })

function fail(error: unknown): void {
  failure ??= error
  renderer.destroy()
}

class FailureBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  override state = { failed: false }
  static getDerivedStateFromError() {
    return { failed: true }
  }
  override componentDidCatch(error: unknown) {
    fail(error)
  }
  override render() {
    return this.state.failed ? null : this.props.children
  }
}

process.on("uncaughtException", fail)
process.on("unhandledRejection", fail)
createRoot(renderer).render(
  <FailureBoundary>
    <App
      client={new GatewayClient(url, tokenFile)}
      configFile={configFile}
      onQuit={() => renderer.destroy()}
    />
  </FailureBoundary>,
)

await closed
await renderer.closed
if (failure !== undefined) {
  process.stderr.write(`La interfaz falló: ${failure instanceof Error ? failure.stack : failure}\n`)
}
process.exit(failure === undefined ? 0 : 1)
