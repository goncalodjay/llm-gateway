import type { CallContext } from "./api/types"
import { asMessage } from "./responses-items"
import { neutralized } from "./text"

export type Tone = "user" | "model" | "tool" | "result" | "note"

export interface Section {
  title?: string
  tone: Tone
  text: string
}

const MISSING_CONTEXT: Section = {
  title: "⚠ Contexto incompleto",
  tone: "note",
  text: "La llamada continúa otra que no se registró o cuyo contenido ya no está guardado",
}
const INHERITED: Section = { title: "── De llamadas anteriores ──", tone: "note", text: "" }
const NEW: Section = { title: "── Nuevo en esta llamada ──", tone: "note", text: "" }

type Fields = Record<string, unknown>

export function systemSections(content: unknown): Section[] {
  return textBlocks(content).map((text) => ({ tone: "result", text }))
}

export function messageSections(content: unknown, context?: CallContext | null): Section[] {
  if (!Array.isArray(content)) return [{ tone: "note", text: readable(content) }]
  const toolNames = new Map<unknown, string>()
  const inherited = context?.inherited_messages ?? 0
  const sections = content.map((message, index) => {
    const { role, content: body } = asMessage(message)
    return blocksOf(body).map((block) => {
      const { title, ...section } = blockSection(block, role, toolNames)
      return { ...section, title: `${index + 1} · ${title}` }
    })
  })
  return [
    ...(context?.complete === false ? [MISSING_CONTEXT] : []),
    ...(inherited > 0 ? [INHERITED] : []),
    ...sections.slice(0, inherited).flat(),
    ...(inherited > 0 ? [NEW] : []),
    ...sections.slice(inherited).flat(),
  ]
}

export function responseSections(content: unknown): Section[] {
  if (typeof content === "string") return [{ tone: "model", text: content }]
  const { content: written, output, error: reported } = fields(content)
  const error = reported ?? undefined
  const body = Array.isArray(output)
    ? output.flatMap((item) => blocksOf(asMessage(item).content))
    : written
  const blocks = blocksOf(body ?? []).map((block) => blockSection(block, "assistant", new Map()))
  if (error === undefined && body === undefined) return [{ tone: "note", text: readable(content) }]
  const failure: Section = { title: "Error del proveedor", tone: "note", text: readable(error) }
  return error === undefined ? blocks : [...blocks, failure]
}

export function thinkingSections(content: unknown): Section[] {
  if (!Array.isArray(content)) return []
  return content.map((block) => {
    const { text, hidden } = fields(block)
    return hidden || typeof text !== "string"
      ? { tone: "note", text: "Razonamiento no legible" }
      : { tone: "result", text }
  })
}

export function toolSections(tool: unknown): Section[] {
  const { name, description, input_schema: schema = fields(tool).parameters, ...rest } =
    fields(tool)
  const { parameters: _, ...others } = rest
  return [
    { title: named(name ?? others.type), tone: "tool", text: readable(description ?? "") },
    ...(schema === undefined
      ? []
      : [{ title: "Esquema", tone: "result" as const, text: asJson(schema) }]),
    ...(Object.keys(others).length
      ? [{ title: "Otros campos", tone: "result" as const, text: asJson(others) }]
      : []),
  ]
}

export function toolName(tool: unknown): string {
  return neutralized(named(fields(tool).name ?? fields(tool).type))
}

function blockSection(
  block: unknown,
  role: unknown,
  toolNames: Map<unknown, string>,
): Section {
  const { type, text, name, id, input, partial_input: partial, ...rest } = fields(block)
  switch (type) {
    case "text":
      return { ...speaker(role), text: readable(text) }
    case "tool_use":
    case "server_tool_use":
      toolNames.set(id, named(name))
      return {
        title: `Petición de herramienta: ${named(name)}`,
        tone: "tool",
        text: partial === undefined ? argumentsText(input) : readable(partial),
      }
    case "thinking":
    case "redacted_thinking":
      return {
        title: "Razonamiento",
        tone: "result",
        text: rest.thinking ? readable(rest.thinking) : "Razonamiento no legible",
      }
    case "image":
    case "document":
      return { ...speaker(role), text: attachmentText(type, rest.source) }
  }
  if (typeof type === "string" && type.endsWith("tool_result")) {
    const tool = toolNames.get(rest.tool_use_id)
    return {
      title: `Resultado de herramienta${tool ? `: ${tool}` : ""}${rest.is_error ? " (error)" : ""}`,
      tone: "result",
      text: textBlocks(rest.content).join("\n"),
    }
  }
  return { ...speaker(role), text: readable(block) }
}

function speaker(role: unknown): { title: string; tone: Tone } {
  if (role === "user") return { title: "Usuario", tone: "user" }
  if (role === "assistant") return { title: "Modelo", tone: "model" }
  return { title: role === "system" ? "Sistema" : readable(role ?? "sin autor"), tone: "result" }
}

function argumentsText(input: unknown): string {
  if (input === null || typeof input !== "object" || Array.isArray(input)) return readable(input)
  return Object.entries(input)
    .map(([name, value]) => {
      const text = readable(value)
      return `${name}:${text.includes("\n") ? "\n" : " "}${text}`
    })
    .join("\n")
}

function attachmentText(type: string, source: unknown): string {
  const { media_type: format, data } = fields(source)
  const size = typeof data === "string" ? `, ${data.length} caracteres en base64` : ""
  return `[${type === "image" ? "Imagen" : "Documento"} ${readable(format ?? "")}${size}]`
}

function textBlocks(content: unknown): string[] {
  return blocksOf(content).map((block) => {
    const { type, text, source } = fields(block)
    if (type === "text") return readable(text)
    return type === "image" || type === "document"
      ? attachmentText(type, source)
      : readable(block)
  })
}

function blocksOf(content: unknown): unknown[] {
  if (Array.isArray(content)) return content
  return content === null || content === undefined ? [] : [{ type: "text", text: content }]
}

function fields(value: unknown): Fields {
  return value !== null && typeof value === "object" ? (value as Fields) : {}
}

function named(name: unknown): string {
  return readable(name ?? "sin nombre")
}

function readable(value: unknown): string {
  return typeof value === "string" ? value : asJson(value)
}

function asJson(value: unknown): string {
  return JSON.stringify(value, null, 2) ?? ""
}
