type Fields = Record<string, unknown>

const TEXT_PARTS = new Set(["input_text", "output_text", "summary_text", "reasoning_text"])

export function asMessage(item: unknown): Fields {
  const { type, call_id: id, ...rest } = fields(item)
  if (typeof type !== "string") return fields(item)
  if (type === "message") return { role: rest.role, content: asBlocks(rest.content) }
  if (type === "reasoning") return assistant({ type: "thinking", thinking: reasoningText(rest) })
  if (type.endsWith("_output"))
    return {
      role: "user",
      content: [{ type: "tool_result", tool_use_id: id, content: asBlocks(rest.output) }],
    }
  if (type.endsWith("_call")) {
    const name = [rest.namespace, rest.name ?? type.slice(0, -"_call".length)].filter(Boolean)
    return assistant({ type: "tool_use", id, name: name.join("."), input: argumentsOf(rest) })
  }
  return { role: type, content: [item] }
}

function assistant(block: Fields): Fields {
  return { role: "assistant", content: [block] }
}

function asBlocks(content: unknown): unknown {
  if (!Array.isArray(content)) return content
  return content.map((part) => {
    const { type, text, refusal, image_url: image } = fields(part)
    if (TEXT_PARTS.has(String(type))) return { type: "text", text }
    if (type === "refusal") return { type: "text", text: refusal }
    if (type === "input_image" && typeof image === "string") return imageBlock(image)
    return part
  })
}

function imageBlock(url: string): Fields {
  const embedded = url.match(/^data:([^;,]*);base64,/)
  return embedded
    ? {
        type: "image",
        source: { media_type: embedded[1], data: url.slice(embedded[0].length) },
      }
    : { type: "text", text: url }
}

function argumentsOf({ arguments: json, input, action }: Fields): unknown {
  if (typeof json !== "string") return json ?? input ?? action
  try {
    return JSON.parse(json)
  } catch {
    return json
  }
}

function reasoningText({ summary, content }: Fields): string {
  return [summary, content]
    .flatMap((parts) => (Array.isArray(parts) ? parts : []))
    .map((part) => fields(part).text)
    .filter((text) => typeof text === "string" && text !== "")
    .join("\n\n")
}

function fields(value: unknown): Fields {
  return value !== null && typeof value === "object" ? (value as Fields) : {}
}
